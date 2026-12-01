"""Test cho s3_export_pending và s3_common.verify_compat bằng thế giới giả (không cần SQL Server).
Chạy trong src/STAGE3_TRANSLATE/tests_s3:  python test_s3_export_pending.py"""
import _paths  # noqa: F401  (phải đứng TRƯỚC các import s3_*)
import copy
import json
import os
import tempfile
import unittest

import s3_common as C
import s3_export_pending as X

import para_mode as PM
import prompt_template as PT
import step9_context as S9
from step5_pronoun_rules import pos

EX_SRC = '"Sensei, please take care of yourself, the weather is getting colder."'
EX_VI = "“Thầy ơi, thầy nhớ giữ gìn sức khỏe nhé, trời đang lạnh dần rồi.”"


def make_world():
    def char(i, name, kind="person", third=None):
        return dict(id=i, name=name, gender=None, kind=kind, third=third, style=None)

    chars = {1: char(1, "Sensei"), 2: char(2, "Arona", third="cô ấy"), 9: char(9, "Narrator", kind="narrator")}
    rules = {(2, "speech"): [dict(id=1, listener=1, state="normal", self="em", address="thầy", refer=None, priority=0, start=0, end=None)]}

    def para(ch, n, src, mode, brk=False, labeled=False, target=None):
        return dict(chapter=ch, para=n, source=src, target=target, mode=mode, spk_id=2 if labeled else None,
                    lst_id=1 if labeled else None, spk="Arona" if labeled else None, lst="Sensei" if labeled else None,
                    state="normal" if labeled else None, brk=brk, conf=labeled, pos=pos(ch, n))

    ch1 = [para(1, 1, EX_SRC, "speech", brk=True, labeled=True, target=EX_VI),
           para(1, 2, "Arona smiled.", "narration", labeled=True, target="Arona mỉm cười.")]
    ch2 = [para(2, 1, "Arona walked into the room and greeted Sensei with a bright smile.", "narration", brk=True),
           para(2, 2, '"Good morning, Sensei! Did you sleep well last night?"', "speech"),
           para(2, 3, "Sensei nodded and sat down at the desk to read.", "narration"),
           para(2, 4, "Later that evening, the whole room was quiet.", "narration", brk=True),
           para(2, 5, '"It is getting late, Sensei."', "speech")]
    return dict(chars=chars, by_name={c["name"]: c for c in chars.values()}, rules=rules, glossary=[], style_guide="", scenes={},
                paras={1: ch1, 2: ch2})


class Build(unittest.TestCase):
    def setUp(self):
        self.w = make_world()
        self.recs = X.build_pending_records(self.w, 2)

    def test_chunks_split_at_scene_break(self):
        self.assertEqual([(r["para_start"], r["para_end"]) for r in self.recs], [(1, 4), (4, 6)])

    def test_scene_start_marks_chunks_that_open_a_scene(self):
        self.assertEqual([r["scene_start"] for r in self.recs], [True, True])      # đoạn 1 và đoạn 4 của chương giả đều có SceneBreak

    def test_ids_prev_and_no_target(self):
        for r in self.recs:
            self.assertEqual([p["id"] for p in r["paras"]], [f"P{i}" for i in range(1, len(r["paras"]) + 1)])
            self.assertIsNone(r["prev"])
            self.assertNotIn("target", r)
            self.assertEqual(r["template_version"], PT.TEMPLATE_VERSION)
            self.assertEqual(r["style"], "unlabeled")

    def test_no_label_leaks_into_paras(self):
        for r in self.recs:
            for p in r["paras"]:
                self.assertEqual((p["speaker"], p["listener"], p["state"]), (None, None, None))

    def test_prompt_equals_template_rendering(self):
        r = self.recs[0]
        text = PT.render_user(r["context"], r["paras"], None, r["examples"])
        self.assertIn("[P1 | narration] Arona walked into the room", text)
        self.assertNotIn("<prev>", text)

    def test_examples_come_from_labeled_earlier_chapter(self):
        ex = self.recs[0]["examples"]
        self.assertEqual(ex, [{"source": EX_SRC, "target": EX_VI}])
        self.assertIsNone(X.build_pending_records(self.w, 2, use_examples=False)[0]["examples"])

    def test_pronoun_rule_candidates_present(self):
        lines = self.recs[0]["context"]["pronouns"]
        self.assertTrue(any(l["speaker"] == "Arona" and l["listener"] == "Sensei" for l in lines))

    def test_deterministic_ids_and_hashes(self):
        again = X.build_pending_records(make_world(), 2)
        self.assertEqual([r["chunk_id"] for r in again], [r["chunk_id"] for r in self.recs])
        self.assertEqual([r["context_hash"] for r in again], [r["context_hash"] for r in self.recs])
        self.assertEqual(len({r["chunk_id"] for r in self.recs}), 2)

    def test_chunk_id_changes_when_source_changes(self):
        w = make_world()
        w["paras"][2][1]["source"] = '"Good evening, Sensei! Did you sleep well last night?"'
        self.assertNotEqual(X.build_pending_records(w, 2)[0]["chunk_id"], self.recs[0]["chunk_id"])

    def test_translated_paragraphs_do_not_leak_into_new_chapter_prompt(self):
        w = make_world()
        w["paras"][2][0]["target"] = "BẢN NHÁP KHÔNG ĐƯỢC LỌT VÀO PROMPT"
        text = json.dumps(X.build_pending_records(w, 2)[0], ensure_ascii=False)
        self.assertNotIn("BẢN NHÁP", text)

    def test_missing_chapter_is_an_error(self):
        with self.assertRaises(ValueError):
            X.build_pending_records(self.w, 99)

    def test_preflight_flags_empty_pronoun_block(self):
        w = make_world()
        w["rules"] = {}
        recs = X.build_pending_records(w, 2)
        self.assertTrue(any("pronouns" in x for x in X.preflight(recs)))
        self.assertFalse(any("pronouns" in x for x in X.preflight(self.recs)))

    def test_write_pending_manifest(self):
        d = tempfile.mkdtemp()
        path, man = X.write_pending(d, self.recs, 2, {"sha256": {"train.jsonl": "x"}}, ["w"], True)
        self.assertEqual(man["chunk_count"], 2)
        self.assertEqual(man["pending_sha256"], C.sha256_file(path))
        self.assertEqual(man["template_sha256"], C.sha256_file(PT.__file__))
        self.assertFalse(man["use_prev"])
        self.assertEqual(len(C.read_jsonl(path)), 2)


