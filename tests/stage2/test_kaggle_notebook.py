import contextlib
import io
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock, patch


NOTEBOOK = (
    Path(__file__).resolve().parents[2]
    / "src/STAGE2_FINE_TUNE_MODEL/notebooks/train-gemma4-e4b.ipynb"
)
PACKAGE = "STAGE2_FINE_TUNE_MODEL"


class KaggleNotebookInputs(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.inputs = self.root / "input"
        self.owner = self.inputs / "datasets" / "vnchiendev"
        self.bundle = self.owner / "novel-bundle" / "drive_bundle"
        self.bundle.mkdir(parents=True)
        for name in ("manifest.json", "train.jsonl", "val.jsonl", "val_labeled.jsonl"):
            (self.bundle / name).touch()
        cells = json.loads(NOTEBOOK.read_text(encoding="utf-8"))["cells"]
        sources = ["".join(cell["source"]) for cell in cells if cell["cell_type"] == "code"]
        self.config = next(source for source in sources if "KAGGLE_INPUT = " in source)
        self.setup_code = next(source for source in sources if "def is_code_root" in source)
        self.run_code = sources[-1]

    def make_extracted_code(self, dataset):
        entry = dataset / PACKAGE / "stage2.py"
        entry.parent.mkdir(parents=True)
        entry.touch()
        registry = NOTEBOOK.parents[1] / "adapter_registry.json"
        (entry.parent / registry.name).write_bytes(registry.read_bytes())
        (dataset / "shared").mkdir()
        return entry

    def load_inputs(self, **overrides):
        namespace = {}
        exec(self.config, namespace)
        namespace.update(KAGGLE_INPUT=self.inputs, OUTPUT=self.root / "output", **overrides)
        with contextlib.redirect_stdout(io.StringIO()):
            exec(self.setup_code, namespace)
        return namespace

    def test_auto_detects_kaggle_extracted_code_and_bundle(self):
        entry = self.make_extracted_code(self.owner / "stage2_dataset")
        resolved = self.load_inputs()
        self.assertEqual(resolved["entry"], entry)
        self.assertEqual(resolved["BUNDLE"], self.bundle)

    def test_train_command_sets_only_evaluation_batch(self):
        self.make_extracted_code(self.owner / "stage2_dataset")
        namespace = self.load_inputs(MODE="train", INSTALL_GPU_DEPENDENCIES=False)
        with patch.dict(sys.modules, {"kaggle_secrets": Mock()}), patch("subprocess.run") as run:
            exec(self.run_code, namespace)
        command = run.call_args.args[0]
        self.assertEqual(command[command.index("--batch-size") + 1], "4")
        self.assertNotIn("--batch", command)
        self.assertTrue(command[command.index("--review-zip") + 1].endswith(".zip"))

    def test_compare_passes_two_adapters_to_read_only_evaluation(self):
        entry = self.make_extracted_code(self.owner / "stage2_dataset")
        namespace = self.load_inputs(MODE="compare", INSTALL_GPU_DEPENDENCIES=False)
        module = Mock()
        modules = {"kaggle_secrets": Mock(), "STAGE2_FINE_TUNE_MODEL.evaluation.compare_adapters": module}
        with patch.dict(sys.modules, modules), patch.object(sys, "path", sys.path.copy()), patch("subprocess.run") as run:
            exec(self.run_code, namespace)
        run.assert_not_called()
        args = module.compare_adapters.call_args.args
        self.assertEqual(args[0], entry)
        self.assertEqual(args[4:6], ("gemma-4-e4b/ch1-90-full-v1", "gemma-4-e4b/stage2_full_recent_v1"))
        self.assertEqual(module.compare_adapters.call_args.kwargs["revision"],
                         "91d2903a3cb8799d532c23332b0645e53068cf94")
        self.assertEqual(args[-1], 4)

    def test_auto_extracts_intact_zip(self):
        archive = self.owner / "gemma4-kaggle.zip"
        with zipfile.ZipFile(archive, "w") as package:
            package.writestr(f"{PACKAGE}/stage2.py", "")
            package.writestr("shared/train_utils.py", "")
        resolved = self.load_inputs()
        self.assertTrue(resolved["entry"].is_file())
        self.assertTrue(resolved["entry"].is_relative_to(self.root / "output"))

    def test_asks_for_explicit_code_path_if_multiple_versions_are_mounted(self):
        entry = self.make_extracted_code(self.owner / "stage2_dataset")
        self.make_extracted_code(self.owner / "stage2_backup")
        with self.assertRaisesRegex(ValueError, "nhiều đầu vào CODE_INPUT"):
            self.load_inputs()
        resolved = self.load_inputs(CODE_INPUT=entry.parent, BUNDLE=self.bundle.parent)
        self.assertEqual(resolved["entry"], entry)
        self.assertEqual(resolved["BUNDLE"], self.bundle)
