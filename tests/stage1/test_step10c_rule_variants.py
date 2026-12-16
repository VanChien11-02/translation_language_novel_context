"""Test cho step10c_rule_variants bằng một "thế giới" giả (không cần SQL Server).
Đặt cùng thư mục với step10c_rule_variants.py và chạy:  python test_step10c_rule_variants.py

Chương 1 (4 chunk, chia bằng đầu cảnh):
  C0 = [P1 'Arona and Sensei talked.', P2 'Hina waited.']
  C1 = [P3 Hina -> Sensei nói]            Hina chỉ được nhắc ở P2 (gần), Arona/Sensei ở P1 (xa hơn)
  C2 = [P4 Sensei -> Group nói]           không có tên ai trong chunk
  C3 = [P5 Sensei -> Arius Squad kids nói]
"""
import contextlib
import io
import os
import sys
import unittest

_STAGE1_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "src", "STAGE1_PREPARE_DATA_TRAIN"))
if _STAGE1_DIR not in sys.path:
    sys.path.insert(0, _STAGE1_DIR)

from steps import step10_unlabeled as S10
from steps import step10b_rule_coverage as B
from steps import step10c_rule_variants as V
from steps.step5_pronoun_rules import pos


def make_world():
    def char(i, name, kind="person"):
        return dict(id=i, name=name, gender=None, kind=kind, third=None, style=None)

    chars = {1: char(1, "Sensei"), 2: char(2, "Arona"), 3: char(3, "Saori"), 4: char(4, "Hina"),
             5: char(5, "Group", "group"), 6: char(6, "Arius Squad kids", "group"),
             7: char(7, "Arona, Plana", "group"), 8: char(8, "Plana"), 9: char(9, "Narrator", "narrator")}

    def rule(rid, listener, state="normal"):
        return dict(id=rid, listener=listener, state=state, self="em", address="thầy", refer=None,
                    priority=0, start=0, end=None)

    rules = {(1, "speech"): [rule(1, 5, "*"), rule(2, 6, "*")],
             (2, "speech"): [rule(3, 1)],
             (3, "speech"): [rule(4, 1)],
             (4, "speech"): [rule(5, 1)]}

    def para(n, source, mode, spk=None, lst=None, brk=False):
        name = lambda i: chars[i]["name"] if i in chars else None
        return dict(chapter=1, para=n, source=source, target="x", mode=mode, spk_id=spk, lst_id=lst,
                    spk=name(spk), lst=name(lst), state=None, brk=brk, conf=True, pos=pos(1, n))

    paras = [para(1, "Arona and Sensei talked.", "narration", brk=True),
             para(2, "Hina waited.", "narration"),
             para(3, '"Hello."', "speech", 4, 1, brk=True),
             para(4, '"Everyone, listen."', "speech", 1, 5, brk=True),
             para(5, '"Look."', "speech", 1, 6, brk=True)]
    return dict(chars=chars, by_name={c["name"]: c for c in chars.values()}, rules=rules, glossary=[],
                style_guide="", scenes={}, paras={1: paras})


def rec_for(result, para):
    return next(r for r in result["records"] if r["para"] == para)


class Structure(unittest.TestCase):
    def setUp(self):
        self.w = make_world()
        self.paras = self.w["paras"][1]
        self.chunks = B.chunk_paras(self.paras)
        self.index = {p["pos"]: i for i, p in enumerate(self.paras)}

    def test_chunks_as_designed(self):
        self.assertEqual([[p["para"] for p in c] for c in self.chunks], [[1, 2], [3], [4], [5]])

    def test_scope_items_distances(self):
        self.assertEqual(V.scope_items(self.chunks, self.index, 1, "window:5"), [(2, 0), (1, 1)])
        self.assertEqual(V.scope_items(self.chunks, self.index, 1, "window:1"), [(1, 1)])
        self.assertEqual(V.scope_items(self.chunks, self.index, 1, "prev"), [(2, 0), (1, 1)])
        self.assertEqual(V.scope_items(self.chunks, self.index, 1, "chunk"), [])
        self.assertEqual(V.scope_items(self.chunks, self.index, 0, "prev"), [])
        # chapter: đoạn đứng SAU chunk cũng có khoảng cách (1 = ngay sát)
        self.assertEqual(V.scope_items(self.chunks, self.index, 1, "chapter"), [(2, 0), (1, 1), (1, 3), (2, 4)])

    def test_nearest_mentions(self):
        items = V.scope_items(self.chunks, self.index, 1, "window:5")
        near = V.nearest_mentions(items, V.mention_sets(self.w, self.paras))
        self.assertEqual(near, {1: 2, 2: 2, 4: 1})                    # Sensei, Arona ở P1 (xa 2); Hina ở P2 (gần 1)

    def test_open_presence_adds_generic_groups_and_hero_only(self):
        ids = V.open_presence(self.w, [])
        self.assertEqual(set(ids), {5, 6, 1})                         # Group, Arius Squad kids, Sensei
        self.assertNotIn(7, ids)                                      # nhóm 'Arona, Plana' (2 thành viên) giữ quy tắc cũ
        self.assertEqual(V.open_presence(self.w, [1, 2]).count(1), 1)  # không thêm trùng


