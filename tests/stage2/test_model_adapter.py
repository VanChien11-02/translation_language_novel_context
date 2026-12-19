"""Test lớp tương thích bằng tokenizer GIẢ (không cần GPU/mạng) trên dữ liệu thật của export.
Chạy:  python test_model_adapter.py  (đặt cùng thư mục với prompt_template.py, train_utils.py, pronoun_qa.py, model_adapter.py,
và đặt biến môi trường BUNDLE=<thư mục có val_labeled.jsonl>)"""
import json
import os
import unittest

from src.STAGE2_FINE_TUNE_MODEL.training import model_adapter as MA
import prompt_template as PT
import train_utils as TU

BUNDLE = os.environ.get("BUNDLE", os.path.dirname(os.path.abspath(__file__)))


class FakeQwen:
    chat_template = "x"

    def apply_chat_template(self, msgs, tokenize=False, add_generation_prompt=False, enable_thinking=True):
        s = "".join(f"<|im_start|>{m['role']}\n{m['content']}<|im_end|>\n" for m in msgs)
        if add_generation_prompt:
            s += "<|im_start|>assistant\n" + ("" if enable_thinking else "<think>\n\n</think>\n\n")
        return s


class FakeGemma:
    chat_template = "x"

    def apply_chat_template(self, msgs, tokenize=False, add_generation_prompt=False):
        if any(m["role"] == "system" for m in msgs):          # như Gemma 2
            raise ValueError("System role not supported")
        s = "<bos>" + "".join(
            f"<start_of_turn>{'model' if m['role'] == 'assistant' else m['role']}\n{m['content']}<end_of_turn>\n" for m in msgs)
        return s + ("<start_of_turn>model\n" if add_generation_prompt else "")


class Fake:
    """Giả lập tokenizer.decode + dataset đã mặt nạ: ký tự sau response_part là vùng có loss."""
    def __init__(self, text):
        self.text = text


def recs():
    path = os.path.join(BUNDLE, "val_labeled.jsonl")
    if not os.environ.get("BUNDLE") and not os.path.isfile(path):
        raise unittest.SkipTest("Set BUNDLE to run adapter tests with val_labeled.jsonl")
    with open(path, encoding="utf-8") as f:
        return [json.loads(l) for l in f if l.strip()]


