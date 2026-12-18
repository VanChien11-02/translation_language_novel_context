"""Build a read-only, source-only speaker/listener experiment. Never publish a training bundle."""
import argparse
import json
import random
import sys
import zipfile
from collections import Counter
from contextlib import closing
from hashlib import sha256
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from experiments.compare_context import E, MODEL, U, add_sources, ingest, stage1
from experiments.compare_pronouns import encode, load_qa_pairs
import dialogue_qa

CONFIG = U.PronounConfig(max_lines=32, recent_paragraphs=36, reorder_only_when_truncated=True)


def explicit_hints(paragraphs, names):
    """Read only the EN chapter and positions. Never select by agreement with labels or VI."""
    guesses = dialogue_qa.infer_turns([p["source"] for p in paragraphs], names)
    hints = {}
    for p, h in zip(paragraphs, guesses):
        if not h or h.get("ambiguous"):
            continue
        if any(c in h["evidence"] for c in ("đáp câu hỏi gọi tên", "cùng người nói hai phía")):
            continue
        if h["speaker"] or h["listener"]:
            hints[p["para"]] = h
    return hints


def with_hints(paras, hints):
    """Use v2's existing role slot. '?' makes a listener-only cue visible to the renderer."""
    out, applied = [], []
    for p in paras:
        if p.get("speaker") or p.get("listener") or p.get("state"):
            raise ValueError("Baseline unexpectedly contains labels")
        h = hints.get(p["para"]) if p["mode"] == "speech" else None
        if h:
            applied.append(dict(para=p["para"], **h))
            p = dict(p, speaker=h["speaker"] or "?", listener=h["listener"] or None)
        out.append(p)
    return out, applied


def build(world, splits, tokenizer, template, qa_pairs):
    data, rows, labels = {}, [], []
    names = U.known_person_names(world)
    for split, chapters in splits.items():
        segments = [(ch, world["paras"][ch]) for ch in sorted(chapters)]
        hints = {ch: explicit_hints(ps, names) for ch, ps in segments}
        rng = random.Random(E.SEED)
        if split == "val":
            for style, gran, chunk in E.plan_entries(segments, ("labeled",), (0,), rng, False):
                if E.usable(chunk, style):
                    continue
                rec = E.make_record(world, chunk, style, gran, "val_labeled", rng, 0, 0, "chapter")[0]
                for p in rec["paras"]:
                    k = rec["chapter"], p["para"], p["speaker"], p["listener"] or "", p["mode"]
                    if k in qa_pairs:
                        p["qa_pairs"] = qa_pairs[k]
                labels.append({k: rec[k] for k in ("chapter", "paras", "context")})
        for style, gran, chunk in E.plan_entries(segments, ("unlabeled",), (0,), rng, False):
            if split == "val" and E.usable(chunk, style):
                continue
            ch = chunk[0]["chapter"]
            baseline = E.make_record(world, chunk, style, gran, split, rng, int(split == "val"),
                                     1, "chapter", CONFIG)[0]
            ref = {k: baseline[k] for k in ("chapter", "para_start", "para_end", "context", "paras",
                                            "prev", "examples", "style")}
            ref["target"] = baseline["target"] if split == "val" else None
            proposed, applied = with_hints(ref["paras"], hints[ch])
            keys = []
            for variant, paras in (("A", ref["paras"]), ("B", proposed)):
                rec = dict(ref, paras=paras)
                text = template.build_prompt_text(tokenizer, rec["context"], paras, rec["prev"], rec["examples"])
                key = sha256(text.encode()).hexdigest()
                keys.append(key)
                tokens = len(tokenizer(text, add_special_tokens=False)["input_ids"])
                if tokens > 3072 or len(rec["context"]["pronouns"]) > 32:
                    raise ValueError((ch, rec["para_start"], tokens))
                path = f"prompts/{key}.json"
                payload = encode(rec)
                if data.setdefault(path, payload) != payload:
                    raise ValueError("Duplicate prompt with different metadata")
                rows.append(dict(split=split, variant=variant, ch=ch, start=rec["para_start"],
                                 prompt=key, tokens=tokens, hints=applied))
            if bool(applied) != (keys[0] != keys[1]):
                raise ValueError("Hint was not rendered")
    data["records.json"] = encode(rows)
    data["labeled.json"] = encode(labels)
    return data, rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("tokenizer", "adapter", "qa-pairs", "en", "vi", "output"):
        parser.add_argument("--" + arg, type=Path, required=True)
    args = parser.parse_args()
    from transformers import AutoTokenizer
    tok = AutoTokenizer.from_pretrained(str(args.tokenizer), local_files_only=True, extra_special_tokens={})
    tok, template, _ = E.model_template(tok, MODEL)
    with closing(stage1.connect()) as conn:
        cur = conn.cursor()
        world = E.load_world(cur, E.get_book_id(cur, E.BOOK_KEY))
    src, _ = ingest.load_chapters(args.en, args.vi)
    add_sources(world, src)
    world["_presence_cache"] = {}
    splits = {"val": {10, 32, 48, 58, 85}, "new": set(src), "case": {*range(1, 10), 28, 29}}
    if len(set.union(*splits.values())) != sum(map(len, splits.values())):
        raise ValueError("Duplicate chapter across splits")
    data, rows = build(world, splits, tok, template, load_qa_pairs(args.qa_pairs))
    counts = Counter(r["split"] for r in rows if r["variant"] == "A")
    changed = Counter(r["split"] for r in rows if r["variant"] == "A" and r["hints"])
    if changed.keys() != splits.keys():
        raise ValueError(changed)
    shared = stage1.ROOT / "src/shared"
    model_adapter = stage1.ROOT / "src/STAGE2_FINE_TUNE_MODEL/training/model_adapter.py"
    for name in ("train_utils", "model_adapter", "pronoun_qa", "para_mode"):
        file = model_adapter if name == "model_adapter" else shared / f"{name}.py"
        data[f"{name}.py"] = file.read_bytes()
    data["prompt_template.py"] = Path(E.PT.__file__).read_bytes()
    data["dialogue_qa.py"] = Path(dialogue_qa.__file__).read_bytes()
    settings = dict(model=MODEL, variants=["A", "B"], counts=counts, changed=changed,
                    policy=U.config_to_dict(CONFIG), experiment="dialogue-ab-v1",
                    adapter_sha256=sha256((args.adapter / "adapter_model.safetensors").read_bytes()).hexdigest())
    data["settings.json"] = encode(settings)
    digest = sha256(encode({k: sha256(v).hexdigest() for k, v in data.items()})).hexdigest()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(args.output, "x", zipfile.ZIP_DEFLATED) as archive:
        for name, blob in data.items():
            archive.writestr(name, blob)
    print("PACK_HASH", digest, counts, changed)


if __name__ == "__main__":
    main()
