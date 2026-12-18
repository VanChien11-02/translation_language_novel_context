"""Xuất dữ liệu train và gói dịch đang chờ."""

import hashlib
import json
import os
import random
import re
from collections import Counter
from .runtime import C, PT, legacy_home, utcnow
from .common import blank
from .catalog import Session, World
from .context import chunk_paras, hard_windows, make_record, record_snapshot, usable_for_train


def cmd_export_train(db, out_dir, val_chapters=(), chapters=None, record_snapshots=False, strict=False,
                     mode="mixed"):
    """mode: labeled = chỉ dạng có nhãn (chương gán nhãn tay); unlabeled = chỉ dạng không nhãn (mọi chương);
    mixed (mặc định) = chương gán nhãn tay cho CẢ HAI dạng, chương nhập tự động chỉ dạng không nhãn.
    Chương val chỉ xuất dạng không nhãn (đúng dạng dùng khi đọc)."""
    os.makedirs(out_dir, exist_ok=True)
    w = World(db)
    rng = random.Random(C.RNG_SEED)
    chs = sorted(chapters or w.paras)
    seen, records, skipped, missing_all = set(), [], Counter(), Counter()

    def add(chunk, gran, split, labeled, prev_prob, ex_prob):
        key = (chunk[0]["chapter"], chunk[0]["para"], chunk[-1]["para"], labeled)
        if key in seen:
            skipped["trùng đoạn"] += 1
            return
        why = usable_for_train(chunk, labeled)
        if why:
            skipped[why] += 1
            return
        seen.add(key)
        rec, miss = make_record(w, chunk, gran, split, True, rng, prev_prob=prev_prob, ex_prob=ex_prob,
                                labeled=labeled)
        for m in miss:
            missing_all[m] += 1
        if record_snapshots:
            record_snapshot(db, w.book_id, rec)
        records.append(rec)

    for ch in chs:
        ps = w.paras.get(ch, [])
        if not ps:
            print(f"  ! chương {ch} chưa có trong DB")
            continue
        cuts = w.cuts.get(ch, set())
        is_val = ch in val_chapters
        split = "val" if is_val else "train"
        hand = any(p["lab"] for p in ps)      # chunk nào đủ nhãn mới lọt qua usable_for_train(labeled=True)
        if hand and mode in ("labeled", "mixed") and not (is_val and mode == "mixed"):
            offs = (0,) if is_val else C.SLIDING_OFFSETS
            full = [c for off in offs for c in chunk_paras(ps, cuts, C.CHUNK_MAX_PARAS, C.CHUNK_MAX_CHARS, off)]
            for c in full:
                add(c, "chunk", split, True, 1.0 if is_val else C.PREV_PROB, 1.0 if is_val else C.EXAMPLES_PROB)
            if not is_val:
                mids = chunk_paras(ps, cuts, C.MID_MAX_PARAS, C.MID_MAX_CHARS, 0)
                rng.shuffle(mids)
                for c in mids[:round(len(full) * 25 / 60)]:
                    add(c, "mid", split, True, C.PREV_PROB, C.EXAMPLES_PROB)
                hards = hard_windows(ps, cuts)
                rng.shuffle(hards)
                for c in hards[:max(round(len(full) * 15 / 60), min(len(hards), 3))]:
                    add(c, "hard", split, True, C.PREV_PROB, C.EXAMPLES_PROB)
        if mode in ("unlabeled", "mixed"):
            offs = (0,) if is_val else (C.SLIDING_OFFSETS if hand else C.SLIDING_OFFSETS_UNLABELED)
            for off in offs:
                for c in chunk_paras(ps, cuts, C.CHUNK_MAX_PARAS, C.CHUNK_MAX_CHARS, off):
                    add(c, "chunk", split, False, 1.0 if is_val else C.PREV_PROB_UNLABELED, 0.0)
    if strict and missing_all:
        raise SystemExit(f"--strict: còn {len(missing_all)} khoá xưng hô chưa có rule (xem qa-rules). Chưa xuất file.")
    tr = [r for r in records if r["split"] == "train"]
    va = [r for r in records if r["split"] == "val"]
    for name, rs in (("train.jsonl", tr), ("val.jsonl", va)):
        if rs:
            with open(os.path.join(out_dir, name), "w", encoding="utf-8") as f:
                for r in rs:
                    f.write(json.dumps(r, ensure_ascii=False) + "\n")
    if record_snapshots:
        db.commit()
    bundle = make_bundle(out_dir, tr, va, chs)
    lens = [len(PT.render_user(r["context"], r["paras"], r["prev"], r["examples"])) + sum(map(len, r["target"]))
            for r in records]
    kinds = Counter((r["granularity"], "có nhãn" if r["labeled"] else "không nhãn") for r in records)
    rep = [f"# Báo cáo export-train\n", f"- Template: {PT.TEMPLATE_VERSION} · chế độ: {mode}",
           f"- Gói upload lên Drive (thư mục data của notebook): {bundle}",
           f"- Mẫu train: {len(tr)}, val: {len(va)}",
           "- Theo mức: " + ", ".join(f"{g}/{l}={n}" for (g, l), n in sorted(kinds.items())),
           f"- Có <prev>: {sum(1 for r in records if r['prev'])}; có <examples>: {sum(1 for r in records if r['examples'])}"]
    if lens:
        rep.append(f"- Độ dài prompt+đáp án (ký tự): min {min(lens)}, TB {sum(lens)//len(lens)}, max {max(lens)} "
                   f"(≈ {max(lens)//3} token ở mức cao nhất; đặt max_seq_length cho phù hợp)")
    if skipped:
        rep.append("- Bỏ qua: " + ", ".join(f"{k}={v}" for k, v in skipped.items()))
    rep.append("\n## Khoá xưng hô chưa có rule (chỉ tính mẫu có nhãn): speaker → listener | mode | state: số đoạn")
    for (a, b, m, s), n in missing_all.most_common():
        rep.append(f"- {a} → {b or '(không rõ)'} | {m} | {s}: {n}")
    if not missing_all:
        rep.append("(không có)")
    open(os.path.join(out_dir, "export_report.md"), "w", encoding="utf-8").write("\n".join(rep) + "\n")
    print("\n".join(rep))


