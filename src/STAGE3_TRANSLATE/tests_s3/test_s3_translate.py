"""Test cho phần không cần GPU của s3_translate và s3_model. Chạy trong src/STAGE3_TRANSLATE/tests_s3:  python test_s3_translate.py"""
import _paths  # noqa: F401  (phải đứng TRƯỚC các import s3_*)
import json
import os
import tempfile
import unittest
from pathlib import Path

import s3_common as C
import s3_model as M
import s3_run as R
import s3_translate as T
import test_s3_export_pending as X

import para_mode as PM
import prompt_template as PT
import s3_export_pending as E


def bundle():
    return {"template_version": PT.TEMPLATE_VERSION, "template_sha256": C.sha256_file(PT.__file__),
            "para_mode_sha256": C.sha256_file(PM.__file__), "pronoun_config": E.S10.config_to_dict(), "scope": "chapter",
            "sha256": {"train.jsonl": "a" * 64}}


def adapter_evidence(directory, model="gemma-3-4b"):
    from model_adapter import PRESETS
    preset = PRESETS[model]
    with open(os.path.join(directory, "adapter_config.json"), "w", encoding="utf-8") as f:
        json.dump({"base_model_name_or_path": preset["name"], "peft_type": "LORA"}, f)
    files = {}
    digest = R.adapter_digest(directory, file_hashes=files)
    return dict(preset=preset, adapter_dir=directory, adapter_files=files, adapter_digest=digest), {
        "template_version": PT.TEMPLATE_VERSION, "family": preset["family"], "hf_name": preset["name"],
        "bundle_sha256": bundle()["sha256"], "adapter_sha256": files["adapter_model.safetensors"],
    }


class CheckInputs(unittest.TestCase):
    def setUp(self):
        import test_s3_run as TR
        self.dir = tempfile.mkdtemp()
        self.args, self.results = adapter_evidence(TR.make_adapter(tempfile.mkdtemp()))
        E.apply_pronoun_config({"max_lines": 32})
        recs = E.build_pending_records(X.make_world(), 2)
        self.path, self.man = E.write_pending(self.dir, recs, 2, bundle(), [], True)

    def check(self, bman=None, results=None, **extra):
        return T.check_inputs(self.path, bundle() if bman is None else bman, self.results if results is None else results,
                              **self.args, **extra)

    def test_matching_inputs_pass(self):
        self.assertEqual(self.check(), [])

    def test_old_manifest_matches_legacy_ordering(self):
        b = bundle()
        del b["pronoun_config"]["reorder_only_when_truncated"]
        self.assertEqual(self.check(b), [])
        b["pronoun_config"]["reorder_only_when_truncated"] = True
        with self.assertRaisesRegex(C.CompatError, "pronoun_config"):
            self.check(b)

    def test_gemma4_passes_strict_with_its_own_metadata_only(self):
        args, results = adapter_evidence(self.args["adapter_dir"], "gemma-4-e4b")
        results["base_model"] = "gemma-4-e4b"
        self.assertEqual(T.check_inputs(self.path, bundle(), results, **args), [])
        with self.assertRaisesRegex(C.CompatError, "adapter_results.family"):
            T.check_inputs(self.path, bundle(), self.results, **args)

    def test_different_pronoun_config_is_refused_in_both_modes(self):
        b = bundle()
        b["pronoun_config"] = dict(b["pronoun_config"], max_lines=8)
        for mode in ("strict", "experimental"):
            with self.assertRaisesRegex(C.CompatError, "pronoun_config"):
                self.check(b, compat_mode=mode)

    def test_edited_pending_file_is_refused(self):
        with open(self.path, "a", encoding="utf-8") as f:
            f.write("\n")
        with self.assertRaises(C.CompatError):
            self.check()

    def test_pending_built_with_other_template_is_refused(self):
        mp = os.path.join(self.dir, "manifest_pending_ch2.json")
        m = json.load(open(mp, encoding="utf-8"))
        m["template_sha256"] = "0" * 64
        json.dump(m, open(mp, "w", encoding="utf-8"))
        with self.assertRaises(C.CompatError):
            self.check()

    def test_missing_pending_manifest_requires_override(self):
        os.remove(os.path.join(self.dir, "manifest_pending_ch2.json"))
        with self.assertRaisesRegex(C.CompatError, "manifest_pending"):
            self.check()
        self.assertTrue(any("manifest_pending" in w for w in self.check(compat_mode="experimental")))

    def test_override_refuses_conflicting_evidence(self):
        for field, value in (("family", "qwen3"), ("hf_name", "other"), ("adapter_sha256", "b" * 64)):
            with self.subTest(field=field), self.assertRaisesRegex(C.CompatError, field):
                self.check(results=dict(self.results, **{field: value}), compat_mode="experimental")
        with self.assertRaisesRegex(C.CompatError, "train.jsonl"):
            self.check(train_sha256="b" * 64, compat_mode="experimental")

    def test_pending_hash_mismatch_cannot_hide_behind_missing_bundle_hash(self):
        manifest_path = os.path.join(self.dir, "manifest_pending_ch2.json")
        wrong = dict(self.man, template_sha256="b" * 64)
        with open(manifest_path, "w", encoding="utf-8") as f:
            json.dump(wrong, f)
        incomplete = bundle()
        del incomplete["template_sha256"]
        with self.assertRaises(C.CompatError):
            self.check(incomplete, compat_mode="experimental")

    def test_false_digest_is_not_valid_evidence(self):
        manifest_path = os.path.join(self.dir, "manifest_pending_ch2.json")
        with open(manifest_path, "w", encoding="utf-8") as f:
            json.dump(dict(self.man, para_mode_sha256=False), f)
        for mode in ("strict", "experimental"):
            with self.subTest(mode=mode), self.assertRaisesRegex(C.CompatError, "para_mode_sha256"):
                self.check(dict(bundle(), para_mode_sha256=False), compat_mode=mode)

    def test_compatible_alternate_bundle_requires_training_manifest(self):
        original = dict(bundle(), sha256={"train.jsonl": "b" * 64})
        results = dict(self.results, bundle_sha256=original["sha256"])
        with self.assertRaisesRegex(C.CompatError, "adapter-bundle-manifest"):
            self.check(results=results)
        self.assertEqual(self.check(results=results, adapter_bundle_manifest=original, train_sha256="a" * 64), [])
        with self.assertRaises(C.CompatError):
            self.check(results=results, adapter_bundle_manifest=dict(original, para_mode_sha256="c" * 64))


