"""Bước 4: nạp dữ liệu tra cứu từ file CSV/TXT vào DB:
   characters.csv -> Characters (giới tính, cách gọi ngôi 3...)
   glossary.csv   -> GlossaryTerms (thuật ngữ, tiếng động)
   style_guide.txt-> Books.StyleGuide (văn phong chung)
Chạy lại an toàn (idempotent). Dùng --dry-run để chạy thử rồi hủy."""
import argparse
import csv
import os
import sys
from collections import Counter

_STAGE1_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _STAGE1_DIR not in sys.path:
    sys.path.insert(0, _STAGE1_DIR)

from steps.step1_read_excel import canon_char_label
from steps.step3_import_db import BOOK_KEY, clean, get_book_id, one


def read_csv(path):
    """Đọc CSV (có hoặc không BOM), bỏ dòng trống, cắt khoảng trắng; chuẩn hóa tên nhóm có dấu phẩy theo bảng chữ cái."""
    if not os.path.exists(path):
        raise SystemExit(f"Không thấy file: {path}")
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = [{(k or "").strip(): (v or "").strip() for k, v in r.items()} for r in csv.DictReader(f)]
    out = []
    for r in rows:
        if not any(r.values()):
            continue
        for col in ("speaker", "listener"):
            if col in r and "," in r[col]:
                r[col] = canon_char_label(r[col])
        if "name" in r and r.get("kind") == "group" and "," in r["name"]:
            r["name"] = canon_char_label(r["name"])
        out.append(r)
    return out


def upsert(cur, table, key, values):
    """key / values là dict {cột: giá trị}. Trả về 'thêm mới' | 'cập nhật' | 'không đổi'."""
    where = " AND ".join(f"{c} = ?" for c in key)
    cols = ", ".join(values)
    old = one(cur, f"SELECT {cols} FROM dbo.{table} WHERE {where}", list(key.values()))
    if old is None:
        allc = {**key, **values}
        cur.execute(f"INSERT INTO dbo.{table} ({', '.join(allc)}) VALUES ({', '.join('?' * len(allc))})",
                    list(allc.values()))
        return "thêm mới"
    if list(old) == list(values.values()):
        return "không đổi"
    sets = ", ".join(f"{c} = ?" for c in values)
    cur.execute(f"UPDATE dbo.{table} SET {sets} WHERE {where}", list(values.values()) + list(key.values()))
    return "cập nhật"


def seed_characters(cur, book_id, rows):
    stat = Counter()
    for r in rows:
        values = dict(
            CharacterKind=clean(r.get("kind")) or "person",
            Gender=clean(r.get("gender")),
            DisplayNameVI=clean(r.get("display_vi")),
            ThirdPersonPronoun=clean(r.get("third_person")),
            SpeechStyle=clean(r.get("speech_style")),
            Description=clean(r.get("description")),
            ReviewStatus="confirmed",
        )
        stat[upsert(cur, "Characters", {"BookId": book_id, "Name": r["name"]}, values)] += 1
        # Đồng bộ cột aliases (nếu có) vào bảng dbo.CharacterAliases
        raw_aliases = clean(r.get("aliases"))
        if raw_aliases:
            cid_row = one(cur, "SELECT CharacterId FROM dbo.Characters WHERE BookId = ? AND Name = ?",
                          (book_id, r["name"]))
            if cid_row:
                cid = cid_row[0]
                for al in [x.strip() for x in raw_aliases.replace(";", "|").split("|") if x.strip()]:
                    upsert(cur, "CharacterAliases", {"CharacterId": cid, "AliasName": al},
                           {"AliasType": "name_variant", "IsConfirmed": 1})
    # cảnh báo: nhân vật có trong DB (từ Excel) nhưng chưa có trong CSV
    in_csv = {r["name"] for r in rows}
    cur.execute("SELECT Name FROM dbo.Characters WHERE BookId = ?", (book_id,))
    missing = [x[0] for x in cur.fetchall() if x[0] not in in_csv]
    return stat, missing


def seed_glossary(cur, book_id, rows):
    stat = Counter()
    for r in rows:
        values = dict(
            TargetTerm=r["target"],
            TermType=clean(r.get("type")),
            Notes=clean(r.get("note")),
            Variants=clean(r.get("variants")),
            DoNotTranslate=1 if r.get("do_not_translate", "").strip() in ("1", "Y", "y", "true") else 0,
            IsApproved=1,
            IsActive=1,
        )
        stat[upsert(cur, "GlossaryTerms", {"BookId": book_id, "SourceTerm": r["source"]}, values)] += 1
    return stat


def seed_style_guide(cur, book_id, path):
    text = open(path, encoding="utf-8-sig").read().strip()
    old = one(cur, "SELECT StyleGuide FROM dbo.Books WHERE BookId = ?", (book_id,))[0]
    if (old or "") == text:
        return "không đổi", len(text)
    cur.execute("UPDATE dbo.Books SET StyleGuide = ? WHERE BookId = ?", (text, book_id))
    return "cập nhật", len(text)


def run(conn, seed_dir, book_key=BOOK_KEY):
    cur = conn.cursor()
    book_id = get_book_id(cur, book_key)
    out = {}
    out["characters"], missing = seed_characters(cur, book_id, read_csv(os.path.join(seed_dir, "characters.csv")))
    out["glossary"] = seed_glossary(cur, book_id, read_csv(os.path.join(seed_dir, "glossary.csv")))
    out["style_guide"] = seed_style_guide(cur, book_id, os.path.join(seed_dir, "style_guide.txt"))
    return out, missing


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("seed_dir", help="thư mục chứa characters.csv, glossary.csv, style_guide.txt")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    from steps.step2_check_db import get_conn
    conn = get_conn()
    try:
        out, missing = run(conn, args.seed_dir)
        if args.dry_run:
            conn.rollback()
            print("[DRY-RUN] đã HỦY, DB không đổi.")
        else:
            conn.commit()
            print("Đã lưu vào DB.")
        print("Characters :", dict(out["characters"]))
        print("Glossary   :", dict(out["glossary"]))
        print("StyleGuide :", out["style_guide"][0], f"({out['style_guide'][1]} ký tự)")
        if out["style_guide"][1] > 600:
            print("  ! StyleGuide dài hơn ~600 ký tự: nó nằm trong MỌI prompt nên nên giữ ngắn")
        if missing:
            print("  ! Có trong DB nhưng thiếu trong characters.csv:", missing)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    main()