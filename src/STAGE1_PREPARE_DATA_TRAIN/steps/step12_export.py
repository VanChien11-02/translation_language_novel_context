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
from pathlib import Path
from types import SimpleNamespace
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, replace

from step3_import_db import BOOK_KEY, get_book_id
from step7_chunking import chunk_paras
from step9_context import PT, build_context, load_world, para_records
import para_mode as PM
import step10_unlabeled as S10
from step10_unlabeled import para_records_unlabeled
from step11_prev_examples import as_examples, blank, render_full

MID_MAX_PARAS, MID_MAX_CHARS = 5, 700      # chunk ngắn (giá trị của gói Stage 1)
OFFSETS = (0, 2, 4)                        # lệch biên chunk để tăng dữ liệu
PREV_PROB, EXAMPLES_PROB = 0.7, 0.5        # tỷ lệ mẫu TRAIN có <prev> / <examples>
SEED = 13


@dataclass(frozen=True)
class AutoPolicy:
    """Bộ lọc cho chương KHÔNG NHÃN nhập bằng step13 (chương nào MỌI đoạn đều IsConfirmed = 0).
    max_low     : số đoạn căn 'low'/'none' tối đa trong một chunk (vượt thì bỏ chunk)
    drop_flags  : chunk có đoạn mang cờ này (trong cột Flags) bị bỏ
    len_ratio   : khoảng cho phép của (ký tự VI / ký tự EN) trên cả chunk
    balanced_quotes_ok : cờ unbalanced_quotes được tính theo TỪNG đoạn nên lời thoại kéo dài qua nhiều đoạn (mở “ ở đoạn này,
                  đóng ” ở đoạn sau) bị cờ oan. True: nếu ngoặc kép của CẢ chunk cân bằng đúng thứ tự thì bỏ qua cờ đó
    offsets     : các độ lệch biên chunk (chương gán nhãn tay dùng OFFSETS; chương không nhãn chỉ cần 1 để giữ dữ liệu gọn)"""
    max_low: int = 1
    drop_flags: tuple = ("unbalanced_quotes", "merge_2src_1tgt")
    len_ratio: tuple = (0.6, 2.0)
    offsets: tuple = (0,)
    balanced_quotes_ok: bool = True


AUTO = AutoPolicy()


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
def is_auto_chapter(paras):
    """Chương không nhãn: có đoạn và KHÔNG đoạn nào đã xác nhận nhãn."""
    return bool(paras) and not any(p["conf"] for p in paras)


def plan_entries(segments, styles, offsets, rng, with_mid, auto_chapters=frozenset(), auto_offsets=AUTO.offsets):
    """segments: [(chương, [đoạn])]. Trả về [(style, granularity, chunk)].
    Chương không nhãn (auto_chapters) chỉ có kiểu 'unlabeled' và dùng auto_offsets.
    Hai nhóm (chương gán nhãn tay / chương không nhãn) được lập kế hoạch RIÊNG, nhóm gán nhãn tay đi trước, kể cả phần
    chunk 'mid' rút ngẫu nhiên: nhờ vậy thêm hay bớt chương không nhãn KHÔNG làm đổi mẫu của các chương gán nhãn tay
    (trước đây mid được rút chung nên các chương cũ bị 'loãng' khi thêm chương mới)."""
    entries = []
    hand = [(ch, ps) for ch, ps in segments if ch not in auto_chapters]
    auto = [(ch, ps) for ch, ps in segments if ch in auto_chapters]
    for style in styles:
        prep = (lambda ps: ps) if style == "labeled" else strip_breaks
        for group, offs in ((hand, offsets), (auto, auto_offsets)):
            if style == "labeled" and group is auto:
                continue
            full = []
            for ch, paras in group:
                for off in offs:
                    full += [(style, "chunk", c) for c in chunk_paras(prep(paras), offset=off)]
            entries += full
            if with_mid:
                mids = []
                for ch, paras in group:
                    mids += chunk_paras(prep(paras), MID_MAX_PARAS, MID_MAX_CHARS, 0)
                rng.shuffle(mids)
                entries += [(style, "mid", c) for c in mids[:round(len(full) * 25 / 60)]]
    return entries


