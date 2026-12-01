"""Test cho s3_engine và s3_common (JsonlWriter) bằng model giả. Chạy trong src/STAGE3_TRANSLATE/tests_s3:  python test_s3_engine.py"""
import _paths  # noqa: F401  (phải đứng TRƯỚC các import s3_*)
import json
import os
import tempfile
import unittest

import s3_common as C
import s3_engine as E

SRC = ['"Sensei, are you okay?" Arona asked quietly.', "He nodded slowly and looked at the sky for a long time.",
       '"Yes, thank you."', "The wind was cold, and nobody spoke for a while after that."]
VI = ["“Thầy ơi, thầy có sao không ạ?” Arona khẽ hỏi.", "Anh gật đầu chậm rãi và nhìn lên bầu trời rất lâu.", "“Ừ, cảm ơn em.”",
      "Gió lạnh buốt, và sau đó không ai nói gì một lúc."]


def make_rec(n=4, chunk_id="c1", idx=0):
    paras = [{"id": f"P{i}", "para": 10 + i, "mode": "speech" if i % 2 else "narration", "text": SRC[i - 1]} for i in range(1, n + 1)]
    return {"chunk_id": chunk_id, "chunk_index": idx, "chapter": 5, "para_start": 11, "para_end": 11 + n, "source_hash": "h" + chunk_id, "context_hash": "ctx-" + chunk_id,
            "template_version": "v2", "paras": paras, "context": {"glossary": [], "characters": []}, "prev": None, "examples": None}


def render(rec, drop_last=False):
    """Bản dịch đúng cho các đoạn của rec (theo nội dung nguồn), đánh nhãn theo id của rec."""
    lines = [f"[{p['id']}] {VI[SRC.index(p['text'])]}" for p in rec["paras"]]
    return "\n".join(lines[:-1] if drop_last else lines)


class Scripted:
    """generate giả: trả lời theo kịch bản. script(rec, decode, call_no) -> text."""

    def __init__(self, script):
        self.script, self.calls = script, []

    def __call__(self, rec, decode):
        self.calls.append((rec["chunk_id"], decode.name, len(rec["paras"])))
        return self.script(rec, decode, len(self.calls)), {"tokens_in": 100, "tokens_out": 50, "prompt_sha": "p"}


