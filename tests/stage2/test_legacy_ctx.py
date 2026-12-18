import tempfile
import unittest
from pathlib import Path

from src.STAGE2_FINE_TUNE_MODEL.legacy_ctx import cli, review


class LegacyHelpers(unittest.TestCase):
    def test_help_and_reference_parsing_need_no_database(self):
        self.assertTrue(callable(cli.main))
        self.assertEqual(review.parse_refs("[3-57], 3-60:62 ; 4-1"), [(3, 57, 57), (3, 60, 62), (4, 1, 1)])
        with self.assertRaisesRegex(SystemExit, "Không hiểu"):
            review.parse_refs("abc")
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "val_chapters.txt").write_text("# ghi chú\n10-12 # val\n15\n", encoding="utf-8")
            self.assertEqual(review.read_val_chapters(directory), [10, 11, 12, 15])
