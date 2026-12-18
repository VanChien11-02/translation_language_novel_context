import unittest

from src.STAGE2_FINE_TUNE_MODEL.training import data_select as D


def recs():
    return [dict(chapter=c, i=i) for c in range(1, 11) for i in range(10)]     # 10 chương x 10 mẫu


class Select(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(D.parse_chapters("31-33"), {31, 32, 33})
        self.assertEqual(D.parse_chapters("1-2, 10,25"), {1, 2, 10, 25})
        with self.assertRaises(AssertionError):
            D.parse_chapters("5-3")

    def test_no_chapters_means_all(self):
        out, info = D.select_train(recs(), None)
        self.assertEqual(len(out), 100)

    def test_new_only(self):
        out, info = D.select_train(recs(), {9, 10}, 0.0)
        self.assertEqual({r["chapter"] for r in out}, {9, 10})
        self.assertEqual((info["new"], info["replay"]), (20, 0))

    def test_replay_fraction_and_determinism(self):
        a, info = D.select_train(recs(), {9, 10}, 0.25, seed=13)
        b, _ = D.select_train(recs(), {9, 10}, 0.25, seed=13)
        self.assertEqual(a, b)
        self.assertEqual((info["new"], info["replay"], info["old_pool"]), (20, 20, 80))      # 25% của 80 mẫu cũ
        self.assertEqual(sum(r["chapter"] in (9, 10) for r in a), 20)
        self.assertEqual(len({(r["chapter"], r["i"]) for r in a}), len(a), "không được trùng mẫu")

    def test_bad_fraction(self):
        with self.assertRaises(AssertionError):
            D.select_train(recs(), {1}, 1.5)


if __name__ == "__main__":
    unittest.main()
