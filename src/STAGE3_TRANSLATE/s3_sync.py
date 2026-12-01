"""s3_sync.py - chuyển (copy / sync / move) file hoặc thư mục giữa máy local và Google Drive.

Mặc định hai gốc dự án:
  local : E:\\app\\translation_language_novel_context
  drive : G:\\My Drive\\Colab_Notebooks\\AI_translation

Hỗ trợ cả hai chiều:
  - Đẩy từ local lên Drive (mặc định, hoặc chỉ định rõ --src / --target).
  - Kéo từ Drive về local (dùng --reverse / -r, hoặc đảo --src và --target).

Ví dụ (chạy trên một dòng để dùng được ở cả PowerShell và CMD):
  # Đẩy một thư mục cụ thể lên Drive/prepare
  python s3_sync.py --package out_ch92_100 --is_folder 1 --src E:\\app\\translation_language_novel_context\\data\\out --target "G:\\My Drive\\Colab_Notebooks\\AI_translation\\prepare"

  # Đẩy file đơn lẻ lên Drive (dùng đường dẫn tương đối theo gốc mặc định)
  python s3_sync.py --package pending_chunks_ch91.jsonl --is_folder 0 --src data\\out --target prepare

  # Kéo kết quả từ Drive về local (chiều ngược lại)
  python s3_sync.py --reverse --package runs --is_folder 1 --target output

  # Xem trước các thao tác mà không ghi thật
  python s3_sync.py --package STAGE3_TRANSLATE --src src --dry-run
"""
import argparse
import fnmatch
import hashlib
import os
import shutil
import sys
import time
from dataclasses import dataclass, field

DEFAULT_LOCAL_ROOT = r"E:\app\translation_language_novel_context"
DEFAULT_DRIVE_ROOT = r"G:\My Drive\Colab_Notebooks\AI_translation"
DEFAULT_EXCLUDES = (
    "__pycache__",
    ".ipynb_checkpoints",
    "*.pyc",
    "*.pyo",
    "Thumbs.db",
    ".DS_Store",
    "desktop.ini",
)
MTIME_TOLERANCE_SEC = 2.0


@dataclass
class SyncStats:
    copied_files: int = 0
    skipped_files: int = 0
    deleted_files: int = 0
    bytes_copied: int = 0
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def parse_bool_flag(val):
    """Chuyển chuỗi 1/0, true/false, yes/no thành bool cho --is_folder."""
    if isinstance(val, bool):
        return val
    s = str(val).strip().lower()
    if s in {"1", "true", "yes", "y"}:
        return True
    if s in {"0", "false", "no", "n"}:
        return False
    raise argparse.ArgumentTypeError(f"giá trị không hợp lệ: {val!r} (dùng 1 hoặc 0)")


def normalize_package_name(pkg):
    """Chuẩn hóa tên file/thư mục gói và chặn đường dẫn rỗng hoặc leo cấp '..'."""
    clean = str(pkg).strip().rstrip("\\/")
    if not clean or clean in {".", ".."}:
        raise ValueError(f"tên --package không hợp lệ: {pkg!r}")
    if os.path.isabs(clean) or os.path.splitdrive(clean)[0]:
        raise ValueError(f"--package phải là tên hoặc đường dẫn tương đối trong --src: {pkg!r}")
    parts = [p for p in clean.replace("\\", "/").split("/") if p]
    if not parts or any(p in {".", ".."} for p in parts):
        raise ValueError(f"--package không hợp lệ: {pkg!r}")
    return os.path.join(*parts)


def _resolve_dir(arg, default_root, prefer_cwd=False):
    if arg is None:
        return os.path.normpath(default_root)
    raw = str(arg).strip()
    if not raw:
        return os.path.normpath(default_root)
    if os.path.isabs(raw) or os.path.splitdrive(raw)[0]:
        return os.path.normpath(raw)
    if raw.startswith((".", "..")):
        return os.path.abspath(raw)
    if prefer_cwd and os.path.exists(os.path.abspath(raw)):
        return os.path.abspath(raw)
    return os.path.normpath(os.path.join(default_root, raw))