def quotes_balanced(chunk):
    """Ngoặc kép “ ” của cả chunk có cân bằng và đúng thứ tự (không đóng trước khi mở) không."""
    depth = 0
    for p in chunk:
        for c in str(p.get("target") or ""):
            if c == "“":
                depth += 1
            elif c == "”":
                depth -= 1
                if depth < 0:
                    return False
    return depth == 0


def auto_problem(chunk, policy=AUTO):
    """Lý do bỏ một chunk của chương không nhãn (căn kém, cờ chất lượng, tỷ lệ độ dài), hoặc None."""
    if sum(1 for p in chunk if p.get("align") in ("low", "none")) > policy.max_low:
        return "căn đoạn kém"
    balanced = policy.balanced_quotes_ok and quotes_balanced(chunk)
    for p in chunk:
        fl = str(p.get("flags") or "")
        if any(f in fl and not (f == "unbalanced_quotes" and balanced) for f in policy.drop_flags):
            return "cờ chất lượng bản dịch"
    src = sum(len(p.get("source") or "") for p in chunk)
    tgt = sum(len(str(p.get("target") or "")) for p in chunk)
    lo, hi = policy.len_ratio
    if src and not (lo <= tgt / src <= hi):
        return "tỷ lệ độ dài lệch"
    return None


def usable(chunk, style="labeled", policy=AUTO):
    """None nếu chunk dùng được cho kiểu `style`, ngược lại là lý do bỏ qua.
    labeled  : cần IsConfirmed = 1 trên MỌI đoạn (nhãn là một phần của prompt).
    unlabeled: prompt không dùng nhãn nên KHÔNG đòi IsConfirmed; chỉ cần có bản dịch và không bị gộp.
               Nếu chunk có đoạn chưa xác nhận (chương nhập bằng step13) thì áp thêm bộ lọc chất lượng căn auto_problem()."""
    if style == "labeled" and not all(p["conf"] for p in chunk):
        return "chưa confirmed"
    if any(blank(p["target"]) for p in chunk):
        return "thiếu bản dịch"
    if any(str(p["target"]).startswith("(gộp") for p in chunk):
        return "đoạn dịch bị gộp"
    if style == "unlabeled" and not all(p["conf"] for p in chunk):
        return auto_problem(chunk, policy)
    return None


# ---------------------------------------------------------------- dựng một mẫu
def chapter_scope_text(w, chunk, scope):
    """Văn bản tiếng Anh của phần còn lại của chương (không gồm chunk). Không phụ thuộc cách cắt chunk."""
    if scope != "chapter":
        return ""
    ch, a, b = chunk[0]["chapter"], chunk[0]["para"], chunk[-1]["para"]
    return "\n".join(p["source"] for p in w["paras"][ch] if not (a <= p["para"] <= b))


def make_record(w, chunk, style, gran, split, rng, prev_prob, ex_prob, scope, cfg=None):
    labeled = style == "labeled"
    use_prev, use_ex = rng.random() < prev_prob, rng.random() < ex_prob
    msgs, ctx, extra = render_full(w, chunk, labeled, True, chapter_scope_text(w, chunk, scope), use_prev, use_ex, cfg)
    paras = para_records(chunk) if labeled else para_records_unlabeled(chunk, w)
    prev, ex = extra["prev"], as_examples(extra["examples"])
    assert msgs[1]["content"] == PT.render_user(ctx, paras, prev, ex), "prompt dựng khác template"
    rec = {"template_version": PT.TEMPLATE_VERSION, "book": BOOK_KEY, "chapter": chunk[0]["chapter"],
           "para_start": chunk[0]["para"], "para_end": chunk[-1]["para"] + 1, "granularity": gran,
           "style": style, "split": split, "source_hash": sha("\n".join(p["source"] for p in chunk)),
           "context": ctx, "paras": paras, "prev": prev, "examples": ex,
           "target": [p["target"] for p in chunk]}
    rec["context_hash"] = context_hash(rec)
    missing = build_context(w, chunk)[1] if labeled else []
    return rec, extra, missing


def context_hash(record):
    payload = {"c": record["context"], "p": record["paras"], "pv": record["prev"], "ex": record["examples"],
               "v": PT.TEMPLATE_VERSION}
    return sha(json.dumps(payload, sort_keys=True, ensure_ascii=False))


