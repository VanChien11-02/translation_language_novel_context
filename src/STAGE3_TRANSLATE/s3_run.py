"""s3_run.py - ĐỊNH DANH MỘT LẦN CHẠY dịch (S3-01): run_manifest.json + run_fingerprint.

Vì sao cần: chunk_id chỉ dựa vào (chương, phạm vi đoạn, băm nguồn) nên KHÔNG đổi khi bạn sửa rule / glossary / adapter. Nếu dịch lại vào thư mục
cũ, các chunk `ok` từ lần trước bị bỏ qua và bản dịch theo ngữ cảnh cũ nằm lại mà không báo gì. Giải pháp (thiết kế rút gọn):
  - Mỗi THƯ MỤC KẾT QUẢ có một run_manifest.json ghi định danh của lần chạy: adapter (băm trọng số), model, template, cấu hình giải mã / kiểm tra...
  - Chạy lại vào thư mục đã có manifest mà định danh khác -> DỪNG và liệt kê điểm khác; hãy dùng thư mục mới.
  - Mỗi dòng kết quả mang run_fingerprint, context_hash, source_sha; resume / import / merge chỉ nhận dòng khớp (xem s3_validate.py).
Fingerprint tính MỘT lần mỗi lần chạy, trước khi nạp model (băm adapter đọc file một lần).
"""
import glob
import hashlib
import json
import os
import re
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, is_dataclass
from datetime import datetime, timezone

import s3_common as C

RUN_MANIFEST = "run_manifest.json"
ENGINE_VERSION = "2"          # tăng khi đổi cách dịch / thử lại / kiểm tra làm ĐẦU RA có thể thay đổi
_ADAPTER_FILE = re.compile(r"^(adapter_model\.(safetensors|bin)|adapter_config\.json)$")


class RunMismatch(RuntimeError):
    """Thư mục kết quả đã thuộc về một lần chạy khác (adapter / cấu hình / template khác), hoặc nhiều lần chạy bị trộn."""


# ------------------------------------------------------------------ băm ổn định
def _default(o):
    if isinstance(o, (set, frozenset)):
        return sorted(o)
    if is_dataclass(o) and not isinstance(o, type):
        return asdict(o)
    raise TypeError(f"không tuần tự hóa được {type(o).__name__}")


def canonical_json(obj):
    """JSON ổn định để băm: UTF-8 (không escape), khóa sắp xếp, không khoảng trắng thừa, tập hợp -> danh sách đã sắp."""
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=_default)


def sha256_json(obj):
    return C.sha256_text(canonical_json(obj))


def adapter_digest(adapter_dir, *, file_hashes=None):
    """Băm adapter: SHA-256 của (tên file, SHA-256 nội dung) của adapter_model.safetensors|bin và adapter_config.json, theo thứ tự tên.
    Không dùng tên thư mục làm định danh. Thiếu file trọng số -> FileNotFoundError."""
    if not os.path.isdir(adapter_dir):
        raise FileNotFoundError(f"không thấy thư mục adapter: {adapter_dir}")
    names = sorted(f for f in os.listdir(adapter_dir) if _ADAPTER_FILE.match(f))
    if not any(n.startswith("adapter_model.") for n in names):
        raise FileNotFoundError(f"{adapter_dir} không có adapter_model.safetensors / adapter_model.bin")
    h = hashlib.sha256()
    for n in names:
        sha = C.sha256_file(os.path.join(adapter_dir, n))
        if file_hashes is not None:
            file_hashes[n] = sha
        h.update(n.encode("utf-8") + b"\0" + sha.encode("ascii") + b"\0")
    return h.hexdigest()


def build_identity(*, preset, family, base_model, template_version, template_sha256, para_mode_sha256, adapter_digest, config,
                   compat_mode="strict"):
    """Định danh của lần chạy. `config` là dict hiệu lực (budget, max_seq, ban_cjk, thử lại, ngưỡng kiểm tra...); được chuẩn hóa qua canonical_json."""
    return dict(engine_version=ENGINE_VERSION, preset=preset, family=family, base_model=base_model, template_version=template_version,
                template_sha256=template_sha256, para_mode_sha256=para_mode_sha256, adapter_digest=adapter_digest,
                compat_mode=compat_mode, config=json.loads(canonical_json(config)))


def fingerprint(identity):
    return sha256_json(identity)[:32]


def diff_identity(old, new):
    """Các khóa khác nhau giữa hai định danh, config được khai triển một cấp ('config.max_seq')."""
    out = []
    for k in sorted(set(old) | set(new)):
        if k == "config":
            for ck in sorted(set(old.get(k) or {}) | set(new.get(k) or {})):
                if (old.get(k) or {}).get(ck) != (new.get(k) or {}).get(ck):
                    out.append(f"config.{ck}")
        elif old.get(k) != new.get(k):
            out.append(k)
    return out