class ChapterSpec(unittest.TestCase):
    def test_parse(self):
        p = X.parse_chapter_spec
        self.assertEqual(p("91"), [91])
        self.assertEqual(p("92-100"), list(range(92, 101)))
        self.assertEqual(p("91,93,95-97"), [91, 93, 95, 96, 97])
        self.assertEqual(p(" 3 , 1-2 , 2 "), [1, 2, 3])               # sắp tăng dần, bỏ trùng

    def test_parse_rejects_bad_input(self):
        for bad in ("", "a", "92-", "-5", "100-92", "1;2"):
            with self.assertRaises(ValueError, msg=bad):
                X.parse_chapter_spec(bad)

    def test_export_several_chapters_skips_missing(self):
        d = tempfile.mkdtemp()
        written, missing = X.export_chapters(make_world(), [1, 2, 3, 4], d, {"sha256": {}})
        self.assertEqual([w[0] for w in written], [1, 2])
        self.assertEqual(missing, [3, 4])
        for ch in (1, 2):
            self.assertTrue(os.path.exists(os.path.join(d, f"pending_chunks_ch{ch}.jsonl")))
            self.assertTrue(os.path.exists(os.path.join(d, f"manifest_pending_ch{ch}.json")))
        self.assertFalse(os.path.exists(os.path.join(d, "pending_chunks_ch3.jsonl")))


