"""Bước 8: bảng ChapterScenes (địa điểm / thời gian / cảm xúc của từng CẢNH).
Hai lệnh nhỏ, làm lần lượt:
  scaffold  : tạo khung cảnh trong DB từ các scene_break, rồi xuất file scenes_to_fill.csv để bạn điền
  load      : nạp file đã điền (confirmed = Y) vào DB
  show      : xem các cảnh hiện có
Tất cả chạy lại an toàn. Thêm --dry-run để chạy thử rồi hủy.

python step8_scenes.py scaffold --dry-run
python step8_scenes.py scaffold
python step8_scenes.py scaffold

Sau đó mở scenes_to_fill.csv, điền location, time, mood cho 4 cảnh và đặt confirmed = Y. Khi lưu từ Excel, 
chọn CSV UTF-8 (Comma delimited), vì nếu chọn “CSV” thường thì tiếng Việt sẽ bị lỗi font. Rồi chạy:

python step8_scenes.py load scenes_to_fill.csv --dry-run
python step8_scenes.py load scenes_to_fill.csv
python step8_scenes.py load scenes_to_fill.csv"""

import argparse
import csv
import os
import sys
from collections import defaultdict

_STAGE1_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _STAGE1_DIR not in sys.path:
    sys.path.insert(0, _STAGE1_DIR)

from steps.step3_import_db import BOOK_KEY, clean, get_book_id, one
from steps.step4_seed_lookup import read_csv


# ---------------------------------------------------------------- tính khung cảnh từ scene_break
def scene_ranges(paras):
    """paras: [(para, scene_break, source_en)] của MỘT chương, đã sắp theo para.
    Trả về [(start, end, preview)], end = đầu cảnh kế tiếp (KHÔNG bao gồm) hoặc None nếu là cảnh cuối."""
    starts = [(p, src) for i, (p, brk, src) in enumerate(paras) if brk or i == 0]
    out = []
    for i, (st, src) in enumerate(starts):
        en = starts[i + 1][0] if i + 1 < len(starts) else None
        out.append((st, en, (src or "").replace("\n", " ")[:100]))
    return out


def load_chapter_paras(cur, book_id):
    cur.execute("SELECT ChapterNumber, ParaIndex, SceneBreak, SourceEN FROM dbo.ChapterParagraphs "
                "WHERE BookId = ? ORDER BY ChapterNumber, ParaIndex", (book_id,))
    by = defaultdict(list)
    for ch, para, brk, src in cur.fetchall():
        by[ch].append((para, bool(brk), src))
    return by


def chapter_ids(cur, book_id):
    cur.execute("SELECT ChapterNumber, ChapterId FROM dbo.Chapters WHERE BookId = ?", (book_id,))
    return dict(cur.fetchall())


# ---------------------------------------------------------------- lệnh scaffold
def scaffold(cur, book_id, out_csv):
    ids, by = chapter_ids(cur, book_id), load_chapter_paras(cur, book_id)
    created = fixed = 0
    todo = []
    for ch, paras in sorted(by.items()):
        ranges = scene_ranges(paras)
        for i, (st, en, preview) in enumerate(ranges, start=1):
            row = one(cur, "SELECT SceneId, StartPara, EndPara, Location, TimeOfDay, Mood, SummaryVI, ReviewStatus "
                           "FROM dbo.ChapterScenes WHERE ChapterId = ? AND SceneIndex = ?", (ids[ch], i))
            if row is None:
                cur.execute("INSERT INTO dbo.ChapterScenes (BookId, ChapterId, SceneIndex, StartPara, EndPara, ReviewStatus) "
                            "VALUES (?, ?, ?, ?, ?, 'suggested')", (book_id, ids[ch], i, st, en))
                created += 1
                row = (None, st, en, None, None, None, None, "suggested")
            elif (row[1], row[2]) != (st, en):
                if row[7] == "confirmed":
                    print(f"  ! chương {ch} cảnh {i}: DB ghi {row[1]}-{row[2]} nhưng scene_break cho {st}-{en}; "
                          f"cảnh đã confirmed nên KHÔNG tự sửa, hãy kiểm tra")
                else:
                    cur.execute("UPDATE dbo.ChapterScenes SET StartPara = ?, EndPara = ? WHERE SceneId = ?",
                                (st, en, row[0]))
                    fixed += 1
            if not row[3] or not row[5]:                       # thiếu địa điểm hoặc cảm xúc
                todo.append(dict(chapter=ch, scene_index=i, start_para=st, end_para=en if en is not None else "",
                                 location=row[3] or "", time=row[4] or "", mood=row[5] or "",
                                 summary=row[6] or "", confirmed="", preview_en=preview))
        # cảnh thừa trong DB (do bạn bỏ bớt scene_break sau này)
        cur.execute("SELECT SceneIndex FROM dbo.ChapterScenes WHERE ChapterId = ? AND SceneIndex > ?",
                    (ids[ch], len(ranges)))
        extra = [r[0] for r in cur.fetchall()]
        if extra:
            print(f"  ! chương {ch}: DB còn cảnh thừa số {extra} (không còn scene_break tương ứng)")
    print(f"ChapterScenes: tạo mới {created}, sửa biên {fixed}.")
    if todo:
        cols = ["chapter", "scene_index", "start_para", "end_para", "location", "time", "mood",
                "summary", "confirmed", "preview_en"]
        with open(out_csv, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=cols)
            w.writeheader()
            w.writerows(todo)
        print(f"{len(todo)} cảnh còn thiếu thông tin -> đã ghi {out_csv}")
        print("  Điền location / time / mood (summary để trống cũng được), đặt confirmed = Y, rồi chạy lệnh load.")
    else:
        print("Mọi cảnh đã có địa điểm và cảm xúc.")


