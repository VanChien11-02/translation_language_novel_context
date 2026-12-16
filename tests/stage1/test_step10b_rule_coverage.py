"""Test cho step10b_rule_coverage bằng một "thế giới" giả (không cần SQL Server).
Đặt cùng thư mục với step10b_rule_coverage.py và chạy:  python test_step10b_rule_coverage.py

Kịch bản chương 1 (4 chunk, chia bằng đầu cảnh):
  C0 = [P1 Arona nhìn Sensei, P2 Arona->Sensei nói]        người nói ĐƯỢC nhắc tên trong chunk
  C1 = [P3 Saori nói, KHÔNG có tên ai trong lời]           Saori chỉ được nhắc ở chunk SAU (C2)
  C2 = [P4 'Saori nodded.']
  C3 = [P5 Hina nhăn mặt, P6 Hina->Sensei nói, P7 Hina->Arona nói (nhãn CHƯA xác nhận), P8 Saori->Hina nói (CHƯA có rule)]
"""
import contextlib
import io
import os
import sys
import unittest
from dataclasses import replace

_STAGE1_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "src", "STAGE1_PREPARE_DATA_TRAIN"))
if _STAGE1_DIR not in sys.path:
    sys.path.insert(0, _STAGE1_DIR)

from steps import step10_unlabeled as S10
from steps import step10b_rule_coverage as C
from steps.step5_pronoun_rules import pos
from steps.step9_context import NO_LISTENER


def make_world():
    chars = {
        1: dict(id=1, name="Sensei", gender="male", kind="person", third=None, style=None),
        2: dict(id=2, name="Arona", gender="female", kind="person", third="cô ấy", style=None),
        3: dict(id=3, name="Saori", gender="female", kind="person", third=None, style=None),
        4: dict(id=4, name="Hina", gender="female", kind="person", third=None, style=None),
        9: dict(id=9, name="Narrator", gender=None, kind="narrator", third=None, style=None),
    }

    def rule(rid, listener, state, me, addr):
        return dict(id=rid, listener=listener, state=state, self=me, address=addr, refer=None,
                    priority=0, start=0, end=None)

    rules = {
        (2, "speech"): [rule(1, 1, "normal", "em", "thầy")],      # Arona -> Sensei
        (3, "speech"): [rule(2, None, "*", "em", None)],           # Saori -> (không người nghe)
        (4, "speech"): [rule(3, 1, "normal", "em", "thầy"),        # Hina -> Sensei
                        rule(4, 2, "normal", "tớ", "cậu")],        # Hina -> Arona
    }

    def para(n, source, mode, spk=None, lst=None, brk=False, conf=True):
        name = lambda i: chars[i]["name"] if i in chars else None
        return dict(chapter=1, para=n, source=source, target="x", mode=mode, spk_id=spk, lst_id=lst,
                    spk=name(spk), lst=name(lst), state=None, brk=brk, conf=conf, pos=pos(1, n))

    paras = [
        para(1, "Arona looked at Sensei.", "narration", brk=True),
        para(2, '"Are you okay, Sensei?"', "speech", 2, 1),
        para(3, '"Leave it to me."', "speech", 3, None, brk=True),
        para(4, "Saori nodded.", "narration", brk=True),
        para(5, "Hina frowned at Sensei.", "narration", brk=True),
        para(6, '"Stop it."', "speech", 4, 1),
        para(7, '"Don\'t."', "speech", 4, 2, conf=False),
        para(8, '"Fine."', "speech", 3, 4),                        # Saori -> Hina: chưa có rule
    ]
    return dict(chars=chars, by_name={c["name"]: c for c in chars.values()}, rules=rules, glossary=[],
                style_guide="", scenes={}, paras={1: paras})


