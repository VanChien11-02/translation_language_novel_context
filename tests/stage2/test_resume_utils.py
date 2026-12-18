import os
import tempfile
import unittest

from src.STAGE2_FINE_TUNE_MODEL.training import resume_utils as R

ARGS = dict(model="qwen3-4b", styles="labeled,unlabeled", train_chapters="31-50", replay_frac=0.25, seed=13, epochs=1.0,
            max_steps=-1, lr=1e-4, rank=16, batch=1, grad_accum=8, max_seq=4096, packing=False, init_adapter="/a")


class Fingerprint(unittest.TestCase):
    def test_same_inputs_verify_ok(self):
        a, b = R.fingerprint(["x", "y"], ARGS), R.fingerprint(["x", "y"], dict(ARGS))
        self.assertEqual(R.verify(a, b), (True, []))

    def test_changed_text_detected(self):
        ok, diffs = R.verify(R.fingerprint(["x", "y"], ARGS), R.fingerprint(["x", "z"], ARGS))
        self.assertFalse(ok)
        self.assertTrue(any("dữ liệu" in d for d in diffs))

    def test_changed_order_detected(self):
        self.assertFalse(R.verify(R.fingerprint(["x", "y"], ARGS), R.fingerprint(["y", "x"], ARGS))[0])

    def test_changed_arg_named_in_diff(self):
        ok, diffs = R.verify(R.fingerprint(["x"], ARGS), R.fingerprint(["x"], dict(ARGS, lr=2e-4)))
        self.assertFalse(ok)
        self.assertEqual(diffs, ["--lr: 0.0001 -> 0.0002"])

    def test_missing_meta_refused(self):
        self.assertFalse(R.verify(None, R.fingerprint(["x"], ARGS))[0])

    def test_irrelevant_args_ignored(self):
        self.assertTrue(R.verify(R.fingerprint(["x"], ARGS), R.fingerprint(["x"], dict(ARGS, temperature=0.9, tag="_x")))[0])


class Checkpoints(unittest.TestCase):
    def make(self, root, step, complete=True):
        d = os.path.join(root, f"checkpoint-{step}")
        os.makedirs(d)
        if complete:
            open(os.path.join(d, "trainer_state.json"), "w").write("{}")

    def test_latest_is_numeric_not_lexical_and_skips_incomplete(self):
        with tempfile.TemporaryDirectory() as root:
            for s in (20, 100, 3):
                self.make(root, s)
            self.make(root, 500, complete=False)          # đang ghi dở: bỏ qua
            os.makedirs(os.path.join(root, "other"))
            self.assertEqual(R.latest_checkpoint(root)[0], 100)
            self.assertEqual([s for s, _ in R.list_checkpoints(root)], [3, 20, 100])

    def test_empty_and_missing_dirs(self):
        self.assertIsNone(R.latest_checkpoint("/không/tồn/tại"))
        with tempfile.TemporaryDirectory() as root:
            self.assertIsNone(R.latest_checkpoint(root))

    def test_meta_roundtrip(self):
        with tempfile.TemporaryDirectory() as root:
            fp = R.fingerprint(["x"], ARGS)
            R.write_meta(root, fp)
            self.assertEqual(R.read_meta(root), fp)
            self.assertIsNone(R.read_meta(os.path.join(root, "nope")))


class Resolve(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.fp = R.fingerprint(["x", "y"], ARGS)
        d = os.path.join(self.root, "checkpoint-40")
        os.makedirs(d)
        with open(os.path.join(d, "trainer_state.json"), "w") as f:
            f.write("{}")
        R.write_meta(self.root, self.fp)

    def tearDown(self):
        self.tmp.cleanup()

    def test_no_resume_requested(self):
        self.assertIsNone(R.resolve_resume(None, self.root, self.fp))

    def test_auto_matching(self):
        self.assertTrue(R.resolve_resume("auto", self.root, self.fp).endswith("checkpoint-40"))

    def test_auto_without_checkpoint_starts_fresh(self):
        with tempfile.TemporaryDirectory() as empty:
            self.assertIsNone(R.resolve_resume("auto", empty, self.fp))

    def test_auto_mismatch_refused(self):
        other = R.fingerprint(["x", "y"], dict(ARGS, lr=3e-4))
        with self.assertRaises(R.ResumeError) as cm:
            R.resolve_resume("auto", self.root, other)
        self.assertIn("--lr", str(cm.exception))

    def test_explicit_path_and_missing_path(self):
        p = os.path.join(self.root, "checkpoint-40")
        self.assertEqual(R.resolve_resume(p, self.root, self.fp), p)
        with self.assertRaises(R.ResumeError):
            R.resolve_resume(os.path.join(self.root, "checkpoint-99"), self.root, self.fp)

    def test_overwriting_meta_first_would_hide_mismatch(self):
        """Hồi quy: ghi meta mới trước khi kiểm tra làm phép kiểm tra luôn qua; resolve phải chạy trước write_meta."""
        other = R.fingerprint(["x", "y"], dict(ARGS, lr=3e-4))
        R.write_meta(self.root, other)                       # mô phỏng lỗi thứ tự
        self.assertTrue(R.resolve_resume("auto", self.root, other))      # qua (sai) -> chứng tỏ thứ tự quan trọng
        R.write_meta(self.root, self.fp)
        with self.assertRaises(R.ResumeError):
            R.resolve_resume("auto", self.root, other)

    def test_hub_mode(self):
        class Sync:
            def pull_latest(self, dest):
                return os.path.join(self.root, "checkpoint-40"), os.path.join(self.root, R.META_NAME)
        sy = Sync()
        sy.root = self.root
        self.assertTrue(R.resolve_resume("hub", "/x", self.fp, sy, "/d").endswith("checkpoint-40"))
        with self.assertRaises(R.ResumeError):
            R.resolve_resume("hub", "/x", self.fp, None, "/d")
        sy.pull_latest = lambda dest: None
        self.assertIsNone(R.resolve_resume("hub", "/x", self.fp, sy, "/d"))


if __name__ == "__main__":
    unittest.main()
