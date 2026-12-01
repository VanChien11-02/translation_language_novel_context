"""Immutable machine snapshot and editable numbered text for one chapter."""

import hashlib
import json
import os
import re
from pathlib import Path
from tempfile import NamedTemporaryFile

import s3_merge

IDENTITY_PREFIX = "# Review "
REVISION_PREFIX = "# Revision: "
IDENTITY_FIELDS = ("chapter", "run_id", "fingerprint", "sha256")
REFERENCE = re.compile(r"^\[([0-9]+)-([0-9]+)\]⚠?[ \t]*(.*)$")


def _json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def _digest(paragraphs):
    return hashlib.sha256(_json(paragraphs).encode("utf-8")).hexdigest()


def _needs_escape(line):
    return line.startswith("\\") or line.strip() == "***" or REFERENCE.fullmatch(line)


def _normalize_newlines(text):
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _escape_continuations(text):
    first, *continuations = _normalize_newlines(text).split("\n")
    return "\n".join([first, *("\\" + line if _needs_escape(line) else line
                              for line in continuations)])


def _baseline_path(directory, chapter):
    return directory / f"chuong_{chapter}_baseline.json"


def review_path(directory: Path, chapter: int) -> Path:
    return directory / f"chuong_{chapter}_review.txt"


def _identity(baseline):
    try:
        identity = {field: baseline[field] for field in IDENTITY_FIELDS}
        paragraphs = baseline["paragraphs"]
    except (KeyError, TypeError) as exc:
        raise ValueError("Thiếu thông tin bản máy hoặc định danh run.") from exc
    if identity["sha256"] != _digest(paragraphs):
        raise ValueError(f"SHA-256 bản máy không khớp cho run {identity['run_id']}.")
    return identity


def load_baseline(directory: Path, chapter: int) -> dict:
    path = _baseline_path(directory, chapter)
    baseline = json.loads(path.read_text(encoding="utf-8-sig"))
    if _identity(baseline)["chapter"] != chapter:
        raise ValueError(f"Chương {chapter} không khớp với bản máy {path.name}.")
    return baseline


def supplements_settings(old, new):
    if old is None:
        return isinstance(new, dict)
    return (isinstance(old, dict) and isinstance(new, dict) and "pronoun_config" not in old
            and isinstance(new.get("pronoun_config"), dict)
            and _json(old | {"pronoun_config": new["pronoun_config"]}) == _json(new))


