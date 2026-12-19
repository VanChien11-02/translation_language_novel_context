import unittest

from src.STAGE2_FINE_TUNE_MODEL.evaluation import paired_compare as P


def metrics_map(vals):
    return {(10, i): dict(pron=v, numdiff=0.0, fail=0.0, artifact=0.0, sim=0.7) for i, v in enumerate(vals)}


class Paired(unittest.TestCase):
    def test_identical_runs_not_distinguishable(self):
        A = metrics_map([1, 0, 2, 1, 0, 3, 1, 2])
        rows, n = P.compare(A, dict(A), boot=500)
        self.assertEqual(n, 8)
        pron = rows[0]
        self.assertEqual(pron[3], 0)
        self.assertEqual(pron[-1], "chưa phân biệt được")

    def test_consistently_better_run_detected(self):
        B = metrics_map([2, 3, 2, 4, 3, 2, 3, 4, 2, 3])
        A = {k: dict(v, pron=v["pron"] - 1) for k, v in B.items()}            # A luôn ít hơn B đúng 1 lỗi mỗi chunk
        rows, _ = P.compare(A, B, boot=500)
        self.assertEqual(rows[0][-1], "A tốt hơn")
        self.assertEqual((rows[0][6], rows[0][7]), (10, 0))

    def test_noisy_difference_not_significant(self):
        A = metrics_map([1, 4, 0, 3, 2, 5, 0, 1])
        B = metrics_map([3, 2, 2, 1, 4, 3, 2, 0])                              # lúc hơn lúc kém
        rows, _ = P.compare(A, B, boot=500)
        self.assertEqual(rows[0][-1], "chưa phân biệt được")

    def test_only_common_chunks_compared(self):
        A, B = metrics_map([1, 1, 1]), metrics_map([1, 1])
        self.assertEqual(P.compare(A, B, boot=100)[1], 2)

    def test_chunk_metrics_flags_structure_failure(self):
        s = dict(gold="[P1] a\n[P2] b", output="[P1] a", flags=["para_mismatch"], pron_bad=[], mean_sim=0.5)
        self.assertEqual(P.chunk_metrics(s)["fail"], 1.0)
        ok = dict(gold="[P1] a\n[P2] b", output="[P1] a\n[P2] b", flags=[], pron_bad=[{"id": "P1"}, {"id": "P2"}], mean_sim=0.9)
        m = P.chunk_metrics(ok)
        self.assertEqual((m["fail"], m["pron"]), (0.0, 2))

    def test_artifact_metric_flags_cjk_and_char_runs_only_when_not_in_gold(self):
        base = dict(gold="[P1] Thầy rất khắt khe.", flags=[], pron_bad=[], mean_sim=0.5)
        self.assertEqual(P.chunk_metrics(dict(base, output="[P1] Thầy rất khắt刻."))["artifact"], 1.0)
        self.assertEqual(P.chunk_metrics(dict(base, output="[P1] Thầy rất khắt khe yyyyy."))["artifact"], 1.0)
        self.assertEqual(P.chunk_metrics(dict(base, output="[P1] Thầy rất khắt khe."))["artifact"], 0.0)
        gold_run = dict(base, gold="[P1] Aaaaaa!", output="[P1] Aaaaaa!")        # gold vốn có chuỗi dài: không tính là lỗi
        self.assertEqual(P.chunk_metrics(gold_run)["artifact"], 0.0)

    def test_gold_violation_paragraphs_are_not_counted(self):
        s = dict(gold="[P1] a\n[P2] b", output="[P1] a\n[P2] b", flags=[], mean_sim=0.9,
                 pron_bad=[{"id": "P1"}, {"id": "P2"}], gold_pron_bad=["P1"])
        self.assertEqual(P.chunk_metrics(s)["pron"], 1)
        s.pop("gold_pron_bad")                       # dữ liệu cũ không có khóa này: đếm hết
        self.assertEqual(P.chunk_metrics(s)["pron"], 2)

    def make_run(self, root, name, val, vl):
        import json
        import os
        d = os.path.join(root, name)
        os.makedirs(d)
        json.dump({"bundle_sha256": {"val.jsonl": val, "val_labeled.jsonl": vl}}, open(os.path.join(d, "results.json"), "w"))
        return d

    def test_different_bundles_are_flagged(self):
        import tempfile
        with tempfile.TemporaryDirectory() as r:
            a1 = self.make_run(r, "after_s1", "bbbbbbbb11", "7ee05f3322")
            b1 = self.make_run(r, "base_s1", "c50cc78e22", "44261d3633")
            probs = P.check_same_bundle([a1], [b1])
            self.assertEqual(len(probs), 1)
            self.assertIn("after_s1=(bbbbbbbb,7ee05f33)", probs[0])
            self.assertIn("base_s1=(c50cc78e,44261d36)", probs[0])

    def test_same_bundle_passes_and_missing_hash_noted(self):
        import os
        import tempfile
        with tempfile.TemporaryDirectory() as r:
            a1 = self.make_run(r, "a", "v", "l")
            b1 = self.make_run(r, "b", "v", "l")
            self.assertEqual(P.check_same_bundle([a1], [b1]), [])
            c1 = os.path.join(r, "c")
            os.makedirs(c1)                                              # không có results.json
            self.assertEqual(len(P.check_same_bundle([a1], [c1])), 1)

    def test_no_common_chunks_returns_empty_instead_of_crashing(self):
        self.assertEqual(P.compare(metrics_map([1]), {(99, 0): dict(pron=1, numdiff=0, fail=0, artifact=0, sim=0.5)}, boot=50), ([], 0))

    def test_same_bundle_with_different_batch_sizes_is_not_comparable(self):
        import json
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as root:
            dirs = [self.make_run(root, name, "v", "l") for name in ("old", "new")]
            for directory, batch in zip(dirs, (1, 4)):
                path = Path(directory) / "results.json"
                data = json.loads(path.read_text())
                data["args"] = {"batch_size": batch, "greedy": True}
                path.write_text(json.dumps(data))
            self.assertEqual(P.check_generation(dirs), ["batch_size"])

    def test_by_chapter_rows_and_render(self):
        def mm(ch, vals):
            return {(ch, i): dict(pron=v, numdiff=0.0, fail=0.0, artifact=0.0, sim=0.7) for i, v in enumerate(vals)}
        A = {**mm(10, [1, 1, 1]), **mm(60, [3, 3])}
        B = {**mm(10, [1, 0, 1]), **mm(60, [1, 1])}
        rows = P.by_chapter_rows(A, B)
        self.assertEqual([(r[0], r[1]) for r in rows], [(10, 3), (60, 2)])
        self.assertAlmostEqual(rows[0][2]["pron"][2], 1 / 3)
        self.assertAlmostEqual(rows[1][2]["pron"][2], 2.0)
        text = P.render_by_chapter(rows)
        self.assertIn("| 60 | 2 |", text)
        self.assertIn("KHÔNG có khoảng tin cậy", text)


if __name__ == "__main__":
    unittest.main()
