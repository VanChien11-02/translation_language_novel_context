"""Test cho analyze_rule_presence bằng dữ liệu nhỏ tự dựng (không cần bundle hay kết quả train thật).
Đặt cạnh analyze_rule_presence.py và pronoun_qa.py (src/shared), chạy:  python test_analyze_rule_presence.py"""
import contextlib
import io
import json
import os
import tempfile
import unittest

import analyze_rule_presence as A


def line(speaker, listener, mode="speech", state="normal", me=None, addr=None, refer=None):
    return dict(speaker=speaker, listener=listener, mode=mode, state=state, self=me, address=addr, refer=refer)


RULE_A = line("A", "Sensei", me="em", addr="thầy")
RULE_B = line("B", "Sensei", me="tôi", addr="ngài")
RULE_C = line("C", "Sensei", me="tôi", addr="ngài")           # cùng cặp đại từ với B nhưng người nói khác
RULE_D = line("D", "(không rõ người nghe)", me="em")           # rule không có người nghe


def para(n, mode, speaker=None, listener=None, state=None, text=None):
    return dict(id=f"P{n}", para=n, mode=mode, speaker=speaker, listener=listener, state=state, text=text or f"text {n}")


def lab_rec(ch=7, start=1):
    paras = [para(1, "speech", "A", "Sensei", "normal"), para(2, "speech", "B", "Sensei", "normal"),
             para(3, "narration", "Narrator"), para(4, "speech", "E", "Sensei", "normal"),       # E không có rule
             para(5, "speech", "D", None, "normal")]
    return dict(chapter=ch, para_start=start, paras=paras, context=dict(pronouns=[RULE_A, RULE_B, RULE_D]))


def unl_rec(ch=7, start=1, lines=None):
    paras = [para(1, "speech"), para(2, "speech"), para(3, "narration"), para(4, "speech"), para(5, "speech")]
    return dict(chapter=ch, para_start=start, paras=paras,
                context=dict(pronouns=lines if lines is not None else [RULE_A, RULE_C, line("D", None, me="em")]))


def sample(kind, rec, bad=(), gold_bad=()):
    mk = lambda ps: [dict(id=f"P{p}", para=p, speaker="x", tokens=["cô"], text="...") for p in ps]
    return dict(set=kind, chapter=rec["chapter"], para_start=rec["para_start"], source=A.source_of(rec),
                pron_bad=mk(bad), gold_pron_bad=mk(gold_bad), flags=[], mean_sim=0.5, output="", gold="")


class Keys(unittest.TestCase):
    def test_listener_variants_are_the_same_key(self):
        self.assertEqual(A.line_key(line("D", None, me="em")), A.line_key(RULE_D))
        self.assertEqual(A.line_key(line("D", "*", me="em")), A.line_key(RULE_D))
        self.assertNotEqual(A.line_key(RULE_B), A.line_key(RULE_C))
        self.assertEqual(A.pron_key(RULE_B), A.pron_key(RULE_C))

    def test_source_of(self):
        self.assertEqual(A.source_of(dict(paras=[para(1, "speech", text="a"), para(2, "narration", text="b")])), "[P1] a\n[P2] b")


class Stats(unittest.TestCase):
    def test_wilson(self):
        self.assertEqual(A.wilson(0, 0), (0.0, 0.0))
        lo, hi = A.wilson(5, 10)
        self.assertTrue(0.2 < lo < 0.5 < hi < 0.8)
        lo2, hi2 = A.wilson(50, 100)
        self.assertLess(hi2 - lo2, hi - lo)                      # mẫu lớn hơn thì khoảng hẹp hơn
        self.assertEqual(A.wilson(0, 10)[0], 0.0)

    def test_exact_sign_test(self):
        self.assertEqual(A.exact_sign_test(0, 0), 1.0)
        self.assertAlmostEqual(A.exact_sign_test(5, 0), 2 / 32)
        self.assertEqual(A.exact_sign_test(3, 3), 1.0)
        self.assertAlmostEqual(A.exact_sign_test(0, 5), A.exact_sign_test(5, 0))