# ------------------------------------------------------------------ run_manifest.json
def manifest_path(run_dir):
    return os.path.join(run_dir, RUN_MANIFEST)


def load_manifest(run_dir):
    p = manifest_path(run_dir)
    if not os.path.exists(p):
        return None
    try:
        with open(p, encoding="utf-8") as f:
            m = json.load(f)
    except (OSError, json.JSONDecodeError) as e:
        raise RunMismatch(f"{p} bị hỏng ({e}); không tự ghi đè, hãy dùng thư mục kết quả mới")
    if not isinstance(m, dict) or run_key(m) is None:
        raise RunMismatch(f"{p} thiếu run_id / run_fingerprint; hãy dùng thư mục kết quả mới")
    return m


def _write(run_dir, manifest):
    os.makedirs(run_dir, exist_ok=True)
    tmp = manifest_path(run_dir) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    os.replace(tmp, manifest_path(run_dir))                              # ghi nguyên tử: phiên bị ngắt không để lại manifest dở


def setup_run(run_dir, identity, run_id=None, now=None, *, adapter_sha256=None, compatibility=None):
    """Tạo run_manifest.json hoặc kiểm tra định danh của lần chạy hiện có."""
    fp, now = fingerprint(identity), now or C.utcnow()
    cur = load_manifest(run_dir)
    if cur is None:
        if run_id is None:
            run_id = os.path.basename(os.path.abspath(run_dir))
        if not _present_text(run_id):
            raise RunMismatch("run_id phải là tên không rỗng")
        manifest = dict(run_id=run_id, run_fingerprint=fp, identity=identity, created_at=now)
        if adapter_sha256:
            manifest["adapter_sha256"] = adapter_sha256
        if compatibility is not None:
            manifest["compatibility"] = compatibility
        _write(run_dir, manifest)
        return manifest
    if cur["run_fingerprint"] != fp:
        diffs = diff_identity(cur.get("identity") or {}, identity)
        raise RunMismatch(f"thư mục {run_dir} thuộc lần chạy khác (run_id={cur.get('run_id')}). Khác ở: {', '.join(diffs) or 'không rõ'}. "
                          "Hãy dịch ra THƯ MỤC MỚI để không trộn kết quả cũ với mới.")
    if run_id is not None and run_id != cur["run_id"]:
        raise RunMismatch(f"thư mục {run_dir} có run_id={cur['run_id']!r}, khác --run-id={run_id!r}")
    changed = False
    if adapter_sha256:
        previous = cur.get("adapter_sha256")
        if previous and previous != adapter_sha256:
            raise RunMismatch(f"{manifest_path(run_dir)} có adapter_sha256 không khớp trọng số")
        if not previous:
            cur["adapter_sha256"] = adapter_sha256
            changed = True
    if compatibility is not None:
        previous = cur.get("compatibility")
        if previous is not None:
            keys = ("override_reason", "bundle_sha256", "adapter_bundle_sha256")
            if any(previous.get(field) != compatibility.get(field) for field in keys):
                raise RunMismatch("căn cứ tương thích hoặc lý do override của run đã thay đổi. Dùng thư mục run mới")
            compatibility = dict(compatibility, missing=sorted(set(previous["missing"]) | set(compatibility["missing"])))
        if previous != compatibility:
            cur["compatibility"] = compatibility
            changed = True
    if changed:
        _write(run_dir, cur)
    return cur


def _present_text(value):
    return isinstance(value, str) and bool(value.strip())


def run_key(row):
    pair = row.get("run_id"), row.get("run_fingerprint")
    return pair if all(map(_present_text, pair)) else None


def read_rows(paths):
    """Giữ đường dẫn và thứ tự dòng, kể cả các lần thử cùng chunk_id."""
    return [(path, row) for path in paths for row in C.read_jsonl(path, tolerant=True)[0]
            if isinstance(row, dict) and _present_text(row.get("chunk_id"))]


def _written_at(row):
    value = row.get("written_at")
    if not isinstance(value, str):
        return None
    try:
        ts = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return ts.astimezone(timezone.utc) if ts.tzinfo else ts.replace(tzinfo=timezone.utc)


