"""Test cho s3_suggest_rules bằng Gemini giả (không cần API, không cần DB). Chạy trong src/STAGE3_TRANSLATE/tests_s3:  python test_s3_suggest_rules.py"""
import _paths  # noqa: F401  (phải đứng TRƯỚC các import s3_*)
import csv
import json
import os
import tempfile
import unittest

import s3_suggest_rules as S

STATES = ["normal", "worried", "hostile", "sarcastic", "panic", "regret", "pleading", "angry", "sad"]
HEADER = ["speaker", "listener", "mode", "state", "self", "address", "refer", "start_chapter", "start_para", "end_chapter", "end_para", "confirmed", "note"]


def rule(spk, lst, self_, address, state="*", confirmed="Y", refer="", note=""):
    return dict(speaker=spk, listener=lst, mode="speech", state=state, self=self_, address=address, refer=refer, start_chapter="", start_para="",
                end_chapter="", end_para="", confirmed=confirmed, note=note)


CHARS = [dict(name="Sensei", kind="person", gender="male", display_vi="Sensei", description="Giáo viên"),
         dict(name="Arona", kind="person", gender="female", display_vi="Arona", description="AI của Shittim Chest"),
         dict(name="Plana", kind="person", gender="female", display_vi="Plana", description="AI"),
         dict(name="Saori", kind="person", gender="female", display_vi="Saori", aliases="Joumae Saori | Sacchan", description="Cựu thủ lĩnh Arius"),
         dict(name="Himari", kind="person", gender="female", display_vi="Himari", description="Học sinh Millennium"),
         dict(name="Juri", kind="person", gender="female", display_vi="Juri", description="Học sinh"),
         dict(name="Arius Squad", kind="group", gender="", display_vi="", description="nhóm")]
RULES = [rule("Arona", "Sensei", "em", "thầy"), rule("Plana", "Sensei", "em", "thầy"), rule("Sensei", "Arona", "thầy", "em"), rule("Sensei", "Plana", "thầy", "em"),
         rule("Saori", "Sensei", "ta / chúng tôi", "ngươi", state="hostile", note="trước khi tỉnh ngộ"), rule("Saori", "Sensei", "em", "Sensei / thầy", state="panic")]


def en_text():
    """Chương 101, hai cửa sổ 14 đoạn, mỗi cửa sổ: Himari-san + Sensei gần nhau (p0, p2); Arona + Sensei cùng đoạn (p5, đã có rule hai chiều);
    Juri + Saori gần nhau (p8, p9). Các cặp khác cách nhau > 2 đoạn nên KHÔNG được coi là tương tác."""
    p = []
    for w in range(2):
        block = [f"Filler {w}-{i} with nothing in it." for i in range(14)]
        block[0] = f'"Himari-san, are you sure about this?" Sensei asked while Himari looked at the map {w}.'
        block[2] = "Himari gave Sensei a small nod and said nothing more."
        block[5] = "Arona nodded at Sensei and said nothing more."
        block[8] = f'Juri glared at Saori for a long time {w}, and Saori glared back.'
        block[9] = "Saori turned away from Juri."
        p += block
    return p


def write_en(d, paras, ch=101):
    path = os.path.join(d, "en.txt")
    with open(path, "w", encoding="utf-8") as f:
        f.write(f"Chapter {ch}: Test\n\n" + "\n\n".join(paras) + "\n")
    return path


