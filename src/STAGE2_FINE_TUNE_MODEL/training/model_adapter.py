"""Lớp tương thích model cho bundle template v1 hoặc v2 (prompt_template.py + train_utils.py giữ NGUYÊN).

Template (v1 và v2) viết cứng kiểu Qwen: vai `system`, tham số enable_thinking, token kết thúc `<|im_end|>`.
Gemma khác ở cả ba điểm. Thay vì sửa bundle, gọi `install(PT, TU, "gemma3")` để thay các hàm đó
trong hai module đang dùng; nhờ vậy train_utils.build_texts / generate_eval chạy tiếp mà không đổi.
(Hướng lâu dài: đưa các khác biệt này vào template v3 độc lập model.)

Quy ước:  family = "qwen3" | "gemma4" | "gemma3" | "gemma2"
"""
import contextlib

FAMILIES = {
    "qwen3": dict(
        native=True,                              # prompt_template/train_utils đã viết sẵn cho Qwen: install() KHÔNG thay gì
        end="<|im_end|>",                         # v2 không thêm "\n" (tránh TRL thêm EOS thứ hai); v1 có thêm "\n"
        instruction_part="<|im_start|>user\n",
        response_part="<|im_start|>assistant\n",
        think_empty="<think>\n\n</think>\n\n",   # enable_thinking=False làm template tự thêm khối think rỗng
        fold_system=False,
        template_kwargs={"enable_thinking": False},
    ),
    "gemma3": dict(
        native=False,
        end="<end_of_turn>",                      # không thêm "\n", cùng nguyên tắc với template v2
        instruction_part="<start_of_turn>user\n",
        response_part="<start_of_turn>model\n",
        think_empty="",
        fold_system=True,                         # Gemma không có vai system: gộp vào lượt user đầu
        template_kwargs={},
    ),
    "gemma4": dict(
        native=False,
        end="<turn|>",
        instruction_part="<|turn>user\n",
        response_part="<|turn>model\n",
        think_empty="",
        fold_system=False,
        template_kwargs={"enable_thinking": False},
    ),
}
FAMILIES["gemma2"] = dict(FAMILIES["gemma3"])      # cùng định dạng lượt; Gemma 2 báo lỗi nếu có vai system

# tên model Unsloth 4-bit; KIỂM TRA lại trên Hugging Face trước khi chạy vì tên có thể đổi
PRESETS = {
    "qwen3-4b":   dict(family="qwen3",  loader="language", name="unsloth/Qwen3-4B-bnb-4bit"),
    "gemma-4-e4b": dict(family="gemma4", loader="model",   name="unsloth/gemma-4-E4B-it-unsloth-bnb-4bit"),
    "gemma-3-4b": dict(family="gemma3", loader="model",    name="unsloth/gemma-3-4b-it-unsloth-bnb-4bit"),
    "gemma-3-12b": dict(family="gemma3", loader="model",   name="unsloth/gemma-3-12b-it-unsloth-bnb-4bit"),
    "gemma-2-9b": dict(family="gemma2", loader="language", name="unsloth/gemma-2-9b-it-bnb-4bit"),
}


def text_tokenizer(tok):
    """Gemma qua Unsloth có thể trả về Processor (đa phương thức); phần chữ nằm ở .tokenizer."""
    inner = getattr(tok, "tokenizer", None)
    if inner is not None and getattr(inner, "chat_template", None) is None:
        inner.chat_template = getattr(tok, "chat_template", None)
    return inner if inner is not None else tok


def fold_system(msgs):
    """[system, user, (assistant)] -> [user(system + '\\n\\n' + user), (assistant)]."""
    if msgs and msgs[0]["role"] == "system":
        merged = dict(msgs[1], content=msgs[0]["content"] + "\n\n" + msgs[1]["content"])
        return [merged] + list(msgs[2:])
    return list(msgs)