def prepare_review(wt, val, reviewed, managed, limit):
    if limit is not None and limit < 0:
        raise ValueError("--review-limit phải >= 0")
    candidates = []
    excluded = 0
    for ch in sorted(managed):
        review = reviewed.get(ch) if ch not in val else None
        rows = review["paragraphs"] if review else {}
        paras = wt["paras"][ch]
        if review and [p["para"] for p in paras] != sorted(rows):
            raise ValueError(f"Chương {ch}: các ID đoạn export không khớp review")
        safe = []
        for p in paras:
            row = rows.get(p["para"])
            approved = row and row["status"] in ("accepted", "edited")
            safe.append(dict(p, target=row["text"] if approved else None, conf=bool(approved and p["conf"])))
        wt["paras"][ch] = safe
        if not review:
            continue
        for chunk in chunk_paras(safe):
            if any(blank(p["target"]) for p in chunk):
                excluded += 1
                continue
            if not review.get("prompt_settings"):
                raise ValueError(f"Chương {ch}: thiếu cấu hình prompt inference. Khôi phục manifest_pending_ch{ch}.json "
                                 "của đúng gói pending rồi chạy lại stage4.py open.")
            edits = [rows[p["para"]] for p in chunk if rows[p["para"]]["status"] == "edited"]
            meaning = any(row["error_type"] == "meaning" for row in edits)
            candidates.append((ch, chunk, bool(edits), meaning))
    def counts(items):
        return dict(total=len(items), edited=sum(item[2] for item in items), meaning=sum(item[3] for item in items))
    chosen = candidates
    if limit is not None:
        chosen = sorted(candidates, key=lambda item: not item[3])[:limit]
        chosen.sort(key=lambda item: (item[0], item[1][0]["para"]))
    return chosen, dict(eligible=counts(candidates), selected=counts(chosen), excluded=excluded)


def build_all(w, val, styles, scope, use_auto=True, policy=AUTO, allow_unlabeled_val=False,
              *, reviewed=None, managed=(), review_limit=None, example_selection="recent"):
    rng = random.Random(SEED)
    wt = train_world(w, val)
    wt["_example_selection"] = example_selection
    missing_val = sorted(ch for ch in val if ch not in w["paras"])
    if missing_val:
        raise ValueError(f"chương val {missing_val} chưa có trong DB (đã nhập bằng step13 / stage1 prepare chưa?)")
    all_auto = {ch for ch, ps in w["paras"].items() if is_auto_chapter(ps)}
    bad_val = sorted(ch for ch in val if ch in all_auto)
    if bad_val and not allow_unlabeled_val:
        raise ValueError(f"chương val {bad_val} chưa có nhãn (không có IsConfirmed): val phải nằm trong chương đã gán nhãn "
                         f"(hoặc thêm --allow-unlabeled-val)")
    auto = all_auto if use_auto else set()
    train_segs, val_segs = [], []
    for ch in sorted(w["paras"]):
        if not (ch in all_auto and not use_auto):                           # --no-auto chỉ loại chương không nhãn khỏi TRAIN
            for is_val, paras in split_segments(wt["paras"][ch], val, ch):  # đoạn train lấy từ wt (đã che đoạn val)
                if not is_val:
                    train_segs.append((ch, paras))
        for is_val, paras in split_segments(w["paras"][ch], val, ch):       # đoạn val lấy từ w (đủ bản dịch)
            if is_val:
                val_segs.append((ch, paras))

    plans = [("train", wt, plan_entries(train_segs, styles, OFFSETS, rng, True, auto, policy.offsets),
              PREV_PROB, EXAMPLES_PROB)]
    plans.append(("val", w, plan_entries(val_segs, ("unlabeled",), (0,), rng, False), 1.0, 1.0))
    plans.append(("val_labeled", w, plan_entries(val_segs, ("labeled",), (0,), rng, False, all_auto), 1.0, 1.0))

    out = {"train": [], "val": [], "val_labeled": []}
    stats = dict(skipped=Counter(), missing=Counter(), overlap=0, example_leak=0, auto_chapters=sorted(auto),
                 unlabeled_only=Counter(), quotes_rescued=Counter(), unlabeled_val=bad_val)
    if reviewed is not None:
        managed = set(managed) | reviewed.keys()
        chosen, stats["review"] = prepare_review(wt, val, reviewed, managed, review_limit)
    for split, world, entries, pp, ep in plans:
        seen = set()
        for style, gran, chunk in entries:
            key = (style, chunk[0]["chapter"], chunk[0]["para"], chunk[-1]["para"], gran)
            if key in seen:
                stats["skipped"]["trùng"] += 1
                continue
            why = usable(chunk, style, policy)
            if why:
                stats["skipped"][why] += 1
                continue
            seen.add(key)
            if reviewed is not None and split == "train" and chunk[0]["chapter"] in managed:
                # Preserve optional context draws for the remaining legacy train samples.
                rng.random()
                rng.random()
                continue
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
            if style == "unlabeled" and not all(p["conf"] for p in chunk):
                stats["unlabeled_only"][split] += 1                       # mẫu từ chunk chưa gán nhãn tay
                if any("unbalanced_quotes" in str(p.get("flags") or "") for p in chunk):
                    stats["quotes_rescued"][split] += 1                   # có đoạn bị cờ ngoặc kép nhưng cả chunk cân bằng -> giữ
            out[split].append(rec)
    if reviewed is not None:
        for ch, chunk, _, _ in chosen:
            settings = reviewed[ch]["prompt_settings"]
            rec, extra, _ = make_record(wt, chunk, "unlabeled", "chunk", "train", rng,
                                    settings["use_prev"], settings["use_examples"], settings["scope"],
                                    S10.config_from_dict(settings["pronoun_config"]) if "pronoun_config" in settings else S10.PronounConfig())
            stats["overlap"] += any(in_val(val, ch, p["para"]) for p in chunk)
            stats["example_leak"] += sum(in_val(val, e["chapter"], e["para"]) for e in extra["examples"])
            out["train"].append(rec)
    return out, stats