class Basics(unittest.TestCase):
    def setUp(self):
        self.roster = S.Roster(CHARS)

    def test_roster_ignores_groups_and_resolves_aliases(self):
        self.assertNotIn("Arius Squad", self.roster.rows)
        self.assertEqual((self.roster.canon("joumae saori"), self.roster.canon("SACCHAN"), self.roster.canon("Nobody")), ("Saori", "Saori", None))

    def test_alias_first_letter_is_case_insensitive(self):
        chars = CHARS + [dict(name="Other Sensei", kind="person", gender="male", display_vi="Sensei thế giới khác", aliases="the man | Other Sensei")]
        r = S.Roster(chars)
        self.assertEqual(r.present("The man smiled. Later the man left."), {"Other Sensei"})
        self.assertEqual(r.present("The manager smiled."), set())                  # vẫn theo ranh giới từ
        self.assertEqual(r.present("Another Sensei appeared."), {"Sensei"})        # 'Other Sensei' không khớp giữa 'Another'; chỉ còn Sensei

    def test_present_respects_word_boundaries_and_honorifics(self):
        self.assertEqual(self.roster.present('"Himari-san, wait," said Sensei.'), {"Himari", "Sensei"})
        self.assertEqual(self.roster.present("Sensei's tablet and Plana-chan."), {"Sensei", "Plana"})
        self.assertEqual(self.roster.present("Himarin and Aronas are not names."), set())

    def test_find_gaps(self):
        gaps = {(g["a"], g["b"]): g for g in S.find_gaps(self.roster, RULES, {101: en_text()})}
        self.assertEqual(gaps[("Himari", "Sensei")]["missing"], [("Himari", "Sensei"), ("Sensei", "Himari")])
        self.assertEqual(gaps[("Juri", "Saori")]["missing"], [("Juri", "Saori"), ("Saori", "Juri")])
        self.assertNotIn(("Arona", "Sensei"), gaps)                              # đã có hai chiều
        self.assertEqual(gaps[("Himari", "Sensei")]["windows"], 2)

    def test_existing_direction_is_not_missing_and_unconfirmed_rule_counts(self):
        rules = RULES + [rule("Sensei", "Himari", "thầy", "em", confirmed="")]       # chờ duyệt vẫn tính là đã có
        g = {(g["a"], g["b"]): g for g in S.find_gaps(self.roster, rules, {101: en_text()})}[("Himari", "Sensei")]
        self.assertEqual(g["missing"], [("Himari", "Sensei")])

    def test_people_in_the_same_window_but_far_apart_are_not_a_pair(self):
        pairs = {(g["a"], g["b"]) for g in S.find_gaps(self.roster, RULES, {101: en_text()})}
        self.assertEqual(pairs, {("Himari", "Sensei"), ("Juri", "Saori")})              # không có Himari-Saori, Juri-Sensei...

    def test_thresholds(self):
        self.assertEqual(S.find_gaps(self.roster, RULES, {101: en_text()}, S.SuggestConfig(min_windows=3)), [])
        self.assertEqual(S.find_gaps(self.roster, RULES, {101: en_text()}, S.SuggestConfig(min_mentions=5)), [])

    def test_snippets_prefer_both_names_with_dialogue(self):
        gap = {(g["a"], g["b"]): g for g in S.find_gaps(self.roster, RULES, {101: en_text()})}[("Himari", "Sensei")]
        sn = S.pick_snippets(self.roster, gap, S.SuggestConfig(snippets=2))
        self.assertEqual(len(sn), 2)
        self.assertTrue(all("Himari" in t and "Sensei" in t for _, _, t in sn))

    def test_honorific_cues(self):
        self.assertEqual(S.honorific_cues(["Himari", "Juri"], "Himari-san smiled. HIMARI-SAN, wait. Juri glared."), {"Himari": {"san": 2}})

    def test_analog_patterns_need_support(self):
        p = S.analog_patterns(RULES, "Sensei", min_support=2)
        self.assertEqual(p["to_teacher"], ("em", "thầy", "", 2))
        self.assertEqual(p["from_teacher"], ("thầy", "em", "", 2))
        self.assertEqual(S.analog_patterns(RULES, "Sensei", min_support=3), {"to_teacher": None, "from_teacher": None})
        self.assertEqual(S.analog_patterns([dict(r, confirmed="") for r in RULES])["to_teacher"], None)   # rule chưa duyệt không làm mẫu

    def test_state_rows_do_not_count_as_patterns(self):
        only_states = [r for r in RULES if r["speaker"] == "Saori"]
        self.assertEqual(S.analog_patterns(only_states), {"to_teacher": None, "from_teacher": None})

    def test_vocabulary(self):
        v = S.vocabulary(self.roster, RULES)
        for w in ("thầy", "chúng tôi", "sensei", "ngươi", "himari"):
            self.assertIn(w, v)
        self.assertNotIn("bẩm", v)


