import sys
import tempfile
import types
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(SRC / "STAGE3_TRANSLATE"), str(SRC / "REVIEW_TRANSLATION")]
try:
    import quality_checks  # noqa: F401
except ImportError:
    sys.modules["quality_checks"] = types.ModuleType("quality_checks")

import review_text as RT
import src.REVIEW_TRANSLATION.s3_review_sync as SY


def make_workspace(entries, chapter=104):
    d = tempfile.TemporaryDirectory()
    ws = Path(d.name)
    RT.prepare_review(ws, chapter, "run-a", "fp-a", entries)
    return d, ws


ENTRIES = [dict(para=60, text="Cô mở cửa.", kind="ok", scene_before=False),
           dict(para=61, text="Tôi đọc sách.", kind="review", scene_before=True),
           dict(para=62, text="Anh gật đầu.\n[104-9] trích dẫn\n***", kind="ok", scene_before=False),
           dict(para=63, text="Em đã rõ.", kind="ok", scene_before=False)]


def row(decision="", final="", error="", gold="", machine=""):
    return dict(decision=decision, final=final, error=error, note="", gold=gold, machine=machine)


class Plan(unittest.TestCase):
    machine = {60: "Cô mở cửa.", 61: "Tôi đọc sách.", 62: "Anh gật đầu.", 63: "Em đã rõ."}

    def plan(self, excel, current=None, revision=0, **kw):
        return SY.plan_changes(excel, self.machine, current or dict(self.machine), revision, **kw)

    def test_decision_kinds(self):
        excel = {60: row("giữ bản người", gold="Cô ấy mở cửa."), 61: row("sửa tay (ghi ở Bản final)", final="Em đọc sách.", error="pronoun"),
                 62: row("cần rule/glossary", error="terminology"), 63: row("giữ bản máy")}
        p = self.plan(excel)
        self.assertEqual(p["edits"], {60: "Cô ấy mở cửa.", 61: "Em đọc sách."})
        self.assertEqual(p["flags"], [62])
        self.assertEqual(p["errors"], {61: "pronoun", 62: "terminology"})
        self.assertEqual(p["unflags"], [])                       # revision 0: chưa lưu lần nào, không cần gỡ cờ
        self.assertEqual(p["problems"], [])

    def test_unflag_decided_rows_after_first_save(self):
        p = self.plan({60: row("giữ bản máy"), 61: row("bỏ qua"), 62: row("cần rule/glossary")}, revision=2)
        self.assertEqual(p["unflags"], [60, 61])
        self.assertEqual(p["flags"], [62])

    def test_final_without_decision_is_edit_and_problems(self):
        self.assertEqual(self.plan({61: row(final="Em đọc.")})["edits"], {61: "Em đọc."})
        for bad in (row("giữ bản người"), row("sửa tay"), row("linh tinh"), row(error="abc")):
            self.assertTrue(self.plan({61: bad})["problems"], bad)

    def test_manual_txt_edit_conflict(self):
        cur = {**self.machine, 61: "Mình đọc sách."}
        p = self.plan({61: row("sửa tay", final="Em đọc sách.")}, current=cur)
        self.assertEqual((p["edits"], p["conflicts"]), ({}, [61]))
        p = self.plan({61: row("sửa tay", final="Em đọc sách.")}, current=cur, force_overwrite=True)
        self.assertEqual(p["edits"], {61: "Em đọc sách."})
        p = self.plan({61: row("sửa tay", final="Mình đọc sách.")}, current=cur)          # TXT đã đúng ý Excel
        self.assertEqual((p["edits"], p["conflicts"]), ({}, []))

    def test_run_mismatch_blocks(self):
        p = self.plan({61: row("giữ bản máy", machine="Một câu hoàn toàn khác.")})
        self.assertTrue(any("run khác" in x for x in p["problems"]))
        self.assertFalse(self.plan({61: row("giữ bản máy", machine="Một câu hoàn toàn khác.")}, ignore_run_mismatch=True)["problems"])
        self.assertFalse(self.plan({61: row("giữ bản máy", machine="Tôi   đọc sách.")})["problems"])   # khác khoảng trắng thì không sao

    def test_decided_prefix_and_command(self):
        excel = {60: row("giữ bản máy"), 61: row("bỏ qua"), 62: row(), 63: row("giữ bản máy")}
        self.assertEqual(SY.decided_prefix(excel, [60, 61, 62, 63]), 61)
        plan = dict(edits={}, flags=[62, 62], unflags=[60, 62], errors={61: "meaning"})
        argv = SY.build_command(104, Path("ws dir"), plan, upto=61, done=False)
        self.assertEqual(argv[argv.index("--flag") + 1], "62")
        self.assertEqual(argv.count("--flag"), 1)
        self.assertEqual(argv[argv.index("--unflag") + 1], "60")
        self.assertNotIn("62", argv[argv.index("--unflag"):argv.index("--error")])
        self.assertIn("61=meaning", argv)
        self.assertIn('"ws dir"', SY.quote(argv))