class Adapter(unittest.TestCase):
    def setUp(self):
        self._saved = (PT.build_prompt_text, PT.build_train_text, TU.THINK_EMPTY, TU.check_masking)

    def tearDown(self):
        PT.build_prompt_text, PT.build_train_text, TU.THINK_EMPTY, TU.check_masking = self._saved

    def run_family(self, fam, tok):
        cfg = MA.install(PT, TU, fam)
        for r in recs():
            p = PT.build_prompt_text(tok, r["context"], r["paras"], r["prev"], r["examples"])
            t = PT.build_train_text(tok, r["context"], r["paras"], r["target"], r["prev"], r["examples"])
            self.assertTrue(t.startswith(p))
            self.assertTrue(t.rstrip().endswith(cfg["end"]))
            self.assertEqual(t.count(cfg["response_part"]), 1, "response_part phải xuất hiện đúng 1 lần")
            self.assertEqual(t.count(cfg["instruction_part"]), 1)
            tail = t.split(cfg["response_part"])[1]
            body = tail[len(cfg["think_empty"]):] if cfg["think_empty"] and tail.startswith(cfg["think_empty"]) else tail
            self.assertTrue(body.startswith("[P1]"))
        return cfg, t

    def test_qwen_is_left_untouched(self):
        """Qwen là họ native: install() không được thay hàm nào, để luôn khớp đúng phiên bản template của bundle."""
        before = (PT.build_prompt_text, PT.build_train_text, TU.THINK_EMPTY, TU.check_masking)
        tok = FakeQwen()
        originals = [PT.build_train_text(tok, r["context"], r["paras"], r["target"], r["prev"], r["examples"]) for r in recs()]
        self.run_family("qwen3", tok)
        self.assertEqual(before, (PT.build_prompt_text, PT.build_train_text, TU.THINK_EMPTY, TU.check_masking))
        after = [PT.build_train_text(tok, r["context"], r["paras"], r["target"], r["prev"], r["examples"]) for r in recs()]
        self.assertEqual(originals, after)

    def test_gemma_has_no_system_role_and_system_text_kept(self):
        for fam in ("gemma3", "gemma2"):
            cfg, t = self.run_family(fam, FakeGemma())
            self.assertIn(PT.SYSTEM, t)
            self.assertEqual(t.count("<start_of_turn>user\n"), 1)
            self.assertTrue(t.startswith("<bos><start_of_turn>user\n" + PT.SYSTEM))

    def test_gemma_template_would_fail_without_adapter(self):
        r = recs()[0]
        with self.assertRaises(ValueError):
            FakeGemma().apply_chat_template(PT.build_messages(r["context"], r["paras"]))

    def test_check_masking_accepts_good_and_rejects_bad(self):
        class Tok:
            def decode(self, ids):
                return "".join(ids)
        for fam, tok in (("gemma3", FakeGemma()),):           # chỉ họ không-native dùng check_masking của adapter
            cfg, t = self.run_family(fam, tok)
            part = t.split(cfg["response_part"])[1]
            good = [dict(input_ids=list(part), labels=list(part))]
            self.assertTrue(TU.check_masking(good, Tok(), 1))
            leak = list(t)                                      # cả prompt nằm trong vùng loss
            with self.assertRaises(AssertionError):
                TU.check_masking([dict(input_ids=leak, labels=leak)], Tok(), 1)
            cut = list(part.rstrip()[:-len(cfg["end"].strip())])  # thiếu token kết thúc
            with self.assertRaises(AssertionError):
                TU.check_masking([dict(input_ids=cut, labels=cut)], Tok(), 1)

    def test_fold_system_and_text_tokenizer(self):
        msgs = [{"role": "system", "content": "S"}, {"role": "user", "content": "U"}, {"role": "assistant", "content": "A"}]
        self.assertEqual(MA.fold_system(msgs), [{"role": "user", "content": "S\n\nU"}, {"role": "assistant", "content": "A"}])
        self.assertEqual(MA.fold_system([{"role": "user", "content": "U"}]), [{"role": "user", "content": "U"}])

        class Proc:
            chat_template = "T"
            tokenizer = type("I", (), {"chat_template": None})()
        self.assertEqual(MA.text_tokenizer(Proc()).chat_template, "T")
        plain = FakeQwen()
        self.assertIs(MA.text_tokenizer(plain), plain)

    def test_presets_are_consistent(self):
        for name, p in MA.PRESETS.items():
            self.assertIn(p["family"], MA.FAMILIES, name)
            self.assertIn(p["loader"], ("language", "model"), name)


class FakeInputs(dict):
    def to(self, device):
        return self


class FakeTokForGen(FakeQwen):
    VOCAB = {"a": 0, "khắt": 1, "刻": 2, "诅咒": 3, "，": 4, "好": 5, "ắ": 6, "Ġthầy": 7, "▁": 8, "한": 9, "ぁ": 10}

    def get_vocab(self):
        return dict(self.VOCAB)

    def convert_tokens_to_string(self, toks):
        if toks == ["BAD"]:
            raise ValueError("token đặc biệt")
        return "".join(toks)

    def __call__(self, text, return_tensors=None, add_special_tokens=False):
        class T(list):
            shape = (1, len(text.split()))
        return FakeInputs(input_ids=T(text.split()))

    def decode(self, ids, skip_special_tokens=True):
        return "".join(ids)


class FakeGenConfig:
    max_length = 40960


class FakeModel:
    device = "cpu"

    def __init__(self, reply, fail=False):
        self.reply, self.kw, self.fail = reply, None, fail
        self.generation_config = FakeGenConfig()
        self.seen_max_length = "chưa gọi"

    def generate(self, **kw):
        self.kw = kw
        self.seen_max_length = getattr(getattr(self, "generation_config", None), "max_length", "không có")
        if self.fail:
            raise RuntimeError("lỗi giả")
        return [[0] * kw["input_ids"].shape[1] + [self.reply]]


