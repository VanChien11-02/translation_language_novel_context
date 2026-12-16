"""Test cho s3_import bằng con trỏ DB giả (không cần SQL Server). Chạy trong src/STAGE3_TRANSLATE/tests_s3:  python test_s3_import.py"""
import _paths  # noqa: F401  (phải đứng TRƯỚC các import s3_*)
from contextlib import redirect_stdout
from io import StringIO
import json
import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import s3_common as C
import s3_db as DB
import s3_export_pending as E
import s3_import as I
import test_s3_export_pending as X


def fixtures():
    w = X.make_world()
    recs = E.build_pending_records(w, 2)
    pending = {r["chunk_id"]: r for r in recs}
    sources = {2: {p["para"]: p["source"] for p in w["paras"][2]}}
    rows = {}
    for r in recs:
        n = len(r["paras"])
        rows[r["chunk_id"]] = dict(chunk_id=r["chunk_id"], chapter=2, chunk_index=r["chunk_index"], para_start=r["para_start"], para_end=r["para_end"], para_ids=[p["id"] for p in r["paras"]],
                                   para_numbers=list(range(r["para_start"], r["para_end"])), source_sha=r["source_hash"], context_hash=r["context_hash"], run_id="test-run", run_fingerprint="fp-test", status="ok",
                                   template_version=r["template_version"], compat_mode="strict",
                                   reasons=[], hard=[], soft=[], output="\n".join(f"[P{i}] dịch {r['chunk_index']}.{i}" for i in range(1, n + 1)),
                                   tokens_in=100, tokens_out=50, calls=1, model="gemma-3-4b", adapter="adapter_1_90", model_version_id=7)
    return pending, rows, sources, recs


def existing_chunk(rec, **overrides):
    data = dict(chunk_id=11 + rec["chunk_index"], is_reviewed=False, para_start=rec["para_start"], para_end=rec["para_end"],
                source_hash=rec["source_hash"], context_hash=rec["context_hash"], model_version_id=7,
                run_id="test-run", run_fingerprint="fp-test")
    return dict(data, **overrides)


