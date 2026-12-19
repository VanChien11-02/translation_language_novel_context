"""Đánh giá adapter trên hai tập validation và ghi dữ liệu theo mẫu."""

import json

from ..training import model_adapter


def _translate(model, ttok, PT, TU, args, recs, **options):
    return model_adapter.evaluate(
        model, ttok, recs, TU, PT, n=args.eval_n, temperature=args.temperature,
        top_p=args.top_p, top_k=args.top_k or None, repetition_penalty=args.rep_penalty,
        no_repeat_ngram_size=args.no_repeat_ngram, greedy=args.greedy, seed=args.sample_seed,
        ban_cjk=args.ban_cjk, batch_size=args.batch_size, batch_sort=args.batch_sort, **options)


def evaluate_new_chapters(model, ttok, PT, TU, args, recs, out):
    summary, rows = _translate(model, ttok, PT, TU, args, recs, reference_free=True)
    summary["input_sha256"] = TU.sha256_file(str(args.new_chapters))
    with (out / "new_chapters.jsonl").open("w", encoding="utf-8") as stream:
        for row in rows:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
    print("Chương mới", summary)
    return summary


def evaluate_sets(model, ttok, PT, TU, args, val_unlabeled, val_labeled):
    sets = {"labeled": val_labeled, "unlabeled": val_unlabeled}
    summary, samples = {}, []
    for key in args.eval_sets.split(","):
        recs = sets[key]
        if not recs:
            continue
        summ, results = _translate(model, ttok, PT, TU, args, recs, labeled_recs=val_labeled)
        summary[key] = summ
        print(key, summ)
        print(f"  tốc độ: {summ['timing']['sec_per_chunk']}s/chunk, khoảng {summ['timing']['tok_per_s']} token/s, batch {summ['timing']['batch_size']}, "
              f"{summ['timing']['steps_per_s']} bước/s, hiệu suất lô {summ['timing']['decode_efficiency']}")
        labeled_index = TU.index_labeled_paras(val_labeled)
        for r, rec in zip(results, recs):
            gold_text = PT.render_target(rec["paras"], rec["target"])
            # đoạn mà CHÍNH bản gold cũng bị báo vi phạm (rule/nhãn chưa khớp): không tính lỗi của model ở đó
            gold_bad = [b["id"] for b in TU.score_output(rec, gold_text, labeled_index=labeled_index)["pron_bad"]]
            samples.append(dict(set=key, chapter=r["chapter"], para_start=r["para_start"], flags=r["flags"], gold_pron_bad=gold_bad,
                                mean_sim=round(r["mean_sim"], 4), pron_bad=r["pron_bad"], output=r["output"], seconds=r.get("seconds"), tokens_out=r.get("tokens_out"),
                                pron_review=r.get("pron_review", []), reference_pron_review=r.get("reference_pron_review", []),
                                gold=PT.render_target(rec["paras"], rec["target"]),
                                source="\n".join(f"[{p['id']}] {p['text']}" for p in rec["paras"])))
    return summary, samples