def _candidate_report(groups, manifests, show_full_fp=False):
    lines = []
    for run_id, fp in sorted(groups.keys() | manifests):
        rows = groups.get((run_id, fp), [])
        chunks = {r["chunk_id"] for r in rows if r.get("kind") != "title"}
        chapters = ", ".join(map(str, sorted({r["chapter"] for r in rows if isinstance(r.get("chapter"), int)}))) or "-"
        times = [ts for r in rows if (ts := _written_at(r)) is not None]
        period = f"{min(times).isoformat()} .. {max(times).isoformat()} ({len(times)}/{len(rows)} dòng)" if times else "không rõ"
        # Khi ID trùng và cần truyền fingerprint, hiện luôn giá trị đầy đủ để có thể sao chép vào CLI.
        fingerprint = fp[:16] + ("…" if len(fp) > 16 else "")
        if len(fp) > 16 and (show_full_fp or sum(key[0] == run_id for key in groups.keys() | manifests) > 1):
            fingerprint += f" (--run-fingerprint {fp})"
        lines.append(f"  run_id={run_id!r}, fingerprint={fingerprint}, {len(rows)} dòng, {len(chunks)} chunk, chương {chapters}, thời điểm {period}")
    return "\n".join(lines)


def choose_run(records, paths, *, run_id=None, fingerprint=None, allow_unmanifested=False, require_flags=False):
    """Chọn một cặp định danh trước khi gom. Trả về cặp, nguồn định danh và manifest đã chọn."""
    directories = {os.path.abspath(p if os.path.isdir(p) else os.path.dirname(p)) for p in paths}
    manifests = defaultdict(list)
    for path in sorted(directories):
        manifest = load_manifest(path)
        if manifest is not None:
            manifests[run_key(manifest)].append(manifest)
    groups = defaultdict(list)
    for _, row in records:
        groups[run_key(row)].append(row)
    candidates = manifests.keys() or (groups.keys() - {None})
    matched = {pair for pair in candidates if (run_id is None or pair[0] == run_id) and (fingerprint is None or pair[1] == fingerprint)}

    def stop(reason):
        report = _candidate_report({key: rows for key, rows in groups.items() if key is not None}, manifests.keys(),
                                   show_full_fp=require_flags and not manifests)
        if groups.get(None):
            report += f"\n  legacy: {len(groups[None])} dòng thiếu run_id / run_fingerprint"
        raise RunMismatch(f"{reason}. Chọn bằng --run và --run-fingerprint khi cần.\n{report}".rstrip())

    explicit = run_id is not None or fingerprint is not None
    if not manifests and require_flags and not (_present_text(run_id) and _present_text(fingerprint)):
        stop("thiếu run_manifest.json, cần cả --run và --run-fingerprint")
    if len(matched) > 1:
        stop("có nhiều run phù hợp, chỉ nhập / ghép MỘT run")
    if explicit and not matched:
        stop("không có run khớp lựa chọn tường minh")
    if matched:
        key = next(iter(matched))
        if manifests:
            copies = manifests[key]
            chosen = dict(copies[0])
            for field in ("identity", "adapter_sha256"):
                for copy in copies:
                    value = copy.get(field)
                    if value and chosen.get(field) and value != chosen[field]:
                        raise RunMismatch(f"các manifest của {key[0]!r} có {field} khác nhau. Chỉ truyền một nguồn kết quả cho run này")
                    if value:
                        chosen[field] = value
            return key, "manifest", chosen
        if explicit:
            return key, "flags", None
        if allow_unmanifested:
            return key, "rows", None
    elif allow_unmanifested:
        for field in ("run_id", "run_fingerprint"):
            if len({r[field] for r in groups.get(None, []) if _present_text(r.get(field))}) > 1:
                stop(f"các dòng legacy có {field} mâu thuẫn")
        return None, "legacy", None
    stop("thiếu run_manifest.json hoặc lựa chọn run tường minh")


def find_title_files(specs):
    """Tìm file kết quả dịch tiêu đề trong thư mục, mẫu glob hoặc cạnh file chunk đã chọn."""
    found = set()
    for spec in specs or []:
        if os.path.isdir(spec):
            found.update(glob.glob(os.path.join(spec, "translated_titles_ch*.jsonl")))
            continue
        for path in (glob.glob(spec) if any(c in spec for c in "*?[") else [spec]):
            base = os.path.basename(path)
            sibling = os.path.join(os.path.dirname(path), base.replace("translated_chunks_", "translated_titles_", 1))
            for candidate in (path, sibling):
                if os.path.basename(candidate).startswith("translated_titles_") and os.path.exists(candidate):
                    found.add(candidate)
    return sorted(os.path.abspath(p) for p in found)


