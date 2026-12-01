"""S3-03 trên SQL Server. Chỉ ghi khi S3_TEST_DB_CONN trỏ tới DB *_test."""
import _paths  # noqa: F401
import os
import unittest
from uuid import uuid4
from unittest.mock import Mock, patch

import s3_common as C
import s3_db as DB
import s3_import as I
from test_s3_import import fixtures


def require_test_database(conn):
    cursor = conn.cursor()
    cursor.execute("SELECT DB_NAME()")
    row = cursor.fetchone()
    if not row or not isinstance(row[0], str) or not row[0].endswith("_test"):
        raise RuntimeError("SQL integration requires a database ending in _test")


class DatabaseGuard(unittest.TestCase):
    def test_rejects_non_test_database_before_any_write(self):
        conn = Mock()
        cursor = conn.cursor.return_value
        cursor.fetchone.return_value = ("ContextTranslate",)
        with self.assertRaisesRegex(RuntimeError, "_test"):
            require_test_database(conn)
        cursor.execute.assert_called_once_with("SELECT DB_NAME()")
        conn.commit.assert_not_called()


class ImportSQL(unittest.TestCase):
    def setUp(self):
        self.connection = os.environ.get("S3_TEST_DB_CONN")
        if not self.connection:
            self.skipTest("S3_TEST_DB_CONN chưa được đặt")
        self.conn = self.connect()
        self.addCleanup(self.conn.close)
        self.addCleanup(self.conn.rollback)
        self.cur = self.conn.cursor()

    def connect(self):
        import pyodbc
        conn = pyodbc.connect(self.connection)
        try:
            require_test_database(conn)
        except Exception:
            conn.close()
            raise
        return conn

    def seed(self, cur, book_key):
        pending, rows, sources, recs = fixtures()
        cur.execute("INSERT INTO dbo.Books (BookKey, Title) OUTPUT INSERTED.BookId VALUES (?, ?)", (book_key, "Stage 3 test"))
        book = cur.fetchone()[0]
        cur.execute("INSERT INTO dbo.Chapters (BookId, ChapterNumber) OUTPUT INSERTED.ChapterId VALUES (?, 2)", (book,))
        chapter = cur.fetchone()[0]
        cur.execute("INSERT INTO dbo.ModelVersions (BaseModel, TemplateVersion, IsActive) "
                    "OUTPUT INSERTED.ModelVersionId VALUES (?, ?, 0)", ("stage3-sql-test", recs[0]["template_version"]))
        model = cur.fetchone()[0]
        for para, source in sources[2].items():
            cur.execute("INSERT INTO dbo.ChapterParagraphs (BookId, ChapterId, ChapterNumber, ParaIndex, SourceEN, SourceHash, Mode) "
                        "VALUES (?, ?, 2, ?, ?, ?, 'narration')", (book, chapter, para, source, C.sha256_text(source)))
        return book, chapter, model, pending, rows

    def plan(self, cur, book, model, pending, rows, run, replace=False):
        ids, statuses, sources, existing = I.load_db_state(cur, book, [2], lock_for_apply=True)
        self.assertEqual(I.layout_conflicts(pending, existing), [])
        result = {cid: dict(row, run_id=run, model_version_id=model) for cid, row in rows.items()}
        plan, skipped = I.plan_import(pending, result, sources, existing, replace=replace,
                                      expected_fp="fp-test", expected_run_id=run, model_version_id=model)
        return ids, statuses, plan, skipped

    def write(self, cur, book, model, pending, state, run, digest="a" * 64):
        ids, statuses, plan, skipped = state
        files = {2: dict(pending="pending_chunks_ch2.jsonl", pending_sha256=digest)}
        provenance = dict(identity_source="manifest", run_id=run, run_fingerprint="fp-test", model_version_id=model)
        return I.write_all(cur, book, ids, statuses, plan, pending, skipped, files, model, provenance=provenance)

    def count(self, table, book):
        queries = {
            "jobs": "SELECT COUNT(*) FROM dbo.TranslationJobs WHERE BookId = ?",
            "snapshots": "SELECT COUNT(*) FROM dbo.TranslationContextSnapshots WHERE BookId = ?",
            "chunks": "SELECT COUNT(*) FROM dbo.TranslationChunks c JOIN dbo.Chapters ch ON c.ChapterId = ch.ChapterId WHERE ch.BookId = ?",
        }
        self.cur.execute(queries[table], (book,))
        return self.cur.fetchone()[0]

    def test_schema_has_stage3_reference_keys(self):
        self.cur.execute("SELECT name FROM sys.foreign_keys WHERE name IN ('FK_Corr_Chunk','FK_TE_Chunk')")
        self.assertEqual({r[0] for r in self.cur.fetchall()}, {"FK_Corr_Chunk", "FK_TE_Chunk"})

    def test_real_schema_idempotency_digest_and_preserved_chunk_id(self):
        cur = self.cur
        book, chapter, mv, pending, rows = self.seed(cur, "s3-" + uuid4().hex)
        for digest, expected in (("a" * 64, 1), ("a" * 64, 1), ("b" * 64, 2)):
            state = self.plan(cur, book, mv, pending, rows, "first")
            result = self.write(cur, book, mv, pending, state, "first", digest)
            self.assertEqual(result[0][1], "imported")
            self.assertEqual(self.count("jobs", book), expected)
            self.assertEqual(self.count("chunks", book), 2)
            self.assertEqual(self.count("snapshots", book), 2)
        cur.execute("SELECT ChunkId FROM dbo.TranslationChunks WHERE ChapterId = ? ORDER BY ChunkIndex", (chapter,))
        ids = [row[0] for row in cur.fetchall()]
        state = self.plan(cur, book, mv, pending, rows, "second", replace=True)
        self.assertEqual({p["action"] for p in state[2]}, {"replace"})
        self.write(cur, book, mv, pending, state, "second")
        cur.execute("SELECT ChunkId FROM dbo.TranslationChunks WHERE ChapterId = ? ORDER BY ChunkIndex", (chapter,))
        self.assertEqual([row[0] for row in cur.fetchall()], ids)
        self.assertEqual(self.count("jobs", book), 3)
        self.assertEqual(self.count("snapshots", book), 2)

    def test_real_schema_reference_checks_and_late_reference(self):
        cur = self.cur
        book, chapter, mv, pending, rows = self.seed(cur, "s3-" + uuid4().hex)
        self.write(cur, book, mv, pending, self.plan(cur, book, mv, pending, rows, "first"), "first")
        cur.execute("SELECT ChunkId FROM dbo.TranslationChunks WHERE ChapterId = ? ORDER BY ChunkIndex", (chapter,))
        first, second = [row[0] for row in cur.fetchall()]
        old_plan = self.plan(cur, book, mv, pending, rows, "replace", replace=True)
        cur.execute("INSERT INTO dbo.TranslationCorrections (ChunkId, DraftVI, CorrectedVI) VALUES (?, 'draft', 'corrected')", (first,))
        cur.execute("INSERT INTO dbo.TranslationExamples (BookId, ExampleKey, SourceEN, TargetVI, SourceChunkId) "
                    "VALUES (?, ?, 'source', 'target', ?)", (book, "a" * 64, second))
        state = self.plan(cur, book, mv, pending, rows, "replace", replace=True)
        self.assertFalse(state[2])
        self.assertEqual({why for _, _, why in state[3]}, {"replace_blocked_correction", "replace_blocked_example"})
        with self.assertRaisesRegex(I.R.RunMismatch, str(first)):
            self.write(cur, book, mv, pending, old_plan, "replace")

    def test_real_sql_rollback_after_first_chunk(self):
        import step2_check_db
        conn = self.connect()
        key = "s3-rollback-" + uuid4().hex
        book, _, mv, pending, rows = self.seed(conn.cursor(), key)

        def work(cur):
            state = self.plan(cur, book, mv, pending, rows, "rollback")
            self.write(cur, book, mv, pending, (state[0], state[1], state[2][:1], state[3]), "rollback")
            cur.execute("SELECT COUNT(*) FROM dbo.TranslationChunks WHERE ChapterId = ?", (state[0][2],))
            self.assertEqual(cur.fetchone()[0], 1)
            raise RuntimeError("injected after first chunk")

        with patch.object(step2_check_db, "get_conn", return_value=conn), self.assertRaisesRegex(RuntimeError, "injected"):
            DB.run_transaction(work, True)
        self.cur.execute("SELECT COUNT(*) FROM dbo.Books WHERE BookKey = ?", (key,))
        self.assertEqual(self.cur.fetchone()[0], 0)
        self.assertEqual([self.count(table, book) for table in ("jobs", "chunks", "snapshots")], [0, 0, 0])


if __name__ == "__main__":
    unittest.main()
