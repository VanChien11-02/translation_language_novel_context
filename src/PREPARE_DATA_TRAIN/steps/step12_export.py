"""Bước 12: xuất dữ liệu train / val dạng .jsonl (chỉ ĐỌC từ DB; chỉ ghi file vào thư mục --out).

Mỗi dòng là MỘT mẫu: {context, paras, prev, examples, target, ...}. Notebook train ghép thành chuỗi bằng
prompt_template.build_train_text(tokenizer, context, paras, target, prev, examples).

Quy tắc chính:
  - Mỗi đoạn chỉ thuộc TRAIN hoặc VAL (--val). Mẫu train không bao giờ chứa đoạn val, và <prev>/<examples>
    của mẫu train không bao giờ lấy bản dịch của đoạn val (bản dịch val bị 'che' khi dựng mẫu train).
  - Mỗi chunk train được xuất ở cả hai kiểu: 'labeled' (đủ nhãn) và 'unlabeled' (như Stage 3) khi --styles both.
    Kiểu unlabeled cắt chunk BỎ QUA scene_break (Stage 3 không có scene_break).
  - Lệch biên chunk (0, 2, 4 đoạn) + chunk ngắn ('mid') để tăng dữ liệu. <prev> xuất hiện ở 70% mẫu train,
    <examples> ở 50% (để mô hình chịu được khi thiếu). Mẫu val luôn có đủ prev + examples nếu tìm được.
  - val.jsonl = kiểu unlabeled (đúng điều kiện Stage 3). val_labeled.jsonl = kiểu có nhãn (để so sánh).

Dùng thử:
  python step12_export.py --out E:\\...\\export --dry-run            # chỉ in báo cáo, chưa ghi file
  python step12_export.py --out E:\\...\\export                      # ghi file
  python step12_export.py --out ... --val 2:78-                       # (mặc định) cảnh cuối chương 2 làm val
  python step12_export.py --out ... --tokenizer Qwen/Qwen3-4B         # đo số token thật (cần pip install transformers)"""
import argparse
import hashlib
import json
import os
import random
import shutil
import sys
from collections import Counter, defaultdict

_STAGE1_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _STAGE1_DIR not in sys.path:
    sys.path.insert(0, _STAGE1_DIR)

from steps.step3_import_db import BOOK_KEY, get_book_id
from steps.step7_chunking import chunk_paras
from steps.step9_context import PT, build_context, load_world, para_records
from steps.step10_unlabeled import para_records_unlabeled
from steps.step11_prev_examples import as_examples, blank, render_full

MID_MAX_PARAS, MID_MAX_CHARS = 5, 700      # chunk ngắn (giá trị của gói Stage 1)
OFFSETS = (0, 2, 4)                        # lệch biên chunk để tăng dữ liệu
PREV_PROB, EXAMPLES_PROB = 0.7, 0.5        # tỷ lệ mẫu TRAIN có <prev> / <examples>
SEED = 13


def sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- chia train / val
def parse_val(spec):
    """'2:78-' = chương 2 từ đoạn 78 đến hết; '2:78-120' = đoạn 78..120; '5' = cả chương 5. Ngăn cách bằng dấu phẩy."""
    out = defaultdict(list)
    for part in [x.strip() for x in spec.split(",") if x.strip()]:
        if ":" in part:
            ch, rng = part.split(":", 1)
            a, b = rng.split("-", 1)
            out[int(ch)].append((int(a), int(b) if b.strip() else None))
        else:
            out[int(part)].append((1, None))
    return out


def in_val(val, ch, para):
    return any(a <= para and (b is None or para <= b) for a, b in val.get(ch, []))


def split_segments(paras, val, ch):
    """Cắt danh sách đoạn của một chương thành các đoạn liền nhau cùng loại: [(is_val, [đoạn...])]."""
    segs = []
    for p in paras:
        flag = in_val(val, ch, p["para"])
        if segs and segs[-1][0] == flag:
            segs[-1][1].append(p)
        else:
            segs.append((flag, [p]))
    return segs


