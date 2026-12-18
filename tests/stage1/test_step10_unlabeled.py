"""Test cho step10_unlabeled (PronounConfig) bằng thế giới giả, không cần SQL Server.
Đặt cùng thư mục với step10_unlabeled.py và chạy:  python test_step10_unlabeled.py

Điểm quan trọng nhất: cấu hình LEGACY phải cho kết quả Y HỆT code step10 trước khi sửa (bản gốc được chép
nguyên vào hàm old_context bên dưới để làm chuẩn so sánh)."""
import os
import sys
import unittest
from dataclasses import replace
from unittest import mock

_STAGE1_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "src", "STAGE1_PREPARE_DATA_TRAIN"))
if _STAGE1_DIR not in sys.path:
    sys.path.insert(0, _STAGE1_DIR)

from steps import step9_context as S9
from steps import step10_unlabeled as S10
from steps import step11_prev_examples as S11
from steps import step10b_rule_coverage as B
from steps import step10c_rule_variants as V
from steps.step9_context import GENDER_VI, NO_LISTENER, parse_names
from test_step10c_rule_variants import make_world, make_world2


def old_context(w, chunk, scope_text="", cap=16):
    """Bản chép NGUYÊN của build_context_unlabeled trước khi thêm PronounConfig (chuẩn so sánh)."""
    text = "\n".join(p["source"] for p in chunk)
    pstart, pend = chunk[0]["pos"], chunk[-1]["pos"] + 1
    ids = S10.present_characters(w, text + ("\n" + scope_text if scope_text else ""))
    order = {cid: n for n, cid in enumerate(ids)}
    idset = set(ids)
    persons, groups = [], []
    for cid in ids:
        c = w["chars"][cid]
        gender = GENDER_VI.get(c["gender"] or "", "?")
        if c["kind"] == "group":
            members = [n for n in parse_names(c["name"]) if n not in S10.GENERIC_GROUPS]
            groups.append(dict(name=c["name"], gender=gender, note="gồm " + " + ".join(members)))
        else:
            persons.append(dict(name=c["name"], gender=gender, note=c["style"] or None))
    local = set(S10.present_characters(w, text))
    items = []
    for cid in ids:
        c = w["chars"][cid]
        if c["kind"] == "person" and c["third"]:
            items.append(((0 if cid in local else 1, 0, order[cid], -1, "", False, "", 0),
                          dict(speaker="Narrator", listener=c["name"], mode="narration", state="-", refer=c["third"])))
    for (spk, mode), rs in w["rules"].items():
        if spk not in idset:
            continue
        for r in rs:
            if r["listener"] is not None and r["listener"] not in idset:
                continue
            if r["start"] < pend and (r["end"] is None or r["end"] > pstart):
                rel = 0 if (spk in local and (r["listener"] is None or r["listener"] in local)) else 1
                key = (rel, 1, order[spk], order.get(r["listener"], -1), mode, r["state"] != "*", r["state"], r["id"])
                items.append((key, dict(speaker=w["chars"][spk]["name"],
                                        listener=w["chars"][r["listener"]]["name"] if r["listener"] is not None else NO_LISTENER,
                                        mode=mode, state=r["state"], self=r["self"], address=r["address"], refer=r["refer"])))
    items.sort(key=lambda x: x[0])
    lines = [d for _, d in items]
    return lines[:cap], persons + groups, max(0, len(lines) - cap)


def all_chunks(w):
    for ch in sorted(w["paras"]):
        paras = w["paras"][ch]
        chunks = B.chunk_paras(paras)
        for scope in S10.SCOPES:
            for chunk, st in zip(chunks, S10.scope_texts(chunks, scope)):
                yield ch, scope, chunk, st


