import json
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

from src.STAGE2_FINE_TUNE_MODEL.evaluation.result_archive import export_results


class ResultArchive(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.destination = self.root / "review.zip"

    def run_folder(self, name, with_chapters=False):
        directory = self.root / name
        directory.mkdir()
        hashes = {"val.jsonl": "test"}
        report = {"bundle_sha256": hashes, "eval": {"unlabeled": {"n_samples": 1}}}
        if with_chapters:
            report["new_chapters"] = {"n_samples": 1}
        (directory / "bundle_manifest.json").write_text(json.dumps({"sha256": hashes}))
        (directory / "results.json").write_text(json.dumps(report))
        (directory / "samples.jsonl").write_text('{"set":"unlabeled"}\n')
        (directory / "new_chapters.jsonl").write_text('{"chapter":106}\n')
        (directory / "adapter").mkdir()
        (directory / "adapter" / "adapter_model.safetensors").touch()
        (directory / "optimizer.pt").touch()
        return directory

    def test_single_run_excludes_stale_chapters_and_model_files(self):
        run = self.run_folder("train")
        export_results(self.destination, [run])
        with ZipFile(self.destination) as archive:
            self.assertCountEqual(archive.namelist(), ["bundle_manifest.json", "results.json", "samples.jsonl"])
        with self.assertRaises(FileExistsError):
            export_results(self.destination, [run])

    def test_pair_has_separate_inputs_and_report(self):
        runs = [self.run_folder(name, True) for name in ("baseline", "candidate")]
        export_results(self.destination, runs, comparison="report", adapters={"revision": "abc"})
        with ZipFile(self.destination) as archive:
            self.assertEqual(len(archive.namelist()), 10)
            self.assertEqual(archive.read("paired.md"), b"report")
            self.assertEqual(json.loads(archive.read("adapters.json"))["revision"], "abc")
            for directory in runs:
                self.assertIn(f"{directory.name}/new_chapters.jsonl", archive.namelist())

    def test_incomplete_or_mismatched_run_is_rejected(self):
        for filename, data in (("samples.jsonl", ""), ("bundle_manifest.json", "{}"), ("new_chapters.jsonl", "")):
            with self.subTest(filename=filename):
                run = self.run_folder(filename, True)
                (run / filename).write_text(data)
                with self.assertRaises(ValueError):
                    export_results(self.destination, [run])
                self.assertFalse(self.destination.exists())