class Prompt(unittest.TestCase):
    def test_prompt_contains_everything_the_model_needs(self):
        roster = S.Roster(CHARS)
        gaps = S.find_gaps(roster, RULES, {101: en_text()})
        blocks = [S.gap_block(roster, g, S.pick_snippets(roster, g), S.honorific_cues(roster.rows, "Himari-san")) for g in gaps]
        prompt = S.build_prompt(roster, RULES, blocks, S.analog_patterns(RULES), STATES, S.vocabulary(roster, RULES), "Học sinh gọi Sensei là thầy.")
        for want in ("Cần rule: Himari -> Sensei; Sensei -> Himari", "Kính ngữ gặp trong văn bản", "Himari-san, are you sure", "hostile",
                     "Saori -> Sensei [speech, state=hostile]", "self='em', address='thầy'", "Học sinh gọi Sensei là thầy.", "Không có bằng chứng thì KHÔNG thêm dòng state",
                     "'ngươi' / 'ta' chỉ dùng khi", "chỉ dành cho HỌC SINH <-> Sensei"):
            self.assertIn(want, prompt)
        self.assertNotIn("(chưa đủ rule", prompt)

    def test_unconfirmed_rules_are_not_given_as_convention(self):
        roster = S.Roster(CHARS)
        prompt = S.build_prompt(roster, [rule("Arona", "Sensei", "em", "thầy", confirmed="")], [], S.analog_patterns([]), STATES, set())
        self.assertNotIn("Arona -> Sensei [speech", prompt)
        self.assertIn("(chưa đủ rule để rút mẫu)", prompt)


def item(spk, lst, self_="em", address="thầy", state="*", conf="medium", basis="analog", ev="rule: Arona -> Sensei", note="", refer=""):
    return dict(speaker=spk, listener=lst, mode="speech", state=state, self_pronoun=self_, address_pronoun=address, refer_pronoun=refer,
                confidence=conf, basis=basis, evidence=ev, note=note)


class Validate(unittest.TestCase):
    def setUp(self):
        self.roster = S.Roster(CHARS)
        self.gaps = S.find_gaps(self.roster, RULES, {101: en_text()})
        self.vocab = S.vocabulary(self.roster, RULES)
        self.snip = '"Himari-san, are you sure about this?" Sensei asked'

    def run_validate(self, items):
        return S.validate(items, self.roster, RULES, self.gaps, STATES, self.vocab, self.snip, '{"Himari": {"san": 3}}')

    def reasons(self, items):
        return [why for _, why in self.run_validate(items)[1]]

    def test_good_rows_pass_with_blank_confirmed_and_marked_note(self):
        ok, review = self.run_validate([item("Himari", "Sensei", ev="Himari-san, are you sure", conf="high", basis="honorific"), item("Sensei", "Himari")])
        self.assertEqual((len(ok), review), (2, []))
        self.assertEqual(ok[0]["confirmed"], "")
        self.assertTrue(ok[0]["note"].startswith("[API từ EN, high, honorific]"))
        self.assertEqual((ok[0]["start_chapter"], ok[0]["end_para"]), ("", ""))          # mốc thời gian để trống

    def test_state_row_is_accepted_when_it_differs_from_star(self):
        ok, review = self.run_validate([item("Himari", "Sensei"), item("Himari", "Sensei", state="panic", self_="tôi", address="ông", note="khi hoảng sợ")])
        self.assertEqual([r["state"] for r in ok], ["*", "panic"])
        self.assertEqual(review, [])

    def test_state_row_identical_to_star_is_redundant(self):
        self.assertEqual(self.reasons([item("Himari", "Sensei"), item("Himari", "Sensei", state="angry")]), ["dòng state trùng dòng '*' (thừa)"])

    def test_state_row_needs_a_star_row(self):
        self.assertEqual(self.reasons([item("Juri", "Saori", state="hostile")]), ["dòng state không có dòng '*' của cùng chiều"])

    def test_state_row_can_rely_on_an_existing_star_rule(self):
        rules = RULES + [rule("Himari", "Sensei", "em", "thầy")]
        gaps = [dict(a="Himari", b="Sensei", windows=2, missing=[("Himari", "Sensei")], items=[])]
        ok, review = S.validate([item("Himari", "Sensei", state="panic", self_="tôi", address="ông")], self.roster, rules, gaps, STATES, self.vocab, "")
        self.assertEqual((len(ok), review), (1, []))

    def test_invalid_state_unknown_character_same_person_vocab_direction(self):
        got = self.reasons([item("Himari", "Sensei", state="furious"), item("Anubis", "Sensei"), item("Himari", "Himari"),
                            item("Himari", "Sensei", self_="bẩm"), item("Arona", "Sensei")])
        self.assertEqual(got[0], "state 'furious' không thuộc danh sách hợp lệ")
        self.assertEqual(got[1], "nhân vật không có trong characters.csv")
        self.assertEqual(got[2], "speaker trùng listener")
        self.assertIn("đại từ ngoài từ vựng cho phép", got[3])
        self.assertEqual(got[4], "không nằm trong các chiều được yêu cầu")

    def test_duplicate_rows(self):
        ok, review = self.run_validate([item("Himari", "Sensei"), item("Himari", "Sensei", self_="tôi")])
        self.assertEqual((len(ok), [w for _, w in review]), (1, ["trùng dòng khác trong kết quả API"]))

    def test_unverified_high_confidence_is_downgraded_and_goes_to_review(self):
        ok, review = self.run_validate([item("Himari", "Sensei", conf="high", basis="context", ev="She bowed deeply to Sensei")])
        self.assertEqual(ok, [])
        self.assertEqual(review[0][1], "độ tin cậy thấp: cần quyết định tay")
        self.assertIn("KHÔNG khớp văn bản", review[0][0]["note"])

    def test_verified_evidence_is_normalised(self):
        ok, _ = self.run_validate([item("Himari", "Sensei", conf="high", basis="honorific", ev='“Himari-san,  are you sure')])
        self.assertEqual(len(ok), 1)

    def test_low_confidence_goes_to_review_not_to_main_csv(self):
        ok, review = self.run_validate([item("Himari", "Sensei", conf="low", basis="guess", ev="")])
        self.assertEqual((ok, review[0][1]), ([], "độ tin cậy thấp: cần quyết định tay"))

    def test_alias_in_api_output_is_canonicalised(self):
        ok, _ = self.run_validate([item("Himari", "Sensei")])
        self.assertEqual(ok[0]["speaker"], "Himari")


