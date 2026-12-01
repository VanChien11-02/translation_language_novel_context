import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import stage4


class ProgressTest(unittest.TestCase):
    ids = list(range(56, 101))

    def resolve(self, previous=None, upto=None, done=False, force=False):
        return stage4.resolve_progress(previous, self.ids, upto, done, force)

    def test_finalize(self):
        self.assertEqual(self.resolve({"revision": 0, "read_upto": None}, done=True)["read_upto"], 100)
        self.assertEqual(self.resolve(done=True), dict(read_upto=100, status="done"))
        for old in (None, 57):
            with self.assertRaisesRegex(ValueError, "--upto 100 --done"):
                self.resolve({"read_upto": old}, done=True)
        self.assertEqual(self.resolve({"read_upto": 57}, 100, True)["read_upto"], 100)
        self.assertEqual(self.resolve({"read_upto": 100}, done=True)["status"], "done")
        self.assertEqual(self.resolve(None, 57, True, True)["read_upto"], 57)

    def test_partial_and_invalid(self):
        self.assertIsNone(self.resolve()["read_upto"])
        self.assertEqual(self.resolve({"read_upto": 57})["read_upto"], 57)
        for upto, done, force in [(55, False, False), (101, True, True),
                                  (57, True, False), (None, True, True), (57, False, True)]:
            with self.subTest(upto=upto, done=done, force=force), self.assertRaises(ValueError):
                self.resolve(None, upto, done, force)

    def test_move_back(self):
        for reply in ("", "no", EOFError()):
            with patch("builtins.input", side_effect=[reply]), self.assertRaises(ValueError):
                self.resolve({"read_upto": 60}, 57)
        with patch("builtins.input", return_value="y"):
            self.assertEqual(self.resolve({"read_upto": 60}, 57)["read_upto"], 57)