class Write(unittest.TestCase):
    def setUp(self):
        d, self.ws = make_workspace(ENTRIES)
        self.addCleanup(d.cleanup)
        self.baseline = RT.load_baseline(self.ws, 104)
        self.path = RT.review_path(self.ws, 104)

    def test_edit_keeps_structure_and_roundtrips(self):
        before = self.path.read_text(encoding="utf-8").split("\n")
        edits = {61: "Em đọc sách.", 62: "Anh gật đầu.\n[104-9] khác\n***\nvà thêm"}
        backup = SY.write_review(self.path, edits, self.baseline)
        after = self.path.read_text(encoding="utf-8")
        self.assertEqual(after.split("\n")[:2], before[:2])                    # identity và revision giữ nguyên
        self.assertEqual(backup.read_text(encoding="utf-8").split("\n"), before)
        self.assertIn("[104-61]⚠ Em đọc sách.", after)
        self.assertIn("***\n\n[104-61]", after)                                # vạch phân cảnh vẫn nằm trước đoạn 61
        parsed = RT.read_review(self.path, self.baseline)
        self.assertEqual(parsed[61], "Em đọc sách.")
        self.assertEqual(parsed[62], edits[62])
        self.assertEqual(parsed[60], "Cô mở cửa.")
        self.assertEqual(parsed[63], "Em đã rõ.")

    def test_no_change_when_only_whitespace_equal(self):
        self.assertEqual(SY.apply_to_lines(self.path.read_text(encoding="utf-8").split("\n"), {}),
                         self.path.read_text(encoding="utf-8").split("\n"))

    def test_invalid_workbook_releases_input(self):
        from openpyxl import Workbook
        xlsx = self.ws / "invalid.xlsx"
        wb = Workbook()
        wb.active.title = "Đọc"
        wb.active.append(["Mã"])
        wb.save(xlsx)
        with self.assertRaisesRegex(ValueError, "thiếu cột"):
            SY.read_excel(xlsx, 104)
        xlsx.rename(self.ws / "corrected.xlsx")

    def test_sync_chapter_end_to_end(self):
        from openpyxl import Workbook
        wb = Workbook()
        ws = wb.active
        ws.title = "Đọc"
        ws.append(["Mã", "Chương", "Đoạn", "Bản người", "Bản máy [r2]", "Quyết định", "Bản final", "Loại lỗi", "Ghi chú"])
        ws.append(["104-60", 104, 60, "Cô ấy mở cửa.", "Cô mở cửa.", "giữ bản người", None, None, None])
        ws.append(["104-61", 104, 61, "", "Tôi đọc sách.", "sửa tay (ghi ở Bản final)", "Em đọc sách.", "pronoun", None])
        ws.append(["104-62", 104, 62, "", "Anh gật đầu.\n[104-9] trích dẫn\n***", "cần rule/glossary", None, "terminology", None])
        ws.append(["105-1", 105, 1, "", "x", "giữ bản máy", None, None, None])               # chương khác: bỏ qua
        xlsx = self.ws / "doc.xlsx"
        wb.save(xlsx)
        args = types.SimpleNamespace(workspace=str(self.ws), xlsx=str(xlsx), force_overwrite=False, ignore_run_mismatch=False,
                                     upto=61, done=False, force=False, apply=True, run=False)
        self.assertTrue(SY.sync_chapter(104, args))
        parsed = RT.read_review(self.path, self.baseline)
        self.assertEqual((parsed[60], parsed[61]), ("Cô ấy mở cửa.", "Em đọc sách."))
        cmd = (self.ws / "chuong_104_save_command.txt").read_text(encoding="utf-8")
        for part in ("--upto 61", "--flag 62", "--error 61=pronoun", "--error 62=terminology"):
            self.assertIn(part, cmd)
        # chạy lại cùng Excel: không đổi gì, không lỗi
        self.assertTrue(SY.sync_chapter(104, args))


if __name__ == "__main__":
    unittest.main()
