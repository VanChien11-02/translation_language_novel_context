"""Bước 6b: in nguyên văn (EN + bản dịch VI) của các đoạn đang THIẾU rule xưng hô,
để bạn nhìn xem người dịch thực sự đã dùng đại từ gì rồi mới quyết định rule.
Chỉ ĐỌC từ DB, không ghi gì."""
import os
import sys
from collections import defaultdict

_STAGE1_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _STAGE1_DIR not in sys.path:
    sys.path.insert(0, _STAGE1_DIR)

from steps.step3_import_db import BOOK_KEY, get_book_id
from steps.step6_resolve_rules import NEEDS_RULE, load_paragraphs, load_rules, resolve_rule

MAX_LEN = 400     # cắt bớt đoạn quá dài cho dễ đọc


def short(text):
    text = (text or "(chưa có bản dịch)").replace("\n", " ")
    return text if len(text) <= MAX_LEN else text[:MAX_LEN] + "..."


def missing_paragraphs(cur, book_id):
    idx = load_rules(cur, book_id)
    out = []
    for p in load_paragraphs(cur, book_id):
        if p["mode"] in NEEDS_RULE and p["spk_id"] is not None \
                and resolve_rule(idx, p["spk_id"], p["lst_id"], p["mode"], p["state"], p["pos"]) is None:
            out.append(p)
    return out


def main():
    from steps.step2_check_db import get_conn
    conn = get_conn()
    try:
        cur = conn.cursor()
        book_id = get_book_id(cur, BOOK_KEY)
        groups = defaultdict(list)
        for p in missing_paragraphs(cur, book_id):
            groups[(p["spk"], p["lst"] or "(trống)", p["mode"])].append(p)
        for (spk, lst, mode), paras in sorted(groups.items()):
            print("=" * 78)
            print(f"{spk} -> {lst} | {mode}   ({len(paras)} đoạn)")
            for p in paras:
                cur.execute("SELECT SourceEN, TargetVI FROM dbo.ChapterParagraphs "
                            "WHERE BookId = ? AND ChapterNumber = ? AND ParaIndex = ?",
                            (book_id, p["ch"], p["para"]))
                en, vi = cur.fetchone()
                print(f"\n  [{p['ch']}:{p['para']}] state={p['state']}")
                print(f"    EN: {short(en)}")
                print(f"    VI: {short(vi)}")
    finally:
        conn.close()


if __name__ == "__main__":
    main()