"""Bước 5: nạp quy tắc xưng hô (pronoun_rules.csv) vào bảng PronounRules.
Chạy lại an toàn. Dùng --dry-run để chạy thử rồi hủy."""
import argparse
import os
import sys
from collections import Counter, defaultdict

_STAGE1_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _STAGE1_DIR not in sys.path:
    sys.path.insert(0, _STAGE1_DIR)

from steps.step3_import_db import BOOK_KEY, clean, get_book_id, one
from steps.step4_seed_lookup import read_csv


def pos(chapter, para):
    """Đổi (chương, đoạn) thành MỘT số để so sánh trước/sau: chương 2 đoạn 5 -> 200005."""
    return int(chapter) * 100000 + int(para)


# ---------------------------------------------------------------- kiểm tra file CSV
def check_overlap(rows):
    """Hai rule đã duyệt cùng (speaker, listener, mode, state) không được chồng khoảng hiệu lực."""
    groups = defaultdict(list)
    for r in rows:
        if r.get("confirmed", "").upper() != "Y":
            continue
        start = pos(r.get("start_chapter") or 0, r.get("start_para") or 0)
        end = pos(r["end_chapter"], r.get("end_para") or 0) if r.get("end_chapter") else None
        key = (r["speaker"], r.get("listener", ""), r.get("mode") or "speech", r.get("state") or "*")
        groups[key].append((start, end))
    errors = []
    for key, spans in groups.items():
        spans.sort()
        for (s1, e1), (s2, e2) in zip(spans, spans[1:]):
            if e1 is None or s2 < e1:
                errors.append(f"rule chồng khoảng hiệu lực: {key}")
                break
    return errors


def load_character_ids(cur, book_id):
    cur.execute("SELECT Name, CharacterId FROM dbo.Characters WHERE BookId = ?", (book_id,))
    return {name: cid for name, cid in cur.fetchall()}


def check_names(rows, ids):
    """Tên nhân vật trong CSV phải có sẵn trong DB (bắt lỗi gõ sai chính tả)."""
    errors = []
    for i, r in enumerate(rows, start=2):
        for col in ("speaker", "listener"):
            name = clean(r.get(col))
            if name and name not in ids:
                errors.append(f"dòng {i} của CSV: {col} '{name}' chưa có trong bảng Characters")
    return errors


# ---------------------------------------------------------------- ghi vào DB
def upsert_rule(cur, key, values):
    """Giống upsert ở bước 4, nhưng khoá được phép là NULL (listener trống).
    Lưu ý: trong SQL, `ListenerId = NULL` KHÔNG BAO GIỜ đúng, phải viết `ListenerId IS NULL`."""
    where, params = [], []
    for col, val in key.items():
        if val is None:
            where.append(f"{col} IS NULL")
        else:
            where.append(f"{col} = ?")
            params.append(val)
    where_sql = " AND ".join(where)
    old = one(cur, f"SELECT {', '.join(values)} FROM dbo.PronounRules WHERE {where_sql}", params)
    if old is None:
        allc = {k: v for k, v in key.items()}
        allc.update(values)
        cur.execute(f"INSERT INTO dbo.PronounRules ({', '.join(allc)}) "
                    f"VALUES ({', '.join('?' * len(allc))})", list(allc.values()))
        return "thêm mới"
    if list(old) == list(values.values()):
        return "không đổi"
    sets = ", ".join(f"{c} = ?" for c in values)
    cur.execute(f"UPDATE dbo.PronounRules SET {sets} WHERE {where_sql}", list(values.values()) + params)
    return "cập nhật"


def seed_rules(cur, book_id, rows, ids):
    stat = Counter()
    for r in rows:
        state = clean(r.get("state")) or "*"
        key = dict(
            BookId=book_id,
            SpeakerId=ids[r["speaker"]],
            ListenerId=ids[r["listener"]] if clean(r.get("listener")) else None,
            SpeechMode=clean(r.get("mode")) or "speech",
            SceneState=state,
            StartChapter=int(r["start_chapter"]) if clean(r.get("start_chapter")) else 0,
            StartPara=int(r["start_para"]) if clean(r.get("start_para")) else 0,
        )
        values = dict(
            SelfPronoun=clean(r.get("self")),
            AddressPronoun=clean(r.get("address")),
            ReferPronoun=clean(r.get("refer")),
            EndChapter=int(r["end_chapter"]) if clean(r.get("end_chapter")) else None,
            EndPara=int(r["end_para"]) if clean(r.get("end_para")) else None,
            Notes=clean(r.get("note")),
            IsConfirmed=1 if r.get("confirmed", "").upper() == "Y" else 0,
            Priority=0 if state == "*" else 10,       # rule theo state cụ thể thắng rule mặc định '*'
        )
        stat[upsert_rule(cur, key, values)] += 1
    return stat


def show_rules(cur, book_id):
    cur.execute(
        "SELECT s.Name, l.Name, r.SpeechMode, r.SceneState, r.SelfPronoun, r.AddressPronoun, r.IsConfirmed "
        "FROM dbo.PronounRules r "
        "JOIN dbo.Characters s ON s.CharacterId = r.SpeakerId "
        "LEFT JOIN dbo.Characters l ON l.CharacterId = r.ListenerId "
        "WHERE r.BookId = ? ORDER BY s.Name, l.Name, r.SceneState", (book_id,))
    print(f"{'speaker':<14}{'listener':<14}{'mode':<8}{'state':<8}{'tự xưng':<10}{'gọi':<16}duyệt")
    for sp, ls, mode, st, me, addr, ok in cur.fetchall():
        print(f"{sp:<14}{(ls or '(trống)'):<14}{mode:<8}{st:<8}{(me or '-'):<10}{(addr or '-'):<16}{'Y' if ok else 'chưa'}")


def run(conn, seed_dir, book_key=BOOK_KEY):
    cur = conn.cursor()
    book_id = get_book_id(cur, book_key)
    rows = read_csv(os.path.join(seed_dir, "pronoun_rules.csv"))
    errors = check_overlap(rows) + check_names(rows, load_character_ids(cur, book_id))
    if errors:
        raise SystemExit("LỖI pronoun_rules.csv (chưa ghi gì):\n  - " + "\n  - ".join(errors))
    return seed_rules(cur, book_id, rows, load_character_ids(cur, book_id)), cur, book_id


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("seed_dir", help="thư mục chứa pronoun_rules.csv")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    from steps.step2_check_db import get_conn
    conn = get_conn()
    try:
        stat, cur, book_id = run(conn, args.seed_dir)
        show_rules(cur, book_id)
        if args.dry_run:
            conn.rollback()
            print("\n[DRY-RUN] đã HỦY, DB không đổi.")
        else:
            conn.commit()
            print("\nĐã lưu vào DB.")
        print("PronounRules:", dict(stat))
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    main()
    