class CharacterMentions(unittest.TestCase):
    def setUp(self):
        names = ["Guard", "Agent", "Mine", "Key", "Anubis"]
        chars = {i: dict(id=i, name=n, kind="person", gender="", style="", third="")
                 for i, n in enumerate(names, 1)}
        self.w = dict(chars=chars, by_name={c["name"]: c for c in chars.values()},
                      glossary=[], style_guide="")

    def test_common_words_and_proper_names(self):
        text = "The agent let her guard down. The key is mine."
        self.assertEqual(S10.present_characters(self.w, text), [])
        self.assertEqual(V.mention_sets(self.w, [dict(source=text)]), [set()])
        self.assertEqual(S10.present_characters(self.w, "Mine, Key, anubis, Agent, Guard."), [3, 4, 5, 2, 1])
        self.assertTrue(S9.word_rx("Key").search(text))  # glossary retains its own matching policy

    def test_full_name_does_not_activate_another_persons_given_name(self):
        people = [dict(id=1, name="Misaki", kind="person"),
                  dict(id=2, name="Shokuhou Misaki", kind="person")]
        self.assertEqual(list(S9.character_mentions(people, "Shokuhou Misaki arrived.")), [(0, 2)])
        self.assertEqual([cid for _, cid in S9.character_mentions(
            people, "Shokuhou Misaki talked to Misaki.")], [2, 1])

    def test_blank_rule_does_not_use_prompt_capacity(self):
        rule = dict(id=1, listener=1, state="*", start=0, end=None, priority=0,
                    self=None, address=" ", refer="")
        self.w["rules"] = {(2, "speech"): [rule]}
        chunk = [dict(source="Agent, Guard", chapter=1, para=1, pos=100001, conf=True,
                      spk_id=2, lst_id=1, spk="Agent", lst="Guard", mode="speech", state="normal")]
        self.assertEqual(S9.build_context(self.w, chunk)[0]["pronouns"], [])
        self.assertEqual(S10.build_context_unlabeled(self.w, chunk)[0]["pronouns"], [])
        self.assertEqual(len(B.gold_dialogue(self.w, chunk)[1]), 1)
        rule["refer"] = "hắn"
        self.assertEqual(len(S10.build_context_unlabeled(self.w, chunk)[0]["pronouns"]), 1)

    def test_explicit_labels_work_without_a_scene_catalogue(self):
        chunk = [dict(source="The key is mine.", spk_id=2, lst_id=1, mode="narration")]
        ctx, missing = S9.build_context(self.w, chunk)
        self.assertEqual([c["name"] for c in ctx["characters"]], ["Agent", "Guard"])
        self.assertEqual(missing, [])
        self.assertEqual(ctx["scene"], {})

    def test_load_world_does_not_query_scene_table(self):
        cur = mock.Mock()
        cur.fetchone.return_value = ("",)
        cur.fetchall.return_value = []
        world = S9.load_world(cur, 1)
        self.assertNotIn("scenes", world)
        self.assertFalse(any("chapterscenes" in call.args[0].lower() for call in cur.execute.call_args_list))


class Config(unittest.TestCase):
    def test_values(self):
        self.assertEqual(S10.DEFAULT, S10.PronounConfig(32, True, True, True, "Sensei"))
        self.assertEqual(S10.LEGACY, S10.PronounConfig(16, False, False, False, "Sensei"))
        self.assertEqual(S10.MAX_PRON_LINES, S10.DEFAULT.max_lines)

    def test_frozen(self):
        with self.assertRaises(Exception):
            S10.DEFAULT.max_lines = 5


class LegacyIsIdenticalToOriginal(unittest.TestCase):
    def test_every_chunk_scope_and_cap(self):
        n = 0
        for w in (make_world(), make_world2()):
            for ch, scope, chunk, st in all_chunks(w):
                for cap in (1, 2, 3, 16, 10 ** 6):
                    ctx, truncated = S10.build_context_unlabeled(w, chunk, st, replace(S10.LEGACY, max_lines=cap))
                    lines, chars, trunc = old_context(w, chunk, st, cap)
                    where = (ch, scope, chunk[0]["para"], cap)
                    self.assertEqual(ctx["pronouns"], lines, where)
                    self.assertEqual(ctx["characters"], chars, where)
                    self.assertEqual(truncated, trunc, where)
                    n += 1
        self.assertGreater(n, 40)


