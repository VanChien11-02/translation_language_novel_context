"""Test cho s3_compare bằng dữ liệu giả (không cần SQL Server). Chạy trong src/STAGE3_TRANSLATE/tests_s3:  python test_s3_compare.py"""
import _paths  # noqa: F401  (phải đứng TRƯỚC các import s3_*)
import csv
import json
import os
import tempfile
import unittest

import s3_compare as K
import s3_common as C

import step9_context as S9
from step5_pronoun_rules import pos


def para(ch, n, source, gold, mode="narration"):
    return dict(chapter=ch, para=n, source=source, target=gold, mode=mode, brk=False, conf=False, pos=pos(ch, n))


def make_world():
    paras = {91: [para(91, 1, '"Sensei, are you okay?" Arona asked.', "“Thầy ơi, thầy có sao không?” Arona hỏi.", "speech"),
                  para(91, 2, "He nodded and boarded the Atra-Hasis Ark quietly.", "Anh gật đầu rồi lặng lẽ bước lên tàu Atra-Hasis."),
                  para(91, 3, '"What is your purpose here?" Anubis asked.', "“Mục đích của ông khi tới đây là gì?” Anubis hỏi.", "speech"),
                  para(91, 4, "P/s: this is a translator note.", "Ghi chú của người dịch."),
                  para(91, 5, "Gold missing paragraph.", None)],
             92: [para(92, 1, "Arona smiled brightly at everyone in the room.", "Arona mỉm cười rạng rỡ với mọi người trong phòng.")]}
    glossary = [dict(src="Atra-Hasis Ark", tgt="tàu Atra-Hasis", note=None, keep=False, rx=[S9.word_rx("Atra-Hasis Ark")]),
                dict(src="Darling", tgt="Chàng", note=None, keep=False, rx=[S9.word_rx("Darling")])]
    return dict(paras=paras, glossary=glossary, chars={}, by_name={}, rules={})


def row(ch, chunk_id, nums, outputs, status="ok", calls=1, soft=()):
    return dict(chunk_id=chunk_id, chapter=ch, para_ids=[f"P{i}" for i in range(1, len(nums) + 1)], para_numbers=nums, status=status, calls=calls,
                soft=list(soft), output="\n".join(f"[P{i}] {t}" for i, t in enumerate(outputs, 1)))


GOOD91 = ["“Thầy ơi, thầy có sao không?” Arona hỏi.", "Anh gật đầu rồi lặng lẽ bước lên tàu Atra-Hasis.", "“Mục đích của ông khi tới đây là gì?” Anubis hỏi.",
          "Ghi chú của người dịch.", "x"]
BAD91 = ["“Em ơi, ngươi có sao không?” Arona hỏi.", "Anh gật đầu rồi lặng lẽ bước lên con tàu Ark-Hasis.", "“Mục đích của ngươi khi tới đây là gì?” Anubis hỏi.",
         "Ghi chú.", "y"]
R92 = row(92, "c92", [1], ["Arona mỉm cười rạng rỡ với mọi người trong phòng."])


class Metrics(unittest.TestCase):
    def test_chrf(self):
        self.assertEqual(K.chrf("Xin chào thế giới", "xin chào  thế giới"), 1.0)
        self.assertLess(K.chrf("hoàn toàn khác biệt", "không giống gì cả"), 0.4)
        near = K.chrf("Anh gật đầu bước lên tàu", "Anh gật đầu rồi bước lên tàu")        # thiếu một từ: cao nhưng chưa tuyệt đối
        self.assertTrue(0.6 < near < 1.0, near)
        self.assertEqual((K.chrf("", ""), K.chrf("abc", ""), K.chrf("", "abc")), (1.0, 0.0, 0.0))

    def test_address_set_ignores_third_person_phrases(self):
        self.assertEqual(K.address_set("Em nghĩ cô ấy và thầy ta đều ổn, tôi tin ngươi"), {"em", "tôi", "ngươi"})


