"""Test cho s3_ingest và s3_db bằng con trỏ DB giả (không cần SQL Server). Chạy trong src/STAGE3_TRANSLATE/tests_s3:  python test_s3_ingest.py"""
import _paths  # noqa: F401  (phải đứng TRƯỚC các import s3_*)
import os
import tempfile
import unittest

import s3_db as DB
import s3_ingest as I

import step3_import_db as S3
import step13_ingest as S13

CH91 = ['Text "Have a drink," the man said.', "Anubis looked around.", "* * *", "Arona crossed her arms.", "Sensei laughed.",
        "玉 (tama): jade", "藻 (mo): seaweed", "Tamamo no Mae is a fox demon in the old legend.", "P/s: Mary Sue? Black Souls was mentioned?"]


def paras(lines):
    """[(text, scene_break_before)] như AC.split_chapters: dòng '* * *' không thành đoạn mà bật cờ ngắt cảnh cho đoạn kế."""
    out, brk = [], False
    for t in lines:
        if t == "* * *":
            brk = True
            continue
        out.append((t, brk))
        brk = False
    return out


class Clean(unittest.TestCase):
    def test_stray_prefix_removed_notes_block_dropped_and_renumbered(self):
        rows, dropped = I.clean_chapter(91, paras(CH91))
        self.assertEqual([r["source_en"] for r in rows], ['"Have a drink," the man said.', "Anubis looked around.", "Arona crossed her arms.", "Sensei laughed."])
        self.assertEqual([r["para"] for r in rows], [1, 2, 3, 4])
        self.assertEqual([d[0] for d in dropped], [5, 6, 7, 8])                # số đoạn GỐC (sau khi bỏ '* * *')
        self.assertTrue(all(d[1] == "trailing_note" for d in dropped))
        self.assertEqual(rows[0]["flags"], ["stray_prefix_removed"])

    def test_scene_break_flags_survive(self):
        rows, _ = I.clean_chapter(91, paras(CH91))
        self.assertEqual([r["scene_break"] for r in rows], [False, False, True, False])

    def test_keep_notes(self):
        rows, dropped = I.clean_chapter(91, paras(CH91), keep_notes=True)
        self.assertEqual(len(rows), 8)
        self.assertEqual(dropped, [])

    def test_note_in_the_middle_is_kept_but_flagged(self):
        rows, dropped = I.clean_chapter(1, paras(["Arona smiled.", "P/s: something odd", "Sensei nodded at her.", "Plana waved at them."]))
        self.assertEqual(dropped, [])
        self.assertIn("note_like", rows[1]["flags"])

    def test_clean_chapter_without_problems_is_unchanged(self):
        src = ["Arona smiled.", '"Hello," Sensei said.']
        rows, dropped = I.clean_chapter(1, paras(src))
        self.assertEqual(([r["source_en"] for r in rows], dropped), (src, []))
        self.assertEqual(rows[0]["flags"], [])


class Load(unittest.TestCase):
    def write(self, text):
        d = tempfile.mkdtemp()
        p = os.path.join(d, "en.txt")
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
        return p

    def test_file_with_headings(self):
        p = self.write("Chapter 101: First\n\nArona smiled.\n\n***\n\nSensei nodded.\n\nChapter 102: Second\n\nPlana waved.\n")
        ch = I.load_source(p)
        self.assertEqual(sorted(ch), [101, 102])
        self.assertEqual(ch[101]["paras"], [("Arona smiled.", False), ("Sensei nodded.", True)])

    def test_headless_file_with_as_chapter(self):
        ch = I.load_source(self.write("Arona smiled.\n\nSensei nodded.\n"), as_chapter=105)
        self.assertEqual(list(ch), [105])
        self.assertEqual(len(ch[105]["paras"]), 2)

    def test_headless_file_without_as_chapter_is_an_error(self):
        with self.assertRaises(ValueError):
            I.load_source(self.write("Arona smiled.\n\nSensei nodded.\n"))

    def test_prepare_reports_missing_chapter(self):
        res, notes = I.prepare({101: dict(title="x", paras=paras(["Arona smiled."]))}, [101, 102])
        self.assertEqual(list(res), [101])
        self.assertTrue(any("102" in n for n in notes))