class Offline(unittest.TestCase):
    def test_only_teacher_pairs_get_pattern_rows(self):
        roster = S.Roster(CHARS)
        gaps = S.find_gaps(roster, RULES, {101: en_text()})
        rows, left = S.offline_rows(gaps, S.analog_patterns(RULES))
        got = {(r["speaker"], r["listener"]): r for r in rows}
        self.assertEqual((got[("Himari", "Sensei")]["self"], got[("Himari", "Sensei")]["address"]), ("em", "thầy"))
        self.assertEqual((got[("Sensei", "Himari")]["self"], got[("Sensei", "Himari")]["address"]), ("thầy", "em"))
        self.assertEqual(sorted(left), [("Juri", "Saori"), ("Saori", "Juri")])         # cặp không có Sensei: chỉ API xử lý được
        self.assertTrue(all(r["confirmed"] == "" and r["state"] == "*" for r in rows))

    def test_students_filter_restricts_the_pattern(self):
        gaps = S.find_gaps(S.Roster(CHARS), RULES, {101: en_text()})
        rows, left = S.offline_rows(gaps, S.analog_patterns(RULES), students={"Juri"})
        self.assertEqual(rows, [])                                                # Himari không nằm trong danh sách học sinh
        rows, _ = S.offline_rows(gaps, S.analog_patterns(RULES), students={"Himari"})
        self.assertEqual(len(rows), 2)
        self.assertIn("chỉ đúng nếu Himari là học sinh", rows[0]["note"])

    def test_without_patterns_everything_is_left(self):
        gaps = S.find_gaps(S.Roster(CHARS), RULES, {101: en_text()})
        rows, left = S.offline_rows(gaps, {"to_teacher": None, "from_teacher": None})
        self.assertEqual((rows, len(left)), ([], 4))


