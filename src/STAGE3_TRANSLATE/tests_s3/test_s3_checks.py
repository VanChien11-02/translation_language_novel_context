"""Test cho s3_checks (không cần GPU, không cần DB). Chạy trong src/STAGE3_TRANSLATE/tests_s3:  python test_s3_checks.py"""
import _paths  # noqa: F401  (phải đứng TRƯỚC các import s3_*)
import unittest

import s3_checks as K


def make_rec(texts, modes=None, glossary=(), characters=()):
    modes = modes or ["narration"] * len(texts)
    return {"paras": [{"id": f"P{i}", "mode": m, "text": t} for i, (t, m) in enumerate(zip(texts, modes), start=1)],
            "context": {"glossary": list(glossary), "characters": list(characters)}}


SRC = ['"Sensei, are you okay?" Arona asked quietly.', "He nodded slowly and looked at the sky for a long time.",
       '"Yes, thank you."']
REC = make_rec(SRC, ["speech", "narration", "speech"])
GOOD = "[P1] “Thầy ơi, thầy có sao không ạ?” Arona khẽ hỏi.\n[P2] Anh gật đầu chậm rãi và nhìn lên bầu trời rất lâu.\n[P3] “Ừ, cảm ơn em.”"


class Structure(unittest.TestCase):
    def test_dialogue_uses_context_and_is_review_only(self):
        rec = make_rec(['"I am serious." Koharu told Hanako.'], ["speech"],
                       characters=[{"name": "Hanako"}, {"name": "Koharu"}])
        rec["context"]["pronouns"] = [
            dict(speaker="Koharu", listener="Hanako", mode="speech", state="*", self="em", address="chị")]
        out = K.check_output(rec, "[P1] “Chị nghiêm túc.” Koharu nói với Hanako.")
        self.assertIn("dialogue_review", out["soft"])
        self.assertEqual(out["details"]["dialogue_review"][0]["hint"]["speaker"], "Koharu")
        self.assertEqual(K.rank(out), (0, 0, 0))
        good = K.check_output(rec, "[P1] “Em nghiêm túc.” Koharu nói với Hanako.")
        self.assertNotIn("dialogue_review", good["flags"])

    def test_clean_output_has_no_flags(self):
        r = K.check_output(REC, GOOD)
        self.assertEqual(r["flags"], [])
        self.assertEqual(r["normalized"], GOOD)

    def test_empty_output(self):
        r = K.check_output(REC, "  ")
        self.assertIn("no_output", r["hard"])
        self.assertTrue(r["structural"])

    def test_missing_last_paragraph(self):
        r = K.check_output(REC, GOOD.rsplit("\n", 1)[0])
        self.assertIn("para_mismatch", r["hard"])
        self.assertEqual(r["details"]["para_mismatch"][0]["missing"], ["P3"])

    def test_two_paragraphs_merged_into_one(self):
        merged = "[P1] “Thầy ơi...” Arona khẽ hỏi.\n[P3] Anh gật đầu. “Ừ, cảm ơn em.”"
        r = K.check_output(REC, merged)
        self.assertIn("para_mismatch", r["hard"])
        self.assertEqual(r["details"]["para_mismatch"][0]["missing"], ["P2"])

    def test_repeated_label_is_caught_even_when_dict_would_hide_it(self):
        dup = GOOD + "\n[P3] “Ừ, cảm ơn em.”"
        r = K.check_output(REC, dup)
        self.assertIn("para_mismatch", r["hard"])
        self.assertEqual(r["details"]["para_mismatch"][0]["duplicated"], ["P3"])

    def test_wrong_order(self):
        lines = GOOD.split("\n")
        r = K.check_output(REC, "\n".join([lines[1], lines[0], lines[2]]))
        self.assertIn("para_mismatch", r["hard"])
        self.assertTrue(r["details"]["para_mismatch"][0]["order_only"])

    def test_empty_paragraph(self):
        r = K.check_output(REC, "[P1] “Thầy ơi?”\n[P2]\n[P3] “Ừ.”")
        self.assertIn("empty_para", r["hard"])

    def test_think_tag(self):
        r = K.check_output(REC, "<think>hmm</think>\n" + GOOD)
        self.assertIn("think_tag", r["hard"])