def _publish(path, text, *, replace=False):
    handle = NamedTemporaryFile(dir=path.parent, delete=False, mode="w",
                                encoding="utf-8", newline="\n")
    temporary = Path(handle.name)
    try:
        with handle:
            handle.write(text)
        if replace:
            os.replace(temporary, path)
        else:
            os.link(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def prepare_review(directory: Path, chapter: int, run_id: str, fingerprint: str,
                   entries: list[dict], *, metadata: dict | None = None) -> Path:
    if not run_id or not fingerprint:
        raise ValueError(f"Chương {chapter} thiếu định danh run hoặc fingerprint.")
    if not entries:
        raise ValueError(f"Chương {chapter} không có đoạn dịch.")
    paragraphs = []
    for entry in entries:
        para, text = entry.get("para"), entry.get("text")
        if entry.get("preview"):
            raise ValueError(f"Không thể dùng bản preview ở đoạn {chapter}-{para}.")
        if type(para) is not int or para < 1:
            raise ValueError(f"ID đoạn {chapter}-{para} không hợp lệ.")
        if paragraphs and para != paragraphs[-1][0] + 1:
            expected = paragraphs[-1][0] + 1
            raise ValueError(f"Mong đợi đoạn {chapter}-{expected}, gặp {chapter}-{para}.")
        if (entry.get("kind") not in ("ok", "review")
                or not isinstance(text, str) or not text.strip()
                or text.lstrip().startswith(s3_merge.MISSING)):
            raise ValueError(f"Đoạn {chapter}-{para} chưa dịch xong.")
        paragraphs.append([para, text])

    baseline = dict(chapter=chapter, run_id=run_id, fingerprint=fingerprint,
                    sha256=_digest(paragraphs), paragraphs=paragraphs)
    if metadata is not None:
        baseline["metadata"] = metadata

    directory.mkdir(parents=True, exist_ok=True)
    path = review_path(directory, chapter)
    snapshot = _baseline_path(directory, chapter)
    if path.exists() and not snapshot.exists():
        raise ValueError(f"Thiếu bản máy cho run của {path.name}.")
    try:
        _publish(snapshot, _json(baseline) + "\n")
    except FileExistsError:
        existing = load_baseline(directory, chapter)
        if _identity(existing) != _identity(baseline):
            raise ValueError(f"Bản máy chương {chapter} đã gắn với run {existing['run_id']}.")
        if _json(existing.get("metadata")) != _json(metadata):
            old = existing.get("metadata")
            if (not isinstance(old, dict) or not isinstance(metadata, dict)
                    or not supplements_settings(old.get("prompt_settings"), metadata.get("prompt_settings"))
                    or _json(old | {"prompt_settings": metadata["prompt_settings"]}) != _json(metadata)):
                raise ValueError(f"Metadata bản máy chương {chapter} không khớp với run {run_id}.")
            existing["metadata"] = metadata
            _publish(snapshot, _json(existing) + "\n", replace=True)

    if not path.exists():
        escaped = [dict(entry, text=_escape_continuations(entry["text"])) for entry in entries]
        body = s3_merge.render(chapter, escaped, refs=True)
        header = f"{IDENTITY_PREFIX}{_json(_identity(baseline))}\n{REVISION_PREFIX}0\n"
        try:
            _publish(path, header + body)
        except FileExistsError:
            pass
    return path


def _review_lines(path):
    return path.read_text(encoding="utf-8-sig").split("\n")


def _revision(lines):
    if len(lines) > 1 and (match := re.fullmatch(
            re.escape(REVISION_PREFIX) + r"([0-9]+)", lines[1])):
        return int(match[1])
    raise ValueError("Thiếu hoặc sai revision của file review.")


def read_review_revision(path: Path) -> int:
    return _revision(_review_lines(path))


def read_review(path: Path, baseline: dict) -> dict[int, str]:
    identity = _identity(baseline)
    lines = _review_lines(path)
    if lines[0] != IDENTITY_PREFIX + _json(identity):
        raise ValueError(f"File review không khớp chương, run hoặc SHA-256 của run {identity['run_id']}.")
    _revision(lines)
    chapter = identity["chapter"]
    machine = dict(baseline["paragraphs"])
    expected = list(machine)
    result = {}
    current = None
    text = []
    heading = re.compile(rf"Chương {chapter}(?:: .*)?")

    def finish():
        if current is not None:
            paragraph = "\n".join(text).strip()
            if not paragraph:
                raise ValueError(f"Đoạn {chapter}-{current} không có văn bản.")
            original = machine[current]
            result[current] = original if paragraph == _normalize_newlines(original) else paragraph

    for line in lines[2:]:
        if line.strip() == "***":
            continue
        if current is None and line.startswith(s3_merge.PREVIEW):
            raise ValueError(f"File chương {chapter} là bản preview.")
        match = REFERENCE.fullmatch(line)
        if match:
            finish()
            ref_chapter, ref_para = map(int, match.group(1, 2))
            if ref_chapter != chapter or ref_para in result or len(result) >= len(expected):
                raise ValueError(f"ID đoạn {ref_chapter}-{ref_para} không hợp lệ.")
            if ref_para != expected[len(result)]:
                raise ValueError(f"Mong đợi đoạn {chapter}-{expected[len(result)]}, gặp {chapter}-{ref_para}.")
            current, text = ref_para, [match[3]]
        elif current is not None:
            text.append(line[1:] if line.startswith("\\") and _needs_escape(line[1:]) else line)
        elif line.strip() and not heading.fullmatch(line):
            raise ValueError(f"Dòng trước đoạn {chapter}-{expected[0]} không hợp lệ: {line!r}.")
    finish()
    if len(result) != len(expected):
        raise ValueError(f"Thiếu đoạn {chapter}-{expected[len(result)]}.")
    return result