def resolve_roots(
    src_arg,
    target_arg,
    reverse=False,
    local_root=DEFAULT_LOCAL_ROOT,
    drive_root=DEFAULT_DRIVE_ROOT,
):
    """Xác định thư mục gốc nguồn/đích theo chiều truyền (local <-> Drive)."""
    src_base = drive_root if reverse else local_root
    dst_base = local_root if reverse else drive_root
    src_dir = _resolve_dir(src_arg, src_base, prefer_cwd=True)
    dst_dir = _resolve_dir(target_arg, dst_base, prefer_cwd=False)
    return src_dir, dst_dir


def check_drive_available(path):
    """Đảm bảo ổ đĩa đích (ví dụ G:\\ của Google Drive) đang tồn tại trước khi tạo thư mục."""
    drive, _ = os.path.splitdrive(os.path.abspath(path))
    if drive:
        root = drive + os.sep
        if not os.path.exists(root):
            raise FileNotFoundError(
                f"Không tìm thấy ổ đĩa {root} (Google Drive chưa mở hoặc chưa gắn ổ đĩa)."
            )


def _norm_case(path):
    return os.path.normcase(os.path.abspath(path))


def _is_subpath(child, parent):
    c = _norm_case(child)
    p = _norm_case(parent)
    try:
        return os.path.commonpath([c, p]) == p and c != p
    except ValueError:
        return False


def is_excluded(rel_path, name, patterns):
    """Kiểm tra tên file/thư mục hoặc đường dẫn tương đối có khớp danh sách loại trừ không."""
    if not patterns:
        return False
    rel_posix = rel_path.replace("\\", "/")
    for pat in patterns:
        if fnmatch.fnmatch(name, pat) or fnmatch.fnmatch(rel_posix, pat):
            return True
    return False


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def compare_files(src_file, dst_file, use_checksum=False, mtime_tol=MTIME_TOLERANCE_SEC):
    """So sánh hai file: trả về 'missing' | 'same' | 'size_diff' | 'src_newer' | 'dst_newer' | 'hash_diff'."""
    if not os.path.exists(dst_file):
        return "missing"
    if os.path.isdir(dst_file):
        return "type_mismatch"
    s_stat = os.stat(src_file)
    d_stat = os.stat(dst_file)
    if s_stat.st_size != d_stat.st_size:
        return "size_diff"
    if use_checksum:
        return "same" if sha256_file(src_file) == sha256_file(dst_file) else "hash_diff"
    diff = s_stat.st_mtime - d_stat.st_mtime
    if abs(diff) <= mtime_tol:
        return "same"
    return "src_newer" if diff > mtime_tol else "dst_newer"


def should_copy_file(status, if_exists):
    """Quyết định hành động ('copy' | 'skip' | 'warn_skip' | 'error') dựa trên trạng thái file và chính sách."""
    if status == "missing":
        return "copy"
    if status == "type_mismatch":
        return "error"
    if if_exists == "fail":
        return "error"
    if if_exists == "skip":
        return "skip"
    if if_exists == "overwrite":
        return "copy"
    # if_exists == "update"
    if status == "same":
        return "skip"
    if status == "dst_newer":
        return "warn_skip"
    return "copy"


def copy_one_file(src_file, dst_file, dry_run=False, verify=False):
    """Sao chép 1 file an toàn sang đích (phù hợp với ổ ảo Google Drive) và kiểm tra kích thước."""
    size = os.path.getsize(src_file)
    if dry_run:
        return size
    parent = os.path.dirname(os.path.abspath(dst_file))
    if parent:
        os.makedirs(parent, exist_ok=True)
    shutil.copyfile(src_file, dst_file)
    try:
        shutil.copystat(src_file, dst_file)
    except OSError:
        # Google Drive for Desktop đôi khi chặn đặt metadata mở rộng nhưng nội dung đã ghi đủ.
        pass
    dst_size = os.path.getsize(dst_file)
    if dst_size != size:
        raise IOError(f"Kích thước sau khi chép không khớp ({dst_size} != {size}): {dst_file}")
    if verify and sha256_file(src_file) != sha256_file(dst_file):
        raise IOError(f"SHA-256 sau khi chép không khớp: {dst_file}")
    return size


def _remove_empty_dirs(root_dir):
    for cur, dirs, files in os.walk(root_dir, topdown=False):
        if not dirs and not files:
            try:
                os.rmdir(cur)
            except OSError:
                pass
        else:
            try:
                if not os.listdir(cur):
                    os.rmdir(cur)
            except OSError:
                pass