def install(PT, TU, family):
    """Thay các hàm Qwen-cứng trong prompt_template (PT) và train_utils (TU) bằng bản theo `family`.
    Với họ native (Qwen) giữ nguyên hàm của bundle, nên luôn khớp đúng phiên bản template (v1 hoặc v2)."""
    cfg = FAMILIES[family]
    if cfg.get("native"):
        return cfg

    def build_prompt_text(tokenizer, ctx, paras, prev=None, examples=None):
        msgs = PT.build_messages(ctx, paras, prev, examples)
        if cfg["fold_system"]:
            msgs = fold_system(msgs)
        prompt = tokenizer.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True,
                                               **cfg["template_kwargs"])
        if family == "gemma4" and not prompt.endswith(cfg["response_part"]):
            raise ValueError("Chat template Gemma 4 E4B không kết thúc bằng lượt model tắt thinking")
        return prompt

    def build_train_text(tokenizer, ctx, paras, target, prev=None, examples=None):
        prompt = PT.build_prompt_text(tokenizer, ctx, paras, prev, examples)
        full = prompt + PT.render_target(paras, target) + cfg["end"]
        assert full.startswith(prompt)
        return full

    def check_masking(dataset, tokenizer, n=3):
        """Phần có loss phải là ĐÁP ÁN: bắt đầu [P1], không lẫn prompt, kết thúc bằng token kết thúc lượt."""
        end = cfg["end"].strip()
        previews = []
        for k in range(min(n, len(dataset))):
            got = TU.decode_trained_part(dataset[k], tokenizer)
            te = cfg["think_empty"]
            body = got[len(te):] if te and got.startswith(te) else got
            assert body.startswith("[P1]"), f"mẫu {k}: vùng loss không bắt đầu bằng [P1]: {got[:80]!r}"
            assert "<source>" not in got and "<pronouns>" not in got, f"mẫu {k}: prompt lọt vào vùng loss"
            assert got.rstrip().endswith(end), f"mẫu {k}: thiếu {end} ở cuối đáp án"
            previews.append(got[:160])
        return previews

    PT.build_prompt_text = build_prompt_text
    PT.build_train_text = build_train_text
    TU.THINK_EMPTY = cfg["think_empty"]
    TU.check_masking = check_masking
    return cfg


_BAN_RX = None
_BAN_CACHE = {}


def cjk_token_ids(tokenizer):
    """Danh sách id token mà khi giải mã chứa chữ Hán/Nhật/Hàn hoặc dấu câu toàn góc (，。), để cấm khi sinh bản dịch tiếng Việt.
    Chỉ nhận token giải mã trọn vẹn thành ký tự đó; mảnh byte dở dang không bị tính (tránh cấm nhầm dấu tiếng Việt). Có cache theo tokenizer."""
    global _BAN_RX
    import re
    if _BAN_RX is None:
        _BAN_RX = re.compile(r"[\u3000-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\uf900-\ufaff\uff00-\uffef]")
    key = id(tokenizer)
    if key not in _BAN_CACHE:
        ids = []
        for tok, i in tokenizer.get_vocab().items():
            try:
                text = tokenizer.convert_tokens_to_string([tok])
            except Exception:                      # noqa: BLE001 - token đặc biệt không giải mã được thì bỏ qua
                continue
            if _BAN_RX.search(text):
                ids.append(i)
        _BAN_CACHE[key] = sorted(ids)
    return _BAN_CACHE[key]


@contextlib.contextmanager
def _max_length_unset(model):
    """Tạm đặt generation_config.max_length = None khi dịch để không xung đột với max_new_tokens, rồi KHÔI PHỤC giá trị cũ
    (kể cả khi có lỗi), vì model.generation_config là đối tượng dùng chung với các đoạn mã khác trong cùng tiến trình."""
    gc = getattr(model, "generation_config", None)
    old = getattr(gc, "max_length", None)
    if gc is None or old is None:
        yield
        return
    gc.max_length = None
    try:
        yield
    finally:
        gc.max_length = old


@contextlib.contextmanager
def _left_padding(tok):
    """Dịch theo lô cần đệm bên TRÁI (model sinh tiếp từ cuối prompt); khôi phục cấu hình tokenizer sau khi xong."""
    old_side = getattr(tok, "padding_side", None)
    set_pad = getattr(tok, "pad_token", None) is None and getattr(tok, "eos_token", None) is not None
    tok.padding_side = "left"
    if set_pad:
        tok.pad_token = tok.eos_token
    try:
        yield
    finally:
        if old_side is not None:
            tok.padding_side = old_side
        if set_pad:
            tok.pad_token = None