class FakeCursor:
    def __init__(self):
        self.executed, self.many = [], []

    def execute(self, sql, params=()):
        self.executed.append((sql, params))

    def executemany(self, sql, rows):
        self.many.append((sql, list(rows)))


class Ingest(unittest.TestCase):
    def setUp(self):
        self._orig = (S13.existing_state, S3.get_or_create_chapter)
        S13.existing_state = lambda cur, book, ch: self.state.get(ch, (0, 0))
        S3.get_or_create_chapter = lambda cur, book, ch, cache: 1000 + ch
        self.state = {}
        rows, _ = I.clean_chapter(101, paras(CH91))
        self.db_rows = {101: S13.to_db_rows(rows, ["Anubis", "Arona", "Sensei"])}

    def tearDown(self):
        S13.existing_state, S3.get_or_create_chapter = self._orig

    def test_rows_written_with_null_target_unconfirmed_and_new_status(self):
        cur = FakeCursor()
        out = I.ingest_en(cur, 7, self.db_rows)
        self.assertEqual(out, [(101, "insert", 4, "")])
        sql, rows = cur.many[0]
        self.assertIn("INSERT INTO dbo.ChapterParagraphs", sql)
        b, ch_id, ch, para, src, tgt, h, mode, brk, conf, flags = rows[0]
        self.assertEqual((b, ch_id, ch, para, tgt, conf), (7, 1101, 101, 1, None, None))
        self.assertEqual(h, S3.sha(src))
        self.assertEqual(flags, "stray_prefix_removed")
        self.assertEqual([r[8] for r in rows], [0, 0, 1, 0])               # SceneBreak
        upd = cur.executed[-1]
        self.assertIn("UPDATE dbo.Chapters SET ChapterStatus", upd[0])
        self.assertNotIn("TranslatedAt", upd[0])
        self.assertEqual(upd[1][0], "new")

    def test_align_conf_value_is_passed_through(self):
        cur = FakeCursor()
        I.ingest_en(cur, 7, self.db_rows, align_conf="none")
        self.assertTrue(all(r[9] == "none" for r in cur.many[0][1]))

    def test_existing_chapter_is_skipped_and_confirmed_one_is_never_replaced(self):
        cur = FakeCursor()
        self.state[101] = (10, 0)
        self.assertEqual(I.ingest_en(cur, 7, self.db_rows)[0][1], "skip")
        self.assertEqual(cur.many, [])
        self.state[101] = (10, 3)
        self.assertEqual(I.ingest_en(cur, 7, self.db_rows, replace=True)[0][1], "skip")
        self.assertEqual(cur.many, [])

    def test_replace_unlabeled_deletes_first(self):
        cur = FakeCursor()
        self.state[101] = (10, 0)
        self.assertEqual(I.ingest_en(cur, 7, self.db_rows, replace=True)[0][1], "replace")
        self.assertIn("DELETE FROM dbo.ChapterParagraphs", cur.executed[0][0])


