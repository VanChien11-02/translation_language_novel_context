"""
sync_shared.py - giữ MỘT bản chuẩn cho các file dùng chung (src/shared/*.py).

Bản chuẩn = các file .py nằm cạnh tool này (trừ test_*.py, _*.py và chính tool này).
Tool tìm mọi bản sao trùng tên trong repo rồi báo cáo bản nào lệch.

Lệnh (chạy trong src/shared):
    python sync_shared.py check              # báo cáo; exit code 1 nếu có bản sao bị lệch
    python sync_shared.py sync               # xem trước những gì sẽ ghi đè (KHÔNG ghi)
    python sync_shared.py sync --apply       # ghi đè bản chuẩn lên các bản sao bị lệch
    python sync_shared.py adopt pronoun_qa.py ..\\FINE-TUNE_MODEL\\pronoun_qa.py
                                             # nhận 1 file có sẵn làm bản chuẩn trong shared

Quy ước an toàn:
  - Thư mục drive_bundle (do step12 sinh ra) chỉ được BÁO CÁO, không bao giờ bị sửa,
    vì manifest.json ghi sẵn sha256 của template lúc đóng gói.
  - Thư mục legacy bị bỏ qua (thêm --include-legacy để xem).
  - sync mặc định chỉ xem trước; nên commit git trước khi --apply.
"""
import argparse
import difflib
import hashlib
import os
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKIP_DIRS = {".git", ".venv", "venv", "env", "__pycache__", "node_modules", ".idea", ".vscode"}
BUNDLE_DIRS = {"drive_bundle"}
LEGACY_DIRS = {"legacy"}
# Tên file thường được dùng chung: nếu chưa có trong shared thì gợi ý các bản sao tìm thấy
CANDIDATES = ("prompt_template.py", "pronoun_qa.py", "translation_qa.py", "train_utils.py")

IDENTICAL, EOL_ONLY, DIFFERENT = "identical", "eol_only", "different"


def shared_files():
    me = Path(__file__).name
    return sorted(p for p in HERE.glob("*.py")
                  if not p.name.startswith(("test_", "_")) and p.name != me)


def _normalize(data: bytes) -> bytes:
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    return data.replace(b"\r\n", b"\n")


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:8]


def classify(canon: bytes, other: bytes) -> str:
    if canon == other:
        return IDENTICAL
    return EOL_ONLY if _normalize(canon) == _normalize(other) else DIFFERENT


def diff_counts(canon: bytes, other: bytes):
    a = _normalize(canon).decode("utf-8", "replace").splitlines()
    b = _normalize(other).decode("utf-8", "replace").splitlines()
    add = rem = 0
    for line in difflib.unified_diff(a, b, lineterm="", n=0):
        if line.startswith("+") and not line.startswith("+++"):
            add += 1
        elif line.startswith("-") and not line.startswith("---"):
            rem += 1
    return add, rem


def find_copies(root: Path, names, include_legacy=False):
    """Trả về {tên: [(đường dẫn, kind)]}, kind = 'managed' | 'bundle'."""
    found = {n: [] for n in names}
    for dirpath, dirnames, filenames in os.walk(root):
        d = Path(dirpath)
        if d.resolve() == HERE:
            dirnames[:] = []
            continue
        dirnames[:] = [x for x in dirnames
                       if x not in SKIP_DIRS and (include_legacy or x not in LEGACY_DIRS)]
        for fn in filenames:
            if fn in found:
                kind = "bundle" if BUNDLE_DIRS & set(d.parts) else "managed"
                found[fn].append((d / fn, kind))
    return found


def _rel(p: Path, root: Path) -> str:
    try:
        return str(p.relative_to(root))
    except ValueError:
        return str(p)


def build_report(root: Path, include_legacy=False):
    """Danh sách bản ghi: dict(file, path, kind, status, add, rem) cho từng bản sao của file chuẩn."""
    files = shared_files()
    names = [f.name for f in files] + [c for c in CANDIDATES if c not in {f.name for f in files}]
    found = find_copies(root, names, include_legacy)
    rows, missing = [], {}
    for f in files:
        canon = f.read_bytes()
        for path, kind in found[f.name]:
            other = path.read_bytes()
            st = classify(canon, other)
            add, rem = diff_counts(canon, other) if st == DIFFERENT else (0, 0)
            rows.append(dict(file=f.name, path=path, kind=kind, status=st, add=add, rem=rem))
    for c in CANDIDATES:
        if c not in {f.name for f in files} and found.get(c):
            missing[c] = found[c]
    return files, rows, missing


