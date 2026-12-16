import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
STAGE = ROOT / "src/STAGE1_PREPARE_DATA_TRAIN"


class Workflow(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.tmp = Path(work.name)
        self.out = self.tmp / "reports"
        self.seed = self.tmp / "seed"
        self.seed.mkdir()
        for name, text in {
            "characters.csv": "name,kind\nAlice,person\n",
            "glossary.csv": "source,target\nSchool,Trường\n",
            "pronoun_rules.csv": "speaker,listener,confirmed\n",
            "style_guide.txt": "Dịch rõ ràng.",
        }.items():
            (self.seed / name).write_text(text, encoding="utf8")
        self.en = self.tmp / "en.txt"
        self.vi = self.tmp / "vi.txt"
        self.en.write_text("Chapter 123: Test\n\nAlice went to school today.", encoding="utf8")
        self.vi.write_text("Chương 123: Test\n\nAlice đến trường hôm nay.", encoding="utf8")

    def cli(self, *args, ok=True):
        proc = subprocess.run([sys.executable, str(STAGE / "stage1.py"), *map(str, args),
                               "--reports", str(self.out)], cwd=self.tmp, capture_output=True,
                              encoding="utf8", env=dict(os.environ, PYTHONUTF8="1"))
        self.assertEqual(proc.returncode == 0, ok, proc.stdout + proc.stderr)
        return proc

    def daily(self, cmd="run", **kw):
        return self.cli(cmd, "--en", self.en, "--vi", self.vi, "--chapters", "123",
                        "--seed", self.seed, "--no-db", **kw)

    def result(self):
        path, = (self.out / "runs").glob("*/result.json")
        return json.loads(path.read_text(encoding="utf8"))

    def test_offline_preview_and_stale_seed(self):
        self.daily()
        result = self.result()
        self.assertFalse(result["applied"])
        self.assertIn(result["status"], ("READY", "REVIEW"))
        self.assertTrue((self.out / "dashboard.html").is_file())
        (self.seed / "style_guide.txt").write_text("updated", encoding="utf8")
        self.cli("resume", "--run", result["run_id"], "--apply", ok=False)
        self.assertFalse(self.result()["applied"])
        self.assertIn("seed", str(self.result()["issues"]).lower())

    def test_missing_chapter_stops_before_db(self):
        self.vi.write_text("Chương 124: Other\n\nĐoạn khác.", encoding="utf8")
        self.daily(ok=False)
        self.assertEqual(self.result()["status"], "ERROR")

    def test_history_and_no_workbook_for_check(self):
        self.daily("check")
        self.assertEqual(self.result()["status"], "PASS")
        self.assertFalse(list(self.out.rglob("*.xlsx")))
        self.daily("align")
        self.assertEqual(len(list((self.out / "runs").glob("*/result.json"))), 2)

    def test_reject_run_path_traversal(self):
        self.cli("resume", "--run", "../outside", ok=False)
        self.assertFalse((self.out / "outside").exists())

    def test_review_retry_and_revision(self):
        import openpyxl
        self.vi.write_text("Chương 123: Test\n\n“Đã đến trường.", encoding="utf8")
        self.daily()
        result = self.result()
        self.assertEqual(result["status"], "REVIEW")
        folder = self.out / "runs" / result["run_id"]
        resume = ("resume", "--run", result["run_id"], "--review")
        source = folder / result["workbook"]
        draft = self.tmp / "draft.xlsx"
        book = openpyxl.load_workbook(source)
        sheet = book["Căn đoạn"]
        sheet["H4"] = "Bản nháp"
        book.save(draft)
        self.cli(*resume, draft)
        second = self.result()
        self.assertEqual(second["revision"], 2)
        self.assertEqual((folder / "revisions/2/submitted.xlsx").read_bytes(), draft.read_bytes())
        self.cli(*resume, source, ok=False)
        self.assertEqual(self.result()["status"], "ERROR")
        book = openpyxl.load_workbook(folder / second["workbook"])
        sheet = book["Căn đoạn"]
        self.assertEqual(sheet["H4"].value, "Bản nháp")
        sheet["G4"] = "Sửa"
        sheet["H4"] = "Alice đã đến trường."
        book.save(draft)
        self.cli(*resume, draft)
        final = self.result()
        self.assertEqual(final["revision"], 4)
        self.assertIsNone(final["workbook"])
        self.assertEqual(final["status"], "READY")
        self.assertFalse(final["applied"])
        self.assertEqual(final["answers"]["align-123-1"]["value"], "Alice đã đến trường.")

    def test_duplicate_heading(self):
        self.en.write_text("Chapter 123: First\n\nA.\n\nChapter 123: Again\n\nB.", encoding="utf8")
        self.daily(ok=False)
        self.assertIn("Trùng", str(self.result()["issues"]))

    def test_invalid_review_options_block_run_before_sql(self):
        self.cli("run", "--chapters", "123", "--apply", "--review-limit", "1", ok=False)
        self.assertIn("--review-limit", str(self.result()["issues"]))

    def test_cannot_report_into_seed(self):
        self.out = self.seed
        self.daily(ok=False)
        self.assertFalse((self.seed / "runs").exists())

    def test_suggestions_do_not_touch_seed(self):
        before = {p.name: p.read_bytes() for p in self.seed.iterdir()}
        self.en.write_text("Chapter 123: School\n\nMargaret greeted Isabelle.", encoding="utf8")
        self.daily("suggest")
        self.assertIn("Đề xuất", self.result()["metrics"])
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.seed.iterdir()})
