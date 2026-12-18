import unittest
from types import SimpleNamespace

import auto_label
from steps import step6c_qa_pronouns as qa


class DialogueReport(unittest.TestCase):
    chars = [{"name": n, "kind": "person"} for n in ("Koharu", "Hanako", "Mika")]

    def test_scene_boundary_and_conflict(self):
        rows = [dict(chapter=2, para=1, source_en="Koharu said to Hanako."),
                dict(chapter=2, para=2, source_en='"I know."', target_vi="“Em biết.”")]
        hints = auto_label.source_hints(rows, self.chars)
        self.assertEqual(hints[2]["listener"], "Hanako")
        guess = SimpleNamespace(mode="speech", speaker="Mika", listener="Hanako", state="normal",
                                conf="high", reason="test")
        result = auto_label.evaluate_dual_pass(rows[1], guess, guess, [],
                    {c["name"] for c in self.chars}, set(), hint=hints[2])
        self.assertEqual(result["color"], "orange")
        self.assertIn("Koharu", result["qa_flag"])
        self.assertEqual(result["speaker"], "Mika")
        rows[1]["scene_break"] = "Y"
        self.assertFalse(auto_label.source_hints(rows, self.chars)[2])

    def test_chapter_partition_and_seed(self):
        rows = [dict(chapter=1, para=1, source_en="Koharu said to Hanako."),
                dict(chapter=2, para=2, source_en='"I know."', target_vi="“Chị biết.”")]
        rules = [dict(speaker="Koharu", listener="Hanako", mode="speech", state="*",
                      self="em", address="chị", confirmed="Y")]
        self.assertEqual(qa.dialogue_report(rows, self.chars, rules)[1], [])
        rows[1]["chapter"] = 1
        totals, alerts = qa.dialogue_report(rows, self.chars, rules)
        self.assertEqual(totals["pair"], 1)
        self.assertIn("đảo vai", alerts[0]["message"])
        rules[0]["confirmed"] = "N"
        self.assertEqual(qa.dialogue_report(rows, self.chars, rules)[1], [])
