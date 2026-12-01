import unittest

import quality_checks as Q

GOLD = "[P1] Sensei gọi chín học sinh ở Kivotos.\n[P2] “Em nói đúng, Kayoko.” Băng Mũ Bảo Hiểm đến."


class Checks(unittest.TestCase):
    def test_gold_is_clean(self):
        s = dict(output=GOLD, gold=GOLD)
        a = Q.analyze(s)
        self.assertEqual(a["num_diffs"], [])
        self.assertEqual(a["names_missing"], [])
        self.assertLess(a["loop"], Q.LOOP_AT)

    def test_detects_number_error(self):
        out = GOLD.replace("chín", "mười hai")
        d = Q.number_diffs(out, GOLD)
        self.assertEqual(d, [("P1", ["chín"], ["hai", "mười"])])

    def test_ambiguous_words_ignored(self):
        self.assertEqual(Q.number_diffs("[P1] một người", "[P1] ba người"), [])

    def test_detects_loop(self):
        out = "[P1] " + "sao " * 40
        self.assertGreaterEqual(Q.loop_score(out), Q.LOOP_AT)

    def test_detects_character_level_loop_without_spaces(self):
        self.assertGreaterEqual(Q.loop_score("[P1] " + "Gri" * 60), Q.LOOP_AT)

    def test_no_false_positive_on_ellipsis_or_laughter(self):
        self.assertLess(Q.loop_score("[P1] “Ahaha... Hahaha!!! Ừm......” Thầy cười.\n[P2] ............"), Q.LOOP_AT)

    def test_loop_check_is_fast_on_long_degenerate_text(self):
        import time
        t0 = time.time(); Q.loop_score("[P1] " + "Gri" * 3000)
        self.assertLess(time.time() - t0, 2)

    def test_name_recall_finds_missing_glossary_term(self):
        out = GOLD.replace("Hiểm", "Hí")
        hit, total, missing = Q.name_recall(out, GOLD)
        self.assertIn("Hiểm", missing)
        self.assertLess(hit, total)

    def test_sentence_start_not_counted_as_name(self):
        self.assertNotIn("Nói", Q.name_tokens("[P1] Anh đến. Nói thật là vậy."))

    def test_misaligned_paragraph_skipped(self):
        self.assertEqual(Q.number_diffs("[P1] hai", "[P1] hai\n[P2] chín"), [])


if __name__ == "__main__":
    unittest.main()
