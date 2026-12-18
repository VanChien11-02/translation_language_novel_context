import os
import tempfile
import unittest
from types import SimpleNamespace

from src.STAGE2_FINE_TUNE_MODEL.integration import hub_sync as H


class FakeApi:
    def __init__(self):
        self.files = {}
        self.created = []
        self.private = True

    def create_repo(self, repo_id, private=True, exist_ok=True):
        self.created.append((repo_id, private, exist_ok))

    def repo_info(self, repo_id):
        return SimpleNamespace(private=self.private)

    def upload_folder(self, repo_id, folder_path, path_in_repo, commit_message=None):
        for root, _, names in os.walk(folder_path):
            for n in names:
                rel = os.path.relpath(os.path.join(root, n), folder_path).replace(os.sep, "/")
                self.files[f"{path_in_repo}/{rel}"] = open(os.path.join(root, n), "rb").read()

    def upload_file(self, path_or_fileobj, path_in_repo, repo_id, commit_message=None):
        self.files[path_in_repo] = open(path_or_fileobj, "rb").read()

    def list_repo_files(self, repo_id):
        return sorted(self.files)

    def delete_folder(self, path_in_repo, repo_id, commit_message=None):
        for k in [k for k in self.files if k.startswith(path_in_repo + "/")]:
            del self.files[k]


def fake_download(api):
    def dl(repo_id, allow_patterns, local_dir):
        import fnmatch
        for k, v in api.files.items():
            if any(fnmatch.fnmatch(k, p) for p in allow_patterns):
                p = os.path.join(local_dir, k)
                os.makedirs(os.path.dirname(p), exist_ok=True)
                open(p, "wb").write(v)
    return dl


def make_ckpt(root, step):
    d = os.path.join(root, f"checkpoint-{step}")
    os.makedirs(d)
    open(os.path.join(d, "adapter_model.safetensors"), "wb").write(f"w{step}".encode())
    open(os.path.join(d, "optimizer.pt"), "wb").write(f"o{step}".encode())
    open(os.path.join(d, "trainer_state.json"), "w").write("{}")
    return d


class Sync(unittest.TestCase):
    def setUp(self):
        self.api = FakeApi()
        self.sync = H.HubSync(self.api, "u/novel", "qwen3-4b_ch31_50", snapshot_download=fake_download(self.api), keep_last=1)
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        open(os.path.join(self.root, H.META_NAME), "w").write('{"v": 1}')

    def tearDown(self):
        self.tmp.cleanup()

    def test_repo_created_private(self):
        self.sync.ensure_repo()
        self.assertEqual(self.api.created, [("u/novel", True, True)])

    def test_existing_public_repo_is_refused(self):
        self.api.private = False
        with self.assertRaisesRegex(ValueError, "riêng tư"):
            self.sync.ensure_repo()

    def test_only_latest_checkpoint_kept_remotely(self):
        for s in (50, 100, 150):
            self.sync.push_checkpoint(make_ckpt(self.root, s), s, meta_dir=self.root)
        self.assertEqual(self.sync.remote_steps(), [150])
        self.assertIn("qwen3-4b_ch31_50/checkpoint-150/resume_meta.json", self.api.files)
        self.assertIn("qwen3-4b_ch31_50/checkpoint-150/optimizer.pt", self.api.files)

    def test_pull_latest_roundtrip(self):
        self.sync.push_checkpoint(make_ckpt(self.root, 80), 80, meta_dir=self.root)
        with tempfile.TemporaryDirectory() as dest:
            ck, meta = self.sync.pull_latest(dest)
            self.assertTrue(ck.endswith("checkpoint-80"))
            self.assertEqual(open(os.path.join(ck, "optimizer.pt"), "rb").read(), b"o80")
            self.assertEqual(open(meta).read(), '{"v": 1}')

    def test_pull_when_nothing_remote(self):
        with tempfile.TemporaryDirectory() as dest:
            self.assertIsNone(self.sync.pull_latest(dest))

    def test_partial_checkpoint_is_ignored_and_legacy_checkpoint_is_readable(self):
        root = self.sync.subdir
        self.api.files[f"{root}/checkpoint-12/trainer_state.json"] = b"{}"
        self.api.files[f"{root}/checkpoint-15/adapter_model.safetensors"] = b"partial"
        self.assertEqual(self.sync.remote_steps(), [])
        self.api.files[f"{root}/resume_meta.json"] = b'{"legacy":true}'
        with tempfile.TemporaryDirectory() as dest:
            ck, meta = self.sync.pull_latest(dest)
            self.assertTrue(ck.endswith("checkpoint-12"))
            self.assertTrue(meta.endswith("resume_meta.json"))

    def test_upload_failure_preserves_previous_checkpoint(self):
        self.sync.push_checkpoint(make_ckpt(self.root, 30), 30, meta_dir=self.root)
        self.api.upload_folder = lambda **kwargs: (_ for _ in ()).throw(OSError("mất mạng"))
        with self.assertRaises(OSError):
            self.sync.push_checkpoint(make_ckpt(self.root, 60), 60, meta_dir=self.root)
        self.assertEqual(self.sync.remote_steps(), [30])

    def test_push_final(self):
        ad = os.path.join(self.root, "adapter")
        os.makedirs(ad)
        open(os.path.join(ad, "adapter_config.json"), "w").write("{}")
        res = os.path.join(self.root, "results.json")
        open(res, "w").write("{}")
        self.sync.push_final(ad, res)
        self.assertIn("qwen3-4b_ch31_50/adapter/adapter_config.json", self.api.files)
        self.assertIn("qwen3-4b_ch31_50/results.json", self.api.files)

    def test_callback_pushes_and_survives_network_error(self):
        class Base:
            pass

        class Args:
            output_dir = self.root

        class State:
            global_step = 40
        make_ckpt(self.root, 40)
        cb = H.make_push_callback(self.sync, Base)
        cb.on_save(Args, State, "ctl")
        self.assertEqual(self.sync.remote_steps(), [40])
        self.sync.api.upload_folder = lambda **k: (_ for _ in ()).throw(OSError("mất mạng"))
        self.assertEqual(cb.on_save(Args, State, "ctl"), "ctl")        # không ném lỗi


if __name__ == "__main__":
    unittest.main()
