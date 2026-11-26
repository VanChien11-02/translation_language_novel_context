"""analyze_rule_presence.py - Lỗi xưng hô của model có liên quan tới việc prompt KHÔNG NHÃN thiếu đúng dòng rule không?

Câu hỏi: với mỗi câu thoại val có nhãn gold, nếu dòng rule đúng của nó KHÔNG nằm trong khối <pronouns> của prompt không nhãn
thì model có hay vi phạm xưng hô hơn không?
  - Nếu CÓ (nhóm thiếu dòng vi phạm nhiều hơn hẳn): đầu tư vào độ phủ rule (thêm rule, thứ tự, trần dòng) sẽ giảm lỗi.
  - Nếu KHÔNG (hai nhóm gần nhau): nút thắt là khả năng suy luận người nói/người nghe của model.

Chỉ cần các file JSONL, nên chạy được ở máy bạn lẫn trên Kaggle:
  máy bạn : python analyze_rule_presence.py --bundle E:\\app\\translation_language_novel_context\\data\\export\\drive_bundle ^
                --samples qwen=runs\\qwen\\samples.jsonl --samples gemma=runs\\gemma\\samples.jsonl
  Kaggle  : python analyze_rule_presence.py --bundle /kaggle/input/<tên-dataset>/drive_bundle --samples /kaggle/working/runs/qwen/samples.jsonl
  (hoặc chỉ định riêng --val và --val-labeled)

Cần: samples.jsonl của lần chạy (có dòng set='unlabeled' và set='labeled'), val.jsonl và val_labeled.jsonl CỦA ĐÚNG BUNDLE đã train.
Script kiểm tra phần <source> của từng mẫu có khớp bundle không; nếu lệch thì cảnh báo (nhầm bundle).
Đặt cạnh pronoun_qa.py (src/shared)."""
import argparse
import json
import math
import os
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pronoun_qa as QA  # noqa: E402

UNLABELED, LABELED = "unlabeled", "labeled"


# ---------------------------------------------------------------- đọc dữ liệu
def load_jsonl(path):
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def index_labeled_paras(labeled_recs):
    """(chương, đoạn) -> (đoạn có nhãn, danh sách dòng rule của prompt có nhãn). Giống train_utils.index_labeled_paras."""
    idx = {}
    for lr in labeled_recs or []:
        ch = lr.get("chapter")
        prons = (lr.get("context") or {}).get("pronouns") or []
        for lp in lr.get("paras") or []:
            if lp.get("para") is not None:
                idx[(ch, lp["para"])] = (lp, prons)
    return idx


def source_of(rec):
    return "\n".join(f"[{p['id']}] {p['text']}" for p in rec["paras"])


# ---------------------------------------------------------------- khoá so khớp dòng rule
def line_key(r):
    return (r.get("speaker"), QA._norm_listener(r.get("listener")), r.get("mode"), r.get("state"),
            r.get("self"), r.get("address"), r.get("refer"))


def pron_key(r):
    return (r.get("mode"), r.get("self"), r.get("address"), r.get("refer"))


def rule_name(r):
    lst = QA._norm_listener(r.get("listener")) or "(không rõ)"
    return f"{r.get('speaker')} → {lst} | {r.get('mode')} | {r.get('state')}"


def checked_paragraphs(rec, lab_index):
    """Các đoạn của một mẫu mà generate_eval CÓ chấm xưng hô (có nhãn gold và có rule), kèm dòng rule gold."""
    out = []
    ch = rec["chapter"]
    for p in rec["paras"]:
        ref = lab_index.get((ch, p.get("para")))
        if not ref:
            continue
        lp, prons = ref
        if lp.get("mode") in ("speech", "thought") and lp.get("speaker") not in (None, "", "-"):
            line = QA.find_rule_line(prons, lp["speaker"], lp.get("listener"), lp["mode"], lp.get("state"))
            if line:
                out.append(dict(para=p["para"], rule=line))
    return out


def presence(rec, rule):
    """(đúng dòng rule có trong prompt?, có dòng nào cùng cặp đại từ bất kể ai nói?)"""
    lines = (rec.get("context") or {}).get("pronouns") or []
    exact = any(line_key(l) == line_key(rule) for l in lines)
    pron = any(pron_key(l) == pron_key(rule) for l in lines if l.get("speaker") != "Narrator")
    return exact, pron


# ---------------------------------------------------------------- thống kê
def wilson(k, n, z=1.96):
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, c - h), min(1.0, c + h))


def exact_sign_test(b, c):
    """p hai phía của kiểm định dấu (McNemar chính xác) cho b, c khác biệt."""
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    return min(1.0, 2 * sum(math.comb(n, i) for i in range(k + 1)) / 2 ** n)


