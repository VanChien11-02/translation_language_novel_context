import _paths  # noqa: F401
import os
import re
import sys
import tempfile
import types
import unittest

if "quality_checks" not in sys.modules:                        # chỉ khi môi trường test thiếu STAGE2_FINE_TUNE_MODEL/evaluation/quality_checks.py
    try:
        import quality_checks  # noqa: F401
    except ImportError:
        q = types.ModuleType("quality_checks")
        q.paragraphs = lambda text: {m.group(1): m.group(2).strip() for m in re.finditer(r"^\[(P\d+)\]\s*(.*)$", text, re.M)}
        sys.modules["quality_checks"] = q

import s3_review_sheet as V
import s3_common  # noqa: F401
import step12_export as S12


def para(ch, n, src, tgt, mode="speech"):
    return dict(chapter=ch, para=n, source=src, target=tgt, mode=mode)


def world():
    ps = [para(104, 1, "Good morning, Sensei! Did you sleep well?", "“Chào buổi sáng, thầy! Thầy ngủ ngon không?”"),
          para(104, 2, "Arona smiled.", "Arona mỉm cười.", "narration"),
          para(104, 3, "I made some tea for you.", None),
          para(104, 4, "The wind blew softly across the quiet street.", "Gió thổi nhẹ qua con phố yên tĩnh.", "narration"),
          para(104, 5, "Prefect Team is here.", "Ban Kỷ Luật đến rồi.")]
    return dict(paras={104: ps}, glossary=[dict(src="Prefect Team", tgt="Đội Prefect", rx=[re.compile("Prefect Team", re.I)])])


def row(ps, text_by_num, status="ok", soft=None):
    nums = [p["para"] for p in ps]
    out = "\n".join(f"[P{i + 1}] {text_by_num[n]}" for i, n in enumerate(nums) if n in text_by_num)
    return dict(chapter=104, chunk_id="c1", para_ids=[f"P{i + 1}" for i in range(len(nums))], para_numbers=nums, para_start=nums[0],
                para_end=nums[-1] + 1, status=status, soft=soft or [], output=out,
                source_sha=S12.sha("\n".join(p["source"] for p in ps)))


class Build(unittest.TestCase):
    def setUp(self):
        self.w = world()
        ps = self.w["paras"][104]
        good = {1: "“Chào buổi sáng, thầy! Thầy ngủ ngon không?”", 2: "Arona mỉm cười.", 3: "Em đã pha trà cho thầy.",
                4: "Gió thổi nhẹ qua con phố yên tĩnh.", 5: "Đội Prefect đến rồi."}
        self.runs = {"r2": [row(ps, good)]}

    def test_every_paragraph_present_with_reasons(self):
        rows, gl = V.build_rows(self.w, [104], self.runs)
        self.assertEqual([r["para"] for r in rows], [1, 2, 3, 4, 5])
        by = {r["para"]: r for r in rows}
        self.assertEqual(by[3]["priority"], "Không so được")                  # không có bản người
        self.assertIn("không có bản người", by[3]["reasons"][0])
        self.assertEqual(by[1]["priority"], "Thấp")                            # giống hệt bản người
        self.assertEqual(by[1]["chrf"]["r2"], 1.0)
        self.assertEqual(gl[0]["term"], "Prefect Team")
        self.assertEqual((gl[0]["gold_lacks"], gl[0]["machine_misses"]), (1, 0))

    def test_pronoun_and_term_raise_priority(self):
        ps = self.w["paras"][104]
        bad = {1: "“Chào buổi sáng! Anh ngủ ngon không?”", 5: "Ban Kỷ Luật đến rồi."}
        self.w["paras"][104][4]["target"] = "Đội Prefect đến rồi."                  # người có dùng thuật ngữ, máy không
        self.runs = {"r2": [row(ps, {**bad, 2: "x", 3: "y", 4: "z", 5: "Ban Kỷ Luật đến rồi."})]}
        rows, _ = V.build_rows(self.w, [104], self.runs)
        self.assertIn(rows[0]["priority"], ("Cao", "Trung bình"))
        self.assertTrue(any("xưng hô" in x for x in rows[0]["reasons"]))

    def test_missing_machine_chunk(self):
        rows, _ = V.build_rows(self.w, [104], {"r2": []})
        self.assertTrue(all(r["priority"] == "Không so được" for r in rows))
        self.assertIn("thiếu bản máy", rows[0]["reasons"][0])

    def test_two_runs_and_xlsx(self):
        from openpyxl import load_workbook
        ps = self.w["paras"][104]
        self.runs["r0"] = [row(ps, {1: "“Chào, anh khỏe không?”"})]
        rows, gl = V.build_rows(self.w, [104], self.runs)
        self.assertEqual(rows[0]["machine"]["r0"], "“Chào, anh khỏe không?”")
        self.assertEqual(rows[1]["machine"]["r0"], "")
        with tempfile.TemporaryDirectory() as d:
            path = V.write_xlsx(rows, gl, self.runs, os.path.join(d, "x.xlsx"), meta={"chương": "104"})
            wb = load_workbook(path)
            self.assertEqual(wb.sheetnames, ["Hướng dẫn", "Đọc", "Tổng quan", "Thuật ngữ"])
            ws = wb["Đọc"]
            head = [c.value for c in ws[1]]
            self.assertIn("Bản máy [r0]", head)
            self.assertIn("Quyết định", head)
            self.assertEqual(ws.max_row, 6)
            self.assertEqual(ws["A2"].value, "104-1")
            self.assertEqual(len(ws.data_validations.dataValidation), 2)
            self.assertEqual(ws.freeze_panes, "H2")


if __name__ == "__main__":
    unittest.main()
