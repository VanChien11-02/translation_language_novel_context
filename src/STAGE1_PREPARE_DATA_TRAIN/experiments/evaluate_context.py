"""Run beside records.json on a Kaggle GPU. Greedy decoding, one prompt per batch."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adapter", required=True, type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    settings = read(ROOT / "settings.json")
    if sha256((args.adapter / "adapter_model.safetensors").read_bytes()).hexdigest() != settings["adapter_sha256"]:
        raise ValueError("Adapter khác bản đã chọn.")
    from unsloth import FastModel
    import torch
    import model_adapter as ma
    import train_utils as tu
    import prompt_template as pt
    model, processor = FastModel.from_pretrained(model_name=str(args.adapter), max_seq_length=4096,
                                                 load_in_4bit=True, dtype=None)
    FastModel.for_inference(model)
    tok = ma.text_tokenizer(processor)
    ma.install(pt, tu, ma.PRESETS[settings["model"]]["family"])
    args.out.mkdir(parents=True, exist_ok=False)
    gold = tu.index_labeled_paras(read(ROOT / "labeled.json"))
    cache, scores = {}, {}
    with (args.out / "translations.jsonl").open("x", encoding="utf8") as stream:
        for row in read(ROOT / "records.json"):
            key = row["prompt"]
            rec = read(ROOT / "prompts" / f"{key}.json")
            if key not in cache:
                prompt = pt.build_prompt_text(tok, rec["context"], rec["paras"], rec["prev"], rec["examples"])
                batch = tok(prompt, return_tensors="pt", add_special_tokens=False).to(model.device)
                n = batch["input_ids"].shape[1]
                if sha256(prompt.encode()).hexdigest() != key or n != row["tokens"]:
                    raise ValueError("Prompt hoặc tokenizer khác lần đo.")
                with torch.no_grad():
                    output = model.generate(**batch, do_sample=False, repetition_penalty=1.05, max_new_tokens=1024)
                cache[key] = tok.decode(output[0][n:], skip_special_tokens=True)
            text = cache[key]
            item = dict(row, output=text, source=[p["text"] for p in rec["paras"]])
            if row["split"] == "val":
                score = tu.score_output(rec, text, labeled_index=gold)
                scores.setdefault(row["variant"], []).append(score)
                item.update(score=score)
            print(json.dumps(item, ensure_ascii=False), file=stream, flush=True)
    summary = {k: tu.summarize(v) for k, v in scores.items()}
    (args.out / "quality.json").write_text(json.dumps(summary, indent=2), encoding="utf8")


if __name__ == "__main__":
    main()