def bad_paras(items, rec):
    """Tập số đoạn (para) bị đánh dấu vi phạm; hỗ trợ dict {'para'/'id'}, chuỗi ID cục bộ ('P13') hoặc số đoạn."""
    by_id = {p.get("id"): p.get("para") for p in rec.get("paras") or []}
    out = set()
    for b in items or ():
        if isinstance(b, dict):
            p = b.get("para") if b.get("para") is not None else by_id.get(b.get("id"))
        elif isinstance(b, int) and not isinstance(b, bool):
            p = b
        else:
            p = by_id.get(b)
        if p is not None:
            out.add(p)
    return out


def analyze(samples, val_unl, val_lab, cap=32):
    """Trả về dict(rows, unmatched, source_mismatch). rows: một dòng cho mỗi câu thoại được chấm trong mẫu không nhãn."""
    lab_index = index_labeled_paras(val_lab)
    unl_by = {(r["chapter"], r["para_start"]): r for r in val_unl}
    lab_by = {(r["chapter"], r["para_start"]): r for r in val_lab}
    lab_bad = {}                                         # (chương, đoạn) -> vi phạm ròng của model khi có nhãn
    unmatched = mismatch = 0
    for s in samples:
        if s.get("set") != LABELED:
            continue
        rec = lab_by.get((s["chapter"], s["para_start"]))
        if rec is None:
            unmatched += 1
            continue
        if s.get("source") is not None and s["source"] != source_of(rec):
            mismatch += 1
        bad = bad_paras(s.get("pron_bad"), rec) - bad_paras(s.get("gold_pron_bad"), rec)
        for lp in rec["paras"]:
            ref = lab_index.get((rec["chapter"], lp.get("para")))
            if not ref:
                continue
            line = QA.find_rule_line(ref[1], lp.get("speaker"), lp.get("listener"), lp.get("mode"), lp.get("state")) \
                if lp.get("mode") in ("speech", "thought") and lp.get("speaker") not in (None, "", "-") else None
            if line:
                lab_bad[(rec["chapter"], lp["para"])] = lp["para"] in bad
    rows = []
    for s in samples:
        if s.get("set") != UNLABELED:
            continue
        rec = unl_by.get((s["chapter"], s["para_start"]))
        if rec is None:
            unmatched += 1
            continue
        if s.get("source") is not None and s["source"] != source_of(rec):
            mismatch += 1
        bad_all = bad_paras(s.get("pron_bad"), rec)
        gold_bad = bad_paras(s.get("gold_pron_bad"), rec)
        n_lines = len((rec.get("context") or {}).get("pronouns") or [])
        for cp in checked_paragraphs(rec, lab_index):
            exact, pron = presence(rec, cp["rule"])
            para = cp["para"]
            rows.append(dict(chapter=rec["chapter"], para=para, rule=rule_name(cp["rule"]), exact=exact, pron=pron,
                             full=n_lines >= cap, bad=(para in bad_all and para not in gold_bad),
                             lab_bad=lab_bad.get((rec["chapter"], para))))
    return dict(rows=rows, unmatched=unmatched, source_mismatch=mismatch)


def rate_line(name, rows):
    n = len(rows)
    k = sum(r["bad"] for r in rows)
    lo, hi = wilson(k, n)
    return f"| {name} | {n} | {k} | {100 * k / n:.1f}% | {100 * lo:.1f}–{100 * hi:.1f}% |" if n else f"| {name} | 0 | 0 | - | - |"