class Files(unittest.TestCase):
    def test_append_rows_follows_the_file_header_keeps_content_and_backs_up(self):
        d = tempfile.mkdtemp()
        path = os.path.join(d, "pronoun_rules.csv")
        with open(path, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=HEADER)
            w.writeheader()
            w.writerow(RULES[0])
        with open(path, "a", encoding="utf-8") as f:
            f.write("")                                                       # file kết thúc bằng xuống dòng
        S.append_rows(path, S.RULE_FIELDS, [dict(rule("Himari", "Sensei", "em", "thầy", confirmed=""), note="[API từ EN, medium, analog]")])
        self.assertTrue(os.path.exists(path + ".bak"))
        with open(path, encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual([r["speaker"] for r in rows], ["Arona", "Himari"])
        self.assertEqual((rows[1]["confirmed"], rows[0]["confirmed"]), ("", "Y"))

    def test_append_rows_when_file_has_no_trailing_newline_and_new_file(self):
        d = tempfile.mkdtemp()
        path = os.path.join(d, "a.csv")
        with open(path, "w", encoding="utf-8") as f:
            f.write("speaker,listener,confirmed\nA,B,Y")
        S.append_rows(path, ["speaker", "listener", "confirmed", "extra"], [dict(speaker="C", listener="D", confirmed="", extra="x")], backup=False)
        with open(path, encoding="utf-8-sig") as f:
            self.assertEqual(f.read().splitlines(), ["speaker,listener,confirmed", "A,B,Y", "C,D,"])        # chỉ ghi cột có trong header
        new = os.path.join(d, "review.csv")
        S.append_rows(new, S.REVIEW_FIELDS, [dict(speaker="C", reason="vì sao")])
        with open(new, encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(rows[0]["reason"], "vì sao")

    def test_call_gemini_uses_cache_without_importing_the_api(self):
        d = tempfile.mkdtemp()
        key = S.hashlib.sha256(f"{S.PROMPT_VERSION}|m|P".encode("utf-8")).hexdigest()[:16]
        with open(os.path.join(d, f"rules_en_{key}.json"), "w", encoding="utf-8") as f:
            json.dump({"items": [{"speaker": "A"}]}, f)
        self.assertEqual(S.call_gemini("P", "m", d), ({"items": [{"speaker": "A"}]}, True))


class Main(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.seed = os.path.join(self.d, "seed")
        os.makedirs(self.seed)
        with open(os.path.join(self.seed, "characters.csv"), "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=["name", "kind", "gender", "display_vi", "third_person", "speech_style", "aliases", "description"])
            w.writeheader()
            for c in CHARS:
                w.writerow(c)
        self.rules_path = os.path.join(self.seed, "pronoun_rules.csv")
        with open(self.rules_path, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=HEADER)
            w.writeheader()
            w.writerows(RULES)
        self.en = write_en(self.d, en_text())
        self.out = os.path.join(self.d, "out")
        self._orig = S.call_gemini
        self.calls = []

        def fake(prompt, model, cache_dir, use_cache=True, retries=3):
            self.calls.append(prompt)
            return {"items": [item("Himari", "Sensei", ev="Himari-san, are you sure", conf="high", basis="honorific"), item("Sensei", "Himari"),
                              item("Juri", "Saori", conf="low", basis="guess", ev="")]}, False
        S.call_gemini = fake

    def tearDown(self):
        S.call_gemini = self._orig

    def argv(self, *extra):
        return ["--en", self.en, "--chapters", "101", "--seed-dir", self.seed, "--out", self.out, *extra]

    def rules_text(self):
        with open(self.rules_path, encoding="utf-8-sig") as f:
            return f.read()

    def test_preview_does_not_touch_csv(self):
        before = self.rules_text()
        self.assertEqual(S.main(self.argv()), 0)
        self.assertEqual(self.rules_text(), before)
        self.assertFalse(os.path.exists(os.path.join(self.seed, "pronoun_rules_review.csv")))
        self.assertEqual(len(self.calls), 1)
        with open(os.path.join(self.out, "rules_suggest_101-101.md"), encoding="utf-8") as f:
            md = f.read()
        self.assertIn("Himari → Sensei", md)
        self.assertIn("Cần xem", md)

    def test_apply_appends_unconfirmed_rows_and_review_file(self):
        S.main(self.argv("--apply"))
        with open(self.rules_path, encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
        new = [r for r in rows if r["speaker"] in ("Himari", "Sensei") and r["listener"] in ("Himari",) or (r["speaker"] == "Himari")]
        self.assertEqual({(r["speaker"], r["listener"]) for r in new}, {("Himari", "Sensei"), ("Sensei", "Himari")})
        self.assertTrue(all(r["confirmed"] == "" for r in new))
        self.assertEqual(len(rows), len(RULES) + 2)
        with open(os.path.join(self.seed, "pronoun_rules_review.csv"), encoding="utf-8-sig") as f:
            rev = list(csv.DictReader(f))
        self.assertEqual((rev[0]["speaker"], rev[0]["reason"]), ("Juri", "độ tin cậy thấp: cần quyết định tay"))

    def test_apply_twice_does_not_duplicate(self):
        S.main(self.argv("--apply"))
        n = len(self.rules_text().splitlines())
        S.main(self.argv("--apply"))
        self.assertEqual(len(self.rules_text().splitlines()), n)          # rule đã nối nên cặp không còn "thiếu" ở lần sau

    def test_offline_makes_no_api_call(self):
        S.main(self.argv("--offline"))
        self.assertEqual(self.calls, [])
        with open(os.path.join(self.out, "rules_suggest_101-101.md"), encoding="utf-8") as f:
            self.assertIn("Chưa xử lý", f.read())

    def test_bad_chapter_spec(self):
        with self.assertRaises(SystemExit):
            S.main(["--en", self.en, "--chapters", "10-1", "--seed-dir", self.seed])


if __name__ == "__main__":
    unittest.main()