def make_bundle(out_dir, tr, va, chapters):
    """Gói mọi thứ Notebook Train cần vào out/drive_bundle (upload nguyên thư mục lên Drive)."""
    import shutil
    here = legacy_home()
    b = os.path.join(out_dir, "drive_bundle")
    os.makedirs(b, exist_ok=True)
    for name in ("train.jsonl", "val.jsonl"):
        src = os.path.join(out_dir, name)
        dst = os.path.join(b, name)
        if os.path.exists(src):
            shutil.copyfile(src, dst)
        elif os.path.exists(dst):
            os.remove(dst)           # không để val.jsonl cũ lẫn vào lần export này
    for name in ("prompt_template.py", "pronoun_qa.py", "train_utils.py"):
        shutil.copyfile(os.path.join(here, name), os.path.join(b, name))
    sha_file = lambda p: hashlib.sha256(open(p, "rb").read()).hexdigest() if os.path.exists(p) else None
    man = {"template_version": PT.TEMPLATE_VERSION,
           "template_sha256": sha_file(os.path.join(b, "prompt_template.py")),
           "book": C.BOOK_KEY, "chapters": list(chapters),
           "train_examples": len(tr), "val_examples": len(va),
           "val_chapters": sorted({r["chapter"] for r in va}),
           "labeled_examples": sum(1 for r in tr + va if r.get("labeled")),
           "unlabeled_examples": sum(1 for r in tr + va if not r.get("labeled")),
           "train_sha256": sha_file(os.path.join(b, "train.jsonl")),
           "val_sha256": sha_file(os.path.join(b, "val.jsonl")), "created_at": utcnow()}
    with open(os.path.join(b, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(man, f, ensure_ascii=False, indent=1)
    return b

STOP_CAPS = {"Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday", "January", "February",
             "March", "April", "June", "July", "August", "September", "October", "November", "December",
             "English", "God", "Miss", "Mister", "Doctor", "Professor", "Chapter", "Kivotos"}


def unknown_names(w, texts, min_count=3, top=15):
    """Gợi ý tên riêng CHƯA có trong DB (viết hoa giữa câu, xuất hiện ≥ min_count lần). Chỉ để cảnh báo, không chặn."""
    known = set(STOP_CAPS)
    for n in w.char_by_name:
        known |= {n} | set(re.split(r"[ ,]+", n))
    for g in w.glossary:
        known |= set(re.split(r"\W+", g["SourceTerm"]))
    cnt, ex = Counter(), {}
    for t in texts:
        for m in re.finditer(r"(?<=[a-z,;:'\"“”] )([A-Z][a-z]{2,})\b", t):
            nm = m.group(1)
            cnt[nm] += 1
            ex.setdefault(nm, t[:90])
    return [(n, c, ex[n]) for n, c in cnt.most_common() if c >= min_count and n not in known][:top]


def preflight_pending(db, w, chapter, recs):
    """Kiểm tra trước khi gửi lên Colab. Trả về danh sách cảnh báo (không chặn)."""
    warns = []
    act = db.q(f"SELECT TemplateVersion, AdapterPath FROM {db.t('ModelVersions')} WHERE IsActive = 1")
    if not act:
        warns.append("Chưa có adapter nào được kích hoạt trong ModelVersions (chạy import-model --activate sau khi train).")
    elif act[0]["TemplateVersion"] != PT.TEMPLATE_VERSION:
        warns.append(f"Adapter đang kích hoạt train bằng template {act[0]['TemplateVersion']} nhưng pending dùng "
                     f"{PT.TEMPLATE_VERSION}: KHÔNG dùng được, cần train lại.")
    mx = max((len(PT.render_user(r["context"], r["paras"], r["prev"], r["examples"])) for r in recs), default=0)
    if mx // 3 > 2800:
        warns.append(f"Prompt dài nhất ≈ {mx // 3} token (ước lượng): có thể vượt MAX_SEQ_LEN của notebook; "
                     f"giảm kích thước chunk hoặc tăng MAX_SEQ_LEN.")
    texts = [p["source"] for p in w.paras.get(chapter, [])]
    unk = unknown_names(w, texts)
    if unk:
        warns.append("Tên riêng chưa có trong DB (model sẽ tự xử lý, bạn có thể thêm vào seed/characters.csv sau): "
                     + ", ".join(f"{n} ×{c}" for n, c, _ in unk[:10]))
    earlier = [c for c in w.paras if c < chapter and w.paras[c]]
    if earlier:
        last = w.paras[max(earlier)][-1]
        if blank(last["target"]) and blank(last["draft"]):
            warns.append(f"Chương {max(earlier)} chưa có bản dịch: khối <prev> ở đầu chương {chapter} sẽ trống.")
    return warns


def make_pending_bundle(out_dir, chapter, recs, job_id, warnings=None):
    """Gói Notebook Inference cần: pending_chunks + các module dùng chung + manifest (chống upload lẫn)."""
    import shutil
    here = legacy_home()
    b = os.path.join(out_dir, f"pending_bundle_ch{chapter}")
    os.makedirs(b, exist_ok=True)
    pname = f"pending_chunks_ch{chapter}.json"
    with open(os.path.join(b, pname), "w", encoding="utf-8") as f:
        json.dump(recs, f, ensure_ascii=False, indent=1)
    for name in ("prompt_template.py", "pronoun_qa.py", "translation_qa.py", "infer_utils.py"):
        shutil.copyfile(os.path.join(here, name), os.path.join(b, name))
    sha_f = lambda p: hashlib.sha256(open(p, "rb").read()).hexdigest()
    man = {"chapter": chapter, "job_id": job_id, "template_version": PT.TEMPLATE_VERSION,
           "template_sha256": sha_f(os.path.join(b, "prompt_template.py")), "pending_file": pname,
           "pending_sha256": sha_f(os.path.join(b, pname)), "chunk_count": len(recs),
           "labeled": bool(recs and recs[0].get("labeled")), "warnings": warnings or [], "created_at": utcnow()}
    with open(os.path.join(b, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(man, f, ensure_ascii=False, indent=1)
    return b


def cmd_export_pending(db, out_dir, chapter, retranslate=False, unlabeled=False):
    """Mặc định: chương chưa gán nhãn tay -> dạng KHÔNG nhãn (chế độ đọc). Chương đã gán nhãn tay đầy đủ -> có nhãn,
    trừ khi dùng --unlabeled."""
    os.makedirs(out_dir, exist_ok=True)
    w = World(db)
    rng = random.Random(C.RNG_SEED)
    ps = w.paras.get(chapter, [])
    if not ps:
        raise SystemExit(f"Chương {chapter} chưa có trong DB (hãy `ingest` hoặc `import-annotations` trước).")
    labeled = (not unlabeled) and all(p["lab"] for p in ps)
    chunks = chunk_paras(ps, w.cuts.get(chapter, set()), C.CHUNK_MAX_PARAS, C.CHUNK_MAX_CHARS, 0)
    recs, skipped, missing_all = [], Counter(), Counter()
    for idx, chunk in enumerate(chunks):          # idx = ChunkIndex (0-based), gán TRƯỚC khi lọc
        if not retranslate and any(not blank(p["target"]) for p in chunk):
            skipped["đã có bản dịch đã duyệt"] += 1
            continue
        if not retranslate and all(not blank(p["draft"]) for p in chunk):
            skipped["đã có bản nháp (dùng --retranslate để dịch lại)"] += 1
            continue
        rec, miss = make_record(w, chunk, "chunk", "pending", False, rng, labeled=labeled)
        for m in miss:
            missing_all[m] += 1
        rec["chunk_key"] = f"{chapter}:{rec['para_start']}-{rec['para_end']}"
        rec["chunk_index"] = idx
        recs.append(rec)
    if not recs:
        print(f"Không có chunk nào cần dịch ở chương {chapter}; bỏ qua: {dict(skipped)}")
        return
    warns = preflight_pending(db, w, chapter, recs)
    s = Session(db)
    job_id = None
    if db.table_exists("TranslationJobs"):
        job_id = db.insert("TranslationJobs", {"BookId": s.book_id, "ChapterId": s.chapter(chapter),
                                               "TemplateVersion": PT.TEMPLATE_VERSION, "JobStatus": "exported",
                                               "PendingFile": f"pending_chunks_ch{chapter}.json",
                                               "ChunkCount": len(recs), "ExportedAt": utcnow()}, "JobId")
        db.commit()
    for r in recs:
        r["job_id"] = job_id
    bundle = make_pending_bundle(out_dir, chapter, recs, job_id, warns)
    print(f"Đã xuất {len(recs)} chunk ({'có nhãn' if labeled else 'KHÔNG nhãn'}, job_id={job_id}); "
          f"bỏ qua: {dict(skipped)}")
    print(f"  Gói upload lên Drive (MyDrive/ctx_translate/pending/ch{chapter}/): {bundle}")
    for wmsg in warns:
        print("  !", wmsg)
    if labeled and missing_all:
        print("  ! Còn khoá xưng hô chưa có rule:", ", ".join(f"{a}→{b or '-'}|{m}|{s}" for (a, b, m, s) in missing_all))
