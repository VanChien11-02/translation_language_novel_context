"""Open and save a numbered Stage 4 chapter review."""
import argparse
from difflib import SequenceMatcher
import json
import os
from pathlib import Path
import re
import sys
from tempfile import NamedTemporaryFile

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "src" / part) for part in ("REVIEW_TRANSLATION", "STAGE3_TRANSLATE")]

import review_store
import review_text
import s3_checks
import s3_db
import s3_import
import s3_merge
import s3_validate

ERROR_TYPES = {"pronoun", "terminology", "missing", "style", "meaning", "other"}
PRONOUNS = set("tôi em anh chị ta ngươi hắn nàng mình tớ cậu con cháu bác cô chú bà ông tao mày".split())
REASONS = {"missing_negation": "kiểm tra phủ định", "missing_question": "kiểm tra câu hỏi"}


def resolve_progress(previous, ids, upto, done, force):
    if not ids or (upto is not None and upto not in ids):
        raise ValueError("Mốc đọc không thuộc chương.")
    if force and (not done or upto is None):
        raise ValueError("--force cần cả --upto và --done.")
    old = previous["read_upto"] if previous else None
    end = ids[-1]
    mark = upto if upto is not None else old
    if done and (previous is None or previous.get("revision") == 0) and upto is None:
        mark = end
    if done and mark != end and not force:
        raise ValueError(f"Để chốt chương, dùng --upto {end} --done.")
    if old is not None and mark < old:
        try:
            answer = input(f"Lùi mốc từ {old} về {mark}? [y/N] ")
        except EOFError:
            answer = ""
        if answer.strip().lower() not in ("y", "yes", "có"):
            raise ValueError("Đã hủy lùi mốc.")
    return dict(read_upto=mark, status="done" if done else "in_progress")


def chapter_id(cur, chapter):
    s3 = s3_import.S3
    book = s3.get_book_id(cur, s3.BOOK_KEY)
    result = cur.execute("SELECT ChapterId FROM dbo.Chapters WHERE BookId=? AND ChapterNumber=?",
                         book, chapter).fetchval()
    if result is None:
        raise ValueError(f"Không tìm thấy chương {chapter} trong sách {s3.BOOK_KEY}.")
    return result


def prompt_settings(path, chapter, digest):
    manifest = path.with_name(path.stem.replace("pending_chunks_", "manifest_pending_", 1) + ".json")
    if not path.name.startswith("pending_chunks_") or not manifest.exists():
        return None
    data = json.loads(manifest.read_text(encoding="utf-8"))
    if ("chapter" in data and (type(data["chapter"]) is not int or data["chapter"] != chapter)
            or "pending_sha256" in data and data["pending_sha256"] != digest):
        raise ValueError("Manifest pending không khớp chương hoặc digest.")
    fields = ("scope", "use_prev", "use_examples")
    if not {"chapter", "pending_sha256", *fields} <= data.keys():
        return None
    settings = {k: data[k] for k in fields}
    if "pronoun_config" in data:
        settings["pronoun_config"] = data["pronoun_config"]
    review_store.validate_settings(settings)
    return settings


def open_chapter(args):
    chunks, _, key, _, manifest, _, _ = s3_merge.load_for_merge(
        args.translated, run_id=args.run, fingerprint=args.run_fingerprint)
    paths = s3_merge.chunk_files(args.pending, "pending")
    pending, files = s3_import.load_pending(paths)
    ch = args.chapter
    run, fp = key
    merged = s3_merge.merge_chapter(ch, chunks.rows, pending, fp, expected_run_id=run,
                                    preview=False, rejected=chunks.rejected,
                                    check_cfg=s3_validate.manifest_check_config(manifest))
    if not merged["validated"] or any(f["validated"] != "yes" for f in merged["flags"]):
        raise ValueError(f"Chương {ch} chưa dịch và xác thực đầy đủ.")
    info = files[ch]
    source = next(Path(p) for p in paths if Path(p).name == info["pending"]
                  and s3_import.C.sha256_file(p) == info["pending_sha256"])
    settings = prompt_settings(source, ch, info["pending_sha256"])
    metadata = dict(book_key=s3_import.S3.BOOK_KEY, pending_sha256=info["pending_sha256"],
                    prompt_settings=settings)
    entries = merged["entries"]
    paragraphs = [[e["para"], e["text"]] for e in entries]
    baseline = dict(chapter=ch, run_id=run, fingerprint=fp, paragraphs=paragraphs,
                    sha256=review_text._digest(paragraphs), metadata=metadata)
    def register(cur):
        _, existing = review_store.register_review(cur, chapter_id(cur, ch), baseline)
        if settings is None and existing:
            metadata["prompt_settings"] = existing["prompt_settings"]
        return review_text.prepare_review(args.workspace, ch, run, fp, entries, metadata=metadata)

    path = s3_db.run_transaction(register, True)
    translations = dict(paragraphs)
    rechecked = {row["chunk_id"] for row in merged["qa_downgraded"]}
    for cid, rec in pending.items():
        if rec["chapter"] != ch:
            continue
        details = chunks.rows[cid].get("details")
        flags = details.get("meaning_check") if isinstance(details, dict) and cid not in rechecked else None
        for p in rec["paras"]:
            i = p["para"]
            reasons = (s3_checks.meaning_reasons(p["text"], translations[i]) if flags is None else
                       [f["reason"] for f in flags if f["para"] == i])
            for reason in reasons:
                if reason in REASONS:
                    print(f"meaning_check [{ch}-{i}] · {REASONS[reason]}")
    print(path)