class RunIdentity(unittest.TestCase):
    """S3-01 ở s3_translate: định danh lần chạy được tính TRƯỚC khi nạp model."""

    def setUp(self):
        import contextlib
        import io
        import test_s3_run as TR
        self.TR, self.contextlib, self.io = TR, contextlib, io
        self.d = tempfile.mkdtemp()
        self.adapter = os.path.join(self.d, "adapter")
        os.makedirs(self.adapter)
        TR.make_adapter(self.adapter)
        self.pending = os.path.join(self.d, "prepare")
        recs = E.build_pending_records(X.make_world(), 2)
        E.apply_pronoun_config({"max_lines": 32})
        E.write_pending(self.pending, recs, 2, bundle(), [], True)
        self.bundle = os.path.join(self.d, "manifest.json")
        with open(self.bundle, "w", encoding="utf-8") as f:
            json.dump(bundle(), f)
        self.run_dir = os.path.join(self.d, "runs", "lan_02")
        self._orig = M.load_model

        def stop(*a, **k):
            raise RuntimeError("đã tới bước nạp model")
        M.load_model = stop

    def tearDown(self):
        M.load_model = self._orig

    def argv(self, *extra, adapter=None):
        directory = adapter or self.adapter
        args = ["--pending", self.pending, "--out-dir", self.run_dir, "--adapter-dir", directory, "--model", "gemma-3-4b",
                "--bundle-manifest", self.bundle]
        if os.path.isdir(directory):
            path = os.path.join(directory, "results.json")
            if not os.path.exists(path):
                _, evidence = adapter_evidence(directory)
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(evidence, f)
            args.extend(("--adapter-results", path))
        return args + list(extra)

    def test_strict_refuses_missing_evidence_before_model_load(self):
        self.argv()
        for path, field in ((self.bundle, "para_mode_sha256"), (self.bundle, "pronoun_config"),
                            (self.bundle, "template_sha256")):
            with self.subTest(field=field):
                with open(path, encoding="utf-8") as f:
                    value = json.load(f)
                incomplete = dict(value)
                del incomplete[field]
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(incomplete, f)
                rc, report = self.main()
                self.assertEqual(rc, 2)
                self.assertIn(field, report)
                self.assertFalse(os.path.exists(self.run_dir))
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(value, f)
        rc, report = self.main("--adapter-results", "")
        self.assertEqual(rc, 2)
        self.assertIn("adapter-results", report)
        self.assertFalse(os.path.exists(self.run_dir))

    def test_strict_without_training_hash_reaches_model_and_keeps_run_digest(self):
        results_path = Path(self.argv()[-1])
        results = json.loads(results_path.read_bytes())
        del results["adapter_sha256"]
        results_path.write_text(json.dumps(results), encoding="utf-8")

        self.assertEqual(self.main()[0], "đã tới bước nạp model")
        manifest = R.load_manifest(self.run_dir)
        self.assertEqual(manifest["identity"]["compat_mode"], "strict")
        self.assertEqual(manifest["identity"]["adapter_digest"], R.adapter_digest(self.adapter))
        self.assertEqual(manifest["identity"]["adapter_evidence"], "unverified")
        self.assertEqual(manifest["compatibility"]["adapter_evidence"], "unverified")
        self.assertEqual(manifest["compatibility"]["missing"], [])

    def test_experimental_run_records_reason_and_can_resume(self):
        from unittest.mock import Mock, patch
        E.export_chapters(X.make_world(), [2], self.pending, bundle(), titles={2: "A Guide"})
        info = {"preset": "gemma-3-4b", "family": "gemma3"}
        generate = Mock(side_effect=lambda rec, _: ("\n".join(f"[{p['id']}] Câu dịch" for p in rec["paras"]), {}))
        args = ("--adapter-results", "", "--compat-override", "thiếu metadata adapter")
        with patch.object(M, "load_model", return_value=(None, None, info)), patch.object(M, "make_generate", return_value=generate), \
                patch.object(M, "hw_info", return_value={}):
            self.assertEqual(self.main(*args)[0], 0)
            calls = generate.call_count
            self.assertEqual(self.main(*args)[0], 0)
            self.assertEqual(generate.call_count, calls)
        manifest = R.load_manifest(self.run_dir)
        self.assertEqual(manifest["identity"]["compat_mode"], "experimental")
        self.assertIn("--adapter-results", manifest["compatibility"]["missing"])
        for kind in ("chunks", "titles"):
            path = os.path.join(self.run_dir, f"translated_{kind}_ch2.jsonl")
            rows = C.read_jsonl(path)
            self.assertEqual((rows[0]["compat_mode"], rows[0]["compat_override_reason"]), ("experimental", "thiếu metadata adapter"))
        strict, report = self.main()
        self.assertEqual(strict, 2)
        self.assertIn("compat_mode", report)

    def test_title_from_stale_export_is_not_auto_selected(self):
        E.export_chapters(X.make_world(), [2], self.pending, bundle(), titles={2: "A Guide"})
        title = os.path.join(self.pending, "pending_titles_ch2.jsonl")
        with open(title, "ab") as f:
            f.write(b"\n")
        with self.subTest("edited"):
            self.assertEqual(self.main()[0], 2)
            self.assertFalse(os.path.exists(self.run_dir))
        os.unlink(title)
        self.assertEqual(self.main()[0], 2)
        E.export_chapters(X.make_world(), [2], self.pending, bundle(), titles={2: "A Guide"})
        E.export_chapters(X.make_world(), [2], self.pending, bundle(), titles={2: "A Guide"}, with_titles=False)
        self.assertNotIn(title, T.expand_pending([self.pending]))
        self.assertEqual(self.main()[0], "đã tới bước nạp model")

    def main(self, *extra, **kw):
        buf = self.io.StringIO()
        with self.contextlib.redirect_stdout(buf):
            try:
                rc = T.main(self.argv(*extra, **kw))
            except RuntimeError as e:
                rc = str(e)
        return rc, buf.getvalue()

    def test_manifest_is_written_before_the_model_is_loaded(self):
        rc, out = self.main()
        self.assertEqual(rc, "đã tới bước nạp model")
        m = R.load_manifest(self.run_dir)
        self.assertEqual(m["run_id"], "lan_02")
        self.assertEqual(m["identity"]["adapter_digest"], R.adapter_digest(self.adapter))
        self.assertEqual(m["adapter_sha256"], C.sha256_file(os.path.join(self.adapter, "adapter_model.safetensors")))
        self.assertIn("run_id=lan_02", out)

    def test_same_run_dir_with_a_different_adapter_stops_before_loading(self):
        self.main()
        other = self.TR.make_adapter(tempfile.mkdtemp(), weights=b"KHAC" * 30)
        rc, out = self.main(adapter=other)
        self.assertEqual(rc, 2)
        self.assertIn("adapter_digest", out)
        self.assertIn("THƯ MỤC MỚI", out)

    def test_changed_config_also_stops(self):
        self.main()
        rc, out = self.main("--max-seq", "2048")
        self.assertEqual(rc, 2)
        self.assertIn("config.max_seq", out)

    def test_new_run_dir_with_the_other_adapter_is_fine(self):
        self.main()
        other = self.TR.make_adapter(tempfile.mkdtemp(), weights=b"KHAC" * 30)
        self.run_dir = os.path.join(self.d, "runs", "lan_03")
        rc, _ = self.main(adapter=other)
        self.assertEqual(rc, "đã tới bước nạp model")

    def test_missing_adapter_and_unknown_model(self):
        rc, out = self.main(adapter=os.path.join(self.d, "khong-co"))
        self.assertEqual(rc, 2)
        self.assertIn("không thấy thư mục adapter", out)
        with self.assertRaises(SystemExit):
            T.main(self.argv() + ["--model", "model-la"])

    def test_translation_does_not_offer_legacy_resume(self):
        with self.assertRaises(SystemExit):
            self.main("--trust-legacy")

    def test_cli_sync_copies_manifest_and_jsonl(self):
        from unittest.mock import patch
        sync_dir = os.path.join(self.d, "drive")
        fake_model = None, None, {"preset": "gemma-3-4b", "family": "gemma3"}
        with patch.object(M, "load_model", return_value=fake_model), patch.object(M, "make_generate"), patch.object(M, "hw_info", return_value={}):
            rc, _ = self.main("--sync-dir", sync_dir, "--limit", "0")
        self.assertEqual(rc, 0)
        self.assertEqual(R.load_manifest(sync_dir), R.load_manifest(self.run_dir))
        self.assertTrue(os.path.isfile(os.path.join(sync_dir, "translated_chunks_ch2.jsonl")))

    def test_sync_leaves_another_run_untouched(self):
        self.main()
        sync_dir = os.path.join(self.d, "drive")
        manifest = R.load_manifest(self.run_dir)
        R.setup_run(sync_dir, manifest["identity"], "other")
        path = os.path.join(self.run_dir, "translated_chunks_ch2.jsonl")
        dest = os.path.join(sync_dir, os.path.basename(path))
        with open(path, "w") as f:
            f.write("new")
        with open(dest, "w") as f:
            f.write("old")
        with self.assertRaises(R.RunMismatch):
            T.sync_result(path, sync_dir)
        with open(dest) as f:
            self.assertEqual(f.read(), "old")
        self.assertEqual(R.load_manifest(sync_dir)["run_id"], "other")

    def test_matching_destination_manifest_does_not_hide_foreign_jsonl(self):
        self.main()
        sync_dir = os.path.join(self.d, "drive")
        manifest = R.load_manifest(self.run_dir)
        R.setup_run(sync_dir, manifest["identity"], manifest["run_id"])
        path = os.path.join(self.run_dir, "translated_chunks_ch2.jsonl")
        dest = os.path.join(sync_dir, os.path.basename(path))
        row = dict(chunk_id="c", run_fingerprint=manifest["run_fingerprint"])
        with open(path, "w") as f:
            f.write(json.dumps(dict(row, run_id=manifest["run_id"])) + "\n")
        foreign = json.dumps(dict(row, run_id="other")) + "\n"
        with open(dest, "w") as f:
            f.write(foreign)
        with self.assertRaises(R.RunMismatch):
            T.sync_result(path, sync_dir)
        with open(dest) as f:
            self.assertEqual(f.read(), foreign)

    def test_sync_never_replaces_checkpoint_with_stale_or_divergent_history(self):
        self.main()
        manifest = R.load_manifest(self.run_dir)
        sync_dir = Path(self.d) / "drive"
        R.setup_run(sync_dir, manifest["identity"], manifest["run_id"])
        name = "translated_chunks_ch2.jsonl"
        path, dest = Path(self.run_dir) / name, sync_dir / name

        def line(i):
            row = dict(chunk_id=f"c{i}", run_id=manifest["run_id"], run_fingerprint=manifest["run_fingerprint"])
            return (json.dumps(row) + "\n").encode("utf-8")

        first_three = b"".join(line(i) for i in range(3))
        completed = first_three + b"".join(line(i) for i in range(3, 11))
        divergent = first_three + line(99) + completed[len(first_three):]
        for candidate in (first_three, divergent):
            with self.subTest(rows=candidate.count(b"\n")):
                path.write_bytes(candidate)
                dest.write_bytes(completed)
                with self.assertRaisesRegex(R.RunMismatch, "checkpoint"):
                    T.sync_result(path, sync_dir)
                self.assertEqual(dest.read_bytes(), completed)

        path.write_bytes(completed)
        for checkpoint in (first_three, first_three.rstrip(b"\n"), first_three + b'{"chunk_id": "\xe1'):
            with self.subTest(checkpoint=checkpoint[-24:]):
                dest.write_bytes(checkpoint)
                self.assertTrue(T.sync_result(path, sync_dir))
                self.assertEqual(dest.read_bytes(), completed)
        self.assertFalse(T.sync_result(path, sync_dir))

    def test_destination_is_claimed_before_manifest_copy(self):
        from unittest.mock import patch
        self.main()
        sync_dir = os.path.join(self.d, "drive")
        manifest = R.load_manifest(self.run_dir)
        other = os.path.join(self.d, "other")
        R.setup_run(other, manifest["identity"], "other")
        name = "translated_chunks_ch2.jsonl"
        path = os.path.join(self.run_dir, name)
        foreign = os.path.join(other, name)
        for source in (path, foreign):
            with open(source, "w") as f:
                f.write(os.path.basename(os.path.dirname(source)))
        copy = T.sync_copy

        def copy_with_overlap(source, destination, **kwargs):
            if source == R.manifest_path(self.run_dir):
                with self.assertRaises(R.RunMismatch):
                    T.sync_result(foreign, destination)
            return copy(source, destination, **kwargs)

        with patch.object(T, "sync_copy", side_effect=copy_with_overlap):
            self.assertTrue(T.sync_result(path, sync_dir))
        self.assertEqual(R.load_manifest(sync_dir)["run_id"], manifest["run_id"])

    def test_make_identity_reacts_to_weights_train_data_and_options(self):
        import model_adapter as MA
        from s3_engine import EngineConfig
        kw = dict(model_key="gemma-3-4b", preset=MA.PRESETS["gemma-3-4b"], adapter_dir=self.adapter, train_jsonl=None, max_seq=4096, ban_cjk=False,
                  engine_cfg=EngineConfig())
        base = R.fingerprint(T.make_identity(**kw))
        self.assertEqual(base, R.fingerprint(T.make_identity(**kw)))
        train = os.path.join(self.d, "train.jsonl")
        with open(train, "w") as f:
            f.write("{}\n")
        for change in (dict(train_jsonl=train), dict(max_seq=2048), dict(ban_cjk=True), dict(engine_cfg=EngineConfig(max_calls=3)),
                       dict(adapter_dir=self.TR.make_adapter(tempfile.mkdtemp(), weights=b"Z" * 9)),
                       dict(model_key="gemma-3-12b", preset=MA.PRESETS["gemma-3-12b"])):
            self.assertNotEqual(R.fingerprint(T.make_identity(**{**kw, **change})), base, list(change))