def evaluate(model, tokenizer, recs, TU, PT, labeled_recs=None, n=None, temperature=0.3, top_p=0.9, top_k=None,
             repetition_penalty=1.05, no_repeat_ngram_size=0, greedy=False, seed=None, ban_cjk=False,
             batch_size=1, progress_every=10, log=print, batch_sort="source", reference_free=False):
    """Như train_utils.generate_eval nhưng chỉnh được top_k / no_repeat_ngram_size / greedy / seed để thử cấu hình sampling.
    Gọi SAU MA.install(PT, TU, family). Trả về (summary, results) giống generate_eval.

    batch_size > 1: dịch theo lô (gom prompt có độ dài gần nhau, đệm trái). Nhanh hơn nhiều vì dịch từng chunk một để GPU rảnh phần lớn
    thời gian; nhưng số học fp16 với đệm khác batch_size = 1 nên bản dịch có thể lệch đôi chút (sampling còn tiêu thụ số ngẫu nhiên khác
    đi): KHÔNG trộn các batch_size khác nhau trong cùng một phép so sánh ghép cặp. max_new_tokens của lô lấy theo chunk dài nhất.
    Mỗi kết quả có thêm `seconds` (giây chia đều trong lô), `tokens_in`, `tokens_out`; summary["timing"] tổng hợp tốc độ, kèm `steps_per_s`
    (số bước sinh mỗi giây; so giữa các batch_size để biết mỗi bước chậm đi bao nhiêu) và `decode_efficiency` (token thật / (bước × lô);
    thấp nghĩa là nhiều chỗ trống do các chuỗi trong lô dài ngắn khác nhau; xấp xỉ vì token đếm lại từ văn bản)."""
    import time
    try:
        import torch
        no_grad = torch.no_grad
        if seed is not None:
            torch.manual_seed(seed)
    except ImportError:                      # chỉ để test offline bằng model giả
        torch, no_grad = None, contextlib.nullcontext
    labeled_index = TU.index_labeled_paras(labeled_recs) if labeled_recs else None
    subset = recs if n is None else recs[:n]
    prompts = [PT.build_prompt_text(tokenizer, r["context"], r["paras"], r["prev"], r["examples"]) for r in subset]
    if not reference_free:
        gold_tokens = [len(tokenizer("\n".join(r["target"]), add_special_tokens=False)["input_ids"]) for r in subset]
    base_kw = dict(use_cache=True, repetition_penalty=repetition_penalty)
    if no_repeat_ngram_size:
        base_kw["no_repeat_ngram_size"] = no_repeat_ngram_size
    if ban_cjk:
        ids = cjk_token_ids(tokenizer)
        if ids:
            base_kw["suppress_tokens"] = ids         # transformers chặn các token này ở mọi bước sinh
    if greedy:
        base_kw["do_sample"] = False
    else:
        base_kw.update(do_sample=True, temperature=temperature, top_p=top_p)
        if top_k:
            base_kw["top_k"] = top_k
    order = list(range(len(subset)))
    if batch_size > 1:
        # "source": gom chunk có NGUỒN dài gần nhau, vì độ dài bản dịch tương quan với nguồn; cả lô phải chờ chuỗi dài nhất nên
        # gom theo độ dài đầu ra giảm lãng phí. "prompt": gom theo độ dài prompt (ít đệm hơn nhưng prompt chủ yếu là ngữ cảnh).
        key = (lambda i: sum(len(p["text"]) for p in subset[i]["paras"])) if batch_sort == "source" else (lambda i: len(prompts[i]))
        order.sort(key=key)
    results = [None] * len(subset)
    t_start, tok_total, done, calls, steps_total, slots = time.time(), 0, 0, 0, 0, 0
    with _max_length_unset(model):
        for b in range(0, len(order), batch_size):
            idxs = order[b:b + batch_size]
            # Chương 106–110 dùng cùng trần sinh với thử nghiệm hội thoại Stage 1.
            limit = 1024 if reference_free else int(max(gold_tokens[i] for i in idxs) * 1.5) + 64
            kw = dict(base_kw, max_new_tokens=limit)
            t0 = time.time()
            if len(idxs) == 1:
                inputs = tokenizer(prompts[idxs[0]], return_tensors="pt", add_special_tokens=False).to(model.device)
            else:
                with _left_padding(tokenizer):
                    inputs = tokenizer([prompts[i] for i in idxs], return_tensors="pt", padding=True,
                                       add_special_tokens=False).to(model.device)
            n_in = inputs["input_ids"].shape[1]
            with no_grad():
                out = model.generate(**inputs, **kw)
            sec = time.time() - t0
            try:
                steps = int(out.shape[1]) - n_in            # số bước sinh của cả lô = độ dài chuỗi dài nhất
            except AttributeError:                           # model giả khi test
                steps = max(len(row) for row in out) - n_in
            steps = max(steps, 1)
            steps_total += steps
            slots += steps * len(idxs)
            for j, i in enumerate(idxs):
                text = tokenizer.decode(out[j][n_in:], skip_special_tokens=True)
                if reference_free:
                    rec = subset[i]
                    _, flags = PT.parse_output(text, rec["paras"])
                    r = dict(chapter=rec["chapter"], para_start=rec["para_start"], flags=flags,
                             source=[p["text"] for p in rec["paras"]], output=text)
                else:
                    r = TU.score_output(subset[i], text, labeled_index=labeled_index)
                n_out = len(tokenizer(text, add_special_tokens=False)["input_ids"])
                r["seconds"], r["tokens_in"], r["tokens_out"] = round(sec / len(idxs), 2), n_in, n_out
                results[i] = r
                tok_total += n_out
            done += len(idxs)
            calls += 1
            if progress_every and calls % progress_every == 0:
                el = time.time() - t_start
                log(f"[eval] {done}/{len(subset)} chunk, {el:.0f}s ({el / done:.1f}s/chunk, khoảng {tok_total / max(el, 1e-9):.1f} token/s), "
                    f"còn khoảng {el / done * (len(subset) - done) / 60:.0f} phút")
    elapsed = time.time() - t_start
    if reference_free:
        summary = dict(n_samples=len(results), flagged_chunks=sum(bool(r["flags"]) for r in results))
    else:
        summary = TU.summarize(results)
    summary["timing"] = dict(chunks=len(subset), batch_size=batch_size, seconds=round(elapsed, 1),
                             sec_per_chunk=round(elapsed / max(len(subset), 1), 2),
                             tokens_out=tok_total, tok_per_s=round(tok_total / max(elapsed, 1e-9), 1),
                             steps=steps_total, steps_per_s=round(steps_total / max(elapsed, 1e-9), 2),
                             decode_efficiency=round(tok_total / max(slots, 1), 2), batch_sort=batch_sort if batch_size > 1 else None)
    return summary, results


