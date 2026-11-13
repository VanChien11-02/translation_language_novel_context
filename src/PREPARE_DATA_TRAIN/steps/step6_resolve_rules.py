"""Bước 6: với MỖI đoạn thoại/suy nghĩ trong DB, tra xem có rule xưng hô nào áp dụng không.
Chỉ ĐỌC từ DB, không ghi gì. In ra:
  - bao nhiêu đoạn đã có rule / chưa có rule
  - các tổ hợp (speaker, listener, mode, state) còn THIẾU rule
  - file missing_rules.csv: gợi ý dòng để dán vào pronoun_rules.csv
  - rule nào chưa được dùng đoạn nào (có thể thừa hoặc gõ sai)
Xem chi tiết một đoạn:  python step6_resolve_rules.py --explain 2 15"""
import argparse
import csv
import os
import sys
from collections import Counter, defaultdict

_STAGE1_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _STAGE1_DIR not in sys.path:
    sys.path.insert(0, _STAGE1_DIR)

from steps.step3_import_db import BOOK_KEY, get_book_id
from steps.step5_pronoun_rules import pos

NEEDS_RULE = ("speech", "thought")     # narration/system/sfx không dùng rule xưng hô


# ---------------------------------------------------------------- nạp dữ liệu
def load_rules(cur, book_id):
    """Chỉ lấy rule ĐÃ DUYỆT. Gom theo (speaker, mode) cho tra nhanh."""
    cur.execute("SELECT RuleId, SpeakerId, ListenerId, SpeechMode, SceneState, SelfPronoun, AddressPronoun, "
                "StartChapter, StartPara, EndChapter, EndPara, Priority "
                "FROM dbo.PronounRules WHERE BookId = ? AND IsConfirmed = 1", (book_id,))
    idx = defaultdict(list)
    for (rid, spk, lst, mode, state, me, addr, sc, sp, ec, ep, prio) in cur.fetchall():
        idx[(spk, mode)].append(dict(
            id=rid, listener=lst, state=state, self=me, address=addr, priority=prio or 0,
            start=pos(sc or 0, sp or 0),
            end=None if ec is None else pos(ec, ep or 0)))
    return idx


def load_paragraphs(cur, book_id):
    cur.execute("SELECT p.ChapterNumber, p.ParaIndex, p.Mode, p.SpeakerId, p.ListenerId, p.SceneState, s.Name, l.Name "
                "FROM dbo.ChapterParagraphs p "
                "LEFT JOIN dbo.Characters s ON s.CharacterId = p.SpeakerId "
                "LEFT JOIN dbo.Characters l ON l.CharacterId = p.ListenerId "
                "WHERE p.BookId = ? AND p.IsConfirmed = 1 ORDER BY p.ChapterNumber, p.ParaIndex", (book_id,))
    return [dict(ch=r[0], para=r[1], mode=r[2], spk_id=r[3], lst_id=r[4], state=r[5], spk=r[6], lst=r[7],
                 pos=pos(r[0], r[1])) for r in cur.fetchall()]


# ---------------------------------------------------------------- TRÁI TIM: tra rule
def candidates(idx, spk_id, mode, p):
    """Các rule của (speaker, mode) đang có hiệu lực tại vị trí p."""
    return [r for r in idx.get((spk_id, mode), []) if r["start"] <= p and (r["end"] is None or p < r["end"])]


def resolve_rule(idx, spk_id, lst_id, mode, state, p):
    """Thử state của đoạn trước (vd 'hostile'), không có thì thử '*'.
    Người nghe phải KHỚP CHÍNH XÁC (kể cả khi cùng là trống). Trả về rule hoặc None."""
    if spk_id is None:
        return None
    cands = candidates(idx, spk_id, mode, p)
    for want in (state or "normal", "*"):
        hit = [r for r in cands if r["listener"] == lst_id and r["state"] == want]
        if hit:
            return max(hit, key=lambda r: (r["priority"], r["start"]))
    return None