class Retry(unittest.TestCase):
    def test_ok_on_first_try(self):
        g = Scripted(lambda rec, d, n: render(rec))
        r = E.translate_chunk(make_rec(), g)
        self.assertEqual((r["status"], r["calls"], r["decode"]["name"]), ("ok", 1, "greedy_r110"))
        self.assertEqual(r["tokens_in"], 100)
        self.assertEqual(r["para_numbers"], [11, 12, 13, 14])

    def test_meaning_check_leaves_status_and_retry_unchanged(self):
        g = Scripted(lambda rec, d, n: render(rec).replace("ạ?", "ạ."))
        r = E.translate_chunk(make_rec(), g)
        self.assertIn("meaning_check", r["soft"])
        self.assertEqual(r["details"]["meaning_check"], [{"para": 11, "reason": "missing_question"}])
        self.assertEqual((r["status"], r["calls"]), ("ok", 1))

    def test_flag_details_are_kept_in_the_result(self):
        g = Scripted(lambda rec, d, n: render(rec).replace("Anh gật đầu", "Anh gật đầu " + "ha ha ha " * 4))
        r = E.translate_chunk(make_rec(), g)
        self.assertIn("loop_soft", r["soft"])
        self.assertEqual(r["details"]["loop_soft"][0]["source"], 1)
        json.dumps(r, ensure_ascii=False)                              # phải ghi được ra jsonl

    def test_second_attempt_fixes_missing_last_paragraph(self):
        g = Scripted(lambda rec, d, n: render(rec, drop_last=(n == 1)))
        r = E.translate_chunk(make_rec(), g)
        self.assertEqual((r["status"], r["calls"]), ("ok", 2))
        self.assertEqual(r["decode"]["name"], "greedy_r105")
        self.assertEqual(r["attempts"][0]["hard"], ["para_mismatch"])

    def test_loop_failure_picks_stronger_repetition_penalty(self):
        g = Scripted(lambda rec, d, n: "[P1] " + "ha ha ha " * 30 if n == 1 else render(rec))
        r = E.translate_chunk(make_rec(), g)
        self.assertEqual(r["decode"]["name"], "greedy_r115")

    def test_sampling_is_only_third_whole_attempt(self):
        g = Scripted(lambda rec, d, n: render(rec) if n == 3 else "")
        r = E.translate_chunk(make_rec(), g)
        self.assertEqual(r["decode"]["name"], "sample_t03_s1")
        self.assertFalse(r["decode"]["greedy"])
        self.assertEqual(r["decode"]["seed"], 1)

    def test_split_in_halves_maps_labels_back(self):
        def script(rec, d, n):
            if len(rec["paras"]) == 4:
                return render(rec, drop_last=True)                     # cả chunk luôn thiếu đoạn cuối
            return render(rec)                                         # nửa chunk thì dịch được (nhãn P1.. của nửa)
        g = Scripted(script)
        r = E.translate_chunk(make_rec(), g)
        self.assertEqual(r["status"], "ok")
        self.assertTrue(r["split"])
        self.assertEqual(r["calls"], 5)                                # 3 lần cả chunk + 2 nửa
        self.assertEqual(r["output"].splitlines(), [f"[P{i}] {VI[i - 1]}" for i in range(1, 5)])
        self.assertEqual([c[2] for c in g.calls[3:]], [2, 2])

    def test_split_halves_use_relabelled_ids(self):
        seen = []

        def script(rec, d, n):
            seen.append([p["id"] for p in rec["paras"]])
            return render(rec) if len(rec["paras"]) < 4 else ""
        E.translate_chunk(make_rec(), Scripted(script))
        self.assertEqual(seen[-2:], [["P1", "P2"], ["P1", "P2"]])

    def test_budget_is_respected(self):
        g = Scripted(lambda rec, d, n: "")
        r = E.translate_chunk(make_rec(), g, E.EngineConfig(max_calls=4))
        self.assertLessEqual(len(g.calls), 4)
        self.assertEqual(r["status"], "failed")

    def test_single_paragraph_chunk_cannot_split(self):
        g = Scripted(lambda rec, d, n: "")
        r = E.translate_chunk(make_rec(n=1), g)
        self.assertEqual(r["calls"], 3)
        self.assertFalse(r["split"])

    def test_all_attempts_have_content_flag_gives_needs_review_with_best_attempt(self):
        def script(rec, d, n):
            return render(rec).replace("khẽ hỏi", "khẽ 询问") if n != 2 else render(rec, drop_last=True)
        g = Scripted(script)
        r = E.translate_chunk(make_rec(), g, E.EngineConfig(allow_split=False))
        self.assertEqual(r["status"], "needs_review")                  # cấu trúc đúng, còn chữ Hán
        self.assertIn("cjk", r["hard"])
        self.assertIn("[P4]", r["output"])

    def test_structural_failure_is_failed(self):
        r = E.translate_chunk(make_rec(), Scripted(lambda rec, d, n: "[P1] chỉ một đoạn"), E.EngineConfig(allow_split=False))
        self.assertEqual(r["status"], "failed")

    def test_generate_exception_is_logged_and_retried(self):
        def boom(rec, decode):
            boom.n += 1
            if boom.n == 1:
                raise RuntimeError("CUDA out of memory")
            return render(rec), {}
        boom.n = 0
        r = E.translate_chunk(make_rec(), boom)
        self.assertEqual(r["status"], "ok")
        self.assertIn("CUDA out of memory", r["attempts"][0]["error"])

    def test_fallback_model_is_used_last(self):
        calls = []

        def fb(rec, decode):
            calls.append(decode.name)
            return render(rec), {}
        g = Scripted(lambda rec, d, n: "")
        r = E.translate_chunk(make_rec(), g, E.EngineConfig(max_calls=8), fallback=fb)
        self.assertEqual((r["status"], r["fallback"]), ("ok", True))
        self.assertEqual(calls, ["fallback_greedy"])

    def test_ban_cjk_flows_into_every_decode(self):
        seen = []

        def g(rec, decode):
            seen.append(decode.ban_cjk)
            return "", {}
        E.translate_chunk(make_rec(), g, E.EngineConfig(ban_cjk=True))
        self.assertTrue(seen and all(seen))


