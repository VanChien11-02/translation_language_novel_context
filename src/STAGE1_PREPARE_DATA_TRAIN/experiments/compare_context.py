"""Read-only Gemma experiment. Exports local prompts, measurements and a GPU runner."""
import argparse
from collections import Counter
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import random
import shutil

import sys

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import stage1
import step10_unlabeled as U
import step10b_rule_coverage as coverage
import step12_export as E
import step13_ingest as ingest

MODEL = "gemma-4-e4b"
VARIANTS = {"chapter32": (0, 32, False), "near32": (36, 32, False),
            "near40": (36, 40, False), "near48": (36, 48, False),
            "alias32": (36, 32, True)}


def measurements(lines, cap, gold):
    positions = [(g["para"], coverage.locate(lines, g)["exact"]) for g in gold]
    return dict(candidates=len(lines), cut=max(0, len(lines) - cap),
                hit=[p for p, i in positions if i is not None and i < cap],
                lost=[p for p, i in positions if i is not None and i >= cap],
                absent=[p for p, i in positions if i is None])


def add_sources(world, src):
    for ch, data in src.items():
        if world["paras"].get(ch):
            raise ValueError(f"Chương mới {ch} đã có trong SQL.")
        world["paras"][ch] = [
            dict(chapter=ch, para=i, pos=ch * 100000 + i, source=text, brk=False,
                 mode=None, spk=None, lst=None, spk_id=None, lst_id=None, state=None,
                 conf=False, target=None, align=None, flags="")
            for i, (text, _) in enumerate(data["paras"], 1)]


def compare(world, chapters, split, tok, template, folder):
    rng = random.Random(E.SEED)
    segments = [(ch, world["paras"][ch]) for ch in sorted(chapters)]
    rows = []
    validation = split == "val"
    for style, gran, chunk in E.plan_entries(segments, ("unlabeled",), (0,), rng, False):
        if validation and E.usable(chunk, style):
            continue
        ch = chunk[0]["chapter"]
        scope = E.chapter_scope_text(world, chunk, "chapter")
        gold, missing, _ = coverage.gold_dialogue(world, chunk)
        _, _, extra = E.render_full(world, chunk, False, False, scope, validation, True)
        paras = U.para_records_unlabeled(chunk, world)
        prev, examples = extra["prev"], E.as_examples(extra["examples"])
        targets = [p["target"] for p in chunk] if validation else None
        by_policy = {}
        for variant, (recent, cap, aliases) in VARIANTS.items():
            if (recent, aliases) not in by_policy:
                cfg = U.PronounConfig(max_lines=10**6, recent_paragraphs=recent, confirmed_aliases=aliases)
                by_policy[recent, aliases] = U.build_context_unlabeled(world, chunk, scope, cfg)[0]
            full = by_policy[recent, aliases]
            lines = full["pronouns"]
            ctx = dict(full, pronouns=lines[:cap])
            prompt = template.build_prompt_text(tok, ctx, paras, prev, examples)
            prompt_id = sha256(prompt.encode()).hexdigest()
            ntok = len(tok(prompt, add_special_tokens=False)["input_ids"])
            train = None
            if validation:
                text = template.build_train_text(tok, ctx, paras, targets, prev, examples)
                train = len(tok(text, add_special_tokens=False)["input_ids"])
            else:
                # Proxy only. There are no verified speaker/listener labels here.
                near = [p["source"] for p in world["paras"][ch] if p["para"] < chunk[0]["para"]][-36:]
                local = set(U.present_characters(world, "\n".join(near + [p["source"] for p in chunk]), aliases))
                names = {world["chars"][cid]["name"] for cid in local}
            info = measurements(lines, cap, gold)
            if not validation:
                def local_pair(row):
                    return row["speaker"] in names and row["listener"] in names
                info.update(pairs=sum(map(local_pair, lines)), kept=sum(map(local_pair, lines[:cap])))
            rec = dict(chapter=ch, para_start=chunk[0]["para"], context=ctx, paras=paras, prev=prev,
                       examples=examples, target=targets, style=style, para_end=chunk[-1]["para"] + 1)
            path = folder / "prompts" / (prompt_id + ".json")
            if not path.exists():
                path.write_text(json.dumps(rec, ensure_ascii=False), encoding="utf8")
            rows.append(dict(split=split, variant=variant, ch=ch, start=chunk[0]["para"], prompt=prompt_id,
                             tokens=ntok, train=train, missing_rule=len(missing), **info))
    return rows