def _format_bytes(n):
    units = ("B", "KB", "MB", "GB", "TB")
    val = float(n)
    for u in units:
        if val < 1024.0 or u == units[-1]:
            return f"{int(val)} {u}" if u == "B" else f"{val:.2f} {u}"
        val /= 1024.0
    return f"{n} B"


def sync_package(
    src_path,
    dst_path,
    *,
    is_folder=None,
    if_exists="update",
    mode="copy",
    excludes=DEFAULT_EXCLUDES,
    verify=False,
    checksum=False,
    delete_extra=False,
    dry_run=False,
    verbose=False,
    logger=print,
):
    """Thực hiện đồng bộ 1 file hoặc 1 thư mục từ src_path sang dst_path."""
    if not os.path.exists(src_path):
        raise FileNotFoundError(f"Không tìm thấy nguồn: {src_path}")

    actual_is_dir = os.path.isdir(src_path)
    if is_folder is not None and bool(is_folder) != actual_is_dir:
        expected = "thư mục (--is_folder 1)" if is_folder else "file (--is_folder 0)"
        actual = "thư mục" if actual_is_dir else "file"
        raise ValueError(f"Sai loại nguồn: {src_path} là {actual}, nhưng yêu cầu {expected}")

    if _norm_case(src_path) == _norm_case(dst_path):
        raise ValueError(f"Nguồn và đích trùng nhau: {src_path}")
    if actual_is_dir and _is_subpath(dst_path, src_path):
        raise ValueError(f"Đích nằm bên trong nguồn (sẽ gây lặp vô hạn): {dst_path}")
    if actual_is_dir and mode == "move" and _is_subpath(src_path, dst_path):
        raise ValueError(f"Không thể move nguồn nằm bên trong đích: {src_path}")

    check_drive_available(dst_path)

    stats = SyncStats()
    moved_src_files = []

    if not actual_is_dir:
        if os.path.isdir(dst_path):
            raise IsADirectoryError(f"Đích đang là thư mục trong khi nguồn là file: {dst_path}")
        status = compare_files(src_path, dst_path, use_checksum=checksum)
        action = should_copy_file(status, if_exists)
        if action == "error":
            raise FileExistsError(f"Đích đã tồn tại ({status}): {dst_path}")
        if action == "warn_skip":
            msg = f"Bỏ qua vì file đích mới hơn file nguồn (dùng --if-exists overwrite để ghi đè): {dst_path}"
            stats.warnings.append(msg)
            stats.skipped_files += 1
            if verbose:
                logger(f"  [WARN] {msg}")
        elif action == "skip":
            stats.skipped_files += 1
            if verbose:
                logger(f"  [SKIP] {dst_path}")
        else:
            nbytes = copy_one_file(src_path, dst_path, dry_run=dry_run, verify=verify)
            stats.copied_files += 1
            stats.bytes_copied += nbytes
            moved_src_files.append(src_path)
            if verbose:
                tag = "DRY-COPY" if dry_run else "COPY"
                logger(f"  [{tag}] {src_path} -> {dst_path} ({_format_bytes(nbytes)})")

        if mode == "move" and not dry_run and not stats.errors and action in {"copy", "skip"}:
            os.remove(src_path)
        return stats

    # Xử lý thư mục
    if os.path.exists(dst_path) and not os.path.isdir(dst_path):
        raise NotADirectoryError(f"Đích đang là file trong khi nguồn là thư mục: {dst_path}")
    if if_exists == "fail" and os.path.exists(dst_path):
        raise FileExistsError(f"Thư mục đích đã tồn tại: {dst_path}")

    if not dry_run:
        os.makedirs(dst_path, exist_ok=True)

    expected_rel_files = set()
    for cur_root, dirs, files in os.walk(src_path):
        rel_dir = os.path.relpath(cur_root, src_path)
        rel_dir = "" if rel_dir == "." else rel_dir

        # Lọc các thư mục bị loại trừ ngay tại chỗ để không đi sâu vào
        kept_dirs = []
        for d in dirs:
            rel_d = os.path.join(rel_dir, d) if rel_dir else d
            if not is_excluded(rel_d, d, excludes):
                kept_dirs.append(d)
        dirs[:] = kept_dirs

        dst_cur_dir = os.path.join(dst_path, rel_dir) if rel_dir else dst_path
        if not dry_run:
            os.makedirs(dst_cur_dir, exist_ok=True)

        for fname in files:
            rel_f = os.path.join(rel_dir, fname) if rel_dir else fname
            if is_excluded(rel_f, fname, excludes):
                continue
            expected_rel_files.add(os.path.normcase(rel_f))
            s_file = os.path.join(cur_root, fname)
            d_file = os.path.join(dst_cur_dir, fname)
            try:
                status = compare_files(s_file, d_file, use_checksum=checksum)
                action = should_copy_file(status, if_exists)
                if action == "error":
                    stats.errors.append(f"Xung đột tại đích ({status}): {d_file}")
                    continue
                if action == "warn_skip":
                    msg = f"Đích mới hơn nguồn, bỏ qua: {rel_f}"
                    stats.warnings.append(msg)
                    stats.skipped_files += 1
                    if verbose:
                        logger(f"  [WARN] {msg}")
                    continue
                if action == "skip":
                    stats.skipped_files += 1
                    if mode == "move":
                        moved_src_files.append(s_file)
                    if verbose:
                        logger(f"  [SKIP] {rel_f}")
                    continue

                nbytes = copy_one_file(s_file, d_file, dry_run=dry_run, verify=verify)
                stats.copied_files += 1
                stats.bytes_copied += nbytes
                if mode == "move":
                    moved_src_files.append(s_file)
                if verbose:
                    tag = "DRY-COPY" if dry_run else "COPY"
                    logger(f"  [{tag}] {rel_f} ({_format_bytes(nbytes)})")
            except OSError as exc:
                stats.errors.append(f"Lỗi chép {rel_f}: {exc}")

    if delete_extra and os.path.isdir(dst_path):
        for cur_root, dirs, files in os.walk(dst_path, topdown=False):
            rel_dir = os.path.relpath(cur_root, dst_path)
            rel_dir = "" if rel_dir == "." else rel_dir
            for fname in files:
                rel_f = os.path.join(rel_dir, fname) if rel_dir else fname
                if is_excluded(rel_f, fname, excludes):
                    continue
                if os.path.normcase(rel_f) not in expected_rel_files:
                    extra_file = os.path.join(cur_root, fname)
                    if not dry_run:
                        os.remove(extra_file)
                    stats.deleted_files += 1
                    if verbose:
                        tag = "DRY-DEL" if dry_run else "DEL"
                        logger(f"  [{tag}] {rel_f}")
            for d in dirs:
                d_full = os.path.join(cur_root, d)
                if not dry_run:
                    try:
                        if not os.listdir(d_full):
                            os.rmdir(d_full)
                    except OSError:
                        pass

    if mode == "move" and not dry_run and not stats.errors:
        for s_file in moved_src_files:
            if os.path.exists(s_file):
                os.remove(s_file)
        _remove_empty_dirs(src_path)

    return stats


