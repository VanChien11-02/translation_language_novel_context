"""
Hàm hỗ trợ cho Notebook Train (và dùng lại ở Notebook Inference).
Đặt cùng thư mục với prompt_template.py và pronoun_qa.py trên Drive.
Phần không cần GPU/tokenizer thật đều test được ở máy local (xem selftest_sqlite.py).
"""
import datetime
import difflib
import hashlib
import json
import os
import re

import prompt_template as PT
import pronoun_qa as QA

THINK_EMPTY = "<think>\n\n</think>\n\n"


# ------------------------------------------------------------------ nạp dữ liệu
def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_jsonl(path):
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def _manifest_sha(man, filename, legacy_key):
    return man.get(legacy_key) or (man.get("sha256") or {}).get(filename)


def load_bundle(data_dir):
    """Đọc manifest + train/val; từ chối nếu template hoặc file không khớp manifest (upload lẫn lộn)."""
    mpath = os.path.join(data_dir, "manifest.json")
    if not os.path.exists(mpath):
        raise FileNotFoundError(f"Không thấy {mpath}. Upload nguyên thư mục drive_bundle lên Drive.")
    man = json.load(open(mpath, encoding="utf-8"))
    if man["template_version"] != PT.TEMPLATE_VERSION:
        raise ValueError(f"manifest template {man['template_version']} != prompt_template {PT.TEMPLATE_VERSION}: "
                         f"hai file prompt_template.py (Drive vs local) đang khác phiên bản")
    tpath = os.path.join(data_dir, "train.jsonl")
    train_sha = _manifest_sha(man, "train.jsonl", "train_sha256")
    if train_sha and sha256_file(tpath) != train_sha:
        raise ValueError("train.jsonl không khớp manifest.json (upload dở hoặc lẫn bản cũ). Upload lại cả thư mục.")
    train = load_jsonl(tpath)
    vpath = os.path.join(data_dir, "val.jsonl")
    val = load_jsonl(vpath) if os.path.exists(vpath) else []
    val_sha = _manifest_sha(man, "val.jsonl", "val_sha256")
    if val and val_sha and sha256_file(vpath) != val_sha:
        raise ValueError("val.jsonl không khớp manifest.json.")
    return man, train, val


def load_val_labeled(data_dir):
    """Nạp val_labeled.jsonl (chứa nhãn để chấm pron_violation_rate khi val.jsonl ở dạng không nhãn)."""
    path = os.path.join(data_dir, "val_labeled.jsonl")
    if not os.path.exists(path):
        return []
    mpath = os.path.join(data_dir, "manifest.json")
    if os.path.exists(mpath):
        man = json.load(open(mpath, encoding="utf-8"))
        want_sha = _manifest_sha(man, "val_labeled.jsonl", "val_labeled_sha256")
        if want_sha and sha256_file(path) != want_sha:
            raise ValueError("val_labeled.jsonl không khớp manifest.json.")
    return load_jsonl(path)


def validate_records(recs):
    """Trả về danh sách vấn đề (rỗng = ổn)."""
    problems = []
    for i, r in enumerate(recs):
        tag = f"#{i} ch.{r.get('chapter')} đoạn {r.get('para_start')}-{r.get('para_end')}"
        if r.get("template_version") != PT.TEMPLATE_VERSION:
            problems.append(f"{tag}: template_version {r.get('template_version')}")
        paras, tgt = r.get("paras") or [], r.get("target") or []
        if not paras or len(paras) != len(tgt):
            problems.append(f"{tag}: số đoạn nguồn {len(paras)} != số đoạn đích {len(tgt)}")
            continue
        if [p["id"] for p in paras] != [f"P{k}" for k in range(1, len(paras) + 1)]:
            problems.append(f"{tag}: id đoạn không phải P1..Pn")
        if any(not str(t).strip() for t in tgt):
            problems.append(f"{tag}: có đoạn đích rỗng")
        if any(str(t).startswith("(gộp") for t in tgt):
            problems.append(f"{tag}: có đoạn đích '(gộp ...)'")
    return problems


def build_texts(tokenizer, recs):
    """Chuỗi huấn luyện = đúng tiền tố lúc inference + đáp án + <|im_end|> (assert nằm trong build_train_text)."""
    return [PT.build_train_text(tokenizer, r["context"], r["paras"], r["target"], r["prev"], r["examples"])
            for r in recs]


