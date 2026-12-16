"""Chấm lại các lần chạy ĐÃ CÓ bằng đúng val / val_labeled hiện tại, không cần dịch lại.

Vì sao cần: xưng hô được chấm bằng nhãn vàng và rule trong val_labeled.jsonl. Nếu bạn sửa rule hoặc nhãn, hay thêm chương vào
val_labeled giữa hai lần chạy, thì các lần chạy cũ và mới được chấm bằng HAI phiên bản khác nhau và không so sánh được
(dấu hiệu: số đoạn được kiểm `pronoun_checked` khác nhau cho cùng một tập val, số đoạn gold bị báo khác nhau).
Script này chấm lại từ `samples.jsonl` (đã lưu bản dịch của model) bằng bundle hiện tại, ghi đè `samples.jsonl` và `results.json["eval"]`
(giữ bản sao `.bak` lần đầu). Mỗi lần chạy được ghi `rescored_with` (hash val, val_labeled) để biết đã chấm bằng bản nào.

Dùng:  python rescore_runs.py --data-dir <drive_bundle hiện tại> runs/qwen3-4b_base_s1 runs/qwen3-4b_ch51_90_s1 ... [--dry-run]
Sau đó chạy lại compare_results.py và paired_compare.py. Chunk nào không còn trong val hiện tại sẽ làm script bỏ qua lần chạy đó (trừ khi --allow-unmatched).
Lưu ý: chấm lại KHÔNG sửa được prompt mà model đã nhận; nếu val.jsonl cũng đổi (vd thêm rule vào <pronouns>) thì phải dịch lại bằng --eval-only.
"""
import argparse
import datetime
import json
import os
import shutil
import sys
from collections import defaultdict


def load_context(data_dir):
    sys.path.insert(0, data_dir)
    import prompt_template as PT
    import train_utils as TU
    man, _train, val = TU.load_bundle(data_dir)                  # kiểm hash theo manifest
    val_labeled = TU.load_val_labeled(data_dir)
    key = lambda r: (r["chapter"], r["para_start"])
    return dict(PT=PT, TU=TU, index=TU.index_labeled_paras(val_labeled),
                recs={"unlabeled": {key(r): r for r in val}, "labeled": {key(r): r for r in val_labeled}},
                hashes=dict(val_sha256=TU.sha256_file(os.path.join(data_dir, "val.jsonl")),
                            val_labeled_sha256=TU.sha256_file(os.path.join(data_dir, "val_labeled.jsonl"))))


def backup_once(path):
    if os.path.exists(path) and not os.path.exists(path + ".bak"):
        shutil.copy2(path, path + ".bak")


def rescore_run(run_dir, ctx, dry_run=False, allow_unmatched=False):
    PT, TU = ctx["PT"], ctx["TU"]
    rpath, spath = os.path.join(run_dir, "results.json"), os.path.join(run_dir, "samples.jsonl")
    for p in (rpath, spath):
        if not os.path.isfile(p):
            raise FileNotFoundError(f"không thấy {p} (đường dẫn tuyệt đối: {os.path.abspath(p)}; thư mục hiện tại: {os.getcwd()}). "
                                    "Đường dẫn tương đối tính từ thư mục hiện tại của notebook: dùng %cd /kaggle/working hoặc đường dẫn tuyệt đối.")
    results = json.load(open(rpath, encoding="utf-8"))
    if results.get("rescored_with") == ctx["hashes"]:
        return dict(run=run_dir, skipped="đã chấm bằng đúng bundle này")
    samples = [json.loads(l) for l in open(spath, encoding="utf-8")]
    new_samples, per_set, unmatched, gold_bad_total = [], defaultdict(list), [], defaultdict(int)
    for s in samples:
        rec = ctx["recs"].get(s["set"], {}).get((s["chapter"], s["para_start"]))
        if rec is None:
            unmatched.append((s["set"], s["chapter"], s["para_start"]))
            new_samples.append(s)
            continue
        r = TU.score_output(rec, s["output"], labeled_index=ctx["index"])
        gold = TU.score_output(rec, PT.render_target(rec["paras"], rec["target"]), labeled_index=ctx["index"])
        gold_bad = [b["id"] for b in gold["pron_bad"]]
        new_samples.append(dict(s, flags=r["flags"], mean_sim=round(r["mean_sim"], 4), pron_bad=r["pron_bad"], gold_pron_bad=gold_bad))
        per_set[s["set"]].append(r)
        gold_bad_total[s["set"]] += len(gold_bad)
    if unmatched and not allow_unmatched:
        raise ValueError(f"{run_dir}: {len(unmatched)} chunk không có trong val hiện tại, vd {unmatched[:3]}; bundle khác lần chạy? "
                         "(dùng --allow-unmatched để bỏ qua)")
    old_eval = results.get("eval") or {}
    new_eval = {k: TU.summarize(v) for k, v in per_set.items()}
    ran_with = (results.get("bundle_sha256") or {}).get("val.jsonl")
    prompt_differs = bool(ran_with) and ran_with != ctx["hashes"]["val_sha256"]
    report = dict(run=run_dir, unmatched=len(unmatched), prompt_differs=prompt_differs,
                  sets={k: dict(before=(old_eval.get(k) or {}).get("pronoun_violations"), checked_before=(old_eval.get(k) or {}).get("pronoun_checked"),
                                after=v["pronoun_violations"], checked_after=v["pronoun_checked"], gold_bad=gold_bad_total[k])
                        for k, v in new_eval.items()})
    if not dry_run:
        backup_once(spath)
        backup_once(rpath)
        with open(spath, "w", encoding="utf-8") as f:
            for s in new_samples:
                f.write(json.dumps(s, ensure_ascii=False) + "\n")
        results["eval"] = {**old_eval, **new_eval}
        results["rescored_with"] = dict(ctx["hashes"])
        results["rescored_at"] = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        json.dump(results, open(rpath, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return report


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("run_dirs", nargs="+")
    ap.add_argument("--data-dir", required=True, help="drive_bundle HIỆN TẠI (val.jsonl, val_labeled.jsonl, manifest.json, prompt_template.py)")
    ap.add_argument("--dry-run", action="store_true", help="chỉ in thay đổi, không ghi")
    ap.add_argument("--allow-unmatched", action="store_true")
    args = ap.parse_args(argv)
    ctx = load_context(args.data_dir)
    for d in args.run_dirs:
        try:
            rep = rescore_run(d, ctx, args.dry_run, args.allow_unmatched)
        except (ValueError, FileNotFoundError) as e:
            print("LỖI:", e)
            continue
        if "skipped" in rep:
            print(f"{d}: bỏ qua ({rep['skipped']})")
            continue
        print(d + ("  [dry-run]" if args.dry_run else ""))
        if rep["prompt_differs"]:
            print("   CẢNH BÁO: lần chạy này dịch bằng val.jsonl KHÁC bundle hiện tại (prompt khác, vd số dòng <pronouns>). Chấm lại chỉ sửa phần\n"
                  "             chấm điểm, KHÔNG sửa bản dịch; muốn so sánh công bằng hãy chạy lại --eval-only với bundle hiện tại.")
        for k, v in rep["sets"].items():
            print(f"   {k:9s} vi phạm {v['before']}/{v['checked_before']} -> {v['after']}/{v['checked_after']}  (gold bị báo: {v['gold_bad']})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