class Plan(unittest.TestCase):
    def setUp(self):
        self.pending, self.rows, self.sources, self.recs = fixtures()
        self.c0, self.c1 = (r["chunk_id"] for r in self.recs)

    def test_happy_path_format(self):
        plan, skipped = I.plan_import(self.pending, self.rows, self.sources, {})
        self.assertEqual((len(plan), skipped), (2, []))
        p = plan[0]
        self.assertEqual(p["action"], "insert")
        self.assertEqual(p["target_vi"], "[P1] dịch 0.1\n[P2] dịch 0.2\n[P3] dịch 0.3")
        self.assertEqual(p["source_en"], "\n".join(self.sources[2][n] for n in (1, 2, 3)))
        self.assertEqual(plan[1]["target_vi"], "[P4] dịch 1.1\n[P5] dịch 1.2")            # nhãn là số đoạn THẬT của chương
        self.assertEqual((p["model_name"], p["in_tokens"], p["out_tokens"]), ("gemma-3-4b:adapter_1_90", 100, 50))

    def test_skip_reasons(self):
        self.rows[self.c0]["status"] = "failed"
        del self.rows[self.c1]
        self.assertEqual({why for _, _, why in I.plan_import(self.pending, self.rows, self.sources, {})[1]}, {"failed", "not_translated"})

    def test_changed_source_is_refused(self):
        self.sources[2][2] = "Arona walked into a different room entirely."
        plan, skipped = I.plan_import(self.pending, self.rows, self.sources, {})
        self.assertEqual([(c, why) for _, c, why in skipped], [(self.c0, "source_changed")])
        self.assertEqual(len(plan), 1)

    def test_missing_paragraph_in_db_and_unknown_chapter(self):
        del self.sources[2][3]
        self.assertEqual(I.plan_import(self.pending, self.rows, self.sources, {})[1][0][2], "source_changed")
        self.assertEqual({w for _, _, w in I.plan_import(self.pending, self.rows, {}, {})[1]}, {"chapter_not_in_db"})

    def test_bad_output(self):
        self.rows[self.c0]["output"] = "[P1] chỉ một đoạn"
        self.rows[self.c1]["para_numbers"] = [4, 6]
        self.assertEqual({why for _, _, why in I.plan_import(self.pending, self.rows, self.sources, {})[1]}, {"bad_output", "bad_para_ids"})

    def reasons(self, **kw):
        plan, skipped = I.plan_import(self.pending, self.rows, self.sources, {}, **kw)
        return plan, {c: why for _, c, why in skipped}

    def test_result_of_pending_a_is_refused_for_pending_b_with_the_same_source(self):
        pending_b = {cid: dict(rec, context_hash="b" * 64) for cid, rec in self.pending.items()}     # cùng nguồn, ngữ cảnh khác (rule đã sửa)
        plan, skipped = I.plan_import(pending_b, self.rows, self.sources, {})
        self.assertEqual((plan, {why for _, _, why in skipped}), ([], {"context_mismatch"}))

    def test_rows_from_another_run_are_refused(self):
        plan, why = self.reasons(expected_fp="fp-khac")
        self.assertEqual((plan, set(why.values())), ([], {"run_mismatch"}))
        plan, why = self.reasons(expected_fp="fp-test")
        self.assertEqual((len(plan), why), (2, {}))

    def test_legacy_rows_are_skipped_in_every_import(self):
        for r in self.rows.values():
            del r["context_hash"], r["run_fingerprint"]
        plan, why = self.reasons(expected_fp="fp-test")
        self.assertEqual((plan, set(why.values())), ([], {"legacy_unverified"}))

    def test_qa_downgrade_is_recorded_and_respects_only_ok(self):
        self.rows[self.c0]["output"] += " 汉"
        plan, why = self.reasons()
        self.assertEqual(why, {})
        flags = plan[0]["qa_flags"].split(",")
        self.assertIn("needs_review", flags)
        self.assertIn("original_status=ok", flags)
        hard = next(flag.split("=", 1)[1].split("|") for flag in flags if flag.startswith("rechecked_hard="))
        self.assertIn("cjk", hard)
        self.assertTrue(any(flag.startswith("qa_version=") for flag in flags))
        plan, why = self.reasons(only_ok=True)
        self.assertEqual([p["chunk_id"] for p in plan], [self.c1])
        self.assertEqual(why, {self.c0: "needs_review_skipped"})

    def test_wrong_para_ids_are_never_zipped_into_a_shorter_import(self):
        ids = self.rows[self.c0]["para_ids"]
        for bad in (ids[:-1], [ids[1], ids[0], ids[2]], ids + ["P4"], [ids[0], ids[0], ids[2]]):
            self.rows[self.c0]["para_ids"] = bad
            plan, why = self.reasons()
            self.assertEqual(why[self.c0], "bad_para_ids", bad)
            self.assertEqual([p["chunk_id"] for p in plan], [self.c1])

    def test_duplicated_label_in_the_raw_output_is_refused(self):
        self.rows[self.c0]["output"] += "\n[P3] dịch lặp"
        self.assertEqual(self.reasons()[1][self.c0], "bad_output")

    def test_unknown_status_and_failed_precedence(self):
        self.rows[self.c0]["status"] = "xong"
        self.rows[self.c1]["status"] = "failed"
        self.assertEqual(self.reasons()[1], {self.c0: "bad_status", self.c1: "failed"})

    def test_existing_reviewed_and_replace(self):
        existing = {(2, 0): existing_chunk(self.recs[0], run_id="other"),
                    (2, 1): existing_chunk(self.recs[1], is_reviewed=True, run_id=None)}
        plan, skipped = I.plan_import(self.pending, self.rows, self.sources, existing)
        self.assertEqual(sorted(why for _, _, why in skipped), ["existing_conflict", "protected_existing"])
        plan, skipped = I.plan_import(self.pending, self.rows, self.sources, existing, replace=True)
        self.assertEqual([(p["chunk_index"], p["action"], p["old_chunk_id"]) for p in plan], [(0, "replace", 11)])
        self.assertEqual([why for _, _, why in skipped], ["protected_existing"])

    def test_job_counts_only_matching_existing_chunks(self):
        for complete, status in ((0, "failed"), (1, "partial"), (2, "imported")):
            with self.subTest(complete=complete):
                existing = {(2, i): existing_chunk(rec, run_id="test-run" if i < complete else "old")
                            for i, rec in enumerate(self.recs)}
                plan, skipped = I.plan_import(self.pending, {}, self.sources, existing, expected_fp="fp-test",
                                              expected_run_id="test-run", model_version_id=7)
                self.assertFalse(plan)
                summary = I.job_summary(2, self.pending, plan, skipped)
                self.assertEqual((summary["status"], summary["failed_count"]), (status, 2 - complete))

    def test_failed_last_result_does_not_count_an_existing_chunk(self):
        self.rows[self.c0]["status"] = "failed"
        existing = {(2, 0): existing_chunk(self.recs[0])}
        plan, skipped = I.plan_import(self.pending, self.rows, self.sources, existing, expected_fp="fp-test",
                                      expected_run_id="test-run", model_version_id=7)
        self.assertEqual(skipped, [(2, self.c0, "failed")])
        self.assertEqual(I.job_summary(2, self.pending, plan, skipped)["status"], "partial")

    def test_replacement_reports_correction_and_example_blockers(self):
        for flag, reason in (("has_correction", "replace_blocked_correction"), ("has_example", "replace_blocked_example")):
            with self.subTest(flag=flag):
                existing = {(2, 0): existing_chunk(self.recs[0], run_id="older", **{flag: True})}
                plan, skipped = I.plan_import(self.pending, self.rows, self.sources, existing, replace=True)
                self.assertEqual([p["chunk_id"] for p in plan], [self.c1])
                self.assertEqual(skipped, [(2, self.c0, reason)])
                buf = StringIO()
                with redirect_stdout(buf):
                    I.print_summary(plan, skipped, [(2, "partial", len(plan))], False)
                self.assertIn(f"chương 2, chunk {self.c0}: {reason}", buf.getvalue())

    def test_summary_explains_protected_existing_for_partial_and_failed_jobs(self):
        for n in (1, 2):
            with self.subTest(protected=n):
                existing = {(2, i): existing_chunk(rec, is_reviewed=True, run_id=None if i < n else "test-run")
                            for i, rec in enumerate(self.recs)}
                plan, skipped = I.plan_import(self.pending, {}, self.sources, existing, expected_fp="fp-test",
                                              expected_run_id="test-run", model_version_id=7)
                status = "partial" if n == 1 else "failed"
                self.assertEqual(I.job_summary(2, self.pending, plan, skipped)["protected_existing"], n)
                buf = StringIO()
                with redirect_stdout(buf):
                    I.print_summary(plan, skipped, [(2, status, 0)], False)
                self.assertIn(f"protected_existing={n}", buf.getvalue())
                self.assertIn(f"{status} ({n} chunk được bảo vệ)", buf.getvalue())

    def test_needs_review_flags_and_only_ok(self):
        self.rows[self.c0].update(status="needs_review", reasons=["cjk", "glossary_missing"])
        plan, _ = I.plan_import(self.pending, self.rows, self.sources, {})
        self.assertEqual(plan[0]["qa_flags"], "needs_review,cjk,glossary_missing")
        plan, skipped = I.plan_import(self.pending, self.rows, self.sources, {}, only_ok=True)
        self.assertEqual(len(plan), 1)
        self.assertEqual(skipped[0][2], "needs_review_skipped")

    def test_qa_flags_truncated_at_a_flag_boundary(self):
        long = {"status": "ok", "reasons": ["glossary_missing"] * 30}
        out = I.qa_flags(long)
        self.assertLessEqual(len(out), 200)
        self.assertTrue(out.endswith("glossary_missing"))

    def test_job_summary(self):
        plan, skipped = I.plan_import(self.pending, self.rows, self.sources, {})
        self.assertEqual(I.job_summary(2, self.pending, plan, skipped), dict(chunk_count=2, failed_count=0, status="imported", protected_existing=0))
        self.rows[self.c0]["status"] = "failed"
        plan, skipped = I.plan_import(self.pending, self.rows, self.sources, {})
        self.assertEqual(I.job_summary(2, self.pending, plan, skipped)["status"], "partial")
        plan, skipped = I.plan_import(self.pending, {}, self.sources, {})
        self.assertEqual(I.job_summary(2, self.pending, plan, skipped)["status"], "failed")
        self.assertEqual(I.job_summary(2, self.pending, *I.plan_import(
            self.pending, self.rows, self.sources, {(2, 1): existing_chunk(self.recs[1], run_id=None)}))["failed_count"], 2)


