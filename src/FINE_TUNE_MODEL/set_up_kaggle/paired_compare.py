"""So sánh THEO CẶP hai (nhóm) lần chạy trên cùng các chunk val, kèm khoảng tin cậy bootstrap.

Vì sao: gộp tất cả đoạn rồi so tỉ lệ bỏ qua việc mọi model dịch CÙNG các chunk; chunk khó thì model nào cũng sai. So từng chunk
rồi lấy chênh lệch trung bình (và bootstrap trên chunk) loại bỏ phần đó và cho biết chênh lệch có vượt nhiễu hay không.
Nhiều seed của cùng một model được lấy trung bình theo chunk trước khi so.

Dùng:
  python paired_compare.py A B [--set unlabeled] [--boot 10000] [--split-at 50] [--by-chapter]
  A, B là danh sách thư mục run ngăn bởi dấu phẩy, vd:
  python paired_compare.py runs/qwen3-4b_s1,runs/qwen3-4b_s2 runs/gemma-3-4b_s1,runs/gemma-3-4b_s2 --set unlabeled
Chênh lệch = A - B cho mỗi chỉ số (chỉ số "lỗi": thấp hơn là tốt hơn).
"""
import argparse
import json
import os
import random
import statistics as st
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import quality_checks as Q

METRICS = [  # (khóa, nhãn, True nếu thấp hơn là tốt hơn)
    ("pron", "vi phạm xưng hô ròng / chunk (trừ đoạn gold cũng bị báo)", True),
    ("numdiff", "đoạn lệch số / chunk", True),
    ("fail", "chunk hỏng cấu trúc (lặp / thừa / thiếu đoạn)", True),
    ("sim", "độ giống gold (thô)", False),
]


def chunk_metrics(sample):
    gold_ids, out_ids = list(Q.paragraphs(sample["gold"])), list(Q.paragraphs(sample["output"]))
    bad_structure = Q.loop_score(sample["output"]) >= Q.LOOP_AT or gold_ids != out_ids or "para_mismatch" in sample.get("flags", [])
    skip = set(sample.get("gold_pron_bad") or [])             # đoạn mà gold cũng bị báo: không tính cho model
    pron = sum(1 for b in sample["pron_bad"] if not (isinstance(b, dict) and b.get("id") in skip))
    return dict(pron=pron, numdiff=len(Q.number_diffs(sample["output"], sample["gold"])),
                fail=1.0 if bad_structure else 0.0, sim=sample["mean_sim"])


def load_group(dirs, which):
    """{(chapter, para_start): {metric: giá trị trung bình qua các seed}}"""
    per = {}
    for d in dirs:
        for line in open(os.path.join(d, "samples.jsonl"), encoding="utf-8"):
            s = json.loads(line)
            if which and s["set"] != which:
                continue
            per.setdefault((s["chapter"], s["para_start"]), []).append(chunk_metrics(s))
    return {k: {m: st.mean(x[m] for x in v) for m, _, _ in METRICS} for k, v in per.items()}


def bootstrap_ci(diffs, boot=10000, seed=13, alpha=0.05):
    rng, n = random.Random(seed), len(diffs)
    means = sorted(st.mean(rng.choices(diffs, k=n)) for _ in range(boot))
    return means[int(alpha / 2 * boot)], means[int((1 - alpha / 2) * boot) - 1]


def compare(A, B, boot=10000):
    keys = sorted(set(A) & set(B))
    if not keys:
        return [], 0
    rows = []
    for m, label, lower_better in METRICS:
        diffs = [A[k][m] - B[k][m] for k in keys]
        lo, hi = bootstrap_ci(diffs, boot) if len(diffs) > 1 else (float("nan"),) * 2
        better = sum((d < 0) if lower_better else (d > 0) for d in diffs)
        worse = sum((d > 0) if lower_better else (d < 0) for d in diffs)
        sig = "A tốt hơn" if (hi < 0 if lower_better else lo > 0) else "B tốt hơn" if (lo > 0 if lower_better else hi < 0) else "chưa phân biệt được"
        rows.append((label, st.mean(A[k][m] for k in keys), st.mean(B[k][m] for k in keys), st.mean(diffs), lo, hi, better, worse, len(keys), sig))
    return rows, len(keys)