# ---------------------------------------------------------------- đo độ dài + báo cáo
def model_template(tok, model):
    """Dùng adapter Stage 2 trên bản riêng, không vá module prompt đang dùng chung."""
    src = str(Path(__file__).resolve().parents[2])
    if src not in sys.path:
        sys.path.append(src)
    from FINE_TUNE_MODEL.set_up_kaggle import model_adapter as adapter
    if model not in adapter.PRESETS:
        raise ValueError(f"Model không có trong model_adapter.PRESETS: {model}")
    family = adapter.PRESETS[model]["family"]
    template = SimpleNamespace(**vars(PT))
    cfg = adapter.install(template, SimpleNamespace(), family)
    return adapter.text_tokenizer(tok), template, cfg


def lengths(records, tok=None, *, model="qwen3-4b"):
    chars, toks = [], []
    if tok is not None:
        tok, template, cfg = model_template(tok, model)
    for r in records:
        chars.append(len(PT.render_user(r["context"], r["paras"], r["prev"], r["examples"]))
                     + len(PT.render_target(r["paras"], r["target"])))
        if tok is not None:
            text = template.build_train_text(tok, r["context"], r["paras"], r["target"], r["prev"], r["examples"])
            if cfg["response_part"] not in text:
                raise ValueError(f"Chat template của tokenizer không khớp model {model}")
            toks.append(len(tok(text, add_special_tokens=False)["input_ids"]))
    return chars, toks


def fit_train_budget(records, tok, max_seq, *, model, strict=True):
    """Chỉ bỏ gợi ý tùy chọn ở mẫu quá dài. Giữ nguồn, quy tắc và toàn bộ đích."""
    tokenizer, template, adapter = model_template(tok, model)

    def token_count(record):
        text = template.build_train_text(tokenizer, record["context"], record["paras"], record["target"],
                                         record["prev"], record["examples"])
        if adapter["response_part"] not in text:
            raise ValueError(f"Chat template của tokenizer không khớp model {model}")
        return len(tokenizer(text, add_special_tokens=False)["input_ids"])

    adjusted = 0
    for record in records:
        count = token_count(record)
        if count <= max_seq:
            continue
        shorter = dict(record)
        while count > max_seq and (shorter["examples"] or shorter["prev"]):
            if shorter["examples"]:
                shorter["examples"] = shorter["examples"][1:] or None
            else:
                shorter["prev"] = None
            count = token_count(shorter)
        if count <= max_seq:
            shorter["context_hash"] = context_hash(shorter)
            record.update(shorter)
            adjusted += 1
        elif strict:
            raise ValueError(f"Train chương {record['chapter']} đoạn {record['para_start']}–"
                             f"{record['para_end'] - 1} vẫn vượt {max_seq} token. Cần chia ở biên đoạn.")
    return adjusted