def cmd_check(root, include_legacy):
    files, rows, missing = build_report(root, include_legacy)
    bad = 0
    for f in files:
        mine = [r for r in rows if r["file"] == f.name]
        print(f"{f.name}  (chuẩn sha {_sha(_normalize(f.read_bytes()))}, {len(f.read_text(encoding='utf-8-sig').splitlines())} dòng)")
        if not mine:
            print("    (không thấy bản sao nào)")
        for r in mine:
            rel = _rel(r["path"], root)
            if r["status"] == IDENTICAL:
                print(f"    [GIỐNG]   {rel}")
            elif r["status"] == EOL_ONLY:
                print(f"    [GIỐNG*]  {rel}   (chỉ khác kiểu xuống dòng/BOM)")
            elif r["kind"] == "bundle":
                print(f"    [BUNDLE]  {rel}   khác chuẩn (+{r['add']} -{r['rem']}); bản đóng gói, không tự sửa")
            else:
                bad += 1
                print(f"    [LỆCH]    {rel}   (+{r['add']} -{r['rem']} dòng so với chuẩn)")
    for name, copies in missing.items():
        print(f"{name}  CHƯA có trong shared. Các bản tìm thấy:")
        for path, kind in copies:
            data = path.read_bytes()
            lines = len(data.decode("utf-8", "replace").splitlines())
            print(f"    {_rel(path, root)}  ({lines} dòng, sha {_sha(_normalize(data))}, kind={kind})")
        print(f"    -> chọn bản đúng rồi: python sync_shared.py adopt {name} <đường dẫn>")
    print()
    print("Tất cả bản sao đều khớp bản chuẩn." if bad == 0 else f"Có {bad} bản sao bị lệch. Xem trước: python sync_shared.py sync")
    return 1 if bad else 0


def cmd_sync(root, include_legacy, apply):
    files, rows, _ = build_report(root, include_legacy)
    todo = [r for r in rows if r["kind"] == "managed" and r["status"] != IDENTICAL]
    if not todo:
        print("Không có bản sao nào cần ghi đè.")
        return 0
    for r in todo:
        src = HERE / r["file"]
        note = "chỉ khác xuống dòng" if r["status"] == EOL_ONLY else f"+{r['add']} -{r['rem']} dòng"
        print(f"{'GHI ĐÈ' if apply else 'SẼ GHI ĐÈ'}: {_rel(r['path'], root)}  ({note})")
        if apply:
            shutil.copyfile(src, r["path"])
    if not apply:
        print("\nChưa ghi gì. Thêm --apply để thực hiện (nên commit git trước).")
    else:
        print(f"\nĐã ghi đè {len(todo)} bản sao. Chạy lại 'check' để xác nhận.")
    return 0


def cmd_adopt(name, source, force):
    src = Path(source).resolve()
    if not src.is_file():
        print(f"Không thấy file: {src}")
        return 2
    if Path(name).name != name or not name.endswith(".py"):
        print("Tên file phải là *.py, không kèm thư mục.")
        return 2
    dst = HERE / name
    if dst.exists() and not force:
        print(f"{name} đã có trong shared. Dùng --force nếu muốn thay bằng {src}")
        return 2
    shutil.copyfile(src, dst)
    print(f"Đã nhận {src} -> {dst}")
    return 0


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    for n in ("check", "sync"):
        p = sub.add_parser(n)
        p.add_argument("--root", default=str(HERE.parent.parent), help="thư mục gốc để tìm bản sao (mặc định: gốc repo)")
        p.add_argument("--include-legacy", action="store_true")
        if n == "sync":
            p.add_argument("--apply", action="store_true")
    a = sub.add_parser("adopt")
    a.add_argument("name")
    a.add_argument("source")
    a.add_argument("--force", action="store_true")
    args = ap.parse_args(argv)
    if args.cmd in (None, "check"):
        root = Path(getattr(args, "root", HERE.parent.parent)).resolve()
        return cmd_check(root, getattr(args, "include_legacy", False))
    if args.cmd == "sync":
        return cmd_sync(Path(args.root).resolve(), args.include_legacy, args.apply)
    return cmd_adopt(args.name, args.source, args.force)


if __name__ == "__main__":
    sys.exit(main())
