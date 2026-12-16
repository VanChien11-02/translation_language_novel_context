"""Bước 7: cắt các đoạn của mỗi chương thành CHUNK (đơn vị dùng để train / dịch).
Chỉ ĐỌC từ DB, không ghi gì.

Thuật toán (2 tầng):
  1) Cắt chương thành CẢNH: mỗi đoạn có scene_break=Y là đầu một cảnh mới. Chunk KHÔNG BAO GIỜ vắt qua 2 cảnh.
  2) Trong mỗi cảnh, gom các đoạn liên tiếp vào một chunk cho tới khi chạm giới hạn
     số đoạn (MAX_PARAS) hoặc số ký tự (MAX_CHARS) thì mở chunk mới.

Dùng thử:
  python step7_chunking.py                      # báo cáo tất cả chương
  python step7_chunking.py --chapter 2          # chỉ chương 2
  python step7_chunking.py --show 2 3           # xem nội dung chunk số 3 của chương 2
  python step7_chunking.py --offset 2           # lệch biên chunk 2 đoạn (kiểu tăng dữ liệu)
  python step7_chunking.py --max-paras 5 --max-chars 700   # chunk 'ngắn'"""
import argparse
import os
import sys
from collections import defaultdict

_STAGE1_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _STAGE1_DIR not in sys.path:
    sys.path.insert(0, _STAGE1_DIR)

from steps.step3_import_db import BOOK_KEY, get_book_id

MAX_PARAS = 14          # giá trị mặc định lấy từ gói code Stage 1 (config.py)
MAX_CHARS = 1800
MIN_HEAD_CHARS = 150    # khi dùng --offset: mẩu đầu cảnh ngắn hơn mức này thì KHÔNG tách riêng (quá ít ngữ cảnh)

# ---------------------------------------------------------------- nạp dữ liệu
def load_chapters(cur, book_id):
    """Trả về {số chương: [đoạn, ...]} theo đúng thứ tự đoạn."""
    cur.execute("SELECT p.ChapterNumber, p.ParaIndex, p.SceneBreak, p.SourceEN, p.Mode, p.SceneState, "
                "s.Name, l.Name FROM dbo.ChapterParagraphs p "
                "LEFT JOIN dbo.Characters s ON s.CharacterId = p.SpeakerId "
                "LEFT JOIN dbo.Characters l ON l.CharacterId = p.ListenerId "
                "WHERE p.BookId = ? ORDER BY p.ChapterNumber, p.ParaIndex", (book_id,))
    chapters = defaultdict(list)
    for ch, para, brk, src, mode, state, spk, lst in cur.fetchall():
        chapters[ch].append(dict(para=para, brk=bool(brk), source=src or "", mode=mode,
                                 state=state, spk=spk, lst=lst))
    return chapters


# ---------------------------------------------------------------- THUẬT TOÁN
def split_scenes(paras, cuts=()):
    """Tầng 1: cắt thành các cảnh. 'cuts' là tập số đoạn bắt buộc cắt thêm (để dành cho sau này)."""
    scenes, cur = [], []
    for p in paras:
        if cur and (p["brk"] or p["para"] in cuts):
            scenes.append(cur)
            cur = []
        cur.append(p)
    if cur:
        scenes.append(cur)
    return scenes


def pack(paras, max_paras, max_chars):
    """Tầng 2: gom đoạn liên tiếp tới khi chạm giới hạn. Một đoạn dài hơn max_chars vẫn đứng riêng 1 chunk."""
    chunks, cur, n = [], [], 0
    for p in paras:
        if cur and (len(cur) >= max_paras or n + len(p["source"]) > max_chars):
            chunks.append(cur)
            cur, n = [], 0
        cur.append(p)
        n += len(p["source"])
    if cur:
        chunks.append(cur)
    return chunks