class Titles(unittest.TestCase):
    class Cur(FakeCursor):
        def __init__(self, titles):
            super().__init__()
            self.titles = titles                                              # {chương: (ChapterId, Title)}

        def execute(self, sql, params=()):
            super().execute(sql, params)
            self.last = (sql, params)

        def fetchone(self):
            sql, params = self.last
            return self.titles.get(params[1]) if sql.startswith("SELECT ChapterId, Title") else None

    def test_title_is_read_from_the_heading_line(self):
        d = tempfile.mkdtemp()
        p = os.path.join(d, "en.txt")
        with open(p, "w", encoding="utf-8") as f:
            f.write("Chapter 101: A Travel Guide Between Kivotos\n\nArona smiled.\n\nChapter 102:\n\nPlana waved.\n")
        ch = I.load_source(p)
        self.assertEqual((ch[101]["title"], ch[102]["title"]), ("A Travel Guide Between Kivotos", ""))
        res, _ = I.prepare(ch, [101, 102])
        self.assertEqual((res[101]["title"], res[102]["title"]), ("A Travel Guide Between Kivotos", ""))

    def test_placeholder_title_is_replaced_but_a_real_one_is_kept(self):
        cur = self.Cur({101: (11, "Chapter 101"), 102: (12, "Tiêu đề thật"), 103: (13, None), 104: (14, "")})
        out = I.update_titles(cur, 7, {101: "A Guide", 102: "Other", 103: "Third", 104: "Fourth", 105: "Fifth", 106: ""})
        self.assertEqual([(c, a) for c, a, _ in out], [(101, "update"), (102, "keep"), (103, "update"), (104, "update"), (105, "skip"), (106, "skip")])
        updates = [p for s, p in cur.executed if s.startswith("UPDATE dbo.Chapters SET Title")]
        self.assertEqual(updates, [("A Guide", 11), ("Third", 13), ("Fourth", 14)])

    def test_title_written_on_ingest_only_over_the_placeholder(self):
        S13_existing, S3_get = S13.existing_state, S3.get_or_create_chapter
        S13.existing_state = lambda cur, book, ch: (0, 0)
        S3.get_or_create_chapter = lambda cur, book, ch, cache: 1000 + ch
        try:
            rows, _ = I.clean_chapter(101, paras(CH91))
            cur = FakeCursor()
            I.ingest_en(cur, 7, {101: S13.to_db_rows(rows, ["Arona"])}, titles={101: "A Travel Guide"})
            (sql, params), = [(s, p) for s, p in cur.executed if s.startswith("UPDATE dbo.Chapters SET Title")]
            self.assertIn("Title IS NULL OR Title = ?", sql)                  # không đè tiêu đề thật
            self.assertEqual(params, ("A Travel Guide", 1101, "Chapter 101"))
            cur = FakeCursor()
            I.ingest_en(cur, 7, {101: S13.to_db_rows(rows, ["Arona"])})
            self.assertEqual([s for s, _ in cur.executed if "SET Title" in s], [])
        finally:
            S13.existing_state, S3.get_or_create_chapter = S13_existing, S3_get


class Schema(unittest.TestCase):
    def col(self, name, nullable=True, default=False, identity=False, computed=False):
        return dict(name=name, nullable=nullable, has_default=default, identity=identity, computed=computed)

    def test_ok_when_everything_provided(self):
        cols = [self.col("Id", False, identity=True), self.col("A", False), self.col("B"), self.col("Pos", computed=True)]
        by = DB.check_insert(cols, "T", ["A", "B"])
        self.assertTrue(by["b"]["nullable"])

    def test_missing_required_column_is_reported(self):
        with self.assertRaisesRegex(DB.SchemaError, "T.C.*NOT NULL"):
            DB.check_insert([self.col("A", False), self.col("C", False)], "T", ["A"])

    def test_default_makes_column_optional(self):
        DB.check_insert([self.col("A", False), self.col("C", False, default=True)], "T", ["A"])

    def test_unknown_and_generated_columns_are_reported(self):
        with self.assertRaisesRegex(DB.SchemaError, "không có cột Z"):
            DB.check_insert([self.col("A")], "T", ["A", "Z"])
        with self.assertRaisesRegex(DB.SchemaError, "identity"):
            DB.check_insert([self.col("Id", False, identity=True)], "T", ["Id"])

    def test_columns_of_parses_rows_and_reports_missing_table(self):
        class Cur:
            def __init__(self, rows):
                self.rows = rows

            def execute(self, sql, params):
                self.params = params

            def fetchall(self):
                return self.rows
        got = DB.columns_of(Cur([("A", "NO", None, 0, 0), ("B", "YES", "((0))", 1, 0)]), "T")
        self.assertEqual([(c["name"], c["nullable"], c["has_default"], c["identity"]) for c in got], [("A", False, False, False), ("B", True, True, True)])
        with self.assertRaises(DB.SchemaError):
            DB.columns_of(Cur([]), "Nope")


if __name__ == "__main__":
    unittest.main()
