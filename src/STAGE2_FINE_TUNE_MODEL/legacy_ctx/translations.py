"""Nhập chương, ghép bản dịch và nhập kết quả model."""

import json
import os
from collections import Counter, defaultdict
from .runtime import AC, PT, QA, TQ, utcnow
from .common import blank, sha, write_csv
from .catalog import Session, World
from .context import build_context
from .exports import unknown_names


def cmd_ingest(db, source, target=None, chapters=None, target_start_at=None, out_dir="out", overwrite=False,
               line_paragraphs=False):
    """Nhập chương KHÔNG cần gán nhãn: tách đoạn, làm sạch, đoán mode, ghép với bản dịch (nếu có), ghi DB.
    source/target có thể chứa nhiều chương. Chương đã gán nhãn tay không bao giờ bị ghi đè."""
    os.makedirs(out_dir, exist_ok=True)
    w0 = World(db)
    s = Session(db)
    AC.KNOWN_CHARS[:] = [r["Name"] for r in w0.chars.values() if r["CharacterKind"] == "person"] or AC.KNOWN_CHARS
    AC.GROUPS[:] = [r["Name"] for r in w0.chars.values() if r["CharacterKind"] == "group"] or AC.GROUPS
    rows, titles, stats, notes = AC.build_rows(source, target, chapters, target_start_at, line_paragraphs)
    if not rows and not line_paragraphs:
        rows, titles, stats, notes = AC.build_rows(source, target, chapters, target_start_at, True)
        if rows:
            line_paragraphs = True
            print("  ! Không thấy dòng trống giữa các đoạn: đã tự chuyển sang chế độ MỖI DÒNG LÀ MỘT ĐOẠN (--line-paragraphs).")
    if not rows:
        raise SystemExit("Không đọc được chương nào: tiêu đề chương phải nằm trên một dòng riêng, dạng "
                         "'Chapter N' hoặc 'Chapter N: Tên'.")
    by = defaultdict(list)
    for r in rows:
        by[r["chapter"]].append(r)
    now = utcnow()
    ins, per, skipped, changed = Counter(), [], [], []
    all_src = []
    for ch in sorted(by):
        old = w0.paras.get(ch, [])
        if any(p["lab"] for p in old):
            skipped.append(ch)
            continue
        chap_id = s.chapter(ch)
        if titles.get(ch):
            db.x(f"UPDATE {db.t('Chapters')} SET Title = ? WHERE ChapterId = ? "
                 f"AND (Title IS NULL OR Title LIKE 'Chapter %')", [titles[ch], chap_id])
        oldmap = {p["para"]: p for p in old}
        conf, n_tgt, risky = Counter(), 0, 0
        for r in by[ch]:
            tgt = r["target_vi"] if r["target_vi"] and not r["target_vi"].startswith("(gộp") else None
            h = sha(r["source_en"])
            if r["para"] in oldmap and sha(oldmap[r["para"]]["source"]) != h:
                changed.append((ch, r["para"]))
            values = {"ChapterId": chap_id, "ChapterNumber": ch, "SourceEN": r["source_en"], "SourceHash": h,
                      "Mode": AC.guess_mode(r["source_en"]), "SceneBreak": int(bool(r["scene_break"])),
                      "AlignConf": r["conf"], "Flags": (";".join(r["flags"]) or None)}
            values.pop("ChapterNumber")           # là một phần của khoá
            if tgt is not None:
                values["TargetVI"] = tgt
                n_tgt += 1
            elif overwrite:
                values["TargetVI"] = None
            _, how = db.upsert("ChapterParagraphs", {"BookId": s.book_id, "ChapterNumber": ch, "ParaIndex": r["para"]},
                               values, "ParagraphId", insert_only={"IsConfirmed": 0, "LabelMode": "none",
                                                                   "UpdatedAt": now})
            ins[how] += 1
            conf[r["conf"]] += 1
            risky += any(f.startswith("check:") or f == "unbalanced_quotes" for f in r["flags"])
            all_src.append(r["source_en"])
        per.append((ch, len(by[ch]), n_tgt, dict(conf), risky))
    db.commit()
    unk = unknown_names(w0, all_src)
    if unk:
        write_csv(os.path.join(out_dir, "unknown_names.csv"),
                  [{"name": n, "count": c, "example": e} for n, c, e in unk], ["name", "count", "example"])
    rep = ["# Báo cáo ingest", "",
           f"- Nhập {len(per)} chương, {sum(p[1] for p in per)} đoạn "
           f"(thêm {ins['inserted']}, cập nhật {ins['updated']}, không đổi {ins['unchanged']})",
           f"- Độ tin cậy ghép: high {stats['high']}, mid {stats['mid']}, low {stats['low']}; "
           f"không có bản dịch {stats['no_target']}; thiếu dịch {stats['target_missing']}; "
           f"dịch không có nguồn {stats['source_missing']}; gộp {stats['merge_2_1'] + stats['merge_1_2']}"]
    if skipped:
        rep.append(f"- Bỏ qua chương đã gán nhãn tay: {sorted(skipped)}")
    if changed:
        rep.append(f"- CẢNH BÁO: nội dung gốc đổi ở {len(changed)} đoạn {changed[:6]}: bản nháp/bản dịch cũ của "
                   f"các đoạn này có thể không còn khớp")
    longp = Counter(r["chapter"] for r in rows if len(r["source_en"]) > 2500)
    if longp:
        rep.append("- CẢNH BÁO: có đoạn gốc dài > 2.500 ký tự ở chương " + ", ".join(f"{c} ({n} đoạn)" for c, n in sorted(longp.items()))
                   + ". Có thể văn bản dán chỉ cách đoạn bằng MỘT xuống dòng: chạy lại với --line-paragraphs.")
    rep += ["", "## Chương cần để mắt (ghép kém, thiếu dịch, hoặc nhiều chỗ cần sửa tay)", ""]
    bad = [p for p in per if p[3].get("low", 0) + p[3].get("none", 0) > 0 and target is not None]
    for ch, n, nt, cf, risky in bad:
        rep.append(f"- Chương {ch}: {n} đoạn, có dịch {nt}, ghép {cf}, cần xem {risky}")
    if not bad:
        rep.append("(không có)")
    if notes:
        rep += ["", "## Ghi chú"] + [f"- {x}" for x in notes[:40]]
    if unk:
        rep += ["", "## Tên riêng chưa có trong DB (gợi ý, không chặn)"] + [f"- {n} ×{c}" for n, c, _ in unk]
    rp = os.path.join(out_dir, "ingest_report.md")
    open(rp, "w", encoding="utf-8").write("\n".join(rep) + "\n")
    print("\n".join(rep[:6]) + f"\n  chi tiết: {rp}")