class Default(unittest.TestCase):
    def setUp(self):
        self.w = make_world()
        self.chunks = B.chunk_paras(self.w["paras"][1])

    def test_hidden_hero_and_generic_groups_get_rules(self):
        chunk = self.chunks[2]                                         # P4: Sensei -> Group, không ai được nhắc tên
        old, _ = S10.build_context_unlabeled(self.w, chunk, "", S10.LEGACY)
        new, _ = S10.build_context_unlabeled(self.w, chunk)
        self.assertEqual(old["pronouns"], [])
        self.assertEqual({(l["speaker"], l["listener"]) for l in new["pronouns"]},
                         {("Sensei", "Group"), ("Sensei", "Arius Squad kids")})

    def test_characters_block_only_lists_people_named_in_text(self):
        ctx, _ = S10.build_context_unlabeled(self.w, self.chunks[2])
        self.assertEqual(ctx["characters"], [])                        # Sensei/nhóm chỉ được 'mở' để chọn rule
        ctx, _ = S10.build_context_unlabeled(self.w, self.chunks[0])          # P1 + P2 nhắc Arona, Sensei, Hina
        self.assertEqual([c["name"] for c in ctx["characters"]], ["Arona", "Sensei", "Hina"])

    def test_group_with_two_named_members_keeps_old_rule(self):
        self.assertNotIn(7, S10.open_presence(self.w, []))             # 'Arona, Plana' chỉ có mặt khi cả hai được nhắc

    def test_open_presence_function(self):
        ids = S10.open_presence(self.w, [2])
        self.assertEqual(ids[0], 2)
        self.assertEqual(set(ids), {2, 5, 6, 1})
        self.assertEqual(S10.open_presence(self.w, [1, 5, 6]), [1, 5, 6])      # không thêm trùng
        self.assertEqual(S10.open_presence(self.w, [], protagonist="Nobody"), [5, 6])

    def test_leaks_labels_is_false_for_default(self):
        for w in (make_world(), make_world2()):
            for ch, scope, chunk, st in all_chunks(w):
                self.assertFalse(S10.leaks_labels(w, chunk, st), (ch, scope, chunk[0]["para"]))


class Ordering(unittest.TestCase):
    def setUp(self):
        self.w = make_world2()
        self.chunk = B.chunk_paras(self.w["paras"][1])[1]               # P2: Hina -> Sensei, không nhắc tên ai
        self.scope = "Arona and Sensei talked.\nHina frowned at Arona."

    def pairs(self, cfg):
        ctx, _ = S10.build_context_unlabeled(self.w, self.chunk, self.scope, cfg)
        return [(l["speaker"], l["listener"]) for l in ctx["pronouns"]]

    def test_hero_pairs_first(self):
        cfg = replace(S10.DEFAULT, open_presence=False)
        self.assertEqual(self.pairs(cfg), [("Arona", "Sensei"), ("Hina", "Sensei"), ("Hina", "Arona")])

    def test_without_hero_first_follows_mention_order(self):
        cfg = replace(S10.DEFAULT, open_presence=False, hero_first=False)
        self.assertEqual(self.pairs(cfg), [("Arona", "Sensei"), ("Hina", "Arona"), ("Hina", "Sensei")])

    def test_narrator_lines_local_or_all(self):
        self.assertFalse(any(s == "Narrator" for s, _ in self.pairs(S10.DEFAULT)))
        cfg = replace(S10.DEFAULT, narrator_local=False)
        self.assertEqual(self.pairs(cfg)[:2], [("Narrator", "Arona"), ("Narrator", "Hina")])

    def test_cap_and_truncated(self):
        full, t0 = S10.build_context_unlabeled(self.w, self.chunk, self.scope, replace(S10.DEFAULT, max_lines=99))
        cut, t = S10.build_context_unlabeled(self.w, self.chunk, self.scope, replace(S10.DEFAULT, max_lines=2))
        self.assertEqual(t0, 0)
        self.assertEqual(len(cut["pronouns"]), 2)
        self.assertEqual(cut["pronouns"], full["pronouns"][:2])
        self.assertEqual(t, len(full["pronouns"]) - 2)


class Rendering(unittest.TestCase):
    def test_render_unlabeled_passes_cfg_through(self):
        w = make_world()
        chunk = B.chunk_paras(w["paras"][1])[2]
        legacy = S10.render_unlabeled(w, chunk, cfg=S10.LEGACY)[0][1]["content"]
        default = S10.render_unlabeled(w, chunk)[0][1]["content"]
        self.assertEqual(S10.block(legacy, "pronouns"), "(không có)")
        self.assertIn("Sensei → Group", S10.block(default, "pronouns"))


class ProductionGuard(unittest.TestCase):
    def test_default_equals_open_hero_variant(self):
        for w in (make_world(), make_world2()):
            for spec in ("chunk", "prev", "chapter", "window:2"):
                V.guard_production(w, sorted(w["paras"]), spec)        # không ném lỗi

    def test_guard_detects_difference(self):
        with mock.patch.object(V, "build_lines", lambda *a, **k: [{"speaker": "x"}]):
            with self.assertRaises(RuntimeError) as cm:
                V.guard_production(make_world(), [1], "chapter")
        self.assertIn("open+hero (DEFAULT) KHÁC step10", str(cm.exception))

    def test_guard_skips_when_default_changed(self):
        changed = replace(S10.DEFAULT, hero_first=False)
        with mock.patch.object(S10, "DEFAULT", changed):
            with mock.patch.object(V, "build_lines", lambda *a, **k: [{"speaker": "x"}]):
                V.guard_production(make_world(), [1], "chapter")        # bỏ qua, không ném lỗi