class CompareRun(unittest.TestCase):
    def run_of(self, ch91_out, status="ok"):
        rows = [row(91, "c91", [1, 2, 3, 4, 5], ch91_out, status=status), R92]
        return K.compare_run(make_world(), [91, 92], rows)

    def test_identical_translation_scores_perfect_and_notes_are_skipped(self):
        r = self.run_of(GOOD91)
        got = {(p["chapter"], p["para"]) for p in r["paragraphs"]}
        self.assertEqual(got, {(91, 1), (91, 2), (91, 3), (92, 1)})     # đoạn 4 là ghi chú, đoạn 5 không có bản dịch người
        self.assertTrue(all(p["chrf"] == 1.0 for p in r["paragraphs"]))
        self.assertEqual(r["overall"]["pron_match"], 1.0)

    def test_pronoun_mismatch_is_counted_and_listed(self):
        r = self.run_of(BAD91)
        self.assertEqual(r["overall"]["speech_paras"], 2)
        self.assertEqual(r["overall"]["pron_match"], 0.0)
        self.assertIn(("ngươi", 2), r["only_machine"])
        self.assertIn(("ông", 1), r["only_gold"])

    def test_glossary_miss_counts_only_when_gold_used_the_term(self):
        r = self.run_of(BAD91)
        g = {x["term"]: x for x in r["glossary"]}["Atra-Hasis Ark"]
        self.assertEqual((g["n"], g["gold_has"], g["machine_misses"], g["gold_lacks"]), (1, 1, 1, 0))
        self.assertEqual(r["overall"]["term_miss"], 1)

    def test_term_the_human_did_not_use_is_reported_as_conflict_not_miss(self):
        w = make_world()
        w["paras"][91][0]["source"] = '"Darling, are you okay?" Arona asked.'          # gold giữ 'Thầy', không dùng 'Chàng'
        r = K.compare_run(w, [91], [row(91, "c91", [1, 2, 3, 4, 5], GOOD91)])
        g = {x["term"]: x for x in r["glossary"]}["Darling"]
        self.assertEqual((g["machine_misses"], g["gold_lacks"]), (0, 1))

    def test_failed_chunk_is_excluded_and_counted(self):
        r = self.run_of(GOOD91, status="failed")
        self.assertEqual({p["chapter"] for p in r["paragraphs"]}, {92})
        self.assertEqual(r["statuses"], {"failed": 1, "ok": 1})
        self.assertEqual(r["per_chapter"][92]["failed"], 0)

    def test_missing_names_lower_name_recall(self):
        w = make_world()
        w["paras"][91][1]["target"] = "Anh gật đầu rồi cùng Anubis và Arona bước lên tàu Atra-Hasis."
        full = K.compare_run(w, [91], [row(91, "c91", [1, 2, 3, 4, 5], ["x", "Anh gật đầu rồi cùng Anubis và Arona bước lên tàu Atra-Hasis.", "y", "z", "t"])])
        lost = K.compare_run(w, [91], [row(91, "c91", [1, 2, 3, 4, 5], ["x", "Anh gật đầu rồi bước lên tàu.", "y", "z", "t"])])
        self.assertGreater(full["overall"]["name_recall"], lost["overall"]["name_recall"])

    def test_retried_and_review_counts_per_chapter(self):
        rows = [row(91, "c91", [1, 2, 3, 4, 5], GOOD91, calls=7, status="needs_review"), R92]
        r = K.compare_run(make_world(), [91, 92], rows)
        self.assertEqual((r["per_chapter"][91]["retried"], r["per_chapter"][91]["needs_review"]), (1, 1))

    def test_last_line_wins_when_a_chunk_was_redone(self):
        d = tempfile.mkdtemp()
        with open(os.path.join(d, "translated_chunks_ch91.jsonl"), "w", encoding="utf-8") as f:
            for st in ("failed", "ok"):
                f.write(json.dumps(row(91, "c91", [1, 2, 3, 4, 5], GOOD91, status=st), ensure_ascii=False) + "\n")
            f.write('{"chunk_id": "cut')                                   # dòng cuối bị cắt dở
        rows = K.load_run(d)
        self.assertEqual([r["status"] for r in rows], ["ok"])

    def test_compare_accepts_experimental_run(self):
        item = dict(row(91, "c91", [1, 2, 3, 4, 5], GOOD91), compat_mode="experimental", compat_override_reason="thiếu metadata")
        result = K.compare_run(make_world(), [91], [item])
        self.assertEqual(result["compat_mode"], "experimental")
        self.assertIn("experimental", K.render_markdown({"test-run": result}, [91]))


