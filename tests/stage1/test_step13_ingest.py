"""Test cho step13_ingest bằng dữ liệu nhỏ và DB giả (không cần SQL Server).
Đặt cùng thư mục với step13_ingest.py và chạy:  python test_step13_ingest.py

Phép thử quan trọng nhất là OracleAlignClean: kết quả căn của step13 phải GIỐNG HỆT aligned_pairs.csv do chính
align_clean.main sinh ra trên cùng dữ liệu (cần openpyxl vì align_clean.main ghi cả file xlsx)."""
import contextlib
import csv
import io
import os
import sys
import tempfile
import unittest
from datetime import datetime
from unittest import mock

import step13_ingest as I

AC = I.AC

EN_TEXT = """Blue Archive intro line before chapter one.

Chapter 11: The Test

"Are you okay, Sensei?" Arona asked quietly.

He nodded slowly and looked out of the window.

* * *

Thud.

"Yes, thank you. I am fine now."

Hina frowned at the report on the desk for a long time.

Chapter 12: Another

"Run!"

They ran through the dark hallway without stopping.

Chapter 14: Mismatch

The first paragraph is a long sentence about the weather in Kivotos today.

The second paragraph describes how the students gathered in the courtyard.

The third paragraph is about a meeting that went on for several hours.

The fourth paragraph talks about the dinner that nobody wanted to cook.

The fifth paragraph ends with a promise that was never kept at all.
"""

VI_TEXT = """Giới thiệu trước chương một.

Chương 11: Bài kiểm tra

"Thầy ổn chứ ạ?" Arona khẽ hỏi.

Anh gật đầu chậm rãi và nhìn ra ngoài cửa sổ.

* * *

Bịch.

"Ừ, cảm ơn em. Bây giờ thầy ổn rồi."

Hina cau mày nhìn bản báo cáo trên bàn rất lâu.

Chương 12: Chương khác

"Chạy đi!"

Họ chạy qua hành lang tối mà không dừng lại.

Chương 14: Lệch

Một đoạn hoàn toàn không liên quan đến nội dung gốc, nói về một chuyện khác hẳn.
"""

KNOWN = ["Arona", "Sensei", "Hina"]