def require_strict_run(records, key, manifest):
    """Kiểm tra dòng thô của run đã chọn trước khi dòng cuối có thể che một dòng cũ."""
    if key is None:
        raise RunMismatch("thiếu run strict có compat_mode. Hãy dịch lại ở chế độ strict")
    if manifest is not None:
        identity = manifest.get("identity")
        if not isinstance(identity, dict) or identity.get("compat_mode") != "strict":
            raise RunMismatch("run_manifest.json thiếu compat_mode=strict. Hãy dịch lại ở chế độ strict")
        if fingerprint(identity) != key[1]:
            raise RunMismatch("run_manifest.json có fingerprint không khớp identity")
        compat = manifest.get("compatibility", {})
        if not isinstance(compat, dict) or compat.get("missing") or compat.get("override_reason"):
            raise RunMismatch("run_manifest.json có bằng chứng thiếu hoặc override mâu thuẫn với compat_mode=strict")
    identity = (manifest or {}).get("identity", {})
    metadata_label = (manifest or {}).get("compatibility", {}).get("adapter_evidence")
    if identity.get("adapter_evidence") and metadata_label not in (None, identity["adapter_evidence"]):
        raise RunMismatch("adapter_evidence mâu thuẫn trong manifest")
    declared = identity.get("adapter_evidence") or metadata_label
    expected = (declared, identity.get("attestation_sha256")) if manifest else None
    if identity.get("adapter_evidence") != "attested" and declared == "attested":
        raise RunMismatch("adapter_evidence attested thiếu identity đã băm")
    for path, row in records:
        if run_key(row) != key:
            continue
        if row.get("compat_mode") != "strict" or row.get("compat_override_reason"):
            raise RunMismatch(f"{path}: chunk {row['chunk_id']} thiếu compat_mode=strict. Hãy dịch lại ở chế độ strict")
        evidence = row.get("adapter_evidence"), row.get("attestation_sha256")
        if expected is None:
            expected = evidence
        if evidence != expected and not (evidence == (None, None) and manifest and expected == ("train_recorded", None)):
            raise RunMismatch(f"{path}: adapter_evidence không nhất quán")
    label, sha = expected or (None, None)
    if label == "attested" and isinstance(sha, str) and re.fullmatch(r"[0-9a-f]{64}", sha):
        return dict(adapter_evidence=label, attestation_sha256=sha)
    if label in (None, "train_recorded", "unverified") and sha is None:
        return dict(adapter_evidence=label or "unknown")
    raise RunMismatch("adapter_evidence hoặc attestation_sha256 không hợp lệ")


def compatibility_info(rows, manifest=None):
    identity = (manifest or {}).get("identity") or {}
    meta = (manifest or {}).get("compatibility") or {}
    manifest_mode = identity.get("compat_mode") if isinstance(identity, dict) else None
    mode_values = [row.get("compat_mode") for row in rows]
    if manifest_mode is not None:
        mode_values.append(manifest_mode)
    reasons = [row.get("compat_override_reason") for row in rows]
    if isinstance(meta, dict):
        reasons.append(meta.get("override_reason"))
    reasons = sorted({" ".join(reason.split()) for reason in reasons if _present_text(reason)})
    if "experimental" in mode_values or reasons:
        return "experimental", reasons
    if mode_values and all(mode == "strict" for mode in mode_values):
        return "strict", []
    return "legacy", []


@dataclass
class SelectedRows:
    rows: dict
    paths: dict
    ignored: Counter
    warnings: list
    rejected: dict


def select_rows(records, key, *, trust_legacy=False, preview=False):
    """Lấy dòng cuối của từng file trong run, rồi đối chiếu các bản sao."""
    exact, legacy = defaultdict(dict), defaultdict(dict)
    selected = SelectedRows({}, {}, Counter(), [], {})
    for path, row in records:
        pair = run_key(row)
        cid = row["chunk_id"]
        if pair is not None and pair == key:
            exact[cid][path] = row
        elif pair is not None:
            selected.ignored["other_run"] += 1
        else:
            compatible = key is None or all(got == want or got is None or (isinstance(got, str) and not got.strip())
                                            for got, want in zip((row.get("run_id"), row.get("run_fingerprint")), key))
            if compatible and (trust_legacy or (preview and key is None)):
                legacy[cid][path] = row
            else:
                selected.ignored["legacy_unverified"] += 1
                if compatible:
                    selected.rejected[cid] = "legacy_unverified"

    for cid, copies in (legacy | exact).items():
        path = max(copies)
        row = copies[path]
        if any(other != row for other in copies.values()):
            message = f"chunk {cid} xung đột giữa các file: {', '.join(sorted(copies))}"
            if not preview:
                raise RunMismatch(f"{message}. Chỉ truyền một nguồn kết quả cho run này, ví dụ bản Drive hoặc bản local")
            times = {name: _written_at(value) for name, value in copies.items()}
            if all(ts is not None for ts in times.values()):
                path = max(copies, key=lambda name: (times[name], name))
                row = copies[path]
            selected.warnings.append(f"{message}; xem trước dùng {path}")
        selected.rows[cid] = row
        selected.paths[cid] = path
        selected.rejected.pop(cid, None)
    return selected