def token_stats(tokenizer, texts, cap=4096):
    lens = sorted(len(tokenizer(t, add_special_tokens=False)["input_ids"]) for t in texts)
    if not lens:
        return {"n": 0}
    p95 = lens[min(len(lens) - 1, int(len(lens) * 0.95))]
    suggested = min(cap, max(1024, ((lens[-1] + 64 + 255) // 256) * 256))
    return {"n": len(lens), "min": lens[0], "mean": sum(lens) // len(lens), "p95": p95, "max": lens[-1],
            "suggested_max_seq_len": suggested}


# ------------------------------------------------------------------ kiểm tra mặt nạ loss
def decode_trained_part(example, tokenizer):
    ids = [i for i, l in zip(example["input_ids"], example["labels"]) if l != -100]
    return tokenizer.decode(ids)


def check_masking(dataset, tokenizer, n=3):
    """Sau train_on_responses_only: phần được tính loss phải là ĐÁP ÁN, không được lẫn prompt."""
    previews = []
    for k in range(min(n, len(dataset))):
        got = decode_trained_part(dataset[k], tokenizer)
        body = got[len(THINK_EMPTY):] if got.startswith(THINK_EMPTY) else got
        assert body.startswith("[P1]"), f"mẫu {k}: phần có loss không bắt đầu bằng [P1]: {got[:80]!r}"
        assert "<source>" not in got and "<pronouns>" not in got, f"mẫu {k}: prompt lọt vào vùng loss"
        assert got.rstrip().endswith("<|im_end|>"), f"mẫu {k}: thiếu <|im_end|> ở cuối đáp án"
        previews.append(got[:160])
    return previews


# ------------------------------------------------------------------ đánh giá bản dịch của model
def index_labeled_paras(labeled_recs):
    """Lập bảng (chapter, para) -> (para_dict, pronouns_list) từ val_labeled.jsonl (chịu được khác biên chunk)."""
    idx = {}
    for lr in labeled_recs or []:
        ch = lr.get("chapter")
        prons = (lr.get("context") or {}).get("pronouns") or []
        for lp in lr.get("paras") or []:
            if lp.get("para") is not None:
                idx[(ch, lp["para"])] = (lp, prons)
    return idx


def score_output(rec, out_text, labeled_index=None):
    got, flags = PT.parse_output(out_text, rec["paras"])
    sims, pron_checked, pron_bad = [], 0, []
    pron_review, reference_pron_review = [], []
    ch = rec.get("chapter")
    for p, gold in zip(rec["paras"], rec["target"]):
        txt = got.get(p["id"])
        if txt is None:
            continue
        sims.append(difflib.SequenceMatcher(None, txt, gold).ratio())

        lp, prons = p, (rec.get("context") or {}).get("pronouns") or []
        if (lp.get("mode") in (None, "", "-") or lp.get("speaker") in (None, "", "-")) and labeled_index:
            ref = labeled_index.get((ch, lp.get("para")))
            if ref:
                lp, prons = ref

        if lp.get("mode") in ("speech", "thought") and lp.get("speaker") not in (None, "", "-"):
            line = QA.find_rule_line(prons, lp["speaker"], lp.get("listener"), lp["mode"], lp.get("state"))
            if line:
                pron_checked += 1
                args = (line.get("self"), line.get("address"), line.get("refer"))
                checks = dict(source=p.get("text"), mode=lp["mode"], alternatives=lp.get("qa_pairs", ()))
                review = QA.review_pronouns(txt, *args, **checks)
                reference = QA.review_pronouns(gold, *args, **checks)
                ident = {"id": p["id"], "para": lp.get("para"), "speaker": lp["speaker"]}
                if review["violations"]:
                    pron_bad.append(dict(ident, tokens=review["violations"], text=txt[:120]))
                if review["role_suspicions"]:
                    pron_review.append(dict(ident, cues=review["role_suspicions"], text=txt[:120]))
                if reference["violations"] or reference["role_suspicions"]:
                    reference_pron_review.append(dict(ident, tokens=reference["violations"],
                                                      cues=reference["role_suspicions"], text=gold[:120]))
    return {"chapter": rec["chapter"], "para_start": rec["para_start"], "flags": flags,
            "para_ok": "para_mismatch" not in flags and "empty_para" not in flags,
            "mean_sim": (sum(sims) / len(sims)) if sims else 0.0, "pron_checked": pron_checked,
            "pron_bad": pron_bad, "pron_review": pron_review, "reference_pron_review": reference_pron_review,
            "output": out_text}


def summarize(results):
    n = len(results)
    checked = sum(r["pron_checked"] for r in results)
    bad = sum(len(r["pron_bad"]) for r in results)
    return {"n_samples": n,
            "para_ok_rate": round(sum(r["para_ok"] for r in results) / n, 4) if n else None,
            "think_tag": sum("think_tag" in r["flags"] for r in results),
            "mean_similarity_to_gold": round(sum(r["mean_sim"] for r in results) / n, 4) if n else None,
            "pronoun_checked": checked, "pronoun_violations": bad,
            "pronoun_role_suspicions": sum(len(r.get("pron_review", [])) for r in results),
            "pronoun_reference_warnings": sum(len(r.get("reference_pron_review", [])) for r in results),
            "pronoun_violation_rate": round(bad / checked, 4) if checked else None}


def generate_eval(model, tokenizer, recs, n=None, temperature=0.3, top_p=0.9, repetition_penalty=1.05,
                  labeled_recs=None):
    """Dịch thử n mẫu val bằng đúng prompt inference (n=None: toàn bộ); dùng labeled_recs để chấm xưng hô."""
    import torch
    labeled_index = index_labeled_paras(labeled_recs) if labeled_recs else None
    subset = recs if n is None else recs[:n]
    results = []
    for r in subset:
        prompt = PT.build_prompt_text(tokenizer, r["context"], r["paras"], r["prev"], r["examples"])
        inputs = tokenizer(prompt, return_tensors="pt", add_special_tokens=False).to(model.device)
        n_in = inputs["input_ids"].shape[1]
        gold_tokens = len(tokenizer("\n".join(r["target"]), add_special_tokens=False)["input_ids"])
        with torch.no_grad():
            out = model.generate(**inputs, max_new_tokens=int(gold_tokens * 1.5) + 64, do_sample=True,
                                 temperature=temperature, top_p=top_p, repetition_penalty=repetition_penalty,
                                 use_cache=True)
        text = tokenizer.decode(out[0][n_in:], skip_special_tokens=True)
        results.append(score_output(r, text, labeled_index=labeled_index))
    return summarize(results), results


# ------------------------------------------------------------------ ghi kết quả
def lib_versions():
    from importlib import metadata
    out = {}
    for p in ("torch", "transformers", "trl", "peft", "unsloth", "datasets", "bitsandbytes"):
        try:
            out[p] = metadata.version(p)
        except Exception:
            out[p] = None
    return out


def write_json(path, obj):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1, default=str)


def utcnow():
    return datetime.datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