def suggestions(ch, texts, old_texts):
    for i, text in texts.items():
        if old_texts[i] == text:
            continue
        before, after = [re.findall(r"\w+|[^\w\s]", s.casefold()) for s in (old_texts[i], text)]
        changes = [op for op in SequenceMatcher(None, before, after, autojunk=False).get_opcodes() if op[0] != "equal"]
        if len(changes) != 1:
            continue
        op, a, b, c, d = changes[0]
        if op != "replace" or b-a != 1 or d-c != 1 or not {before[a], after[c]} <= PRONOUNS:
            continue
        for j, other in texts.items():
            hit = re.search(rf"\b{re.escape(before[a])}\b", other, re.I)
            if i != j and hit:
                excerpt = other[max(0, hit.start()-35):hit.end()+35].replace("\n", " ")
                yield f"Gợi ý [{ch}-{i}] {before[a]} → {after[c]}, xem [{ch}-{j}] {excerpt}"


def save_chapter(args):
    ch = args.chapter
    baseline = review_text.load_baseline(args.workspace, ch)
    if baseline.get("metadata", {}).get("book_key") != s3_import.S3.BOOK_KEY:
        raise ValueError("Workspace không thuộc sách đang chọn.")
    path = review_text.review_path(args.workspace, ch)
    raw = path.read_bytes()
    texts = review_text.read_review(path, baseline)
    rev = review_text.read_review_revision(path)
    if set(args.flag) & set(args.unflag) or not set(args.flag + args.unflag) <= texts.keys():
        raise ValueError("ID gắn/bỏ cờ không hợp lệ hoặc xung đột.")
    errors = {}
    for item in args.error:
        num, _, code = item.partition("=")
        if not num.isdecimal() or int(num) not in texts or code not in ERROR_TYPES or int(num) in errors:
            raise ValueError(f"--error không hợp lệ: {item}")
        errors[int(num)] = code

    def save(cur):
        cid = chapter_id(cur, ch)
        review_store.verify_baseline(cur, cid, baseline)
        old = review_store.load_review(cur, cid)
        if rev != (old["revision"] if old else 0):
            raise ValueError("File review cũ, hãy đối chiếu revision.")
        previous = old["paragraphs"] if old else {}
        closed = old and old["status"] == "done"
        if closed and (not args.done or any(previous[i]["text"] != text for i, text in texts.items())):
            raise ValueError("Chương đã chốt.")
        progress = resolve_progress(old, list(texts), args.upto, args.done, args.force)
        mark = progress["read_upto"]
        changes = {}
        for i, text in texts.items():
            saved = previous.get(i, {})
            flag = (saved.get("flagged", False) or i in args.flag) and i not in args.unflag
            changes[i] = dict(text=text, flagged=flag or (args.done and i > mark),
                              error_type=errors.get(i, saved.get("error_type")))
        if closed:
            if (mark != old["read_upto"] or any(previous[i][k] != v for i, row in changes.items()
                                                for k, v in row.items())):
                raise ValueError("Chương đã chốt.")
            return rev, progress, []
        if path.read_bytes() != raw:
            raise ValueError("File review đã thay đổi trong khi lưu.")
        revision = review_store.persist_review(cur, cid, baseline, rev, changes, progress)
        machine = dict(baseline["paragraphs"])
        messages = [f"Cảnh báo [{ch}-{i}] đã sửa sau mốc {mark}." for i, text in texts.items()
                    if mark is not None and i > mark and text != machine[i]]
        messages.extend(suggestions(ch, texts, machine))
        return revision, progress, messages

    revision, progress, messages = s3_db.run_transaction(save, True)
    if revision != rev:
        if path.read_bytes() != raw:
            raise ValueError(f"SQL đã lưu revision {revision}, file vừa đổi; hãy đối chiếu revision.")
        lines = raw.splitlines(keepends=True)
        lines[1] = lines[1].replace(str(rev).encode(), str(revision).encode(), 1)
        with NamedTemporaryFile(dir=path.parent, delete=False) as out:
            temporary = Path(out.name)
            out.write(b"".join(lines))
        try:
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
    for message in messages:
        print(message)
    print(f"Chương {ch} · {progress['status']} · mốc {progress['read_upto']} · revision {revision}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    opening = commands.add_parser("open")
    saving = commands.add_parser("save")
    for command in (opening, saving):
        command.add_argument("--chapter", required=True, type=int)
        command.add_argument("--workspace", type=Path, default=ROOT / "output" / "review" / s3_import.S3.BOOK_KEY)
    opening.add_argument("--pending", required=True, nargs="+")
    opening.add_argument("--translated", required=True, nargs="+")
    opening.add_argument("--run")
    opening.add_argument("--run-fingerprint")
    saving.add_argument("--upto", type=int)
    saving.add_argument("--done", action="store_true")
    saving.add_argument("--force", action="store_true")
    for name in ("flag", "unflag"):
        saving.add_argument("--" + name, type=int, action="append", default=[])
    saving.add_argument("--error", action="append", default=[])
    args = parser.parse_args(argv)
    try:
        (open_chapter if args.command == "open" else save_chapter)(args)
    except (ValueError, OSError, s3_import.R.RunMismatch) as exc:
        print(f"DỪNG: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
