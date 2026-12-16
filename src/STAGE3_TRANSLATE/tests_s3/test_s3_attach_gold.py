import _paths  # noqa: F401
import unittest

import s3_attach_gold as G
import align_clean as AC

EN = ["Good morning, Sensei! Did you sleep well last night?", "Arona smiled and bowed slightly.",
      "\"I made some tea for you.\"", "The room was quiet for a while.", "\"Thank you, Arona.\"", "She nodded happily."]
VI = ["“Chào buổi sáng, Sensei! Đêm qua thầy ngủ ngon không ạ?”", "Arona mỉm cười và cúi chào nhẹ.",
      "“Em đã pha trà cho thầy.”", "Căn phòng im lặng một lúc.", "“Cảm ơn em, Arona.”", "Cô gật đầu vui vẻ."]


def db(n=None, vi=None):
    n = n or len(EN)
    return [(i + 1, EN[i], i == 0, (vi or {}).get(i + 1), 0) for i in range(n)]


def tgt(paras):
    return {104: {"title": "t", "paras": [(p, False) for p in paras]}}


class Plan(unittest.TestCase):
    def test_updates_aligned_rows_without_changing_indices(self):
        p = G.plan_chapter(104, db(), tgt(VI), max_risk=0.5, include_low=True)
        self.assertTrue(p["ok"], p)
        up = [r for r in p["rows"] if r["action"] == "update"]
        self.assertEqual([r["para"] for r in up], list(range(1, 7)))
        self.assertEqual(up[1]["vi"], VI[1])

    def test_does_not_overwrite_existing(self):
        p = G.plan_chapter(104, db(vi={2: "đã có"}), tgt(VI), max_risk=0.5, include_low=True)
        self.assertEqual([r["action"] for r in p["rows"]][1], "skip_has_vi")

    def test_low_confidence_skipped_by_default(self):
        p = G.plan_chapter(104, db(), tgt(VI), max_risk=0.5)
        self.assertTrue(any(r["action"] == "skip_low" for r in p["rows"]))
        self.assertEqual(sum(r["action"] == "update" for r in p["rows"]) + 1, 6)

    def test_noncontiguous_index_refused(self):
        rows = db()
        rows[3] = (9,) + rows[3][1:]
        p = G.plan_chapter(104, rows, tgt(VI))
        self.assertFalse(p["ok"])
        self.assertIn("ParaIndex", p["reason"])

    def test_missing_chapter_and_bad_alignment(self):
        self.assertFalse(G.plan_chapter(105, db(), tgt(VI))["ok"])
        junk = ["Xin chào."] * 2
        p = G.plan_chapter(104, db(), tgt(junk), max_risk=0.15)
        self.assertFalse(p["ok"])

    def test_apply_only_updates_and_uses_guarded_sql(self):
        calls = []

        class Cur:
            rowcount = 1

            def execute(self, sql, params):
                calls.append((sql, params))

        p = G.plan_chapter(104, db(vi={2: "đã có"}), tgt(VI), max_risk=0.5, include_low=True)
        n = G.apply_plan(Cur(), 1, 104, p)
        self.assertEqual(n, 5)
        self.assertTrue(all("TargetVI IS NULL OR TargetVI = ''" in s for s, _ in calls))
        self.assertTrue(all("SourceEN" not in s and "Flags" not in s for s, _ in calls))


if __name__ == "__main__":
    unittest.main()
