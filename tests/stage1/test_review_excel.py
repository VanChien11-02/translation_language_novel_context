import tempfile
import unittest
from io import BytesIO
from pathlib import Path

from openpyxl import load_workbook

from src.STAGE1_PREPARE_DATA_TRAIN.pipeline.review_excel import read_review, write_review


def issue(ident="A1", kind="alignment", **overrides):
    return dict(id=ident, kind=kind, level="REVIEW", chapter=2, para=7,
                source="=1+1", target="Hai", message="Kiểm tra", action="Đối chiếu") | overrides


class ReviewExcelTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "review.xlsx"
        self.result = dict(run_id="R001", revision=2, source_hash="abc", issues=[issue()])

    def export(self, *issues):
        if issues:
            self.result["issues"] = list(issues)
        write_review(self.path, self.result)
        return load_workbook(BytesIO(self.path.read_bytes()))

    def test_no_review_no_file(self):
        self.result["issues"] = [issue(level="ERROR"), issue(level="WARNING")]
        write_review(self.path, self.result)
        self.assertFalse(self.path.exists())

    def test_only_needed_sheets_literal_text_and_editable_fields(self):
        book = self.export(issue(), issue("G1", "glossary", source="#N/A"),
                           issue("X", level="INFO"))
        self.assertEqual(book.sheetnames, ["Căn đoạn", "Thuật ngữ"])
        sheet = book.active
        self.assertEqual(sheet["D4"].value, "=1+1")
        self.assertEqual(sheet["D4"].data_type, "s")
        self.assertEqual(book["Thuật ngữ"]["D4"].data_type, "s")
        self.assertTrue(sheet.protection.sheet)
        self.assertTrue(sheet["D4"].protection.locked)
        for col in "GHI":
            self.assertFalse(sheet[col + "4"].protection.locked)
        self.assertEqual(read_review(self.path, self.result), {
            key: dict(decision="pending", value="", note="") for key in ("A1", "G1")
        })

    def test_decisions_across_sheets(self):
        book = self.export(issue(target=""), issue("C", "character"),
                           issue("P", "pronoun"), issue("G", "glossary"))
        book["Căn đoạn"]["G4"] = "Sửa"
        book["Căn đoạn"]["H4"] = "Hai"
        book["Căn đoạn"]["I4"] = "Đã đối chiếu"
        book["Nhân vật"]["G4"] = "Chấp nhận"
        book["Xưng hô"]["G4"] = "skip"
        book.save(self.path)
        self.assertEqual(read_review(self.path, self.result), {
            "A1": dict(decision="edit", value="Hai", note="Đã đối chiếu"),
            "C": dict(decision="accept", value="", note=""),
            "P": dict(decision="pending", value="", note=""),
            "G": dict(decision="pending", value="", note=""),
        })

    def test_row_order_does_not_determine_identity(self):
        book = self.export(issue(), issue("A2", para=8))
        sheet = book.active
        for a, b in zip(sheet[4], sheet[5]):
            a.value, b.value = b.value, a.value
            if a.column == 4:
                a.data_type = b.data_type = "s"
        sheet["G4"] = "accept"
        book.save(self.path)
        answers = read_review(self.path, self.result)
        self.assertEqual(answers["A2"]["decision"], "accept")
        self.assertEqual(answers["A1"]["decision"], "pending")

    def test_invalid_decisions_and_formulas(self):
        book = self.export(issue(target=" "))
        for decision, value, note in [
            ("accept", "", ""), ("edit", "  ", ""), ("???", "", ""),
            ("edit", "=1+1", ""), ("edit", "Hai", "=2"), ("=1", "", ""),
            ("edit", 42, ""),
        ]:
            with self.subTest(decision=decision, value=value, note=note):
                sheet = book.active
                sheet["G4"], sheet["H4"], sheet["I4"] = decision, value, note
                book.save(self.path)
                with self.assertRaises(ValueError):
                    read_review(self.path, self.result)

    def test_do_not_discard_a_draft_or_apply_it_implicitly(self):
        book = self.export()
        sheet = book.active
        sheet["H4"] = "Bản sửa"
        sheet["G4"] = "Chờ duyệt"
        book.save(self.path)
        self.assertEqual(read_review(self.path, self.result)["A1"],
                         dict(decision="pending", value="Bản sửa", note=""))
        sheet["G4"] = "Chấp nhận"
        book.save(self.path)
        with self.assertRaises(ValueError):
            read_review(self.path, self.result)
        sheet["G4"] = "edit"
        book.save(self.path)
        self.assertEqual(read_review(self.path, self.result)["A1"],
                         dict(decision="edit", value="Bản sửa", note=""))

    def test_stale_or_modified_reference_data(self):
        original = self.export(issue(), issue("B", para=8))
        raw = self.path.read_bytes()
        for cell, value in [("A3", "ID?"), ("A4", "B"), ("A4", None), ("A4", "other"),
                            ("B4", 9), ("C4", 1), ("D4", "=1+1"), ("E4", "khác"),
                            ("F4", ""), ("J4", "khác"), ("K4", "R002"),
                            ("L4", 1), ("M4", "old"), ("N4", "=1")]:
            with self.subTest(cell=cell, value=value):
                book = load_workbook(BytesIO(raw))
                book.active[cell] = value
                book.save(self.path)
                with self.assertRaises(ValueError):
                    read_review(self.path, self.result)
        original.active.delete_rows(5)
        original.save(self.path)
        with self.assertRaises(ValueError):
            read_review(self.path, self.result)

    def test_sheet_set_and_membership(self):
        book = self.export(issue(), issue("B", "pronoun"))
        book.active.title = "Khác"
        book.save(self.path)
        with self.assertRaises(ValueError):
            read_review(self.path, self.result)
        book.active.title = "Căn đoạn"
        book.active["A4"], book["Xưng hô"]["A4"] = "B", "A1"
        book.save(self.path)
        with self.assertRaises(ValueError):
            read_review(self.path, self.result)

    def test_never_overwrite_and_refuse_open_workbook(self):
        self.export()
        before = self.path.read_bytes()
        with self.assertRaises(FileExistsError):
            write_review(self.path, self.result)
        self.path.with_name("~$review.xlsx").touch()
        with self.assertRaisesRegex(ValueError, "Excel"):
            read_review(self.path, self.result)
        self.assertEqual(self.path.read_bytes(), before)

    def test_malformed_file_and_invalid_export(self):
        for rows in ([issue(), issue()], [issue(kind="unknown")], [issue(source="x" * 32768)]):
            with self.assertRaises(ValueError):
                self.export(*rows)
            self.assertFalse(self.path.exists())
        self.path.write_bytes(b"invalid")
        with self.assertRaises(ValueError):
            read_review(self.path, self.result)
