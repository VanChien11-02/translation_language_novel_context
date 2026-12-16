"""slice_chapters.py - cắt file txt nhiều chương (EN hoặc VI) thành file chỉ gồm các chương được chọn.
Giữ nguyên định dạng gốc (dòng trống, kiểu xuống dòng, tiêu đề). Không đụng file gốc.
Đặt ở src/STAGE1_PREPARE_DATA_TRAIN (cạnh check_chapter_files.py).

Dùng khi một công cụ không có tuỳ chọn --chapters nhưng bạn không muốn nó nhìn thấy mọi chương
(vd extract_seed.py chỉ nên đọc chương 11-90, để chương 91-100 làm tập kiểm tra chưa bị 'lộ'):

  python slice_chapters.py --in data\\source_en\\chapter_1_100_en.txt --out data\\source_en\\chapter_11_90_en.txt --chapters 11-90 --lang en
  python slice_chapters.py --in data\\target_vi\\chuong_1_100_vi.txt  --out data\\target_vi\\chuong_11_90_vi.txt  --chapters 11-90 --lang vi

Tiêu đề nhận theo đúng regex của check_chapter_files.py ('Chapter N: ...' cho EN, 'Chương N: ...' cho VI).
Khối nằm trước tiêu đề chương đầu (tên truyện, nguồn...) bị bỏ, giống align_clean."""
import argparse
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from check_chapter_files import CH_SRC, CH_TGT  # noqa: E402


def parse_chapters(text):
    """'11-90' hoặc '11,15,20-22' -> tập số chương."""
    out = set()
    for part in str(text).split(","):
        part = part.strip()
        if not part:
            continue
        try:
            if "-" in part:
                a, b = (int(x) for x in part.split("-", 1))
                if a > b:
                    raise ValueError
                out.update(range(a, b + 1))
            else:
                out.add(int(part))
        except ValueError:
            raise ValueError(f"danh sách chương không hợp lệ: {text!r} (ví dụ: 11-90 hoặc 11,15,20-22)")
    if not out:
        raise ValueError("danh sách chương rỗng")
    return out


def slice_text(text, chapters, lang):
    """Trả về (văn bản đã cắt, danh sách chương đã giữ theo thứ tự xuất hiện). text dùng '\\n'."""
    head_re = CH_SRC if lang == "en" else CH_TGT
    keep, kept_chapters, cur = [], [], None
    for blk in re.split(r"\n\s*\n", text.strip("\n")):
        flat = " ".join(x.strip() for x in blk.strip().split("\n")).strip()
        if not flat:
            continue
        m = head_re.match(flat)
        if m:
            cur = int(m.group(1))
            if cur in chapters:
                kept_chapters.append(cur)
        if cur in chapters:
            keep.append(blk.strip("\n"))
    return "\n\n".join(keep) + ("\n" if keep else ""), kept_chapters


def slice_file(src, dst, chapters, lang):
    raw = open(src, "rb").read()
    text = raw.decode("utf-8-sig")
    newline = "\r\n" if "\r\n" in text else "\n"
    out, kept = slice_text(text.replace("\r\n", "\n"), chapters, lang)
    if not kept:
        raise SystemExit(f"Không có chương nào trong {sorted(chapters)[0]}..{sorted(chapters)[-1]} ở {src} "
                         f"(--lang {lang} có đúng không?)")
    with open(dst, "w", encoding="utf-8", newline="") as f:
        f.write(out.replace("\n", newline))
    return kept


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--in", dest="src", required=True)
    ap.add_argument("--out", dest="dst", required=True)
    ap.add_argument("--chapters", required=True, help="vd 11-90 hoặc 11,15,20-22")
    ap.add_argument("--lang", required=True, choices=("en", "vi"))
    args = ap.parse_args(argv)
    if os.path.abspath(args.src) == os.path.abspath(args.dst):
        raise SystemExit("--out không được trùng --in")
    want = parse_chapters(args.chapters)
    kept = slice_file(args.src, args.dst, want, args.lang)
    missing = sorted(want - set(kept))
    print(f"Đã ghi {args.dst}: {len(kept)} chương ({kept[0]}..{kept[-1]})" + (f"; thiếu trong file gốc: {missing}" if missing else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
