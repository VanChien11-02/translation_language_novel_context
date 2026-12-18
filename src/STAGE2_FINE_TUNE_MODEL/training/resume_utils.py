"""Lưu / tiếp tục train theo bước đã lưu: dấu vân tay dữ liệu + cấu hình, tìm checkpoint mới nhất.

Vì sao cần dấu vân tay: tiếp tục từ checkpoint chỉ đúng khi dữ liệu train, thứ tự (seed) và các siêu tham số GIỐNG HỆT lần đầu.
Nếu khác (đổi --styles, --train-chapters, --lr, bundle mới...), việc tiếp tục sẽ cho kết quả sai mà không báo lỗi, nên ta từ chối.
"""
import hashlib
import json
import os
import re

META_NAME = "resume_meta.json"
RESUME_KEYS = ("model", "styles", "train_chapters", "replay_frac", "seed", "epochs", "max_steps", "lr", "rank",
               "batch", "grad_accum", "max_seq", "packing", "init_adapter")


def fingerprint(texts, args, keys=RESUME_KEYS):
    h = hashlib.sha256()
    for t in texts:
        h.update(hashlib.sha256(t.encode("utf-8")).digest())
    return {"n_texts": len(texts), "texts_sha256": h.hexdigest(), "args": {k: args.get(k) for k in keys}}


def list_checkpoints(ckpt_dir):
    """[(step, đường dẫn)] tăng dần; chỉ tính thư mục checkpoint-N có trainer_state.json (đã ghi xong)."""
    out = []
    if os.path.isdir(ckpt_dir):
        for name in os.listdir(ckpt_dir):
            m = re.fullmatch(r"checkpoint-(\d+)", name)
            path = os.path.join(ckpt_dir, name)
            if m and os.path.isfile(os.path.join(path, "trainer_state.json")):
                out.append((int(m.group(1)), path))
    return sorted(out)


def latest_checkpoint(ckpt_dir):
    cps = list_checkpoints(ckpt_dir)
    return cps[-1] if cps else None


def write_meta(directory, payload):
    os.makedirs(directory, exist_ok=True)
    with open(os.path.join(directory, META_NAME), "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1, sort_keys=True)


def read_meta(directory_or_file):
    p = directory_or_file if directory_or_file.endswith(".json") else os.path.join(directory_or_file, META_NAME)
    if not os.path.isfile(p):
        return None
    return json.load(open(p, encoding="utf-8"))


def verify(saved, current):
    """(ok, danh sách khác biệt). saved/current là kết quả của fingerprint()."""
    if saved is None:
        return False, ["không có resume_meta.json cạnh checkpoint (không biết checkpoint được tạo với cấu hình nào)"]
    diffs = []
    if saved.get("n_texts") != current["n_texts"]:
        diffs.append(f"số mẫu train: {saved.get('n_texts')} -> {current['n_texts']}")
    if saved.get("texts_sha256") != current["texts_sha256"]:
        diffs.append("nội dung dữ liệu train khác (bundle, --styles hoặc --train-chapters đã đổi?)")
    for k in sorted(set(saved.get("args", {})) | set(current["args"])):
        if saved.get("args", {}).get(k) != current["args"].get(k):
            diffs.append(f"--{k.replace('_', '-')}: {saved.get('args', {}).get(k)!r} -> {current['args'].get(k)!r}")
    return not diffs, diffs


class ResumeError(Exception):
    pass


def resolve_resume(mode, ckpt_dir, fp, sync=None, hub_dest=None):
    """Quyết định tiếp tục từ đâu. Trả về đường dẫn checkpoint hoặc None (train từ đầu).
    mode: None | 'auto' | 'hub' | đường dẫn checkpoint-N. Ném ResumeError nếu cấu hình/dữ liệu khác lần đầu.
    PHẢI gọi TRƯỚC khi ghi resume_meta.json mới (nếu không sẽ tự so sánh với chính mình)."""
    if not mode:
        return None
    if mode == "hub":
        if sync is None:
            raise ResumeError("--resume hub cần --push-to-hub")
        got = sync.pull_latest(hub_dest)
        if not got:
            return None
        path, saved = got[0], read_meta(got[1])
    elif mode == "auto":
        cp = latest_checkpoint(ckpt_dir)
        if not cp:
            return None
        path, saved = cp[1], read_meta(ckpt_dir)
    else:
        path = mode
        saved = read_meta(os.path.dirname(os.path.abspath(path.rstrip("/\\"))))
        if not os.path.isdir(path):
            raise ResumeError(f"không thấy checkpoint {path}")
    ok, diffs = verify(saved, fp)
    if not ok:
        raise ResumeError("Không tiếp tục được vì cấu hình/dữ liệu khác lần đầu:\n  - " + "\n  - ".join(diffs))
    return path
