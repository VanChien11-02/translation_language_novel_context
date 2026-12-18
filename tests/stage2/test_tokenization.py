import unittest

from src.STAGE2_FINE_TUNE_MODEL.training.tokenization import length_stats, token_lengths


class TokenScan(unittest.TestCase):
    def test_batches_preserve_order_and_count_each_text_once(self):
        calls = []

        def tokenizer(texts, add_special_tokens):
            self.assertFalse(add_special_tokens)
            calls.extend(texts)
            return {"input_ids": [list(range(len(text))) for text in texts]}

        texts = ["abc", "x", "five!", "de"]
        lengths = token_lengths(tokenizer, texts, batch_size=3)
        self.assertEqual(calls, texts)
        self.assertEqual(lengths, [3, 1, 5, 2])
        self.assertEqual(length_stats(lengths, 3072), {
            "n": 4, "min": 1, "mean": 2, "p95": 5, "max": 5, "suggested_max_seq_len": 1024,
        })