class GuessedModeRecords(unittest.TestCase):
    """3b: prompt không nhãn giữ mode đoán từ văn bản, bỏ '-' và 'None'."""

    def setUp(self):
        self.w = make_world()
        self.chunks = B.chunk_paras(self.w["paras"][1])

    def test_known_person_names(self):
        self.assertEqual(S10.known_person_names(self.w), ["Sensei", "Arona", "Saori", "Hina", "Plana"])   # không có group / narrator

    def test_records_use_guessed_mode_and_blank_labels(self):
        recs = S10.para_records_unlabeled(self.chunks[0], self.w)          # P1 dẫn truyện, P2 'Hina waited.'
        self.assertEqual([r["mode"] for r in recs], ["narration", "narration"])
        recs = S10.para_records_unlabeled(self.chunks[1], self.w)          # P3 '"Hello."'
        self.assertEqual(recs, [dict(id="P1", para=3, mode="speech", speaker=None, listener=None, state=None,
                                     text='"Hello."')])

    def test_mode_comes_from_text_not_from_label(self):
        chunk = [dict(p, mode="sfx", spk=None, lst=None, spk_id=None, lst_id=None) for p in self.chunks[1]]
        self.assertEqual(S10.para_records_unlabeled(chunk, self.w)[0]["mode"], "speech")

    def test_short_line_with_a_known_name_is_narration_otherwise_sfx(self):
        base = dict(self.chunks[0][0])
        arona = [dict(base, source="Arona.")]
        thud = [dict(base, source="Thud.")]
        self.assertEqual(S10.para_records_unlabeled(arona, self.w)[0]["mode"], "narration")
        self.assertEqual(S10.para_records_unlabeled(thud, self.w)[0]["mode"], "sfx")

    def test_prompt_shows_id_and_mode_only(self):
        content = S10.render_unlabeled(self.w, self.chunks[1])[0][1]["content"]
        self.assertIn('[P1 | speech] "Hello."', content)
        self.assertNotIn("None", content)
        self.assertNotIn("| - |", content)

    def test_same_prompt_with_or_without_labels(self):
        for ch, scope, chunk, st in all_chunks(self.w):
            self.assertEqual(S10.render_unlabeled(self.w, chunk, scope_text=st)[0],
                             S10.render_unlabeled(self.w, S10.scrubbed(chunk), scope_text=st)[0])

    def test_step12_consistency_assertion(self):
        """step12.make_record kiểm: prompt do step11.render_full dựng == PT.render_user(ctx, para_records_unlabeled(chunk, w), ...)."""
        for ch, scope, chunk, st in all_chunks(self.w):
            msgs, ctx, extra = S11.render_full(self.w, chunk, False, True, st, True, True)
            paras = S10.para_records_unlabeled(chunk, self.w)
            prev, ex = extra["prev"], S11.as_examples(extra["examples"])
            self.assertEqual(msgs[1]["content"], S9.PT.render_user(ctx, paras, prev, ex), (ch, scope, chunk[0]["para"]))

    def test_template_is_v2_when_shared_dir_exists(self):
        if not os.path.isdir(S9._SHARED_DIR):
            self.skipTest("không có thư mục src/shared cạnh STAGE1_PREPARE_DATA_TRAIN")
        self.assertEqual(S9.PT.TEMPLATE_VERSION, "v2")
        self.assertTrue(os.path.abspath(S9.PT.__file__).startswith(S9._SHARED_DIR))


class InvisiblePeople(unittest.TestCase):
    def setUp(self):
        self.w = make_world()
        self.chunk = B.chunk_paras(self.w["paras"][1])[2]                  # P4: Sensei -> Group, không nhắc tên ai

    def test_legacy_sees_hero_and_group_as_hidden(self):
        self.assertEqual(S10.invisible_labeled_people(self.w, self.chunk, "", S10.LEGACY), {"Sensei", "Group"})

    def test_default_counts_them_as_present(self):
        self.assertEqual(S10.invisible_labeled_people(self.w, self.chunk), set())

    def test_person_really_absent_stays_hidden(self):
        chunk = [dict(p, spk_id=3, lst_id=4, spk="Saori", lst="Hina") for p in self.chunk]   # Saori, Hina không có trong văn bản
        self.assertEqual(S10.invisible_labeled_people(self.w, chunk), {"Saori", "Hina"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
