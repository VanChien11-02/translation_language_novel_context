"""Test cho translation_qa.check_chunk (QA bản dịch mức chunk).
Phần kiểm xưng hô được giả lập (mock QA.violations) để test chỉ kiểm logic của translation_qa,
không phụ thuộc vào phiên bản pronoun_qa. Chạy trong src/shared:  python test_translation_qa.py
"""
import unittest
from unittest import mock

import translation_qa as TQ

# Một chunk "sạch": 3 đoạn, đủ dài, không lỗi nào
SRC = ["“Sensei, are you okay?” Arona asked quietly.", "He nodded slowly.", "“Yes, thank you.”"]
TGT = ["“Thầy ơi, thầy có sao không ạ?” Arona khẽ hỏi.", "Anh ta gật đầu chậm rãi.", "“Ừ, cảm ơn em.”"]
MODES = ["speech", "narration", "speech"]
NO_RULES = [None, None, None]


def check(src=SRC, tgt=TGT, modes=MODES, rules=NO_RULES, terms=()):
    return TQ.check_chunk(list(src), list(tgt), list(modes), list(rules), list(terms))


class CleanAndStructure(unittest.TestCase):
    def test_clean_chunk_has_no_flags(self):
        flags, det = check()
        self.assertEqual(flags, [])
        self.assertEqual(det, {})

    def test_para_mismatch_returns_early(self):
        flags, det = check(tgt=TGT[:2])
        self.assertEqual(flags, ["para_mismatch"])
        self.assertEqual(det["para_mismatch"], [{"expected": 3, "got": 2}])

    def test_empty_para(self):
        flags, det = check(tgt=[TGT[0], "   ", TGT[2]])
        self.assertIn("empty_para", flags)
        self.assertEqual(det["empty_para"], [{"i": 1}])

    def test_think_tag(self):
        flags, _ = check(tgt=[TGT[0], "<think>hmm</think> Anh ta gật đầu.", TGT[2]])
        self.assertIn("think_tag", flags)

    def test_split_flags_hard_vs_soft(self):
        hard, soft = TQ.split_flags(["para_mismatch", "pronoun_violation", "think_tag", "length_ratio"])
        self.assertEqual(hard, ["para_mismatch", "think_tag"])
        self.assertEqual(soft, ["pronoun_violation", "length_ratio"])
        self.assertTrue(set(TQ.HARD).isdisjoint(TQ.SOFT))


class Pronouns(unittest.TestCase):
    RULE = {"self": "em", "address": "thầy", "refer": None}

    def test_checked_only_for_speech_and_thought_with_rule(self):
        with mock.patch.object(TQ.QA, "violations", return_value=["anh"]) as m:
            flags, det = check(rules=[self.RULE, self.RULE, None])
        # đoạn 0 (speech + rule) được kiểm; đoạn 1 là narration (bỏ qua); đoạn 2 không có rule
        self.assertEqual(m.call_count, 1)
        self.assertEqual(m.call_args.args[1:], ("em", "thầy", None))
        self.assertIn("pronoun_violation", flags)
        self.assertEqual(det["pronoun_violation"], [{"i": 0, "tokens": ["anh"]}])

    def test_no_violation_no_flag(self):
        with mock.patch.object(TQ.QA, "violations", return_value=[]):
            flags, _ = check(rules=[self.RULE, None, self.RULE])
        self.assertNotIn("pronoun_violation", flags)

    def test_thought_is_checked(self):
        with mock.patch.object(TQ.QA, "violations", return_value=["tôi"]) as m:
            flags, _ = check(modes=["thought", "narration", "narration"], rules=[self.RULE, None, None])
        self.assertEqual(m.call_count, 1)
        self.assertIn("pronoun_violation", flags)


class EnglishLeftover(unittest.TestCase):
    def test_detects_untranslated_lowercase_word(self):
        flags, det = check(src=["She felt the warmth inside her."], tgt=["Cô ấy cảm thấy warmth trong lòng."],
                           modes=["narration"], rules=[None])
        self.assertIn("english_leftover", flags)
        self.assertEqual(det["english_leftover"][0]["words"], ["warmth"])

    def test_capitalized_names_are_ignored(self):
        flags, _ = check(src=["Arona smiled at Sensei."], tgt=["Arona mỉm cười với Sensei."],
                         modes=["narration"], rules=[None])
        self.assertNotIn("english_leftover", flags)

    def test_vi_collision_words_are_ignored(self):
        flags, _ = check(src=["then thanh long"], tgt=["then thanh long"], modes=["narration"], rules=[None])
        self.assertNotIn("english_leftover", flags)

    def test_skipped_for_sfx_and_system(self):
        for mode in ("sfx", "system"):
            flags, _ = check(src=["Thud thud thud."], tgt=["Thud thud thud."], modes=[mode], rules=[None])
            self.assertNotIn("english_leftover", flags)


