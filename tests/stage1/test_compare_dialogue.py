"""Guard role hints against label leakage and silent listener-only no-ops."""
import unittest

from experiments.compare_dialogue import E, explicit_hints, with_hints


class DialogueExperiment(unittest.TestCase):
    def test_only_source_changes_attribution(self):
        chapter = [dict(para=1, source='"I know," Koharu told Hanako.', target="chị", spk="Hanako")]
        names = ["Koharu", "Hanako"]
        a = explicit_hints(chapter, names)
        self.assertEqual((a[1]["speaker"], a[1]["listener"]), ("Koharu", "Hanako"))
        chapter[0].update(target="tôi", spk="Sensei", lst="Mika", state="hostile", brk=True, conf=True)
        self.assertEqual(explicit_hints(chapter, names), a)

    def test_skip_ambiguous_and_indirect_reply(self):
        source = ['"Hanako, are you all right?"', '"Yes, I am."', '"Hanako! Koharu! Stop!"']
        rows = [dict(para=i, source=s) for i, s in enumerate(source, 1)]
        hints = explicit_hints(rows, ["Koharu", "Hanako"])
        self.assertEqual(list(hints), [1])
        self.assertEqual(hints[1]["listener"], "Hanako")

    def test_listener_only_hint_is_visible_and_baseline_is_preserved(self):
        p = dict(para=1, id="P1", text='"Mika, wait!"', mode="speech", speaker=None, listener=None, state=None)
        hints = {1: dict(speaker="", listener="Mika", evidence=["gọi tên"])}
        b, applied = with_hints([p], hints)
        self.assertEqual(E.PT._para_line(p), '[P1 | speech] "Mika, wait!"')
        self.assertEqual(E.PT._para_line(b[0]), '[P1 | speech | ?>Mika | -] "Mika, wait!"')
        self.assertEqual(applied[0]["para"], 1)
        for field in ("speaker", "listener", "state"):
            with self.assertRaises(ValueError):
                with_hints([{**p, field: "unexpected"}], hints)
        narration = dict(p, mode="narration")
        self.assertEqual(with_hints([narration], hints), ([narration], []))
