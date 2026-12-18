import unittest

import pronoun_qa as qa
import translation_qa
import train_utils


class PronounRoles(unittest.TestCase):
    def test_approved_pairs_never_form_a_cross_product(self):
        def check(text):
            return qa.review_pronouns(text, "tôi", "cô", alternatives=[("tao", "mày")])
        self.assertFalse(check("Tao biết mày.")["violations"])
        self.assertFalse(check("Tôi biết cô.")["violations"])
        self.assertTrue(check("Tao biết cô.")["violations"])
        self.assertTrue(check("Tôi biết mày.")["violations"])

    def test_seniority_and_plural(self):
        for text in ("Tụi em tin chị.", "Chúng em tin chị.", "Em nghĩ chị đúng."):
            self.assertFalse(qa.review_pronouns(text, "em", "chị")["violations"])
        swap = qa.review_pronouns("Chị nghĩ em đúng.", "em", "chị", source="I think you are right.")
        self.assertTrue(swap["role_suspicions"])
        direct = qa.review_pronouns("Chị nghĩ em đúng.", "chị", "em", source="I think you are right.")
        self.assertFalse(direct["role_suspicions"])

    def test_kaggle_cases(self):
        review = qa.review_pronouns(
            "“Chúng ta có thể thử dụ họ, nhưng ngay cả việc tiếp cận họ thôi cũng khiến em thấy rùng mình.”",
            "thầy", "các em / hai em", source="“We could try to lure them, but honestly, I'm reluctant to approach them.”",
        )
        self.assertEqual(review["violations"], [])
        self.assertEqual([(x["token"], x["role"]) for x in review["role_suspicions"]], [("em", "self")])
        review = qa.review_pronouns(
            "“Em biết, chúng ta đã trục xuất con quỷ đó rồi. Thầy không cần phải phản ứng như vậy đâu.”",
            "thầy", "em", source="“I know, we exorcised the demon. You don't have to react like that.”",
        )
        self.assertEqual([(x["token"], x["role"]) for x in review["role_suspicions"]],
                         [("em", "self"), ("thầy", "address")])

    def test_narration_refer_and_ambiguous_clauses(self):
        rule = ("em", "thầy", "chị")
        report = qa.review_pronouns(
            "“Em thấy cô ấy rồi.” Anh ta quay đi và nhìn cậu.", *rule,
            source='"I saw her." He looked away.',
        )
        self.assertEqual(report, {"violations": [], "role_suspicions": []})
        report = qa.review_pronouns("“Em thấy cái cô tóc xanh rồi.”", *rule, source="I saw the blue-haired girl.")
        self.assertEqual(report, {"violations": [], "role_suspicions": []})
        for source, text in [
            ("I know what you said.", "Thầy nói rồi, em biết."),
            ("I know. You should go.", "Thầy à, em hiểu rồi, thầy đi đi."),
            ("I know.", "Thầy à, em biết."),
            ("I saw her.", "Chị vẫn ở đó, em trông thấy."),
        ]:
            with self.subTest(text=text):
                self.assertEqual(qa.review_pronouns(text, *rule, source=source)["role_suspicions"], [])

    def test_soft_flag_and_reference_are_separate(self):
        rule = dict(speaker="Sensei", listener="Group", mode="speech", state="*", self="thầy", address="em")
        p = dict(id="P1", para=1, text="I know.", mode="speech", speaker="Sensei", listener="Group")
        rec = dict(chapter=1, para_start=1, paras=[p], target=["Tôi biết."], context={"pronouns": [rule]})
        flags, details = translation_qa.check_chunk([p["text"]], ["Em biết."], ["speech"], [rule], [])
        self.assertEqual(translation_qa.split_flags(flags), ([], ["pronoun_role_suspect"]))
        self.assertEqual(details["pronoun_role_suspect"][0]["cues"][0]["role"], "self")
        score = train_utils.score_output(rec, "[P1] Em biết.")
        self.assertEqual(len(score["pron_review"]), 1)
        self.assertEqual(score["pron_bad"], [])
        self.assertEqual(score["reference_pron_review"][0]["tokens"], ["tôi"])