class Quotes(unittest.TestCase):
    def test_unbalanced_curly_quotes(self):
        flags, _ = check(tgt=["“Thầy ơi, thầy có sao không ạ? Arona khẽ hỏi.", TGT[1], TGT[2]])
        self.assertIn("quote_unbalanced", flags)

    def test_straight_double_quote_is_style_error(self):
        flags, _ = check(tgt=['"Thầy ơi, thầy có sao không ạ?" Arona khẽ hỏi.', TGT[1], TGT[2]])
        self.assertIn("quote_style", flags)

    def test_speech_source_quoted_but_target_not(self):
        flags, _ = check(tgt=["Thầy ơi, thầy có sao không ạ? Arona khẽ hỏi.", TGT[1], TGT[2]])
        self.assertIn("quote_style", flags)

    def test_thought_needs_single_quote(self):
        flags, _ = check(src=["‘I should go.’"], tgt=["Tôi nên đi."], modes=["thought"], rules=[None])
        self.assertIn("quote_style", flags)
        flags, _ = check(src=["‘I should go.’"], tgt=["‘Tôi nên đi.’"], modes=["thought"], rules=[None])
        self.assertNotIn("quote_style", flags)

    def test_system_needs_corner_brackets(self):
        flags, _ = check(src=["「Level up!」"], tgt=["Lên cấp!"], modes=["system"], rules=[None])
        self.assertIn("quote_style", flags)


class Glossary(unittest.TestCase):
    def test_missing_term(self):
        terms = [TQ.make_term("Schale", "Schale")]
        flags, det = check(src=["He works at Schale every day."], tgt=["Anh ta làm việc ở tổ chức mỗi ngày."],
                           modes=["narration"], rules=[None], terms=terms)
        self.assertIn("glossary_missing", flags)
        self.assertEqual(det["glossary_missing"][0], {"term": "Schale", "expected": "Schale"})

    def test_present_term_ok_case_insensitive(self):
        terms = [TQ.make_term("Gehenna Academy", "Học viện Gehenna")]
        flags, _ = check(src=["She studies at gehenna academy."], tgt=["Cô ấy học ở học viện gehenna."],
                         modes=["narration"], rules=[None], terms=terms)
        self.assertNotIn("glossary_missing", flags)

    def test_term_not_in_source_is_ignored(self):
        terms = [TQ.make_term("Kivotos", "Kivotos")]
        flags, _ = check(terms=terms)
        self.assertNotIn("glossary_missing", flags)

    def test_variants_and_word_boundary(self):
        t = TQ.make_term("Sensei", "Thầy", variants="teacher | instructor")
        self.assertTrue(any(rx.search("the teacher left") for rx in t["rx"]))
        self.assertFalse(any(rx.search("Senseis") for rx in t["rx"]))   # không khớp giữa từ

    def test_terms_from_context(self):
        terms = TQ.terms_from_context([{"src": "Schale", "vi": "Schale"}])
        self.assertEqual(terms[0]["src"], "Schale")
        self.assertEqual(TQ.terms_from_context(None), [])


class LengthRatio(unittest.TestCase):
    LONG_SRC = " ".join(["alpha"] * 20)           # >= 80 ký tự, không trùng từ với bản dịch

    def test_too_short(self):
        flags, det = check(src=[self.LONG_SRC], tgt=["ngắn"], modes=["narration"], rules=[None])
        self.assertIn("length_ratio", flags)
        self.assertLess(det["length_ratio"][0]["ratio"], TQ.LENGTH_RANGE[0])

    def test_too_long(self):
        flags, _ = check(src=[self.LONG_SRC], tgt=[" ".join(["beta"] * 80)], modes=["narration"], rules=[None])
        self.assertIn("length_ratio", flags)

    def test_short_source_is_not_checked(self):
        flags, _ = check(src=["Hi there."], tgt=["Xin chào, rất vui được gặp bạn ở đây hôm nay nhé."],
                         modes=["narration"], rules=[None])
        self.assertNotIn("length_ratio", flags)


if __name__ == "__main__":
    unittest.main(verbosity=2)
