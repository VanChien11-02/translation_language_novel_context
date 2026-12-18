import unittest

from dialogue_qa import infer_turns, review_turns


NAMES = ["Koharu", "Hanako", "Mika", "Sensei", "Group"]


def row(n, en, vi, **fields):
    base = dict(chapter=29, para=n, source_en=en, target_vi=vi, confirmed="Y", mode="speech",
                speaker="Koharu", listener="Hanako", state="normal")
    return {**base, **fields}


def lookup(speaker, listener, state, para):
    if (speaker, listener) == ("Koharu", "Hanako"):
        return {"self": "em", "address": "chị"}


class Attribution(unittest.TestCase):
    def test_inline_and_response(self):
        a, b = infer_turns(['Koharu asked Hanako, "Are you okay?"', '"Yes, I am."'], NAMES)
        self.assertEqual((a["speaker"], a["listener"]), ("Koharu", "Hanako"))
        self.assertEqual((b["speaker"], b["listener"]), ("Hanako", "Koharu"))

    def test_named_action_and_facing(self):
        turns = infer_turns(["Koharu looked at Hanako and said.", '"I know."',
                             '"Koharu-chan, wait!" Hanako shouted.'], NAMES)
        self.assertEqual([(x["speaker"], x["listener"]) for x in turns[1:]],
                         [("Koharu", "Hanako"), ("Hanako", "Koharu")])

    def test_mentions_and_ambiguous_evidence(self):
        for source in ['"I saw Koharu."', '"I found Koharu’s bag."', '"It is me, Koharu."',
                       '"Hanako," she said, "come here."', "'Hanako, come here.'"]:
            self.assertFalse(infer_turns([source], NAMES)[0], source)
        for source in ['"Hanako, wait!" Hanako said.', '"Mika! Koharu! Stop!"',
                       'Koharu told Mika, "Hanako, wait!"']:
            self.assertTrue(infer_turns([source], NAMES)[0]["ambiguous"], source)

    def test_no_label_or_target_leak(self):
        item = row(1, '"Sensei, wait!" Mika said.', "“Thầy ơi!”")
        guessed = review_turns([item], NAMES, lookup)[0]
        self.assertEqual((guessed["speaker"], guessed["listener"]), ("Mika", "Sensei"))
        changed = dict(item, target_vi="“Tớ sai rồi.”", speaker="Sensei", listener="Mika")
        self.assertEqual(guessed["hint"], review_turns([changed], NAMES, lookup)[0]["hint"])
        self.assertEqual(item["speaker"], "Koharu")
        labeled = review_turns([item], NAMES, lookup, labeled=True)[0]
        self.assertEqual(labeled["speaker"], "Koharu")
        self.assertTrue(any("EN gợi ý" in msg for msg in labeled["issues"]))


class Continuity(unittest.TestCase):
    def test_labeled_self_and_listener(self):
        items = [row(1, '"I know. You know."', "“Em biết. Chị biết.”"),
                 row(2, '"I know. You know."', "“Chị biết. Em biết.”")]
        first, second = review_turns(items, NAMES, lookup, labeled=True)
        self.assertEqual(first["issues"], [])
        self.assertEqual(sum("từ đoạn 1" in msg for msg in second["issues"]), 2)
        self.assertEqual(sum("đảo vai" in msg for msg in second["issues"]), 2)

    def test_boundary_and_changes_of_state(self):
        first = row(1, '"I know."', "“Em biết.”")
        for fields in [dict(chapter=30), dict(para=4), dict(scene_break="Y"), dict(state="angry"),
                       dict(listener="Mika"), dict(speaker="Hanako", listener="Koharu")]:
            other = {**row(2, '"I know."', "“Tôi biết.”"), **fields}
            self.assertFalse(review_turns([first, other], NAMES, lookup, labeled=True)[1]["issues"])

    def test_number_and_scoped_exception(self):
        items = [row(1, '"We know."', "“Chúng em biết.”"), row(2, '"I know."', "“Em biết.”"),
                 row(3, '"I know."', "“Tớ biết.”")]
        exceptions = {(29, 3, "Koharu", "Hanako", "speech"): [("tớ", "cậu")]}
        result = review_turns(items, NAMES, lookup, labeled=True, exceptions=exceptions)
        self.assertFalse(any(x["issues"] for x in result))
        self.assertTrue(review_turns(items, NAMES, lookup, labeled=True)[2]["issues"])

    def test_same_speaker_across_pause(self):
        sources = ["Koharu’s voice grew louder.", '"We are here."', '"..."', '"I am serious."',
                   "She took a breath.", '"Please believe us."', '"..."', "Koharu’s plea was sincere."]
        items = [row(i, s, t) for i, (s, t) in enumerate(zip(sources, [
            "", "“Chúng em ở đây.”", "“…”", "“Chị nghiêm túc.”", "", "“Tin đi.”", "“…”", ""]), 213)]
        result = review_turns(items, NAMES, lookup)
        self.assertEqual(result[3]["speaker"], "Koharu")
        self.assertTrue(any("từ đoạn 214" in s for s in result[3]["issues"]))
        items[4]["source_en"] = "Mika entered the room."
        self.assertFalse(review_turns(items, NAMES, lookup)[3]["hint"])

    def test_mixed_self_without_labels(self):
        mixed = row(29, '"You care more about them than me. You do not need me."',
                    "“Thầy quan tâm họ hơn tôi. Thầy không cần em.”")
        self.assertIn("trong cùng lượt", review_turns([mixed], NAMES, lookup)[0]["issues"][0])
        mixed["target_vi"] = "“Thầy quan tâm họ hơn em. Thầy không cần em.”"
        self.assertFalse(review_turns([mixed], NAMES, lookup)[0]["issues"])
