from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import stage1
import seed_layout
from pipeline import seed_audit
import step10_unlabeled as u
import step12_export as export
from test_step10c_rule_variants import make_world


class Experiments(unittest.TestCase):
    def test_chapter_order_until_rules_exceed_cap(self):
        w = make_world()
        chunk = w["paras"][1][2:3]
        scope = export.chapter_scope_text(w, chunk, "chapter")
        def render(cap, recent=0, hybrid=False):
            cfg = u.PronounConfig(max_lines=cap, recent_paragraphs=recent,
                                  reorder_only_when_truncated=hybrid)
            return u.build_context_unlabeled(w, chunk, scope, cfg)
        cap = len(render(100)[0]["pronouns"])
        self.assertNotEqual(render(cap), render(cap, 1))
        self.assertEqual(render(cap), render(cap, 1, True))
        self.assertEqual(render(cap + 1), render(cap + 1, 1, True))
        self.assertEqual(render(cap - 1, 1), render(cap - 1, 1, True))
        self.assertFalse(u.config_from_dict({"recent_paragraphs": 36}).reorder_only_when_truncated)

    def test_previous_only_and_chapter_fallback(self):
        w = make_world()
        chunk = w["paras"][1][2:3]
        scope = export.chapter_scope_text(w, chunk, "chapter")
        def get(recent, limit, text=scope):
            return u.build_context_unlabeled(w, chunk, text, u.PronounConfig(
                recent_paragraphs=recent, max_lines=limit))
        old, _ = get(0, 100)
        new, _ = get(1, 100)
        self.assertEqual(old["characters"], new["characters"])
        self.assertCountEqual(old["pronouns"], new["pronouns"])
        self.assertLess([r["speaker"] for r in new["pronouns"]].index("Hina"),
                        [r["speaker"] for r in new["pronouns"]].index("Arona"))
        limited, cut = get(1, 1)
        self.assertEqual(limited["pronouns"], new["pronouns"][:1])
        self.assertEqual(cut, len(new["pronouns"]) - 1)
        self.assertEqual(get(36, 32, ""), get(0, 32, ""))
        self.assertEqual(get(36, 32, "Saori"), get(0, 32, "Saori"))

    def test_alias_cache_group_and_conflicts(self):
        w = make_world()
        w.update(_presence_cache={}, confirmed_aliases=[(2, "Blue"), (4, "Queen"), (2, "Queen"),
                                                       (4, "Arona"), (4, "Lost Arona"), (2, "Academy")],
                 glossary=[dict(src="ABC", forms=["ABC", "Academy"])])
        self.assertEqual(u.present_characters(w, "Blue Plana"), [8])
        self.assertEqual(u.present_characters(w, "Blue Plana", True), [2, 8, 7])
        self.assertEqual(u.present_characters(w, "Blue Plana"), [8])
        self.assertEqual(u.present_characters(w, "Queen Academy Bluebird", True), [])
        self.assertEqual(u.present_characters(w, "Arona and blue", True), [2])
        self.assertEqual(set(u.alias_index(w)[1]), {"queen", "arona", "lost arona", "academy"})

    def test_seed_layout_and_legacy(self):
        with TemporaryDirectory() as tmp:
            seed = Path(tmp) / "seed"
            seed.mkdir()
            self.assertEqual(seed_layout.proposal(seed, "x.csv"), str(seed / "x.csv"))
            self.assertEqual(seed_layout.cache(seed), str(seed / "llm_cache"))
            aux = Path(tmp) / "seed_aux"
            aux.mkdir()
            path = seed_layout.proposal(seed, "x.csv")
            self.assertEqual(Path(path), aux / "review/x.csv")
            self.assertEqual(Path(seed_layout.backup(path)), aux / "backups/x.csv.bak")
            self.assertEqual(Path(seed_layout.cache(seed)), aux / "cache")
            self.assertFalse(list(seed.iterdir()))

    def test_sql_difference_bounds(self):
        row = dict(chapter=2, para=5, speaker="A", listener="B", state="normal", mode="speech")
        rows = [dict(row, para=i) for i in (4, 5, 6)]
        key = seed_audit.rule_key(dict(row, start_chapter=2, start_para=5))
        a = dict(self="I", end=200006)
        b = dict(self="me", end=200006)
        result = dict(metrics={}, issues=[])
        seed_audit.differences({"pronoun": {key: a}}, {"pronoun": {key: b}}, rows, [], result)
        self.assertEqual(len(result["issues"]), 1)
        self.assertEqual(result["issues"][0]["para"], 5)
        self.assertEqual(result["issues"][0]["target"], "self=me")

    def test_history_preserved(self):
        row = dict(chapter=1, para=1, mode="speech", speaker="A", listener="B", state="",
                   source_en="x", target_vi="y", confirmed="Y", scene_break="")
        world = {"paras": {1: [dict(para=1, source="x", target="y", mode="speech", spk="A",
                                    lst="C", state=None, conf=True, brk=False)]}}
        result = dict(metrics={}, issues=[])
        self.assertEqual(seed_audit.compare_labels([row], world, result), 1)
        self.assertIn("listener", result["issues"][0]["message"])
        self.assertEqual(row["listener"], "B")

    def test_audit_report_is_not_a_review_submission(self):
        from pipeline import review_excel
        import openpyxl
        d = dict(command="audit-seed", run_id="audit", revision=1, source_hash="abc", issues=[])
        seed_audit.report(d, "pronoun", "Trống", "seed", "sql", [dict(chapter=3, para=5)])
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "review.xlsx"
            review_excel.write_review(path, d)
            book = openpyxl.load_workbook(path)
            sheet = book.active
            self.assertEqual(sheet["D3"].value, "Seed")
            self.assertEqual(sheet["E4"].value, "sql")
            self.assertTrue(sheet["G4"].protection.locked)
            self.assertTrue(sheet.column_dimensions["G"].hidden)
            book.close()

    def test_pin_ignores_workbook_changes_but_detects_seed_edits(self):
        from pipeline.run_history import seed_digest
        original = {"seed/characters.csv": "a", "workbook/1": "b"}
        self.assertEqual(seed_digest(original), seed_digest({"seed/characters.csv": "a"}))
        self.assertNotEqual(seed_digest(original), seed_digest({"seed/characters.csv": "c"}))