class Script:
    """Con trỏ giả: ghi lại mọi câu lệnh, trả lời các SELECT theo kịch bản."""

    def __init__(self, columns, jobs=()):
        self.columns, self.log, self.jobs, self.last = columns, [], jobs, None
        self.next_job, self.next_snap, self.snaps = 500, 900, {}
        self.model_templates, self.model_hyperparams, self.rowcount = {}, {}, 1

    def execute(self, sql, params=()):
        self.log.append((sql, params))
        self.last = (sql, params)

    def fetchall(self):
        sql, params = self.last
        if sql.startswith("SELECT c.COLUMN_NAME"):
            return self.columns[params[1]]
        if sql.startswith("SELECT JobId, Notes FROM"):
            return self.jobs
        return []

    def fetchone(self):
        sql, params = self.last
        if sql.startswith("INSERT INTO dbo.TranslationJobs"):
            return (self.next_job,)
        if sql.startswith("SELECT TemplateVersion, BaseModel"):
            if params[0] in self.model_templates:
                fields = self.model_templates[params[0]], "unsloth/gemma-3-4b-it-unsloth-bnb-4bit"
                return (*fields, self.model_hyperparams.get(params[0])) if "Hyperparams" in sql else fields
            return None
        if sql.startswith("SELECT SnapshotId"):
            return self.snaps.get(params)
        if sql.startswith("INSERT INTO dbo.TranslationContextSnapshots"):
            return (self.next_snap,)
        return None

    def executemany(self, sql, rows):
        self.log.append((sql, list(rows)))

    def stmts(self, prefix):
        return [(s, p) for s, p in self.log if s.startswith(prefix)]


def col(name, nullable=True, default=False, identity=False):
    return (name, "YES" if nullable else "NO", "x" if default else None, int(identity), 0)


CHUNK_TABLE = [col("ChunkId", False, identity=True), col("ChapterId", False), col("ChunkIndex", False), col("SourceEN"), col("TargetVI", False),
               col("SourceHash"), col("ContextHash"), col("ModelName"), col("InputTokens"), col("OutputTokens"), col("QaFlags"),
               col("IsReviewed", False, default=True), col("JobId"), col("SnapshotId"), col("ParaStart"), col("ParaEnd"), col("ModelVersionId")]
JOB_TABLE = [col("JobId", False, identity=True), col("BookId", False), col("ChapterId", False), col("ModelVersionId"), col("JobStatus", False),
             col("PendingFile"), col("ResultFile"), col("ChunkCount"), col("FailedCount"), col("ExportedAt"), col("ImportedAt"), col("Notes")]
SNAP_TABLE = [col("SnapshotId", False, identity=True), col("BookId", False), col("ChapterNumber", False), col("ParaStart", False), col("ParaEnd", False),
              col("ContextHash", False), col("ContextJson", False)]
TABLES = {"TranslationChunks": CHUNK_TABLE, "TranslationJobs": JOB_TABLE, "TranslationContextSnapshots": SNAP_TABLE,
          "TranslationCorrections": [col("ChunkId")], "TranslationExamples": [col("SourceChunkId")]}
FILES = {2: dict(pending="pending_chunks_ch2.jsonl", pending_sha256="a" * 64,
                 result="translated_chunks_ch2.jsonl", exported_at="2026-11-27 10:00:00")}
PROVENANCE = dict(identity_source="flags", run_id="test-run", run_fingerprint="fp-test", model_version_id=3)
JOB_PROVENANCE = dict(PROVENANCE, pending_sha256=FILES[2]["pending_sha256"])


def job_note(provenance=JOB_PROVENANCE):
    return "[s3-provenance]" + json.dumps(provenance)


