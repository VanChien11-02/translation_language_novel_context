import json
import tempfile
import unittest
from pathlib import Path

import _paths
import s3_common as C
import s3_run as R
import test_s3_translate as fixtures


class Attestation(unittest.TestCase):
    def setUp(self):
        import s3_attest_adapter as A
        self.A = A
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.adapter = self.root / "adapter"
        self.adapter.mkdir()
        (self.adapter / "adapter_model.safetensors").write_bytes(b"weights")
        _, self.metadata = fixtures.adapter_evidence(self.adapter)
        del self.metadata["adapter_sha256"]
        self.metadata.update(base_model="gemma-3-4b", args={"rank": 16}, eval_only=False)
        peft = self.adapter / "adapter_config.json"
        peft.write_text(json.dumps(dict(json.loads(peft.read_bytes()), r=16)))
        self.results = self.root / "results.json"
        self.results.write_text(json.dumps(self.metadata))
        self.bundle = self.root / "manifest.json"
        self.bundle.write_text(json.dumps(fixtures.bundle()))
        self.argv = ["--adapter-dir", str(self.adapter), "--adapter-results", str(self.results),
                     "--bundle-manifest", str(self.bundle), "--model", "gemma-3-4b", "--reason", "verified locally"]

    def test_verify_recomputes_evidence_and_binds_exact_results_bytes(self):
        self.assertEqual(self.A.main(self.argv), 0)
        artifact = self.adapter / "adapter_attestation.json"
        first = artifact.read_bytes()
        self.assertEqual(self.A.main(self.argv), 0)
        self.assertEqual(artifact.read_bytes(), first)
        def verify():
            files = {}
            digest = R.adapter_digest(self.adapter, file_hashes=files)
            return self.A.load_evidence(self.adapter, self.results, fixtures.bundle(), "gemma-3-4b", files, digest)
        self.assertEqual(verify()[1], "attested")
        self.results.write_bytes(self.results.read_bytes() + b" ")
        with self.assertRaises(C.CompatError):
            verify()
        self.results.write_text(json.dumps(self.metadata))
        (self.adapter / "adapter_model.safetensors").write_bytes(b"other")
        with self.assertRaises(C.CompatError):
            verify()

    def test_creation_refuses_mismatching_metadata(self):
        for change in ({"family": "qwen3"}, {"template_version": "old"}, {"bundle_sha256": {}},
                       {"args": {"rank": 8}}, {"eval_only": True}):
            with self.subTest(change=change):
                self.results.write_text(json.dumps(dict(self.metadata, **change)))
                self.assertEqual(self.A.main(self.argv), 2)
                self.assertFalse((self.adapter / "adapter_attestation.json").exists())