# ---------------------------------------------------------------- báo cáo
def analyze(paras, idx):
    used, miss, miss_ex, total = Counter(), Counter(), defaultdict(list), 0
    for p in paras:
        if p["mode"] not in NEEDS_RULE or p["spk_id"] is None:
            continue
        total += 1
        rule = resolve_rule(idx, p["spk_id"], p["lst_id"], p["mode"], p["state"], p["pos"])
        if rule:
            used[rule["id"]] += 1
        else:
            key = (p["spk"], p["lst"], p["mode"], p["state"] or "normal")
            miss[key] += 1
            miss_ex[key].append(f"{p['ch']}:{p['para']}")
    return total, used, miss, miss_ex


def write_suggestions(path, miss):
    """Một dòng gợi ý cho mỗi (speaker, listener, mode), state='*' (rule mặc định)."""
    groups = defaultdict(Counter)
    for (spk, lst, mode, state), n in miss.items():
        groups[(spk, lst or "", mode)][state] += n
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["speaker", "listener", "mode", "state", "self", "address", "refer", "start_chapter",
                    "start_para", "end_chapter", "end_para", "confirmed", "note"])
        for (spk, lst, mode), states in sorted(groups.items()):
            note = "states gặp: " + ", ".join(f"{s}({n})" for s, n in states.most_common())
            w.writerow([spk, lst, mode, "*", "", "", "", "", "", "", "", "", note])


def report(cur, book_id, out_csv):
    idx = load_rules(cur, book_id)
    paras = load_paragraphs(cur, book_id)
    total, used, miss, miss_ex = analyze(paras, idx)
    n_miss = sum(miss.values())
    print(f"Đoạn thoại/suy nghĩ cần rule: {total}")
    print(f"  đã có rule : {total - n_miss}")
    print(f"  CHƯA có rule: {n_miss}")
    if miss:
        print("\nTổ hợp còn thiếu rule (nhiều nhất trước):")
        for (spk, lst, mode, state), n in miss.most_common():
            print(f"  {spk} -> {lst or '(trống)'} | {mode} | {state}: {n} đoạn (vd {', '.join(miss_ex[(spk, lst, mode, state)][:4])})")
        write_suggestions(out_csv, miss)
        print(f"\nĐã ghi gợi ý vào: {out_csv}  (điền cột self/address/confirmed rồi dán vào pronoun_rules.csv)")
    unused = [r for rules in idx.values() for r in rules if used[r["id"]] == 0]
    if unused:
        print(f"\nRule đã duyệt nhưng KHÔNG đoạn nào dùng tới: {len(unused)} (id {[r['id'] for r in unused]})")


def explain(cur, book_id, ch, para):
    idx = load_rules(cur, book_id)
    p = next((x for x in load_paragraphs(cur, book_id) if x["ch"] == ch and x["para"] == para), None)
    if not p:
        raise SystemExit(f"Không thấy chương {ch} đoạn {para} (hoặc đoạn chưa confirmed)")
    print(f"Đoạn {ch}:{para}  mode={p['mode']}  {p['spk']} -> {p['lst'] or '(trống)'}  state={p['state']}")
    if p["mode"] not in NEEDS_RULE or p["spk_id"] is None:
        print("=> Loại đoạn này không dùng rule xưng hô.")
        return
    cands = candidates(idx, p["spk_id"], p["mode"], p["pos"])
    print(f"Rule của {p['spk']} ({p['mode']}) đang hiệu lực: {len(cands)}")
    for r in cands:
        same = "đúng người nghe" if r["listener"] == p["lst_id"] else "khác người nghe"
        print(f"  - rule {r['id']}: state={r['state']}, tự xưng={r['self'] or '-'}, gọi={r['address'] or '-'}  [{same}]")
    hit = resolve_rule(idx, p["spk_id"], p["lst_id"], p["mode"], p["state"], p["pos"])
    print("=> KẾT QUẢ:", f"rule {hit['id']} (tự xưng '{hit['self'] or '-'}', gọi '{hit['address'] or '-'}')" if hit else "CHƯA CÓ RULE")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--explain", nargs=2, type=int, metavar=("CHAPTER", "PARA"))
    ap.add_argument("--out", default="missing_rules.csv")
    args = ap.parse_args()
    from steps.step2_check_db import get_conn
    conn = get_conn()
    try:
        cur = conn.cursor()
        book_id = get_book_id(cur, BOOK_KEY)
        if args.explain:
            explain(cur, book_id, *args.explain)
        else:
            report(cur, book_id, args.out)
    finally:
        conn.close()


if __name__ == "__main__":
    main()