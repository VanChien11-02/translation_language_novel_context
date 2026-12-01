"""Test cho s3_report bằng thế giới giả (không cần SQL Server). Chạy trong src/STAGE3_TRANSLATE/tests_s3:  python test_s3_report.py"""
import _paths  # noqa: F401  (phải đứng TRƯỚC các import s3_*)
import csv
import os
import re
import tempfile
import unittest

import s3_report as R
import test_s3_export_pending as X

import step9_context as S9
from step5_pronoun_rules import pos


def make_world():
    w = X.make_world()                                               # Sensei(1), Arona(2), Narrator(9); rule Arona -> Sensei
    w["chars"][3] = dict(id=3, name="Plana", gender="nữ", kind="person", third="cô ấy", style=None)
    w["by_name"]["Plana"] = w["chars"][3]
    w["glossary"] = [dict(src="Ark", tgt="con tàu Ark", note=None, keep=False, rx=[S9.word_rx("Ark")])]

    def para(n, text, brk=False):
        return dict(chapter=91, para=n, source=text, target=None, mode="narration", spk_id=None, lst_id=None, spk=None, lst=None,
                    state=None, brk=brk, conf=False, pos=pos(91, n))

    w["paras"][91] = [
        para(1, 'Text "Have a drink," the man said.', brk=True),
        para(2, 'Suddenly Anubis looked around the room again. "The Atra-Hasis Ark?" Anubis asked.'),
        para(3, '"Is this the Atra-Hasis Ark?" Anubis said quietly. She gripped her rifle and her eyes narrowed.'),
        para(4, "Arona crossed her arms. Anubis stared at Arona, and Sensei laughed at the sight."),
        para(5, "Sensei told Arona to calm down. Plana said nothing, and Plana sat quietly. Sensei sighed."),
        para(6, '"KAAAAAAAAA!!!!" Sensei screamed while Arona and Plana watched in silence beside him.'),
        para(7, "Anubis nodded. Arona nodded. Sensei nodded. Plana nodded. Anubis left the room alone."),
        para(8, "Zero\u200bwidth text with a hidden character in the middle of it."),
        para(9, "x" * 1600),
        para(10, "玉 (tama): jade"),
        para(11, "P/s: Mary Sue? Black Souls was mentioned?"),
    ]
    return w


class Candidates(unittest.TestCase):
    def setUp(self):
        self.w = make_world()
        self.paras = self.w["paras"][91]
        self.c = {r["name"]: r for r in R.find_candidates(self.w, self.paras)}

    def test_unknown_character_is_found_with_gender_hint(self):
        a = self.c["Anubis"]
        self.assertGreaterEqual(a["count"], 5)
        self.assertEqual((a["guess"], a["gender_hint"]), ("nhân vật?", "nữ"))
        self.assertEqual(a["first"], "91:2")

    def test_unknown_part_of_a_known_phrase_is_found(self):
        self.assertIn("Atra-Hasis", self.c)                            # 'Ark' đã có trong glossary, 'Atra-Hasis' thì chưa

    def test_known_names_and_stopwords_are_not_candidates(self):
        for name in ("Arona", "Sensei", "Plana", "Ark", "Text", "Suddenly", "The", "Is", "Have", "She"):
            self.assertNotIn(name, self.c)

    def test_screams_and_sentence_initial_words_are_ignored(self):
        self.assertFalse([n for n in self.c if n.startswith("KAAA")])
        self.assertNotIn("Mary", self.c)                               # chỉ xuất hiện 1 lần

    def test_word_after_comma_and_opening_quote_counts_as_sentence_start(self):
        paras = [dict(chapter=1, para=i, source=s) for i, s in enumerate(
            ['He said, "Look at that." Then "Look again," she whispered.', 'Later he said, "Look!" and left.'], 1)]
        w = make_world()
        self.assertEqual([c["name"] for c in R.find_candidates(w, paras) if c["name"] == "Look"], [])

    def test_quoted_hyphenated_name_is_one_candidate(self):
        paras = [dict(chapter=1, para=i, source=s) for i, s in enumerate(
            ["\"The 'Atra-Hasis' Ark?\" he asked.", "\"Is it the Atra-Hasis Ark?\" she said."], 1)]
        names = [c["name"] for c in R.find_candidates(make_world(), paras)]
        self.assertEqual(names, ["Atra-Hasis"])                        # không có 'Hasis' riêng

    def test_phrase_with_lowercase_particle_stays_together(self):
        paras = [dict(chapter=1, para=i, source=s) for i, s in enumerate(
            ["It was the name of Tamamo no Mae, they said.", "People call her Tamamo no Mae often."], 1)]
        names = [c["name"] for c in R.find_candidates(make_world(), paras)]
        self.assertIn("Tamamo no Mae", names)
        self.assertNotIn("Mae", names)

    def test_min_count(self):
        names = {c["name"] for c in R.find_candidates(self.w, self.paras, R.ReportConfig(min_count=10))}
        self.assertNotIn("Atra-Hasis", names)


