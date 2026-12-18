"""Bước 10b: đo ĐỘ PHỦ RULE của prompt không nhãn. Chỉ ĐỌC từ DB, không ghi gì.
Đặt cùng thư mục với step3..step10 (src/STAGE1_PREPARE_DATA_TRAIN/steps).

Câu hỏi cần trả lời: với mỗi câu thoại (speech/thought) đã có nhãn gold, khối <pronouns> của prompt KHÔNG NHÃN
có chứa đúng dòng rule mà bản dịch cần hay không? Nếu không thì vì sao:
  - cut              : dòng rule có trong danh sách nhưng bị cắt bởi trần số dòng (MAX_PRON_LINES)
  - speaker_absent   : người nói không được nhận ra là có mặt (tên không xuất hiện trong phạm vi văn bản)
  - listener_absent  : người nói có mặt nhưng người nghe thì không
  - other            : còn lại (nên bằng 0; nếu khác 0 thì đáng điều tra)

Bốn mức độ phủ (từ chặt đến lỏng về 'ai nói'):
  exact   : có đúng dòng rule (người nói, người nghe, mode, state, self/address/refer) mà resolve_rule chọn
  pair    : có dòng nào cùng (người nói, người nghe)
  speaker : có dòng nào của người nói
  pron    : có dòng nào cùng (mode, tự xưng, gọi, nhắc đến), BẤT KỂ ai nói. Nhiều nhân vật dùng chung cặp đại từ
            (vd học sinh -> thầy: 'em/thầy'), nên dù dòng của chính người nói bị cắt, model vẫn có thể thấy đúng đại từ
            ở một dòng khác. 'exact' là mức nghiêm ngặt nhất, 'pron' cho biết đại từ đúng có CÓ MẶT trong prompt không.

Phạm vi 'ai có mặt' (--scopes):
  chunk | prev | chapter      : như step10
  window:N                    : chunk này + N đoạn liền trước trong cùng chương (giống kiểu 'nhìn lại N đoạn')

Dùng thử:
  python step10b_rule_coverage.py                                  # mặc định: 7 phạm vi x các trần 12/16/20/24
  python step10b_rule_coverage.py --chapters 1-10 --caps 16 20 24 32
  python step10b_rule_coverage.py --scopes chapter window:12 --worst 15 --detail-scope chapter --cap 16
  python step10b_rule_coverage.py --chapters 9-10 --scopes chapter --missing      # rule còn thiếu của chương val
"""
import argparse
import os
import sys
from collections import Counter
from dataclasses import replace

_STAGE1_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _STAGE1_DIR not in sys.path:
    sys.path.insert(0, _STAGE1_DIR)

from steps import step10_unlabeled as S10
from steps.step3_import_db import BOOK_KEY, get_book_id
from steps.step6_resolve_rules import resolve_rule
from steps.step7_chunking import chunk_paras
from steps.step9_context import NO_LISTENER, has_pronouns, load_world

DEFAULT_SCOPES = ("chunk", "prev", "chapter", "window:8", "window:12", "window:16", "window:20")
DEFAULT_CAPS = (12, 16, 20, 24)
UNLIMITED = 10 ** 6
REASON_VI = {
    "cut": "bị cắt bởi trần số dòng",
    "speaker_absent": "người nói không được nhận ra có mặt",
    "listener_absent": "người nghe không có mặt",
    "other": "khác (cần điều tra)",
}


# ---------------------------------------------------------------- phân tích tham số
def parse_scope(spec):
    """'chunk' | 'prev' | 'chapter' -> (spec, None);  'window:12' -> ('window', 12)."""
    if spec in S10.SCOPES:
        return spec, None
    if spec.startswith("window:"):
        try:
            n = int(spec.split(":", 1)[1])
        except ValueError:
            n = 0
        if n >= 1:
            return "window", n
    raise ValueError(f"phạm vi không hợp lệ: {spec!r} (dùng chunk | prev | chapter | window:N với N >= 1)")