class RankOrder(unittest.TestCase):
    def test_first_keeps_given_order(self):
        self.assertEqual(V.rank_order([5, 3, 9], set(), {}, "first"), {5: 0, 3: 1, 9: 2})

    def test_recent_local_first_then_nearest_then_original(self):
        ids = [1, 2, 3, 4]
        near = {1: 5, 2: 1, 3: 1}
        got = V.rank_order(ids, {4}, near, "recent")
        self.assertEqual(got, {4: 0, 2: 1, 3: 2, 1: 3})               # 4 (local), 2 và 3 (gần 1, giữ thứ tự cũ), 1 (xa)

    def test_recent_unknown_distance_goes_last(self):
        got = V.rank_order([1, 2], set(), {1: 3}, "recent")
        self.assertEqual(got, {1: 0, 2: 1})


class Guard(unittest.TestCase):
    def test_base_equals_step10_for_all_scopes(self):
        w = make_world()
        for spec in ("chunk", "prev", "chapter", "window:2", "window:5"):
            V.guard_baseline(w, [1], spec)                            # không ném lỗi

    def test_guard_stops_when_base_differs(self):
        w = make_world()

        def broken(w_, chunk, text, near, open_ids=False, order_mode="first"):
            return list(reversed(V.build_lines(w_, chunk, text, near, open_ids, order_mode))) or [{"speaker": "x"}]

        with self.assertRaises(RuntimeError) as cm:
            V.guard_baseline(w, [1], "chapter", lines_fn=broken)
        self.assertIn("base KHÁC step10", str(cm.exception))

    def test_evaluate_runs_guard(self):
        with self.assertRaises(RuntimeError):
            real = V.build_lines
            try:
                V.build_lines = lambda *a, **k: [{"speaker": "x"}]
                V.evaluate_variants(make_world(), [1], "chapter")
            finally:
                V.build_lines = real


class Variants(unittest.TestCase):
    def setUp(self):
        self.w = make_world()

    def test_recent_keeps_nearest_speaker_under_tight_cap(self):
        res = V.evaluate_variants(self.w, [1], "window:5")
        base, recent = rec_for(res["base"], 3), rec_for(res["recent"], 3)
        self.assertEqual(base["idx"]["exact"], 1)                     # Arona xếp trước Hina vì được nhắc đầu tiên
        self.assertEqual(recent["idx"]["exact"], 0)                   # Hina được nhắc gần nhất -> đứng đầu
        self.assertFalse(B.is_hit(base, "exact", 1))
        self.assertTrue(B.is_hit(recent, "exact", 1))

    def test_open_recovers_group_listener_and_hidden_hero(self):
        res = V.evaluate_variants(self.w, [1], "window:2")
        for para in (4, 5):
            self.assertEqual(B.classify(rec_for(res["base"], para), 16), "speaker_absent", para)
            self.assertEqual(B.classify(rec_for(res["open"], para), 16), "ok", para)

    def test_records_keep_names(self):
        res = V.evaluate_variants(self.w, [1], "window:5")
        self.assertEqual([r["speaker"] for r in res["base"]["records"]], ["Hina", "Sensei", "Sensei"])

    def test_combined_never_worse_than_base_here(self):
        for spec in ("chunk", "prev", "chapter", "window:5"):
            res = V.evaluate_variants(self.w, [1], spec)
            for cap in (1, 2, 16):
                self.assertGreaterEqual(B.coverage(res["open+recent"]["records"], "exact", cap),
                                        B.coverage(res["base"]["records"], "exact", cap), (spec, cap))

    def test_same_gold_for_every_variant(self):
        res = V.evaluate_variants(self.w, [1], "chapter")
        keys = {v: [r["key"] for r in r_["records"]] for v, r_ in res.items()}
        self.assertEqual(len({tuple(k) for k in keys.values()}), 1)

    def test_variant_names(self):
        self.assertEqual(list(V.VARIANTS)[:4], ["base", "open", "recent", "open+recent"])
        self.assertEqual(list(V.VARIANTS)[4:], ["narr_local", "hero", "prior", "open+prior", "combo", "open+hero"])
        self.assertEqual(V.VARIANTS["open+hero"], (True, "first", "hero", "local"))
        self.assertEqual(V.VARIANTS["base"], (False, "first", "none", "all"))     # base = step10


