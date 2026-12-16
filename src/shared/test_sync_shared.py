"""Test cho sync_shared.py bằng một repo giả trong thư mục tạm (không đụng repo thật).
Chạy trong src/shared:  python test_sync_shared.py
"""
import contextlib
import io
import tempfile
import unittest
from pathlib import Path

import sync_shared as S


def write(path: Path, data: bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


class SyncSharedTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.shared = self.root / "src" / "shared"
        write(self.shared / "prompt_template.py", b"A\nline2\n")
        self.same = self.root / "src" / "FINE-TUNE_MODEL" / "prompt_template.py"
        self.diff = self.root / "src" / "STAGE1_PREPARE_DATA_TRAIN" / "prompt_template.py"
        self.eol = self.root / "src" / "TRANSLATION_CHAPTER" / "prompt_template.py"
        self.bundle = self.root / "data" / "export" / "drive_bundle" / "prompt_template.py"
        self.legacy = self.root / "src" / "legacy" / "old" / "prompt_template.py"
        self.venv = self.root / ".venv" / "lib" / "prompt_template.py"
        write(self.same, b"A\nline2\n")
        write(self.diff, b"B\nline2\nextra\n")
        write(self.eol, b"A\r\nline2\r\n")
        write(self.bundle, b"C\n")
        write(self.legacy, b"D\n")
        write(self.venv, b"E\n")
        write(self.root / "src" / "FINE-TUNE_MODEL" / "pronoun_qa.py", b"x = 1\n")
        self._old_here = S.HERE
        S.HERE = self.shared

    def tearDown(self):
        S.HERE = self._old_here
        self._tmp.cleanup()

    def run_cmd(self, fn, *a):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = fn(*a)
        return code, buf.getvalue()

    def status_of(self, rows, path):
        return next(r["status"] for r in rows if r["path"] == path)

    def test_classification_and_skips(self):
        _, rows, missing = S.build_report(self.root)
        paths = {r["path"] for r in rows}
        self.assertEqual(self.status_of(rows, self.same), S.IDENTICAL)
        self.assertEqual(self.status_of(rows, self.diff), S.DIFFERENT)
        self.assertEqual(self.status_of(rows, self.eol), S.EOL_ONLY)
        self.assertEqual(next(r["kind"] for r in rows if r["path"] == self.bundle), "bundle")
        self.assertNotIn(self.legacy, paths)      # legacy bị bỏ qua
        self.assertNotIn(self.venv, paths)        # .venv bị bỏ qua
        self.assertNotIn(self.shared / "prompt_template.py", paths)
        self.assertIn("pronoun_qa.py", missing)   # gợi ý file chưa có trong shared

    def test_include_legacy(self):
        _, rows, _ = S.build_report(self.root, include_legacy=True)
        self.assertIn(self.legacy, {r["path"] for r in rows})

    def test_check_exit_code_and_labels(self):
        code, out = self.run_cmd(S.cmd_check, self.root, False)
        self.assertEqual(code, 1)
        self.assertIn("[LỆCH]", out)
        self.assertIn("[GIỐNG*]", out)
        self.assertIn("[BUNDLE]", out)
        self.assertIn("CHƯA có trong shared", out)

    def test_sync_dry_run_changes_nothing(self):
        before = self.diff.read_bytes()
        code, out = self.run_cmd(S.cmd_sync, self.root, False, False)
        self.assertEqual(code, 0)
        self.assertIn("SẼ GHI ĐÈ", out)
        self.assertEqual(self.diff.read_bytes(), before)

    def test_sync_apply_fixes_managed_only(self):
        self.run_cmd(S.cmd_sync, self.root, False, True)
        canon = (self.shared / "prompt_template.py").read_bytes()
        self.assertEqual(self.diff.read_bytes(), canon)
        self.assertEqual(self.eol.read_bytes(), canon)        # cũng thống nhất kiểu xuống dòng
        self.assertEqual(self.bundle.read_bytes(), b"C\n")    # bundle không bị sửa
        self.assertEqual(self.legacy.read_bytes(), b"D\n")
        self.assertEqual(self.venv.read_bytes(), b"E\n")
        code, _ = self.run_cmd(S.cmd_check, self.root, False)
        self.assertEqual(code, 0)                              # bundle chỉ báo cáo, không làm check fail

    def test_adopt(self):
        src = self.root / "src" / "FINE-TUNE_MODEL" / "pronoun_qa.py"
        code, _ = self.run_cmd(S.cmd_adopt, "pronoun_qa.py", str(src), False)
        self.assertEqual(code, 0)
        self.assertEqual((self.shared / "pronoun_qa.py").read_bytes(), b"x = 1\n")
        code, out = self.run_cmd(S.cmd_adopt, "pronoun_qa.py", str(src), False)   # đã có -> từ chối
        self.assertEqual(code, 2)
        code, _ = self.run_cmd(S.cmd_adopt, "pronoun_qa.py", str(src), True)      # --force -> được
        self.assertEqual(code, 0)

    def test_adopt_rejects_bad_name_and_missing_file(self):
        code, _ = self.run_cmd(S.cmd_adopt, "../evil.py", str(self.same), False)
        self.assertEqual(code, 2)
        code, _ = self.run_cmd(S.cmd_adopt, "x.py", str(self.root / "nope.py"), False)
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
