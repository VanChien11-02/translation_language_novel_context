import unittest
from types import SimpleNamespace

from src.STAGE2_FINE_TUNE_MODEL.training import stage2_inputs as inputs


def sample(chapter, style, split="train"):
    return {"chapter": chapter, "style": style, "split": split, "para_start": 1, "paras": [{"para": 1}]}


class Preflight(unittest.TestCase):
    def test_rejects_silent_filters_for_full_bundle(self):
        data = [sample(1, "labeled"), sample(1, "unlabeled"), sample(105, "unlabeled")]
        args = SimpleNamespace(styles="labeled,unlabeled", train_chapters=None, replay_frac=0.0,
                               seed=13, require_full_bundle=True)
        rows, report = inputs.prepare_training(data, args, lambda rows: [])
        self.assertEqual(rows, data)
        self.assertEqual(report["selected"]["unique_paragraphs"], 2)
        args.train_chapters = "1-90"
        with self.assertRaisesRegex(ValueError, "3 mẫu"):
            inputs.prepare_training(data, args, lambda rows: [])
        args.train_chapters, args.styles = None, "labeled"
        with self.assertRaisesRegex(ValueError, "3 mẫu"):
            inputs.prepare_training(data, args, lambda rows: [])

    def test_rejects_train_val_overlap_at_paragraph_level(self):
        manifest = {"counts": {"train": 1, "val": 1, "val_labeled": 1}}
        train = [sample(1, "labeled")]
        val = [sample(2, "unlabeled", "val")]
        labeled = [sample(2, "labeled", "val_labeled")]
        inputs.verify_splits(manifest, train, val, labeled, lambda rows: [])
        with self.assertRaisesRegex(ValueError, "trùng"):
            inputs.verify_splits(manifest, [sample(2, "labeled")], val, labeled, lambda rows: [])