def train_world(w, val):
    """Bản 'thế giới' dùng cho mẫu TRAIN: bản dịch của đoạn val bị che (target=None, conf=False)
    nên không thể lọt vào <prev> hay <examples> của mẫu train."""
    wt = dict(w)
    wt.pop("_pool", None)
    wt["paras"] = {ch: [dict(p, target=None, conf=False) if in_val(val, ch, p["para"]) else p for p in ps]
                   for ch, ps in w["paras"].items()}
    return wt


def strip_breaks(paras):
    return [dict(p, brk=False) for p in paras]


# ---------------------------------------------------------------- kế hoạch cắt chunk
def plan_entries(segments, styles, offsets, rng, with_mid):
    """segments: [(chương, [đoạn])]. Trả về [(style, granularity, chunk)]."""
    entries = []
    for style in styles:
        prep = (lambda ps: ps) if style == "labeled" else strip_breaks
        full = []
        for ch, paras in segments:
            for off in offsets:
                full += [(style, "chunk", c) for c in chunk_paras(prep(paras), offset=off)]
        entries += full
        if with_mid:
            mids = []
            for ch, paras in segments:
                mids += chunk_paras(prep(paras), MID_MAX_PARAS, MID_MAX_CHARS, 0)
            rng.shuffle(mids)
            entries += [(style, "mid", c) for c in mids[:round(len(full) * 25 / 60)]]
    return entries


def usable(chunk):
    if not all(p["conf"] for p in chunk):
        return "chưa confirmed"
    if any(blank(p["target"]) for p in chunk):
        return "thiếu bản dịch"
    if any(str(p["target"]).startswith("(gộp") for p in chunk):
        return "đoạn dịch bị gộp"
    return None


# ---------------------------------------------------------------- dựng một mẫu
def chapter_scope_text(w, chunk, scope):
    """Văn bản tiếng Anh của phần còn lại của chương (không gồm chunk). Không phụ thuộc cách cắt chunk."""
    if scope != "chapter":
        return ""
    ch, a, b = chunk[0]["chapter"], chunk[0]["para"], chunk[-1]["para"]
    return "\n".join(p["source"] for p in w["paras"][ch] if not (a <= p["para"] <= b))


def make_record(w, chunk, style, gran, split, rng, prev_prob, ex_prob, scope):
    labeled = style == "labeled"
    use_prev, use_ex = rng.random() < prev_prob, rng.random() < ex_prob
    msgs, ctx, extra = render_full(w, chunk, labeled, True, chapter_scope_text(w, chunk, scope), use_prev, use_ex)
    paras = para_records(chunk) if labeled else para_records_unlabeled(chunk)
    prev, ex = extra["prev"], as_examples(extra["examples"])
    assert msgs[1]["content"] == PT.render_user(ctx, paras, prev, ex), "prompt dựng khác template"
    rec = {"template_version": PT.TEMPLATE_VERSION, "book": BOOK_KEY, "chapter": chunk[0]["chapter"],
           "para_start": chunk[0]["para"], "para_end": chunk[-1]["para"] + 1, "granularity": gran,
           "style": style, "split": split, "source_hash": sha("\n".join(p["source"] for p in chunk)),
           "context": ctx, "paras": paras, "prev": prev, "examples": ex,
           "target": [p["target"] for p in chunk]}
    rec["context_hash"] = sha(json.dumps({"c": ctx, "p": paras, "pv": prev, "ex": ex, "v": PT.TEMPLATE_VERSION},
                                         sort_keys=True, ensure_ascii=False))
    missing = build_context(w, chunk)[1] if labeled else []
    return rec, extra, missing