class Files(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.en = os.path.join(cls._tmp.name, "en.txt")
        cls.vi = os.path.join(cls._tmp.name, "vi.txt")
        for path, text in ((cls.en, EN_TEXT), (cls.vi, VI_TEXT)):
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
        cls.src, cls.tgt = I.load_chapters(cls.en, cls.vi)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()


class Parsing(unittest.TestCase):
    def test_parse_chapters(self):
        self.assertEqual(I.parse_chapters("11-13,20, 25-26"), [11, 12, 13, 20, 25, 26])
        self.assertEqual(I.parse_chapters(" 7 "), [7])

    def test_parse_chapters_invalid(self):
        for bad in ("a", "5-3", "", ",", "1-"):
            with self.assertRaises(ValueError):
                I.parse_chapters(bad)


class Alignment(Files):
    def test_loaded_chapters_ignore_text_before_first_heading(self):
        self.assertEqual(sorted(self.src), [11, 12, 14])
        self.assertEqual(sorted(self.tgt), [11, 12, 14])

    def test_good_chapter_is_accepted_with_metrics(self):
        res, notes = I.align_chapters(self.src, self.tgt, [11])
        r = res[11]
        self.assertEqual((r["n_src"], r["n_tgt"], len(r["rows"])), (5, 5, 5))
        self.assertEqual((r["missing"], r["merged"], r["unmatched_vi"], r["low"]), (0, 0, 0, 0))
        self.assertEqual(r["risk"], 0.0)
        self.assertTrue(r["accepted"])
        self.assertEqual(notes, [])

    def test_scene_break_comes_from_the_separator(self):
        rows = I.align_chapters(self.src, self.tgt, [11])[0][11]["rows"]
        self.assertEqual([bool(x["scene_break"]) for x in rows], [False, False, True, False, False])

    def test_badly_aligned_chapter_is_rejected_with_reason(self):
        res, _ = I.align_chapters(self.src, self.tgt, [14])
        r = res[14]
        self.assertFalse(r["accepted"])
        self.assertEqual(r["missing"], 3)
        self.assertGreater(r["risk"], 0.5)
        self.assertIn("rủi ro căn đoạn", r["reason"])

    def test_threshold_is_adjustable(self):
        res, _ = I.align_chapters(self.src, self.tgt, [14], max_risk=0.95)
        self.assertTrue(res[14]["accepted"])

    def test_chapters_missing_on_either_side_are_reported_not_fatal(self):
        res, notes = I.align_chapters(self.src, self.tgt, [11, 13, 99])
        self.assertEqual(sorted(res), [11])
        self.assertEqual(len(notes), 2)
        self.assertTrue(all("bỏ qua" in n for n in notes))

    def test_only_requested_chapters_are_processed(self):
        res, _ = I.align_chapters(self.src, self.tgt, [12])
        self.assertEqual(sorted(res), [12])

    def test_judge(self):
        base = dict(n_tgt=10, risk=0.10)
        self.assertEqual(I.judge(base, 0.15), (True, ""))
        self.assertEqual(I.judge(dict(base, risk=0.15), 0.15)[0], True)       # đúng bằng ngưỡng vẫn nhận
        self.assertEqual(I.judge(dict(base, risk=0.1501), 0.15)[0], False)
        self.assertEqual(I.judge(dict(base, n_tgt=0), 0.15), (False, "không có đoạn dịch"))


class OracleAlignClean(Files):
    """Kết quả căn của step13 phải giống hệt aligned_pairs.csv của align_clean.main."""

    def test_rows_identical_to_align_clean_main(self):
        try:
            import openpyxl  # noqa: F401
        except ImportError:
            self.skipTest("cần openpyxl để chạy align_clean.main")
        out = os.path.join(self._tmp.name, "ac_out")
        argv = ["align_clean.py", "--source", self.en, "--target", self.vi, "--no-db", "--out", out]
        with mock.patch.object(sys, "argv", argv), contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()):
            AC.main()
        with open(os.path.join(out, "aligned_pairs.csv"), encoding="utf-8-sig", newline="") as f:
            want = {(int(r["chapter"]), int(r["para"])): r for r in csv.DictReader(f)}
        res, _ = I.align_chapters(self.src, self.tgt, [11, 12, 14])
        got = {(r["chapter"], r["para"]): r for res_ch in res.values() for r in res_ch["rows"]}
        self.assertEqual(sorted(got), sorted(want))
        for key, w in want.items():
            g = got[key]
            self.assertEqual(g["source_en"], w["source_en"], key)
            self.assertEqual(g["target_vi"], w["target_vi"], key)
            self.assertEqual(g["conf"], w["conf"], key)
            self.assertEqual("; ".join(g["flags"]), w["flags"], key)
            self.assertEqual("Y" if g["scene_break"] else "", w["scene_break"], key)


class DbRows(Files):
    def rows(self, ch=11):
        return I.to_db_rows(I.align_chapters(self.src, self.tgt, [ch])[0][ch]["rows"], KNOWN)

    def test_modes_come_from_para_mode(self):
        modes = [r["mode"] for r in self.rows()]
        self.assertEqual(modes, ["speech", "narration", "sfx", "speech", "narration"])

    def test_known_name_makes_a_short_line_narration(self):
        rows = [dict(chapter=11, para=1, source_en="Arona.", target_vi="Arona.", conf="high", flags=[],
                     scene_break=False)]
        self.assertEqual(I.to_db_rows(rows, KNOWN)[0]["mode"], "narration")
        self.assertEqual(I.to_db_rows(rows, [])[0]["mode"], "sfx")

    def test_columns_and_types(self):
        r = self.rows()[0]
        self.assertEqual(set(r), {"chapter", "para", "source_en", "target_vi", "mode", "scene_break", "conf", "flags"})
        self.assertEqual((r["chapter"], r["para"], r["scene_break"], r["conf"]), (11, 1, 0, "high"))
        self.assertEqual(r["flags"], "quotes_normalized")
        self.assertEqual(self.rows()[2]["scene_break"], 1)
        self.assertIsNone(self.rows()[1]["flags"])                           # không có cờ -> NULL

    def test_missing_target_becomes_null_and_flags_are_truncated(self):
        rows = [dict(chapter=1, para=1, source_en="x y z w", target_vi="", conf="none",
                     flags=["target_missing"] + ["f" * 50] * 20, scene_break=False)]
        r = I.to_db_rows(rows, KNOWN)[0]
        self.assertIsNone(r["target_vi"])
        self.assertLessEqual(len(r["flags"]), 400)

    def test_empty_source_is_an_error(self):
        with self.assertRaises(ValueError):
            I.to_db_rows([dict(chapter=1, para=1, source_en="  ", target_vi="a", conf="low", flags=[],
                               scene_break=False)], KNOWN)

    def test_values_fit_the_schema(self):
        for r in self.rows(11) + self.rows(14):
            self.assertIn(r["mode"], ("speech", "thought", "narration", "system", "sfx"))
            self.assertLessEqual(len(r["conf"]), 8)


