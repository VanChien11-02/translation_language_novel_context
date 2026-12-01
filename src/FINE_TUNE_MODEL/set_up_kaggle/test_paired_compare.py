import unittest

import paired_compare as P


def metrics_map(vals):
    return {(10, i): dict(pron=v, numdiff=0.0, fail=0.0, sim=0.7) for i, v in enumerate(vals)}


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

    def test_gold_violation_paragraphs_are_not_counted(self):
        s = dict(gold="[P1] a\n[P2] b", output="[P1] a\n[P2] b", flags=[], mean_sim=0.9,
                 pron_bad=[{"id": "P1"}, {"id": "P2"}], gold_pron_bad=["P1"])
        self.assertEqual(P.chunk_metrics(s)["pron"], 1)
        s.pop("gold_pron_bad")                       # dữ liệu cũ không có khóa này: đếm hết
        self.assertEqual(P.chunk_metrics(s)["pron"], 2)

    def test_no_common_chunks_returns_empty_instead_of_crashing(self):
        self.assertEqual(P.compare(metrics_map([1]), {(99, 0): dict(pron=1, numdiff=0, fail=0, sim=0.5)}, boot=50), ([], 0))

    def test_by_chapter_rows_and_render(self):
        def mm(ch, vals):
            return {(ch, i): dict(pron=v, numdiff=0.0, fail=0.0, sim=0.7) for i, v in enumerate(vals)}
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