def build_parser():
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument(
        "--package",
        nargs="+",
        required=True,
        help="Tên (hoặc đường dẫn tương đối trong --src) của file/thư mục cần chuyển; hỗ trợ truyền nhiều tên.",
    )
    ap.add_argument(
        "--is_folder",
        "--is-folder",
        dest="is_folder",
        type=parse_bool_flag,
        default=None,
        help="1 nếu là thư mục, 0 nếu là file. Bỏ qua để tự nhận diện từ nguồn.",
    )
    ap.add_argument(
        "--src",
        nargs="+",
        default=None,
        help=f"Thư mục chứa nguồn (mặc định: {DEFAULT_LOCAL_ROOT}, hoặc Drive nếu dùng --reverse).",
    )
    ap.add_argument(
        "--target",
        nargs="+",
        default=None,
        help=f"Thư mục đích nhận gói (mặc định: {DEFAULT_DRIVE_ROOT}, hoặc local nếu dùng --reverse).",
    )
    ap.add_argument(
        "-r",
        "--reverse",
        action="store_true",
        help="Đảo chiều mặc định sang Drive -> Local (khi bỏ qua hoặc truyền đường dẫn tương đối cho --src/--target).",
    )
    ap.add_argument(
        "--mode",
        choices=("copy", "move"),
        default="copy",
        help="copy (mặc định, giữ lại nguồn) hoặc move (xóa nguồn sau khi chép thành công).",
    )
    ap.add_argument(
        "--if-exists",
        "--if_exists",
        dest="if_exists",
        choices=("update", "overwrite", "skip", "fail"),
        default="update",
        help="Xử lý khi đích đã có: update (chép file mới/khác, mặc định), overwrite (ghi đè hết), skip (bỏ qua), fail (báo lỗi).",
    )
    ap.add_argument(
        "--force",
        action="store_true",
        help="Viết tắt của --if-exists overwrite.",
    )
    ap.add_argument(
        "--keep-tree",
        action="store_true",
        help="Giữ nguyên cấu trúc thư mục con nếu --package là đường dẫn tương đối dạng a/b/c.",
    )
    ap.add_argument(
        "--delete",
        action="store_true",
        help="Khi chuyển thư mục, xóa file dư ở đích không còn ở nguồn (cẩn trọng).",
    )
    ap.add_argument(
        "--checksum",
        action="store_true",
        help="So sánh SHA-256 thay vì chỉ dựa vào kích thước và thời gian sửa đổi.",
    )
    ap.add_argument(
        "--verify",
        action="store_true",
        help="Kiểm tra lại SHA-256 sau khi ghi file xong.",
    )
    ap.add_argument(
        "--exclude",
        action="append",
        default=[],
        help="Thêm mẫu file/thư mục bỏ qua (ví dụ --exclude '*.log'). Có thể truyền nhiều lần.",
    )
    ap.add_argument(
        "--no-default-excludes",
        action="store_true",
        help="Không dùng danh sách loại trừ mặc định (__pycache__, .ipynb_checkpoints, *.pyc, ...).",
    )
    ap.add_argument(
        "--dry-run",
        action="store_true",
        help="Chỉ mô phỏng và in thống kê, không ghi/xóa file thật.",
    )
    ap.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="In chi tiết từng file được chép / bỏ qua / cảnh báo.",
    )
    return ap