# ---------------------------------------------------------------- lệnh load
def load(cur, book_id, csv_path):
    ids = chapter_ids(cur, book_id)
    rows = read_csv(csv_path)
    stat = defaultdict(int)
    for r in rows:
        if r.get("confirmed", "").upper() != "Y":
            stat["bỏ qua (chưa confirmed = Y)"] += 1
            continue
        ch, idx = int(r["chapter"]), int(r["scene_index"])
        if ch not in ids:
            raise SystemExit(f"CSV nói chương {ch} nhưng chương này chưa có trong DB")
        old = one(cur, "SELECT SceneId, StartPara, EndPara, Location, TimeOfDay, Mood, SummaryVI, ReviewStatus "
                       "FROM dbo.ChapterScenes WHERE ChapterId = ? AND SceneIndex = ?", (ids[ch], idx))
        if old is None:
            raise SystemExit(f"Chương {ch} cảnh {idx} chưa có trong DB. Chạy lệnh scaffold trước.")
        st = int(r["start_para"])
        en = int(r["end_para"]) if clean(r.get("end_para")) else None
        if (old[1], old[2]) != (st, en):
            print(f"  ! chương {ch} cảnh {idx}: biên trong CSV ({st}-{en}) khác DB ({old[1]}-{old[2]}), "
                  f"bỏ qua dòng này. Chạy lại scaffold để lấy file mới.")
            stat["bỏ qua (lệch biên)"] += 1
            continue
        new = (clean(r.get("location")), clean(r.get("time")), clean(r.get("mood")), clean(r.get("summary")), "confirmed")
        if tuple(old[3:8]) == new:
            stat["không đổi"] += 1
            continue
        cur.execute("UPDATE dbo.ChapterScenes SET Location = ?, TimeOfDay = ?, Mood = ?, SummaryVI = ?, ReviewStatus = ? "
                    "WHERE SceneId = ?", (*new, old[0]))
        stat["cập nhật"] += 1
    return dict(stat)


# ---------------------------------------------------------------- lệnh show
def show(cur, book_id):
    cur.execute("SELECT c.ChapterNumber, s.SceneIndex, s.StartPara, s.EndPara, s.Location, s.TimeOfDay, s.Mood, "
                "s.ReviewStatus FROM dbo.ChapterScenes s JOIN dbo.Chapters c ON c.ChapterId = s.ChapterId "
                "WHERE s.BookId = ? ORDER BY c.ChapterNumber, s.SceneIndex", (book_id,))
    print(f"{'ch':<4}{'cảnh':<6}{'đoạn':<12}{'địa điểm':<24}{'thời gian':<16}{'cảm xúc':<22}trạng thái")
    for ch, idx, st, en, loc, tm, mood, status in cur.fetchall():
        rng = f"{st}-{en if en is not None else 'hết'}"
        print(f"{ch:<4}{idx:<6}{rng:<12}{(loc or '-'):<24}{(tm or '-'):<16}{(mood or '-'):<22}{status}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("scaffold")
    a.add_argument("--out", default="scenes_to_fill.csv")
    a.add_argument("--dry-run", action="store_true")
    b = sub.add_parser("load")
    b.add_argument("csv")
    b.add_argument("--dry-run", action="store_true")
    sub.add_parser("show")
    args = ap.parse_args()

    from steps.step2_check_db import get_conn
    conn = get_conn()
    try:
        cur = conn.cursor()
        book_id = get_book_id(cur, BOOK_KEY)
        if args.cmd == "scaffold":
            scaffold(cur, book_id, args.out)
        elif args.cmd == "load":
            print("Kết quả:", load(cur, book_id, args.csv))
        if args.cmd != "show":
            if args.dry_run:
                conn.rollback()
                print("[DRY-RUN] đã HỦY, DB không đổi.")
            else:
                conn.commit()
                print("Đã lưu vào DB.")
        show(cur, book_id)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    main()