class Write(unittest.TestCase):
    def setUp(self):
        self.pending, self.rows, self.sources, self.recs = fixtures()

    def run_write(self, statuses=None, jobs=(), tables=None, plan_existing=None, files=FILES, **kw):
        plan, skipped = I.plan_import(self.pending, self.rows, self.sources, plan_existing or {})
        cur = Script(tables or TABLES, jobs)
        out = I.write_all(cur, 7, {2: 42}, statuses or {2: "new"}, plan, self.pending, skipped, files, model_version_id=3,
                          now=datetime(2026, 11, 28, 12, 0, 0), provenance=PROVENANCE, **kw)
        return cur, out

    def test_job_then_chunks_with_job_and_snapshot_ids(self):
        cur, out = self.run_write()
        self.assertEqual(out, [(2, "imported", 2)])
        (jsql, jp), = cur.stmts("INSERT INTO dbo.TranslationJobs")
        self.assertEqual(jp[:-1], (7, 42, 3, "imported", "pending_chunks_ch2.jsonl", "translated_chunks_ch2.jsonl", 2, 0,
                                   datetime(2026, 11, 27, 10, 0, 0), datetime(2026, 11, 28, 12, 0, 0)))
        self.assertEqual(I.parse_job_provenance(jp[-1]), JOB_PROVENANCE)
        chunks = cur.stmts("INSERT INTO dbo.TranslationChunks")
        self.assertEqual(len(chunks), 2)
        sql, p = chunks[0]
        self.assertIn("JobId, SnapshotId", sql)
        self.assertEqual(p[0:2], (42, 0))
        self.assertEqual(p[10], 0)                       # IsReviewed
        self.assertEqual(p[11], 500)                     # JobId (job vừa tạo)
        self.assertEqual(len(cur.stmts("INSERT INTO dbo.TranslationContextSnapshots")), 2)
        self.assertLess(cur.log.index(cur.stmts("INSERT INTO dbo.TranslationJobs")[0]), cur.log.index(chunks[0]))     # job được tạo TRƯỚC chunk

    def test_second_import_updates_the_same_job(self):
        cur, _ = self.run_write(jobs=[(52, job_note())])
        self.assertEqual(cur.stmts("INSERT INTO dbo.TranslationJobs"), [])
        self.assertEqual(cur.stmts("UPDATE dbo.TranslationJobs")[0][1][-1], 52)

    def test_different_run_gets_new_job_and_preserves_old_provenance(self):
        cur, _ = self.run_write(jobs=[(52, job_note(dict(JOB_PROVENANCE, run_id="TEST-RUN"))), (51, None)])
        self.assertEqual(cur.stmts("UPDATE dbo.TranslationJobs"), [])
        self.assertEqual(I.parse_job_provenance(cur.stmts("INSERT INTO dbo.TranslationJobs")[0][1][-1]), JOB_PROVENANCE)
        self.assertTrue(all(params[11] == 500 for _, params in cur.stmts("INSERT INTO dbo.TranslationChunks")))

    def test_same_name_new_pending_digest_creates_job(self):
        files = {2: dict(FILES[2], pending_sha256="b" * 64)}
        cur, _ = self.run_write(jobs=[(52, job_note())], files=files)
        sql, params = cur.stmts("INSERT INTO dbo.TranslationJobs")[0]
        self.assertEqual(I.parse_job_provenance(params[-1])["pending_sha256"], "b" * 64)
        again, _ = self.run_write(jobs=[(500, params[-1]), (52, job_note())], files=files)
        self.assertEqual(again.stmts("INSERT INTO dbo.TranslationJobs"), [])
        self.assertEqual(again.stmts("UPDATE dbo.TranslationJobs")[0][1][-1], 500)

    def test_renamed_identical_pending_reuses_job(self):
        cur, _ = self.run_write(jobs=[(52, job_note(dict(JOB_PROVENANCE, identity_source="manifest")))],
                                files={2: dict(FILES[2], pending="renamed.jsonl")})
        self.assertFalse(cur.stmts("INSERT INTO dbo.TranslationJobs"))
        self.assertNotIn("PendingFile", cur.stmts("SELECT JobId, Notes FROM")[0][0])

    def test_job_provenance_preserves_manual_notes(self):
        notes = "ghi chú trước\n" + job_note() + "\nStage 4 đã kiểm tra"
        self.assertEqual(I.parse_job_provenance(notes), JOB_PROVENANCE)
        cur, _ = self.run_write(jobs=[(52, notes)])
        self.assertNotIn("Notes", cur.stmts("UPDATE dbo.TranslationJobs")[0][0])

    def test_missing_or_invalid_job_notes_are_unverified(self):
        for notes in (None, "ghi chú", json.dumps(JOB_PROVENANCE), "[s3-provenance]{",
                      job_note({}), job_note() + "\n" + job_note()):
            with self.subTest(notes=notes):
                self.assertIsNone(I.parse_job_provenance(notes))
                cur, _ = self.run_write(jobs=[(52, notes)])
                self.assertTrue(cur.stmts("INSERT INTO dbo.TranslationJobs"))

    def test_full_schema_links_job_and_writes_required_template_versions(self):
        tables = dict(TABLES,
                      TranslationJobs=JOB_TABLE + [col("TemplateVersion", False)],
                      TranslationChunks=[col("LastJobId") if c[0] == "JobId" else c for c in CHUNK_TABLE],
                      TranslationContextSnapshots=SNAP_TABLE + [col("TemplateVersion", False)])
        cur, _ = self.run_write(tables=tables)
        template = self.recs[0]["template_version"]
        sql, params = cur.stmts("INSERT INTO dbo.TranslationJobs")[0]
        self.assertIn("TemplateVersion", sql)
        self.assertIn(template, params)
        sql, params = cur.stmts("INSERT INTO dbo.TranslationChunks")[0]
        self.assertIn("LastJobId", sql)
        self.assertIn(500, params)
        self.assertIn("ModelVersionId", sql)
        sql, params = cur.stmts("INSERT INTO dbo.TranslationContextSnapshots")[0]
        self.assertIn("TemplateVersion", sql)
        self.assertIn(template, params)

    def test_chapter_status_goes_up_but_never_down(self):
        cur, _ = self.run_write(statuses={2: "new"})
        (sql, p), = cur.stmts("UPDATE dbo.Chapters")
        self.assertEqual(p[0], "translated")
        self.assertIn("AND ChapterStatus IN", sql)
        self.assertEqual(p[4:], ("new", "annotated", "translating"))
        cur, _ = self.run_write(statuses={2: "reviewed"})
        self.assertEqual(cur.stmts("UPDATE dbo.Chapters"), [])

    def test_partial_job_sets_translating(self):
        self.rows[self.recs[0]["chunk_id"]]["status"] = "failed"
        cur, out = self.run_write()
        self.assertEqual(out, [(2, "partial", 1)])
        self.assertEqual(cur.stmts("UPDATE dbo.Chapters")[0][1][0], "translating")

    def test_replace_preserves_id_and_rechecks_protection(self):
        cur, _ = self.run_write(plan_existing={(2, 0): existing_chunk(self.recs[0], run_id="other")})
        # replace chỉ xảy ra khi --replace; không có cờ này thì chunk 0 bị bỏ, chỉ chunk 1 được ghi
        self.assertEqual(len(cur.stmts("INSERT INTO dbo.TranslationChunks")), 1)
        plan, skipped = I.plan_import(self.pending, self.rows, self.sources, {(2, 0): existing_chunk(self.recs[0], run_id="other")}, replace=True)
        cur = Script(TABLES)
        I.write_all(cur, 7, {2: 42}, {2: "new"}, plan, self.pending, skipped, FILES, now=datetime(2026, 11, 28), provenance=PROVENANCE)
        sql, values = cur.stmts("UPDATE dbo.TranslationChunks")[0]
        self.assertIn(11, values)
        for guard in ("IsReviewed = 0", "ParaStart", "ParaEnd", "TranslationCorrections", "TranslationExamples"):
            self.assertIn(guard, sql)
        self.assertEqual(cur.stmts("DELETE FROM dbo.TranslationChunks"), [])
        self.assertEqual(len(cur.stmts("INSERT INTO dbo.TranslationChunks")), 1)

    def test_chunk_reviewed_after_planning_is_not_replaced(self):
        plan, skipped = I.plan_import(self.pending, self.rows, self.sources, {(2, 0): existing_chunk(self.recs[0], run_id="other")}, replace=True)
        cur = Script(TABLES)
        cur.rowcount = 0
        with self.assertRaisesRegex(I.R.RunMismatch, "11"):
            I.write_all(cur, 7, {2: 42}, {2: "new"}, plan, self.pending, skipped, FILES, provenance=PROVENANCE)
        self.assertEqual(cur.stmts("INSERT INTO dbo.TranslationChunks"), [])

    def test_missing_job_link_stops_before_any_write(self):
        tables = dict(TABLES, TranslationChunks=[c for c in CHUNK_TABLE if c[0] not in ("JobId", "SnapshotId")])
        with self.assertRaisesRegex(DB.SchemaError, "LastJobId/JobId"):
            self.run_write(tables=tables)

    def test_no_snapshots_flag(self):
        cur, _ = self.run_write(use_snapshots=False)
        self.assertEqual(cur.stmts("INSERT INTO dbo.TranslationContextSnapshots"), [])
        self.assertNotIn("SnapshotId", cur.stmts("INSERT INTO dbo.TranslationChunks")[0][0])

    def test_replace_without_snapshots_clears_an_unverified_old_link(self):
        plan, skipped = I.plan_import(self.pending, self.rows, self.sources, {(2, 0): existing_chunk(self.recs[0])}, replace=True)
        cur = Script(TABLES)
        I.write_all(cur, 7, {2: 42}, {2: "new"}, plan, self.pending, skipped, FILES, use_snapshots=False, provenance=PROVENANCE)
        self.assertIn("SnapshotId = NULL", cur.stmts("UPDATE dbo.TranslationChunks")[0][0])

    def test_unexpected_required_column_stops_before_any_write(self):
        tables = dict(TABLES, TranslationChunks=CHUNK_TABLE + [col("UnknownRequiredColumn", False)])
        with self.assertRaisesRegex(DB.SchemaError, "UnknownRequiredColumn"):
            self.run_write(tables=tables)

    def test_same_snapshot_is_reused(self):
        plan, skipped = I.plan_import(self.pending, self.rows, self.sources, {})
        plan[1].update(para_start=plan[0]["para_start"], para_end=plan[0]["para_end"], context_hash=plan[0]["context_hash"], chapter=plan[0]["chapter"])
        plan[1]["context_json"] = plan[0]["context_json"]
        cur = Script(TABLES)
        cur.snaps[(7, 2, plan[0]["para_start"], plan[0]["para_end"], plan[0]["context_hash"])] = (
            777, json.dumps(json.loads(plan[0]["context_json"]), sort_keys=False))
        I.write_all(cur, 7, {2: 42}, {2: "new"}, plan, self.pending, skipped, FILES, now=datetime(2026, 11, 28), provenance=PROVENANCE)
        self.assertEqual(cur.stmts("INSERT INTO dbo.TranslationContextSnapshots"), [])
        self.assertTrue(all(p[12] == 777 for _, p in cur.stmts("INSERT INTO dbo.TranslationChunks")))

    def test_snapshot_reuse_checks_payload(self):
        plan, skipped = I.plan_import(self.pending, self.rows, self.sources, {})
        p = plan[0]
        cur = Script(TABLES)
        cur.snaps[(7, 2, p["para_start"], p["para_end"], p["context_hash"])] = (777, "{}")
        with self.assertRaisesRegex(I.R.RunMismatch, "snapshot"):
            I.write_all(cur, 7, {2: 42}, {2: "new"}, plan, self.pending, skipped, FILES, provenance=PROVENANCE)
        self.assertFalse(cur.stmts("INSERT INTO dbo.TranslationChunks"))