class MeaningCheck(unittest.TestCase):
    def test_missing_markers_are_soft_and_use_chapter_paragraph_ids(self):
        rec = make_rec(["I didn’t agree even once.", "Never again.", "No one stayed.",
                        '"Are you sure?" she asked.', "I noticed the northern lights."])
        for para, number in zip(rec["paras"], [17, 21, 22, 24, 30]):
            para["para"] = number
        text = ("[P1] Tôi đã đồng ý một lần.\n[P2] Lại một lần nữa.\n[P3] Ai cũng ở lại.\n"
                "[P4] “Cậu chắc chứ,” cô hỏi.\n[P5] Tôi nhìn thấy cực quang.")
        result = K.check_output(rec, text)
        self.assertIn("meaning_check", result["soft"])
        self.assertEqual(result["hard"], [])
        self.assertEqual(result["details"]["meaning_check"], [
            {"para": 17, "reason": "missing_negation"}, {"para": 21, "reason": "missing_negation"},
            {"para": 22, "reason": "missing_negation"}, {"para": 24, "reason": "missing_question"},
        ])

    def test_negation_and_question_preserved(self):
        rec = make_rec(["Didn't you ask?", "She never came back.", "He did not answer."])
        result = K.check_output(rec, "[P1] Cậu chẳng hỏi sao?\n[P2] Cô ấy chưa từng quay lại.\n[P3] Anh không đáp.")
        self.assertNotIn("meaning_check", result["flags"])


