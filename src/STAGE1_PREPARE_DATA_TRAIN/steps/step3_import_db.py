"""Bước 3: ghi Excel đã gán nhãn vào DB (Chapters, Characters, ChapterParagraphs).
Chạy lại nhiều lần an toàn: dòng đã có và không đổi sẽ không bị nhân đôi.
Dùng --dry-run để chạy thử: làm hết mọi việc rồi HỦY, không lưu gì.
python step3_import_db.py <xlsx> [--dry-run]"""
import argparse
import hashlib
import os
import sys
from collections import Counter
from datetime import datetime

_STAGE1_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _STAGE1_DIR not in sys.path:
    sys.path.insert(0, _STAGE1_DIR)

from steps.step1_read_excel import read_rows, validate

BOOK_KEY = "blue-archive"
GROUP_NAMES = {"Group", "Crowd"}   # nhãn nhóm chung chung
NARRATOR = "Narrator"


def sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def clean(v):
    """None / chuỗi trống -> None; còn lại cắt khoảng trắng."""
    if v is None or str(v).strip() == "":
        return None
    return str(v).strip()


def one(cur, sql, params=()):
    """Chạy SELECT, trả về dòng đầu tiên (hoặc None)."""
    cur.execute(sql, params)
    return cur.fetchone()


# ---- Mỗi hàm get_or_create_* trả về ID; chưa có thì tự tạo -------------------
def get_book_id(cur, book_key):
    row = one(cur, "SELECT BookId FROM dbo.Books WHERE BookKey = ?", (book_key,))
    if not row:
        raise SystemExit(f"Không thấy BookKey '{book_key}' trong bảng Books")
    return row[0]


def get_or_create_chapter(cur, book_id, number, cache):
    if number not in cache:
        row = one(cur, "SELECT ChapterId FROM dbo.Chapters WHERE BookId = ? AND ChapterNumber = ?",
                  (book_id, number))
        if not row:
            cur.execute("INSERT INTO dbo.Chapters (BookId, ChapterNumber, Title) VALUES (?, ?, ?)",
                        (book_id, number, f"Chapter {number}"))
            row = one(cur, "SELECT ChapterId FROM dbo.Chapters WHERE BookId = ? AND ChapterNumber = ?",
                      (book_id, number))
        cache[number] = row[0]
    return cache[number]


def get_or_create_character(cur, book_id, label, chapter, cache):
    """'Arona, Plana' là một nhân vật NHÓM (và Arona, Plana cũng được tạo riêng). Tự sắp xếp bảng chữ cái để 'Wakamo, Saori' == 'Saori, Wakamo'."""
    label = clean(label)
    if label is None:
        return None
    names = sorted({n.strip() for n in label.split(",") if n.strip()}, key=lambda x: x.lower())
    key = ", ".join(names)
    if key in cache:
        return cache[key]
    if len(names) > 1 or key in GROUP_NAMES:
        kind = "group"
        for n in names:                       # tạo từng thành viên trước
            if n not in GROUP_NAMES:
                get_or_create_character(cur, book_id, n, chapter, cache)
    elif key == NARRATOR:
        kind = "narrator"
    else:
        kind = "person"
    row = one(cur, "SELECT CharacterId FROM dbo.Characters WHERE BookId = ? AND Name = ?", (book_id, key))
    if not row:
        cur.execute("INSERT INTO dbo.Characters (BookId, Name, FirstSeenChapter, CharacterKind) "
                    "VALUES (?, ?, ?, ?)", (book_id, key, chapter, kind))
        row = one(cur, "SELECT CharacterId FROM dbo.Characters WHERE BookId = ? AND Name = ?", (book_id, key))
    cache[key] = row[0]
    return cache[key]


def import_rows(conn, rows, book_key=BOOK_KEY):
    cur = conn.cursor()
    book_id = get_book_id(cur, book_key)
    chap_cache, char_cache = {}, {}
    stat = Counter()

    for r in sorted(rows, key=lambda x: (int(x["chapter"]), int(x["para"]))):
        ch, pa = int(r["chapter"]), int(r["para"])
        chapter_id = get_or_create_chapter(cur, book_id, ch, chap_cache)
        speaker = get_or_create_character(cur, book_id, r["speaker"], ch, char_cache)
        listener = get_or_create_character(cur, book_id, r["listener"], ch, char_cache)

        new = dict(
            ChapterId=chapter_id,
            SourceEN=clean(r["source_en"]),
            TargetVI=clean(r["target_vi"]),
            SourceHash=sha(clean(r["source_en"])),
            Mode=clean(r["mode"]).lower(),
            SpeakerId=speaker,
            ListenerId=listener,
            SceneState=clean(r["state"]),
            SceneBreak=1 if str(r.get("scene_break") or "").strip().upper() == "Y" else 0,
            IsConfirmed=1 if str(r["confirmed"]).strip().upper() == "Y" else 0,
        )
        old = one(cur, "SELECT ChapterId, SourceEN, TargetVI, SourceHash, Mode, SpeakerId, ListenerId, "
                       "SceneState, SceneBreak, IsConfirmed FROM dbo.ChapterParagraphs "
                       "WHERE BookId = ? AND ChapterNumber = ? AND ParaIndex = ?", (book_id, ch, pa))
        if old is None:
            cols = ["BookId", "ChapterNumber", "ParaIndex"] + list(new)
            vals = [book_id, ch, pa] + list(new.values())
            cur.execute(f"INSERT INTO dbo.ChapterParagraphs ({', '.join(cols)}) "
                        f"VALUES ({', '.join('?' * len(cols))})", vals)
            stat["thêm mới"] += 1
        elif list(old) != list(new.values()):
            sets = ", ".join(f"{c} = ?" for c in new) + ", UpdatedAt = ?"
            cur.execute(f"UPDATE dbo.ChapterParagraphs SET {sets} "
                        f"WHERE BookId = ? AND ChapterNumber = ? AND ParaIndex = ?",
                        list(new.values()) + [datetime.utcnow(), book_id, ch, pa])
            stat["cập nhật"] += 1
        else:
            stat["không đổi"] += 1
    return stat, len(char_cache)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("xlsx")
    ap.add_argument("--dry-run", action="store_true", help="chạy thử rồi hủy, không lưu")
    args = ap.parse_args()

    rows = read_rows(args.xlsx)
    errors = validate(rows)
    if errors:
        print(f"Excel còn {len(errors)} lỗi, chưa ghi gì:")
        for e in errors[:20]:
            print("  -", e)
        raise SystemExit(1)

    from steps.step2_check_db import get_conn
    conn = get_conn()
    try:
        stat, n_chars = import_rows(conn, rows)
        if args.dry_run:
            conn.rollback()
            print("[DRY-RUN] đã HỦY, DB không đổi.")
        else:
            conn.commit()
            print("Đã lưu vào DB.")
        print("Kết quả:", dict(stat), "| nhân vật gặp trong lần chạy:", n_chars)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    main()