class Plan(unittest.TestCase):
    def test_plan_chapter(self):
        self.assertEqual(I.plan_chapter(0, 0, False)[0], "insert")
        self.assertEqual(I.plan_chapter(0, 0, True)[0], "insert")
        self.assertEqual(I.plan_chapter(10, 0, False)[0], "skip")
        self.assertEqual(I.plan_chapter(10, 0, True)[0], "replace")
        self.assertEqual(I.plan_chapter(10, 3, True)[0], "skip")            # đã xác nhận: không bao giờ ghi đè
        self.assertEqual(I.plan_chapter(10, 3, False)[0], "skip")
        self.assertIn("xác nhận", I.plan_chapter(10, 3, True)[1])


class FakeCursor:
    def __init__(self, existing=None):
        self.existing = existing or {}                                        # {chương: (số đoạn, số đoạn đã xác nhận)}
        self.calls, self._next = [], None

    def execute(self, sql, params=()):
        self.calls.append(("execute", " ".join(sql.split()), tuple(params)))
        s = " ".join(sql.split())
        if s.startswith("SELECT COUNT(*)"):
            self._next = self.existing.get(params[1], (0, 0))
        elif s.startswith("SELECT ChapterId FROM dbo.Chapters"):
            self._next = (1000 + params[1],)
        else:
            self._next = None

    def executemany(self, sql, seq):
        self.calls.append(("executemany", " ".join(sql.split()), [tuple(x) for x in seq]))

    def fetchone(self):
        return self._next

    def kinds(self):
        return [(k, s.split("(")[0].strip()[:40]) for k, s, _ in self.calls if not s.startswith("SELECT")]


class FakeConn:
    def __init__(self, cur):
        self._cur, self.committed, self.rolled_back, self.closed = cur, False, False, False

    def cursor(self):
        return self._cur

    def commit(self):
        self.committed = True

    def rollback(self):
        self.rolled_back = True

    def close(self):
        self.closed = True


NOW = datetime(2026, 1, 2, 3, 4, 5)


class Ingest(Files):
    def rows_by_chapter(self, chapters=(11, 12)):
        res, _ = I.align_chapters(self.src, self.tgt, list(chapters))
        return {ch: I.to_db_rows(r["rows"], KNOWN) for ch, r in res.items()}

    def test_new_chapters_are_inserted_with_unlabeled_columns(self):
        cur = FakeCursor()
        out = I.ingest(cur, 7, self.rows_by_chapter(), now=NOW)
        self.assertEqual([(c, a, n) for c, a, n, _ in out], [(11, "insert", 5), (12, "insert", 2)])
        inserts = [c for c in cur.calls if c[0] == "executemany"]
        self.assertEqual(len(inserts), 2)
        sql, params = inserts[0][1], inserts[0][2]
        self.assertIn("IsConfirmed", sql)
        self.assertIn("VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)", sql)       # IsConfirmed = 0, không có SpeakerId/ListenerId
        self.assertNotIn("SpeakerId", sql)
        book_id, chapter_id, chapter, para, src, tgt, src_hash, mode, brk, conf, flags = params[0]
        self.assertEqual((book_id, chapter_id, chapter, para, mode, conf), (7, 1011, 11, 1, "speech", "high"))
        self.assertEqual(len(src_hash), 64)
        self.assertEqual(src_hash, I.sha(src))
        self.assertEqual([p[3] for p in params], [1, 2, 3, 4, 5])             # ParaIndex 1-based, đúng thứ tự

    def test_chapter_status_is_set_so_stage3_does_not_pick_it_up(self):
        cur = FakeCursor()
        I.ingest(cur, 7, self.rows_by_chapter((11,)), status="reviewed", now=NOW)
        upd = [c for c in cur.calls if c[1].startswith("UPDATE dbo.Chapters")]
        self.assertEqual(len(upd), 1)
        self.assertEqual(upd[0][2], ("reviewed", NOW, NOW, 1011))

    def test_existing_chapter_is_skipped_untouched(self):
        cur = FakeCursor(existing={11: (5, 0)})
        out = I.ingest(cur, 7, self.rows_by_chapter((11,)), now=NOW)
        self.assertEqual(out[0][:3], (11, "skip", 0))
        self.assertEqual(cur.kinds(), [])                                    # không DELETE/INSERT/UPDATE gì cả

    def test_confirmed_chapter_is_never_overwritten_even_with_replace(self):
        cur = FakeCursor(existing={11: (5, 2)})
        out = I.ingest(cur, 7, self.rows_by_chapter((11,)), replace=True, now=NOW)
        self.assertEqual(out[0][:3], (11, "skip", 0))
        self.assertEqual(cur.kinds(), [])

    def test_replace_unlabeled_deletes_then_inserts(self):
        cur = FakeCursor(existing={11: (5, 0)})
        out = I.ingest(cur, 7, self.rows_by_chapter((11,)), replace=True, now=NOW)
        self.assertEqual(out[0][:3], (11, "replace", 5))
        kinds = [k for k, s in cur.kinds()]
        self.assertEqual(kinds, ["execute", "executemany", "execute"])        # DELETE, INSERT, UPDATE status
        self.assertTrue(cur.calls[-3][1].startswith("DELETE FROM dbo.ChapterParagraphs"))
        self.assertEqual(cur.calls[-3][2], (7, 11))

    def test_mixed_batch_only_touches_allowed_chapters(self):
        cur = FakeCursor(existing={11: (5, 5)})                               # 11 đã có nhãn, 12 mới
        out = I.ingest(cur, 7, self.rows_by_chapter((11, 12)), now=NOW)
        self.assertEqual([(c, a) for c, a, _, _ in out], [(11, "skip"), (12, "insert")])
        inserted = {p[2] for c in cur.calls if c[0] == "executemany" for p in c[2]}
        self.assertEqual(inserted, {12})