class Budgets(unittest.TestCase):
    def test_cumulative_chars_monotonic(self):
        w = make_world()
        chunk = B.chunk_paras(w["paras"][1])[1]
        lines = V.build_lines(w, chunk, "Arona and Sensei talked.\nHina waited.", {}, False, "first")
        cum = V.cumulative_chars(lines)
        self.assertEqual(len(cum), len(lines))
        self.assertTrue(all(a < b for a, b in zip(cum, cum[1:])))
        self.assertEqual(cum[0], len(V.PT._pronoun_line(lines[0])) + 1)

    def test_avg_helpers(self):
        cums = [[10, 25, 40], []]
        self.assertEqual(V.avg_chars_at_cap(cums, 2), 12.5)
        self.assertEqual(V.avg_chars_at_cap(cums, B.UNLIMITED), 20.0)
        self.assertEqual(V.avg_use_at_budget(cums, 30), (12.5, 1.0))
        self.assertEqual(V.avg_use_at_budget(cums, 5), (0.0, 0.0))

    def test_coverage_budget(self):
        recs = [dict(cum=dict(exact=10, pair=10, speaker=10)), dict(cum=dict(exact=50, pair=50, speaker=50)),
                dict(cum=dict(exact=None, pair=None, speaker=None))]
        self.assertAlmostEqual(V.coverage_budget(recs, "exact", 10), 1 / 3)
        self.assertAlmostEqual(V.coverage_budget(recs, "exact", 60), 2 / 3)
        self.assertIsNone(V.coverage_budget([], "exact", 10))

    def test_budget_coverage_never_decreases(self):
        res = V.evaluate_variants(make_world(), [1], "window:5")
        for r in res.values():
            vals = [V.coverage_budget(r["records"], "exact", b) for b in (0, 30, 60, 120, 10 ** 6)]
            self.assertEqual(vals, sorted(vals))


class Printing(unittest.TestCase):
    def test_print_scope_smoke(self):
        res = V.evaluate_variants(make_world(), [1], "window:5")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            V.print_scope(res, (1, 16), (60, 200), 16)
        out = buf.getvalue()
        for text in ("Phạm vi: window:5", "A. Độ phủ", "B. Độ phủ", "C. Tại trần 16", "D. Độ phủ theo CẶP ĐẠI TỪ",
                     "open+recent", "@1", "<=60c"):
            self.assertIn(text, out)


def make_world2():
    """Thế giới thứ hai để thử dòng Narrator và thứ tự cặp. Chương 1 là chương được đo, chương 2 chỉ để lấy tần suất cặp.
      C0 = [P1 'Arona and Sensei talked.']   C1 = [P2 Hina -> Sensei nói]   C2 = [P3 'Hina frowned at Arona.']
    Rule: Arona->Sensei, Hina->Arona, Hina->Sensei. Ở chương 2, Hina->Sensei xuất hiện 3 lần."""
    def char(i, name, third=None, kind="person"):
        return dict(id=i, name=name, gender=None, kind=kind, third=third, style=None)

    chars = {1: char(1, "Sensei"), 2: char(2, "Arona", "cô ấy"), 4: char(4, "Hina", "em ấy"),
             9: char(9, "Narrator", kind="narrator")}

    def rule(rid, listener):
        return dict(id=rid, listener=listener, state="normal", self="em", address="thầy", refer=None,
                    priority=0, start=0, end=None)

    rules = {(2, "speech"): [rule(1, 1)], (4, "speech"): [rule(2, 2), rule(3, 1)]}

    def para(ch, n, source, mode, spk=None, lst=None, brk=False):
        name = lambda i: chars[i]["name"] if i in chars else None
        return dict(chapter=ch, para=n, source=source, target="x", mode=mode, spk_id=spk, lst_id=lst,
                    spk=name(spk), lst=name(lst), state=None, brk=brk, conf=True, pos=pos(ch, n))

    ch1 = [para(1, 1, "Arona and Sensei talked.", "narration", brk=True),
           para(1, 2, '"Hello."', "speech", 4, 1, brk=True),
           para(1, 3, "Hina frowned at Arona.", "narration", brk=True)]
    ch2 = [para(2, k, '"Stop."', "speech", 4, 1, brk=(k == 1)) for k in (1, 2, 3)]
    return dict(chars=chars, by_name={c["name"]: c for c in chars.values()}, rules=rules, glossary=[],
                style_guide="", scenes={}, paras={1: ch1, 2: ch2})


