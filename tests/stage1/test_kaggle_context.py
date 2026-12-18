"""Exercise notebook structure and interrupted generation without a GPU or network."""
import ast
import json
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
import zipfile


NOTEBOOK = Path(__file__).resolve().parents[2] / "src/STAGE1_PREPARE_DATA_TRAIN/experiments/gemma4_context.ipynb"


class KaggleContext(unittest.TestCase):
    def setUp(self):
        self.nb = json.loads(NOTEBOOK.read_text(encoding="utf8"))
        self.code = {c["id"]: "".join(c["source"]) for c in self.nb["cells"] if c["cell_type"] == "code"}

    def test_portable_clean_notebook(self):
        self.assertEqual(self.nb["nbformat"], 4)
        ids = [c["id"] for c in self.nb["cells"]]
        self.assertEqual(len(ids), len(set(ids)))
        for cell in self.nb["cells"]:
            if cell["cell_type"] == "code":
                self.assertEqual(cell["outputs"], [])
                self.assertIsNone(cell["execution_count"])
                compile(self.code[cell["id"]], cell["id"], "exec")
        self.assertNotIn("__PACK_HASH__", self.code["input"])
        self.assertNotIn("upload_folder", self.code["hub"])

    def test_resume_after_interruption_and_reject_incompatible_run(self):
        with TemporaryDirectory() as tmp:
            ns = dict(WORK=Path(tmp), Path=Path, zipfile=zipfile, json=json, time=time, RESUME_ZIP=None,
                      SMOKE_ONLY=False, PACK_HASH="test", adapter_info={}, BASE="mock", BASE_REV="test",
                      versions={}, DECODE={}, settings={"variants": {}}, rows=[1, 2, 3], prompts=["a", "b", "c"],
                      torch=SimpleNamespace(cuda=SimpleNamespace(get_device_name=lambda _: "mock")))
            helpers = ast.parse(self.code["config"])
            helpers.body = [node for node in helpers.body if isinstance(node, ast.FunctionDef)]
            exec(compile(helpers, "config", "exec"), ns)
            runner = ast.parse(self.code["progress"])
            # Keep declarations and assignments up to the first invocation of translate.
            for i, node in enumerate(runner.body):
                if isinstance(node, ast.FunctionDef) and node.name == "translate":
                    runner.body = runner.body[:i + 1]
                    break
            exec(compile(runner, "progress", "exec"), ns)
            seen = []

            def generate(key):
                seen.append(key)
                if len(seen) == 2:
                    raise KeyboardInterrupt
                return {"output": key}

            ns["generate"] = generate
            with self.assertRaises(KeyboardInterrupt):
                ns["translate"]()
            self.assertEqual(set(ns["restore"](ns["progress"])), {"a"})
            self.assertEqual(len(ns["translate"]()), 3)
            self.assertEqual(seen, ["a", "b", "b", "c"])
            ns["meta"]["base_revision"] = "different"
            with self.assertRaises(ValueError):
                ns["translate"]()
