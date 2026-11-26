"""Test cho slice_chapters. Đặt cạnh slice_chapters.py và check_chapter_files.py, chạy:  python test_slice_chapters.py"""
import contextlib
import io
import os
import tempfile
import unittest

import slice_chapters as S

EN = """[Blue Archive] Where All Hatred Begins (1-200)

Chapter 10: Ten

Ten line one.

Chapter 11: Eleven

"Eleven line one."

* * *

Eleven line two.

##### Chapter 12: Twelve #####

Twelve line one.

Chapter 13: Thirteen

Thirteen line one.
"""

VI = """Giới thiệu truyện.

Chương 10: Mười

Dòng mười.

Chương 11: Mười một

“Dòng một.”

Chương 12: Mười hai

Dòng mười hai.
"""


class Parse(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(S.parse_chapters("11-13,20, 25"), {11, 12, 13, 20, 25})

    def test_parse_invalid(self):
        for bad in ("x", "5-3", "", ","):
            with self.assertRaises(ValueError):
                S.parse_chapters(bad)


class SliceText(unittest.TestCase):
    def test_keeps_only_requested_chapters_and_formatting(self):
        out, kept = S.slice_text(EN, {11, 12}, "en")
        self.assertEqual(kept, [11, 12])
        self.assertTrue(out.startswith("Chapter 11: Eleven"))
        self.assertIn("* * *", out)                                  # dấu ngắt cảnh được giữ
        self.assertIn("##### Chapter 12: Twelve #####", out)           # kiểu tiêu đề gốc được giữ
        for banned in ("Ten line", "Thirteen", "Blue Archive", "Chapter 10", "Chapter 13"):
            self.assertNotIn(banned, out)

    def test_text_before_first_heading_is_dropped(self):
        out, _ = S.slice_text(EN, {10}, "en")
        self.assertNotIn("Blue Archive", out)
        self.assertTrue(out.startswith("Chapter 10"))

    def test_vietnamese_headings(self):
        out, kept = S.slice_text(VI, {11}, "vi")
        self.assertEqual(kept, [11])
        self.assertIn("“Dòng một.”", out)
        self.assertNotIn("Mười hai", out)

    def test_wrong_language_finds_nothing(self):
        self.assertEqual(S.slice_text(EN, {11}, "vi")[1], [])

    def test_missing_chapters_are_simply_absent(self):
        _, kept = S.slice_text(EN, {11, 99}, "en")
        self.assertEqual(kept, [11])

    def test_result_is_valid_input_for_the_checker_regexes(self):
        out, _ = S.slice_text(EN, {11, 12, 13}, "en")
        heads = [S.CH_SRC.match(" ".join(b.split())) for b in out.split("\n\n")]
        self.assertEqual([int(m.group(1)) for m in heads if m], [11, 12, 13])


class Files(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.d = self._tmp.name

    def tearDown(self):
        self._tmp.cleanup()

    def write(self, name, text, newline="\n"):
        path = os.path.join(self.d, name)
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(text.replace("\n", newline))
        return path

    def test_crlf_and_original_file_untouched(self):
        src = self.write("en.txt", EN, "\r\n")
        dst = os.path.join(self.d, "out.txt")
        before = open(src, "rb").read()
        kept = S.slice_file(src, dst, {11}, "en")
        self.assertEqual(kept, [11])
        self.assertEqual(open(src, "rb").read(), before)
        raw = open(dst, "rb").read()
        self.assertIn(b"\r\n", raw)
        self.assertNotIn(b"\n\n", raw.replace(b"\r\n", b""))              # không còn LF trần lẫn vào

    def test_cli_reports_and_refuses_same_file(self):
        src = self.write("vi.txt", VI)
        dst = os.path.join(self.d, "vi_out.txt")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(S.main(["--in", src, "--out", dst, "--chapters", "11-13", "--lang", "vi"]), 0)
        self.assertIn("2 chương (11..12)", buf.getvalue())
        self.assertIn("thiếu trong file gốc: [13]", buf.getvalue())
        with self.assertRaises(SystemExit):
            S.main(["--in", src, "--out", src, "--chapters", "11", "--lang", "vi"])

    def test_nothing_to_keep_is_an_error(self):
        src = self.write("en.txt", EN)
        with self.assertRaises(SystemExit):
            S.slice_file(src, os.path.join(self.d, "x.txt"), {50}, "en")


if __name__ == "__main__":
    unittest.main(verbosity=2)