class ManyFiles(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        for ch in (100, 92, 9, 91):
            for name in (f"pending_chunks_ch{ch}.jsonl", f"manifest_pending_ch{ch}.json"):
                with open(os.path.join(self.d, name), "w") as f:
                    f.write("" if name.startswith("pending") else "{}")

    def test_directory_is_expanded_and_sorted_by_chapter_number(self):
        names = [os.path.basename(p) for p in T.expand_pending([self.d])]
        self.assertEqual(names, [f"pending_chunks_ch{c}.jsonl" for c in (9, 91, 92, 100)])   # 9 < 91 < 100, không theo chữ cái

    def test_glob_and_duplicates(self):
        got = T.expand_pending([os.path.join(self.d, "pending_chunks_ch9*.jsonl"), os.path.join(self.d, "pending_chunks_ch92.jsonl")])
        self.assertEqual([os.path.basename(p) for p in got], ["pending_chunks_ch9.jsonl", "pending_chunks_ch91.jsonl", "pending_chunks_ch92.jsonl"])

    def test_directory_also_expands_title_files_after_their_chapter(self):
        for ch in (91, 92):
            with open(os.path.join(self.d, f"pending_titles_ch{ch}.jsonl"), "w") as f:
                f.write("")
        names = [os.path.basename(p) for p in T.expand_pending([self.d])]
        self.assertEqual(names[:5], ["pending_chunks_ch9.jsonl", "pending_chunks_ch91.jsonl", "pending_titles_ch91.jsonl",
                                     "pending_chunks_ch92.jsonl", "pending_titles_ch92.jsonl"])

    def test_title_out_name_and_no_manifest_warning(self):
        self.assertEqual(T.out_path_for("/a/pending_titles_ch92.jsonl", out_dir="/o"), os.path.join("/o", "translated_titles_ch92.jsonl"))

    def test_nothing_found_is_an_error(self):
        with self.assertRaises(FileNotFoundError):
            T.expand_pending([os.path.join(self.d, "khong_co_*.jsonl")])
        with self.assertRaises(FileNotFoundError):
            T.expand_pending([os.path.join(self.d, "pending_chunks_ch5.jsonl")])

    def test_out_path(self):
        self.assertEqual(T.out_path_for("/a/pending_chunks_ch92.jsonl", out_dir="/o"), os.path.join("/o", "translated_chunks_ch92.jsonl"))
        self.assertEqual(T.out_path_for("/a/x.jsonl", out="/o/y.jsonl"), "/o/y.jsonl")
        self.assertEqual(T.out_path_for("/a/lạ.jsonl", out_dir="/o"), os.path.join("/o", "translated_lạ.jsonl"))


class SyncCopy(unittest.TestCase):
    def test_same_directory_is_a_noop(self):
        d = tempfile.mkdtemp()
        p = os.path.join(d, "t.jsonl")
        with open(p, "w") as f:
            f.write("x\n")
        self.assertFalse(T.sync_copy(p, d))
        with open(p) as f:
            self.assertEqual(f.read(), "x\n")

    def test_other_directory_gets_a_copy(self):
        d, d2 = tempfile.mkdtemp(), tempfile.mkdtemp()
        p = os.path.join(d, "t.jsonl")
        with open(p, "w") as f:
            f.write("x\n")
        self.assertTrue(T.sync_copy(p, os.path.join(d2, "sub")))
        with open(os.path.join(d2, "sub", "t.jsonl")) as f:
            self.assertEqual(f.read(), "x\n")


class Budget(unittest.TestCase):
    def test_budget_is_clamped(self):
        b = M.TokenBudget(ratio=2.0, margin=64, floor=128, cap=2048)
        self.assertEqual(b.max_new_tokens(10), 128)
        self.assertEqual(b.max_new_tokens(300), 664)
        self.assertEqual(b.max_new_tokens(5000), 2048)

    def test_measure_ratio_uses_percentile(self):
        recs = [{"style": "unlabeled", "paras": [{"id": "P1", "text": "a" * 30}], "target": ["x" * (30 + k)]} for k in range(100)]
        m = M.measure_ratio(recs, len, PT.render_target, q=99)
        self.assertEqual(m["n"], 100)
        self.assertGreater(m["ratio"], m["p50"])
        self.assertEqual(M.measure_ratio([], len, PT.render_target)["ratio"], None)

    def test_measure_ratio_can_filter_style(self):
        recs = [{"style": "labeled", "paras": [{"id": "P1", "text": "a"}], "target": ["b"]}]
        self.assertEqual(M.measure_ratio(recs, len, PT.render_target, only_style="unlabeled")["n"], 0)


if __name__ == "__main__":
    unittest.main()