class Parsing(unittest.TestCase):
    def test_parse_scope(self):
        self.assertEqual(C.parse_scope("chunk"), ("chunk", None))
        self.assertEqual(C.parse_scope("chapter"), ("chapter", None))
        self.assertEqual(C.parse_scope("window:12"), ("window", 12))

    def test_parse_scope_invalid(self):
        for bad in ("window:0", "window:x", "window", "page", ""):
            with self.assertRaises(ValueError):
                C.parse_scope(bad)

    def test_parse_chapters(self):
        self.assertEqual(C.parse_chapters("1-3,5,7-8"), [1, 2, 3, 5, 7, 8])
        self.assertEqual(C.parse_chapters(" 4 "), [4])

    def test_parse_chapters_invalid(self):
        for bad in ("a", "3-1", "", ","):
            with self.assertRaises(ValueError):
                C.parse_chapters(bad)


class Windows(unittest.TestCase):
    def setUp(self):
        self.w = make_world()
        self.paras = self.w["paras"][1]
        self.chunks = C.chunk_paras(self.paras)

    def test_chunks_as_designed(self):
        self.assertEqual([[p["para"] for p in c] for c in self.chunks], [[1, 2], [3], [4], [5, 6, 7, 8]])

    def test_window_text_is_previous_paragraphs_only(self):
        t = C.window_texts(self.paras, self.chunks, 2)
        self.assertEqual(t[0], "")                                    # chunk đầu chương: chưa có gì phía trước
        self.assertEqual(t[1], 'Arona looked at Sensei.\n"Are you okay, Sensei?"')
        self.assertEqual(t[3], '"Leave it to me."\nSaori nodded.')    # P3, P4 ngay trước P5

    def test_window_larger_than_available_starts_at_chapter_start(self):
        t = C.window_texts(self.paras, self.chunks, 50)
        self.assertEqual(t[2].count("\n"), 2)                         # P1..P3

    def test_scope_texts_delegates_to_step10(self):
        self.assertEqual(C.scope_texts(self.paras, self.chunks, "chunk"), [""] * 4)
        self.assertEqual(C.scope_texts(self.paras, self.chunks, "prev")[1], S10.scope_texts(self.chunks, "prev")[1])


class GoldAndLines(unittest.TestCase):
    def setUp(self):
        self.w = make_world()
        self.chunks = C.chunk_paras(self.w["paras"][1])

    def test_gold_dialogue(self):
        golds, missing, skipped = C.gold_dialogue(self.w, self.chunks[3])
        self.assertEqual([g["para"] for g in golds], [6])
        self.assertEqual(skipped, 1)                                  # P7 chưa xác nhận
        self.assertEqual([(m["speaker"], m["listener"]) for m in missing], [("Saori", "Hina")])
        self.assertEqual(golds[0]["key"], ("Hina", "Sensei", "speech", "normal", "em", "thầy", None))

    def test_include_unconfirmed(self):
        golds, _, skipped = C.gold_dialogue(self.w, self.chunks[3], only_confirmed=False)
        self.assertEqual([g["para"] for g in golds], [6, 7])
        self.assertEqual(skipped, 0)

    def test_gold_without_listener_uses_no_listener_label(self):
        golds, _, _ = C.gold_dialogue(self.w, self.chunks[1])
        self.assertEqual(golds[0]["listener"], NO_LISTENER)

    def test_narration_is_not_gold(self):
        self.assertEqual(C.gold_dialogue(self.w, self.chunks[2]), ([], [], 0))

    def test_full_lines_order_and_cap_restored(self):
        before = S10.MAX_PRON_LINES
        lines = C.full_lines(self.w, self.chunks[1], "\n".join(
            "\n".join(p["source"] for p in c) for i, c in enumerate(self.chunks) if i != 1))
        self.assertEqual(S10.MAX_PRON_LINES, before)                  # trần gốc được khôi phục
        self.assertEqual([(l["speaker"], l["listener"]) for l in lines],
                         [("Narrator", "Arona"), ("Arona", "Sensei"), ("Saori", NO_LISTENER),
                          ("Hina", "Arona"), ("Hina", "Sensei")])

    def test_slicing_full_lines_equals_real_cap(self):
        text = "\n".join("\n".join(p["source"] for p in c) for i, c in enumerate(self.chunks) if i != 1)
        full = C.full_lines(self.w, self.chunks[1], text)
        for cap in (1, 2, 3, 5):
            real, truncated = S10.build_context_unlabeled(self.w, self.chunks[1], text,
                                                          replace(S10.LEGACY, max_lines=cap))
            self.assertEqual(real["pronouns"], full[:cap])
            self.assertEqual(truncated, max(0, len(full) - cap))


