"""Test cho s3_merge (không cần DB, không cần GPU). Chạy trong src/STAGE3_TRANSLATE/tests_s3:  python test_s3_merge.py"""
import _paths  # noqa: F401  (phải đứng TRƯỚC các import s3_*)
import csv
from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import tempfile
import unittest

import s3_export_pending as E
import s3_merge as M
import s3_run as R
import test_s3_import as TI

STRICT_IDENTITY = {"compat_mode": "strict"}
STRICT_FP = R.fingerprint(STRICT_IDENTITY)


def result_rows(rows, run_id):
    rows = {cid: dict(row, run_id=run_id, run_fingerprint=STRICT_FP) for cid, row in rows.items()}
    row = next(iter(rows.values()))
    row["output"] = row["output"].replace("dịch 0.2", "dịch 0.2 rồi bình tĩnh bước qua cánh cửa, nhìn quanh căn phòng")
    return rows


class Merge(unittest.TestCase):
    def setUp(self):
        self.pending, rows, _, self.recs = TI.fixtures()
        self.rows = result_rows(rows, "test-run")
        self.c0, self.c1 = (r["chunk_id"] for r in self.recs)

    def write_manifest(self, d, run_id="test-run", fp=STRICT_FP):
        with open(os.path.join(d, "run_manifest.json"), "w", encoding="utf-8") as f:
            json.dump(dict(run_id=run_id, run_fingerprint=fp, identity=STRICT_IDENTITY), f)

    def merged(self, pending=True):
        return M.merge_chapter(2, self.rows, self.pending if pending else {})

    def test_order_and_scene_separator_between_chunks(self):
        m = self.merged()
        self.assertEqual([e["para"] for e in m["entries"]], [1, 2, 3, 4, 5])
        self.assertEqual([e["scene_before"] for e in m["entries"]], [False, False, False, True, False])   # chunk đầu không có '***' phía trước
        text = M.render(2, m["entries"])
        self.assertTrue(text.startswith("Chương 2\n\ndịch 0.1\n\n"))
        self.assertIn("dịch 0.3\n\n***\n\ndịch 1.1", text)

    def test_refs_use_real_paragraph_numbers_and_mark_review(self):
        self.rows[self.c1]["status"] = "needs_review"
        text = M.render(2, self.merged()["entries"], refs=True)
        self.assertIn("[2-1] dịch 0.1", text)
        self.assertIn("[2-4]⚠ dịch 1.1", text)
        self.assertIn("[2-5]⚠ dịch 1.2", text)

    def test_failed_chunk_shows_source_sentences(self):
        self.rows[self.c0]["status"] = "failed"
        m = self.merged()
        self.assertEqual(m["counts"], {"missing": 3, "ok": 2})
        self.assertTrue(m["entries"][0]["text"].startswith(M.MISSING + " Arona walked into the room"))

    def test_chunk_never_translated_is_a_gap_not_a_crash(self):
        del self.rows[self.c1]
        m = self.merged()
        self.assertEqual(m["counts"]["missing"], 2)
        self.assertEqual(m["flags"][1]["status"], "not_translated")

    def test_without_pending_failed_chunk_has_generic_gap_line(self):
        self.rows[self.c0]["status"] = "failed"
        m = self.merged(pending=False)
        self.assertEqual(m["entries"][0]["text"], f"{M.MISSING} (đoạn 1-3)")
        self.assertEqual([e["scene_before"] for e in m["entries"]], [False, False, False])   # không có pending: không biết cảnh

    def test_output_missing_a_label_counts_as_not_translated(self):
        self.rows[self.c0]["output"] = "[P1] chỉ một đoạn"
        self.assertEqual(self.merged()["counts"]["missing"], 3)

    def test_result_with_another_context_is_never_shown_as_a_translation(self):
        pending_b = {cid: dict(rec, context_hash="b" * 64) for cid, rec in self.pending.items()}        # rule đã sửa sau khi dịch
        m = M.merge_chapter(2, self.rows, pending_b)
        self.assertEqual(m["counts"], {"missing": 5})
        self.assertEqual(dict(m["invalid"]), {"context_mismatch": 2})
        text = M.render(2, m["entries"])
        self.assertNotIn("dịch 0.1", text)                                                      # bản dịch cũ không lọt vào file đọc
        self.assertIn(M.MISSING + " Arona walked into the room", text)
        self.assertEqual([f["invalid_reason"] for f in m["flags"]], ["context_mismatch"] * 2)

    def test_results_of_another_run_are_refused(self):
        m = M.merge_chapter(2, self.rows, self.pending, expected_fp="fp-khac")
        self.assertEqual((m["counts"], dict(m["invalid"])), ({"missing": 5}, {"run_mismatch": 2}))
        self.assertEqual(M.merge_chapter(2, self.rows, self.pending, expected_fp=STRICT_FP)["counts"], {"ok": 5})

    def test_legacy_rows_are_shown_as_untranslated_unless_trusted(self):
        for r in self.rows.values():
            del r["context_hash"], r["run_fingerprint"]
        m = M.merge_chapter(2, self.rows, self.pending, expected_fp=STRICT_FP)
        self.assertEqual((m["counts"], dict(m["invalid"])), ({"missing": 5}, {"legacy_unverified": 2}))
        self.assertEqual(M.merge_chapter(2, self.rows, self.pending, expected_fp=STRICT_FP, trust_legacy=True)["counts"], {"ok": 5})

    def test_reordered_or_missing_para_ids_become_a_gap(self):
        ids = self.rows[self.c0]["para_ids"]
        self.rows[self.c0]["para_ids"] = [ids[1], ids[0], ids[2]]
        self.rows[self.c1]["para_ids"] = self.rows[self.c1]["para_ids"][:1]
        m = M.merge_chapter(2, self.rows, self.pending)
        self.assertEqual((m["counts"], dict(m["invalid"])), ({"missing": 5}, {"bad_para_ids": 2}))

    def test_without_pending_it_is_an_unvalidated_preview(self):
        m = M.merge_chapter(2, self.rows, {})
        self.assertFalse(m["validated"])
        self.assertEqual({f["validated"] for f in m["flags"]}, {"no"})
        self.assertTrue(M.merge_chapter(2, self.rows, self.pending)["validated"])
        self.rows[self.c0]["para_numbers"] = self.rows[self.c0]["para_numbers"][:-1]               # lệch độ dài: không zip cắt ngắn
        self.assertEqual(M.merge_chapter(2, self.rows, {})["invalid"]["bad_para_ids"], 1)

    def test_cli_refuses_mixed_runs_and_warns_without_pending(self):
        d = tempfile.mkdtemp()
        runs = []
        for name, fp in (("lan_01", "fpA"), ("lan_02", "fpB")):
            rd = os.path.join(d, name)
            os.makedirs(rd)
            self.write_manifest(rd, name, fp)
            with open(os.path.join(rd, "translated_chunks_ch2.jsonl"), "w", encoding="utf-8") as f:
                for r in self.rows.values():
                    f.write(json.dumps(dict(r, run_id=name, run_fingerprint=fp), ensure_ascii=False) + "\n")
            runs.append(rd)
        buf = StringIO()
        with redirect_stdout(buf):
            self.assertEqual(M.main(["--translated", *runs, "--preview", "--out", os.path.join(d, "o")]), 2)
        self.assertIn("--run", buf.getvalue())
        buf = StringIO()
        with redirect_stdout(buf):
            self.assertEqual(M.main(["--translated", runs[0], "--preview", "--out", os.path.join(d, "o2")]), 0)
        self.assertIn(M.PREVIEW, buf.getvalue())

    def test_cli_reports_invalid_chunks(self):
        d = tempfile.mkdtemp()
        pd, td = os.path.join(d, "p"), os.path.join(d, "t")
        os.makedirs(pd)
        os.makedirs(td)
        self.write_manifest(td)
        E.write_pending(pd, [dict(r, context_hash="b" * 64) for r in self.recs], 2, {"sha256": {}}, [], True)
        with open(os.path.join(td, "translated_chunks_ch2.jsonl"), "w", encoding="utf-8") as f:
            for r in self.rows.values():
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        buf = StringIO()
        with redirect_stdout(buf):
            M.main(["--translated", td, "--pending", pd, "--out", os.path.join(d, "o")])
        self.assertIn("2 chunk KHÔNG HỢP LỆ (context_mismatch)", buf.getvalue())
        with open(os.path.join(d, "o", "chuong_2_flags.csv"), encoding="utf-8-sig") as f:
            self.assertEqual({r["invalid_reason"] for r in csv.DictReader(f)}, {"context_mismatch"})

    def test_machine_title_is_validated_against_the_pending_title(self):
        w = TI.X.make_world()
        rec = E.build_title_record(w, 2, "A Guide")
        row = dict(chunk_id=rec["chunk_id"], chapter=2, chunk_index=-1, para_start=0, para_end=1, para_ids=["P1"], para_numbers=[0], status="ok",
                   output="[P1] Cẩm Nang", source_sha=rec["source_hash"], context_hash=rec["context_hash"],
                   run_id="test-run", run_fingerprint="fp-test", kind="title")
        cid = rec["chunk_id"]
        pending = {cid: rec}
        self.assertEqual(M.titles_machine({cid: row}, pending, "fp-test"), {2: "Cẩm Nang"})
        self.assertEqual(M.titles_machine({cid: dict(row, context_hash="b" * 64)}, pending, "fp-test"), {})
        self.assertEqual(M.titles_machine({cid: dict(row, run_fingerprint="fp-khac")}, pending, "fp-test"), {})
        self.assertEqual(M.titles_machine({cid: row}, {}, "fp-test"), {})

    def test_old_pending_without_scene_start_gives_no_separator(self):
        for r in self.pending.values():
            del r["scene_start"]
        self.assertTrue(all(not e["scene_before"] for e in self.merged()["entries"]))

    def test_files_and_flags_csv(self):
        self.rows[self.c1].update(status="needs_review", hard=["cjk"], soft=["glossary_missing"], calls=7, split=True, details={"cjk": [{"count": 2}]})
        d = tempfile.mkdtemp()
        paths = M.write_chapter(d, 2, self.merged())
        self.assertEqual([os.path.basename(p) for p in paths], ["chuong_2_vi.txt", "chuong_2_vi_refs.txt", "chuong_2_flags.csv"])
        with open(paths[2], encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual((rows[1]["status"], rows[1]["hard"], rows[1]["soft"], rows[1]["calls"], rows[1]["para_start"], rows[1]["para_end"]),
                         ("needs_review", "cjk", "glossary_missing", "7", "4", "5"))
        self.assertIn("count", rows[1]["details"])

    def test_heading_with_and_without_title(self):
        e = self.merged()["entries"]
        self.assertTrue(M.render(2, e, title="Cẩm Nang Du Hành").startswith("Chương 2: Cẩm Nang Du Hành\n\n"))
        self.assertTrue(M.render(2, e, refs=True, title="Cẩm Nang Du Hành").startswith("Chương 2: Cẩm Nang Du Hành\n\n[2-1] "))
        self.assertTrue(M.render(2, e).startswith("Chương 2\n\n"))

    def test_title_priority_vietnamese_then_machine_then_manifest_then_en_file(self):
        self.assertEqual(M.resolve_title(2, {2: "Việt tay"}, {2: "Việt máy"}, {2: "Manifest EN"}, {2: "File EN"}), ("Việt tay", "vi"))
        self.assertEqual(M.resolve_title(2, {}, {2: "Việt máy"}, {2: "Manifest EN"}, {2: "File EN"}), ("Việt máy", "machine"))
        self.assertEqual(M.resolve_title(2, {}, {}, {2: "Manifest EN"}, {2: "File EN"}), ("Manifest EN", "en"))
        self.assertEqual(M.resolve_title(2, {}, {}, {}, {2: "File EN"}), ("File EN", "en"))
        self.assertEqual(M.resolve_title(2, {}, {}, {}, {}), (None, None))

    def test_clean_title(self):
        self.assertEqual(M.clean_title('  “Cẩm Nang\n Du Hành”  '), "Cẩm Nang Du Hành")
        self.assertEqual(M.clean_title("Chương 101: Cẩm Nang"), "Cẩm Nang")
        self.assertEqual(M.clean_title(None), "")

    def write_title_file(self, d, chapter=2, status="ok", text="Cẩm Nang Du Hành", name=None):
        row = dict(chunk_id="t%d" % chapter, chapter=chapter, chunk_index=-1, para_start=0, para_end=1, para_ids=["P1"], para_numbers=[0], status=status,
                   output=f"[P1] {text}", kind="title")
        path = os.path.join(d, name or f"translated_titles_ch{chapter}.jsonl")
        with open(path, "w", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        return path

    def test_machine_titles_found_in_dir_glob_and_as_sibling_of_the_chunk_file(self):
        d = tempfile.mkdtemp()
        title_file = self.write_title_file(d)
        chunk_file = os.path.join(d, "translated_chunks_ch2.jsonl")
        with open(chunk_file, "w", encoding="utf-8") as f:
            f.write("")
        for spec in (d, os.path.join(d, "translated_*_ch2.jsonl"), chunk_file):
            self.assertEqual(M.find_title_files([spec]), [title_file])
        self.assertEqual(M.find_title_files([tempfile.mkdtemp()]), [])

    def test_failed_title_is_ignored(self):
        d = tempfile.mkdtemp()
        path = self.write_title_file(d, status="failed")
        rows = {row["chunk_id"]: row for _, row in R.read_rows([path])}
        self.assertEqual(M.titles_machine(rows), {})

    def test_chunk_loading_never_picks_up_title_files(self):
        d = tempfile.mkdtemp()
        self.write_title_file(d)
        with self.assertRaises(FileNotFoundError):
            M.load_for_merge([d])                                                      # chỉ có file tiêu đề: không có chunk nào

    def test_review_csv_round_trips_through_titles_vi(self):
        d = tempfile.mkdtemp()
        path = M.write_titles_review(d, [dict(chapter=2, title_en="A Guide", title_machine="Cẩm Nang", title_vi="Cẩm Nang", source="machine"),
                                         dict(chapter=3, title_en="Other", title_machine="", title_vi="", source="en")])
        with open(path, "rb") as f:
            self.assertEqual(f.read(3), b"\xef\xbb\xbf")
        self.assertEqual(M.titles_vi(None, path), {2: "Cẩm Nang"})                       # dòng title_vi trống không thành tiêu đề

    def test_titles_vi_from_args_and_csv(self):
        d = tempfile.mkdtemp()
        path = os.path.join(d, "t.csv")
        with open(path, "w", encoding="utf-8-sig", newline="") as f:
            f.write("chapter,title_vi\n101,Từ CSV\n102,\n103,Chương ba: có dấu hai chấm\n")
        self.assertEqual(M.titles_vi(["101=Từ dòng lệnh", "104=Có = dấu bằng"], path), {101: "Từ dòng lệnh", 103: "Chương ba: có dấu hai chấm", 104: "Có = dấu bằng"})
        for bad in ("101", "x=Tên", "101="):
            with self.assertRaises(ValueError):
                M.titles_vi([bad])

    def test_titles_from_en_file_and_manifest(self):
        d = tempfile.mkdtemp()
        en = os.path.join(d, "en.txt")
        with open(en, "w", encoding="utf-8") as f:
            f.write("Chapter 2: A Travel Guide\n\nArona smiled.\n\nChapter 3:\n\nPlana waved.\n")
        self.assertEqual(M.titles_from_en(en), {2: "A Travel Guide"})            # chương không có tiêu đề bị bỏ
        pd = os.path.join(d, "p")
        os.makedirs(pd)
        E.write_pending(pd, self.recs, 2, {"sha256": {}}, [], True, title_en="Từ manifest")
        self.assertEqual(M.titles_from_manifests([pd]), {2: "Từ manifest"})
        self.assertEqual(M.titles_from_manifests(None), {})

    def test_cli_uses_machine_title_then_the_edited_csv(self):
        d = tempfile.mkdtemp()
        pd, td, out = (os.path.join(d, x) for x in ("p", "t", "o"))
        os.makedirs(pd)
        os.makedirs(td)
        self.write_manifest(td)
        E.write_pending(pd, self.recs, 2, {"sha256": {}}, [], True, title_en="A Travel Guide")
        with open(os.path.join(td, "translated_chunks_ch2.jsonl"), "w", encoding="utf-8") as f:
            for r in self.rows.values():
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        rec = E.build_title_record(TI.X.make_world(), 2, "A Travel Guide")
        with open(os.path.join(pd, "pending_titles_ch2.jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        title_path = self.write_title_file(td, text="Cẩm Nang Du Hành")
        with open(title_path, encoding="utf-8") as f:
            row = json.load(f)
        row.update(chunk_id=rec["chunk_id"], source_sha=rec["source_hash"], context_hash=rec["context_hash"],
                   run_id="test-run", run_fingerprint=STRICT_FP, compat_mode="strict")
        with open(title_path, "w", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        M.main(["--translated", td, "--pending", pd, "--out", out])
        with open(os.path.join(out, "chuong_2_vi.txt"), encoding="utf-8") as f:
            self.assertTrue(f.read().startswith("Chương 2: Cẩm Nang Du Hành\n"))
        review = os.path.join(out, "titles_review.csv")
        with open(review, encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual((rows[0]["title_en"], rows[0]["title_machine"], rows[0]["title_vi"], rows[0]["source"]),
                         ("A Travel Guide", "Cẩm Nang Du Hành", "Cẩm Nang Du Hành", "machine"))
        rows[0]["title_vi"] = "Cẩm Nang Du Hành Giữa Các Kivotos"                        # người dùng chỉnh tay trong Excel
        with open(review, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
        M.main(["--translated", td, "--pending", pd, "--out", out, "--titles-vi", review])      # đọc và ghi cùng một file
        with open(os.path.join(out, "chuong_2_vi.txt"), encoding="utf-8") as f:
            self.assertTrue(f.read().startswith("Chương 2: Cẩm Nang Du Hành Giữa Các Kivotos\n"))
        with open(review, encoding="utf-8-sig", newline="") as f:
            self.assertEqual(list(csv.DictReader(f))[0]["source"], "vi")
        M.main(["--translated", td, "--pending", pd, "--out", out, "--title-vi", "2=Tay đặt lại"])     # --title-vi thắng cả CSV lẫn model
        with open(os.path.join(out, "chuong_2_vi.txt"), encoding="utf-8") as f:
            self.assertTrue(f.read().startswith("Chương 2: Tay đặt lại\n"))

    def test_cli_writes_the_title_into_both_files(self):
        d = tempfile.mkdtemp()
        pd, td, out = (os.path.join(d, x) for x in ("p", "t", "o"))
        os.makedirs(pd)
        os.makedirs(td)
        self.write_manifest(td)
        E.write_pending(pd, self.recs, 2, {"sha256": {}}, [], True, title_en="A Travel Guide")
        with open(os.path.join(td, "translated_chunks_ch2.jsonl"), "w", encoding="utf-8") as f:
            for r in self.rows.values():
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        M.main(["--translated", td, "--pending", pd, "--out", out, "--title-vi", "2=Cẩm Nang Du Hành"])
        for name in ("chuong_2_vi.txt", "chuong_2_vi_refs.txt"):
            with open(os.path.join(out, name), encoding="utf-8") as f:
                self.assertTrue(f.read().startswith("Chương 2: Cẩm Nang Du Hành\n"), name)
        M.main(["--translated", td, "--pending", pd, "--out", out])                  # không có bản Việt: dùng tiêu đề EN trong manifest
        with open(os.path.join(out, "chuong_2_vi.txt"), encoding="utf-8") as f:
            self.assertTrue(f.read().startswith("Chương 2: A Travel Guide\n"))

    def test_load_and_cli_end_to_end(self):
        d = tempfile.mkdtemp()
        pd, td, out = (os.path.join(d, x) for x in ("p", "t", "o"))
        os.makedirs(pd)
        os.makedirs(td)
        self.write_manifest(td)
        E.write_pending(pd, self.recs, 2, {"sha256": {}}, [], True)
        with open(os.path.join(td, "translated_chunks_ch2.jsonl"), "w", encoding="utf-8") as f:
            for r in self.rows.values():
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        self.assertEqual(M.main(["--translated", td, "--pending", pd, "--out", out]), 0)
        with open(os.path.join(out, "chuong_2_vi.txt"), encoding="utf-8") as f:
            self.assertIn("***", f.read())


class MergeRunContract(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.pending, self.translated, self.out = (root / name for name in ("pending", "translated", "out"))
        self.pending.mkdir()
        self.translated.mkdir()
        _, rows, _, recs = TI.fixtures()
        self.rows = list(result_rows(rows, "chosen").values())
        self.chunk_file = self.translated / "translated_chunks_ch2.jsonl"
        self.pending_file = self.pending / "pending_chunks_ch2.jsonl"
        E.write_pending(str(self.pending), recs, 2, {"sha256": {}}, [], True, title_en="A Travel Guide")
        self.write_rows(self.chunk_file, self.rows)
        self.manifest = self.translated / "run_manifest.json"
        self.manifest.write_text(json.dumps(dict(run_id="chosen", run_fingerprint=STRICT_FP, identity=STRICT_IDENTITY)), encoding="utf-8")

    def write_rows(self, path, rows):
        path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")

    def run_merge(self, *extra, translated=None, pending=True):
        args = ["--translated", *(translated or [str(self.translated)]), "--out", str(self.out)]
        if pending:
            args += ["--pending", str(self.pending_file)]
        buf = StringIO()
        with redirect_stdout(buf):
            code = M.main(args + list(extra))
        return code, buf.getvalue()

    def test_filters_run_before_last_row_and_skips_chapters_outside_pending(self):
        row = self.rows[0]
        self.write_rows(self.chunk_file, [
            *self.rows,
            dict(row, run_id="foreign", output=row["output"].replace("dịch", "SAI RUN")),
            dict(row, run_fingerprint="other-fp", output=row["output"].replace("dịch", "SAI FP")),
            dict(row, chapter=3, chunk_id="unexpected"),
        ])
        code, log = self.run_merge()
        self.assertEqual(code, 0)
        self.assertIn("other_run=2", log)
        self.assertIn("3", log.split("bỏ qua")[-1])
        self.assertIn("dịch 0.1", (self.out / "chuong_2_vi.txt").read_text(encoding="utf-8"))
        self.assertFalse((self.out / "chuong_3_vi.txt").exists())

    def test_result_without_chapter_goes_through_chunk_validation(self):
        broken = dict(self.rows[0])
        del broken["chapter"]
        self.write_rows(self.chunk_file, [broken, self.rows[1]])
        code, log = self.run_merge()
        self.assertEqual(code, 0)
        self.assertIn("chunk_mismatch", log)
        output = (self.out / "chuong_2_vi.txt").read_text(encoding="utf-8")
        self.assertIn(M.MISSING, output)
        self.assertIn("dịch 1.1", output)

    def test_title_requires_sibling_pending_and_uses_the_final_row(self):
        rec = E.build_title_record(TI.X.make_world(), 2, "A Travel Guide")
        row = dict(chunk_id=rec["chunk_id"], chapter=2, chunk_index=-1, para_start=0, para_end=1,
                   para_ids=["P1"], para_numbers=[0], status="ok", output="[P1] Cẩm Nang",
                   source_sha=rec["source_hash"], context_hash=rec["context_hash"],
                   run_id="chosen", run_fingerprint=STRICT_FP, compat_mode="strict", kind="title")
        title_file = self.translated / "translated_titles_ch2.jsonl"
        self.write_rows(title_file, [row])
        read = lambda: (self.out / "chuong_2_vi.txt").read_text(encoding="utf-8")

        self.assertEqual(self.run_merge()[0], 0)
        self.assertTrue(read().startswith("Chương 2: A Travel Guide\n"))

        self.write_rows(self.pending / "pending_titles_ch2.jsonl", [rec])
        self.assertEqual(self.run_merge()[0], 0)
        self.assertTrue(read().startswith("Chương 2: Cẩm Nang\n"))

        self.write_rows(title_file, [row, dict(row, status="failed")])
        self.assertEqual(self.run_merge()[0], 0)
        self.assertTrue(read().startswith("Chương 2: A Travel Guide\n"))

    def test_conflicting_copies_stop_official_merge_but_preview_can_choose(self):
        copy_dir = self.translated.parent / "copy"
        copy_dir.mkdir()
        copy = copy_dir / self.chunk_file.name
        older = dict(self.rows[0], written_at="2026-11-30 07:00:00")
        newer = dict(older, written_at="2026-11-30 08:00:00", output=older["output"].replace("dịch", "Bản mới"))
        self.write_rows(self.chunk_file, [older, self.rows[1]])
        self.write_rows(copy, [newer])
        specs = [str(self.translated), str(copy_dir)]
        code, log = self.run_merge(translated=specs)
        self.assertEqual(code, 2)
        self.assertIn("chỉ truyền một nguồn", log.lower())
        self.assertIn(self.rows[0]["chunk_id"], log)
        self.assertFalse(self.out.exists())

        code, log = self.run_merge("--preview", translated=specs, pending=False)
        self.assertEqual(code, 0)
        self.assertIn(str(copy), log)
        read = (self.out / "chuong_2_vi.txt.preview").read_text(encoding="utf-8")
        self.assertTrue(read.startswith("XEM TRƯỚC, CHƯA XÁC THỰC\n"))
        self.assertIn("Bản mới 0.1", read)
        with (self.out / "chuong_2_flags.csv.preview").open(encoding="utf-8-sig", newline="") as f:
            self.assertEqual({r["validated"] for r in csv.DictReader(f)}, {"no"})
        self.assertFalse((self.out / "chuong_2_vi.txt").exists())

    def test_flags_describe_invalid_missing_and_trusted_legacy_results(self):
        self.write_rows(self.chunk_file, [dict(self.rows[0], context_hash="bad")])
        self.assertEqual(self.run_merge()[0], 0)
        path = self.out / "chuong_2_flags.csv"
        with path.open(encoding="utf-8-sig", newline="") as f:
            self.assertEqual([r["validated"] for r in csv.DictReader(f)], ["invalid:context_mismatch", "missing"])

        old = {k: v for k, v in self.rows[0].items() if k != "run_fingerprint"}
        self.write_rows(self.chunk_file, [old, self.rows[1]])
        self.assertEqual(self.run_merge()[0], 0)
        with path.open(encoding="utf-8-sig", newline="") as f:
            self.assertEqual([r["validated"] for r in csv.DictReader(f)], ["invalid:legacy_unverified", "yes"])

        code, _ = self.run_merge("--trust-legacy")
        self.assertEqual(code, 0)
        with path.open(encoding="utf-8-sig", newline="") as f:
            self.assertEqual([r["validated"] for r in csv.DictReader(f)], ["invalid:legacy_unverified", "yes"])
        code, log = self.run_merge("--preview", "--trust-legacy")
        self.assertEqual(code, 0)
        self.assertIn("legacy_unverified", log)
        with (self.out / "chuong_2_flags.csv.preview").open(encoding="utf-8-sig", newline="") as f:
            first, second = list(csv.DictReader(f))
            self.assertEqual((first["validated"], first["validation_note"], second["validated"]), ("no", "legacy_unverified", "no"))

    def test_experimental_preview_keeps_reason_without_manifest(self):
        self.manifest.unlink()
        self.write_rows(self.chunk_file, [dict(row, compat_mode="experimental", compat_override_reason="chưa có results.json") for row in self.rows])
        self.assertEqual(self.run_merge("--run", "chosen", "--run-fingerprint", STRICT_FP)[0], 2)
        self.assertFalse(self.out.exists())
        self.assertEqual(self.run_merge("--preview")[0], 0)
        for name in ("chuong_2_vi.txt.preview", "chuong_2_vi_refs.txt.preview"):
            self.assertIn("CHẠY THỬ, THIẾU METADATA: chưa có results.json", (self.out / name).read_text(encoding="utf-8"))

    def test_official_merge_without_manifest_requires_both_selection_flags(self):
        self.manifest.unlink()
        self.assertEqual(self.run_merge("--run", "chosen")[0], 2)
        self.assertEqual(self.run_merge("--run-fingerprint", STRICT_FP)[0], 2)
        self.assertFalse(self.out.exists())
        self.assertEqual(self.run_merge("--run", "chosen", "--run-fingerprint", STRICT_FP)[0], 0)

    def test_qa_downgrade_keeps_output_and_writes_audit_fields(self):
        row = self.rows[0]
        marked = dict(row, hard=[], output=row["output"].replace("dịch 0.1", "dịch 0.1 字"))
        self.write_rows(self.chunk_file, [marked, self.rows[1]])
        self.assertEqual(self.run_merge()[0], 0)
        self.assertIn("[2-1]⚠ dịch 0.1 字", (self.out / "chuong_2_vi_refs.txt").read_text(encoding="utf-8"))
        with (self.out / "chuong_2_flags.csv").open(encoding="utf-8-sig", newline="") as f:
            flags = next(csv.DictReader(f))
        self.assertEqual((flags["original_status"], flags["status"], flags["validated"]), ("ok", "needs_review", "yes"))
        self.assertIn("cjk", flags["rechecked_hard"])
        self.assertTrue(flags["qa_version"])
        summary = json.loads((self.out / "merge_summary.json").read_text(encoding="utf-8"))
        self.assertEqual(summary["qa_downgraded"][0]["chunk_id"], row["chunk_id"])

    def test_merge_rechecks_chunks_and_titles_with_manifest_qa_config(self):
        manifest = json.loads(self.manifest.read_text(encoding="utf-8"))
        manifest["identity"] = dict(STRICT_IDENTITY, config={"check": {"length_hard": [0.0, 0.01], "min_chars_for_length": 1}})
        fp = manifest["run_fingerprint"] = R.fingerprint(manifest["identity"])
        self.manifest.write_text(json.dumps(manifest), encoding="utf-8")
        self.write_rows(self.chunk_file, [dict(row, run_fingerprint=fp) for row in self.rows])
        rec = E.build_title_record(TI.X.make_world(), 2, "A Travel Guide")
        self.write_rows(self.pending / "pending_titles_ch2.jsonl", [rec])
        row = dict(chunk_id=rec["chunk_id"], chapter=2, chunk_index=-1, para_start=0, para_end=1,
                   para_ids=["P1"], para_numbers=[0], status="ok", output="[P1] Cẩm Nang",
                   source_sha=rec["source_hash"], context_hash=rec["context_hash"],
                   run_id="chosen", run_fingerprint=fp, compat_mode="strict", kind="title")
        self.write_rows(self.translated / "translated_titles_ch2.jsonl", [row])
        self.assertEqual(self.run_merge()[0], 0)
        summary = json.loads((self.out / "merge_summary.json").read_text(encoding="utf-8"))
        self.assertEqual(summary["qa_config_source"], "manifest")
        self.assertEqual({r["chunk_id"] for r in summary["qa_downgraded"]}, {r["chunk_id"] for r in [*self.rows, row]})


if __name__ == "__main__":
    unittest.main()
