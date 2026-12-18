"""Export from synthetic paragraphs only. No live database or tokenizer downloads."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

STAGE1 = Path(__file__).resolve().parents[2] / "src" / "STAGE1_PREPARE_DATA_TRAIN"
sys.path.insert(0, str(STAGE1))
import stage1
import step12_export as E
from pipeline import bundle_export as B
from test_step12_export import auto_paras, hand_paras, make_world


class BundleExport(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.dest = root / "export"
        self.run = root / "runs" / "R1"
        self.cfg = dict(out_dir=self.dest, val="2", scope="chapter", styles="both",
                        model="gemma-4-e4b", tokenizer=None, max_pron_lines=4)
        self.world = make_world()
        self.world["paras"] = {1: hand_paras(1, 4), 2: hand_paras(2, 2), 3: auto_paras(3, 3)}
        self.conn = Mock()
        self.cur = self.conn.cursor.return_value
        self.cur.execute.return_value = self.cur
        self.cur.fetchall.return_value = []
        self.cur.fetchone.return_value = ('Test', 'local')
        self.enterContext(patch.object(stage1, "connect", return_value=self.conn))
        self.enterContext(patch.object(E, "get_book_id", return_value=1))
        self.enterContext(patch.object(E, "load_world", return_value=self.world))

    def export(self, apply=False, reviewed=False, **kwargs):
        return B.export_bundle(self.cfg, self.run, apply=apply, include_reviewed=reviewed, **kwargs)

    def test_export_resume_requires_same_plan(self):
        plan = self.export()["plan"]
        self.cur.fetchone.return_value = ("AnotherDB", "local")
        with self.assertRaisesRegex(ValueError, "SQL"):
            self.export(True, expected=plan)
        self.cur.fetchone.return_value = ("Test", "local")
        plan["digest"] = "wrong"
        with self.assertRaisesRegex(ValueError, "bundle"):
            self.export(True, expected=plan)
        self.assertFalse(self.dest.exists())

    def test_preview_does_not_publish_or_claim_measurement(self):
        before = E.S10.DEFAULT
        result = self.export()
        self.assertIsNone(result["bundle"])
        self.assertFalse(self.dest.exists())
        self.assertIn("chưa đo", str(result["metrics"]))
        self.assertIs(E.S10.DEFAULT, before)
        self.conn.close.assert_called_once()

    def test_versioned_publication_matches_legacy_and_stage2_loader(self):
        import train_utils
        self.cfg.update(recent_paragraphs=36, reorder_only_when_truncated=True)
        first = self.export(apply=True)
        dest = Path(first["bundle"])
        self.assertEqual(dest, self.dest / "drive_bundle")
        self.assertEqual({p.name for p in dest.iterdir()}, {
            "manifest.json", "prompt_template.py", "para_mode.py", "train_utils.py", "pronoun_qa.py",
            "train.jsonl", "val.jsonl", "val_labeled.jsonl"})
        manifest, train, val = train_utils.load_bundle(dest)
        labeled = train_utils.load_val_labeled(dest)
        self.assertFalse(train_utils.validate_records(train + val + labeled))
        self.assertEqual(manifest["pronoun_config"]["max_lines"], 4)
        self.assertEqual(manifest["pronoun_config"]["recent_paragraphs"], 36)
        self.assertTrue(manifest["pronoun_config"]["reorder_only_when_truncated"])
        with patch.object(E.S10, "DEFAULT", E.S10.config_from_dict(manifest["pronoun_config"])):
            legacy, _ = E.build_all(self.world, E.parse_val("2"), ("labeled", "unlabeled"), "chapter")
        self.assertEqual(dict(train=train, val=val, val_labeled=labeled), legacy)
        self.export(apply=True)
        versions = list((self.dest / "versions").iterdir())
        self.assertEqual(len(versions), 2)
        self.assertTrue(all((p / "drive_bundle" / "manifest.json").exists() for p in versions))
        self.assertEqual(len(list((self.dest / "versions").glob("*/previous/train.jsonl"))), 1)

    def test_failed_swap_restores_previous(self):
        old = self.dest / "drive_bundle"
        old.mkdir(parents=True)
        (old / "old").touch()
        rename = Path.rename

        def fail_once(src, target):
            if target == old and src.name != "previous":
                raise OSError("swap")
            return rename(src, target)

        with patch.object(Path, "rename", fail_once), self.assertRaisesRegex(OSError, "swap"):
            self.export(apply=True)
        self.assertTrue((old / "old").exists())

    def test_reject_seed_directory(self):
        self.cfg.update(seed_dir=self.dest, out_dir=self.dest / "exports")
        with self.assertRaisesRegex(ValueError, "seed"):
            self.export(True)
        self.assertFalse(self.dest.exists())

    def test_corrupt_template_does_not_replace_bundle(self):
        old = self.dest / "drive_bundle"
        old.mkdir(parents=True)
        (old / "old").touch()
        write = E.write_files

        def corrupt(version, *args):
            write(version, *args)
            (version / "drive_bundle" / "prompt_template.py").write_bytes(b"corrupt")

        with patch.object(E, "write_files", corrupt), self.assertRaisesRegex(ValueError, "SHA-256"):
            self.export(True)
        self.assertTrue((old / "old").exists())

    def test_missing_review_schema_blocks_even_with_skip_check(self):
        with self.assertRaisesRegex(ValueError, "sql/stage4_review.sql"):
            self.export(apply=True, reviewed=True, skip_check=True)
        self.cur.fetchall.return_value = [("ChapterReviewProgress", "ChapterId")]
        with self.assertRaisesRegex(ValueError, "PromptSettings.*sql/stage4_review.sql"):
            self.export(apply=True, reviewed=True, skip_check=True)
        self.assertFalse(self.dest.exists())

    def test_only_finalized_review_can_enter_train(self):
        self.cur.fetchall.return_value = [(table, name) for table, names in E.REVIEW_COLUMNS.items() for name in names]
        for p in self.world["paras"][3]:
            p.update(target="MACHINE DRAFT " * 10)
        settings = dict(use_prev=True, use_examples=True, scope="chapter")
        rows = {i: dict(status="accepted", text="approved", error_type=None) for i in (1, 2, 3)}
        reviews = {3: dict(paragraphs=rows, prompt_settings=settings)}
        store = Mock()
        store.managed_chapters.return_value = [(3, 103, "done")]
        store.load_reviewed_chapters.return_value = reviews
        with patch.dict(sys.modules, review_store=store):
            for include, limit, expected in [(False, None, 0), (True, 0, 0), (True, 1, 1)]:
                path = Path(self.export(True, include, review_limit=limit)["bundle"])
                text = (path / "train.jsonl").read_text(encoding="utf-8")
                self.assertNotIn("MACHINE DRAFT", text)
                records = [json.loads(line) for line in text.splitlines()]
                self.assertEqual([r["target"] for r in records if r["chapter"] == 3], [["approved"] * 3] * expected)
                self.assertNotIn(2, {r["chapter"] for r in records})
            store.managed_chapters.return_value = [(3, 103, "in_progress")]
            store.load_reviewed_chapters.return_value = {}
            path = Path(self.export(True, True)["bundle"])
            self.assertNotIn("MACHINE DRAFT", (path / "train.jsonl").read_text(encoding="utf-8"))

    def test_bad_record_or_retrieved_example_blocks_publication(self):
        out, stats = E.build_all(self.world, E.parse_val("2"), ("unlabeled",), "chapter")
        with patch.object(E, "build_all", return_value=(out, stats)):
            stats["example_leak"] = 1
            with self.assertRaisesRegex(ValueError, "val"):
                self.export(True, skip_check=True)
            stats["example_leak"] = 0
            out["train"][0]["chapter"] = 2
            with self.assertRaisesRegex(ValueError, "val"):
                self.export(True, skip_check=True)
        self.assertFalse(self.dest.exists())

    def test_measures_gemma_without_changing_shared_template(self):
        original = E.PT.build_train_text
        tok = Mock(tokenizer=None)
        tok.apply_chat_template.return_value = "<bos><|turn>model\n"
        tok.return_value = {"input_ids": list(range(20))}
        loader = Mock()
        loader.from_pretrained.return_value = tok
        self.cfg.update(tokenizer="local", max_seq=19)
        with patch.dict(sys.modules, transformers=SimpleNamespace(AutoTokenizer=loader)):
            result = self.export()
        self.assertIn(20, result["metrics"].values())
        self.assertTrue(any("19" in msg for msg in result["warnings"]))
        self.assertIs(E.PT.build_train_text, original)
        for call in tok.call_args_list:
            self.assertTrue(call.args[0].endswith("<turn|>"))
            self.assertFalse(call.kwargs["add_special_tokens"])
        self.assertFalse(tok.apply_chat_template.call_args.kwargs["enable_thinking"])

    def test_model_specific_chat_and_end_markers(self):
        out, _ = E.build_all(self.world, E.parse_val("2"), ("unlabeled",), "chapter")
        tok = Mock(tokenizer=None)
        tok.return_value = {"input_ids": [1, 2, 3]}
        for model, prompt, end, role in (
            ("gemma-3-4b", "<start_of_turn>model\n", "<end_of_turn>", "user"),
            ("qwen3-4b", "<|im_start|>assistant\n", "<|im_end|>", "system"),
        ):
            tok.apply_chat_template.return_value = prompt
            _, lengths = E.lengths(out["train"][:1], tok, model=model)
            self.assertEqual(lengths, [3])
            self.assertTrue(tok.call_args.args[0].endswith(end))
            self.assertEqual(tok.apply_chat_template.call_args.args[0][0]["role"], role)
        with self.assertRaisesRegex(ValueError, "Gemma 4"):
            E.lengths(out["train"][:1], tok, model="gemma-4-e4b")


if __name__ == "__main__":
    unittest.main()