def cmd_merge(db, chapters, out_dir="out"):
    """Ghép bản dịch (đã duyệt, nếu không thì bản nháp) thành file TXT để đọc. Mỗi chương hai bản:
    chNNN_vi.txt (sạch) và chNNN_vi_numbered.txt (có [chương-đoạn] để báo lỗi)."""
    w = World(db)
    s = Session(db)
    d = os.path.join(out_dir, "reading")
    os.makedirs(d, exist_ok=True)
    titles = {r["ChapterNumber"]: r["Title"] for r in
              db.q(f"SELECT ChapterNumber, Title FROM {db.t('Chapters')} WHERE BookId = ?", [s.book_id])}
    chs = sorted(chapters or w.paras)
    all_clean, all_num = [], []
    for ch in chs:
        ps = w.paras.get(ch)
        if not ps:
            print(f"  ! chương {ch} chưa có trong DB")
            continue
        clean, num, missing = [], [], 0
        for p in ps:
            text = p["target"] if not blank(p["target"]) else (p["draft"] if not blank(p["draft"]) else None)
            if text is None:
                text = f"[CHƯA DỊCH] {p['source']}"
                missing += 1
            if p["brk"] and p["para"] > 1:
                clean.append("* * *")
                num.append("* * *")
            clean.append(text)
            num.append(f"[{ch}-{p['para']}] {text}")
        t = titles.get(ch)
        head = f"Chương {ch}: {t}" if t and not str(t).startswith("Chapter ") else f"Chương {ch}"
        for name, body in ((f"ch{ch:03d}_vi.txt", clean), (f"ch{ch:03d}_vi_numbered.txt", num)):
            with open(os.path.join(d, name), "w", encoding="utf-8") as f:
                f.write(head + "\n\n" + "\n\n".join(body) + "\n")
        all_clean += [head, ""] + clean + [""]
        all_num += [head, ""] + num + [""]
        print(f"  Chương {ch}: {len(ps)} đoạn" + (f", {missing} đoạn CHƯA DỊCH" if missing else ""))
    if len(chs) > 1 and all_clean:
        tag = f"ch{chs[0]:03d}-{chs[-1]:03d}"
        open(os.path.join(d, f"{tag}_vi.txt"), "w", encoding="utf-8").write("\n\n".join(all_clean) + "\n")
        open(os.path.join(d, f"{tag}_vi_numbered.txt"), "w", encoding="utf-8").write("\n\n".join(all_num) + "\n")
    print(f"Đã ghi file đọc vào {d}")