def main(argv=None):
    ap = build_parser()
    args = ap.parse_args(argv)

    src_raw = " ".join(args.src) if args.src else None
    target_raw = " ".join(args.target) if args.target else None
    src_dir, dst_dir = resolve_roots(src_raw, target_raw, reverse=args.reverse)

    if_exists = "overwrite" if args.force else args.if_exists
    excludes = () if args.no_default_excludes else DEFAULT_EXCLUDES
    if args.exclude:
        excludes = tuple(excludes) + tuple(args.exclude)

    t0 = time.monotonic()
    total = SyncStats()

    for raw_pkg in args.package:
        try:
            rel_pkg = normalize_package_name(raw_pkg)
            src_path = os.path.join(src_dir, rel_pkg)
            dst_sub = rel_pkg if args.keep_tree else os.path.basename(rel_pkg)
            dst_path = os.path.join(dst_dir, dst_sub)

            prefix = "[DRY-RUN] " if args.dry_run else ""
            print(f"{prefix}{args.mode.upper()}: {src_path} -> {dst_path}")

            st = sync_package(
                src_path,
                dst_path,
                is_folder=args.is_folder,
                if_exists=if_exists,
                mode=args.mode,
                excludes=excludes,
                verify=args.verify,
                checksum=args.checksum,
                delete_extra=args.delete,
                dry_run=args.dry_run,
                verbose=args.verbose,
            )
            total.copied_files += st.copied_files
            total.skipped_files += st.skipped_files
            total.deleted_files += st.deleted_files
            total.bytes_copied += st.bytes_copied
            total.warnings.extend(st.warnings)
            total.errors.extend(st.errors)
        except Exception as exc:
            total.errors.append(f"[{raw_pkg}] {exc}")

    elapsed = time.monotonic() - t0
    print(
        f"Hoàn tất trong {elapsed:.2f}s | chép: {total.copied_files} file ({_format_bytes(total.bytes_copied)}), "
        f"bỏ qua: {total.skipped_files}, xóa ở đích: {total.deleted_files}, "
        f"cảnh báo: {len(total.warnings)}, lỗi: {len(total.errors)}"
    )
    for w in total.warnings:
        print(f"CẢNH BÁO: {w}")
    for e in total.errors:
        print(f"LỖI: {e}", file=sys.stderr)

    if total.errors:
        sys.exit(1)


if __name__ == "__main__":
    main()