def report(name, res, cap=32, top=12):
    rows = res["rows"]
    out = [f"## {name}", ""]
    if res["source_mismatch"]:
        out.append(f"> CẢNH BÁO: {res['source_mismatch']} mẫu có <source> KHÔNG khớp bundle: có thể bạn đang dùng nhầm "
                   f"val.jsonl/val_labeled.jsonl. Kết quả bên dưới không đáng tin.")
    if res["unmatched"]:
        out.append(f"> {res['unmatched']} mẫu không tìm thấy trong bundle (bỏ qua).")
    if not rows:
        out += ["Không có câu thoại nào được chấm.", ""]
        return "\n".join(out)
    out += [f"Câu thoại được chấm (có nhãn gold và có rule): **{len(rows)}**. Vi phạm = vi phạm ròng (đã trừ cờ oan ở bản gold).", ""]
    hdr = ["| nhóm | số câu | vi phạm | tỷ lệ | khoảng tin cậy 95% |", "|---|---|---|---|---|"]
    out += ["**A. Theo việc prompt không nhãn có ĐÚNG dòng rule hay không**", ""] + hdr
    has, lack = [r for r in rows if r["exact"]], [r for r in rows if not r["exact"]]
    out += [rate_line("có đúng dòng rule", has), rate_line("THIẾU đúng dòng rule", lack), rate_line("tất cả", rows), ""]
    out += ["**B. Nhóm thiếu dòng: có dòng nào cùng cặp đại từ (bất kể ai nói) không**", ""] + hdr
    out += [rate_line("thiếu dòng nhưng có cặp đại từ", [r for r in lack if r["pron"]]),
            rate_line("thiếu cả cặp đại từ", [r for r in lack if not r["pron"]]), ""]
    out += [f"**C. Vì sao thiếu dòng** (prompt có từ {cap} dòng xưng hô trở lên coi là 'đầy trần', nhiều khả năng dòng bị cắt)", ""] + hdr
    out += [rate_line("thiếu, prompt đầy trần", [r for r in lack if r["full"]]),
            rate_line("thiếu, prompt chưa đầy (nhân vật chưa được nhận ra)", [r for r in lack if not r["full"]]), ""]
    paired = [r for r in rows if r["lab_bad"] is not None]
    if paired:
        out += ["**D. So với CHÍNH model đó khi có nhãn, trên cùng câu thoại** (b = chỉ vi phạm khi không nhãn, c = chỉ vi phạm khi có nhãn)", "",
                "| nhóm | số cặp | không nhãn | có nhãn | b | c | p (kiểm định dấu) |", "|---|---|---|---|---|---|---|"]
        for label, grp in (("có đúng dòng rule", [r for r in paired if r["exact"]]),
                           ("THIẾU đúng dòng rule", [r for r in paired if not r["exact"]]), ("tất cả", paired)):
            if not grp:
                continue
            b = sum(r["bad"] and not r["lab_bad"] for r in grp)
            c = sum(r["lab_bad"] and not r["bad"] for r in grp)
            out.append(f"| {label} | {len(grp)} | {100 * sum(r['bad'] for r in grp) / len(grp):.1f}% | "
                       f"{100 * sum(bool(r['lab_bad']) for r in grp) / len(grp):.1f}% | {b} | {c} | {exact_sign_test(b, c):.3f} |")
        out.append("")
    miss = Counter(r["rule"] for r in lack)
    bad_miss = Counter(r["rule"] for r in lack if r["bad"])
    out += [f"**E. Khoá rule hay bị thiếu trong prompt không nhãn (top {top}), kèm số lần vi phạm**", "",
            "| khoá rule | số câu thiếu dòng | trong đó vi phạm |", "|---|---|---|"]
    out += [f"| {k.replace('|', chr(92) + '|')} | {n} | {bad_miss.get(k, 0)} |" for k, n in miss.most_common(top)]   # thoát dấu | trong bảng markdown
    out.append("")
    return "\n".join(out)


# ---------------------------------------------------------------- CLI
def parse_samples_arg(text):
    if "=" in text and not os.path.exists(text):
        name, path = text.split("=", 1)
        return name, path
    return os.path.splitext(os.path.basename(os.path.dirname(os.path.abspath(text))) or text)[0], text


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--bundle", help="thư mục drive_bundle (chứa val.jsonl và val_labeled.jsonl)")
    ap.add_argument("--val")
    ap.add_argument("--val-labeled")
    ap.add_argument("--samples", action="append", required=True, help="[tên=]đường/dẫn/samples.jsonl (lặp được)")
    ap.add_argument("--cap", type=int, default=32, help="trần số dòng <pronouns> của bundle (mặc định 32)")
    ap.add_argument("--out", help="ghi báo cáo ra file markdown")
    args = ap.parse_args(argv)
    val = args.val or (os.path.join(args.bundle, "val.jsonl") if args.bundle else None)
    val_lab = args.val_labeled or (os.path.join(args.bundle, "val_labeled.jsonl") if args.bundle else None)
    if not val or not val_lab:
        raise SystemExit("Cần --bundle, hoặc cả --val và --val-labeled")
    for p in (val, val_lab):
        if not os.path.exists(p):
            raise SystemExit(f"Không thấy {p}")
    val_unl, val_lab_recs = load_jsonl(val), load_jsonl(val_lab)
    parts = [f"# Lỗi xưng hô theo độ phủ rule của prompt (trần {args.cap} dòng)", ""]
    for arg in args.samples:
        name, path = parse_samples_arg(arg)
        if not os.path.exists(path):
            raise SystemExit(f"Không thấy {path}")
        parts.append(report(name, analyze(load_jsonl(path), val_unl, val_lab_recs, args.cap), args.cap))
    text = "\n".join(parts).rstrip()
    print(text)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(text + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