class Locate(unittest.TestCase):
    LINES = [dict(speaker="A", listener="B", mode="speech", state="normal", self="em", address="anh", refer=None),
             dict(speaker="A", listener="C", mode="speech", state="normal", self="em", address="chị", refer=None),
             dict(speaker="D", listener="*", mode="speech", state="normal", self="tôi", address=None, refer=None)]

    def gold(self, spk, lst, address):
        return dict(speaker=spk, listener=lst, key=(spk, lst, "speech", "normal", "em", address, None))

    def test_levels(self):
        self.assertEqual(C.locate(self.LINES, self.gold("A", "C", "chị")),
                         {"exact": 1, "pair": 1, "speaker": 0, "pron": 1})
        self.assertEqual(C.locate(self.LINES, self.gold("A", "C", "khác")),
                         {"exact": None, "pair": 1, "speaker": 0, "pron": None})
        self.assertEqual(C.locate(self.LINES, self.gold("A", "Z", "x")),
                         {"exact": None, "pair": None, "speaker": 0, "pron": None})
        self.assertEqual(C.locate(self.LINES, self.gold("Q", "B", "x")),
                         {"exact": None, "pair": None, "speaker": None, "pron": None})

    def test_pron_level_ignores_who_speaks(self):
        # người nói Q không có dòng nào, nhưng cặp (speech, em, anh) có ở dòng của A -> mức 'pron' vẫn thấy
        got = C.locate(self.LINES, self.gold("Q", "B", "anh"))
        self.assertEqual(got, {"exact": None, "pair": None, "speaker": None, "pron": 0})

    def test_pron_requires_same_mode(self):
        gold = self.gold("Q", "B", "anh")
        gold["key"] = ("Q", "B", "thought", "normal", "em", "anh", None)
        self.assertIsNone(C.locate(self.LINES, gold)["pron"])

    def test_classify(self):
        def rec(**idx):
            return {"idx": idx}
        self.assertEqual(C.classify(rec(exact=3, pair=3, speaker=0), 16), "ok")
        self.assertEqual(C.classify(rec(exact=3, pair=3, speaker=0), 3), "cut")       # idx 3 không nằm trong 3 dòng đầu
        self.assertEqual(C.classify(rec(exact=None, pair=None, speaker=None), 16), "speaker_absent")
        self.assertEqual(C.classify(rec(exact=None, pair=None, speaker=0), 16), "listener_absent")
        self.assertEqual(C.classify(rec(exact=None, pair=1, speaker=0), 16), "other")


