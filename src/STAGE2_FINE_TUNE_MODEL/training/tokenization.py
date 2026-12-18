"""Count tokens once for statistics and filtering before SFT."""


def token_lengths(tokenizer, texts, batch_size=64):
    lengths = []
    for start in range(0, len(texts), batch_size):
        encoded = tokenizer(texts[start:start + batch_size], add_special_tokens=False)
        lengths.extend(map(len, encoded["input_ids"]))
    if len(lengths) != len(texts):
        raise ValueError("Tokenizer trả về sai số mẫu.")
    return lengths


def length_stats(lengths, cap):
    ordered = sorted(lengths)
    if not ordered:
        return {"n": 0}
    n = len(ordered)
    return {
        "n": n,
        "min": ordered[0],
        "mean": sum(ordered) // n,
        "p95": ordered[min(n - 1, int(n * 0.95))],
        "max": ordered[-1],
        "suggested_max_seq_len": min(cap, max(1024, ((ordered[-1] + 64 + 255) // 256) * 256)),
    }