class FalsePositives(unittest.TestCase):
    """Các báo nhầm thấy trong báo cáo thật chương 91-100."""

    def cands(self, sources, w=None):
        paras = [dict(chapter=1, para=i, source=s) for i, s in enumerate(sources, 1)]
        return {c["name"]: c for c in R.find_candidates(w or make_world(), paras)}

    def test_honorific_form_of_known_character_is_not_new(self):
        w = make_world()
        w["chars"][4] = dict(id=4, name="Himari", gender="nữ", kind="person", third=None, style=None)
        got = self.cands(['"Himari-san would help," Arona said.', '"Ask Himari-san," Plana said.', '"Thanks, Ako-san," he said.', "It was Ako-san again."], w)
        self.assertNotIn("Himari", got)
        self.assertNotIn("Himari-san", got)
        self.assertIn("Ako", got)                                      # Ako chưa có trong DB: ứng viên thật, đã bỏ '-san'

    def test_contractions_interjections_and_quantifiers_are_ignored(self):
        got = self.cands(["They're ready. Then, They're gone.", 'He said, Haha... and "Haha!" again. Every time. Every day.'])
        for n in ("They're", "They", "Haha", "Every"):
            self.assertNotIn(n, got)

    def test_note_paragraphs_do_not_feed_candidates(self):
        w = make_world()
        w["paras"][91] = [dict(chapter=91, para=i, source=t, brk=False) for i, t in enumerate(
            ["Arona smiled at Plana.", "Arona nodded at Sensei.", "Plana sighed at Sensei.", "Sensei left with Arona and Plana.",
             "玉 (tama): jade", "Mary Sue story of Other Sensei and Other Sensei again.", "P/s: Other Sensei is a note."], 1)]
        rep = R.build_report(w, [91])
        self.assertNotIn("Other", {c["name"] for c in rep["candidates"]})
        self.assertEqual(R.note_paragraphs(w["paras"][91]), {(91, 5), (91, 6), (91, 7)})

    def test_japanese_order_surname_is_not_a_new_character(self):
        w = make_world()
        w["chars"][5] = dict(id=5, name="Hoshino", gender="nữ", kind="person", third=None, style=None)
        src = ["Takanashi Hoshino smiled at Arona.", "Arona looked at Takanashi Hoshino and nodded.", "Takanashi said nothing and left.",
               "Arona waved at Hoshino.", "Sensei watched Takanashi Hoshino go, and Arona watched her too."]
        w["paras"] = {91: [dict(chapter=91, para=i, source=s, brk=False) for i, s in enumerate(src, 1)]}
        rep = R.build_report(w, [91], R.ReportConfig(min_pair_chunks=1, min_mentions=1))
        c = {x["name"]: x for x in rep["candidates"]}["Takanashi"]
        self.assertEqual(c["guess"], "họ của Hoshino")
        self.assertFalse(any("Takanashi" in (g["a"], g["b"]) for g in rep["pair_gaps"]))