class TailRepeats(unittest.TestCase):
    def test_detects_short_and_long_cycles(self):
        self.assertEqual(E.tail_repeats([5] * 30), (1, 24))
        self.assertEqual(E.tail_repeats([1, 2, 3] * 9), (3, 8))
        self.assertEqual(E.tail_repeats(list(range(10)) * 6), (10, 6))

    def test_normal_text_is_not_a_loop(self):
        self.assertIsNone(E.tail_repeats(list(range(200))))
        self.assertIsNone(E.tail_repeats([1, 2] * 5))                  # lặp ít: không dừng


class Resume(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.pending = os.path.join(self.dir, "pending.jsonl")
        self.out = os.path.join(self.dir, "out", "translated.jsonl")
        self.recs = [make_rec(chunk_id=f"c{i}", idx=i) for i in range(5)]
        with open(self.pending, "w", encoding="utf-8") as f:
            for r in self.recs:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")

    def run_file(self, generate, **kwargs):
        return E.run_file(self.pending, self.out, generate, expected_fp="fp1", expected_run_id="run1", **kwargs)

    def test_stop_midway_then_continue_does_not_redo_ok_chunks(self):
        g1 = Scripted(lambda rec, d, n: render(rec))
        s1 = self.run_file(g1, limit=2, progress=lambda *_: None)
        self.assertEqual((s1["translated"], s1["skipped"]), (2, 0))
        g2 = Scripted(lambda rec, d, n: render(rec))
        s2 = self.run_file(g2, progress=lambda *_: None)
        self.assertEqual((s2["translated"], s2["skipped"]), (3, 2))
        self.assertEqual({c[0] for c in g2.calls}, {"c2", "c3", "c4"})
        rows = C.read_jsonl(self.out)
        self.assertEqual([r["chunk_id"] for r in rows], ["c0", "c1", "c2", "c3", "c4"])

    def test_truncated_last_line_is_dropped_and_chunk_redone(self):
        g = Scripted(lambda rec, d, n: render(rec))
        self.run_file(g, limit=3, progress=lambda *_: None)
        with open(self.out, "rb") as f:
            data = f.read()
        with open(self.out, "wb") as f:                                # mô phỏng bị ngắt giữa lúc ghi dòng thứ 3
            f.write(data[:-40])
        g2 = Scripted(lambda rec, d, n: render(rec))
        s = self.run_file(g2, progress=lambda *_: None)
        self.assertEqual(s["skipped"], 2)
        self.assertEqual(s["translated"], 3)
        rows = C.read_jsonl(self.out)                                   # đọc nghiêm ngặt: không còn dòng hỏng
        self.assertEqual(len(rows), 5)

    def test_failed_chunks_are_redone_but_needs_review_are_not_by_default(self):
        bad = Scripted(lambda rec, d, n: "")
        self.run_file(bad, limit=1, progress=lambda *_: None)
        self.assertEqual(C.read_jsonl(self.out)[0]["status"], "failed")
        good = Scripted(lambda rec, d, n: render(rec))
        s = self.run_file(good, progress=lambda *_: None)
        self.assertEqual(s["translated"], 5)                            # c0 (failed) được dịch lại cùng 4 chunk còn lại
        self.assertEqual(E.load_done(self.out), {"c0", "c1", "c2", "c3", "c4"})
        rows = C.read_jsonl(self.out)
        last = {r["chunk_id"]: r for r in rows}
        self.assertEqual(last["c0"]["status"], "ok")                    # dòng cuối của chunk quyết định

    def test_meta_is_merged_and_sync_failure_does_not_stop_run(self):
        msgs = []

        def sync(path):
            raise OSError("drive down")
        g = Scripted(lambda rec, d, n: render(rec))
        s = self.run_file(g, meta={"model_version_id": 7, "family": "qwen3"}, sync_fn=sync, sync_every=2, progress=msgs.append)
        self.assertEqual(s["translated"], 5)
        self.assertTrue(all(r["model_version_id"] == 7 for r in C.read_jsonl(self.out)))
        self.assertTrue(any("đồng bộ thất bại" in m for m in msgs))


class ResumeIdentity(unittest.TestCase):
    """S3-01: kết quả cũ chỉ được dùng lại khi nguồn, ngữ cảnh và lần chạy còn khớp."""

    def test_resume_never_reuses_mode_mismatch(self):
        self.go(expected_fp="fp1", limit=1, meta={"compat_mode": "experimental"})
        done, stale = E.scan_resume(self.out, {r["chunk_id"]: r for r in self.recs}, expected_fp="fp1",
                                    expected_run_id="run1", expected_compat_mode="strict")
        self.assertEqual((done, stale), (set(), {"c0": "compat_mode_mismatch"}))

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.pending = os.path.join(self.dir, "pending.jsonl")
        self.out = os.path.join(self.dir, "run", "translated.jsonl")
        self.recs = [make_rec(chunk_id=f"c{i}", idx=i) for i in range(3)]
        self.write_pending(self.recs)

    def write_pending(self, recs):
        with open(self.pending, "w", encoding="utf-8") as f:
            for r in recs:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")

    def go(self, generate=None, **kw):
        g = generate or Scripted(lambda rec, d, n: render(rec))
        stats = E.run_file(self.pending, self.out, g, progress=lambda *_: None, expected_run_id="run1", **kw)
        return g, stats

    def test_rows_carry_context_hash_and_run_fingerprint(self):
        self.go(expected_fp="fp1")
        for r in C.read_jsonl(self.out):
            self.assertEqual((r["context_hash"], r["run_fingerprint"]), ("ctx-" + r["chunk_id"], "fp1"))
            self.assertEqual(r["run_id"], "run1")
            self.assertTrue(r["written_at"])

    def test_same_run_does_not_translate_finished_chunks_again(self):
        self.go(expected_fp="fp1")
        g, stats = self.go(expected_fp="fp1")
        self.assertEqual((g.calls, stats["skipped"], stats["translated"], stats["stale"]), ([], 3, 0, {}))

    def test_changed_context_forces_retranslation_of_those_chunks_only(self):
        self.go(expected_fp="fp1")
        self.recs[1]["context_hash"] = "ctx-moi"                                  # đổi rule / glossary: chỉ context_hash của chunk 1 đổi
        self.write_pending(self.recs)
        g, stats = self.go(expected_fp="fp1")
        self.assertEqual({c[0] for c in g.calls}, {"c1"})
        self.assertEqual(stats["stale"], {"context_mismatch": 1})
        rows = {r["chunk_id"]: r for r in C.read_jsonl(self.out)}                 # dòng cuối của c1 là bản mới
        self.assertEqual(rows["c1"]["context_hash"], "ctx-moi")

    def test_changed_source_forces_retranslation(self):
        self.go(expected_fp="fp1")
        self.recs[0]["source_hash"] = "h-moi"
        self.write_pending(self.recs)
        g, stats = self.go(expected_fp="fp1")
        self.assertEqual(({c[0] for c in g.calls}, stats["stale"]), ({"c0"}, {"source_mismatch": 1}))

    def test_other_run_fingerprint_forces_retranslation(self):
        self.go(expected_fp="fp1")
        g, stats = self.go(expected_fp="fp2")                                    # adapter / cấu hình khác
        self.assertEqual((len(g.calls), stats["stale"]), (3, {"run_mismatch": 3}))

    def test_unknown_or_missing_status_is_never_treated_as_done(self):
        self.go(expected_fp="fp1")
        rows = C.read_jsonl(self.out)
        rows[0]["status"] = "xong"
        del rows[1]["status"]
        with open(self.out, "w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        g, stats = self.go(expected_fp="fp1")
        self.assertEqual(({c[0] for c in g.calls}, stats["stale"]), ({"c0", "c1"}, {"bad_status": 2}))

    def test_legacy_rows_without_hashes_are_redone(self):
        self.go(expected_fp="fp1")
        rows = C.read_jsonl(self.out)
        with open(self.out, "w", encoding="utf-8") as f:                         # mô phỏng file của bản cũ: không có context_hash / run_fingerprint
            for r in rows:
                f.write(json.dumps({k: v for k, v in r.items() if k not in ("context_hash", "run_fingerprint")}, ensure_ascii=False) + "\n")
        g, stats = self.go(expected_fp="fp1")
        self.assertEqual((len(g.calls), stats["stale"]), (3, {"legacy_unverified": 3}))

    def test_foreign_later_row_does_not_hide_selected_run(self):
        self.go(expected_fp="fp1")
        old, *_ = C.read_jsonl(self.out)
        with open(self.out, "a", encoding="utf-8") as f:
            f.write(json.dumps(dict(old, run_id="other", status="failed")) + "\n")
        g, stats = self.go(expected_fp="fp1")
        self.assertEqual((g.calls, stats["skipped"]), ([], 3))

    def test_redo_review_uses_recomputed_hard_flags(self):
        self.go(expected_fp="fp1")
        rows = C.read_jsonl(self.out)
        rows[0]["output"] = "\n".join(f"[{pid}] 漢字" for pid in rows[0]["para_ids"])
        with open(self.out, "w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r) + "\n")
        g, stats = self.go(expected_fp="fp1", redo=("failed", "needs_review"))
        self.assertEqual(({c[0] for c in g.calls}, stats["skipped"]), ({"c0"}, 2))

    def test_failed_is_retried_and_needs_review_only_on_request(self):
        bad = Scripted(lambda rec, d, n: "")
        self.go(bad, expected_fp="fp1", limit=1)
        g, _ = self.go(expected_fp="fp1")
        self.assertIn("c0", {c[0] for c in g.calls})

    def test_corrupted_output_of_a_finished_chunk_is_translated_again(self):
        self.go(expected_fp="fp1")
        rows = C.read_jsonl(self.out)
        rows[2]["output"] = "[P1] chỉ một đoạn"                                  # hỏng sau khi ghi (sửa tay / chép lỗi)
        with open(self.out, "w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        g, stats = self.go(expected_fp="fp1")
        self.assertEqual(({c[0] for c in g.calls}, stats["stale"]), ({"c2"}, {"bad_output": 1}))

    def test_truncated_last_line_still_resumes_with_identity_checks(self):
        self.go(expected_fp="fp1", limit=2)
        with open(self.out, "rb") as f:
            data = f.read()
        with open(self.out, "wb") as f:
            f.write(data[:-30])
        g, stats = self.go(expected_fp="fp1")
        self.assertEqual({c[0] for c in g.calls}, {"c1", "c2"})                  # c0 giữ nguyên, c1 bị cắt dở nên dịch lại, c2 chưa dịch
        self.assertEqual(stats["skipped"], 1)

    def test_scan_resume_without_pending_only_checks_status(self):
        self.go(expected_fp="fp1")
        done, stale = E.scan_resume(self.out, None)
        self.assertEqual((done, stale), ({"c0", "c1", "c2"}, {}))


class Title(unittest.TestCase):
    def test_title_record_goes_through_the_same_engine_and_is_labelled(self):
        rec = make_rec(n=1, chunk_id="title1")
        rec.update(kind="title", chunk_index=-1, para_start=0, para_end=1)
        rec["paras"][0].update(para=0, text="The sky above the town was clear and bright today.")
        d = tempfile.mkdtemp()
        pending, out, msgs = os.path.join(d, "pending_titles_ch5.jsonl"), os.path.join(d, "translated_titles_ch5.jsonl"), []
        with open(pending, "w", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        g = Scripted(lambda r, dec, n: "[P1] Bầu trời phía trên thị trấn hôm nay trong xanh và sáng sủa.")
        E.run_file(pending, out, g, progress=msgs.append)
        row = C.read_jsonl(out)[0]
        self.assertEqual((row["status"], row["para_numbers"], row["output"][:4]), ("ok", [0], "[P1]"))
        self.assertTrue(msgs[0].startswith("[1/1] tiêu đề:"))


class Writer(unittest.TestCase):
    def test_repairs_valid_last_line_without_newline(self):
        d = tempfile.mkdtemp()
        p = os.path.join(d, "a.jsonl")
        with open(p, "w", encoding="utf-8") as f:
            f.write('{"a": 1}\n{"a": 2}')
        with C.JsonlWriter(p) as w:
            self.assertTrue(w.repaired)
            w.write({"a": 3})
        self.assertEqual([r["a"] for r in C.read_jsonl(p)], [1, 2, 3])

    def test_chunk_id_is_stable_and_sensitive_to_source(self):
        a = C.make_chunk_id(5, 1, 15, "x")
        self.assertEqual(a, C.make_chunk_id(5, 1, 15, "x"))
        self.assertNotEqual(a, C.make_chunk_id(5, 1, 15, "y"))
        self.assertNotEqual(a, C.make_chunk_id(5, 1, 14, "x"))


if __name__ == "__main__":
    unittest.main()
