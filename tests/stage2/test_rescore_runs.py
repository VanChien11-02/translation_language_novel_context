import json
import os
import sys
import tempfile
import unittest

BUNDLE = os.environ.get("BUNDLE")
sys.path.insert(0, BUNDLE or ".")
from src.STAGE2_FINE_TUNE_MODEL.evaluation import rescore_runs as RR                       # noqa: E402


@unittest.skipUnless(BUNDLE, "đặt BUNDLE=<drive_bundle v2>")
class Rescore(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx = RR.load_context(BUNDLE)

    def make_run(self, scored_without_labels=True, extra_chunk=False):
        PT, TU = self.ctx["PT"], self.ctx["TU"]
        d = tempfile.mkdtemp()
        samples, per = [], []
        for st in ("unlabeled", "labeled"):
            for rec in list(self.ctx["recs"][st].values())[:3]:
                out = PT.render_target(rec["paras"], rec["target"])          # model "hoàn hảo": bản dịch = gold
                r = TU.score_output(rec, out, labeled_index=None if scored_without_labels else self.ctx["index"])
                per.append((st, r))
                samples.append(dict(set=st, chapter=r["chapter"], para_start=r["para_start"], flags=r["flags"], mean_sim=0.5,
                                    pron_bad=r["pron_bad"], output=out, gold=out))
        if extra_chunk:
            samples.append(dict(set="unlabeled", chapter=999, para_start=1, flags=[], mean_sim=0.5, pron_bad=[], output="[P1] x", gold="[P1] x"))
        with open(os.path.join(d, "samples.jsonl"), "w", encoding="utf-8") as f:
            for s in samples:
                f.write(json.dumps(s, ensure_ascii=False) + "\n")
        ev = {st: TU.summarize([r for s2, r in per if s2 == st]) for st in ("unlabeled", "labeled")}
        json.dump(dict(model="x", eval=ev), open(os.path.join(d, "results.json"), "w"))
        return d, ev

    def test_stale_scoring_without_labels_is_fixed(self):
        d, ev = self.make_run(scored_without_labels=True)
        self.assertEqual(ev["unlabeled"]["pronoun_checked"], 0)                        # chấm cũ: không có nhãn nên không kiểm được gì
        rep = RR.rescore_run(d, self.ctx)
        self.assertGreater(rep["sets"]["unlabeled"]["checked_after"], 0)
        res = json.load(open(os.path.join(d, "results.json")))
        self.assertEqual(res["eval"]["unlabeled"]["pronoun_checked"], rep["sets"]["unlabeled"]["checked_after"])
        self.assertEqual(res["rescored_with"], self.ctx["hashes"])
        samples = [json.loads(l) for l in open(os.path.join(d, "samples.jsonl"), encoding="utf-8")]
        for s in samples:                                                               # bản dịch = gold nên vi phạm ròng phải bằng 0
            self.assertEqual(len([b for b in s["pron_bad"] if b["id"] not in s["gold_pron_bad"]]), 0)
        self.assertTrue(os.path.exists(os.path.join(d, "samples.jsonl.bak")))
        self.assertTrue(os.path.exists(os.path.join(d, "results.json.bak")))

    def test_idempotent_and_backup_not_overwritten(self):
        d, _ = self.make_run()
        RR.rescore_run(d, self.ctx)
        bak = open(os.path.join(d, "samples.jsonl.bak"), "rb").read()
        self.assertIn("skipped", RR.rescore_run(d, self.ctx))
        self.assertEqual(open(os.path.join(d, "samples.jsonl.bak"), "rb").read(), bak)

    def test_dry_run_writes_nothing(self):
        d, _ = self.make_run()
        before = open(os.path.join(d, "samples.jsonl"), "rb").read()
        RR.rescore_run(d, self.ctx, dry_run=True)
        self.assertEqual(open(os.path.join(d, "samples.jsonl"), "rb").read(), before)
        self.assertFalse(os.path.exists(os.path.join(d, "samples.jsonl.bak")))

    def test_prompt_difference_detected_from_bundle_hash(self):
        d, _ = self.make_run()
        res = json.load(open(os.path.join(d, "results.json")))
        res["bundle_sha256"] = {"val.jsonl": "khac-hash"}
        json.dump(res, open(os.path.join(d, "results.json"), "w"))
        self.assertTrue(RR.rescore_run(d, self.ctx, dry_run=True)["prompt_differs"])
        res["bundle_sha256"] = {"val.jsonl": self.ctx["hashes"]["val_sha256"]}
        json.dump(res, open(os.path.join(d, "results.json"), "w"))
        self.assertFalse(RR.rescore_run(d, self.ctx, dry_run=True)["prompt_differs"])

    def test_missing_files_give_clear_error(self):
        d = tempfile.mkdtemp()
        with self.assertRaises(FileNotFoundError) as cm:
            RR.rescore_run(os.path.join(d, "khong_co"), self.ctx)
        self.assertIn("thư mục hiện tại", str(cm.exception))

    def test_cli_continues_after_a_missing_run(self):
        good, _ = self.make_run()
        rc = RR.main(["--data-dir", BUNDLE, "/không/tồn/tại", good, "--dry-run"])
        self.assertEqual(rc, 0)

    def test_unmatched_chunk_refused_unless_allowed(self):
        d, _ = self.make_run(extra_chunk=True)
        with self.assertRaises(ValueError):
            RR.rescore_run(d, self.ctx)
        rep = RR.rescore_run(d, self.ctx, allow_unmatched=True)
        self.assertEqual(rep["unmatched"], 1)


if __name__ == "__main__":
    unittest.main()
