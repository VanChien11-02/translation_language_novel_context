"""Build paired Gemma prompts from the live SQL baseline and a separate candidate CSV."""
import argparse
import copy
import json
import random
import sys
import zipfile
from collections import Counter, defaultdict
from contextlib import closing
from hashlib import sha256
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from experiments.compare_context import E, MODEL, U, add_sources, ingest, stage1
from steps import step4_seed_lookup as seed, step5_pronoun_rules as rules
from steps.step6c_qa_pronouns import load_qa_pairs


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def candidate_world(world, path):
    rows = [r for r in seed.read_csv(path) if r["confirmed"].upper() == "Y"]
    ids = {name: c["id"] for name, c in world["by_name"].items()}
    errors = rules.check_overlap(rows) + rules.check_names(rows, ids)
    if errors:
        raise ValueError(errors)
    trial = dict(world, rules=copy.deepcopy(world["rules"]))
    existing = {(speaker, r["listener"], mode, r["state"], r["start"]): r
                for (speaker, mode), values in trial["rules"].items() for r in values}
    next_id = max(r["id"] for r in existing.values()) + 1
    seen = set()
    for row in rows:
        speaker = ids[row["speaker"]]
        listener = ids.get(row["listener"])
        mode, state = row["mode"], row["state"] or "*"
        start = rules.pos(row["start_chapter"] or 0, row["start_para"] or 0)
        key = speaker, listener, mode, state, start
        seen.add(key)
        rule = existing.get(key)
        if rule is None:
            rule = dict(id=next_id, start=start, listener=listener, state=state,
                        priority=0 if state == "*" else 10)
            next_id += 1
            trial["rules"].setdefault((speaker, mode), []).append(rule)
        rule.update({field: row[field] or None for field in ("self", "address", "refer")})
        rule["end"] = rules.pos(row["end_chapter"], row["end_para"] or 0) if row["end_chapter"] else None
    missing = [key for key in existing.keys() - seen if world["chars"][key[0]]["name"] != "Prefect Team Head"]
    if missing:
        raise ValueError(f"Candidate missing SQL keys: {missing}")
    return trial


def build_pack(world, trial, splits, tokenizer, template, config, qa_pairs):
    rng = random.Random(E.SEED)
    data, rows, labels = {}, [], []
    for split, chapters in splits.items():
        segments = [(ch, world["paras"][ch]) for ch in sorted(chapters)]
        validation = split == "val"
        if validation:
            # Both arms are scored against the same preferred pairs and approved QA exceptions.
            for style, gran, chunk in E.plan_entries(segments, ("labeled",), (0,), rng, False):
                if E.usable(chunk, style):
                    continue
                rec = E.make_record(trial, chunk, style, gran, "val_labeled", random.Random(E.SEED),
                                    1, 1, "chapter")[0]
                for p in rec["paras"]:
                    key = rec["chapter"], p["para"], p["speaker"], p["listener"] or "", p["mode"]
                    if key in qa_pairs:
                        p["qa_pairs"] = qa_pairs[key]
                labels.append(rec)
        for style, _, chunk in E.plan_entries(segments, ("unlabeled",), (0,), rng, False):
            if validation and E.usable(chunk, style):
                continue
            ch = chunk[0]["chapter"]
            scope = E.chapter_scope_text(world, chunk, "chapter")
            _, _, extra = E.render_full(world, chunk, False, False, scope, validation, True)
            prev, examples = extra["prev"], E.as_examples(extra["examples"])
            paras = U.para_records_unlabeled(chunk, world)
            targets = [p["target"] for p in chunk] if validation else None
            pair = []
            for variant, source in (("A", world), ("B", trial)):
                ctx, cut = U.build_context_unlabeled(source, chunk, scope, config)
                prompt = template.build_prompt_text(tokenizer, ctx, paras, prev, examples)
                key = sha256(prompt.encode()).hexdigest()
                tokens = len(tokenizer(prompt, add_special_tokens=False)["input_ids"])
                if tokens > 3072 or len(ctx["pronouns"]) > 32:
                    raise ValueError((ch, chunk[0]["para"], tokens))
                rec = dict(chapter=ch, para_start=chunk[0]["para"], para_end=chunk[-1]["para"] + 1,
                           context=ctx, paras=paras, prev=prev, examples=examples, target=targets, style=style)
                pair.append((dict(split=split, variant=variant, ch=ch, start=rec["para_start"],
                                  prompt=key, tokens=tokens, cut=cut), rec))
            # Spend GPU time only on changed prompts. Keep full val and new-chapter denominators.
            if split == "case" and pair[0][0]["prompt"] == pair[1][0]["prompt"]:
                continue
            for row, rec in pair:
                data[f"prompts/{row['prompt']}.json"] = encode(rec)
                rows.append(row)
    data["records.json"] = encode(rows)
    data["labeled.json"] = encode(labels)
    return data, rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("tokenizer", "adapter", "candidate", "qa-pairs", "en", "vi", "output"):
        parser.add_argument("--" + flag, type=Path, required=True)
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
    trial = candidate_world(world, args.candidate)
    config = U.PronounConfig(max_lines=32, recent_paragraphs=36, reorder_only_when_truncated=True)
    splits = {"val": {10, 32, 48, 58, 85}, "new": set(src), "case": {4, 5, 6, 7, 8, 9, 28, 29}}
    data, rows = build_pack(world, trial, splits, tok, template, config, load_qa_pairs(args.qa_pairs))
    counts = Counter(r["split"] for r in rows if r["variant"] == "A")
    if counts.keys() != splits.keys():
        raise ValueError(counts)
    settings = dict(model=MODEL, variants=["A", "B"], counts=counts, policy=U.config_to_dict(config),
                    candidate_sha256=sha256(args.candidate.read_bytes()).hexdigest(),
                    adapter_sha256=sha256((args.adapter / "adapter_model.safetensors").read_bytes()).hexdigest())
    data["settings.json"] = encode(settings)
    shared = stage1.ROOT / "src/shared"
    model_adapter = stage1.ROOT / "src/STAGE2_FINE_TUNE_MODEL/training/model_adapter.py"
    for name in ("train_utils", "model_adapter", "prompt_template", "pronoun_qa", "para_mode"):
        file = Path(E.PT.__file__) if name == "prompt_template" else (model_adapter if name == "model_adapter" else shared / f"{name}.py")
        data[f"{name}.py"] = file.read_bytes()
    digest = sha256(encode({k: sha256(v).hexdigest() for k, v in data.items()})).hexdigest()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(args.output, "x", zipfile.ZIP_DEFLATED) as archive:
        for name, blob in data.items():
            archive.writestr(name, blob)
    print("PACK_HASH", digest, counts)


if __name__ == "__main__":
    main()
