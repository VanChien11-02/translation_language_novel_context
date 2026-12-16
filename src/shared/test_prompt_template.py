"""
Test cho prompt_template v2. Không cần GPU/tokenizer/DB.

Chạy (trong thư mục src/shared):
    python test_prompt_template.py

Đối chiếu thêm với template v1 cũ (kiểm tra mẫu CÓ NHÃN vẫn in y hệt v1):
    Thêm PT_V1=src/STAGE1_PREPARE_DATA_TRAIN/prompt_template.py vào .env ở gốc repo.
    python test_prompt_template.py
"""
import importlib.util
import os
from pathlib import Path
import unittest

from dotenv import load_dotenv

import prompt_template as PT


# Nạp .env ở gốc repo, bất kể test được chạy từ thư mục nào.
REPO_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(REPO_ROOT / ".env")


def load_module(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class FakeTokenizer:
    """Giả lập chat template của Qwen3 (đủ để kiểm tra phần đuôi chuỗi train)."""

    def apply_chat_template(self, msgs, tokenize=False, add_generation_prompt=True, enable_thinking=False):
        s = "".join(f"<|im_start|>{m['role']}\n{m['content']}<|im_end|>\n" for m in msgs)
        return s + "<|im_start|>assistant\n<think>\n\n</think>\n\n"


CTX = {
    "style_guide": "Văn phong nhẹ nhàng.",
    "scene": {"location": "Phòng Sensei", "time": "sáng", "mood": "vui", "summary": "Arona chào Sensei."},
    "characters": [{"name": "Arona", "gender": "F", "note": "trợ lý"}, {"name": "Sensei", "gender": "M"}],
    "pronouns": [
        {"speaker": "Arona", "listener": "Sensei", "mode": "speech", "state": "normal",
         "self": "em", "address": "thầy"},
        {"speaker": "Narrator", "mode": "narration", "state": "normal", "refer": "thầy"},
    ],
    "glossary": [{"src": "Schale", "vi": "Schale", "note": "tổ chức"}, {"src": "Kivotos", "vi": "Kivotos"}],
    "facts": ["Sensei là giáo viên."],
}
PREV = {"source": ["Hello."], "target": ["Xin chào."]}
EXAMPLES = [{"source": "Thanks.", "target": "Cảm ơn."}]

LABELED = [
    {"id": "P1", "mode": "speech", "speaker": "Arona", "listener": "Sensei", "state": "worried",
     "text": "Sensei, are you okay?"},
    {"id": "P2", "mode": "narration", "speaker": "Narrator", "listener": None, "state": "normal",
     "text": "He nodded."},
    {"id": "P3", "mode": "thought", "speaker": "Sensei", "listener": "", "state": None, "text": "I'm fine."},
]
UNLABELED = [
    {"id": "P1", "mode": "speech", "speaker": None, "listener": None, "state": None, "text": "Sensei, are you okay?"},
    {"id": "P2", "mode": "narration", "text": "He nodded."},
    {"id": "P3", "mode": "sfx", "speaker": "", "listener": "", "state": "", "text": "Thud."},
]


class ParaLine(unittest.TestCase):
    def test_labeled_full(self):
        self.assertEqual(PT._para_line(LABELED[0]),
                         "[P1 | speech | Arona>Sensei | worried] Sensei, are you okay?")

    def test_labeled_no_listener_default_state(self):
        self.assertEqual(PT._para_line(LABELED[1]), "[P2 | narration | Narrator | normal] He nodded.")
        self.assertEqual(PT._para_line(LABELED[2]), "[P3 | thought | Sensei | -] I'm fine.")

    def test_unlabeled_has_only_id_and_mode(self):
        for p, want in zip(UNLABELED, ["[P1 | speech] Sensei, are you okay?",
                                       "[P2 | narration] He nodded.",
                                       "[P3 | sfx] Thud."]):
            line = PT._para_line(p)
            self.assertEqual(line, want)
            self.assertNotIn("None", line)

    def test_dash_counts_as_missing(self):
        p = {"id": "P1", "mode": "speech", "speaker": "-", "listener": "-", "state": "-", "text": "Hi."}
        self.assertEqual(PT._para_line(p), "[P1 | speech] Hi.")

    def test_state_only(self):
        p = {"id": "P1", "mode": "speech", "state": "angry", "text": "Hi."}
        self.assertEqual(PT._para_line(p), "[P1 | speech | - | angry] Hi.")

    def test_mode_missing_defaults_to_narration(self):
        self.assertEqual(PT._para_line({"id": "P1", "text": "Hi."}), "[P1 | narration] Hi.")


class RenderUser(unittest.TestCase):
    def setUp(self):
        self.text = PT.render_user(CTX, LABELED, PREV, EXAMPLES)

    def test_block_order(self):
        tags = ["style_guide", "scene", "characters", "pronouns", "glossary", "facts", "prev", "examples", "source"]
        pos = [self.text.index(f"<{t}>") for t in tags]
        self.assertEqual(pos, sorted(pos))

    def test_optional_blocks_absent(self):
        t = PT.render_user(CTX, UNLABELED)
        self.assertNotIn("<prev>", t)
        self.assertNotIn("<examples>", t)
        self.assertNotIn("None", t)

    def test_empty_blocks_say_khong_co(self):
        t = PT.render_user({}, UNLABELED)
        self.assertIn("<characters>\n(không có)\n</characters>", t)

    def test_notes_rendered(self):
        self.assertIn("- Arona (F): trợ lý", self.text)
        self.assertIn("- Schale = Schale (tổ chức)", self.text)
        self.assertIn("tóm tắt: Arona chào Sensei.", self.text)


class TrainText(unittest.TestCase):
    def test_ends_with_im_end_without_newline(self):
        tok = FakeTokenizer()
        full = PT.build_train_text(tok, CTX, UNLABELED, ["a", "b", "c"], PREV, None)
        self.assertTrue(full.endswith("<|im_end|>"))
        self.assertFalse(full.endswith("\n"))

    def test_train_prefix_equals_inference_prompt(self):
        tok = FakeTokenizer()
        prompt = PT.build_prompt_text(tok, CTX, UNLABELED, PREV, None)
        full = PT.build_train_text(tok, CTX, UNLABELED, ["a", "b", "c"], PREV, None)
        self.assertTrue(full.startswith(prompt))

    def test_target_length_mismatch_raises(self):
        with self.assertRaises(AssertionError):
            PT.render_target(UNLABELED, ["only one"])

    def test_version(self):
        self.assertEqual(PT.TEMPLATE_VERSION, "v2")


class ParseOutput(unittest.TestCase):
    def test_ok(self):
        got, flags = PT.parse_output("[P1] Một\n[P2] Hai\n[P3] Ba", UNLABELED)
        self.assertEqual(flags, [])
        self.assertEqual(got, {"P1": "Một", "P2": "Hai", "P3": "Ba"})

    def test_flags(self):
        _, flags = PT.parse_output("[P1] Một\n[P3] Ba", UNLABELED)
        self.assertIn("para_mismatch", flags)
        _, flags = PT.parse_output("<think>x</think>[P1] a\n[P2] b\n[P3] c", UNLABELED)
        self.assertIn("think_tag", flags)
        _, flags = PT.parse_output("[P1] a\n[P2] \n[P3] c", UNLABELED)
        self.assertIn("empty_para", flags)


@unittest.skipUnless(os.environ.get("PT_V1"), "đặt biến môi trường PT_V1 để so với template v1")
class RegressionVsV1(unittest.TestCase):
    """Mẫu CÓ NHÃN phải in y hệt v1 (chỉ SYSTEM và đuôi chuỗi train là khác)."""

    @classmethod
    def setUpClass(cls):
        v1_path = Path(os.environ["PT_V1"])
        if not v1_path.is_absolute():
            v1_path = REPO_ROOT / v1_path
        if not v1_path.is_file():
            raise unittest.SkipTest(f"không thấy file PT_V1 ({v1_path})")
        cls.v1 = load_module(str(v1_path), "pt_v1")
        if getattr(cls.v1, "TEMPLATE_VERSION", None) != "v1":
            raise unittest.SkipTest(f"PT_V1 ({v1_path}) đã là {getattr(cls.v1, 'TEMPLATE_VERSION', '?')}, không còn là v1")

    def test_render_user_identical_for_labeled(self):
        labeled = [p for p in LABELED if p["listener"] and p["speaker"]] + [LABELED[1]]
        for prev, ex in ((None, None), (PREV, None), (PREV, EXAMPLES)):
            self.assertEqual(PT.render_user(CTX, labeled, prev, ex), self.v1.render_user(CTX, labeled, prev, ex))

    def test_render_target_identical(self):
        self.assertEqual(PT.render_target(LABELED, ["a", "b", "c"]), self.v1.render_target(LABELED, ["a", "b", "c"]))

    def test_only_expected_differences(self):
        self.assertTrue(PT.SYSTEM.startswith(self.v1.SYSTEM.rstrip()))
        tok = FakeTokenizer()
        old = self.v1.build_train_text(tok, CTX, LABELED[:2], ["a", "b"])
        new = PT.build_train_text(tok, CTX, LABELED[:2], ["a", "b"])
        self.assertTrue(old.endswith("<|im_end|>\n"))
        self.assertTrue(new.endswith("<|im_end|>"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