class StaleRows(unittest.TestCase):
    """Một kết quả dịch từ nguồn ĐÃ ĐỔI không được đem so với bản dịch người."""

    def sha_of(self, w, ch, lo, hi):
        import step12_export as S12
        by = {p["para"]: p["source"] for p in w["paras"][ch]}
        return S12.sha("\n".join(by[n] for n in range(lo, hi)))

    def test_rows_matching_the_current_source_are_kept_and_stale_ones_dropped(self):
        w = make_world()
        good = dict(row(91, "c91", [1, 2, 3], GOOD91[:3]), source_sha=self.sha_of(w, 91, 1, 4), para_start=1, para_end=4)
        r = K.compare_run(w, [91], [good])
        self.assertEqual((len(r["paragraphs"]), r["stale_rows"], r["unverified_rows"]), (3, 0, 0))
        w["paras"][91][1]["source"] = "He never boarded anything at all that day."             # nguồn trong DB đổi sau khi dịch
        r = K.compare_run(w, [91], [good])
        self.assertEqual((len(r["paragraphs"]), r["stale_rows"]), (0, 1))

    def test_legacy_rows_without_source_sha_are_kept_but_counted(self):
        r = K.compare_run(make_world(), [91], [row(91, "c91", [1, 2, 3, 4, 5], GOOD91)])
        self.assertEqual((len(r["paragraphs"]) > 0, r["stale_rows"], r["unverified_rows"]), (True, 0, 1))
        self.assertIn("không xác thực được", K.render_markdown({"x": r}, [91]))

    def test_rows_of_other_chapters_are_ignored(self):
        r = K.compare_run(make_world(), [91], [R92])
        self.assertEqual((r["paragraphs"], r["unverified_rows"]), ([], 0))


class TwoRuns(unittest.TestCase):
    def setUp(self):
        w = make_world()
        self.results = {"base": K.compare_run(w, [91, 92], [row(91, "c91", [1, 2, 3, 4, 5], BAD91), R92]),
                        "rules": K.compare_run(w, [91, 92], [row(91, "c91", [1, 2, 3, 4, 5], GOOD91), R92])}

    def test_diff_lists_improved_paragraphs(self):
        worse, better = K.diff_runs(self.results["base"], self.results["rules"])
        self.assertEqual(worse, [])
        self.assertEqual({(b["chapter"], b["para"]) for b in better}, {(91, 1), (91, 2), (91, 3)})
        self.assertTrue(all(b["delta"] > 0 for b in better))

    def test_markdown_and_files(self):
        d = tempfile.mkdtemp()
        paths = K.write_outputs(self.results, [91, 92], d)
        names = {os.path.basename(p) for p in paths}
        for want in ("compare_91-92.md", "compare_base_paragraphs.csv", "compare_rules_paragraphs.csv", "diff_base_vs_rules_better.csv",
                     "diff_base_vs_rules_worse.csv", "compare_base_glossary.csv"):
            self.assertIn(want, names)
        with open(os.path.join(d, "compare_91-92.md"), encoding="utf-8") as f:
            md = f.read()
        self.assertIn("Thay đổi so với 'base'", md)
        with open(os.path.join(d, "compare_base_paragraphs.csv"), encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(float(rows[0]["chrf"]), min(float(r["chrf"]) for r in rows))   # đoạn tệ nhất đứng đầu


if __name__ == "__main__":
    unittest.main()