class ChapterWorkflowTest(unittest.TestCase):
    def setUp(self):
        import json
        import tempfile
        from contextlib import redirect_stderr, redirect_stdout
        from io import StringIO

        sys.path.insert(0, str(stage4.ROOT / "src/STAGE3_TRANSLATE/tests_s3"))
        from test_s3_export_pending import make_world, pos
        import s3_export_pending as export
        import s3_run
        self.stdout, self.stderr = StringIO(), StringIO()
        self.enterContext(redirect_stdout(self.stdout))
        self.enterContext(redirect_stderr(self.stderr))
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.workspace = self.root / "review"
        world = make_world()
        template = world["paras"][2][0]
        world["paras"][101] = [
            dict(template, chapter=101, para=i, pos=pos(101, i), brk=i == 57,
                 source="I do not walk." if i == 57 else "I am reading.")
            for i in range(57, 63)]
        records = export.build_pending_records(world, 101, use_examples=False)
        export.write_pending(self.root, records, 101, None, [], False)
        identity = {"compat_mode": "strict"}
        fp = s3_run.fingerprint(identity)
        (self.root / "run_manifest.json").write_text(json.dumps(dict(
            identity=identity, run_id="run", run_fingerprint=fp)), encoding="utf8")
        rows = []
        for r in records:
            paras = r["paras"]
            rows.append(dict(chunk_id=r["chunk_id"], chapter=101, chunk_index=r["chunk_index"],
                             para_start=r["para_start"], para_end=r["para_end"], status="ok",
                             source_sha=r["source_hash"], context_hash=r["context_hash"], run_id="run",
                             run_fingerprint=fp, compat_mode="strict", para_ids=[p["id"] for p in paras],
                             para_numbers=[p["para"] for p in paras], template_version=r["template_version"],
                             output="\n".join(f"[{p['id']}] Tôi đọc sách." for p in paras)))
        self.translated = self.root / "translated_chunks_ch101.jsonl"
        self.translated.write_text("\n".join(map(json.dumps, rows)), encoding="utf8")
        self.state = None
        self.enterContext(patch.object(stage4.s3_db, "run_transaction", side_effect=lambda work, apply: work(None)))
        self.enterContext(patch.object(stage4, "chapter_id", return_value=1))
        self.verify = self.enterContext(patch.object(stage4.review_store, "register_review", return_value=({}, None)))
        self.enterContext(patch.object(stage4.review_store, "verify_baseline"))
        self.enterContext(patch.object(stage4.review_store, "load_review", side_effect=lambda *_: self.state))
        self.enterContext(patch.object(stage4.review_store, "persist_review", side_effect=self.persist))

    def persist(self, cur, cid, baseline, rev, changes, progress):
        self.state = dict(progress, revision=rev+1, paragraphs=changes)
        return rev+1

    def cli(self, command, *args, ok=True):
        self.stdout.seek(0)
        self.stdout.truncate()
        rc = stage4.main([command, "--chapter", "101", "--workspace", str(self.workspace), *args])
        self.assertEqual(rc, 0 if ok else 2, self.stderr.getvalue())
        return self.stdout.getvalue()

    def opening(self, ok=True):
        return self.cli("open", "--pending", str(self.root), "--translated", str(self.root), ok=ok)

    def test_hard_recheck_replaces_stale_meaning_warning(self):
        import json
        rows = [json.loads(line) for line in self.translated.read_text().splitlines()]
        rows[0]["output"] += " 漢"
        rows[0]["details"] = {"meaning_check": [{"para": 57, "reason": "missing_question"}]}
        self.translated.write_text("\n".join(map(json.dumps, rows)), encoding="utf8")
        output = self.opening()
        self.assertIn("meaning_check [101-57] · kiểm tra phủ định", output)
        self.assertNotIn("kiểm tra câu hỏi", output)

    def test_restore_no_examples_sidecar_after_save(self):
        import json
        sidecar = self.root / "manifest_pending_ch101.json"
        data = json.loads(sidecar.read_bytes())
        pending = self.root / "pending_chunks_ch101.jsonl"
        for key in ("pending_sha256", "chapter", "use_prev", "scope", "use_examples"):
            sidecar.write_text(json.dumps({k: v for k, v in data.items() if k != key}), encoding="utf8")
            self.assertIsNone(stage4.prompt_settings(pending, 101, data["pending_sha256"]), key)
        sidecar.unlink()
        self.opening()
        base = stage4.review_text.load_baseline(self.workspace, 101)
        self.assertIsNone(base["metadata"]["prompt_settings"])
        self.cli("save", "--done")
        txt = stage4.review_text.review_path(self.workspace, 101)
        saved = txt.read_bytes()
        self.assertEqual(stage4.review_text.read_review_revision(txt), 1)
        sidecar.write_text(json.dumps(data), encoding="utf8")
        self.opening()
        recovered = stage4.review_text.load_baseline(self.workspace, 101)
        self.assertIs(recovered["metadata"]["prompt_settings"]["use_examples"], False)
        self.assertEqual(txt.read_bytes(), saved)

    def test_open_partial_partial_done(self):
        import json
        output = self.opening()
        self.assertIn("meaning_check [101-57] · kiểm tra phủ định", output)
        self.assertEqual(output.count("meaning_check"), 1)
        rows = [json.loads(line) for line in self.translated.read_text().splitlines()]
        rows[0]["details"] = {"meaning_check": [{"para": 57, "reason": "missing_question"}]}
        self.translated.write_text("\n".join(map(json.dumps, rows)), encoding="utf8")
        self.assertIn("meaning_check [101-57] · kiểm tra câu hỏi", self.opening())
        path = stage4.review_text.review_path(self.workspace, 101)
        raw = path.read_bytes().replace(b"\n", b"\r\n")
        self.assertNotIn(b"meaning_check", raw)
        changed = raw.replace("[101-62] Tôi".encode(), "[101-62] Em".encode())
        path.write_bytes(changed)
        output = self.cli("save", "--upto", "57", "--flag", "58", "--error", "62=meaning")
        self.assertIn("[101-62] đã sửa sau mốc 57", output)
        self.assertIn("xem [101-57]", output)
        self.assertNotIn("xem [101-62]", output)
        self.assertEqual(path.read_bytes(), changed.replace(b"# Revision: 0", b"# Revision: 1"))
        self.assertEqual(self.state["status"], "in_progress")
        self.assertTrue(self.state["paragraphs"][58]["flagged"])
        self.cli("save", "--unflag", "58")
        self.assertEqual(self.state["read_upto"], 57)
        self.assertFalse(self.state["paragraphs"][58]["flagged"])
        original = path.read_bytes()
        path.write_bytes(original.replace(b"[101-62]", b"[101-63]"))
        self.cli("save", "--upto", "62", "--done", ok=False)
        self.assertEqual(self.state["revision"], 2)
        self.assertEqual(self.state["read_upto"], 57)
        path.write_bytes(original)
        self.cli("save", "--done", ok=False)
        self.cli("save", "--upto", "57", "--done", "--force")
        self.assertEqual(self.state["paragraphs"][62], dict(text="Em đọc sách.", flagged=True, error_type="meaning"))
        self.assertEqual(self.state["status"], "done")
        self.cli("save", "--upto", "57", "--done", "--force")
        self.assertEqual(self.state["revision"], 3)
        path.write_bytes(path.read_bytes().replace("Em đọc".encode(), "Chị đọc".encode()))
        self.cli("save", "--upto", "57", "--done", "--force", ok=False)
        self.assertIn("đã chốt", self.stderr.getvalue())

    def test_verify_before_publishing(self):
        self.verify.side_effect = ValueError("wrong import")
        self.opening(ok=False)
        self.assertFalse(self.workspace.exists())
        base = self.verify.call_args.args[-1]
        from step10_unlabeled import config_to_dict
        self.assertEqual(base["metadata"]["prompt_settings"], dict(scope="chapter", use_prev=False,
                         use_examples=False, pronoun_config=config_to_dict()))

    def test_suggestions_match_words(self):
        texts = {1: "Em đi.", 2: "Tôi đứng.", 3: "Atôix."}
        notes = list(stage4.suggestions(101, texts, texts | {1: "Tôi đi."}))
        self.assertEqual(len(notes), 1)
        self.assertIn("[101-2]", notes[0])