class Evaluate(unittest.TestCase):
    def setUp(self):
        self._saved = (PT.build_prompt_text, PT.build_train_text, TU.THINK_EMPTY, TU.check_masking)
        MA.install(PT, TU, "qwen3")

    def tearDown(self):
        PT.build_prompt_text, PT.build_train_text, TU.THINK_EMPTY, TU.check_masking = self._saved

    def run_eval(self, **kw):
        r = recs()[0]
        reply = PT.render_target(r["paras"], r["target"])          # model giả trả đúng đáp án gold
        m = FakeModel(reply)
        summ, res = MA.evaluate(m, FakeTokForGen(), [r], TU, PT, n=1, **kw)
        return m.kw, summ

    def test_defaults_match_old_settings(self):
        kw, summ = self.run_eval()
        self.assertTrue(kw["do_sample"])
        self.assertEqual((kw["temperature"], kw["top_p"], kw["repetition_penalty"]), (0.3, 0.9, 1.05))
        self.assertNotIn("top_k", kw)
        self.assertNotIn("no_repeat_ngram_size", kw)
        self.assertEqual(summ["para_ok_rate"], 1.0)

    def test_max_length_unset_during_generate_and_restored_after(self):
        r = recs()[0]
        m = FakeModel(PT.render_target(r["paras"], r["target"]))
        MA.evaluate(m, FakeTokForGen(), [r], TU, PT, n=1)
        self.assertIsNone(m.seen_max_length)                       # lúc generate: không còn max_length mặc định
        self.assertEqual(m.generation_config.max_length, 40960)    # sau khi xong: đã khôi phục
        self.assertIn("max_new_tokens", m.kw)                      # max_new_tokens vẫn được truyền như cũ
        self.assertNotIn("max_length", m.kw)

    def test_max_length_restored_even_on_error(self):
        r = recs()[0]
        m = FakeModel("", fail=True)
        with self.assertRaises(RuntimeError):
            MA.evaluate(m, FakeTokForGen(), [r], TU, PT, n=1)
        self.assertEqual(m.generation_config.max_length, 40960)

    def test_model_without_generation_config_still_works(self):
        r = recs()[0]
        m = FakeModel(PT.render_target(r["paras"], r["target"]))
        del m.generation_config
        summ, _ = MA.evaluate(m, FakeTokForGen(), [r], TU, PT, n=1)
        self.assertEqual(summ["para_ok_rate"], 1.0)

    def test_cjk_token_ids_only_ban_real_cjk(self):
        MA._BAN_CACHE.clear()
        tok = FakeTokForGen()
        self.assertEqual(MA.cjk_token_ids(tok), [2, 3, 4, 5, 9, 10])      # chữ Hán, dấu câu toàn góc, Hàn, kana; không đụng tiếng Việt
        tok.VOCAB = dict(tok.VOCAB, BAD=11)
        MA._BAN_CACHE.clear()
        self.assertEqual(MA.cjk_token_ids(tok), [2, 3, 4, 5, 9, 10])      # token không giải mã được thì bỏ qua, không lỗi

    def test_ban_cjk_passes_suppress_tokens_only_when_requested(self):
        r = recs()[0]
        m = FakeModel(PT.render_target(r["paras"], r["target"]))
        MA._BAN_CACHE.clear()
        MA.evaluate(m, FakeTokForGen(), [r], TU, PT, n=1)
        self.assertNotIn("suppress_tokens", m.kw)
        MA.evaluate(m, FakeTokForGen(), [r], TU, PT, n=1, ban_cjk=True)
        self.assertEqual(m.kw["suppress_tokens"], [2, 3, 4, 5, 9, 10])

    def test_greedy_and_extra_options(self):
        kw, _ = self.run_eval(greedy=True, repetition_penalty=1.1, no_repeat_ngram_size=6)
        self.assertFalse(kw["do_sample"])
        self.assertNotIn("temperature", kw)
        self.assertEqual((kw["repetition_penalty"], kw["no_repeat_ngram_size"]), (1.1, 6))
        kw, _ = self.run_eval(top_k=64, temperature=0.7, top_p=0.95)
        self.assertEqual((kw["top_k"], kw["temperature"], kw["top_p"]), (64, 0.7, 0.95))


class FakeParam:
    def __init__(self, n, grad):
        self.n, self.requires_grad = n, grad

    def numel(self):
        return self.n

    def requires_grad_(self, flag=True):
        self.requires_grad = flag


class FakeNet:
    def __init__(self, params):
        self.params = params

    def named_parameters(self):
        return list(self.params.items())