class Cli(Files):
    def run_main(self, *extra, expect_exit=None):
        argv = ["--en", self.en, "--vi", self.vi, *extra]
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            if expect_exit is not None:
                with self.assertRaises(SystemExit) as cm:
                    I.main(argv)
                self.assertEqual(cm.exception.code, expect_exit)
                return out.getvalue(), err.getvalue()
            code = I.main(argv)
        return code, out.getvalue()

    def test_chapters_option_is_required(self):
        self.run_main(expect_exit=2)

    def test_invalid_chapters_value_is_an_error(self):
        with self.assertRaises(ValueError):
            self.run_main("--chapters", "abc", "--no-db")

    def test_no_db_prints_table_and_writes_csv(self):
        csv_path = os.path.join(self._tmp.name, "report.csv")
        code, out = self.run_main("--chapters", "11-14", "--no-db", "--csv", csv_path)
        self.assertEqual(code, 0)
        self.assertIn("Nhận 2/3 chương", out)
        self.assertIn("LOẠI", out)
        self.assertIn("[--no-db]", out)
        with open(csv_path, encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual([r["chapter"] for r in rows], ["11", "12", "14"])
        self.assertEqual([r["accepted"] for r in rows], ["True", "True", "False"])

    def run_with_fake_db(self, *extra, existing=None):
        cur = FakeCursor(existing)
        conn = FakeConn(cur)
        fake_module = mock.Mock(get_conn=lambda: conn)
        with mock.patch.dict(sys.modules, {"step2_check_db": fake_module}), \
                mock.patch.object(I, "get_book_id", return_value=7), \
                mock.patch.object(AC, "_load_known_chars", lambda *a, **k: None), \
                mock.patch.object(AC, "KNOWN_CHARS", list(KNOWN)):
            code, out = self.run_main("--chapters", "11-12", *extra)
        return code, out, conn, cur

    def test_default_is_dry_run_and_rolls_back(self):
        code, out, conn, cur = self.run_with_fake_db()
        self.assertEqual(code, 0)
        self.assertTrue(conn.rolled_back)
        self.assertFalse(conn.committed)
        self.assertTrue(conn.closed)
        self.assertIn("CHẠY THỬ", out)
        self.assertTrue(any(c[0] == "executemany" for c in cur.calls))        # vẫn thực hiện đủ trong transaction

    def test_apply_commits(self):
        code, out, conn, cur = self.run_with_fake_db("--apply")
        self.assertTrue(conn.committed)
        self.assertFalse(conn.rolled_back)
        self.assertIn("Đã lưu vào DB", out)

    def test_apply_with_existing_confirmed_chapter_still_protects_it(self):
        code, out, conn, cur = self.run_with_fake_db("--apply", "--replace-unlabeled", existing={11: (5, 5)})
        self.assertIn("chương 11: skip", out)
        self.assertIn("chương 12: insert", out)
        deletes = [c for c in cur.calls if c[1].startswith("DELETE")]
        self.assertEqual(deletes, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
