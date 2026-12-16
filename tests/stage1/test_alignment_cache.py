import unittest
from unittest.mock import patch
import align_clean as align


class AlignmentFeatures(unittest.TestCase):
    def test_score_and_alignment_identical_to_uncached(self):
        en = ['"Alice?"', 'School 123', 'School 124', '“Alice”']
        vi = ['“Alice?”', 'Trường 123', 'Trường 124', '“Alice”']
        with patch.object(align, "KNOWN_CHARS", ["Alice"]):
            with patch.object(align, "known_set", wraps=align.known_set) as seen:
                actual = align.align(en, vi)
                self.assertLessEqual(seen.call_count, 2 * (len(en) + len(vi)))
            for a, b, score in actual:
                if a and b:
                    self.assertEqual(score, align.pair_score(" ".join(en[i] for i in a),
                                                             " ".join(vi[j] for j in b)))

    def test_names_are_not_cached_between_runs(self):
        with patch.object(align, "KNOWN_CHARS", []):
            before = align.align(["Alice"], ["Alice"])
        with patch.object(align, "KNOWN_CHARS", ["Alice"]):
            after = align.align(["Alice"], ["Alice"])
        self.assertNotEqual(before, after)

    def test_export_cache_preserves_order_and_is_bounded(self):
        from step10_unlabeled import present_characters
        world = {"chars": {i: dict(id=i, name=n, kind="person") for i, n in enumerate(("Alice", "Ben"), 1)}}
        cache = dict(world, _presence_cache={})
        for i in range(10):
            text = f"Ben and Alice {i}"
            expected = present_characters(world, text)
            self.assertEqual(expected, [2, 1])
            present_characters(cache, text).clear()
            self.assertEqual(present_characters(cache, text), expected)
        self.assertEqual(len(cache["_presence_cache"]), 8)

    def test_fast_filter_matches_original_regex(self):
        import re
        from step9_context import glossary_for, word_rx
        forms = ["Kis", "SFX", "Trường", "K.S"]
        for flags in (0, re.I):
            item = dict(src="Kis", tgt="KIS", note="", keep=False, forms=forms,
                        rx=[word_rx(f, flags) for f in forms])
            legacy = {k: v for k, v in item.items() if k != "forms"}
            for text in ("Kİſ!", "kıS", "Sfx", "123SFX", "TRƯỜNG", "k.s", "SKIS", "None"):
                self.assertEqual(glossary_for([item], text), glossary_for([legacy], text))
