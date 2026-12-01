"""Test cho s3_run (định danh lần chạy). Chạy trong src/STAGE3_TRANSLATE/tests_s3:  python test_s3_run.py"""
import _paths  # noqa: F401  (phải đứng TRƯỚC các import s3_*)
import json
import os
import tempfile
import unittest

import s3_run as R


def identity(**over):
    base = dict(preset="gemma-3-4b", family="gemma3", base_model="unsloth/gemma-3-4b-it-unsloth-bnb-4bit", template_version="v2",
                template_sha256="t" * 64, para_mode_sha256="p" * 64, adapter_digest="a" * 64,
                config={"max_seq": 4096, "ban_cjk": False, "max_calls": 7, "budget": {"train_sha256": "x", "factor": 1.15}})
    base.update(over)
    return R.build_identity(**base)


def make_adapter(d, weights=b"W" * 100, config=b"{}", extra=True):
    with open(os.path.join(d, "adapter_model.safetensors"), "wb") as f:
        f.write(weights)
    with open(os.path.join(d, "adapter_config.json"), "wb") as f:
        f.write(config)
    if extra:
        with open(os.path.join(d, "tokenizer.json"), "wb") as f:
            f.write(b"unrelated")
    return d


class Canonical(unittest.TestCase):
    def test_key_order_and_unicode_do_not_matter(self):
        a = {"b": 1, "a": {"y": [1, 2], "x": "Cẩm Nang"}}
        b = {"a": {"x": "Cẩm Nang", "y": [1, 2]}, "b": 1}
        self.assertEqual(R.canonical_json(a), R.canonical_json(b))
        self.assertIn("Cẩm Nang", R.canonical_json(a))                         # không escape \uXXXX
        self.assertNotEqual(R.canonical_json({"a": 1}), R.canonical_json({"a": 2}))

    def test_sets_and_dataclasses_are_stable(self):
        from dataclasses import dataclass

        @dataclass(frozen=True)
        class Cfg:
            allow: frozenset = frozenset({"b", "a"})
        self.assertEqual(R.canonical_json(Cfg()), '{"allow":["a","b"]}')
        self.assertEqual(R.canonical_json({"s": {"z", "a"}}), '{"s":["a","z"]}')


class Fingerprint(unittest.TestCase):
    def test_same_identity_same_fingerprint(self):
        self.assertEqual(R.fingerprint(identity()), R.fingerprint(identity()))
        self.assertEqual(len(R.fingerprint(identity())), 32)

    def test_every_field_changes_the_fingerprint(self):
        base = R.fingerprint(identity())
        for field, value in (("preset", "qwen3-4b"), ("family", "qwen3"), ("base_model", "other"), ("template_version", "v3"),
                             ("template_sha256", "0" * 64), ("para_mode_sha256", "0" * 64), ("adapter_digest", "0" * 64)):
            self.assertNotEqual(R.fingerprint(identity(**{field: value})), base, field)
        self.assertNotEqual(R.fingerprint(identity(config={"max_seq": 2048})), base)

    def test_diff_identity_names_the_fields(self):
        a, b = identity(), identity(adapter_digest="0" * 64, config={"max_seq": 2048, "ban_cjk": False, "max_calls": 7,
                                                                      "budget": {"train_sha256": "x", "factor": 1.15}})
        self.assertEqual(R.diff_identity(a, b), ["adapter_digest", "config.max_seq"])


class AdapterDigest(unittest.TestCase):
    def test_depends_on_weights_and_config_not_on_folder_name_or_other_files(self):
        d1, d2 = make_adapter(tempfile.mkdtemp()), make_adapter(tempfile.mkdtemp(), extra=False)
        self.assertEqual(R.adapter_digest(d1), R.adapter_digest(d2))                  # tên thư mục và file khác không ảnh hưởng
        self.assertNotEqual(R.adapter_digest(d1), R.adapter_digest(make_adapter(tempfile.mkdtemp(), weights=b"X" * 100)))
        self.assertNotEqual(R.adapter_digest(d1), R.adapter_digest(make_adapter(tempfile.mkdtemp(), config=b'{"r": 16}')))

    def test_missing_adapter_is_an_error(self):
        with self.assertRaises(FileNotFoundError):
            R.adapter_digest(os.path.join(tempfile.mkdtemp(), "none"))
        d = tempfile.mkdtemp()
        with open(os.path.join(d, "adapter_config.json"), "w") as f:
            f.write("{}")
        with self.assertRaises(FileNotFoundError):
            R.adapter_digest(d)

    def test_bin_weights_are_accepted(self):
        d = tempfile.mkdtemp()
        with open(os.path.join(d, "adapter_model.bin"), "wb") as f:
            f.write(b"B")
        self.assertEqual(len(R.adapter_digest(d)), 64)