def summarize(out, stats, tok, val_spec, *, model="qwen3-4b", token_counts=None):
    rep = ["# Báo cáo export", f"- Template: {PT.TEMPLATE_VERSION} | val = {val_spec}",
           f"- Mẫu: train {len(out['train'])}, val {len(out['val'])} (không nhãn), val_labeled {len(out['val_labeled'])} (có nhãn)"]
    for split in ("train", "val", "val_labeled"):
        rs = out[split]
        if rs:
            rep.append(f"- {split}: theo kiểu " + ", ".join(f"{k}={v}" for k, v in sorted(Counter(r["style"] for r in rs).items()))
                       + " | theo mức " + ", ".join(f"{k}={v}" for k, v in sorted(Counter(r["granularity"] for r in rs).items()))
                       + f" | có prev {sum(1 for r in rs if r['prev'])}, có examples {sum(1 for r in rs if r['examples'])}")
    auto, uo = set(stats.get("auto_chapters", ())), stats.get("unlabeled_only") or {}
    if "review" in stats:
        review = stats["review"]
        rep.append(f"- Review: đủ điều kiện {review['eligible']}, loại do đoạn chưa duyệt {review['excluded']}, "
                   f"thực xuất {review['selected']}")
    counts = ", ".join(f"{k}={v}" for k, v in uo.items()) or "0"
    if auto:
        rep.append(f"- Chương không nhãn (nhập bằng step13): {len(auto)} chương ({min(auto)}..{max(auto)}); "
                   f"mẫu kiểu unlabeled từ chunk chưa gán nhãn tay: {counts} (đã lọc theo chất lượng căn)")
    elif uo:
        rep.append(f"- Mẫu kiểu unlabeled từ chunk chưa gán nhãn tay: {counts}")
    qr = stats.get("quotes_rescued")
    if qr:
        rep.append("- Giữ lại chunk có đoạn bị cờ ngoặc kép nhưng ngoặc của cả chunk cân bằng (lời thoại nhiều đoạn): "
                   + ", ".join(f"{k}={v}" for k, v in qr.items()))
    if stats.get("unlabeled_val"):
        rep.append(f"- Chương val chưa gán nhãn (--allow-unlabeled-val): {stats['unlabeled_val']} "
                   f"(chỉ vào val.jsonl để đo val_loss/para_ok/lặp/số, không vào val_labeled.jsonl)")
    if stats["skipped"]:
        rep.append("- Bỏ qua: " + ", ".join(f"{k}={v}" for k, v in stats["skipped"].items()))
    rep.append(f"- KIỂM TRA: mẫu vi phạm ranh giới train/val = {stats['overlap']} (phải 0); "
               f"ví dụ lấy từ đoạn val trong mẫu train = {stats['example_leak']} (phải 0)")
    for split in ("train", "val"):
        if out[split]:
            chars, toks = lengths(out[split], tok, model=model)
            rep.append(f"- Độ dài {split} (prompt+đáp án, ký tự): min {min(chars)}, TB {sum(chars) // len(chars)}, max {max(chars)}")
            if toks:
                if token_counts is not None:
                    token_counts[split] = toks
                rep.append(f"  số token {split} ({model}): min {min(toks)}, TB {sum(toks) // len(toks)}, max {max(toks)} "
                           f"(đặt max_seq_length >= {max(toks)})")
    if tok is None:
        rep.append(f"- {model}: chưa đo token (thêm --tokenizer khớp với model để đo)")
    rep.append("\n## Khoá xưng hô chưa có rule trong các mẫu có nhãn (speaker, listener, mode, state): số mẫu")
    for (a, b, m, s), n in stats["missing"].most_common():
        rep.append(f"- {a} → {b or '(không rõ)'} | {m} | {s}: {n}")
    if not stats["missing"]:
        rep.append("(không có)")
    return "\n".join(rep)


