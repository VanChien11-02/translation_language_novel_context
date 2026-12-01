import sys
import tempfile
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SRC / "STAGE3_TRANSLATE"))

import s3_merge
from review_text import load_baseline, prepare_review, read_review, read_review_revision


class ReviewTextTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.entries = [
            dict(para=56, text="Cô mở cửa.", kind="ok", scene_before=False),
            dict(para=57, text="Em đã rõ.", kind="review", scene_before=True),
            dict(para=58, text="Anh gật đầu.", kind="ok", scene_before=False),
        ]
        self.path = self.prepare()
        self.baseline = load_baseline(self.directory, 101)
        self.original = self.path.read_text(encoding="utf-8")

    def prepare(self, entries=None):
        return prepare_review(self.directory, 101, "run-a", "fp-a",
                              self.entries if entries is None else entries)

    def test_round_trip_stage3_render_in_lf_and_crlf_with_optional_bom(self):
        header, revision, _ = self.original.split("\n", 2)
        body = s3_merge.render(101, self.entries, refs=True, title="Về nhà")
        self.assertIn("[101-57]⚠", body)
        self.assertIn("***", body)
        edited = "\n".join((header, revision, body.replace("Em đã rõ.", "Em hiểu rồi.")))
        for newline, encoding in (("\n", "utf-8"), ("\r\n", "utf-8-sig")):
            with self.subTest(newline=newline, encoding=encoding):
                self.path.write_bytes(edited.replace("\n", newline).encode(encoding))
                result = read_review(self.path, self.baseline)
                self.assertEqual(list(result), [56, 57, 58])
                self.assertEqual(result[57], "Em hiểu rồi.")
                self.assertEqual(read_review_revision(self.path), 0)

    def test_round_trip_preserves_reserved_lines_inside_machine_paragraphs(self):
        paragraphs = (
            "Em mở cửa.\n***\nEm bước vào.",
            "Em mở cửa.\r\n***\r\nEm bước vào.",
            f"Em đã rõ.\n[101-58] Anh nói.\n{s3_merge.PREVIEW}\n\\***",
        )
        for index, machine in enumerate(paragraphs):
            with self.subTest(machine=machine):
                directory = self.directory / str(index)
                entries = [dict(self.entries[0], text=machine), *self.entries[1:]]
                path = prepare_review(directory, 101, "run-a", "fp-a", entries)
                baseline = load_baseline(directory, 101)
                self.assertEqual(read_review(path, baseline), dict(baseline["paragraphs"]))

    def test_rejects_preview_banner_in_the_preamble(self):
        header, revision, _ = self.original.split("\n", 2)
        body = s3_merge.render(101, self.entries, refs=True, preview=True)
        self.path.write_text("\n".join((header, revision, body)), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "preview"):
            read_review(self.path, self.baseline)


    def test_rejects_invalid_ids_or_empty_text(self):
        target = "[101-57]⚠ Em đã rõ."
        cases = [
            (self.original.replace(target, ""), "101-57"),
            (self.original.replace(target, f"{target}\n{target}"), "101-57"),
            (self.original + "\n[101-59] Thêm.", "101-59"),
            (self.original.replace("[101-57]", "[101-58]").replace(
                "[101-58] Anh", "[101-57] Anh"), "101-57"),
            (self.original.replace(target, "[101-57]⚠"), "101-57"),
            (self.original.replace("[101-57]", "[102-57]"), "102-57"),
        ]
        for contents, diagnostic in cases:
            with self.subTest(diagnostic=diagnostic, contents=contents):
                self.path.write_text(contents, encoding="utf-8")
                with self.assertRaisesRegex(ValueError, diagnostic):
                    read_review(self.path, self.baseline)

    def test_rejects_another_run_with_the_same_paragraph_ids(self):
        other_path = prepare_review(self.directory / "other", 101, "run-b", "fp-a", self.entries)
        with self.assertRaisesRegex(ValueError, "run"):
            read_review(other_path, self.baseline)
        with self.assertRaisesRegex(ValueError, "run"):
            prepare_review(self.directory, 101, "run-b", "fp-a", self.entries)
        self.assertEqual(self.path.read_text(encoding="utf-8"), self.original)

    def test_rejects_one_changed_character_in_snapshot(self):
        self.baseline["paragraphs"][1][1] = "Em đã rõ!"
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            read_review(self.path, self.baseline)

    def test_reopen_preserves_edits(self):
        edited = self.original.replace("Em đã rõ.", "Em hiểu rồi.")
        self.path.write_text(edited, encoding="utf-8")
        self.assertEqual(self.prepare(), self.path)
        self.assertEqual(self.path.read_text(encoding="utf-8"), edited)

    def test_reopen_supplements_legacy_settings_without_touching_edits(self):
        import json
        from step10_unlabeled import config_to_dict
        directory = self.directory / "legacy"
        settings = dict(scope="chapter", use_prev=False, use_examples=True)
        metadata = dict(book_key="test", pending_sha256="digest", prompt_settings=settings)
        args = directory, 101, "run-a", "fp-a", self.entries
        path = prepare_review(*args, metadata=metadata)
        edited = path.read_bytes().replace(b"Revision: 0", b"Revision: 3") + b" edited"
        path.write_bytes(edited)
        original = load_baseline(directory, 101)
        settings["pronoun_config"] = dict(config_to_dict(), max_lines=4)
        with self.assertRaises(ValueError):
            prepare_review(*args, metadata=dict(metadata, pending_sha256="changed"))
        prepare_review(*args, metadata=metadata)
        self.assertEqual(load_baseline(directory, 101), dict(original, metadata=metadata))
        changed = json.loads(json.dumps(metadata))
        changed["prompt_settings"]["pronoun_config"]["max_lines"] = 7
        with self.assertRaises(ValueError):
            prepare_review(*args, metadata=changed)
        self.assertEqual(path.read_bytes(), edited)

    def test_rejects_preview_and_missing_entries(self):
        row = dict(chapter=101, chunk_index=0, chunk_id="preview", status="ok",
                   para_ids=["P1"], para_numbers=[56], output="[P1] Bản xem trước.")
        preview = s3_merge.merge_chapter(101, {"preview": row}, {}, preview=True)["entries"]
        self.assertEqual(preview[0]["kind"], "ok")
        cases = [
            (preview, "preview"),
            ([], "101"),
            ([self.entries[0], self.entries[2]], "101-57"),
            ([dict(self.entries[0], kind="missing")], "101-56"),
            ([dict(self.entries[0], text=s3_merge.MISSING + " Original")], "101-56"),
        ]
        for entries, diagnostic in cases:
            with self.subTest(entries=entries):
                with self.assertRaisesRegex(ValueError, diagnostic):
                    self.prepare(entries)


if __name__ == "__main__":
    unittest.main()