class Trainable(unittest.TestCase):
    def test_counts(self):
        net = FakeNet({"w": FakeParam(100, False), "lora_A": FakeParam(10, True)})
        self.assertEqual(MA.count_trainable(net), (10, 110))

    def test_enables_lora_when_frozen(self):
        net = FakeNet({"w": FakeParam(100, False), "x.lora_A.default": FakeParam(8, False), "x.lora_B.default": FakeParam(8, False)})
        self.assertEqual(MA.ensure_lora_trainable(net), (16, 116))
        self.assertFalse(net.params["w"].requires_grad, "không được mở khóa trọng số gốc")

    def test_stays_zero_without_lora(self):
        net = FakeNet({"w": FakeParam(100, False)})
        self.assertEqual(MA.ensure_lora_trainable(net)[0], 0)


class GenWarning(unittest.TestCase):
    MSG = ("Both `max_new_tokens` (=661) and `max_length`(=40960) seem to have been set. `max_new_tokens` will take precedence. "
           "Please refer to the documentation for more information.")

    def run_logger(self, name):
        import io
        import logging
        MA.silence_generation_length_warning()
        MA.silence_generation_length_warning()                    # gọi lại không được thêm bộ lọc trùng
        lg = logging.getLogger(name)
        buf = io.StringIO()
        h = logging.StreamHandler(buf)
        lg.addHandler(h)
        lg.propagate = False
        lg.warning(self.MSG)
        lg.warning("Một cảnh báo khác về max_new_tokens nhưng không phải cảnh báo này")
        lg.warning("Setting `pad_token_id` to `eos_token_id` for open-end generation.")
        lg.removeHandler(h)
        return buf.getvalue()

    def test_only_the_length_warning_is_dropped(self):
        out = self.run_logger("transformers.generation.utils")
        self.assertNotIn("seem to have been set", out)
        self.assertIn("Một cảnh báo khác", out)
        self.assertIn("pad_token_id", out)

    def test_filter_added_once(self):
        import logging
        MA.silence_generation_length_warning()
        MA.silence_generation_length_warning()
        self.assertEqual(logging.getLogger("transformers").filters.count(MA._GEN_FILTER), 1)


class Ids:
    """input_ids giả nhớ lại các prompt để model giả biết đang dịch chunk nào."""
    def __init__(self, texts):
        self.texts = texts
        self.shape = (len(texts), max(len(x.split()) for x in texts))

    def __len__(self):
        return len(self.texts[0].split())


class FakeBatchTok(FakeTokForGen):
    padding_side = "right"
    pad_token = None
    eos_token = "<eos>"

    def __init__(self):
        self.calls = []

    def __call__(self, text, return_tensors=None, add_special_tokens=False, padding=False):
        texts = text if isinstance(text, list) else [text]
        self.calls.append((len(texts), self.padding_side, self.pad_token))
        return FakeInputs(input_ids=Ids(texts))


class FakeBatchModel:
    device = "cpu"

    def __init__(self, gold_by_prompt):
        self.gold, self.calls = gold_by_prompt, []

    def generate(self, **kw):
        ids = kw["input_ids"]
        self.calls.append((ids.shape[0], kw["max_new_tokens"], ids.texts))
        return [[0] * ids.shape[1] + [self.gold[t]] for t in ids.texts]