def parse_chapters(text):
    """'1-10' hoặc '1,3,5-8' -> [1, 3, 5, 6, 7, 8]."""
    out = set()
    for part in str(text).split(","):
        part = part.strip()
        if not part:
            continue
        try:
            if "-" in part:
                a, b = part.split("-", 1)
                a, b = int(a), int(b)
                if a > b:
                    raise ValueError
                out.update(range(a, b + 1))
            else:
                out.add(int(part))
        except ValueError:
            raise ValueError(f"danh sách chương không hợp lệ: {text!r} (ví dụ: 1-10 hoặc 1,3,5-8)")
    if not out:
        raise ValueError("danh sách chương rỗng")
    return sorted(out)


# ---------------------------------------------------------------- văn bản dùng để nhận ra ai có mặt
def window_texts(paras, chunks, n):
    """Với mỗi chunk: văn bản của N đoạn liền trước chunk trong cùng chương (không gồm chính chunk)."""
    index = {p["pos"]: i for i, p in enumerate(paras)}
    out = []
    for c in chunks:
        start = index[c[0]["pos"]]
        out.append("\n".join(p["source"] for p in paras[max(0, start - n):start]))
    return out


def scope_texts(paras, chunks, spec):
    kind, n = parse_scope(spec)
    return window_texts(paras, chunks, n) if kind == "window" else S10.scope_texts(chunks, kind)


# ---------------------------------------------------------------- dòng <pronouns> (chưa cắt) và rule gold
def full_lines(w, chunk, scope_text):
    """Toàn bộ dòng xưng hô step10 sẽ đưa vào prompt NẾU không có trần, theo cách xếp CŨ của step10 (LEGACY),
    đúng thứ tự ưu tiên của nó. Cắt theo trần k chính là lấy k dòng đầu, nên một lần dựng đủ cho mọi giá trị k.
    (Cấu hình mới, DEFAULT, được đo bằng step10c_rule_variants với biến thể open+hero.)"""
    cfg = replace(S10.LEGACY, max_lines=UNLIMITED)
    ctx, _ = S10.build_context_unlabeled(w, chunk, scope_text, cfg)
    return ctx["pronouns"]


def line_key(line):
    return (line["speaker"], line["listener"], line["mode"], line["state"],
            line.get("self"), line.get("address"), line.get("refer"))


def gold_dialogue(w, chunk, only_confirmed=True):
    """Các câu thoại cần rule. Trả về (golds, missing, skipped):
    golds   : câu thoại có nhãn đã xác nhận VÀ resolve_rule tìm được rule
    missing : câu thoại có nhãn nhưng chưa có rule (không tính vào độ phủ)
    skipped : số câu thoại bị bỏ qua vì nhãn chưa xác nhận"""
    golds, missing, skipped = [], [], 0
    for p in chunk:
        if p["mode"] not in ("speech", "thought") or p["spk_id"] is None:
            continue
        if only_confirmed and not p["conf"]:
            skipped += 1
            continue
        rule = resolve_rule(w["rules"], p["spk_id"], p["lst_id"], p["mode"], p["state"], p["pos"])
        if rule is None or not has_pronouns(rule):
            missing.append(dict(chapter=p["chapter"], para=p["para"], speaker=p["spk"],
                                listener=p["lst"] or NO_LISTENER, mode=p["mode"], state=p["state"] or "normal"))
            continue
        lst = w["chars"][rule["listener"]]["name"] if rule["listener"] is not None else NO_LISTENER
        golds.append(dict(chapter=p["chapter"], para=p["para"], speaker=p["spk"], listener=lst, mode=p["mode"],
                          state=rule["state"],
                          key=(p["spk"], lst, p["mode"], rule["state"], rule["self"], rule["address"], rule["refer"])))
    return golds, missing, skipped


def locate(lines, gold):
    """Vị trí (từ 0) dòng đầu tiên khớp ở từng mức; None nếu không có dòng nào khớp."""
    found = {"exact": None, "pair": None, "speaker": None, "pron": None}
    want = (gold["key"][2],) + tuple(gold["key"][4:])         # (mode, self, address, refer)
    for i, ln in enumerate(lines):
        if found["pron"] is None and (ln["mode"], ln.get("self"), ln.get("address"), ln.get("refer")) == want:
            found["pron"] = i
        if found["speaker"] is None and ln["speaker"] == gold["speaker"]:
            found["speaker"] = i
        if found["pair"] is None and ln["speaker"] == gold["speaker"] and ln["listener"] == gold["listener"]:
            found["pair"] = i
        if found["exact"] is None and line_key(ln) == gold["key"]:
            found["exact"] = i
    return found


