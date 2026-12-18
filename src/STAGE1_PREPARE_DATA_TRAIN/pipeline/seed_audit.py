"""Report differences without merging SQL, annotations or suggestions into the seed."""
from collections import defaultdict
from contextlib import closing
from pathlib import Path
import re

import stage1
import step9_context as context
import step10_unlabeled as unlabeled
from . import training_inputs as inputs
from .run_history import issue, step


def split_names(text):
    return sorted({v.strip() for v in re.split("[|;]", text or "") if v.strip()})


def rule_key(row):
    return (row["speaker"], row.get("listener") or "", row.get("mode") or "speech", row.get("state") or "*",
            inputs.rules.pos(row.get("start_chapter") or 0, row.get("start_para") or 0))


def rule_value(row):
    end = inputs.rules.pos(row["end_chapter"], row.get("end_para") or 0) if row.get("end_chapter") else None
    return {key: row.get(key) or "" for key in ("self", "address", "refer")} | {"end": end}


def matching(rows, key, end):
    spk, lst, mode, state, start = key
    for r in rows:
        at = inputs.rules.pos(r["chapter"], r["para"])
        if (start <= at and (end is None or at < end) and r["speaker"] == spk
                and (not lst or r["listener"] == lst) and r["mode"] == mode
                and state in ("*", r["state"] or "normal")):
            yield r


def report(result, kind, message, seed="", sql="", rows=()):
    groups = defaultdict(list)
    for row in rows:
        groups[int(row["chapter"])].append(int(row["para"]))
    for chapter, paras in sorted(groups.items()) or [(0, [])]:
        detail = "Đoạn liên quan " + ", ".join(map(str, sorted(set(paras)))) if paras else "Chưa xác định đoạn liên quan."
        issue(result, message, "REVIEW", detail, kind=kind, source=seed, target=sql, seed_check=True,
              chapter=chapter, para=min(paras, default=0))


def seed_catalog(folder, rows, result):
    read = inputs.lookup.read_csv
    chars = {r["name"]: dict(kind=r.get("kind") or "person", gender=r.get("gender", ""),
                             third=r.get("third_person", ""), style=r.get("speech_style", ""),
                             aliases=split_names(r.get("aliases")), display=r.get("display_vi", ""),
                             description=r.get("description", "")) for r in read(folder / "characters.csv")}
    terms = {r["source"]: dict(tgt=r["target"], variants=split_names(r.get("variants")),
                               keep=r.get("do_not_translate") in ("1", "Y", "y", "true"),
                               note=r.get("note", ""), type=r.get("type", "")) for r in read(folder / "glossary.csv")}
    missing = {r[k] for r in rows for k in ("speaker", "listener") if r[k]} - chars.keys()
    for name in sorted(missing):
        report(result, "character", f"Thiếu tên lịch sử · {name}", "Không có trong characters.csv", name,
               (r for r in rows if name in (r["speaker"], r["listener"])))
    rules, empty = {}, 0
    for number, r in enumerate(read(folder / "pronoun_rules.csv"), 2):
        if r["confirmed"].upper() != "Y":
            continue
        try:
            key, value = rule_key(r), rule_value(r)
        except ValueError:
            report(result, "pronoun", f"Mốc hiệu lực không hợp lệ · dòng {number}", r["speaker"])
            continue
        label = f"{key[0]} → {key[1] or '∅'} · {key[2]}"
        if not any(value[k] for k in ("self", "address", "refer")):
            empty += 1
            report(result, "pronoun", f"Quy tắc trống · dòng {number} · {label}", "self, address, refer đều trống",
                   "Kiểm tra chủ ý trước khi giữ hoặc sửa.", matching(rows, key, value["end"]))
        if key in rules:
            report(result, "pronoun", f"Trùng khóa · dòng {number} · {label}")
        rules[key] = value
    result["metrics"].update({"Tên thiếu từ Excel": len(missing), "Quy tắc trống": empty})
    return {"character": chars, "glossary": terms, "pronoun": rules}


def sql_catalog(cur, world):
    chars = {}
    cur.execute("SELECT Name, DisplayNameVI, Description FROM dbo.Characters WHERE BookId=?", (world["book_id"],))
    descriptions = {n: (d or "", desc or "") for n, d, desc in cur.fetchall()}
    aliases = defaultdict(set)
    for cid, alias in world["confirmed_aliases"]:
        aliases[cid].add(alias)
    for cid, c in world["chars"].items():
        name = c["name"]
        display, desc = descriptions[name]
        chars[name] = dict(kind=c["kind"], gender=c["gender"] or "", third=c["third"] or "",
                           style=c["style"] or "", aliases=sorted(aliases[cid]), display=display, description=desc)
    terms = {g["src"]: dict(tgt=g["tgt"], variants=sorted(set(g["forms"][1:])), keep=g["keep"],
                            note=g["note"] or "", type=g["type"] or "") for g in world["glossary"]}
    rules = {}
    for (speaker, mode), values in world["rules"].items():
        for r in values:
            listener = world["chars"][r["listener"]]["name"] if r["listener"] is not None else ""
            key = (world["chars"][speaker]["name"], listener, mode, r["state"], r["start"])
            rules[key] = {k: r[k] or "" for k in ("self", "address", "refer")} | {"end": r["end"]}
    return {"character": chars, "glossary": terms, "pronoun": rules}