class Manifest(unittest.TestCase):
    def test_new_run_writes_manifest_with_run_id_from_folder_name(self):
        d = os.path.join(tempfile.mkdtemp(), "lan_02")
        m = R.setup_run(d, identity(), now="2026-11-29 10:00:00")
        self.assertEqual((m["run_id"], m["run_fingerprint"]), ("lan_02", R.fingerprint(identity())))
        with open(os.path.join(d, "run_manifest.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["identity"]["adapter_digest"], "a" * 64)

    def test_same_identity_resumes_and_keeps_run_id(self):
        d = os.path.join(tempfile.mkdtemp(), "lan_02")
        R.setup_run(d, identity(), run_id="ten-tay")
        self.assertEqual(R.setup_run(d, identity())["run_id"], "ten-tay")

    def test_different_identity_is_refused_with_the_differences(self):
        d = os.path.join(tempfile.mkdtemp(), "lan_02")
        R.setup_run(d, identity())
        with self.assertRaises(R.RunMismatch) as cm:
            R.setup_run(d, identity(adapter_digest="0" * 64))
        self.assertIn("adapter_digest", str(cm.exception))
        self.assertIn("THƯ MỤC MỚI", str(cm.exception))

    def test_existing_legacy_history_is_not_enabled_for_a_new_run(self):
        d = os.path.join(tempfile.mkdtemp(), "r")
        self.assertNotIn("trust_legacy", R.setup_run(d, identity()))

    def test_same_fingerprint_cannot_rename_an_existing_run(self):
        with tempfile.TemporaryDirectory() as d:
            R.setup_run(d, identity(), run_id="first")
            with self.assertRaises(R.RunMismatch):
                R.setup_run(d, identity(), run_id="second")

    def test_corrupt_manifest_is_not_overwritten(self):
        d = tempfile.mkdtemp()
        with open(os.path.join(d, "run_manifest.json"), "w") as f:
            f.write("{không phải json")
        with self.assertRaises(R.RunMismatch):
            R.setup_run(d, identity())
        with open(os.path.join(d, "run_manifest.json")) as f:
            self.assertEqual(f.read(), "{không phải json")

    def test_manifest_write_is_atomic(self):
        d = os.path.join(tempfile.mkdtemp(), "r")
        R.setup_run(d, identity())
        self.assertEqual(sorted(os.listdir(d)), ["run_manifest.json"])               # không còn .tmp


class Expected(unittest.TestCase):
    @staticmethod
    def row(run_id="a", fp="fingerprint-a", **extra):
        return dict(chunk_id="c", chapter=1, run_id=run_id, run_fingerprint=fp, **extra)

    def test_manifest_selects_exact_pair_and_multiple_manifests_require_a_choice(self):
        with tempfile.TemporaryDirectory() as d:
            a, b = (os.path.join(d, n) for n in ("a", "b"))
            manifest = R.setup_run(a, identity())
            manifest_b = R.setup_run(b, identity())
            fp = manifest["run_fingerprint"]
            self.assertEqual(R.choose_run([("f", self.row("b", fp))], [a]), (("a", fp), "manifest", manifest))
            with self.assertRaises(R.RunMismatch):
                R.choose_run([], [a, b])
            self.assertEqual(R.choose_run([], [a, b], run_id="b"), (("b", fp), "manifest", manifest_b))

    def test_without_manifest_does_not_choose_majority(self):
        records = [("f", self.row()), ("f", self.row()), ("f", self.row(fp="fingerprint-b", written_at="2026-11-30T12:00:00Z"))]
        with self.assertRaisesRegex(R.RunMismatch, r"(?s)--run.*fingerprint-a.*fingerprint-b.*2026-11-30"):
            R.choose_run(records, [], allow_unmanifested=True)
        self.assertEqual(R.choose_run(records, [], run_id="a", fingerprint="fingerprint-b"), (("a", "fingerprint-b"), "flags", None))
        with self.assertRaises(R.RunMismatch):
            R.choose_run(records[:1], [])
        self.assertEqual(R.choose_run(records[:1], [], allow_unmanifested=True), (("a", "fingerprint-a"), "rows", None))

    def test_legacy_only_and_contradictory_legacy(self):
        legacy = self.row(fp=None)
        self.assertEqual(R.choose_run([("f", legacy)], [], allow_unmanifested=True), (None, "legacy", None))
        with self.assertRaises(R.RunMismatch):
            R.choose_run([("f", legacy), ("f", self.row(run_id="b", fp=None))], [], allow_unmanifested=True)

    def test_foreign_and_legacy_rows_cannot_hide_selected_row(self):
        selected = self.row(output="selected")
        result = R.select_rows([("f", selected), ("f", self.row("b")), ("f", self.row(fp=None))],
                               ("a", "fingerprint-a"), trust_legacy=True)
        self.assertEqual(result.rows, {"c": selected})
        self.assertEqual(result.ignored["other_run"], 1)

    def test_last_in_file_then_compare_across_files(self):
        old, latest = self.row(output="old"), self.row(output="new")
        copies = [("a", old), ("a", latest), ("b", latest)]
        self.assertEqual(R.select_rows(copies, ("a", "fingerprint-a")).rows, {"c": latest})
        with self.assertRaisesRegex(R.RunMismatch, r"c.*a.*b"):
            R.select_rows(copies + [("b", old)], ("a", "fingerprint-a"))
        selected = R.select_rows(copies + [("b", old)], ("a", "fingerprint-a"), preview=True)
        self.assertEqual(set(selected.rows), {"c"})
        self.assertEqual(len(selected.warnings), 1)


if __name__ == "__main__":
    unittest.main()
