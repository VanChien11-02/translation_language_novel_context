import copy
import hashlib
import json
import os
import re
import sys
import unittest
import uuid
from pathlib import Path

import pyodbc

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src" / "STAGE3_TRANSLATE"))
from review_text import _digest
from s3_import import PROVENANCE_MARKER


class ReviewStoreTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        conn = os.environ.get("STAGE4_TEST_CONN")
        if not conn:
            raise unittest.SkipTest("SQL integration requires STAGE4_TEST_CONN")
        cls.db = pyodbc.connect(conn, autocommit=False)
        cls.addClassCleanup(cls.db.close)
        cur = cls.db.cursor()
        if cur.execute("SELECT DB_NAME()").fetchval() != "ContextTranslate_Stage4_Test":
            raise RuntimeError("Expected ContextTranslate_Stage4_Test")
        import review_store
        cls.store = review_store
        sql = (ROOT / "sql" / "stage4_review.sql").read_text(encoding="utf-8-sig")
        for _ in range(2):
            for batch in re.split(r"(?im)^GO\s*$", sql):
                if batch.strip():
                    cur.execute(batch)
        cls.db.commit()

    def setUp(self):
        self.addCleanup(self.db.rollback)
        self.c = c = self.db.cursor()
        self.assertEqual(c.execute("SELECT DB_NAME()").fetchval(), "ContextTranslate_Stage4_Test")
        book = c.execute("INSERT dbo.Books(BookKey,Title) OUTPUT inserted.BookId VALUES (?, 'test')", str(uuid.uuid4())).fetchval()
        self.book = book
        self.chapter = c.execute("INSERT dbo.Chapters(BookId,ChapterNumber) OUTPUT inserted.ChapterId VALUES (?,101)", book).fetchval()
        model = c.execute("INSERT dbo.ModelVersions(BaseModel,TemplateVersion) OUTPUT inserted.ModelVersionId VALUES ('test','v1')").fetchval()
        self.paras = [[56, "first"], [57, "second"]]
        self.base = dict(chapter=101, run_id="A", fingerprint="f"*64, paragraphs=self.paras, sha256=_digest(self.paras),
                         metadata=dict(pending_sha256="b"*64, prompt_settings=dict(scope="chapter",use_prev=False,use_examples=True)))
        note = dict(run_id="A",run_fingerprint="f"*64,pending_sha256="b"*64,model_version_id=model)
        job = c.execute("INSERT dbo.TranslationJobs(BookId,ChapterId,ModelVersionId,TemplateVersion,JobStatus,Notes) "
                        "OUTPUT inserted.JobId VALUES (?,?,?,'v1','imported',?)", book,self.chapter,model,
                        PROVENANCE_MARKER+json.dumps(note)).fetchval()
        for i, text in self.paras:
            pid = c.execute("INSERT dbo.ChapterParagraphs(BookId,ChapterId,ChapterNumber,ParaIndex,SourceEN,SourceHash,Mode) "
                            "OUTPUT inserted.ParagraphId VALUES (?,?,101,?,?,?,'narration')",
                            book,self.chapter,i,text,hashlib.sha256(text.encode()).hexdigest()).fetchval()
        self.legacy = c.execute("INSERT dbo.TranslationCorrections(ParagraphId,DraftVI,CorrectedVI) "
                                "OUTPUT inserted.CorrectionId VALUES (?,'old','excel')",pid).fetchval()
        c.execute("INSERT dbo.TranslationChunks(ChapterId,ChunkIndex,SourceEN,TargetVI,SourceHash,ContextHash,"
                  "LastJobId,ParaStart,ParaEnd,ModelVersionId) VALUES (?,0,?,?,?,?,?,56,58,?)",
                  self.chapter,"first\nsecond","[P56] first\n[P57] second",
                  hashlib.sha256(b"first\nsecond").hexdigest(),"d"*64,job,model)
        self.changes = {i: dict(text=text,flagged=False,error_type=None) for i,text in self.paras}
        self.progress = dict(status="in_progress", read_upto=57)

    def save(self, revision):
        return self.store.persist_review(self.c,self.chapter,self.base,revision,self.changes,self.progress)

    def load(self):
        return self.store.load_review(self.c,self.chapter)

    def test_migration_matches_full_schema_and_keys(self):
        ddl = (ROOT / "sql" / "stage4_review.sql").read_text(encoding="utf-8-sig").strip()
        self.assertIn(ddl, (ROOT / "sql" / "ContextTranslate_full.sql").read_text(encoding="utf-8-sig"))
        for table, columns, key in [
            ("ChapterReviewProgress", "ChapterId RunId RunFingerprint BaselineHash ReadUpto ReviewStatus Revision SavedAt PromptSettings", "ChapterId"),
            ("ChapterReviewParagraphs", "ChapterId RunFingerprint RunId BaselineHash ParagraphId ModelVersionId CorrectionId Flagged", "ChapterId RunFingerprint RunId BaselineHash ParagraphId"),
        ]:
            actual = self.c.execute("SELECT name FROM sys.columns WHERE object_id=OBJECT_ID(?) ORDER BY column_id", "dbo."+table)
            self.assertEqual([r[0] for r in actual], columns.split())
            actual = self.c.execute("""SELECT COL_NAME(i.object_id,k.column_id) FROM sys.indexes i
                JOIN sys.index_columns k ON i.object_id=k.object_id AND i.index_id=k.index_id
                WHERE i.object_id=OBJECT_ID(?) AND i.is_primary_key=1 ORDER BY k.key_ordinal""","dbo."+table)
            self.assertEqual([r[0] for r in actual], key.split())

    def test_save_revise_stale_revert(self):
        self.assertIsNone(self.load())
        self.changes[57].update(text="edit",error_type="meaning")
        self.assertEqual(self.save(0),1)
        first = self.load()
        cid = first["paragraphs"][57]["correction_id"]
        self.assertEqual(first["prompt_settings"],self.base["metadata"]["prompt_settings"])
        self.changes[57]["text"] = "stale"
        with self.assertRaises(ValueError):
            self.save(0)
        self.assertEqual(self.load(),first)
        self.changes[57]["text"] = "revised"
        self.assertEqual(self.save(1),2)
        self.assertEqual(self.load()["paragraphs"][57]["correction_id"],cid)
        self.assertEqual(tuple(self.c.execute("SELECT DraftVI,CorrectedVI FROM dbo.TranslationCorrections WHERE CorrectionId=?",cid).fetchone()),("second","revised"))
        self.changes[57].update(text="second",error_type=None)
        self.save(2)
        self.assertIsNone(self.load()["paragraphs"][57]["correction_id"])
        self.assertEqual(self.c.execute("SELECT CorrectedVI FROM dbo.TranslationCorrections WHERE CorrectionId=?",self.legacy).fetchval(),"excel")
        self.assertEqual(self.c.execute("SELECT TargetVI FROM dbo.TranslationChunks WHERE ChapterId=?",self.chapter).fetchval(),"[P56] first\n[P57] second")
        self.assertEqual([tuple(r) for r in self.c.execute("SELECT IsConfirmed,TargetVI FROM dbo.ChapterParagraphs WHERE ChapterId=?",self.chapter)],[(False,None)]*2)

    def test_finalized_export_compares_actual_text(self):
        from step10_unlabeled import config_to_dict
        settings = self.base["metadata"]["prompt_settings"]
        cfg = dict(config_to_dict(), max_lines=3, hero_first=False)
        for invalid in (None, {}, dict(cfg, max_lines=-1), dict(cfg, hero_first=1), dict(cfg, extra=True)):
            settings["pronoun_config"] = invalid
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, "pronoun_config"):
                self.store.register_review(self.c, self.chapter, self.base)
        settings["pronoun_config"] = cfg
        self.store.register_review(self.c, self.chapter, self.base)
        self.store.register_review(self.c, self.chapter, self.base)
        opened = self.load()
        self.assertEqual(opened["prompt_settings"], settings)
        self.assertEqual((opened["revision"], opened["read_upto"], opened["paragraphs"]), (0, None, {}))
        self.assertEqual([tuple(r) for r in self.store.managed_chapters(self.c, self.book)],
                         [(101, self.chapter, "in_progress")])
        self.changes[56]["error_type"] = "meaning"
        self.changes[57].update(text="edit", error_type="meaning")
        self.save(0)
        self.assertEqual(self.store.load_reviewed_chapters(self.c, self.book), {})
        self.assertEqual([tuple(r) for r in self.store.managed_chapters(self.c, self.book)],
                         [(101, self.chapter, "in_progress")])
        self.progress["status"] = "done"
        self.save(1)
        result = self.store.load_reviewed_chapters(self.c, self.book)[101]
        self.assertEqual(result["paragraphs"], {
            56: dict(text="first", status="accepted", error_type="meaning"),
            57: dict(text="edit", status="edited", error_type="meaning")})
        self.assertEqual(result["prompt_settings"], self.base["metadata"]["prompt_settings"])

    def test_failure_after_correction_rolls_back_save_only(self):
        self.save(0)
        before = self.load()
        self.c.execute("CREATE TRIGGER dbo.Stage4ForcedFailure ON dbo.ChapterReviewParagraphs AFTER UPDATE AS "
                       "BEGIN SET XACT_ABORT OFF; IF EXISTS(SELECT 1 FROM inserted i JOIN dbo.TranslationCorrections c ON c.CorrectionId=i.CorrectionId WHERE c.CorrectedVI='fail second') "
                       "RAISERROR('forced second paragraph',16,1); END")
        self.changes[56]["text"] = "first edit"
        self.changes[57]["text"] = "fail second"
        with self.assertRaisesRegex(pyodbc.Error, "forced second paragraph"):
            self.save(1)
        self.assertEqual(self.load(),before)
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM dbo.TranslationCorrections WHERE CorrectedVI='first edit'").fetchval(),0)

    def test_load_rejects_reimport(self):
        self.save(0)
        for sql in [
            "UPDATE dbo.TranslationChunks SET TargetVI='[P56] new'+CHAR(10)+'[P57] second' WHERE ChapterId=?",
            "UPDATE dbo.TranslationChunks SET TargetVI='[P58] first'+CHAR(10)+'[P59] second',ParaStart=58,ParaEnd=60 WHERE ChapterId=?",
            """UPDATE dbo.TranslationJobs SET Notes=REPLACE(Notes,'"run_id": "A"','"run_id": "B"') WHERE ChapterId=?""",
        ]:
            with self.subTest(sql=sql):
                self.c.execute("SAVE TRANSACTION before_reimport")
                self.c.execute(sql,self.chapter)
                try:
                    with self.assertRaises(ValueError):
                        self.load()
                finally:
                    self.c.execute("ROLLBACK TRANSACTION before_reimport")

    def test_prompt_settings_immutable_after_first_save(self):
        self.save(0)
        before = self.load()
        self.base["metadata"]["prompt_settings"]["use_prev"] = True
        with self.assertRaises(ValueError):
            self.save(1)
        self.assertEqual(self.load(),before)

    def test_only_reopen_can_supplement_missing_pronoun_config(self):
        from step10_unlabeled import config_to_dict
        self.changes[57]["text"] = "edited"
        self.save(0)
        before = self.load()
        settings = self.base["metadata"]["prompt_settings"]
        settings["pronoun_config"] = dict(config_to_dict(), hero_first=False)
        with self.assertRaises(ValueError):
            self.save(1)
        self.store.register_review(self.c, self.chapter, self.base)
        expected = dict(before, prompt_settings=copy.deepcopy(settings))
        self.assertEqual(self.load(), expected)
        settings["pronoun_config"]["hero_first"] = True
        with self.assertRaises(ValueError):
            self.store.register_review(self.c, self.chapter, self.base)
        self.assertEqual(self.load(), expected)

    def test_reopen_restores_unknown_settings_on_finalized_review(self):
        self.base["metadata"]["prompt_settings"] = None
        self.store.register_review(self.c, self.chapter, self.base)
        self.changes[57]["text"] = "edited"
        self.progress["status"] = "done"
        self.save(0)
        before = self.load()
        self.assertIsNone(self.store.load_reviewed_chapters(self.c, self.book)[101]["prompt_settings"])
        settings = dict(scope="chapter", use_prev=False, use_examples=False)
        self.base["metadata"]["prompt_settings"] = settings
        self.store.register_review(self.c, self.chapter, self.base)
        self.assertEqual(self.load(), dict(before, prompt_settings=settings))

    def test_wrong_run_or_changed_source_or_incomplete_baseline(self):
        for key,value in [("run_id","B"),("fingerprint","a"*64),("paragraphs",self.paras[1:]),("paragraphs",[[56,"other"],self.paras[1]])]:
            other = copy.deepcopy(self.base)
            other[key] = value
            other["sha256"] = _digest(other["paragraphs"])
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.store.verify_baseline(self.c,self.chapter,other)
        self.c.execute("UPDATE dbo.ChapterParagraphs SET SourceEN='changed' WHERE ChapterId=? AND ParaIndex=57",self.chapter)
        with self.assertRaises(ValueError):
            self.save(0)
        self.assertIsNone(self.load())