def differences(seed, sql, rows, texts, result):
    count = 0
    for kind, left in seed.items():
        right = sql[kind]
        for key in sorted(left.keys() | right.keys()):
            a, b = left.get(key, {}), right.get(key, {})
            if a == b:
                continue
            count += 1
            fields = [f for f in (a or b) if a.get(f) != b.get(f)]
            def describe(values):
                if not values:
                    return "Không có"
                return " · ".join(f"{k}={values[k]}" for k in fields)
            title = "Chỉ SQL" if not a else "Chỉ seed" if not b else "Khác SQL"
            label = key
            if kind == "pronoun":
                label = f"{key[0]} → {key[1] or '∅'} · {key[2]} · {key[3]} · từ {key[4] // 100000}/{key[4] % 100000}"
                ends = [d["end"] for d in (a, b) if d]
                affected = matching(rows, key, None if None in ends else max(ends))
            elif kind == "character":
                affected = (r for r in rows if key in (r["speaker"], r["listener"]))
            else:
                patterns = [context.word_rx(f) for f in {key, *a.get("variants", []), *b.get("variants", [])}]
                affected = (r for r in texts if any(rx.search(r["source_en"]) for rx in patterns))
            report(result, kind, f"{title} · {label}", describe(a), describe(b), affected)
    result["metrics"]["Khác biệt danh mục SQL"] = count


def compare_labels(rows, world, result):
    existing = {(ch, p["para"]): p for ch, paragraphs in world["paras"].items() for p in paragraphs}
    different = 0
    matched = 0
    for row in rows:
        p = existing.get((int(row["chapter"]), int(row["para"])))
        if not p:
            continue
        values = dict(source_en=p["source"], target_vi=p["target"], mode=p["mode"], speaker=p["spk"],
                      listener=p["lst"], state=p["state"], confirmed="Y" if p["conf"] else "",
                      scene_break="Y" if p["brk"] else "")
        def value(k, v):
            text = str(v or "").strip().replace("\r\n", "\n")
            if k in ("confirmed", "scene_break"):
                return "Y" if text.upper() == "Y" else ""
            return text
        changed = [k for k, v in values.items() if value(k, row[k]) != value(k, v)]
        if changed:
            different += 1
            report(result, "character", "Nhãn Excel khác SQL · " + ", ".join(changed),
                   " · ".join(value(k, row[k]) for k in changed), " · ".join(value(k, values[k]) for k in changed), [row])
        else:
            matched += 1
    result["metrics"].update({"Đoạn khớp SQL": matched, "Đoạn khác SQL": different,
                              "Đoạn chưa có trong SQL": len(rows) - matched - different})
    return different


def audit(cfg, result, offline):
    folder = Path(cfg["seed_dir"])
    rows = inputs.labels(cfg, result)
    inputs.seed_checks(folder, rows, result)
    seed = seed_catalog(folder, rows, result)
    inputs.review_dialogue(folder, rows, result, labeled=True)
    texts = {(int(r["chapter"]), int(r["para"])): r for r in rows}
    chars = seed["character"]
    _, conflicts = unlabeled.classify_aliases(
        [(name, alias) for name, c in chars.items() for alias in c["aliases"]],
        {n: n for n in chars}, [f for term, d in seed["glossary"].items() for f in [term, *d["variants"]]])
    if not offline:
        with closing(stage1.connect()) as conn:
            cur = conn.cursor()
            world = context.load_world(cur, context.get_book_id(cur, context.BOOK_KEY))
            sql = sql_catalog(cur, world)
        conflicts.update(unlabeled.alias_index(world)[1])
        for chapter, paragraphs in world["paras"].items():
            for p in paragraphs:
                texts.setdefault((chapter, p["para"]), dict(chapter=chapter, para=p["para"], source_en=p["source"]))
        compare_labels(rows, world, result)
        differences(seed, sql, rows, texts.values(), result)
        style = (folder / "style_guide.txt").read_text(encoding="utf-8-sig").strip()
        if style != world["style_guide"].replace("\r\n", "\n"):
            report(result, "glossary", "Khác SQL · style_guide.txt", style, world["style_guide"])
        step(result, "SQL", "Đã so nhân vật, bí danh xác nhận, thuật ngữ đang dùng, quy tắc xác nhận và văn phong.")
    else:
        step(result, "SQL", "Bỏ qua đối chiếu SQL theo --no-db.", "NOT_RUN")
    for alias, reason in sorted(conflicts.items()):
        rx = context.word_rx(alias)
        report(result, "character", f"Bí danh mơ hồ · {alias}", alias, reason,
               (r for r in texts.values() if rx.search(r["source_en"])))
    result["metrics"]["Bí danh mơ hồ"] = len(conflicts)
    if any(i["level"] == "REVIEW" for i in result["issues"]):
        result["status"] = "REVIEW"
    elif result["issues"]:
        result["status"] = "WARNING"
    result["next_action"] = "Đối chiếu thủ công rồi chạy lại audit-seed. Báo cáo chỉ đọc, không tự nhập Excel hay sửa seed."