def render(rows, n_chunks, nameA, nameB):
    out = [f"So sánh theo cặp trên {n_chunks} chunk chung: A = {nameA} | B = {nameB}", "",
           "| chỉ số | A | B | A-B | CI 95% của A-B | A tốt hơn / B tốt hơn (chunk) | kết luận |", "|---|---|---|---|---|---|---|"]
    for label, a, b, d, lo, hi, better, worse, _, sig in rows:
        out.append(f"| {label} | {a:.3f} | {b:.3f} | {d:+.3f} | [{lo:+.3f}, {hi:+.3f}] | {better} / {worse} | {sig} |")
    out += ["", "CI chứa 0 nghĩa là chênh lệch nằm trong nhiễu của tập val này; muốn chắc hơn cần thêm chunk (thêm chương val), không chỉ thêm seed."]
    return "\n".join(out)


def by_chapter_rows(A, B):
    """[(chương, số chunk, {metric: (A, B, A-B)})] cho từng chương; không có khoảng tin cậy vì mỗi chương chỉ vài chunk."""
    rows = []
    for ch in sorted({k[0] for k in set(A) & set(B)}):
        keys = [k for k in set(A) & set(B) if k[0] == ch]
        rows.append((ch, len(keys), {m: (st.mean(A[k][m] for k in keys), st.mean(B[k][m] for k in keys),
                                         st.mean(A[k][m] - B[k][m] for k in keys)) for m, _, _ in METRICS}))
    return rows


def render_by_chapter(rows):
    out = ["| chương | chunk | xưng hô ròng A | B | A-B | lệch số A-B | hỏng cấu trúc A-B | giống gold A-B |", "|---|---|---|---|---|---|---|---|"]
    for ch, n, m in rows:
        out.append(f"| {ch} | {n} | {m['pron'][0]:.3f} | {m['pron'][1]:.3f} | {m['pron'][2]:+.3f} | {m['numdiff'][2]:+.3f} | "
                   f"{m['fail'][2]:+.3f} | {m['sim'][2]:+.4f} |")
    out.append("")
    out.append("Mỗi chương chỉ vài chunk nên KHÔNG có khoảng tin cậy; chỉ dùng để xem chênh lệch tập trung ở chương nào.")
    return "\n".join(out)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("a")
    ap.add_argument("b")
    ap.add_argument("--set", default=None, help="labeled | unlabeled (mặc định: tất cả)")
    ap.add_argument("--boot", type=int, default=10000)
    ap.add_argument("--by-chapter", action="store_true", help="thêm bảng chênh lệch theo từng chương")
    ap.add_argument("--split-at", type=int, help="tách thêm hai bảng: chương <= N (chương cũ, đo mức quên) và chương > N (chương mới)")
    args = ap.parse_args()
    A, B = load_group(args.a.split(","), args.set), load_group(args.b.split(","), args.set)
    rows, n = compare(A, B, args.boot)
    if not n:
        sys.exit("không có chunk chung giữa hai nhóm")
    print(render(rows, n, args.a, args.b))
    if args.split_at is not None:
        for label, pred in ((f"chương <= {args.split_at}", lambda k: k[0] <= args.split_at), (f"chương > {args.split_at}", lambda k: k[0] > args.split_at)):
            Ai, Bi = {k: v for k, v in A.items() if pred(k)}, {k: v for k, v in B.items() if pred(k)}
            r2, n2 = compare(Ai, Bi, args.boot)
            print(f"\n### {label}" + ("" if n2 else ": không có chunk chung"))
            if n2:
                print(render(r2, n2, "A", "B"))
    if args.by_chapter:
        print("\n### Theo từng chương\n")
        print(render_by_chapter(by_chapter_rows(A, B)))