class Checked(unittest.TestCase):
    def test_only_dialogue_with_labels_and_rules_are_checked(self):
        idx = A.index_labeled_paras([lab_rec()])
        got = A.checked_paragraphs(unl_rec(), idx)
        self.assertEqual([c["para"] for c in got], [1, 2, 5])                # P3 dẫn truyện và P4 (không có rule) bị bỏ
        self.assertEqual(got[2]["rule"], RULE_D)

    def test_presence_levels(self):
        rec = unl_rec()
        self.assertEqual(A.presence(rec, RULE_A), (True, True))
        self.assertEqual(A.presence(rec, RULE_B), (False, True))             # thiếu dòng B nhưng có dòng C cùng cặp đại từ
        self.assertEqual(A.presence(unl_rec(lines=[RULE_A]), RULE_B), (False, False))
        self.assertEqual(A.presence(rec, RULE_D), (True, True))              # người nghe trống khớp mọi kiểu viết
        narr = line("Narrator", "Sensei", mode="speech", me="tôi", addr="ngài")
        self.assertEqual(A.presence(unl_rec(lines=[narr]), RULE_B), (False, False))   # dòng Narrator không tính vào cặp đại từ


class Analyze(unittest.TestCase):
    def setUp(self):
        self.unl, self.lab = unl_rec(), lab_rec()

    def run_analyze(self, samples, cap=32, unl=None):
        return A.analyze(samples, [unl or self.unl], [self.lab], cap)

    def rows(self, res):
        return {r["para"]: r for r in res["rows"]}

    def test_rows_and_groups(self):
        res = self.run_analyze([sample(UNL, self.unl, bad=[2]), sample(LAB, self.lab)])
        rows = self.rows(res)
        self.assertEqual(sorted(rows), [1, 2, 5])
        self.assertEqual((rows[1]["exact"], rows[1]["bad"]), (True, False))
        self.assertEqual((rows[2]["exact"], rows[2]["pron"], rows[2]["bad"]), (False, True, True))
        self.assertEqual(rows[2]["rule"], "B → Sensei | speech | normal")
        self.assertEqual((res["unmatched"], res["source_mismatch"]), (0, 0))

    def test_gold_false_positives_are_discounted(self):
        res = self.run_analyze([sample(UNL, self.unl, bad=[2], gold_bad=[2]), sample(LAB, self.lab)])
        self.assertFalse(self.rows(res)[2]["bad"])

    def test_gold_pron_bad_as_chunk_id_strings(self):
        # Giống samples.jsonl thật: gold_pron_bad lưu ID cục bộ ("P2"), còn para thực có thể lệch với chỉ số P#
        offset_paras = [dict(para(15, "speech", "A", "Sensei", "normal"), id="P1"),
                        dict(para(16, "speech", "B", "Sensei", "normal"), id="P2")]
        lab = dict(chapter=10, para_start=15, paras=offset_paras, context=dict(pronouns=[RULE_A, RULE_B]))
        unl = dict(chapter=10, para_start=15,
                   paras=[dict(para(15, "speech"), id="P1"), dict(para(16, "speech"), id="P2")],
                   context=dict(pronouns=[RULE_A, RULE_C]))
        s_unl = sample(UNL, unl, bad=[16])
        s_unl["gold_pron_bad"] = ["P2"]
        s_lab = sample(LAB, lab, bad=[16])
        s_lab["gold_pron_bad"] = ["P2"]
        rows = self.rows(A.analyze([s_unl, s_lab], [unl], [lab]))
        self.assertFalse(rows[16]["bad"])
        self.assertFalse(rows[16]["lab_bad"])

    def test_full_prompt_flag_uses_the_cap(self):
        self.assertFalse(self.rows(self.run_analyze([sample(UNL, self.unl)], cap=32))[2]["full"])
        self.assertTrue(self.rows(self.run_analyze([sample(UNL, self.unl)], cap=3))[2]["full"])

    def test_pairing_with_the_labeled_run(self):
        res = self.run_analyze([sample(UNL, self.unl, bad=[2]), sample(LAB, self.lab, bad=[5])])
        rows = self.rows(res)
        self.assertEqual((rows[2]["bad"], rows[2]["lab_bad"]), (True, False))      # chỉ vi phạm khi không nhãn
        self.assertEqual((rows[5]["bad"], rows[5]["lab_bad"]), (False, True))      # chỉ vi phạm khi có nhãn

    def test_no_labeled_samples_means_no_pairs(self):
        res = self.run_analyze([sample(UNL, self.unl, bad=[2])])
        self.assertTrue(all(r["lab_bad"] is None for r in res["rows"]))

    def test_unmatched_and_mismatched_samples(self):
        stray = sample(UNL, unl_rec(ch=99))
        res = self.run_analyze([stray, sample(UNL, self.unl)])
        self.assertEqual(res["unmatched"], 1)
        wrong = sample(UNL, self.unl)
        wrong["source"] = "[P1] khác hẳn"
        self.assertEqual(self.run_analyze([wrong])["source_mismatch"], 1)

    def test_unknown_set_is_ignored(self):
        odd = sample("other", self.unl)
        self.assertEqual(self.run_analyze([odd])["rows"], [])


