"""Test cho para_mode. Chạy trong src/shared:  python test_para_mode.py
Nếu tìm thấy ../STAGE1_PREPARE_DATA_TRAIN/align_clean.py thì còn đối chiếu kết quả với guess_mode gốc của nó."""
import os
import sys
import unittest

import para_mode as PM

NAMES = ["Arona", "Sensei", "Hina"]


class Kind(unittest.TestCase):
    def test_quotes(self):
        self.assertEqual(PM.kind('"Hello," she said.'), "speech")
        self.assertEqual(PM.kind("“Hello.”"), "speech")
        self.assertEqual(PM.kind("”odd opening quote"), "speech")
        self.assertEqual(PM.kind("'I should go.'"), "thought")
        self.assertEqual(PM.kind("‘I should go.’"), "thought")
        self.assertEqual(PM.kind("「Level up!」"), "system")

    def test_single_quote_needs_closing_quote(self):
        self.assertEqual(PM.kind("'Twas the night before everything changed."), "narr")

    def test_short_and_narr(self):
        self.assertEqual(PM.kind("Thud."), "short")
        self.assertEqual(PM.kind("x" * 25), "short")
        self.assertEqual(PM.kind("x" * 26), "narr")
        self.assertEqual(PM.kind("  Thud.  "), "short")          # strip trước khi xét


class GuessMode(unittest.TestCase):
    def test_by_quotes(self):
        self.assertEqual(PM.guess_mode('"Are you okay?"', NAMES), "speech")
        self.assertEqual(PM.guess_mode("'Maybe.'", NAMES), "thought")
        self.assertEqual(PM.guess_mode("「Quest complete」", NAMES), "system")

    def test_short_without_name_is_sfx(self):
        self.assertEqual(PM.guess_mode("Thud.", NAMES), "sfx")
        self.assertEqual(PM.guess_mode("..........", NAMES), "sfx")
        self.assertEqual(PM.guess_mode("Bang! Bang!", NAMES), "sfx")

    def test_short_with_known_name_is_narration(self):
        self.assertEqual(PM.guess_mode("Arona.", NAMES), "narration")
        self.assertEqual(PM.guess_mode("SENSEI!", NAMES), "narration")            # không phân biệt hoa thường
        self.assertEqual(PM.guess_mode("Thud.", []), "sfx")                         # không có tên nào để so

    def test_short_but_more_than_three_words_is_narration(self):
        self.assertEqual(PM.guess_mode("One two three four", NAMES), "narration")

    def test_long_is_narration(self):
        self.assertEqual(PM.guess_mode("She looked out of the window and sighed.", NAMES), "narration")

    def test_known_names_default_is_empty(self):
        self.assertEqual(PM.guess_mode("Arona."), "sfx")

    def test_returns_valid_modes(self):
        for s in ('"x"', "'x'", "「x」", "Thud.", "A long narrative sentence goes right here."):
            self.assertIn(PM.guess_mode(s, NAMES), PM.MODES)

    def test_names_in(self):
        self.assertEqual(PM.names_in("arona and HINA", NAMES), {"Arona", "Hina"})
        self.assertEqual(PM.names_in("nobody", NAMES), set())


SAMPLES = ['"Hello."', "“Hello.”", "'Hmm.'", "‘Hmm.’", "「Lv up」", "Thud.", "..........", "But Sensei continued.",
           "Arona.", "Sensei!", "He nodded.", "Bang! Bang!", "Why not", "A fairly long narrative line right here.",
           "", " ", "x" * 25, "x" * 26, "'Twas", "“", "”x", "Hina smiled.", "hina", "Run! Run! Run! Run!"]


class AgainstAlignClean(unittest.TestCase):
    """Đối chiếu với bản gốc trong align_clean (bỏ qua nếu không import được)."""

    @classmethod
    def setUpClass(cls):
        here = os.path.dirname(os.path.abspath(__file__))
        stage1 = os.path.abspath(os.path.join(here, "..", "STAGE1_PREPARE_DATA_TRAIN"))
        if not os.path.isfile(os.path.join(stage1, "align_clean.py")):
            raise unittest.SkipTest("không thấy ../STAGE1_PREPARE_DATA_TRAIN/align_clean.py")
        sys.path.append(stage1)
        sys.path.append(os.path.join(stage1, "steps"))
        try:
            import align_clean as AC
        except Exception as e:                                   # thiếu thư viện (openpyxl...) hoặc cấu trúc khác
            raise unittest.SkipTest(f"không import được align_clean: {e}")
        cls.AC = AC

    def test_kind_and_guess_mode_identical(self):
        old = list(self.AC.KNOWN_CHARS)
        try:
            for names in (NAMES, [], ["Wakamo", "Prefect Team Head"]):
                self.AC.KNOWN_CHARS[:] = names
                for s in SAMPLES:
                    self.assertEqual(PM.kind(s), self.AC.kind(s), repr(s))
                    self.assertEqual(PM.guess_mode(s, names), self.AC.guess_mode(s), (names, s))
        finally:
            self.AC.KNOWN_CHARS[:] = old


if __name__ == "__main__":
    unittest.main(verbosity=2)