def chunk_paras(paras, max_paras=MAX_PARAS, max_chars=MAX_CHARS, offset=0, cuts=()):
    """offset > 0: ở mỗi cảnh đủ dài, tách riêng 'offset' đoạn đầu rồi mới gom phần còn lại.
    Việc này làm biên chunk bị lệch đi -> cùng một văn bản cho ra chunk khác (dùng để tăng dữ liệu train).
    Nếu mẩu tách ra quá ngắn (< MIN_HEAD_CHARS ký tự) thì bỏ qua, cảnh đó được gom như bình thường."""
    out = []
    for scene in split_scenes(paras, cuts):
        start = 0
        if offset and len(scene) > offset + 1 and chars(scene[:offset]) >= MIN_HEAD_CHARS:
            out.append(scene[:offset])
            start = offset
        out.extend(pack(scene[start:], max_paras, max_chars))
    return out


# ---------------------------------------------------------------- kiểm tra tính đúng đắn
def check_chunks(paras, chunks, max_paras, max_chars):
    """Trả về list lỗi. Rỗng = thuật toán đúng với dữ liệu này."""
    errors = []
    flat = [p["para"] for c in chunks for p in c]
    if flat != [p["para"] for p in paras]:
        errors.append("đoạn bị mất / trùng / sai thứ tự sau khi cắt")
    for i, c in enumerate(chunks):
        if any(p["brk"] for p in c[1:]):
            errors.append(f"chunk #{i} vắt qua một đầu cảnh mới")
        if len(c) > max_paras:
            errors.append(f"chunk #{i} có {len(c)} đoạn > {max_paras}")
        if len(c) > 1 and sum(len(p["source"]) for p in c) > max_chars:
            errors.append(f"chunk #{i} vượt {max_chars} ký tự")
    return errors


# ---------------------------------------------------------------- in báo cáo
def chars(c):
    return sum(len(p["source"]) for p in c)


def report_chapter(ch, paras, args):
    chunks = chunk_paras(paras, args.max_paras, args.max_chars, args.offset)
    scenes = split_scenes(paras)
    print(f"\nChương {ch}: {len(paras)} đoạn, {len(scenes)} cảnh -> {len(chunks)} chunk")
    for i, c in enumerate(chunks):
        flag = ""
        if chars(c) > args.max_chars:
            flag = "  ⚠ 1 đoạn dài hơn giới hạn"
        elif len(c) == 1:
            flag = "  (chunk 1 đoạn)"
        mark = "|" if c[0]["brk"] else " "
        print(f"  {mark}#{i:<3} đoạn {c[0]['para']:>3}-{c[-1]['para']:<3} {len(c):>3} đoạn {chars(c):>5} ký tự{flag}")
    print("  (dấu | ở đầu dòng = chunk mở đầu một cảnh mới)")
    errs = check_chunks(paras, chunks, args.max_paras, args.max_chars)
    print("  Kiểm tra:", "OK" if not errs else "")
    for e in errs:
        print("   LỖI:", e)
    return chunks


def show_chunk(chunk):
    for p in chunk:
        who = p["spk"] or "-"
        if p["lst"]:
            who += f">{p['lst']}"
        text = p["source"].replace("\n", " ")
        print(f"  [{p['para']:>3} | {p['mode']:<9} | {who} | {p['state'] or '-'}] "
              f"{text[:90]}{'...' if len(text) > 90 else ''}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--chapter", type=int)
    ap.add_argument("--show", nargs=2, type=int, metavar=("CHAPTER", "CHUNK_INDEX"))
    ap.add_argument("--offset", type=int, default=0)
    ap.add_argument("--max-paras", type=int, default=MAX_PARAS)
    ap.add_argument("--max-chars", type=int, default=MAX_CHARS)
    args = ap.parse_args()

    from steps.step2_check_db import get_conn
    conn = get_conn()
    try:
        cur = conn.cursor()
        chapters = load_chapters(cur, get_book_id(cur, BOOK_KEY))
        if args.show:
            ch, idx = args.show
            chunks = chunk_paras(chapters[ch], args.max_paras, args.max_chars, args.offset)
            print(f"Chương {ch}, chunk #{idx} ({len(chunks[idx])} đoạn, {chars(chunks[idx])} ký tự):")
            show_chunk(chunks[idx])
            return
        total = 0
        for ch in sorted(chapters):
            if args.chapter and ch != args.chapter:
                continue
            total += len(report_chapter(ch, chapters[ch], args))
        print(f"\nTổng: {total} chunk (max {args.max_paras} đoạn / {args.max_chars} ký tự, offset {args.offset})")
    finally:
        conn.close()


if __name__ == "__main__":
    main()