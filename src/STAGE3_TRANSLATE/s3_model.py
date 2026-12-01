"""s3_model.py - phần chạy trên GPU của Stage 3: nạp adapter, dựng hàm generate cho s3_engine.

CHƯA được chạy trên GPU thật trong môi trường soạn thảo. Phần thuần Python (TokenBudget, measure_ratio) đã test; các hàm
load_model / make_generate bám sát cách compare_models.py nạp adapter và gọi model.generate, nhưng chạy thử trên Colab trước khi tin.
Trên Colab cần chép cả src/shared (prompt_template, train_utils, model_adapter, pronoun_qa, translation_qa, quality_checks,
para_mode) và các file s3_*.py vào CÙNG một thư mục (hoặc giữ cây thư mục src/).
"""
import hashlib
import math
import os

import s3_common as C
from s3_engine import tail_repeats

DEFAULT_RATIO = 3.0             # tỉ lệ token đầu ra/nguồn dùng khi chưa đo được; rộng để không cắt cụt, chạy measure_ratio để chặt hơn


class TokenBudget:
    """Trần max_new_tokens theo độ dài nguồn: ceil(ratio × token nguồn) + margin, kẹp trong [floor, cap]."""

    def __init__(self, ratio=DEFAULT_RATIO, margin=64, floor=128, cap=2048):
        self.ratio, self.margin, self.floor, self.cap = ratio, margin, floor, cap

    def max_new_tokens(self, src_tokens):
        return int(min(self.cap, max(self.floor, math.ceil(src_tokens * self.ratio) + self.margin)))


def _percentile(sorted_vals, q):
    if not sorted_vals:
        return None
    k = min(len(sorted_vals) - 1, max(0, math.ceil(q / 100 * len(sorted_vals)) - 1))
    return sorted_vals[k]


def measure_ratio(records, count_tokens, render_target, q=99, only_style=None):
    """Đo tỉ lệ token (đáp án có nhãn [P#]) / (token văn bản nguồn các đoạn) trên bản ghi TRAIN, để đặt trần sinh.
    records: các dòng train.jsonl; count_tokens: str -> số token (theo tokenizer của MODEL ĐANG DÙNG, vì Qwen và Gemma khác nhau);
    render_target: PT.render_target. Trả về dict {ratio (phân vị q), p50, max, n}."""
    ratios = []
    for r in records:
        if only_style and r.get("style") != only_style:
            continue
        src = count_tokens("\n".join(p["text"] for p in r["paras"]))
        tgt = count_tokens(render_target(r["paras"], r["target"]))
        if src > 0:
            ratios.append(tgt / src)
    ratios.sort()
    return {"ratio": round(_percentile(ratios, q), 3) if ratios else None, "p50": round(_percentile(ratios, 50), 3) if ratios else None,
            "max": round(ratios[-1], 3) if ratios else None, "n": len(ratios), "q": q}


def hw_info():
    try:
        import torch
        return {"gpu": torch.cuda.get_device_name(0) if torch.cuda.is_available() else None, "torch": torch.__version__}
    except Exception:                                                    # noqa: BLE001
        return {"gpu": None}


def load_model(preset_name, adapter_dir, max_seq=4096):
    """Nạp model gốc 4-bit + adapter, đặt chế độ inference, cài các hàm theo họ model. Trả về (model, tokenizer_chữ, info).
    unsloth phải được import TRƯỚC transformers (như compare_models.py)."""
    from unsloth import FastLanguageModel, FastModel                      # noqa: E402
    import model_adapter as MA
    import prompt_template as PT
    import train_utils as TU

    preset = MA.PRESETS[preset_name]
    assert os.path.isdir(adapter_dir), f"không thấy adapter ở {adapter_dir}"
    Loader = FastLanguageModel if preset["loader"] == "language" else FastModel
    model, tok = Loader.from_pretrained(model_name=adapter_dir, max_seq_length=max_seq, load_in_4bit=True, dtype=None)
    if preset["family"] == "gemma3":
        from unsloth.chat_templates import get_chat_template
        tok = get_chat_template(tok, chat_template="gemma-3")
    ttok = MA.text_tokenizer(tok)
    MA.install(PT, TU, preset["family"])
    Loader.for_inference(model)
    MA.silence_generation_length_warning()
    return model, ttok, {"preset": preset_name, "family": preset["family"], "base": preset["name"], "adapter_dir": adapter_dir}


def make_generate(model, tok, budget=None, stop_on_loop=True):
    """Trả về generate(rec, decode) -> (text, stats) cho s3_engine. Prompt dựng bằng PT.build_prompt_text (đã cài theo họ model)."""
    import torch
    import model_adapter as MA
    import prompt_template as PT
    from transformers import StoppingCriteria, StoppingCriteriaList

    budget = budget or TokenBudget()

    class LoopStop(StoppingCriteria):
        """Dừng sớm khi 'đuôi' các token mới sinh là một cụm lặp liên tiếp (xem s3_engine.tail_repeats)."""

        def __init__(self, n_in):
            self.n_in, self.hit = n_in, False

        def __call__(self, input_ids, scores, **kwargs):
            gen = input_ids[0, self.n_in:]
            if gen.shape[0] >= 24:
                self.hit = self.hit or tail_repeats(gen[-256:].tolist()) is not None
            return torch.tensor([self.hit], device=input_ids.device, dtype=torch.bool)

    def generate(rec, decode):
        prompt = PT.build_prompt_text(tok, rec["context"], rec["paras"], rec.get("prev"), rec.get("examples"))
        inputs = tok(prompt, return_tensors="pt", add_special_tokens=False).to(model.device)
        n_in = inputs["input_ids"].shape[1]
        src_tokens = len(tok("\n".join(p["text"] for p in rec["paras"]), add_special_tokens=False)["input_ids"])
        max_new = budget.max_new_tokens(src_tokens)
        kw = dict(max_new_tokens=max_new, use_cache=True, repetition_penalty=decode.repetition_penalty)
        if decode.ban_cjk:
            ids = MA.cjk_token_ids(tok)
            if ids:
                kw["suppress_tokens"] = ids
        if decode.greedy:
            kw["do_sample"] = False
        else:
            kw.update(do_sample=True, temperature=decode.temperature, top_p=decode.top_p)
            if decode.seed is not None:
                torch.manual_seed(decode.seed)
        stopper = LoopStop(n_in) if stop_on_loop else None
        if stopper:
            kw["stopping_criteria"] = StoppingCriteriaList([stopper])
        try:
            with MA._max_length_unset(model), torch.no_grad():
                out = model.generate(**inputs, **kw)
        except torch.cuda.OutOfMemoryError:
            torch.cuda.empty_cache()
            raise
        n_out = out.shape[1] - n_in
        text = tok.decode(out[0][n_in:], skip_special_tokens=True)
        stopped = "loop" if (stopper and stopper.hit) else ("max_tokens" if n_out >= max_new else "eos")
        return text, {"tokens_in": n_in, "tokens_out": n_out, "stopped": stopped, "max_new": max_new,
                      "prompt_sha": hashlib.sha256(prompt.encode("utf-8")).hexdigest()}

    return generate