class Content(unittest.TestCase):
    def test_cjk_more_than_source_is_hard(self):
        r = K.check_output(REC, GOOD.replace("khẽ hỏi", "khẽ 询问"))
        self.assertIn("cjk", r["hard"])
        self.assertFalse(r["structural"])                       # đọc được, chỉ cần xem lại

    def test_cjk_present_in_source_is_not_flagged(self):
        rec = make_rec(["「Warning」 日本 appears."])
        r = K.check_output(rec, "[P1] 「Cảnh báo」 日本 xuất hiện.")
        self.assertNotIn("cjk", r["flags"])

    def test_loop_hard_and_soft(self):
        loop = "[P1] " + "ha ha ha " * 25
        rec = make_rec(["Ha."])
        self.assertIn("loop_hard", K.check_output(rec, loop)["hard"])
        soft = "[P1] " + "ha ha ha " * 4       # 12 từ -> 10 bộ ba chồng nhau
        r = K.check_output(rec, soft)
        self.assertIn("loop_soft", r["soft"])
        self.assertNotIn("loop_hard", r["flags"])

    def test_loop_already_in_source_is_not_flagged(self):
        rec = make_rec(["No no no no no no no no."])
        r = K.check_output(rec, "[P1] Không không không không không không không không.")
        self.assertNotIn("loop_soft", r["flags"])

    def test_char_run_copied_from_source_up_to_source_length_ok(self):
        rec = make_rec(["Emergencyyyy now, everyone should leave the room."])
        r = K.check_output(rec, "[P1] Khẩn cấpyyyy ngay, mọi người hãy rời khỏi phòng.")
        self.assertNotIn("char_run", r["flags"])

    def test_char_run_longer_than_source_is_only_soft(self):
        rec = make_rec(["Emergencyyyy now, everyone should leave the room."])
        r = K.check_output(rec, "[P1] Khẩn cấpyyyyy ngay, mọi người hãy rời khỏi phòng.")
        self.assertIn("char_run", r["soft"])
        self.assertEqual(r["hard"], [])

    def test_scream_a_bit_longer_than_source_is_not_hard(self):
        # log thật chương 99: nguồn 'KAAAAAAA' (7), bản dịch dài hơn vài ký tự; trước đây bị coi là cờ cứng và tốn 6 lần gọi
        rec = make_rec(['"KAAAAAAAAA!!!!!" he screamed as the whole room shook around him.'.replace("KAAAAAAAAA", "KAAAAAAA")])
        for n in (8, 10, 13):
            r = K.check_output(rec, "[P1] “K" + "A" * n + "!!!!!” anh hét lên khi cả căn phòng rung chuyển quanh anh.")
            self.assertEqual(r["hard"], [], n)

    def test_runaway_char_run_is_hard(self):
        rec = make_rec(["Emergencyyyy now, everyone should leave the room."])
        r = K.check_output(rec, "[P1] Khẩn cấp" + "y" * 40 + " ngay, mọi người hãy rời khỏi phòng.")
        self.assertIn("char_run_hard", r["hard"])

    def test_length_extreme(self):
        long_src = "word " * 40
        rec = make_rec([long_src])
        self.assertIn("length_extreme", K.check_output(rec, "[P1] Ừ.")["hard"])
        self.assertIn("length_extreme", K.check_output(rec, "[P1] " + "từ " * 300)["hard"])

    def test_number_nine_became_twelve(self):
        rec = make_rec(["There were nine students in the room, all of them quiet."])
        r = K.check_output(rec, "[P1] Có mười hai học sinh trong phòng, tất cả đều im lặng.")
        self.assertIn("numbers", r["soft"])
        self.assertEqual(r["details"]["numbers"][0]["missing"], ["nine"])
        ok = K.check_output(rec, "[P1] Có chín học sinh trong phòng, tất cả đều im lặng.")
        self.assertNotIn("numbers", ok["flags"])

    def test_number_digits_written_as_words_is_not_flagged(self):
        rec = make_rec(["He paid 100 yen for the ticket to the old town today."])
        r = K.check_output(rec, "[P1] Anh trả một trăm yên cho tấm vé đến thị trấn cũ hôm nay.")
        self.assertNotIn("numbers", r["flags"])

    def test_glossary_missing_comes_from_translation_qa(self):
        rec = make_rec(["Schale is the place where the story begins every day."], glossary=[{"src": "Schale", "vi": "Schale"}])
        r = K.check_output(rec, "[P1] Nơi này là chỗ câu chuyện bắt đầu mỗi ngày.")
        self.assertIn("glossary_missing", r["soft"])

    def test_leftover_words_kept_on_purpose_are_not_flagged(self):
        rec = make_rec(['"What are you saying, darling? Look at those halos, senpai," she said with a smile on her face.'],
                       glossary=[{"src": "halo", "vi": "halo"}])
        r = K.check_output(rec, "[P1] “Em đang nói gì vậy, darling? Nhìn những halos kia kìa, senpai,” cô nói với nụ cười trên môi.")
        self.assertNotIn("english_leftover", r["flags"])

    def test_real_leftover_is_still_flagged(self):
        rec = make_rec(['"Look at the beautiful garden behind the old school building," she said happily.'])
        r = K.check_output(rec, "[P1] “Nhìn beautiful garden phía sau toà nhà trường cũ kìa,” cô nói vui vẻ.")
        self.assertIn("english_leftover", r["soft"])

    def test_name_missing_is_soft(self):
        rec = make_rec(["Arona smiled at him as the sun went down slowly."], characters=[{"name": "Arona"}])
        r = K.check_output(rec, "[P1] Cô bé mỉm cười với anh khi mặt trời lặn dần.")
        self.assertIn("name_missing", r["soft"])
        self.assertEqual(r["hard"], [])

    def test_rank_orders_structural_worse_than_content(self):
        structural = K.check_output(REC, "[P1] x")
        content = K.check_output(REC, GOOD.replace("khẽ hỏi", "khẽ 询问"))
        clean = K.check_output(REC, GOOD)
        self.assertLess(K.rank(clean), K.rank(content))
        self.assertLess(K.rank(content), K.rank(structural))


if __name__ == "__main__":
    unittest.main()