class DbState(unittest.TestCase):
    def test_snapshot_range_fallback_and_conflicting_range(self):
        class Cur:
            def __init__(self):
                self.q = []

            def execute(self, sql, params):
                self.q.append((sql, params))
                if sql.startswith("SELECT c.COLUMN_NAME"):
                    self.res = TABLES[params[1]]
                    return
                table = next(name for name in ("TranslationChunks", "Chapters", "ChapterParagraphs") if "FROM dbo." + name in sql)
                self.res = {"Chapters": [(2, 42, "new")], "ChapterParagraphs": [(2, 1, "A"), (2, 2, "B")],
                            "TranslationChunks": [(2, 0, 11, 0, None, None, "src", "ctx", 3, "abc", job_note(), 1, 3, 0, 0),
                                                  (2, 1, 12, 1, 3, 5, "src", "ctx", 3, "def", "sửa tay", 3, 6, 1, 0)]}[table]

            def fetchall(self):
                return self.res
        cur = Cur()
        ids, statuses, sources, existing = I.load_db_state(cur, 7, [2, 3])
        self.assertEqual((ids, statuses, sources), ({2: 42}, {2: "new"}, {2: {1: "A", 2: "B"}}))
        self.assertEqual((existing[(2, 0)]["para_start"], existing[(2, 0)]["para_end"], existing[(2, 0)]["run_id"]), (1, 3, "test-run"))
        self.assertEqual((existing[(2, 1)]["para_start"], existing[(2, 1)]["para_end"], existing[(2, 1)]["run_id"]), (None, None, None))
        self.assertTrue(existing[(2, 1)]["is_reviewed"])
        self.assertEqual(cur.q[0][1], (7, 2, 3))
        locked = Cur()
        I.load_db_state(locked, 7, [2, 3], lock_for_apply=True)
        self.assertTrue(all("WITH (UPDLOCK, HOLDLOCK)" in query for query, _ in locked.q[:2]))