def build_all(w, val, styles, scope):
    rng = random.Random(SEED)
    wt = train_world(w, val)
    train_segs, val_segs = [], []
    for ch in sorted(w["paras"]):
        for is_val, paras in split_segments(wt["paras"][ch], val, ch):      # đoạn train lấy từ wt (đã che đoạn val)
            if not is_val:
                train_segs.append((ch, paras))
        for is_val, paras in split_segments(w["paras"][ch], val, ch):       # đoạn val lấy từ w (đủ bản dịch)
            if is_val:
                val_segs.append((ch, paras))

    plans = [("train", wt, plan_entries(train_segs, styles, OFFSETS, rng, True), PREV_PROB, EXAMPLES_PROB)]
    plans.append(("val", w, plan_entries(val_segs, ("unlabeled",), (0,), rng, False), 1.0, 1.0))
    plans.append(("val_labeled", w, plan_entries(val_segs, ("labeled",), (0,), rng, False), 1.0, 1.0))

    out = {"train": [], "val": [], "val_labeled": []}
    stats = dict(skipped=Counter(), missing=Counter(), overlap=0, example_leak=0)
    for split, world, entries, pp, ep in plans:
        seen = set()
        for style, gran, chunk in entries:
            key = (style, chunk[0]["chapter"], chunk[0]["para"], chunk[-1]["para"], gran)
            if key in seen:
                stats["skipped"]["trùng"] += 1
                continue
            why = usable(chunk)
            if why:
                stats["skipped"][why] += 1
                continue
            seen.add(key)
            rec, extra, missing = make_record(world, chunk, style, gran, split, rng, pp, ep, scope)
            ch = rec["chapter"]
            span = range(rec["para_start"], rec["para_end"])
            if split == "train":
                stats["overlap"] += any(in_val(val, ch, p) for p in span)
                stats["example_leak"] += sum(1 for e in extra["examples"] if in_val(val, e["chapter"], e["para"]))
            else:
                stats["overlap"] += not all(in_val(val, ch, p) for p in span)
            for m in missing:
                stats["missing"][m] += 1
            out[split].append(rec)
    return out, stats


# ---------------------------------------------------------------- đo độ dài + báo cáo
def lengths(records, tok=None):
    chars, toks = [], []
    for r in records:
        chars.append(len(PT.render_user(r["context"], r["paras"], r["prev"], r["examples"]))
                     + len(PT.render_target(r["paras"], r["target"])))
        if tok is not None:
            text = PT.build_train_text(tok, r["context"], r["paras"], r["target"], r["prev"], r["examples"])
            toks.append(len(tok(text).input_ids))
    return chars, toks


def summarize(out, stats, tok, val_spec):
    rep = ["# Báo cáo export", f"- Template: {PT.TEMPLATE_VERSION} | val = {val_spec}",
           f"- Mẫu: train {len(out['train'])}, val {len(out['val'])} (không nhãn), val_labeled {len(out['val_labeled'])} (có nhãn)"]
    for split in ("train", "val", "val_labeled"):
        rs = out[split]
        if rs:
            rep.append(f"- {split}: theo kiểu " + ", ".join(f"{k}={v}" for k, v in sorted(Counter(r["style"] for r in rs).items()))
                       + " | theo mức " + ", ".join(f"{k}={v}" for k, v in sorted(Counter(r["granularity"] for r in rs).items()))
                       + f" | có prev {sum(1 for r in rs if r['prev'])}, có examples {sum(1 for r in rs if r['examples'])}")
    if stats["skipped"]:
        rep.append("- Bỏ qua: " + ", ".join(f"{k}={v}" for k, v in stats["skipped"].items()))
    rep.append(f"- KIỂM TRA: mẫu vi phạm ranh giới train/val = {stats['overlap']} (phải 0); "
               f"ví dụ lấy từ đoạn val trong mẫu train = {stats['example_leak']} (phải 0)")
    for split in ("train", "val"):
        if out[split]:
            chars, toks = lengths(out[split], tok)
            rep.append(f"- Độ dài {split} (prompt+đáp án, ký tự): min {min(chars)}, TB {sum(chars) // len(chars)}, max {max(chars)}")
            if toks:
                rep.append(f"  số token {split}: min {min(toks)}, TB {sum(toks) // len(toks)}, max {max(toks)} "
                           f"(đặt max_seq_length >= {max(toks)})")
    if not tok:
        rep.append("- (chưa đo token: thêm --tokenizer Qwen/Qwen3-4B để đo)")
    rep.append("\n## Khoá xưng hô chưa có rule trong các mẫu có nhãn (speaker, listener, mode, state): số mẫu")
    for (a, b, m, s), n in stats["missing"].most_common():
        rep.append(f"- {a} → {b or '(không rõ)'} | {m} | {s}: {n}")
    if not stats["missing"]:
        rep.append("(không có)")
    return "\n".join(rep)