class Titles(unittest.TestCase):
    def test_manifest_binds_pending_title_bytes(self):
        with tempfile.TemporaryDirectory() as d:
            written, _ = X.export_chapters(make_world(), [2], d, {}, titles={2: "A Guide"})
            _, body, _, _, title = written[0]
            with open(os.path.join(d, "manifest_pending_ch2.json"), encoding="utf-8") as f:
                man = json.load(f)
            self.assertEqual((man["pending_sha256"], man["title_sha256"]), (C.sha256_file(body), C.sha256_file(title)))
            self.assertEqual(man["title_file"], os.path.basename(title))

    def test_export_without_title_does_not_advertise_a_stale_title(self):
        with tempfile.TemporaryDirectory() as d:
            X.export_chapters(make_world(), [2], d, {}, titles={2: "A Guide"})
            X.export_chapters(make_world(), [2], d, {}, titles={2: "A Guide"}, with_titles=False)
            with open(os.path.join(d, "manifest_pending_ch2.json"), encoding="utf-8") as f:
                man = json.load(f)
            self.assertIsNone(man["title_file"])
            self.assertIsNone(man["title_sha256"])

    def test_manifest_carries_the_english_title(self):
        d = tempfile.mkdtemp()
        written, _ = X.export_chapters(make_world(), [2], d, {"sha256": {}}, titles={2: "A Travel Guide Between Kivotos"})
        with open(os.path.join(d, "manifest_pending_ch2.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["title_en"], "A Travel Guide Between Kivotos")

    def test_title_record_is_a_single_paragraph_chunk_without_examples(self):
        w = make_world()
        import re as _re
        w["glossary"] = [dict(src="Kivotos", tgt="Kivotos", note=None, keep=True, rx=[S9.word_rx("Kivotos")])]
        r = X.build_title_record(w, 2, "A Travel   Guide Between Kivotos")
        self.assertEqual((r["kind"], r["chunk_index"], r["para_start"], r["para_end"], r["prev"], r["examples"]), ("title", -1, 0, 1, None, None))
        self.assertEqual(r["paras"], [dict(id="P1", para=0, mode="narration", speaker=None, listener=None, state=None, text="A Travel Guide Between Kivotos")])
        self.assertEqual([g["src"] for g in r["context"]["glossary"]], ["Kivotos"])            # thuật ngữ trong tiêu đề được đưa vào ngữ cảnh
        self.assertTrue(_re.fullmatch(r"[0-9a-f]{16}", r["chunk_id"]))
        self.assertEqual(r["chunk_id"], X.build_title_record(w, 2, "A Travel Guide Between Kivotos")["chunk_id"])
        self.assertNotEqual(r["chunk_id"], X.build_title_record(w, 2, "Another Title")["chunk_id"])

    def test_export_writes_a_separate_title_file(self):
        d = tempfile.mkdtemp()
        written, _ = X.export_chapters(make_world(), [2], d, {"sha256": {}}, titles={2: "A Travel Guide"})
        self.assertEqual(os.path.basename(written[0][4]), "pending_titles_ch2.jsonl")
        recs = C.read_jsonl(written[0][4])
        self.assertEqual([r["kind"] for r in recs], ["title"])
        self.assertEqual(len(C.read_jsonl(written[0][1])), 2)                                # file chunk vẫn chỉ có 2 chunk, không lẫn tiêu đề
        self.assertTrue(all(r.get("kind") != "title" for r in C.read_jsonl(written[0][1])))

    def test_no_title_file_without_title_or_with_flag(self):
        d = tempfile.mkdtemp()
        self.assertIsNone(X.export_chapters(make_world(), [2], d, {"sha256": {}})[0][0][4])
        self.assertIsNone(X.export_chapters(make_world(), [2], d, {"sha256": {}}, titles={2: "A Guide"}, with_titles=False)[0][0][4])
        self.assertFalse(os.path.exists(os.path.join(d, "pending_titles_ch2.jsonl")))

    def test_no_title_gives_null(self):
        d = tempfile.mkdtemp()
        X.export_chapters(make_world(), [2], d, {"sha256": {}})
        with open(os.path.join(d, "manifest_pending_ch2.json"), encoding="utf-8") as f:
            self.assertIsNone(json.load(f)["title_en"])

    def test_load_titles_skips_placeholders_and_survives_errors(self):
        class Cur:
            def execute(self, sql, params):
                self.params = params

            def fetchall(self):
                return [(2, "Chapter 2"), (3, "  Real Title  "), (4, None), (5, "")]
        self.assertEqual(X.load_titles(Cur(), 7, [2, 3, 4, 5]), {3: "Real Title"})

        class Broken:
            def execute(self, sql, params):
                raise RuntimeError("Invalid column name 'Title'")
        self.assertEqual(X.load_titles(Broken(), 7, [2]), {})


class Compat(unittest.TestCase):
    def bundle(self):
        return {"template_version": PT.TEMPLATE_VERSION, "template_sha256": C.sha256_file(PT.__file__),
                "para_mode_sha256": C.sha256_file(PM.__file__), "pronoun_config": {"max_lines": 32}, "scope": "chapter",
                "sha256": {"train.jsonl": "a"}}

    def test_matching_bundle_passes(self):
        self.assertEqual(C.verify_compat(self.bundle(), PT.__file__, PM.__file__), [])

    def test_template_hash_mismatch_is_refused(self):
        b = self.bundle()
        b["template_sha256"] = "0" * 64
        with self.assertRaises(C.CompatError):
            C.verify_compat(b, PT.__file__, PM.__file__)

    def test_para_mode_hash_mismatch_is_refused(self):
        b = self.bundle()
        b["para_mode_sha256"] = "0" * 64
        with self.assertRaises(C.CompatError):
            C.verify_compat(b, PT.__file__, PM.__file__)

    def test_adapter_trained_with_other_template_is_refused(self):
        with self.assertRaises(C.CompatError):
            C.verify_compat(self.bundle(), PT.__file__, PM.__file__, {"template_version": "v1", "bundle_sha256": {"train.jsonl": "a"}})

    def test_adapter_on_other_bundle_only_warns(self):
        w = C.verify_compat(self.bundle(), PT.__file__, PM.__file__,
                            {"template_version": PT.TEMPLATE_VERSION, "bundle_sha256": {"train.jsonl": "OTHER"}})
        self.assertEqual(len(w), 1)

    def test_missing_pronoun_config_warns(self):
        b = self.bundle()
        del b["pronoun_config"]
        self.assertTrue(C.verify_compat(b, PT.__file__, PM.__file__))


if __name__ == "__main__":
    unittest.main()