UNL, LAB = A.UNLABELED, A.LABELED


class Report(unittest.TestCase):
    def build(self, **kw):
        unl, lab = unl_rec(), lab_rec()
        res = A.analyze([sample(UNL, unl, bad=[2]), sample(LAB, lab)], [unl], [lab])
        res.update(kw)
        return A.report("qwen", res, cap=32)

    def test_sections_and_numbers(self):
        text = self.build()
        for part in ("## qwen", "A. Theo việc prompt", "THIẾU đúng dòng rule", "B. Nhóm thiếu dòng", "C. Vì sao thiếu dòng",
                     "D. So với CHÍNH model", "E. Khoá rule hay bị thiếu", "B → Sensei \\| speech \\| normal"):
            self.assertIn(part, text)
        self.assertIn("| có đúng dòng rule | 2 | 0 | 0.0% |", text)
        self.assertIn("| THIẾU đúng dòng rule | 1 | 1 | 100.0% |", text)

    def test_table_rows_keep_the_right_number_of_columns(self):
        for ln in self.build().splitlines():
            if ln.startswith("| B → Sensei"):
                cells = [c for c in ln.replace("\\|", "").split("|")]
                self.assertEqual(len(cells), 5, ln)                      # "", khoá, số thiếu, số vi phạm, ""

    def test_warnings(self):
        self.assertIn("CẢNH BÁO: 3 mẫu có <source> KHÔNG khớp", self.build(source_mismatch=3))
        self.assertIn("2 mẫu không tìm thấy", self.build(unmatched=2))

    def test_empty_result(self):
        text = A.report("x", dict(rows=[], unmatched=0, source_mismatch=0))
        self.assertIn("Không có câu thoại nào được chấm", text)


class Cli(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        d = self._tmp.name
        unl, lab = unl_rec(), lab_rec()
        self.bundle = os.path.join(d, "drive_bundle")
        os.makedirs(self.bundle)
        for name, recs in (("val.jsonl", [unl]), ("val_labeled.jsonl", [lab])):
            with open(os.path.join(self.bundle, name), "w", encoding="utf-8") as f:
                f.write("\n".join(json.dumps(r, ensure_ascii=False) for r in recs) + "\n")
        self.samples = os.path.join(d, "samples.jsonl")
        with open(self.samples, "w", encoding="utf-8") as f:
            f.write("\n".join(json.dumps(s, ensure_ascii=False) for s in
                              (sample(UNL, unl, bad=[2]), sample(LAB, lab))) + "\n")
        self.out = os.path.join(d, "report.md")

    def tearDown(self):
        self._tmp.cleanup()

    def run_cli(self, *extra):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = A.main(["--bundle", self.bundle, "--samples", f"qwen={self.samples}", *extra])
        return code, buf.getvalue()

    def test_end_to_end_with_bundle_and_out_file(self):
        code, out = self.run_cli("--out", self.out, "--cap", "3")
        self.assertEqual(code, 0)
        self.assertIn("## qwen", out)
        with open(self.out, encoding="utf-8") as f:
            self.assertEqual(f.read(), out)

    def test_explicit_val_paths(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            A.main(["--val", os.path.join(self.bundle, "val.jsonl"), "--val-labeled", os.path.join(self.bundle, "val_labeled.jsonl"),
                    "--samples", self.samples])
        self.assertIn("Câu thoại được chấm", buf.getvalue())

    def test_missing_inputs_are_clear_errors(self):
        with self.assertRaises(SystemExit):
            A.main(["--samples", self.samples])                                  # thiếu bundle
        with self.assertRaises(SystemExit):
            A.main(["--bundle", self.bundle, "--samples", os.path.join(self._tmp.name, "nope.jsonl")])
        with self.assertRaises(SystemExit):
            A.main(["--bundle", os.path.join(self._tmp.name, "nope"), "--samples", self.samples])

    def test_parse_samples_arg(self):
        self.assertEqual(A.parse_samples_arg("qwen=runs/a/samples.jsonl"), ("qwen", "runs/a/samples.jsonl"))
        name, path = A.parse_samples_arg(self.samples)
        self.assertEqual(path, self.samples)


if __name__ == "__main__":
    unittest.main(verbosity=2)