def is_hit(rec, level, cap):
    idx = rec["idx"][level]
    return idx is not None and idx < cap


def classify(rec, cap):
    """'ok' hoặc lý do mất dòng rule exact ở trần cap. rec['idx'] = kết quả của locate()."""
    ix = rec["idx"]
    if ix["exact"] is not None:
        return "ok" if ix["exact"] < cap else "cut"
    if ix["speaker"] is None:
        return "speaker_absent"
    if ix["pair"] is None:
        return "listener_absent"
    return "other"


# ---------------------------------------------------------------- chạy một phạm vi trên nhiều chương
def evaluate_scope(w, chapters, spec, only_confirmed=True):
    records, line_counts, missing, skipped = [], [], [], 0
    for ch in chapters:
        paras = w["paras"].get(ch, [])
        if not paras:
            continue
        chunks = chunk_paras(paras)
        for chunk, text in zip(chunks, scope_texts(paras, chunks, spec)):
            lines = full_lines(w, chunk, text)
            line_counts.append(len(lines))
            golds, miss, skip = gold_dialogue(w, chunk, only_confirmed)
            missing += miss
            skipped += skip
            for g in golds:
                records.append({**g, "idx": locate(lines, g)})
    return dict(spec=spec, records=records, line_counts=line_counts, missing=missing, skipped=skipped)


def coverage(records, level, cap):
    return sum(is_hit(r, level, cap) for r in records) / len(records) if records else None


def reason_counts(records, cap):
    return Counter(classify(r, cap) for r in records)


def auto_chapters(w):
    """Các chương có ít nhất một câu thoại đã xác nhận nhãn."""
    return sorted(ch for ch, paras in w["paras"].items()
                  if any(p["conf"] and p["spk_id"] is not None and p["mode"] in ("speech", "thought")
                         for p in paras))


# ---------------------------------------------------------------- in báo cáo
def pct(x):
    return "   -  " if x is None else f"{100 * x:5.1f}%"


def print_report(results, caps, cur_cap):
    r0 = results[0]
    n_gold = len(r0["records"])
    print(f"\nCâu thoại tính độ phủ: {n_gold} | chưa có rule (không tính): {len(r0['missing'])} | "
          f"nhãn chưa xác nhận (bỏ qua): {r0['skipped']} | chunk: {len(r0['line_counts'])}")
    if not n_gold:
        print("Không có câu thoại nào để đo.")
        return

    print("\n[1] Độ phủ CHÍNH XÁC (% câu thoại có đúng dòng rule trong <pronouns>) theo trần số dòng")
    head = f"{'phạm vi':<12}{'dòng TB':>8}{'dòng max':>9}" + "".join(f"{'@' + str(c):>8}" for c in caps) + f"{'@∞':>8}"
    print(head)
    for r in results:
        lc = r["line_counts"]
        row = f"{r['spec']:<12}{sum(lc) / len(lc):>8.1f}{max(lc):>9}"
        row += "".join(f"{pct(coverage(r['records'], 'exact', c)):>8}" for c in caps)
        row += f"{pct(coverage(r['records'], 'exact', UNLIMITED)):>8}"
        print(row)
    print("(@∞ = nếu không có trần: giới hạn trên của phạm vi đó)")

    print(f"\n[2] Tại trần hiện tại = {cur_cap}: bốn mức độ phủ và lý do mất")
    print(f"{'phạm vi':<12}{'exact':>8}{'pair':>8}{'speaker':>9}{'pron':>8}  mất do: cắt / người nói vắng / người nghe vắng / khác")
    for r in results:
        rc = reason_counts(r["records"], cur_cap)
        print(f"{r['spec']:<12}{pct(coverage(r['records'], 'exact', cur_cap)):>8}"
              f"{pct(coverage(r['records'], 'pair', cur_cap)):>8}{pct(coverage(r['records'], 'speaker', cur_cap)):>9}"
              f"{pct(coverage(r['records'], 'pron', cur_cap)):>8}"
              f"  {rc['cut']:>4} / {rc['speaker_absent']:>4} / {rc['listener_absent']:>4} / {rc['other']:>3}")


