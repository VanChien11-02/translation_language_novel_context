"""Gom runs/<model>/results.json + samples.jsonl thành bảng so sánh và file đọc tay.
Dùng:  python compare_results.py runs [max_chars]   (max_chars=0: in đầy đủ, mặc định 900) ->  in bảng + ghi runs/compare.md, samples_compare.md, issues.md
Lưu ý: KHÔNG so train_loss giữa các model (khác tokenizer nên khác số token). So các cột bên dưới và ĐỌC samples_compare.md."""
import glob
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
if __package__:
    from . import quality_checks as Q
else:
    import quality_checks as Q


def load(runs):
    out = {}
    for p in sorted(glob.glob(os.path.join(runs, "*", "results.json"))):
        d = json.load(open(p, encoding="utf-8"))
        s = os.path.join(os.path.dirname(p), "samples.jsonl")
        d["_samples"] = [json.loads(l) for l in open(s, encoding="utf-8")] if os.path.exists(s) else []
        out[d["model"]] = d
    return out


def gen_label(d):
    a = d.get("args") or {}
    if a.get("greedy"):
        return "greedy rep=%s" % a.get("rep_penalty", "-")
    return "T=%s p=%s k=%s rep=%s nr=%s" % (a.get("temperature", "-"), a.get("top_p", "-"), a.get("top_k", "-"),
                                          a.get("rep_penalty", "-"), a.get("no_repeat_ngram", "-"))


def table(res):
    cols = ["run", "tập val", "para_ok", "vi phạm xưng hô", "vi phạm ròng", "giống gold", "mẫu lặp(>=%d)" % Q.LOOP_AT, "lặp max",
            "đoạn lệch số", "chunk lẫn chữ Hán", "chunk chuỗi ký tự lặp", "tên riêng nhớ", "train s", "sampling"]
    rows = []
    for m, d in res.items():
        for key, e in d["eval"].items():
            ss = [s for s in d["_samples"] if s["set"] == key]
            q = Q.aggregate(ss)
            net = sum(1 for s in ss for b in s["pron_bad"] if b["id"] not in s["gold_pron_bad"]) if ss and all("gold_pron_bad" in s for s in ss) else None
            rows.append([m, key, e["para_ok_rate"], "%s (%s/%s)" % (e["pronoun_violation_rate"], e["pronoun_violations"], e["pronoun_checked"]),
                         net, e["mean_similarity_to_gold"], q["loop_samples"], q["max_loop"], q["num_diff_paras"], q["cjk_chunks"], q["run_chunks"],
                         q["name_recall"], d.get("train_seconds"), gen_label(d)])
    fmt = lambda v: "-" if v is None else str(v)
    lines = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    lines += ["| " + " | ".join(fmt(v) for v in r) + " |" for r in rows]
    return "\n".join(lines)


def issues(res, top_names=12):
    """File đọc tay: từng chỗ vòng lặp, số lệch, tên riêng thiếu (heuristic, có báo nhầm)."""
    lines = ["# Chỗ cần đọc tay (heuristic từ quality_checks.py)"]
    for m, d in res.items():
        for key in d["eval"]:
            ss = [s for s in d["_samples"] if s["set"] == key]
            lines.append(f"\n## {m} | {key}")
            miss = {}
            for s in ss:
                a = Q.analyze(s)
                tag = f"ch.{s['chapter']} đoạn {s['para_start']}"
                gold_ids, out_ids = list(Q.paragraphs(s["gold"])), list(Q.paragraphs(s["output"]))
                missing_ids = [p for p in gold_ids if p not in out_ids]
                extra_ids = [p for p in out_ids if p not in gold_ids]
                if missing_ids or extra_ids or s["flags"]:
                    lines.append(f"- ĐOẠN {tag}: gold {len(gold_ids)} đoạn, bản dịch {len(out_ids)}; thiếu {missing_ids or '-'}; thừa {extra_ids or '-'}; cờ {s['flags'] or '-'}")
                if a["cjk"] > a["cjk_gold"]:
                    lines.append(f"- LẪN CHỮ HÁN/NHẬT/HÀN {tag}: {a['cjk']} ký tự (gold: {a['cjk_gold']})")
                if a["run"] >= Q.RUN_AT and a["run"] > a["run_gold"]:
                    lines.append(f"- CHUỖI KÝ TỰ LẶP {tag}: chuỗi dài {a['run']} (gold: {a['run_gold']})")
                if a["loop"] >= Q.LOOP_AT:
                    lines.append(f"- VÒNG LẶP {tag}: cụm 3 từ lặp {a['loop']} lần (gold tối đa {a['loop_gold']})")
                for pid, only_gold, only_out in a["num_diffs"]:
                    lines.append(f"- SỐ {tag} {pid}: gold có {only_gold or '-'}; bản dịch có {only_out or '-'}")
                for n in a["names_missing"]:
                    miss[n] = miss.get(n, 0) + 1
            if miss:
                top = sorted(miss.items(), key=lambda kv: -kv[1])[:top_names]
                lines.append("- Tên/thuật ngữ trong gold mà bản dịch không có (số lần): " + ", ".join(f"{k} {v}" for k, v in top))
    return "\n".join(lines)


def side_by_side(res, max_chars=900):
    max_chars = max_chars or 10 ** 9      # 0 = không cắt
    models = list(res)
    keys = sorted({(s["set"], s["chapter"], s["para_start"]) for d in res.values() for s in d["_samples"]})
    lines = ["# So sánh bản dịch (%s)" % ("đầy đủ" if max_chars >= 10 ** 9 else "CẮT mỗi bản ở %d ký tự, không dùng để đếm đoạn" % max_chars)]
    for k in keys:
        lines.append(f"\n## {k[0]} | chương {k[1]} đoạn {k[2]}")
        gold = next((s["gold"] for d in res.values() for s in d["_samples"] if (s["set"], s["chapter"], s["para_start"]) == k), "")
        lines.append(f"**gold**\n\n{gold[:max_chars]}\n")
        for m in models:
            s = next((x for x in res[m]["_samples"] if (x["set"], x["chapter"], x["para_start"]) == k), None)
            if s:
                bad = f" | vi phạm xưng hô: {[b['tokens'] for b in s['pron_bad']]}" if s["pron_bad"] else ""
                lines.append(f"**{m}** (flags {s['flags']}, sim {s['mean_sim']}{bad})\n\n{s['output'][:max_chars]}\n")
    return "\n".join(lines)


if __name__ == "__main__":
    runs = sys.argv[1] if len(sys.argv) > 1 else "runs"
    res = load(runs)
    if not res:
        sys.exit(f"không thấy {runs}/*/results.json")
    t = table(res)
    print(t)
    open(os.path.join(runs, "compare.md"), "w", encoding="utf-8").write(t + "\n")
    open(os.path.join(runs, "samples_compare.md"), "w", encoding="utf-8").write(side_by_side(res, int(sys.argv[2]) if len(sys.argv) > 2 else 900))
    open(os.path.join(runs, "issues.md"), "w", encoding="utf-8").write(issues(res))