class BatchEval(unittest.TestCase):
    def setUp(self):
        self._saved = (PT.build_prompt_text, PT.build_train_text, TU.THINK_EMPTY, TU.check_masking)
        MA.install(PT, TU, "qwen3")
        self.recs = recs()[:5]
        tok = FakeBatchTok()
        self.gold = {PT.build_prompt_text(tok, r["context"], r["paras"], r["prev"], r["examples"]): PT.render_target(r["paras"], r["target"])
                     for r in self.recs}

    def tearDown(self):
        PT.build_prompt_text, PT.build_train_text, TU.THINK_EMPTY, TU.check_masking = self._saved

    def test_batched_results_keep_original_order_and_restore_tokenizer(self):
        tok, model = FakeBatchTok(), None
        model = FakeBatchModel(self.gold)
        summ, res = MA.evaluate(model, tok, self.recs, TU, PT, batch_size=3, progress_every=0)
        self.assertEqual([r["para_start"] for r in res], [r["para_start"] for r in self.recs])
        self.assertEqual(summ["para_ok_rate"], 1.0)                       # mỗi chunk nhận đúng bản dịch của chính nó
        self.assertEqual([c[0] for c in model.calls], [3, 2])             # 5 chunk, lô 3 -> 2 lần gọi generate
        batch_tok_calls = [c for c in tok.calls if c[0] > 1]
        self.assertTrue(all(side == "left" and pad == "<eos>" for _, side, pad in batch_tok_calls))
        self.assertEqual((tok.padding_side, tok.pad_token), ("right", None))   # đã khôi phục

    def test_new_chapters_use_fixed_limit_and_skip_gold_scoring(self):
        records = [dict(record, target=None) for record in self.recs]
        model = FakeBatchModel(self.gold)
        summary, rows = MA.evaluate(model, FakeBatchTok(), records, TU, PT, batch_size=4,
                                    reference_free=True, greedy=True)
        self.assertEqual([call[:2] for call in model.calls], [(4, 1024), (1, 1024)])
        self.assertEqual([row["para_start"] for row in rows], [r["para_start"] for r in records])
        self.assertEqual(summary["flagged_chunks"], 0)
        self.assertNotIn("mean_similarity_to_gold", summary)

    def test_batch_size_1_is_unchanged_one_call_per_chunk(self):
        model = FakeBatchModel(self.gold)
        MA.evaluate(model, FakeBatchTok(), self.recs, TU, PT, batch_size=1, progress_every=0)
        self.assertEqual([c[0] for c in model.calls], [1] * 5)

    def test_batch_max_new_tokens_follows_longest_gold_in_batch(self):
        tok = FakeBatchTok()
        model = FakeBatchModel(self.gold)
        MA.evaluate(model, tok, self.recs, TU, PT, batch_size=5, progress_every=0)
        golds = [len(tok("\n".join(r["target"]))["input_ids"]) for r in self.recs]
        self.assertEqual(model.calls[0][1], int(max(golds) * 1.5) + 64)

    def test_batches_are_grouped_by_source_length_by_default(self):
        tok = FakeBatchTok()
        model = FakeBatchModel(self.gold)
        MA.evaluate(model, tok, self.recs, TU, PT, batch_size=2, progress_every=0)
        src_len = {PT.build_prompt_text(tok, r["context"], r["paras"], r["prev"], r["examples"]): sum(len(p["text"]) for p in r["paras"])
                   for r in self.recs}
        seen = [src_len[t] for call in model.calls for t in call[2]]
        self.assertEqual(seen, sorted(seen))                              # nguồn ngắn đến dài

    def test_batch_sort_prompt_option(self):
        tok = FakeBatchTok()
        model = FakeBatchModel(self.gold)
        MA.evaluate(model, tok, self.recs, TU, PT, batch_size=2, progress_every=0, batch_sort="prompt")
        seen = [len(t) for call in model.calls for t in call[2]]
        self.assertEqual(seen, sorted(seen))

    def test_step_metrics_present(self):
        summ, _ = MA.evaluate(FakeBatchModel(self.gold), FakeBatchTok(), self.recs, TU, PT, batch_size=5, progress_every=0)
        tm = summ["timing"]
        self.assertGreater(tm["steps"], 0)
        self.assertGreater(tm["steps_per_s"], 0)
        self.assertGreater(tm["decode_efficiency"], 0)
        self.assertEqual(tm["batch_sort"], "source")
        summ1, _ = MA.evaluate(FakeBatchModel(self.gold), FakeBatchTok(), self.recs, TU, PT, batch_size=1, progress_every=0)
        self.assertIsNone(summ1["timing"]["batch_sort"])

    def test_timing_fields_and_progress_log(self):
        logs = []
        summ, res = MA.evaluate(FakeBatchModel(self.gold), FakeBatchTok(), self.recs, TU, PT, batch_size=2, progress_every=1, log=logs.append)
        self.assertTrue(all(r["tokens_out"] > 0 and r["seconds"] >= 0 and r["tokens_in"] > 0 for r in res))
        self.assertEqual((summ["timing"]["chunks"], summ["timing"]["batch_size"]), (5, 2))
        self.assertEqual(len(logs), 3)                                    # 3 lần generate, log mỗi lần
        self.assertIn("chunk", logs[0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