def _file_sha256(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def write_files(out_dir, out, report, val_spec, styles, scope, extra=None):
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
        shas[name] = _file_sha256(path)
    tpl = os.path.join(bundle, "prompt_template.py")
    shutil.copyfile(PT.__file__, tpl)
    # file dùng chung: lấy từ src/shared (bản chuẩn); chỉ khi shared chưa có thì mới tìm ở FINE_TUNE_MODEL/set_up_kaggle
    shared_dir = os.path.dirname(os.path.abspath(PM.__file__))
    ft_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "FINE_TUNE_MODEL", "set_up_kaggle"))
    for extra_py in ("pronoun_qa.py", "train_utils.py", "para_mode.py"):
        for src_dir in (shared_dir, ft_dir):
            src_py = os.path.join(src_dir, extra_py)
            if os.path.exists(src_py):
                shutil.copyfile(src_py, os.path.join(bundle, extra_py))
                break
    pm_copy = os.path.join(bundle, "para_mode.py")
    manifest = {"template_version": PT.TEMPLATE_VERSION, "template_sha256": _file_sha256(tpl),
                "book": BOOK_KEY, "val": val_spec, "train_styles": list(styles), "scope": scope, "seed": SEED,
                "counts": {k: len(v) for k, v in out.items()}, "sha256": shas,
                # cấu hình prompt không nhãn: Stage 3 phải dựng prompt bằng ĐÚNG cấu hình này (S10.config_from_dict)
                "pronoun_config": S10.config_to_dict(),
                "mode_source": "para_mode.guess_mode",
                "para_mode_sha256": _file_sha256(pm_copy)}
    manifest.update(extra or {})
    with open(os.path.join(bundle, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    with open(os.path.join(out_dir, "export_report.md"), "w", encoding="utf-8") as f:
        f.write(report + "\n")


REVIEW_COLUMNS = {
    "ChapterReviewProgress": {"ChapterId", "RunId", "RunFingerprint", "BaselineHash", "ReadUpto",
                              "ReviewStatus", "Revision", "PromptSettings"},
    "ChapterReviewParagraphs": {"ChapterId", "RunId", "RunFingerprint", "BaselineHash", "ParagraphId",
                                "Flagged", "ModelVersionId", "CorrectionId"},
}


def load_reviews(cur, book_id, include_reviewed):
    """Ngay cả khi không lấy bản duyệt, không dùng bản máy của chương đang duyệt."""
    cur.execute("SELECT TABLE_NAME, COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_SCHEMA='dbo' "
                "AND TABLE_NAME IN ('ChapterReviewProgress', 'ChapterReviewParagraphs')")
    columns = defaultdict(set)
    for table, column in cur.fetchall():
        columns[table].add(column)
    if not include_reviewed and not columns:
        return None, set()
    required = REVIEW_COLUMNS if include_reviewed else {"ChapterReviewProgress": {"ChapterId", "ReviewStatus"}}
    for table, names in required.items():
        missing = names - columns[table]
        if missing:
            problem = f"bảng {table}" if not columns[table] else f"cột {table}: {sorted(missing)}"
            raise ValueError(f"Thiếu {problem}. Xem migration sql/stage4_review.sql.")
    src = Path(__file__).resolve().parents[2]
    for name in ("REVIEW_TRANSLATION", "STAGE3_TRANSLATE"):
        if str(src / name) not in sys.path:
            sys.path.append(str(src / name))
    from review_store import load_reviewed_chapters, managed_chapters
    managed = {ch for ch, _, _ in managed_chapters(cur, book_id)}
    reviews = load_reviewed_chapters(cur, book_id) if include_reviewed else {}
    return reviews, managed


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True, help="thư mục ghi kết quả")
    ap.add_argument("--val", default="2:78-", help="phần làm val, vd 2:78- (mặc định) hoặc 2:78-120 hoặc 5")
    ap.add_argument("--styles", choices=("both", "labeled", "unlabeled"), default="both")
    ap.add_argument("--scope", choices=("chunk", "chapter"), default="chapter")
    ap.add_argument("--tokenizer")
    ap.add_argument("--max-seq", type=int, help="trần token train khi có tokenizer")
    ap.add_argument("--example-selection", choices=("recent", "diverse"), default="recent")
    ap.add_argument("--model", default="qwen3-4b", help="Preset model_adapter dùng khi đo token")
    ap.add_argument("--max-pron-lines", type=int, help=f"trần số dòng <pronouns> (mặc định {S10.DEFAULT.max_lines})")
    ap.add_argument("--no-auto", action="store_true", help="bỏ qua các chương không nhãn (nhập bằng step13)")
    ap.add_argument("--allow-unlabeled-val", action="store_true",
                    help="cho phép chương chưa gán nhãn (step13) vào val.jsonl (không vào val_labeled.jsonl)")
    ap.add_argument("--auto-max-low", type=int, default=AUTO.max_low,
                    help="số đoạn căn low/none tối đa trong một chunk của chương không nhãn")
    ap.add_argument("--strict-quotes", action="store_true",
                    help="loại mọi chunk có đoạn bị cờ ngoặc kép không cân, kể cả khi ngoặc của cả chunk cân bằng")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--include-reviewed", action="store_true", help="thay mẫu train của chương review bằng chunk đã chốt")
    ap.add_argument("--review-limit", type=int, help="giới hạn số chunk review xuất, ưu tiên bản sửa meaning")
    args = ap.parse_args()
    if args.max_seq is not None and (args.max_seq < 1 or not args.tokenizer):
        ap.error("--max-seq cần --tokenizer và giá trị dương")
    if args.review_limit is not None and (not args.include_reviewed or args.review_limit < 0):
        ap.error("--review-limit cần --include-reviewed và số không âm")
    if args.include_reviewed and args.styles == "labeled":
        ap.error("--include-reviewed cần --styles both hoặc unlabeled")
    policy = replace(AUTO, max_low=args.auto_max_low, balanced_quotes_ok=not args.strict_quotes)
    if args.max_pron_lines:
        S10.set_default(max_lines=args.max_pron_lines)
    styles = ("labeled", "unlabeled") if args.styles == "both" else (args.styles,)
    tok = None
    if args.tokenizer:
        try:
            from transformers import AutoTokenizer
        except ImportError:
            raise SystemExit("Cần cài: pip install transformers")
        options = {"extra_special_tokens": {}} if args.model == "gemma-4-e4b" else {}
        tok = AutoTokenizer.from_pretrained(args.tokenizer, **options)

    from step2_check_db import get_conn
    conn = get_conn()
    try:
        cur = conn.cursor()
        book_id = get_book_id(cur, BOOK_KEY)
        w = load_world(cur, book_id)
        reviews, managed = load_reviews(cur, book_id, args.include_reviewed)
    finally:
        conn.close()
    out, stats = build_all(w, parse_val(args.val), styles, args.scope, use_auto=not args.no_auto, policy=policy,
                           allow_unlabeled_val=args.allow_unlabeled_val, reviewed=reviews, managed=managed,
                           review_limit=args.review_limit, example_selection=args.example_selection)
    if stats["overlap"] or stats["example_leak"]:
        raise SystemExit("Phát hiện rò rỉ train/val, không ghi file.")
    if args.max_seq:
        adjusted = fit_train_budget(out["train"], tok, args.max_seq, model=args.model, strict=not args.dry_run)
        print(f"Mẫu train đã rút gợi ý tùy chọn: {adjusted}")
    report = summarize(out, stats, tok, args.val, model=args.model)
    print(report)
    if args.dry_run:
        print("\n[DRY-RUN] chưa ghi file.")
        return
    write_files(args.out, out, report, args.val, styles, args.scope,
                extra=dict(auto_chapters=stats["auto_chapters"], auto_policy=asdict(policy) if stats["auto_chapters"] else None,
                           unlabeled_val=stats["unlabeled_val"], example_selection=args.example_selection,
                           **({"review": stats["review"]} if reviews is not None else {})))
    print(f"\nĐã ghi vào: {args.out} (thư mục drive_bundle là gói để upload lên Drive)")


if __name__ == "__main__":
    main()