def _norm_para(t):
    return " ".join((t or "").split())


def cmd_import_translated(db, path, out_dir="out", strict=False, dry_run=False, overwrite_reviewed=False):
    """Nhập translated_chunks.jsonl (Notebook Inference) vào TranslationChunks + ChapterParagraphs.DraftVI.
    Đây là cổng chặn CUỐI: kiểm lại hash nguồn, cấu trúc đoạn, và xưng hô/thuật ngữ theo rule trong DB.
    Bản nháp KHÔNG BAO GIỜ ghi vào TargetVI (bản dịch đã duyệt dùng để train)."""
    os.makedirs(out_dir, exist_ok=True)
    w = World(db)
    s = Session(db)
    latest, bad_lines = {}, 0
    with open(path, encoding="utf-8-sig") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                r = json.loads(line)
                latest[r["chunk_key"]] = r          # bản ghi cuối cùng của mỗi chunk thắng
            except (json.JSONDecodeError, KeyError):
                bad_lines += 1
    if not latest:
        raise SystemExit("File không có bản ghi hợp lệ nào.")
    vers = {r.get("template_version") for r in latest.values()}
    if vers != {PT.TEMPLATE_VERSION}:
        raise SystemExit(f"template_version trong file {sorted(map(str, vers))} khác prompt_template hiện tại "
                         f"({PT.TEMPLATE_VERSION}). Dịch lại bằng adapter/template đúng.")
    terms = [{"src": g["SourceTerm"], "vi": g["TargetTerm"], "rx": g["rx"]} for g in w.glossary]
    now = utcnow()
    accepted, rejects = [], []
    for key, r in sorted(latest.items(), key=lambda kv: (kv[1]["chapter"], kv[1]["para_start"])):
        why = []
        ch, a, b = r["chapter"], r["para_start"], r["para_end"]
        ps = [p for p in w.paras.get(ch, []) if a <= p["para"] < b]
        if r.get("status") == "failed":
            why.append(f"model báo failed ({','.join(r.get('flags') or [])})")
        if len(ps) != b - a:
            why.append("DB không có đủ đoạn gốc của chunk này")
        else:
            if sha("\n".join(p["source"] for p in ps)) != r["source_hash"]:
                why.append("source_hash lệch: bản gốc đã đổi từ lúc export")
            got = r.get("paras") or []
            if [x["para"] for x in got] != [p["para"] for p in ps] or \
                    [x["id"] for x in got] != [f"P{i}" for i in range(1, len(ps) + 1)]:
                why.append("danh sách đoạn dịch không khớp DB")
            if r.get("chunk_index") is None:
                why.append("thiếu chunk_index (file từ phiên bản export cũ)")
        flags, det = [], {}
        if not why:
            texts = [_norm_para(x["text"]) for x in r["paras"]]
            rules, ctx_u = [], None
            for p in ps:
                if p["mode"] not in ("speech", "thought"):
                    rules.append(None)
                elif p["lab"] and p["spk_id"]:
                    rule = w.resolve_rule(p["spk_id"], p["lst_id"], p["mode"], p["state"], p["pos"])
                    rules.append({"self": rule["SelfPronoun"], "address": rule["AddressPronoun"],
                                  "refer": rule["ReferPronoun"]} if rule else None)
                else:                               # đoạn không nhãn: hợp mọi rule ứng viên của chunk
                    if ctx_u is None:
                        ctx_u, _ = build_context(w, ps, labeled=False)
                    rules.append(QA.union_rule(ctx_u["pronouns"]))
            flags, det = TQ.check_chunk([p["source"] for p in ps], texts, [p["mode"] for p in ps], rules, terms)
            hard, soft = TQ.split_flags(flags)
            if hard:
                why.append("QA cứng: " + ", ".join(hard))
            elif strict and soft:
                why.append("--strict, cờ mềm: " + ", ".join(soft))
        if why:
            rejects.append({"chunk_key": key, "reasons": why})
        else:
            accepted.append((r, ps, [_norm_para(x["text"]) for x in r["paras"]], flags, det))

    stat, soft_list, jobs = Counter(), [], defaultdict(lambda: Counter())
    if not dry_run:
        for r, ps, texts, flags, det in accepted:
            ch = r["chapter"]
            chap_id = s.chapter(ch)
            idx = int(r["chunk_index"])
            old = db.q(f"SELECT ChunkId, IsReviewed FROM {db.t('TranslationChunks')} WHERE ChapterId = ? "
                       f"AND ChunkIndex = ?", [chap_id, idx])
            if old and old[0]["IsReviewed"] and not overwrite_reviewed:
                rejects.append({"chunk_key": r["chunk_key"],
                                "reasons": ["chunk đã được review (IsReviewed=1); dùng --overwrite-reviewed để ghi đè"]})
                stat["skipped_reviewed"] += 1
                continue
            m = r.get("model") or {}
            mv = db.q(f"SELECT ModelVersionId FROM {db.t('ModelVersions')} WHERE AdapterPath = ?",
                      [m.get("adapter_path")]) if m.get("adapter_path") else []
            job = r.get("job_id")
            if job is not None and not db.q(f"SELECT JobId FROM {db.t('TranslationJobs')} WHERE JobId = ?", [job]):
                job = None
            _, how = db.upsert("TranslationChunks", {"ChapterId": chap_id, "ChunkIndex": idx},
                               {"SourceEN": "\n\n".join(p["source"] for p in ps),
                                "TargetVI": "\n\n".join(texts), "SourceHash": r["source_hash"],
                                "ContextHash": r["context_hash"],
                                "ModelName": f"{m.get('base_model', '')}+{m.get('run_name', '')}"[:100] or None,
                                "InputTokens": r.get("input_tokens"), "OutputTokens": r.get("output_tokens"),
                                "UpdatedAt": now, "LastJobId": job, "ParaStart": r["para_start"],
                                "ParaEnd": r["para_end"], "TemplateVersion": r["template_version"],
                                "ModelVersionId": mv[0]["ModelVersionId"] if mv else None,
                                "QaFlags": (",".join(flags))[:200] or None}, "ChunkId",
                               insert_only={"IsReviewed": 0, "CreatedAt": now})
            for p, t in zip(ps, texts):
                if p.get("draft") != t:
                    db.x(f"UPDATE {db.t('ChapterParagraphs')} SET DraftVI = ?, UpdatedAt = ? WHERE BookId = ? "
                         f"AND ChapterNumber = ? AND ParaIndex = ?", [t, now, s.book_id, ch, p["para"]])
            stat[how] += 1
            stat["flagged" if flags else "clean"] += 1
            if flags:
                soft_list.append((r["chunk_key"], flags, det))
            if job is not None:
                jobs[job]["ok"] += 1
        # cập nhật job và trạng thái chương
        for jid, c in jobs.items():
            row = db.q(f"SELECT ChunkCount FROM {db.t('TranslationJobs')} WHERE JobId = ?", [jid])[0]
            n_rej = sum(1 for x in rejects if latest[x["chunk_key"]].get("job_id") == jid)
            full = (row["ChunkCount"] or 0) <= c["ok"] and n_rej == 0
            db.x(f"UPDATE {db.t('TranslationJobs')} SET JobStatus = ?, ResultFile = ?, FailedCount = ?, "
                 f"ImportedAt = ?, Notes = ? WHERE JobId = ?",
                 ["imported" if full else "partial", os.path.basename(path), n_rej, now,
                  f"nhập {c['ok']}/{row['ChunkCount']} chunk, từ chối {n_rej}", jid])
        for ch in sorted({r["chapter"] for r, *_ in accepted}):
            ps_all = World(db).paras[ch]
            if all(not blank(p["draft"]) or not blank(p["target"]) for p in ps_all):
                db.x(f"UPDATE {db.t('Chapters')} SET ChapterStatus = 'translated', TranslatedAt = ? "
                     f"WHERE ChapterId = ? AND ChapterStatus IN ('new', 'annotated', 'translating')",
                     [now, s.chapter(ch)])
        db.commit()
    else:
        for r, ps, texts, flags, det in accepted:
            stat["flagged" if flags else "clean"] += 1
            if flags:
                soft_list.append((r["chunk_key"], flags, det))

    # đoạn còn thiếu bản dịch (nháp hoặc duyệt) ở các chương liên quan
    gaps = []
    for ch in sorted({r["chapter"] for r in latest.values()}):
        miss = [p["para"] for p in World(db).paras.get(ch, []) if blank(p["draft"]) and blank(p["target"])] \
            if not dry_run else []
        if miss:
            runs, st = [], miss[0]
            for x, y in zip(miss, miss[1:] + [None]):
                if y != x + 1:
                    runs.append(f"{st}-{x}" if st != x else str(st))
                    st = y
            gaps.append((ch, runs))
    rep = ["# Báo cáo import-translated" + (" (DRY RUN: chưa ghi gì)" if dry_run else ""), "",
           f"- File: {path} ({len(latest)} chunk, {bad_lines} dòng hỏng bị bỏ)",
           f"- Chấp nhận: {len(accepted)} (sạch {stat['clean']}, có cờ mềm {stat['flagged']}); "
           f"từ chối: {len(rejects)}",
           f"- Ghi DB: thêm {stat['inserted']}, cập nhật {stat['updated']}, không đổi {stat['unchanged']}", ""]
    if rejects:
        rep.append("## Chunk bị TỪ CHỐI (không vào DB; dịch lại các chunk này)")
        rep += [f"- {x['chunk_key']}: {'; '.join(x['reasons'])}" for x in rejects]
        rep.append("")
    if soft_list:
        rep.append("## Chunk đã nhập nhưng có cờ mềm (xem lại ở Stage 4)")
        for key, fl, det in soft_list:
            rep.append(f"- {key}: {', '.join(fl)}")
            for f, items in det.items():
                rep.append(f"  - {f}: {json.dumps(items[:3], ensure_ascii=False)}")
        rep.append("")
    if gaps:
        rep.append("## Đoạn CHƯA có bản dịch (chưa dịch hoặc bị từ chối)")
        rep += [f"- Chương {ch}: đoạn {', '.join(runs)}" for ch, runs in gaps]
    rp = os.path.join(out_dir, "import_translated_report.md")
    open(rp, "w", encoding="utf-8").write("\n".join(rep) + "\n")
    print("\n".join(rep[:6]) + f"\n  chi tiết: {rp}")
    if rejects:
        print(f"  ! {len(rejects)} chunk bị từ chối: xem báo cáo, rồi dịch lại (xóa dòng của chunk đó trong "
              f"translated_chunks.jsonl hoặc để notebook tự dịch lại các chunk 'failed').")
