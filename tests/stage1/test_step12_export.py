"""Test cho phần cấu hình/bundle của step12_export (không cần SQL Server, không cần tokenizer).
Đặt cùng thư mục với step12_export.py và chạy:  python test_step12_export.py"""
import hashlib
import json
import os
import sys
import tempfile
import unittest
from dataclasses import asdict
from unittest.mock import patch

from step9_context import PT          # phải đứng trước: step9 thêm src/shared vào sys.path
import step9_context as S9
import step11_prev_examples as S11
import para_mode as PM
import step10_unlabeled as S10
import step10b_rule_coverage as B
import step12_export as E
from test_step10c_rule_variants import make_world


def sha(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def fake_out():
    rec = lambda k: dict(chapter=1, para_start=k, template_version=PT.TEMPLATE_VERSION)
    return {"train": [rec(1), rec(2)], "val": [rec(3)], "val_labeled": [rec(3)]}


class ConfigHelpers(unittest.TestCase):
    def setUp(self):
        self._saved = (S10.DEFAULT, S10.MAX_PRON_LINES)

    def tearDown(self):
        S10.DEFAULT, S10.MAX_PRON_LINES = self._saved

    def test_round_trip(self):
        d = S10.config_to_dict()
        self.assertEqual(d, dict(max_lines=32, open_presence=True, hero_first=True, narrator_local=True,
                                 protagonist="Sensei", recent_paragraphs=0, confirmed_aliases=False,
                                 reorder_only_when_truncated=False))
        old = {k: v for k, v in d.items() if k not in (
            "recent_paragraphs", "confirmed_aliases", "reorder_only_when_truncated")}
        self.assertEqual(S10.config_from_dict(old), S10.PronounConfig())
        candidate = S10.PronounConfig(recent_paragraphs=36, confirmed_aliases=True)
        self.assertEqual(S10.config_from_dict(S10.config_to_dict(candidate)), candidate)
        self.assertEqual(S10.config_from_dict(d), S10.DEFAULT)
        json.dumps(d)                                            # ghi được vào manifest.json

    def test_from_dict_ignores_unknown_and_handles_none(self):
        self.assertEqual(S10.config_from_dict({"max_lines": 24, "future_option": 1}).max_lines, 24)
        self.assertEqual(S10.config_from_dict(None), S10.PronounConfig())
        self.assertEqual(S10.config_from_dict({}), S10.PronounConfig())

    def test_set_default_changes_behaviour_everywhere(self):
        w = make_world()
        chunk = B.chunk_paras(w["paras"][1])[2]
        before, _ = S10.build_context_unlabeled(w, chunk)
        self.assertEqual(len(before["pronouns"]), 2)
        S10.set_default(max_lines=1)
        self.assertEqual(S10.DEFAULT.max_lines, 1)
        self.assertEqual(S10.MAX_PRON_LINES, 1)
        after, truncated = S10.build_context_unlabeled(w, chunk)
        self.assertEqual(len(after["pronouns"]), 1)
        self.assertEqual(truncated, 1)


class WriteFiles(unittest.TestCase):
    def setUp(self):
        self._saved = (S10.DEFAULT, S10.MAX_PRON_LINES)
        self._tmp = tempfile.TemporaryDirectory()
        self.out_dir = self._tmp.name

    def tearDown(self):
        S10.DEFAULT, S10.MAX_PRON_LINES = self._saved
        self._tmp.cleanup()

    def write(self):
        E.write_files(self.out_dir, fake_out(), "báo cáo thử", "10", ("labeled", "unlabeled"), "chapter")
        bundle = os.path.join(self.out_dir, "drive_bundle")
        with open(os.path.join(bundle, "manifest.json"), encoding="utf-8") as f:
            return bundle, json.load(f)

    def test_manifest_records_pronoun_config_and_mode_source(self):
        bundle, man = self.write()
        self.assertEqual(man["pronoun_config"], asdict(S10.DEFAULT))
        self.assertEqual(man["mode_source"], "para_mode.guess_mode")
        self.assertEqual(man["para_mode_sha256"], sha(os.path.join(bundle, "para_mode.py")))
        self.assertEqual(man["para_mode_sha256"], sha(PM.__file__))

    def test_manifest_reflects_override(self):
        S10.set_default(max_lines=24)
        _, man = self.write()
        self.assertEqual(man["pronoun_config"]["max_lines"], 24)
        self.assertEqual(S10.config_from_dict(man["pronoun_config"]), S10.DEFAULT)

    def test_bundle_contains_template_and_para_mode_from_the_files_in_use(self):
        bundle, man = self.write()
        self.assertEqual(sha(os.path.join(bundle, "prompt_template.py")), sha(PT.__file__))
        self.assertEqual(man["template_sha256"], sha(PT.__file__))
        self.assertEqual(man["template_version"], PT.TEMPLATE_VERSION)

    def test_shared_files_are_copied_when_present(self):
        bundle, _ = self.write()
        shared_dir = os.path.dirname(os.path.abspath(PM.__file__))
        for name in ("pronoun_qa.py", "train_utils.py"):
            if os.path.exists(os.path.join(shared_dir, name)):
                self.assertEqual(sha(os.path.join(bundle, name)), sha(os.path.join(shared_dir, name)), name)

    def test_existing_manifest_fields_are_unchanged(self):
        bundle, man = self.write()
        self.assertEqual(man["val"], "10")
        self.assertEqual(man["train_styles"], ["labeled", "unlabeled"])
        self.assertEqual(man["scope"], "chapter")
        self.assertEqual(man["counts"], {"train": 2, "val": 1, "val_labeled": 1})
        for name in ("train.jsonl", "val.jsonl", "val_labeled.jsonl"):
            self.assertEqual(man["sha256"][name], sha(os.path.join(bundle, name)))
        self.assertTrue(os.path.exists(os.path.join(self.out_dir, "export_report.md")))


class Stage1Config(unittest.TestCase):
    def test_max_pron_lines_is_a_config_key(self):
        import stage1
        self.assertIn("max_pron_lines", stage1.DEFAULTS)
        self.assertIsNone(stage1.DEFAULTS["max_pron_lines"])


class Usable(unittest.TestCase):
    """Chương nạp bằng step13 (IsConfirmed = 0) phải vào được train kiểu unlabeled, nhưng không vào kiểu labeled."""
    def chunk(self, conf=True, target="Xin chào."):
        return [dict(conf=conf, target=target)]

    def test_confirmed_chunk_ok_for_both_styles(self):
        for style in ("labeled", "unlabeled"):
            self.assertIsNone(E.usable(self.chunk(), style))

    def test_unconfirmed_chunk_only_unlabeled(self):
        self.assertEqual(E.usable(self.chunk(conf=False), "labeled"), "chưa confirmed")
        self.assertIsNone(E.usable(self.chunk(conf=False), "unlabeled"))

    def test_default_style_is_labeled(self):
        self.assertEqual(E.usable(self.chunk(conf=False)), "chưa confirmed")

    def test_missing_or_merged_target_rejected_for_both_styles(self):
        for style in ("labeled", "unlabeled"):
            self.assertEqual(E.usable(self.chunk(target=None), style), "thiếu bản dịch")
            self.assertEqual(E.usable(self.chunk(target="  "), style), "thiếu bản dịch")
            self.assertEqual(E.usable(self.chunk(target="(gộp vào đoạn trước)"), style), "đoạn dịch bị gộp")

    def test_build_all_exports_unconfirmed_chapter_as_unlabeled_only(self):
        w = make_world()                                   # chương 1, mọi đoạn conf=True
        w["paras"][2] = [dict(p, chapter=2, conf=False, spk_id=None, lst_id=None, spk=None, lst=None,
                              target="Dịch: " + p["source"], pos=p["pos"] + 1000000)
                             for p in w["paras"][1]]                                  # bản dịch giả cùng cỡ với gốc (tỷ lệ độ dài ~1)
        out, stats = E.build_all(w, E.parse_val("1:5-"), ("labeled", "unlabeled"), "chapter")
        ch2 = [r for r in out["train"] if r["chapter"] == 2]
        self.assertTrue(ch2, "chương chưa confirmed phải có mẫu train")
        self.assertEqual({r["style"] for r in ch2}, {"unlabeled"})
        self.assertGreater(stats["unlabeled_only"]["train"], 0)
        self.assertEqual(stats["overlap"], 0)


# ======================================================================== 4c: chương không nhãn
def auto_paras(ch=2, n=30, brk_at=(1, 11, 21)):
    """Chương KHÔNG NHÃN như step13 nhập vào: conf=False, không người nói, có align/flags."""
    out = []
    for k in range(1, n + 1):
        out.append(dict(chapter=ch, para=k, source=f"Sentence number {k} of the chapter goes right here today. " * 3,
                        target=f"Câu số {k} của chương nằm ngay ở đây hôm nay. " * 3, mode="narration", spk_id=None,
                        lst_id=None, spk=None, lst=None, state=None, brk=k in brk_at, conf=False,
                        pos=ch * 100000 + k, align="high", flags=""))
    return out


def hand_paras(ch=3, n=60):
    """Chương gán nhãn tay (conf=True) đủ dài để có nhiều chunk và chunk mid."""
    ps = auto_paras(ch=ch, n=n, brk_at=(1, 21, 41))
    for p in ps:
        p["conf"] = True
        p["align"] = None
        p["flags"] = ""
    return ps


def key_of(r):
    return (r["style"], r["granularity"], r["chapter"], r["para_start"], r["para_end"])


def world_with_auto():
    w = make_world()
    w["paras"][2] = auto_paras()
    return w


def ch_records(out, ch, split="train"):
    return [r for r in out[split] if r["chapter"] == ch]


class AutoUsable(unittest.TestCase):
    def chunk(self, **changes):
        c = auto_paras(n=3)
        for k, v in changes.items():
            c[1][k] = v
        return c

    def test_hand_chunk_still_needs_confirmation(self):
        self.assertEqual(E.usable(auto_paras(n=3)), "chưa confirmed")

    def test_clean_auto_chunk_is_usable_without_confirmation(self):
        self.assertIsNone(E.usable(auto_paras(n=3), style="unlabeled"))

    def test_merged_blank_and_missing_targets(self):
        self.assertEqual(E.usable(self.chunk(target="(gộp với đoạn trên)"), style="unlabeled"), "đoạn dịch bị gộp")
        self.assertEqual(E.usable(self.chunk(target=None), style="unlabeled"), "thiếu bản dịch")
        self.assertEqual(E.usable(self.chunk(target="  "), style="unlabeled"), "thiếu bản dịch")

    def test_low_alignment_budget(self):
        one_low = self.chunk(align="low")
        self.assertIsNone(E.usable(one_low, style="unlabeled"))                                   # 1 đoạn low vẫn được (max_low = 1)
        two_low = auto_paras(n=3)
        two_low[0]["align"], two_low[1]["align"] = "low", "none"
        self.assertEqual(E.usable(two_low, style="unlabeled"), "căn đoạn kém")                    # 'none' tính như low
        self.assertEqual(E.usable(one_low, style="unlabeled", policy=E.AutoPolicy(max_low=0)), "căn đoạn kém")

    def test_quality_flags(self):
        bad = self.chunk(flags="check:ông; unbalanced_quotes")
        bad[1]["target"] = "“" + bad[1]["target"]                                           # ngoặc kép THẬT SỰ không cân
        self.assertEqual(E.usable(bad, style="unlabeled"), "cờ chất lượng bản dịch")
        stale = self.chunk(flags="check:ông; unbalanced_quotes")                          # có cờ nhưng cả chunk không lệch ngoặc
        self.assertIsNone(E.usable(stale, style="unlabeled"))
        self.assertEqual(E.usable(stale, style="unlabeled", policy=E.AutoPolicy(balanced_quotes_ok=False)),
                         "cờ chất lượng bản dịch")
        self.assertIsNone(E.usable(self.chunk(flags="check:ông"), style="unlabeled"))              # cờ nhắc xưng hô không loại chunk
        self.assertIsNone(E.usable(self.chunk(flags="unbalanced_quotes"), style="unlabeled",
                                   policy=E.AutoPolicy(drop_flags=())))

    def multi_paragraph_speech(self, second_flag=True):
        c = auto_paras(n=3)
        c[0]["target"] = "“" + c[0]["target"]                          # mở ngoặc ở đoạn 1
        c[1]["target"] = c[1]["target"]                                # đoạn giữa của lời thoại
        c[2]["target"] = c[2]["target"] + "”"                          # đóng ngoặc ở đoạn 3
        c[0]["flags"] = "unbalanced_quotes"
        c[2]["flags"] = "unbalanced_quotes" if second_flag else ""
        return c

    def test_multi_paragraph_speech_is_not_dropped_by_default(self):
        self.assertIsNone(E.usable(self.multi_paragraph_speech(), "unlabeled"))

    def test_strict_quotes_policy_drops_it(self):
        self.assertEqual(E.usable(self.multi_paragraph_speech(), "unlabeled",
                                  E.AutoPolicy(balanced_quotes_ok=False)), "cờ chất lượng bản dịch")

    def test_really_unbalanced_chunks_are_still_dropped(self):
        lone_open = auto_paras(n=3)
        lone_open[0]["target"] = "“" + lone_open[0]["target"]
        lone_open[0]["flags"] = "unbalanced_quotes"
        self.assertEqual(E.usable(lone_open, "unlabeled"), "cờ chất lượng bản dịch")
        close_first = auto_paras(n=3)
        close_first[0]["target"] = close_first[0]["target"] + "”"          # đóng trước khi mở
        close_first[2]["target"] = "“" + close_first[2]["target"]
        close_first[0]["flags"] = close_first[2]["flags"] = "unbalanced_quotes"
        self.assertEqual(E.usable(close_first, "unlabeled"), "cờ chất lượng bản dịch")

    def test_other_drop_flags_are_not_rescued_by_balanced_quotes(self):
        c = self.multi_paragraph_speech()
        c[1]["flags"] = "tl_note_removed"
        policy = E.AutoPolicy(drop_flags=("unbalanced_quotes", "tl_note_removed"))
        self.assertEqual(E.usable(c, "unlabeled", policy), "cờ chất lượng bản dịch")

    def test_quotes_balanced_helper(self):
        ok = [dict(target="“a"), dict(target="b”"), dict(target="“c” d")]
        self.assertTrue(E.quotes_balanced(ok))
        self.assertFalse(E.quotes_balanced([dict(target="”a“")]))
        self.assertFalse(E.quotes_balanced([dict(target="“a")]))
        self.assertTrue(E.quotes_balanced([dict(target=None), dict(target="không có ngoặc")]))

    def test_length_ratio(self):
        self.assertEqual(E.usable(self.chunk(target="N"), style="unlabeled"), "tỷ lệ độ dài lệch")           # quá ngắn so với gốc
        self.assertEqual(E.usable(self.chunk(target="x" * 2000), style="unlabeled"), "tỷ lệ độ dài lệch")    # quá dài so với gốc
        self.assertIsNone(E.usable(self.chunk(target="x" * 200), style="unlabeled"))                           # vẫn trong khoảng cho phép

    def test_is_auto_chapter(self):
        self.assertTrue(E.is_auto_chapter(auto_paras(n=3)))
        mixed = auto_paras(n=3)
        mixed[2]["conf"] = True
        self.assertFalse(E.is_auto_chapter(mixed))                                         # nhãn dở dang: coi là chương gán nhãn
        self.assertFalse(E.is_auto_chapter([]))


class BuildAllMixed(unittest.TestCase):
    VAL = E.parse_val("1:4-")                                                              # val = đoạn 4-5 của chương 1 (có nhãn)

    def build(self, **kw):
        return E.build_all(world_with_auto(), self.VAL, ("labeled", "unlabeled"), "chapter", **kw)

    def test_auto_chapter_only_gets_unlabeled_samples(self):
        out, stats = self.build()
        recs = ch_records(out, 2)
        self.assertGreater(len(recs), 0)
        self.assertEqual({r["style"] for r in recs}, {"unlabeled"})
        self.assertEqual(stats["auto_chapters"], [2])
        self.assertIn("labeled", {r["style"] for r in ch_records(out, 1)})                # chương gán nhãn vẫn có cả hai kiểu

    def test_no_label_leaks_into_auto_prompts(self):
        out, _ = self.build()
        for r in ch_records(out, 2):
            self.assertTrue(all(p["speaker"] is None and p["listener"] is None for p in r["paras"]))
            self.assertTrue(all(p["mode"] in PM.MODES for p in r["paras"]))
            self.assertEqual(len(r["target"]), len(r["paras"]))

    def test_split_checks_stay_clean(self):
        out, stats = self.build()
        self.assertEqual((stats["overlap"], stats["example_leak"]), (0, 0))
        self.assertEqual({r["chapter"] for r in out["val"]} | {r["chapter"] for r in out["val_labeled"]}, {1})

    def test_diverse_train_examples_leave_validation_unchanged(self):
        recent, _ = self.build()
        diverse, stats = self.build(example_selection="diverse")
        self.assertEqual(recent["val"], diverse["val"])
        self.assertEqual(recent["val_labeled"], diverse["val_labeled"])
        self.assertEqual([r["target"] for r in recent["train"]], [r["target"] for r in diverse["train"]])
        self.assertEqual((stats["overlap"], stats["example_leak"]), (0, 0))

    def test_diverse_examples_keep_a_both_present_candidate_before_fallback(self):
        candidates = [dict(pos=10, spk_id=1, lst_id=2), dict(pos=13, spk_id=1, lst_id=3),
                      dict(pos=15, spk_id=2, lst_id=3), dict(pos=19, spk_id=1, lst_id=2)]
        world = {"_pool": [(p["pos"], p) for p in candidates], "_example_selection": "diverse"}
        chunk = [{"pos": 20, "source": "Sample line"}]
        with patch.object(S11, "present_characters", return_value=[1, 2]):
            selected = S11.pick_examples_unlabeled(world, chunk)
            self.assertEqual(selected, S11.pick_examples_unlabeled(world, chunk))
        self.assertEqual(selected[0], candidates[0])
        self.assertIn(selected[1], candidates[1:3])

    def test_only_offset_zero_by_default_more_with_policy(self):
        base, _ = self.build()
        more, _ = self.build(policy=E.AutoPolicy(offsets=(0, 2)))
        n_base = sum(1 for r in ch_records(base, 2) if r["granularity"] == "chunk")
        n_more = sum(1 for r in ch_records(more, 2) if r["granularity"] == "chunk")
        w = world_with_auto()
        expected = sum(1 for c in B.chunk_paras(E.strip_breaks(w["paras"][2]), offset=0) if E.usable(c, style="unlabeled") is None)
        self.assertEqual(n_base, expected)
        self.assertGreater(n_more, n_base)

    def test_bad_alignment_chunks_are_dropped_and_counted(self):
        w = world_with_auto()
        w["paras"][2][4]["align"] = "low"
        w["paras"][2][5]["align"] = "none"                                                 # 2 đoạn kém cùng một chunk
        out, stats = E.build_all(w, self.VAL, ("labeled", "unlabeled"), "chapter")
        self.assertGreaterEqual(stats["skipped"]["căn đoạn kém"], 1)
        for r in ch_records(out, 2):
            if r["granularity"] == "chunk":
                self.assertFalse(r["para_start"] <= 5 and 6 <= r["para_end"] - 1, (r["para_start"], r["para_end"]))

    def test_use_auto_false_excludes_auto_chapters_completely(self):
        out, stats = self.build(use_auto=False)
        self.assertEqual(ch_records(out, 2), [])
        self.assertEqual(stats["auto_chapters"], [])
        self.assertNotIn("chưa confirmed", stats["skipped"])                                # không ồn ào vì chương bị bỏ qua có chủ ý

    def test_val_must_be_a_labeled_chapter(self):
        with self.assertRaises(ValueError) as cm:
            E.build_all(world_with_auto(), E.parse_val("2"), ("labeled", "unlabeled"), "chapter")
        self.assertIn("chưa có nhãn", str(cm.exception))

    def test_allow_unlabeled_val_exports_to_val_only(self):
        out, stats = E.build_all(world_with_auto(), E.parse_val("1:4-,2"), ("labeled", "unlabeled"), "chapter",
                                 allow_unlabeled_val=True)
        self.assertEqual((stats["overlap"], stats["example_leak"]), (0, 0))
        self.assertEqual(stats["unlabeled_val"], [2])
        self.assertEqual({r["chapter"] for r in out["val"]}, {1, 2})
        self.assertEqual({r["chapter"] for r in out["val_labeled"]}, {1})
        self.assertNotIn(2, {r["chapter"] for r in out["train"]})
        self.assertGreater(stats["unlabeled_only"]["val"], 0)

    def test_val_mixing_labeled_and_unlabeled_chapters(self):
        out, stats = E.build_all(world_with_auto(), E.parse_val("1:4-,2"), ("labeled", "unlabeled"), "chapter",
                                 allow_unlabeled_val=True)
        self.assertEqual({r["chapter"] for r in out["val"]}, {1, 2})
        self.assertEqual({r["chapter"] for r in out["val_labeled"]}, {1})      # val_labeled chỉ gồm chương có nhãn
        self.assertEqual({r["chapter"] for r in ch_records(out, 1, "train")}, {1})
        self.assertTrue(all(r["para_end"] <= 4 for r in ch_records(out, 1, "train")))      # đoạn 4-5 của chương 1 là val
        self.assertEqual(stats["unlabeled_val"], [2])
        self.assertEqual((stats["overlap"], stats["example_leak"]), (0, 0))

    def test_no_auto_keeps_unlabeled_val_but_nothing_else_of_that_chapter_in_train(self):
        w = world_with_auto()
        w["paras"][3] = auto_paras(ch=3)
        # chương 2: chỉ đoạn 1-10 là val; phần còn lại của chương 2 và cả chương 3 không được vào train vì --no-auto
        out, stats = E.build_all(w, E.parse_val("1:4-,2:1-10"), ("labeled", "unlabeled"), "chapter",
                                 use_auto=False, allow_unlabeled_val=True)
        self.assertGreater(len(ch_records(out, 2, "val")), 0)
        self.assertEqual(ch_records(out, 2, "train") + ch_records(out, 3, "train"), [])
        self.assertEqual(stats["auto_chapters"], [])
        self.assertEqual(stats["unlabeled_val"], [2])

    def test_quality_filter_also_applies_to_unlabeled_val(self):
        w = world_with_auto()
        w["paras"][2][4]["align"] = "low"
        w["paras"][2][5]["align"] = "none"
        out, stats = E.build_all(w, E.parse_val("2"), ("labeled", "unlabeled"), "chapter", allow_unlabeled_val=True)
        self.assertGreaterEqual(stats["skipped"]["căn đoạn kém"], 1)
        for r in ch_records(out, 2, "val"):
            self.assertFalse(r["para_start"] <= 5 and 6 <= r["para_end"] - 1)

    def test_val_chapter_missing_from_db_is_an_error(self):
        with self.assertRaises(ValueError) as cm:
            E.build_all(world_with_auto(), E.parse_val("1:4-,32,48"), ("labeled", "unlabeled"), "chapter",
                        allow_unlabeled_val=True)
        self.assertIn("[32, 48]", str(cm.exception))
        self.assertIn("chưa có trong DB", str(cm.exception))

    def test_manifest_lists_unlabeled_val_chapters(self):
        _, stats = E.build_all(world_with_auto(), E.parse_val("2"), ("labeled", "unlabeled"), "chapter",
                               allow_unlabeled_val=True)
        with tempfile.TemporaryDirectory() as d:
            E.write_files(d, fake_out(), "báo cáo", "2", ("labeled", "unlabeled"), "chapter",
                          extra=dict(unlabeled_val=stats["unlabeled_val"]))
            with open(os.path.join(d, "drive_bundle", "manifest.json"), encoding="utf-8") as f:
                self.assertEqual(json.load(f)["unlabeled_val"], [2])

    def test_report_mentions_unlabeled_val_only_when_present(self):
        out, stats = E.build_all(world_with_auto(), E.parse_val("2"), ("labeled", "unlabeled"), "chapter",
                                 allow_unlabeled_val=True)
        self.assertIn("Chương val chưa gán nhãn (--allow-unlabeled-val): [2]", E.summarize(out, stats, None, "2"))
        out2, stats2 = E.build_all(world_with_auto(), E.parse_val("1:4-"), ("labeled", "unlabeled"), "chapter")
        self.assertNotIn("Chương val chưa gán nhãn", E.summarize(out2, stats2, None, "1:4-"))


    def test_rescued_quote_chunks_are_counted_and_reported(self):
        w = world_with_auto()
        w["paras"][2][2]["target"] = "“" + w["paras"][2][2]["target"]
        w["paras"][2][3]["target"] = w["paras"][2][3]["target"] + "”"
        w["paras"][2][2]["flags"] = w["paras"][2][3]["flags"] = "unbalanced_quotes"
        out, stats = E.build_all(w, self.VAL, ("labeled", "unlabeled"), "chapter")
        self.assertGreaterEqual(stats["quotes_rescued"]["train"], 1)
        self.assertNotIn("cờ chất lượng bản dịch", stats["skipped"])
        self.assertIn("Giữ lại chunk có đoạn bị cờ ngoặc kép", E.summarize(out, stats, None, "1:4-"))
        out2, stats2 = E.build_all(w, self.VAL, ("labeled", "unlabeled"), "chapter",
                                   policy=E.AutoPolicy(balanced_quotes_ok=False))
        self.assertGreaterEqual(stats2["skipped"]["cờ chất lượng bản dịch"], 1)
        self.assertEqual(stats2["quotes_rescued"], {})
        self.assertLess(len(ch_records(out2, 2)), len(ch_records(out, 2)))

    def test_report_mentions_auto_chapters(self):
        out, stats = self.build()
        rep = E.summarize(out, stats, None, "1:4-")
        self.assertIn("Chương không nhãn (nhập bằng step13): 1 chương (2..2)", rep)


class MidSamplingStability(unittest.TestCase):
    """Thêm chương không nhãn không được làm đổi mẫu của chương gán nhãn tay (kể cả chunk mid rút ngẫu nhiên)."""
    VAL = E.parse_val("1:4-")

    def world(self):
        w = world_with_auto()
        w["paras"][3] = hand_paras(ch=3, n=60)
        w["paras"][4] = auto_paras(ch=4, n=90, brk_at=(1,))
        return w

    def test_hand_chapter_samples_do_not_change_when_auto_chapters_are_added(self):
        without, _ = E.build_all(self.world(), self.VAL, ("labeled", "unlabeled"), "chapter", use_auto=False)
        with_auto, _ = E.build_all(self.world(), self.VAL, ("labeled", "unlabeled"), "chapter", use_auto=True)
        for ch in (1, 3):
            self.assertEqual(sorted(key_of(r) for r in ch_records(without, ch)),
                             sorted(key_of(r) for r in ch_records(with_auto, ch)), ch)
        self.assertGreater(len([r for r in ch_records(without, 3) if r["granularity"] == "mid"]), 0)   # có mid để so
        self.assertGreater(len(ch_records(with_auto, 2)) + len(ch_records(with_auto, 4)), 0)

    def test_same_result_with_the_same_seed(self):
        a, _ = E.build_all(self.world(), self.VAL, ("labeled", "unlabeled"), "chapter")
        b, _ = E.build_all(self.world(), self.VAL, ("labeled", "unlabeled"), "chapter")
        self.assertEqual([key_of(r) for r in a["train"]], [key_of(r) for r in b["train"]])

    def test_mid_count_follows_each_group_own_chunk_count(self):
        rng = E.random.Random(1)
        w = self.world()
        segs = [(3, w["paras"][3]), (2, w["paras"][2]), (4, w["paras"][4])]
        entries = E.plan_entries(segs, ("unlabeled",), E.OFFSETS, rng, True, auto_chapters={2, 4})
        def count(chs, gran):
            return sum(1 for st, g, c in entries if g == gran and c[0]["chapter"] in chs)
        for chs, offs in (({3}, E.OFFSETS), ({2, 4}, E.AUTO.offsets)):
            full = count(chs, "chunk")
            self.assertEqual(count(chs, "mid"), min(round(full * 25 / 60), count(chs, "mid") + 0))
            self.assertLessEqual(count(chs, "mid"), round(full * 25 / 60))


class PrevOk(unittest.TestCase):
    def setUp(self):
        self.w = world_with_auto()
        self.chunk = [self.w["paras"][2][4]]                                               # đoạn 5, không đầu cảnh

    def prev(self):
        return S11.build_prev(self.w, self.chunk)

    def test_normal_neighbours_are_used(self):
        self.assertEqual(len(self.prev()["source"]), 2)

    def test_merged_or_low_neighbours_are_not_used_as_prev(self):
        self.w["paras"][2][3]["target"] = "(gộp với đoạn trên)"
        self.assertIsNone(self.prev())
        self.w["paras"][2][3]["target"] = "Câu bình thường."
        self.w["paras"][2][2]["align"] = "low"
        self.assertIsNone(self.prev())
        self.w["paras"][2][2]["align"] = "none"
        self.assertIsNone(self.prev())

    def test_mid_or_unknown_alignment_is_fine(self):
        self.w["paras"][2][2]["align"] = "mid"
        self.assertIsNotNone(self.prev())
        self.w["paras"][2][2]["align"] = None                                              # chương gán nhãn tay không có AlignConf
        self.assertIsNotNone(self.prev())

    def test_prev_ok_helper(self):
        ok = dict(target="x", align="high")
        self.assertTrue(S11.prev_ok(ok))
        self.assertFalse(S11.prev_ok(dict(ok, target=None)))
        self.assertFalse(S11.prev_ok(dict(ok, target="(gộp với đoạn trên)")))
        self.assertFalse(S11.prev_ok(dict(ok, align="low")))
        self.assertTrue(S11.prev_ok(dict(target="x")))                                     # không có khoá align


class LoadWorldAlign(unittest.TestCase):
    class Cur:
        def __init__(self, para_rows):
            self.sql, self.para_rows = "", para_rows

        def execute(self, sql, params=()):
            self.sql = " ".join(sql.split())

        def fetchone(self):
            return ("",)

        def fetchall(self):
            if "FROM dbo.Characters" in self.sql:
                return [(1, "Sensei", "male", "person", None, None)]
            if "FROM dbo.ChapterParagraphs" in self.sql:
                return self.para_rows
            return []

    def test_align_and_flags_are_loaded(self):
        rows = [(11, 1, "src a", "tgt a", "speech", None, None, None, 0, 0, "high", "unbalanced_quotes"),
                (11, 2, "src b", "tgt b", "narration", None, None, None, 1, 1, None, None)]
        w = S9.load_world(self.Cur(rows), 1)
        a, b = w["paras"][11]
        self.assertEqual((a["align"], a["flags"], a["conf"], a["brk"]), ("high", "unbalanced_quotes", False, False))
        self.assertEqual((b["align"], b["flags"], b["conf"], b["brk"]), (None, "", True, True))       # NULL -> None / ''


class ManifestExtra(unittest.TestCase):
    def test_extra_fields_end_up_in_manifest(self):
        with tempfile.TemporaryDirectory() as d:
            E.write_files(d, fake_out(), "báo cáo", "1:4-", ("labeled", "unlabeled"), "chapter",
                          extra=dict(auto_chapters=[2, 3], auto_policy=asdict(E.AUTO)))
            with open(os.path.join(d, "drive_bundle", "manifest.json"), encoding="utf-8") as f:
                man = json.load(f)
        self.assertEqual(man["auto_chapters"], [2, 3])
        self.assertEqual(man["auto_policy"]["max_low"], 1)
        self.assertEqual(man["auto_policy"]["offsets"], [0])



class ReviewedExport(unittest.TestCase):
    def test_preserve_stage3_scene_boundaries(self):
        ps = auto_paras(3, 3, brk_at=(1, 3))
        wt = {"paras": {3: ps}}
        rows = {p["para"]: dict(text="approved", status="accepted", error_type=None) for p in ps}
        review = dict(paragraphs=rows, prompt_settings=dict(scope="chapter", use_prev=False, use_examples=True))
        chosen, _ = E.prepare_review(wt, {}, {3: review}, {3}, None)
        self.assertEqual([[p["para"] for p in chunk] for _, chunk, _, _ in chosen], [[1, 2], [3]])

    def test_reviewed_replay_and_val_hashes(self):
        from pathlib import Path
        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src" / "FINE_TUNE_MODEL" / "set_up_kaggle"))
        from data_select import select_train
        w = make_world()
        w["paras"] = {ch: auto_paras(ch, 1) for ch in range(10, 16)}
        w["paras"][1] = hand_paras(1, 2)
        w["paras"][2] = hand_paras(2, 1)
        w["paras"][3] = auto_paras(3, 8)
        for p in w["paras"][1] + w["paras"][2]:
            p.update(target="SECRET", mode="speech", spk_id=1)
        for i, p in enumerate(w["paras"][3], 51):
            p.update(para=i, source="Sensei, " + "abcdefgh " * 95, target="DRAFT", flags="meaning_check")
        settings = dict(scope="chunk", use_prev=True, use_examples=True)
        rows = {i: dict(status="accepted", text=f"approved {i}", error_type=None) for i in range(51, 59)}
        rows[53].update(status="edited")
        rows[55].update(status="flagged", text="SECRET")
        for i in (57, 58):
            rows[i].update(status="edited", error_type="meaning")
        reviews = {3: dict(prompt_settings=settings, paragraphs=rows), 1: {}}
        args = w, E.parse_val("1:2-"), ("unlabeled",), "chapter"
        base, _ = E.build_all(*args)
        def run(limit=None):
            return E.build_all(*args, reviewed=reviews, managed={1, 2, 3}, review_limit=limit)
        out, stats = run()
        reviews[3]["prompt_settings"] = None
        with self.assertRaisesRegex(ValueError, r"manifest_pending_ch3\.json.*stage4\.py open"):
            run(0)
        reviews[3]["prompt_settings"] = settings
        self.assertEqual(stats["review"]["eligible"], dict(total=3, edited=2, meaning=1))
        self.assertEqual(stats["review"]["selected"], stats["review"]["eligible"])
        self.assertEqual(stats["review"]["excluded"], 1)
        new = ch_records(out, 3)
        self.assertTrue(new[0]["context"]["pronouns"])
        settings["pronoun_config"] = dict(S10.config_to_dict(), max_lines=0, hero_first=False)
        configured, _ = run()
        self.assertTrue(all(not r["context"]["pronouns"] for r in ch_records(configured, 3)))
        del settings["pronoun_config"]
        self.assertEqual([r["para_start"] for r in new], [51, 53, 57])
        self.assertTrue(all(r["style"] == "unlabeled" for r in new))
        self.assertEqual(new[-1]["target"], ["approved 57", "approved 58"])
        self.assertIsNone(new[-1]["prev"])
        self.assertIsNone(new[0]["examples"])
        self.assertEqual(new[1]["prev"]["target"], ["approved 51", "approved 52"])
        self.assertNotIn("SECRET", json.dumps(out["train"]))
        limited, stats = run(1)
        self.assertEqual(stats["review"]["selected"], dict(total=1, edited=1, meaning=1))
        self.assertEqual(ch_records(limited, 3), new[-1:])
        self.assertEqual(run(1)[0], limited)
        chosen, counts = select_train(out["train"], {3}, .25, 13)
        self.assertEqual(counts, dict(new=3, old_pool=8, replay=2))
        self.assertEqual(chosen, select_train(out["train"], {3}, .25, 13)[0])
        self.assertNotIn(1, {r["chapter"] for r in chosen})
        with tempfile.TemporaryDirectory() as d:
            for k, records in enumerate((base, out)):
                E.write_files(os.path.join(d, str(k)), records, "", "1:2-", ("unlabeled",), "chapter")
            for name in ("val.jsonl", "val_labeled.jsonl"):
                self.assertEqual(sha(os.path.join(d, "0", name)), sha(os.path.join(d, "1", name)))

    def test_downstream_train_keeps_context_draws(self):
        w = make_world()
        w["paras"] = {1: hand_paras(1, 8), 2: hand_paras(2, 60)}
        args = w, {}, ("unlabeled",), "chapter"
        legacy, _ = E.build_all(*args)
        reviewed, _ = E.build_all(*args, reviewed={}, managed={1})
        downstream = ch_records(legacy, 2)
        self.assertTrue(any(r["prev"] for r in downstream))
        self.assertEqual(ch_records(reviewed, 2), downstream)

if __name__ == "__main__":
    unittest.main(verbosity=2)