class EvaluateScope(unittest.TestCase):
    """Kịch bản chính: Saori nói ở P3 nhưng chỉ được nhắc tên SAU đó (P4)."""

    def setUp(self):
        self.w = make_world()

    def run_scope(self, spec):
        return C.evaluate_scope(self.w, [1], spec)

    def test_counts(self):
        r = self.run_scope("chunk")
        self.assertEqual(len(r["records"]), 3)            # P2, P3, P6
        self.assertEqual(len(r["missing"]), 1)            # P8
        self.assertEqual(r["skipped"], 1)                 # P7
        self.assertEqual(len(r["line_counts"]), 4)        # đủ 4 chunk

    def test_records_keep_gold_names_and_separate_positions(self):
        # hồi quy: vị trí dòng từng ghi đè tên người nói khi gộp dict
        recs = self.run_scope("chapter")["records"]
        self.assertEqual([r["speaker"] for r in recs], ["Arona", "Saori", "Hina"])
        self.assertEqual(recs[1]["idx"], {"exact": 2, "pair": 2, "speaker": 2, "pron": 2})

    def test_chunk_scope_loses_saori(self):
        r = self.run_scope("chunk")
        self.assertAlmostEqual(C.coverage(r["records"], "exact", 16), 2 / 3)
        self.assertEqual(C.reason_counts(r["records"], 16)["speaker_absent"], 1)

    def test_prev_and_window_cannot_see_future_mention(self):
        for spec in ("prev", "window:3"):
            r = self.run_scope(spec)
            self.assertAlmostEqual(C.coverage(r["records"], "exact", 16), 2 / 3, msg=spec)

    def test_chapter_scope_finds_saori_but_cap_can_cut_her(self):
        r = self.run_scope("chapter")
        self.assertEqual(C.coverage(r["records"], "exact", 16), 1.0)
        self.assertEqual(C.coverage(r["records"], "exact", 3), 1.0)                # Saori ở vị trí thứ 3
        self.assertAlmostEqual(C.coverage(r["records"], "exact", 2), 2 / 3)
        self.assertEqual(C.reason_counts(r["records"], 2)["cut"], 1)
        self.assertEqual(C.coverage(r["records"], "exact", C.UNLIMITED), 1.0)

    def test_coverage_levels_are_monotonic(self):
        r = self.run_scope("chunk")
        for cap in (1, 2, 16):
            e, p, s = (C.coverage(r["records"], lv, cap) for lv in ("exact", "pair", "speaker"))
            self.assertLessEqual(e, p)
            self.assertLessEqual(p, s)
            self.assertLessEqual(e, C.coverage(r["records"], "pron", cap))   # có đúng dòng thì chắc chắn có đúng cặp đại từ

    def test_empty_records_give_none(self):
        self.assertIsNone(C.coverage([], "exact", 16))

    def test_no_other_reason_in_scenario(self):
        for spec in C.DEFAULT_SCOPES:
            self.assertEqual(C.reason_counts(self.run_scope(spec)["records"], 16)["other"], 0, spec)

    def test_unconfirmed_option(self):
        r = C.evaluate_scope(self.w, [1], "chunk", only_confirmed=False)
        self.assertEqual(len(r["records"]), 4)
        self.assertEqual(r["skipped"], 0)

    def test_auto_chapters(self):
        self.assertEqual(C.auto_chapters(self.w), [1])
        for p in self.w["paras"][1]:
            p["conf"] = False
        self.assertEqual(C.auto_chapters(self.w), [])


class Printing(unittest.TestCase):
    def test_report_smoke(self):
        w = make_world()
        results = [C.evaluate_scope(w, [1], s) for s in ("chunk", "chapter", "window:3")]
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            C.print_report(results, (2, 16), 16)
            C.print_worst(results[0], 16, 5)
        out = buf.getvalue()
        self.assertIn("Câu thoại tính độ phủ: 3", out)
        self.assertIn("@2", out)
        self.assertIn("window:3", out)
        self.assertIn("người nói không được nhận ra có mặt", out)
        self.assertIn("Saori -> (không rõ người nghe)", out)
        self.assertIn("Saori -> Hina", out)                           # câu thoại chưa có rule được liệt kê

    def test_print_missing_lists_chapter_and_para(self):
        r = C.evaluate_scope(make_world(), [1], "chunk")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            C.print_missing(r)
        out = buf.getvalue()
        self.assertIn("CHƯA CÓ RULE: 1 câu", out)
        self.assertIn("Saori -> Hina | speech | normal", out)
        self.assertIn("[chương:đoạn] 1:8", out)

    def test_print_missing_empty(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            C.print_missing(dict(missing=[]))
        self.assertIn("(không có)", buf.getvalue())


if __name__ == "__main__":
    unittest.main(verbosity=2)