def write_files(out_dir, out, report, val_spec, styles, scope):
    os.makedirs(out_dir, exist_ok=True)
    bundle = os.path.join(out_dir, "drive_bundle")
    os.makedirs(bundle, exist_ok=True)
    names = {"train": "train.jsonl", "val": "val.jsonl", "val_labeled": "val_labeled.jsonl"}
    shas = {}
    for split, name in names.items():
        path = os.path.join(out_dir, name)
        with open(path, "w", encoding="utf-8") as f:
            for r in out[split]:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        shutil.copyfile(path, os.path.join(bundle, name))
        shas[name] = hashlib.sha256(open(path, "rb").read()).hexdigest()
    tpl = os.path.join(bundle, "prompt_template.py")
    shutil.copyfile(PT.__file__, tpl)
    ft_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "FINE-TUNE_MODEL"))
    for extra_py in ("pronoun_qa.py", "train_utils.py"):
        src_py = os.path.join(ft_dir, extra_py)
        if os.path.exists(src_py):
            shutil.copyfile(src_py, os.path.join(bundle, extra_py))
    manifest = {"template_version": PT.TEMPLATE_VERSION, "template_sha256": hashlib.sha256(open(tpl, "rb").read()).hexdigest(),
                "book": BOOK_KEY, "val": val_spec, "train_styles": list(styles), "scope": scope, "seed": SEED,
                "counts": {k: len(v) for k, v in out.items()}, "sha256": shas}
    with open(os.path.join(bundle, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    with open(os.path.join(out_dir, "export_report.md"), "w", encoding="utf-8") as f:
        f.write(report + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True, help="thư mục ghi kết quả")
    ap.add_argument("--val", default="2:78-", help="phần làm val, vd 2:78- (mặc định) hoặc 2:78-120 hoặc 5")
    ap.add_argument("--styles", choices=("both", "labeled", "unlabeled"), default="both")
    ap.add_argument("--scope", choices=("chunk", "chapter"), default="chapter")
    ap.add_argument("--tokenizer")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    styles = ("labeled", "unlabeled") if args.styles == "both" else (args.styles,)
    tok = None
    if args.tokenizer:
        try:
            from transformers import AutoTokenizer
        except ImportError:
            raise SystemExit("Cần cài: pip install transformers")
        tok = AutoTokenizer.from_pretrained(args.tokenizer)

    from steps.step2_check_db import get_conn
    conn = get_conn()
    try:
        cur = conn.cursor()
        w = load_world(cur, get_book_id(cur, BOOK_KEY))
    finally:
        conn.close()
    out, stats = build_all(w, parse_val(args.val), styles, args.scope)
    report = summarize(out, stats, tok, args.val)
    print(report)
    if args.dry_run:
        print("\n[DRY-RUN] chưa ghi file.")
        return
    write_files(args.out, out, report, args.val, styles, args.scope)
    print(f"\nĐã ghi vào: {args.out} (thư mục drive_bundle là gói để upload lên Drive)")


if __name__ == "__main__":
    main()