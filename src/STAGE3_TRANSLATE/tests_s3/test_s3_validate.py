"""Test cho s3_validate (validator dùng chung). Chạy trong src/STAGE3_TRANSLATE/tests_s3:  python test_s3_validate.py"""
import _paths  # noqa: F401  (phải đứng TRƯỚC các import s3_*)
import copy
import unittest

import s3_validate as V
import test_s3_import as TI


class Validate(unittest.TestCase):
    def setUp(self):
        pending, rows, _, recs = TI.fixtures()
        self.rec, self.row = recs[0], rows[recs[0]["chunk_id"]]
        self.other = recs[1]

    def check(self, **over):
        row = copy.deepcopy(self.row)
        row.update(over)
        return V.validate_result(self.rec, row, expected_fp="fp-test")

    def test_valid_row(self):
        self.assertEqual(self.check(), [])
        self.assertEqual(self.check(status="needs_review"), [])

    def test_unknown_or_missing_status(self):
        self.assertEqual(self.check(status="done"), ["bad_status"])
        self.assertEqual(self.check(status=None), ["bad_status"])

    def test_chunk_identity(self):
        self.assertEqual(self.check(chunk_id="other"), ["chunk_mismatch"])
        self.assertEqual(self.check(chapter=3), ["chunk_mismatch"])
        self.assertEqual(self.check(para_end=99), ["chunk_mismatch"])

    def test_result_of_another_source_or_context_is_refused(self):
        self.assertEqual(self.check(source_sha="0" * 64), ["source_mismatch"])
        self.assertEqual(self.check(context_hash="0" * 64), ["context_mismatch"])

    def test_same_source_but_different_context_pending_b(self):
        """Kết quả của pending A không được dùng cho pending B có cùng nguồn nhưng khác ngữ cảnh."""
        pending_b = dict(self.rec, context_hash="b" * 64)
        self.assertEqual(V.validate_result(pending_b, self.row, "fp-test"), ["context_mismatch"])

    def test_other_run(self):
        self.assertEqual(self.check(run_fingerprint="fp-khac"), ["run_mismatch"])
        self.assertEqual(V.validate_result(self.rec, self.row, expected_fp=None), [])       # không biết run mong đợi: bỏ qua phép so này

    def test_fingerprint_is_required_even_without_expected_fingerprint(self):
        row = dict(self.row, run_id="test-run", run_fingerprint=None)
        self.assertEqual(V.validate_result(self.rec, row), ["legacy_unverified"])

    def test_status_ok_is_downgraded_with_recomputed_qa(self):
        row = dict(self.row, run_id="test-run", output="\n".join(f"[{p}] 漢字" for p in self.row["para_ids"]), hard=[])
        reasons, effective = V.check_result(self.rec, row, "fp-test", expected_run_id="test-run")
        self.assertEqual(reasons, [])
        self.assertEqual((row["status"], effective["original_status"], effective["status"]), ("ok", "ok", "needs_review"))
        self.assertIn("cjk", effective["rechecked_hard"])
        self.assertTrue(effective["qa_version"])

    def test_legacy_rows_are_refused_unless_trusted(self):
        row = {k: v for k, v in self.row.items() if k not in ("context_hash", "run_fingerprint")}
        self.assertEqual(V.validate_result(self.rec, row, "fp-test"), ["legacy_unverified"])
        self.assertEqual(V.validate_result(self.rec, row, "fp-test", trust_legacy=True), [])
        self.assertEqual(V.validate_result(self.rec, dict(row, source_sha=None), "fp-test"), ["legacy_unverified"])

    def test_trust_legacy_does_not_forgive_a_mismatch(self):
        row = {k: v for k, v in self.row.items() if k != "run_fingerprint"}
        self.assertEqual(V.validate_result(self.rec, dict(row, context_hash="0" * 64), "fp-test", trust_legacy=True), ["context_mismatch"])

    def test_para_ids_must_match_exactly_and_in_order(self):
        ids, nums = self.row["para_ids"], self.row["para_numbers"]
        for bad in (dict(para_ids=ids[:-1]), dict(para_ids=[ids[1], ids[0], ids[2]]), dict(para_ids=ids + ["P4"]), dict(para_ids=[ids[0], ids[0], ids[2]]),
                    dict(para_numbers=nums[:-1]), dict(para_numbers=[nums[1], nums[0], nums[2]]), dict(para_numbers=[n + 1 for n in nums])):
            self.assertEqual(self.check(**bad), ["bad_para_ids"], bad)

    def test_raw_output_labels_are_rechecked(self):
        out = self.row["output"].splitlines()
        for bad in ("\n".join(out[:-1]), "\n".join(out + [out[-1]]), "\n".join([out[1], out[0], out[2]]), "", "[P1] x\n[P2]\n[P3] y"):
            self.assertEqual(self.check(output=bad), ["bad_output"], repr(bad))

    def test_failed_rows_skip_the_output_checks_but_keep_identity_checks(self):
        self.assertEqual(self.check(status="failed", output="", para_ids=[]), [])
        self.assertEqual(self.check(status="failed", context_hash="0" * 64), ["context_mismatch"])

    def test_title_records_validate_the_same_way(self):
        rec = dict(self.rec, kind="title", chunk_index=-1, para_start=0, para_end=1, paras=[dict(id="P1", para=0, mode="narration", text="A Guide")])
        row = dict(self.row, chunk_index=-1, para_start=0, para_end=1, para_ids=["P1"], para_numbers=[0], output="[P1] Cẩm Nang")
        self.assertEqual(V.validate_result(rec, row, "fp-test"), [])


if __name__ == "__main__":
    unittest.main()