def summarize(rows):
    for split in ("val", "new"):
        baseline = {(r["ch"], r["start"]): r for r in rows if r["variant"] == "chapter32" and r["split"] == split}
        for variant in VARIANTS:
            group = [r for r in rows if r["variant"] == variant and r["split"] == split]
            totals = Counter()
            for r in group:
                base = baseline[r["ch"], r["start"]]
                totals.update(tokens=r["tokens"], over=int((r["train"] or r["tokens"]) > 3072),
                              over4096=int((r["train"] or r["tokens"]) > 4096),
                              changed=int(base["prompt"] != r["prompt"]), clipped=int(r["cut"] > 0),
                              gain=len(set(r["hit"]) - set(base["hit"])), loss=len(set(base["hit"]) - set(r["hit"])),
                              hit=len(r["hit"]), lost=len(r["lost"]), absent=len(r["absent"]),
                              pairs=r.get("pairs", 0), kept=r.get("kept", 0), missing_rule=r["missing_rule"])
            yield dict(split=split, variant=variant, chunks=len(group), **totals)


def write_report(folder, rows):
    """One offline comparison with aggregate and chapter-level measurements."""
    def fmt(n):
        return f"{n:,}".replace(",", ".")

    def table(data, split):
        val = split == "val"
        parts = [f"""<div><table><thead><tr><th>Phương án</th><th>Token đầu vào</th>
        <th>{'Đúng quy tắc' if val else 'Giữ cặp gần'}</th>
        <th>{'Thêm / mất' if val else 'Prompt đổi'}</th>
        <th>Vượt 3.072</th><th>Vượt 4.096</th></tr></thead><tbody>"""]
        for r in summarize(data):
            if r["split"] != split:
                continue
            n = r["hit"] if val else r["kept"]
            total = n + r["lost"] + r["absent"] if val else r["pairs"]
            change = f'+{r["gain"]} / −{r["loss"]}' if val else f'{r["changed"]}/{r["chunks"]}'
            name = {"chapter32": "Cả chương · 32", "alias32": "36 đoạn + bí danh · 32"}.get(
                r["variant"], "36 đoạn · " + r["variant"][-2:])
            parts.append(f"""<tr><td>{name}</td><td>{fmt(r['tokens'])}</td>
            <td>{n}/{total} <meter value="{n}" max="{max(total, 1)}"></meter></td>
            <td>{change}</td><td>{r['over']}</td><td>{r['over4096']}</td></tr>""")
        return "".join(parts) + "</tbody></table></div>"

    html = """<!DOCTYPE html><html lang="vi"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <title>Stage 1 · So sánh quy tắc xưng hô</title><style>
    *{box-sizing:border-box}body{background:#f3f6f5;color:#17313c;font:16px/1.55 system-ui;margin:0}
    main{max-width:1100px;padding:4vw 3vw;margin:auto}header{padding:26px;background:#143d43;
    color:white;border-radius:18px}h1{font-size:clamp(24px,4vw,38px);margin:.3em 0}
    small{font-weight:700;color:#8ae4ce;letter-spacing:.12em}section{margin:26px 0;background:white;
    border:1px solid #dce5e4;border-radius:16px;padding:2vw}h2{margin:.3em 0;font-size:22px}
    div{overflow:auto}table{width:100%;font-variant-numeric:tabular-nums;border-collapse:collapse;
    white-space:nowrap;font-size:15px}td,th{padding:12px;text-align:right;border-bottom:1px solid #dde6e5}
    th{color:#52636a;font-size:13px}td:first-child,th:first-child{text-align:left}
    tbody tr:nth-child(2){background:#d8f3eb;color:#10564d;font-weight:650}
    meter{width:74px;vertical-align:middle}details{padding:10px 0;border-bottom:1px solid #dce5e4}
    summary{cursor:pointer;color:#126459;font-weight:600}p{max-width:85ch}footer{font-size:14px}
    </style><main><header><small>STAGE 1 &nbsp; / &nbsp; GEMMA-4-E4B</small>
    <h1>Chọn quy tắc xưng hô cho từng chunk</h1>
    Ưu tiên chunk và 36 đoạn trước, sau đó lấy thêm từ cả chương nếu còn chỗ.
    Dòng xanh là phương án thử đầu tiên. Chưa chấm chất lượng bản dịch mới.</header>"""
    for split in ("val", "new"):
        val = split == "val"
        subset = [r for r in rows if r["split"] == split]
        chapters = sorted({r["ch"] for r in subset})
        count = sum(r["variant"] == "chapter32" for r in subset)
        label = "Val có nhãn" if val else "Chương mới"
        note = ("Đếm câu thoại và suy nghĩ có quy tắc khớp nhãn. Thêm và mất so với cách hiện tại. "
                "Hai cột giới hạn tính cả bản dịch tham chiếu." if val else
                "Đếm dòng quy tắc có cả hai nhân vật được nhận diện trong chunk hoặc 36 đoạn trước. "
                "Bí danh có thể làm tăng mẫu số. Chưa có nhãn để xác nhận câu nào dùng đúng. "
                "Hai cột giới hạn chỉ tính prompt.")
        html += f"<section><h2>{label} · {count} chunk</h2><p>{note}</p>" + table(subset, split)
        for ch in chapters:
            group = [r for r in subset if r["ch"] == ch]
            html += f"<details><summary>Chương {ch}</summary>" + table(group, split)
            if val:
                base = {r["start"]: r for r in group if r["variant"] == "chapter32"}
                lost = sorted(p for r in group if r["variant"] == "near32"
                              for p in set(base[r["start"]]["hit"]) - set(r["hit"]))
                if lost:
                    html += "<p>36 đoạn · 32 mất quy tắc ở đoạn " + ", ".join(map(str, lost)) + ".</p>"
            html += "</details>"
        html += "</section>"
    html += """<footer>Token được tính trên prompt hoàn chỉnh bằng chat template Gemma. 3.072 là cấu hình Stage 1,
    4.096 là độ dài tối đa khi huấn luyện adapter này. Các con số chưa bao gồm thời gian chạy GPU hay chi phí tiền.
    Mở từng chương để kiểm tra.</footer></main></html>"""
    (folder / "comparison.html").write_text(html, encoding="utf8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("tokenizer", "adapter", "en", "vi"):
        parser.add_argument("--" + key, type=Path, required=True)
    parser.add_argument("--val", default="10,32,48,58,85")
    args = parser.parse_args()
    from transformers import AutoTokenizer
    from pipeline.run_history import new_id
    adapter_config = json.loads((args.adapter / "adapter_config.json").read_text(encoding="utf8"))
    if adapter_config["base_model_name_or_path"] != "unsloth/gemma-4-E4B-it-unsloth-bnb-4bit":
        raise ValueError("Sai model gốc.")
    tok = AutoTokenizer.from_pretrained(str(args.tokenizer), local_files_only=True, extra_special_tokens={})
    tok, template, _ = E.model_template(tok, MODEL)
    with closing(stage1.connect()) as conn:
        cur = conn.cursor()
        world = E.load_world(cur, E.get_book_id(cur, E.BOOK_KEY))
    world["_presence_cache"] = {}
    val = stage1.parse_chapters(args.val)
    if not val or not val.issubset(world["paras"]):
        raise ValueError("Thiếu chương val.")
    folder = stage1.ROOT / "output/stage1/context" / new_id()
    (folder / "prompts").mkdir(parents=True)
    print(folder, flush=True)
    labeled = []
    for style, gran, chunk in E.plan_entries([(ch, world["paras"][ch]) for ch in sorted(val)],
                                            ("labeled",), (0,), random.Random(E.SEED), False):
        if not E.usable(chunk, style):
            labeled.append(E.make_record(world, chunk, style, gran, "val_labeled", random.Random(E.SEED),
                                         1, 1, "chapter")[0])
    rows = compare(world, val, "val", tok, template, folder)
    src, _ = ingest.load_chapters(args.en, args.vi)
    add_sources(world, src)
    rows += compare(world, src, "new", tok, template, folder)
    write_report(folder, rows)
    summary = list(summarize(rows))
    for row in summary:
        print(row)
    for name, obj in (("records", rows), ("summary", summary), ("labeled", labeled),
                      ("settings", dict(model=MODEL, variants=VARIANTS,
                       adapter_sha256=sha256((args.adapter / "adapter_model.safetensors").read_bytes()).hexdigest(),
                       tokenizer_sha256=sha256((args.tokenizer / "tokenizer.json").read_bytes()).hexdigest()))):
        (folder / f"{name}.json").write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf8")
    shared = stage1.ROOT / "src/shared"
    model_adapter = stage1.ROOT / "src/STAGE2_FINE_TUNE_MODEL/training/model_adapter.py"
    for name in ("train_utils", "model_adapter", "prompt_template", "pronoun_qa", "para_mode"):
        file = Path(E.PT.__file__) if name == "prompt_template" else (model_adapter if name == "model_adapter" else shared / f"{name}.py")
        shutil.copyfile(file, folder / f"{name}.py")
    shutil.copyfile(Path(__file__).with_name("evaluate_context.py"), folder / "evaluate_context.py")
    shutil.make_archive(str(folder), "zip", folder)


if __name__ == "__main__":
    main()