def count_trainable(model):
    """(số tham số trainable, tổng số tham số)."""
    tr = tot = 0
    for _, p in model.named_parameters():
        n = p.numel()
        tot += n
        if p.requires_grad:
            tr += n
    return tr, tot


def ensure_lora_trainable(model):
    """Sau khi nạp adapter để train tiếp: nếu chưa có tham số nào trainable thì bật grad cho các tham số LoRA.
    Trả về (trainable, tổng). Nếu vẫn 0 thì gọi nơi dùng phải dừng, vì train sẽ không học gì."""
    tr, tot = count_trainable(model)
    if tr == 0:
        for name, p in model.named_parameters():
            if "lora_" in name:
                p.requires_grad_(True)
        tr, tot = count_trainable(model)
    return tr, tot


class _DropGenLengthWarning:
    """Lọc đúng một cảnh báo của transformers: 'Both `max_new_tokens` ... and `max_length` ... seem to have been set'.
    Cảnh báo vô hại (max_new_tokens được ưu tiên) nhưng lặp lại ở MỖI lần generate nên làm ngập log."""

    def filter(self, record):
        msg = record.getMessage()
        return not ("max_new_tokens" in msg and "max_length" in msg and "seem to have been set" in msg)


_GEN_FILTER = _DropGenLengthWarning()


def silence_generation_length_warning():
    """Gắn bộ lọc trên logger của transformers và trên handler của nó; các cảnh báo khác vẫn hiện. Gọi nhiều lần vẫn an toàn."""
    import logging
    targets = [logging.getLogger(n) for n in ("transformers", "transformers.generation", "transformers.generation.utils")]
    for lg in targets:
        if _GEN_FILTER not in lg.filters:
            lg.addFilter(_GEN_FILTER)
        for h in lg.handlers:
            if _GEN_FILTER not in h.filters:
                h.addFilter(_GEN_FILTER)