def pairs_of(lines):
    return [(l["speaker"], l["listener"]) for l in lines]


class NarratorAndPairOrder(unittest.TestCase):
    def setUp(self):
        self.w = make_world2()
        self.chunk = B.chunk_paras(self.w["paras"][1])[1]               # chỉ có P2, không nhắc tên ai
        self.scope = "Arona and Sensei talked.\nHina frowned at Arona."
        self.prior = V.prior_excluding(V.pair_counts_by_chapter(self.w), sum(V.pair_counts_by_chapter(self.w).values(), V.Counter()), 1)

    def lines(self, **kw):
        return V.build_lines(self.w, self.chunk, self.scope, {}, **kw)

    def test_base_has_narrator_lines_before_rules(self):
        self.assertEqual(pairs_of(self.lines()), [("Narrator", "Arona"), ("Narrator", "Hina"), ("Arona", "Sensei"),
                                                  ("Hina", "Arona"), ("Hina", "Sensei")])

    def test_narrator_local_drops_lines_of_people_not_in_chunk(self):
        got = pairs_of(self.lines(narr_mode="local"))
        self.assertFalse(any(s == "Narrator" for s, _ in got))
        self.assertEqual(len(got), 3)

    def test_narrator_local_keeps_people_named_in_chunk(self):
        chunk3 = B.chunk_paras(self.w["paras"][1])[2]                   # 'Hina frowned at Arona.'
        got = pairs_of(V.build_lines(self.w, chunk3, "", {}, narr_mode="local"))
        self.assertEqual(got[:2], [("Narrator", "Hina"), ("Narrator", "Arona")])

    def test_hero_pairs_first(self):
        got = pairs_of(self.lines(narr_mode="local", pair_mode="hero"))
        self.assertEqual(got, [("Arona", "Sensei"), ("Hina", "Sensei"), ("Hina", "Arona")])

    def test_prior_uses_other_chapters_only(self):
        self.assertEqual(self.prior[(4, 1)], 3)                         # chương 2 có 3 lần Hina -> Sensei
        by_chapter = V.pair_counts_by_chapter(self.w)
        self.assertEqual(by_chapter[1][(4, 1)], 1)                      # chương 1 có 1 lần, KHÔNG được tính cho chính nó
        again = V.prior_excluding(by_chapter, sum(by_chapter.values(), V.Counter()), 2)
        self.assertEqual(again[(4, 1)], 1)                              # xét chương 2: chỉ còn lần của chương 1

    def test_prior_ranks_frequent_pair_first(self):
        got = pairs_of(self.lines(narr_mode="local", pair_mode="prior", prior=self.prior))
        self.assertEqual(got[0], ("Hina", "Sensei"))

    def test_pair_none_is_constant_so_base_order_is_unchanged(self):
        self.assertEqual(self.lines(), self.lines(pair_mode="none", prior=self.prior))

    def test_hero_missing_from_world_does_not_crash(self):
        w = make_world2()
        del w["by_name"]["Sensei"]
        got = V.build_lines(w, self.chunk, self.scope, {}, pair_mode="hero")
        self.assertTrue(got)

    def test_gold_position_improves_step_by_step(self):
        res = V.evaluate_variants(self.w, [1], "chapter", ["base", "narr_local", "hero", "prior"])
        pos_ = {v: next(r for r in r_["records"] if r["para"] == 2)["idx"]["exact"] for v, r_ in res.items()}
        self.assertEqual(pos_, {"base": 4, "narr_local": 2, "hero": 1, "prior": 0})

    def test_tight_cap_shows_the_effect(self):
        res = V.evaluate_variants(self.w, [1], "chapter", ["base", "narr_local", "prior"])
        cov = {v: B.coverage(r_["records"], "exact", 1) for v, r_ in res.items()}
        self.assertEqual(cov, {"base": 0.0, "narr_local": 0.0, "prior": 1.0})

    def test_guard_still_passes_with_extended_signature(self):
        for spec in ("chunk", "prev", "chapter", "window:2"):
            V.guard_baseline(self.w, [1], spec)

    def test_every_new_variant_is_evaluated(self):
        res = V.evaluate_variants(self.w, [1], "chapter")
        self.assertEqual(list(res), list(V.VARIANTS))
        self.assertEqual(len({len(r_["records"]) for r_ in res.values()}), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