class Coverage(unittest.TestCase):
    def setUp(self):
        self.w = make_world()
        self.rep = R.build_report(self.w, [91, 92], R.ReportConfig(min_pair_chunks=1))

    def test_missing_chapter_is_reported_not_fatal(self):
        self.assertEqual(self.rep["missing_chapters"], [92])
        self.assertEqual(self.rep["chapters"], [91])
        with self.assertRaises(ValueError):
            R.build_report(self.w, [95], R.ReportConfig())

    def test_known_characters_without_rules_are_flagged(self):
        by = {c["name"]: c for c in self.rep["characters"]}
        self.assertEqual(by["Arona"]["rules_as_speaker"], 1)
        self.assertEqual(by["Arona"]["note"], "")
        self.assertEqual(by["Plana"]["note"], "THIẾU rule")
        self.assertEqual(by["Sensei"]["rules_as_listener"], 1)

    def test_pair_with_unknown_character_is_a_gap_but_covered_pair_is_not(self):
        pairs = {(g["a"], g["b"]): g for g in self.rep["pair_gaps"]}
        self.assertIn(("Anubis", "Arona"), pairs)
        self.assertEqual(pairs[("Anubis", "Arona")]["why"], "có người chưa có trong DB")
        self.assertNotIn(("Arona", "Sensei"), pairs)                    # đã có rule Arona -> Sensei
        self.assertIn(("Plana", "Sensei"), pairs)                       # cả hai có trong DB nhưng chưa có rule giữa họ

    def test_expired_rule_does_not_count(self):
        w = make_world()
        for lst in w["rules"].values():
            for r in lst:
                r["end"] = pos(50, 0)                                  # hết hiệu lực trước chương 91
        rep = R.build_report(w, [91], R.ReportConfig(min_pair_chunks=1))
        self.assertIn(("Arona", "Sensei"), {(g["a"], g["b"]) for g in rep["pair_gaps"]})
        self.assertEqual({c["name"]: c for c in rep["characters"]}["Arona"]["rules_as_speaker"], 0)

    def test_glossary_hits(self):
        hits = {g["src"]: g for g in self.rep["glossary"]}
        self.assertEqual(hits["Ark"]["count"], 2)
        self.assertEqual(hits["Ark"]["tgt"], "con tàu Ark")


class Warnings(unittest.TestCase):
    def setUp(self):
        self.w = R.build_report(make_world(), [91])["warnings"]
        self.codes = {(p, c) for ch, p, c, m in self.w}

    def test_each_kind_is_found(self):
        for want in [(1, "stray_prefix"), (8, "odd_chars"), (9, "long_paragraph"), (10, "kanji_gloss"), (11, "translator_note")]:
            self.assertIn(want, self.codes)

    def test_kanji_gloss_is_not_also_reported_as_cjk(self):
        self.assertNotIn((10, "cjk_in_source"), self.codes)

    def test_trailing_notes_range(self):
        msg = [m for ch, p, c, m in self.w if c == "trailing_notes"]
        self.assertEqual(len(msg), 1)
        self.assertIn("10-11", msg[0])

    def test_clean_chapter_has_no_warnings(self):
        paras = [dict(chapter=1, para=1, source="Arona smiled.")]
        self.assertEqual(R.source_warnings(paras), [])

    def test_trailing_notes_block_with_explanations_in_between(self):
        src = ["Arona smiled at him.", "Anubis left the room.", "玉 (tama): jade", "藻 (mo): seaweed", "Tamamo no Mae is a fox demon in the old legend.",
               "P/s: Mary Sue? Black Souls was mentioned?"]
        paras = [dict(chapter=1, para=i, source=s) for i, s in enumerate(src, 1)]
        got = [m for _, _, c, m in R.source_warnings(paras) if c == "trailing_notes"]
        self.assertEqual(len(got), 1)
        self.assertIn("3-6", got[0])

    def test_note_in_the_middle_is_not_trailing(self):
        paras = [dict(chapter=1, para=1, source="P/s: something"), dict(chapter=1, para=2, source="Arona smiled.")]
        codes = [c for _, _, c, _ in R.source_warnings(paras)]
        self.assertIn("translator_note", codes)
        self.assertNotIn("trailing_notes", codes)


class Output(unittest.TestCase):
    def test_files_are_written_and_csv_opens_with_bom(self):
        rep = R.build_report(make_world(), [91], R.ReportConfig(min_pair_chunks=1))
        d = tempfile.mkdtemp()
        paths = R.write_report(rep, d)
        self.assertEqual(len(paths), 6)
        self.assertTrue(all(os.path.exists(p) for p in paths))
        cand = [p for p in paths if p.endswith("_candidates.csv")][0]
        with open(cand, "rb") as f:
            self.assertTrue(f.read(3) == b"\xef\xbb\xbf")
        with open(cand, encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
        self.assertIn("Anubis", [r["name"] for r in rows])
        with open([p for p in paths if p.endswith(".md")][0], encoding="utf-8") as f:
            md = f.read()
        self.assertIn("Anubis", md)
        self.assertIn("Plana", md)                                      # Plana có trong DB nhưng thiếu rule: phải nằm trong mục 2


if __name__ == "__main__":
    unittest.main()