class RunResolution(unittest.TestCase):
    def setUp(self):
        self.base = self.enterContext(tempfile.TemporaryDirectory())
        self.pending, self.rows, self.sources, self.recs = fixtures()
        self.c0, self.c1 = self.rows
        self.pd = os.path.join(self.base, "prepare")
        E.write_pending(self.pd, self.recs, 2, {"sha256": {}}, [], True)
        self.cur = Script(TABLES)
        self.cur.model_templates = {7: self.recs[0]["template_version"], 8: "khac"}
        self.mock_tx = self.enterContext(patch.object(DB, "run_transaction", side_effect=lambda work, apply: work(self.cur)))
        self.enterContext(patch.object(I.S3, "get_book_id", return_value=7))
        self.load_state = self.enterContext(patch.object(I, "load_db_state", return_value=({2: 42}, {2: "new"}, self.sources, {})))
        self.mock_write = self.enterContext(patch.object(I, "write_all", return_value=[]))

    def make_run(self, name, rows, manifest=None, **manifest_fields):
        d = os.path.join(self.base, name)
        os.makedirs(d)
        if manifest:
            run_id, original_fp = manifest
            identity = dict(compat_mode="strict", **manifest_fields.pop("identity", {}))
            new_fp = I.R.fingerprint(identity)
            with open(os.path.join(d, "run_manifest.json"), "w", encoding="utf-8") as f:
                json.dump(dict(run_id=run_id, run_fingerprint=new_fp, identity=identity, **manifest_fields), f)
            rows = [dict(row, run_fingerprint=new_fp) if row.get("run_fingerprint") == original_fp else row for row in rows]
        with open(os.path.join(d, "translated_chunks_ch2.jsonl"), "w", encoding="utf-8") as f:
            for row in rows:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
        return d

    def run_import(self, dirs, *flags):
        buf = StringIO()
        with redirect_stdout(buf):
            result = I.main(["--pending", self.pd, "--translated", *dirs, *flags])
        return result, buf.getvalue()

    def explicit_flags(self, model_version=7):
        return ("--run", "test-run", "--run-fingerprint", "fp-test", "--model-version-id", str(model_version))

    def test_manifest_selects_run_before_last_line(self):
        foreign = dict(self.rows[self.c0], run_id="khac", status="failed")
        d = self.make_run("lan_01", [*self.rows.values(), foreign], ("test-run", "fp-test"))
        rc, report = self.run_import([d], "--apply")
        self.assertEqual(rc, 0)
        self.assertIn("other_run=1", report)
        self.assertEqual([p["chunk_id"] for p in self.mock_write.call_args.args[4]], [self.c0, self.c1])
        self.assertEqual(self.mock_write.call_args.kwargs["provenance"]["identity_source"], "manifest")

    def test_attestation_provenance_with_manifest_and_flags(self):
        evidence = dict(adapter_evidence="attested", attestation_sha256="a"*64)
        rows = [dict(row, **evidence) for row in self.rows.values()]
        for name, manifest, flags in (("manifest", ("test-run", "fp-test"), ()), ("flags", None, self.explicit_flags())):
            d = self.make_run(name, rows, manifest, identity=evidence)
            rc, _ = self.run_import([d], *flags, "--apply")
            self.assertEqual(rc, 0)
            for k, v in evidence.items():
                self.assertEqual(self.mock_write.call_args.kwargs["provenance"][k], v)
        mixed = [dict(rows[0], adapter_evidence="train_recorded"), *rows[1:]]
        d = self.make_run("mixed", mixed, ("test-run", "fp-test"), identity=evidence)
        self.assertEqual(self.run_import([d])[0], 2)

    def test_strict_without_training_hash_imports_with_unverified_evidence(self):
        evidence = {"adapter_evidence": "unverified"}
        rows = [dict(row, **evidence) for row in self.rows.values()]
        d = self.make_run("without_training_hash", rows, ("test-run", "fp-test"), identity=evidence, compatibility=evidence)
        rc, report = self.run_import([d], "--apply")
        self.assertEqual(rc, 0, report)
        self.assertEqual(self.mock_write.call_args.kwargs["provenance"]["adapter_evidence"], "unverified")

    def test_manifest_import_rejects_mixed_model_versions(self):
        d = self.make_run("lan_01", [self.rows[self.c0], dict(self.rows[self.c1], model_version_id=9)], ("test-run", "fp-test"))
        rc, report = self.run_import([d], "--apply")
        self.assertEqual(rc, 2)
        self.assertIn("model_version_id", report)
        self.mock_tx.assert_not_called()

    def test_manifest_import_does_not_override_a_row_model_version(self):
        d = self.make_run("lan_01", self.rows.values(), ("test-run", "fp-test"))
        rc, report = self.run_import([d], "--model-version-id", "9", "--apply")
        self.assertEqual(rc, 2)
        self.assertIn("model_version_id", report)
        self.mock_tx.assert_not_called()

    def test_manifest_import_requires_a_model_version(self):
        rows = [dict(row, model_version_id=None) for row in self.rows.values()]
        d = self.make_run("lan_01", rows, ("test-run", "fp-test"))
        rc, report = self.run_import([d], "--apply")
        self.assertEqual(rc, 2)
        self.assertIn("--model-version-id", report)
        self.mock_tx.assert_not_called()

    def test_manifest_preflight_rejects_unknown_model_or_mismatched_template(self):
        for mv, reason in ((77, "ModelVersionId"), (8, "TemplateVersion")):
            with self.subTest(mv=mv):
                rows = [dict(row, model_version_id=mv) for row in self.rows.values()]
                d = self.make_run(f"lan_{mv}", rows, ("test-run", "fp-test"))
                rc, report = self.run_import([d], "--apply")
                self.assertEqual(rc, 2)
                self.assertIn(reason, report)
        self.mock_write.assert_not_called()

    def test_manifest_preflight_compares_base_model_from_identity(self):
        rows = [dict(row, model=None) for row in self.rows.values()]
        d = self.make_run("lan_01", rows, ("test-run", "fp-test"),
                          identity={"base_model": "unsloth/Qwen3-4B-bnb-4bit"})
        rc, report = self.run_import([d], "--apply")
        self.assertEqual(rc, 2)
        self.assertIn("BaseModel", report)
        self.mock_write.assert_not_called()

    def test_import_requires_base_model_evidence(self):
        rows = [dict(row, model=None) for row in self.rows.values()]
        d = self.make_run("lan_01", rows, ("test-run", "fp-test"))
        rc, report = self.run_import([d], "--apply")
        self.assertEqual(rc, 2)
        self.assertIn("BaseModel", report)
        self.mock_write.assert_not_called()

    def test_import_only_ok_uses_manifest_qa_config(self):
        d = self.make_run("lan_01", self.rows.values(), ("test-run", "fp-test"),
                          identity={"config": {"check": {"length_hard": [0.01, 100.0]}}})
        rc, report = self.run_import([d], "--only-ok", "--apply")
        self.assertEqual(rc, 0)
        self.assertIn("qa_config_source: manifest", report)
        self.assertEqual([p["chunk_id"] for p in self.mock_write.call_args.args[4]], [self.c0, self.c1])

    def test_adapter_hashes_are_compared_by_algorithm(self):
        d = self.make_run("lan_01", self.rows.values(), ("test-run", "fp-test"),
                          identity={"adapter_digest": "combined"}, adapter_sha256="weights")
        for hp, rejected in (({"adapter_sha256": "weights", "adapter_digest": "combined"}, None),
                             ({"adapter_sha256": "other"}, "adapter_sha256"),
                             ({"adapter_digest": "other"}, "adapter_digest")):
            with self.subTest(hp=hp):
                self.mock_write.reset_mock()
                self.cur.model_hyperparams[7] = json.dumps(hp)
                rc, report = self.run_import([d], "--apply")
                if rejected:
                    self.assertEqual(rc, 2)
                    self.assertIn(rejected, report)
                    self.mock_write.assert_not_called()
                else:
                    self.assertEqual(rc, 0)
                    self.mock_write.assert_called_once()

    def test_flags_compare_weight_hash_and_warn_when_it_is_missing(self):
        self.cur.model_hyperparams[7] = json.dumps({"adapter_sha256": "registered"})
        mismatch = [dict(row, adapter_sha256="other") for row in self.rows.values()]
        d = self.make_run("lan_other", mismatch)
        rc, report = self.run_import([d], *self.explicit_flags(), "--apply")
        self.assertEqual(rc, 2)
        self.assertIn("adapter_sha256", report)
        self.mock_write.assert_not_called()
        old_rows = [dict(row, adapter_digest="unrelated-combined-hash") for row in self.rows.values()]
        d = self.make_run("lan_old", old_rows)
        rc, report = self.run_import([d], *self.explicit_flags())
        self.assertEqual(rc, 0)
        self.assertIn("run thiếu adapter_sha256", report)

    def test_two_manifest_runs_are_refused_without_selection(self):
        a = self.make_run("lan_01", self.rows.values(), ("test-run", "fp-test"))
        b = self.make_run("lan_02", [dict(self.rows[self.c0], run_id="khac")], ("khac", "fp-test"))
        rc, _ = self.run_import([a, b])
        self.assertEqual(rc, 2)
        self.mock_tx.assert_not_called()

    def test_without_manifest_the_majority_does_not_select_run(self):
        d = self.make_run("khong_manifest", [*self.rows.values(), dict(self.rows[self.c0], run_fingerprint="fp2")])
        rc, _ = self.run_import([d])
        self.assertEqual(rc, 2)
        self.mock_tx.assert_not_called()

    def test_flags_require_both_run_id_and_fingerprint(self):
        d = self.make_run("lan_01", self.rows.values())
        rc, report = self.run_import([d], "--run", "test-run", "--model-version-id", "7")
        self.assertEqual(rc, 2)
        self.assertIn("--run-fingerprint", report)
        self.mock_tx.assert_not_called()

    def test_experimental_is_blocked_before_official_output_or_db(self):
        experimental = dict(self.rows[self.c0], compat_mode="experimental", compat_override_reason="metadata thiếu")
        first = self.make_run("with-manifest", [experimental, *self.rows.values()], ("test-run", "fp-test"))
        second = self.make_run("flags-only", [experimental, *self.rows.values()])
        for directory, flags in ((first, ()), (second, self.explicit_flags())):
            for apply in ((), ("--apply",)):
                with self.subTest(directory=directory, apply=apply):
                    rc, report = self.run_import([directory], *flags, *apply)
                    self.assertEqual(rc, 2)
                    self.assertIn("compat_mode", report)
                    self.mock_tx.assert_not_called()

    def test_flags_reject_unknown_or_missing_compat_mode(self):
        for mode in (None, "unknown"):
            changed = dict(self.rows[self.c0], compat_mode=mode)
            d = self.make_run(str(mode), [changed, self.rows[self.c1]])
            self.assertEqual(self.run_import([d], *self.explicit_flags())[0], 2)
        self.mock_tx.assert_not_called()

    def test_experimental_sibling_title_blocks_import_for_selected_run(self):
        d = self.make_run("with-title", self.rows.values())
        title = dict(self.rows[self.c0], chunk_id="title-2", kind="title", compat_mode="experimental")
        chunks = next(Path(d).glob("translated_chunks_ch*.jsonl"))
        sibling = chunks.with_name(chunks.name.replace("translated_chunks_", "translated_titles_"))
        sibling.write_text(json.dumps(title) + "\n", encoding="utf-8")
        for spec in (d, str(chunks)):
            with self.subTest(spec=spec):
                rc, report = self.run_import([spec], *self.explicit_flags())
                self.assertEqual(rc, 2)
                self.assertIn("compat_mode", report)
        self.mock_tx.assert_not_called()

    def test_selected_flags_exclude_rows_missing_run_id(self):
        del self.rows[self.c0]["run_id"]
        d = self.make_run("lan_01", self.rows.values())
        rc, report = self.run_import([d], *self.explicit_flags(), "--apply")
        self.assertEqual(rc, 0)
        self.assertIn("legacy_unverified=1", report)
        self.assertEqual([p["chunk_id"] for p in self.mock_write.call_args.args[4]], [self.c1])

    def test_flag_selection_checks_db_model_before_apply_and_prints_provenance_in_plan(self):
        d = self.make_run("lan_01", self.rows.values())
        rc, report = self.run_import([d], *self.explicit_flags())
        self.assertEqual(rc, 0)
        self.assertIn("identity_source: flags", report)
        self.assertIn("qa_config_source: default", report)
        self.assertTrue(self.cur.stmts("SELECT TemplateVersion, BaseModel"))
        self.mock_write.assert_not_called()
        rc, report = self.run_import([d], *self.explicit_flags(), "--apply")
        self.assertEqual(rc, 0)
        self.assertEqual(self.mock_write.call_args.kwargs["provenance"]["identity_source"], "flags")

    def test_flag_selection_requires_model_version_and_db_template_match(self):
        rows = [dict(row) for row in self.rows.values()]
        for row in rows:
            del row["model_version_id"]
        d = self.make_run("lan_01", rows)
        for flags, expected in [(self.explicit_flags()[:-2], "--model-version-id"),
                                (self.explicit_flags(77), "ModelVersionId"),
                                (self.explicit_flags(8), "TemplateVersion")]:
            with self.subTest(flags=flags):
                rc, report = self.run_import([d], *flags, "--apply")
                self.assertEqual(rc, 2)
                self.assertIn(expected, report)
        self.mock_write.assert_not_called()

    def test_flag_import_checks_row_templates_after_only_ok_filter(self):
        skipped = dict(self.rows[self.c0], status="needs_review", template_version="old")
        d = self.make_run("lan_01", [skipped, self.rows[self.c1]])
        rc, report = self.run_import([d], *self.explicit_flags(), "--only-ok", "--apply")
        self.assertEqual(rc, 0)
        self.assertIn("needs_review_skipped=1", report)
        self.assertEqual([p["chunk_id"] for p in self.mock_write.call_args.args[4]], [self.c1])

    def test_flag_selection_rejects_model_disagreement_even_in_superseded_row(self):
        d = self.make_run("lan_01", [dict(self.rows[self.c0], model_version_id=9), *self.rows.values()])
        rc, report = self.run_import([d], *self.explicit_flags(), "--apply")
        self.assertEqual(rc, 2)
        self.assertIn("model_version_id", report)
        self.mock_tx.assert_not_called()

    def test_flag_selection_rejects_a_different_base_model_without_row_model_version(self):
        foreign = dict(self.rows[self.c0], model="qwen3-4b", model_version_id=None)
        d = self.make_run("lan_01", [foreign, self.rows[self.c1]])
        rc, report = self.run_import([d], *self.explicit_flags(), "--apply")
        self.assertEqual(rc, 2)
        self.assertIn("BaseModel", report)
        self.mock_write.assert_not_called()

    def test_import_rejects_conflicting_same_run_copies(self):
        a = self.make_run("a", self.rows.values())
        b = self.make_run("b", [dict(self.rows[self.c0], status="failed")])
        rc, report = self.run_import([a, b], *self.explicit_flags(), "--apply")
        self.assertEqual(rc, 2)
        self.assertIn(self.c0, report)
        self.mock_tx.assert_not_called()

    def test_identical_same_run_copies_are_merged(self):
        a = self.make_run("a", self.rows.values())
        b = self.make_run("b", self.rows.values())
        rc, _ = self.run_import([a, b], *self.explicit_flags(), "--apply")
        self.assertEqual(rc, 0)
        self.assertEqual([p["chunk_id"] for p in self.mock_write.call_args.args[4]], [self.c0, self.c1])

    def test_input_pairs_files_and_uses_last_same_run_line(self):
        first = dict(self.rows[self.c0], status="failed")
        td = self.make_run("selected", [first, *self.rows.values()], ("test-run", "fp-test"))
        with open(os.path.join(td, "translated_chunks_ch2.jsonl"), "a", encoding="utf-8") as f:
            f.write('{"chunk_id": "cut')
        rc, _ = self.run_import([td], "--apply")
        self.assertEqual(rc, 0)
        _, _, _, _, plan, got_p, _, files, *_ = self.mock_write.call_args.args
        self.assertEqual(set(got_p), set(self.pending))
        self.assertEqual([p["chunk_id"] for p in plan], [self.c0, self.c1])
        self.assertEqual(files[2]["pending"], "pending_chunks_ch2.jsonl")
        self.assertEqual(files[2]["result"], "translated_chunks_ch2.jsonl")
        self.assertRegex(files[2]["exported_at"], r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d$")

    def test_layout_conflict_reports_before_apply(self):
        td = self.make_run("selected", self.rows.values(), ("test-run", "fp-test"))
        for existing in ({(2, 0): existing_chunk(self.recs[0], para_end=99)},
                         {(2, 8): existing_chunk(self.recs[0])},
                         {(2, 0): existing_chunk(self.recs[0], para_start=None)}):
            self.load_state.return_value = ({2: 42}, {2: "new"}, self.sources, existing)
            for flags in ((), ("--apply",)):
                rc, log = self.run_import([td], *flags)
                self.assertEqual(rc, 2)
                self.assertIn("chương 2", log)
                self.mock_write.assert_not_called()

    def test_existing_match_checks_selected_result_template(self):
        self.rows[self.c0]["template_version"] = "old"
        td = self.make_run("selected", self.rows.values(), ("test-run", "fp-test"))
        self.load_state.return_value = ({2: 42}, {2: "new"}, self.sources, {(2, 0): existing_chunk(self.recs[0])})
        rc, report = self.run_import([td])
        self.assertEqual(rc, 2)
        self.assertIn("TemplateVersion", report)

    def test_title_files_are_never_loaded_as_chunks(self):
        td = self.make_run("selected", self.rows.values(), ("test-run", "fp-test"))
        w = X.make_world()
        E.write_title(self.pd, 2, E.build_title_record(w, 2, "A Guide"))
        with open(os.path.join(td, "translated_titles_ch2.jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps(dict(self.rows[self.c0], status="failed")) + "\n")
        rc, _ = self.run_import([os.path.join(td, "translated_*.jsonl")], "--apply")
        self.assertEqual(rc, 0)
        _, _, _, _, plan, got_p, *_ = self.mock_write.call_args.args
        self.assertEqual(set(got_p), set(self.pending))
        self.assertEqual([p["chunk_id"] for p in plan], [self.c0, self.c1])


class Files(unittest.TestCase):
    def test_missing_files_are_an_error(self):
        with self.assertRaises(FileNotFoundError):
            I.expand_files([tempfile.mkdtemp()], "pending_chunks_ch*.jsonl")

    def test_pending_copies_deduplicate_and_conflicts_stop_before_db(self):
        from pathlib import Path

        with tempfile.TemporaryDirectory() as directory:
            first = Path(directory) / "pending_chunks_ch2.jsonl"
            second = first.with_name("copy.jsonl")
            rows = fixtures()[3]
            payload = ("\n".join(map(json.dumps, rows)) + "\n").encode()
            first.write_bytes(payload)
            second.write_bytes(payload)
            pending, files = I.load_pending([str(first), str(second)])
            self.assertEqual(len(pending), len(rows))
            self.assertEqual(files[2]["pending_sha256"], C.sha256_file(first))
            second.write_bytes(payload + b"\n")
            with self.assertRaisesRegex(I.R.RunMismatch, "digest"):
                I.load_pending([str(first), str(second)])
            manifest = first.with_name("manifest_pending_ch2.json")
            manifest.write_text(json.dumps({"pending_sha256": "c" * 64}), encoding="utf-8")
            with patch.object(DB, "run_transaction") as trans:
                self.assertEqual(I.main(["--pending", str(first), "--translated", str(second)]), 2)
                trans.assert_not_called()


if __name__ == "__main__":
    unittest.main()