def print_worst(result, cap, n):
    c = Counter()
    example = {}
    for r in result["records"]:
        why = classify(r, cap)
        if why == "ok":
            continue
        k = (why, r["speaker"], r["listener"], r["mode"], r["state"])
        c[k] += 1
        example.setdefault(k, (r["chapter"], r["para"]))
    print(f"\n[3] {n} rule bị mất nhiều nhất (phạm vi {result['spec']}, trần {cap}):")
    if not c:
        print("  (không có)")
    for (why, spk, lst, mode, state), cnt in c.most_common(n):
        ch, para = example[(why, spk, lst, mode, state)]
        print(f"  {cnt:>4}  {REASON_VI[why]:<38} {spk} -> {lst} | {mode} | {state}   (vd chương {ch} đoạn {para})")
    if result["missing"]:
        m = Counter((x["speaker"], x["listener"], x["mode"], x["state"]) for x in result["missing"])
        print(f"\nCâu thoại chưa có rule (không tính vào độ phủ), {len(result['missing'])} câu, {len(m)} khoá:")
        for (spk, lst, mode, state), cnt in m.most_common(10):
            print(f"  {cnt:>4}  {spk} -> {lst} | {mode} | {state}")


def print_missing(result, max_positions=8):
    """Liệt kê TẤT CẢ câu thoại chưa có rule, gom theo khoá, kèm chương:đoạn để bổ sung rule."""
    miss = result["missing"]
    print(f"\n[4] Câu thoại CHƯA CÓ RULE: {len(miss)} câu")
    if not miss:
        print("  (không có)")
        return
    where = {}
    for m in miss:
        where.setdefault((m["speaker"], m["listener"], m["mode"], m["state"]), []).append((m["chapter"], m["para"]))
    for (spk, lst, mode, state), pos_list in sorted(where.items(), key=lambda kv: (-len(kv[1]), str(kv[0]))):
        shown = ", ".join(f"{ch}:{pa}" for ch, pa in pos_list[:max_positions])
        more = " ..." if len(pos_list) > max_positions else ""
        print(f"  {len(pos_list):>3}  {spk} -> {lst} | {mode} | {state}   [chương:đoạn] {shown}{more}")


# ---------------------------------------------------------------- CLI
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--chapters", help="vd 1-10 hoặc 1,3,5-8 (mặc định: mọi chương có thoại đã xác nhận)")
    ap.add_argument("--scopes", nargs="+", default=list(DEFAULT_SCOPES))
    ap.add_argument("--caps", nargs="+", type=int, default=list(DEFAULT_CAPS))
    ap.add_argument("--cap", type=int, default=S10.LEGACY.max_lines, help="trần cho bảng [2] và [3] (mặc định: trần cũ của step10)")
    ap.add_argument("--worst", type=int, default=0, metavar="N", help="in N rule bị mất nhiều nhất")
    ap.add_argument("--detail-scope", help="phạm vi dùng cho --worst (mặc định: phạm vi đầu tiên của --scopes)")
    ap.add_argument("--include-unconfirmed", action="store_true", help="tính cả nhãn chưa xác nhận")
    ap.add_argument("--missing", action="store_true", help="liệt kê mọi câu thoại chưa có rule kèm chương:đoạn")
    args = ap.parse_args()
    for s in args.scopes + ([args.detail_scope] if args.detail_scope else []):
        parse_scope(s)

    from steps.step2_check_db import get_conn
    conn = get_conn()
    try:
        cur = conn.cursor()
        w = load_world(cur, get_book_id(cur, BOOK_KEY))
    finally:
        conn.close()

    chapters = parse_chapters(args.chapters) if args.chapters else auto_chapters(w)
    print(f"Chương: {chapters[0]}..{chapters[-1]} ({len(chapters)} chương) | trần hiện tại: {args.cap}")
    results = [evaluate_scope(w, chapters, s, not args.include_unconfirmed) for s in args.scopes]
    print_report(results, args.caps, args.cap)
    if args.worst:
        spec = args.detail_scope or args.scopes[0]
        res = next((r for r in results if r["spec"] == spec), None) \
            or evaluate_scope(w, chapters, spec, not args.include_unconfirmed)
        print_worst(res, args.cap, args.worst)
    if args.missing:
        print_missing(results[0])


if __name__ == "__main__":
    main()
