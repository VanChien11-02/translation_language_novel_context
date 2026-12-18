"""Đọc ghi Excel duyệt và kiểm tra điều kiện học lại."""

import os
import re
from collections import Counter
from .runtime import AC, C, QA, utcnow
from .common import blank, nz, parse_chapters
from .catalog import Session, World
from .context import build_context, chunk_paras
from .translations import _norm_para


ERROR_TYPES = ["pronoun", "emotion", "terminology", "meaning", "style", "missing", "other"]


def read_val_chapters(seed_dir=None):
    """Tập val CỐ ĐỊNH: seed/val_chapters.txt (ví dụ '10-12'); dòng bắt đầu bằng # là ghi chú."""
    p = os.path.join(seed_dir or C.SEED_DIR, "val_chapters.txt")
    if not os.path.exists(p):
        return []
    txt = ",".join(l.split("#")[0].strip().replace(" ", ",") for l in open(p, encoding="utf-8-sig").read().splitlines())
    return sorted(parse_chapters(txt) or [])


def parse_refs(text):
    """'101-57, [101-60:63], 103-12' -> [(chương, đoạn đầu, đoạn cuối)]. Dạng dán thẳng từ file có số đoạn."""
    out = []
    for tok in re.split(r"[,\s;]+", text or ""):
        tok = tok.strip().strip("[]")
        if not tok:
            continue
        m = re.fullmatch(r"(\d+)-(\d+)(?::(\d+))?", tok)
        if not m:
            raise SystemExit(f"Không hiểu '{tok}': dạng đúng là 101-57 hoặc 101-57:60 (chương-đoạn[:đoạn cuối])")
        ch, a = int(m.group(1)), int(m.group(2))
        b = int(m.group(3)) if m.group(3) else a
        out.append((ch, min(a, b), max(a, b)))
    return out


def _pron_set(t):
    return {m.group(1).lower() for m in QA.PRON_RX.finditer(t or "")} - QA.IGNORE


def _rule_hints(pron_lines, draft):
    """Gợi ý khi gán nhãn: rule ứng viên nào bao trùm mọi đại từ trong bản nháp."""
    toks = _pron_set(draft)
    if not toks:
        return ""
    hits = []
    for l in pron_lines:
        if l["speaker"] == C.NARRATOR:
            continue
        if toks <= QA.allowed_tokens(l.get("self"), l.get("address"), l.get("refer")):
            hits.append(f"{l['speaker']}→{l['listener'] or '*'}[{l['state']}]")
    return "; ".join(hits[:3]) if hits else "(đại từ trong bản nháp không khớp rule nào)"


def cmd_review_export(db, refs_text, out_dir="out"):
    """Xuất sheet review cho các CHUNK chứa những đoạn bạn báo sai. Bản dịch điền sẵn bằng bản nháp (bạn chỉ sửa chỗ
    sai); nhãn người nói/người nghe/trạng thái điền sẵn bằng luật đơn giản (ô vàng) để bạn sửa nhanh."""
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment
    from openpyxl.worksheet.datavalidation import DataValidation
    from openpyxl.utils import get_column_letter
    w = World(db)
    s = Session(db)
    refs = parse_refs(refs_text)
    if not refs:
        raise SystemExit('Chưa có đoạn nào. Ví dụ: --refs "101-57,101-60:63"')
    cache, flagged, chunks, warns = {}, set(), {}, []
    for ch, a, b in refs:
        ps = w.paras.get(ch)
        if not ps:
            warns.append(f"Chương {ch} chưa có trong DB")
            continue
        if ch not in cache:
            cache[ch] = chunk_paras(ps, w.cuts.get(ch, set()), C.CHUNK_MAX_PARAS, C.CHUNK_MAX_CHARS, 0)
        for para in range(a, b + 1):
            c = next((c for c in cache[ch] if c[0]["para"] <= para <= c[-1]["para"]), None)
            if c is None:
                warns.append(f"Không có đoạn {ch}-{para}")
                continue
            flagged.add((ch, para))
            chunks[(ch, c[0]["para"], c[-1]["para"])] = c
    if not chunks:
        raise SystemExit("Không tìm thấy đoạn nào trong DB. " + "; ".join(warns[:3]))
    persons = [r["Name"] for r in w.chars.values() if r["CharacterKind"] == "person"]
    AC.KNOWN_CHARS[:] = persons or AC.KNOWN_CHARS
    guess = {}
    for ch in {k[0] for k in chunks}:
        rows = [{"source_en": p["source"]} for p in w.paras[ch]]
        AC.guess_labels(rows)
        for p, r in zip(w.paras[ch], rows):
            guess[(ch, p["para"])] = r
    qa = {}
    for r in db.q(f"SELECT c.ChapterNumber, t.ParaStart, t.QaFlags FROM {db.t('TranslationChunks')} t "
                  f"JOIN {db.t('Chapters')} c ON c.ChapterId = t.ChapterId WHERE c.BookId = ?", [s.book_id]):
        qa[(r["ChapterNumber"], r["ParaStart"])] = r["QaFlags"] or ""
    out_rows = []
    for key in sorted(chunks):
        c = chunks[key]
        ctx_u, _ = build_context(w, c, labeled=False)
        for p in c:
            g = guess[(p["chapter"], p["para"])]
            if p["lab"]:
                spk, lst, st = p["spk"] or "", p["lst"] or "", p["state"] or "normal"
            else:
                spk, lst, st = g.get("speaker") or "", g.get("listener") or "", "normal"
            draft = p["draft"] or ""
            tgt = p["target"] if not blank(p["target"]) else draft
            out_rows.append(dict(
                chunk=f"{key[0]}:{key[1]}-{key[2] + 1}", chapter=p["chapter"], para=p["para"],
                flagged="Y" if (p["chapter"], p["para"]) in flagged else "", mode=p["mode"], speaker=spk,
                listener=lst, state=st, confirmed="", error_type="", draft_vi=draft, target_vi=tgt,
                source_en=p["source"], qa=qa.get((key[0], key[1]), ""),
                hint=_rule_hints(ctx_u["pronouns"], draft or tgt) if p["mode"] in ("speech", "thought") else "",
                note="", guessed=not p["lab"]))
    F = "Arial"
    wb = Workbook()
    ws = wb.active
    ws.title = "Review"
    lst_ws = wb.create_sheet("Lists")
    guide = wb.create_sheet("Hướng dẫn", 0)
    cols = ["chunk", "chapter", "para", "flagged", "mode", "speaker", "listener", "state", "confirmed",
            "error_type", "draft_vi", "target_vi", "source_en", "qa_flags", "rule_hint", "note"]
    ws.append(cols)
    for i in range(1, len(cols) + 1):
        c = ws.cell(1, i)
        c.font = Font(name=F, bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="3C3489")
    yellow, red = PatternFill("solid", fgColor="FFF2CC"), PatternFill("solid", fgColor="F8D7DA")
    for r in out_rows:
        ws.append([r["chunk"], r["chapter"], r["para"], r["flagged"], r["mode"], r["speaker"], r["listener"],
                   r["state"], r["confirmed"], r["error_type"], r["draft_vi"], r["target_vi"], r["source_en"],
                   r["qa"], r["hint"], r["note"]])
    for k, wd in zip("ABCDEFGHIJKLMNOP", [12, 8, 6, 8, 10, 14, 14, 11, 10, 12, 50, 50, 50, 16, 28, 20]):
        ws.column_dimensions[k].width = wd
    for row, r in zip(ws.iter_rows(min_row=2), out_rows):
        for cell in row:
            cell.font = Font(name=F, size=10)
            cell.alignment = Alignment(wrap_text=True, vertical="top")
        if r["flagged"]:
            row[2].fill = red
            row[3].fill = red
            row[11].fill = red
        if r["guessed"]:
            for idx in (4, 5, 6, 7):
                row[idx].fill = yellow
    ws.freeze_panes = "E2"
    lists = {"A": ["speech", "thought", "narration", "system", "sfx"],
             "B": ["Narrator"] + persons + [r["Name"] for r in w.chars.values() if r["CharacterKind"] == "group"],
             "C": persons + [r["Name"] for r in w.chars.values() if r["CharacterKind"] == "group"],
             "D": C.STATES, "E": ERROR_TYPES, "F": ["Y"]}
    for col, vals in lists.items():
        for i, v in enumerate(vals, start=1):
            lst_ws[f"{col}{i}"] = v
    last = ws.max_row
    for col, lcol, n in (("E", "A", 5), ("F", "B", len(lists["B"])), ("G", "C", len(lists["C"])),
                         ("H", "D", len(C.STATES)), ("J", "E", len(ERROR_TYPES)), ("I", "F", 1)):
        dv = DataValidation(type="list", formula1=f"=Lists!${lcol}$1:${lcol}${n}", allow_blank=True,
                            showErrorMessage=False)
        ws.add_data_validation(dv)
        dv.add(f"{col}2:{col}{last}")
    for row in [
        ["Sheet review Stage 4"], [""],
        ["Mỗi dòng là một đoạn của chunk chứa đoạn bạn báo sai (dòng đỏ = đoạn bạn báo)."],
        ["target_vi", "Điền sẵn bằng bản nháp. SỬA ở đây thành bản đúng. Dòng không sai: để nguyên."],
        ["speaker / listener / state", "Nhãn (ô vàng là ĐOÁN, hãy kiểm). Cần đủ nhãn cho mọi đoạn thoại/suy nghĩ của chunk để chunk "
                                       "được dùng làm mẫu có nhãn; bỏ trống thì chunk chỉ dùng làm mẫu không nhãn."],
        ["error_type", "Loại lỗi (tuỳ chọn): pronoun, emotion, terminology, meaning, style, missing, other."],
        ["rule_hint", "Gợi ý: rule ứng viên nào bao trùm đại từ trong bản nháp (để bạn đoán nhanh người nói)."],
        ["confirmed", "Gõ Y cho MỌI dòng của chunk bạn đã xem (kể cả dòng không sửa). Chỉ dòng Y được nhập."],
        ["Không sửa", "chunk, chapter, para, flagged, source_en, draft_vi."],
    ]:
        guide.append(row)
    guide.column_dimensions["A"].width = 26
    guide.column_dimensions["B"].width = 100
    for g_row in guide.iter_rows():
        for c in g_row:
            c.font = Font(name=F, size=10)
    guide["A1"].font = Font(name=F, size=13, bold=True)
    d = os.path.join(out_dir, "review")
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, f"review_{utcnow().replace(' ', '_').replace(':', '')}.xlsx")
    wb.save(path)
    print(f"Đã xuất {len(chunks)} chunk, {len(out_rows)} dòng ({len(flagged)} đoạn bạn báo) -> {path}")
    for x in warns[:10]:
        print("  !", x)
    return path


def cmd_review_import(db, path, out_dir="out", force=False):
    """Nhập sheet review: bản dịch đã sửa -> TargetVI (gold), nhãn -> ChapterParagraphs, khác biệt -> TranslationCorrections,
    chunk đã đủ -> IsReviewed. Bản dịch gold này mới được dùng làm dữ liệu train."""
    from openpyxl import load_workbook
    ws = load_workbook(path, data_only=True)["Review"]
    hdr = [str(c.value).strip() if c.value is not None else "" for c in ws[1]]
    need = ["chunk", "chapter", "para", "mode", "speaker", "listener", "state", "confirmed", "error_type",
            "draft_vi", "target_vi", "source_en", "note"]
    miss = [c for c in need if c not in hdr]
    if miss:
        raise SystemExit(f"Sheet thiếu cột: {miss}")
    w = World(db)
    s = Session(db)
    rows, errors, warns = [], [], []
    for i, r in enumerate(ws.iter_rows(min_row=2, values_only=True), start=2):
        d = dict(zip(hdr, r))
        if str(d.get("confirmed") or "").strip().upper() != "Y":
            continue
        loc = f"dòng {i}"
        try:
            ch, pa = int(d["chapter"]), int(d["para"])
        except (TypeError, ValueError):
            errors.append(f"{loc}: chapter/para không phải số")
            continue
        p = w.pmap.get((ch, pa))
        if p is None:
            errors.append(f"{loc}: đoạn {ch}-{pa} không có trong DB")
            continue
        if " ".join((d.get("source_en") or "").split()) != " ".join(p["source"].split()):
            errors.append(f"{loc} ({ch}-{pa}): source_en khác DB (bản gốc đã đổi sau khi xuất sheet)")
            continue
        mode = (nz(d["mode"]) or "").lower()
        if mode not in C.MODES:
            errors.append(f"{loc} ({ch}-{pa}): mode '{d['mode']}' không hợp lệ")
            continue
        tgt = _norm_para(d.get("target_vi"))
        if not tgt:
            errors.append(f"{loc} ({ch}-{pa}): target_vi trống")
            continue
        et = (nz(d.get("error_type")) or "").lower() or None
        if et and et not in ERROR_TYPES:
            warns.append(f"{loc}: error_type '{et}' lạ, đã bỏ")
            et = None
        st = nz(d.get("state"))
        if st and st not in C.STATES:
            warns.append(f"{loc}: state lạ '{st}'")
        rows.append(dict(ch=ch, pa=pa, mode=mode, spk=nz(d.get("speaker")), lst=nz(d.get("listener")), state=st,
                         tgt=tgt, draft=_norm_para(d.get("draft_vi")), et=et, note=nz(d.get("note")),
                         chunk=str(d.get("chunk") or "")))
    if errors and not force:
        print("LỖI (chưa ghi gì vào DB):")
        for e in errors[:40]:
            print("  -", e)
        raise SystemExit(f"{len(errors)} lỗi. Sửa sheet rồi chạy lại (hoặc --force để bỏ qua các dòng lỗi).")
    now = utcnow()
    val = set(read_val_chapters())
    stat, by_type = Counter(), Counter()
    chunk_keys = {}
    for r in rows:
        p = w.pmap[(r["ch"], r["pa"])]
        full = r["mode"] not in ("speech", "thought") or bool(r["spk"])
        spk = s.character(r["spk"], r["ch"]) if r["spk"] else None
        lst = s.character(r["lst"], r["ch"]) if r["lst"] else None
        db.x(f"UPDATE {db.t('ChapterParagraphs')} SET TargetVI = ?, Mode = ?, SpeakerId = ?, ListenerId = ?, "
             f"SceneState = ?, IsConfirmed = ?, LabelMode = ?, AlignConf = 'review', UpdatedAt = ? "
             f"WHERE BookId = ? AND ChapterNumber = ? AND ParaIndex = ?",
             [r["tgt"], r["mode"], spk, lst, r["state"] if full else None, int(full), "full" if full else "none",
              now, s.book_id, r["ch"], r["pa"]])
        stat["labeled" if full else "unlabeled"] += 1
        pid = db.q(f"SELECT ParagraphId FROM {db.t('ChapterParagraphs')} WHERE BookId = ? AND ChapterNumber = ? "
                   f"AND ParaIndex = ?", [s.book_id, r["ch"], r["pa"]])[0]["ParagraphId"]
        if r["draft"] and r["draft"] != r["tgt"]:
            et = r["et"] or ("pronoun" if _pron_set(r["draft"]) != _pron_set(r["tgt"]) else "other")
            if not db.q(f"SELECT CorrectionId FROM {db.t('TranslationCorrections')} WHERE ParagraphId = ? "
                        f"AND CorrectedVI = ?", [pid, r["tgt"]]):
                db.insert("TranslationCorrections", {"ParagraphId": pid, "DraftVI": r["draft"],
                                                     "CorrectedVI": r["tgt"], "ErrorType": et,
                                                     "CommentVI": r["note"], "IsApproved": 1, "CreatedAt": now},
                          "CorrectionId")
                stat["corrections"] += 1
                by_type[et] += 1
        m = re.fullmatch(r"(\d+):(\d+)-(\d+)", r["chunk"])
        if m:
            chunk_keys[(int(m.group(1)), int(m.group(2)), int(m.group(3)))] = True
    db.commit()
    w2 = World(db)
    reviewed, incomplete, train_ready = 0, [], Counter()
    for (ch, a, b) in sorted(chunk_keys):
        ps = [p for p in w2.paras.get(ch, []) if a <= p["para"] < b]
        if len(ps) == b - a and all(not blank(p["target"]) and p["align"] == "review" for p in ps):
            chap_id = s.chapter(ch)
            joined = "\n\n".join(_norm_para(p["target"]) for p in ps)
            row = db.q(f"SELECT ChunkId FROM {db.t('TranslationChunks')} WHERE ChapterId = ? AND ParaStart = ? "
                       f"AND ParaEnd = ?", [chap_id, a, b])
            if row:
                db.x(f"UPDATE {db.t('TranslationChunks')} SET IsReviewed = 1, TargetVI = ?, UpdatedAt = ? "
                     f"WHERE ChunkId = ?", [joined, now, row[0]["ChunkId"]])
            reviewed += 1
            train_ready["có nhãn" if all(p["lab"] for p in ps) else "không nhãn"] += 1
        else:
            incomplete.append(f"{ch}:{a}-{b}")
    db.commit()
    rep = ["# Báo cáo review-import", "",
           f"- Dòng nhập: {len(rows)} (có nhãn {stat['labeled']}, chưa đủ nhãn {stat['unlabeled']}); "
           f"sửa so với bản nháp: {stat['corrections']}",
           f"- Loại lỗi: {dict(by_type) or '(không có)'}",
           f"- Chunk đã review đủ: {reviewed} ({dict(train_ready)}); chunk CHƯA đủ dòng Y: {incomplete or '(không có)'}"]
    bad_val = sorted({r["ch"] for r in rows} & val)
    if bad_val:
        rep.append(f"- CẢNH BÁO: chương {bad_val} thuộc tập val cố định: sửa ở đây làm đổi tập đo; chương val không dùng để train.")
    if errors:
        rep.append(f"- Dòng lỗi bị bỏ (--force): {len(errors)}")
    rep += [f"- {x}" for x in warns[:20]]
    os.makedirs(out_dir, exist_ok=True)
    rp = os.path.join(out_dir, "review_import_report.md")
    open(rp, "w", encoding="utf-8").write("\n".join(rep) + "\n")
    print("\n".join(rep) + f"\n  chi tiết: {rp}")

def cmd_train_status(db):
    """Cho biết đã đủ chunk đã review để train lại chưa. Chỉ báo; bạn là người quyết định."""
    w = World(db)
    val = set(read_val_chapters())
    cur = db.q(f"SELECT ModelVersionId, AdapterPath, TemplateVersion, TrainExamples, CreatedAt FROM "
               f"{db.t('ModelVersions')} WHERE IsActive = 1")
    base = {"hand": 0, "auto": 0, "review": Counter()}
    for ch, ps in w.paras.items():
        if ch in val:
            continue
        for c in chunk_paras(ps, w.cuts.get(ch, set()), C.CHUNK_MAX_PARAS, C.CHUNK_MAX_CHARS, 0):
            if any(blank(p["target"]) for p in c):
                continue
            if all(p["align"] == "review" for p in c):
                base["review"]["có nhãn" if all(p["lab"] for p in c) else "không nhãn"] += 1
            elif all(p["lab"] for p in c):
                base["hand"] += 1
            else:
                base["auto"] += 1
    since = cur[0]["CreatedAt"] if cur else None
    new_q = (f"SELECT COUNT(*) AS n FROM {db.t('TranslationChunks')} WHERE IsReviewed = 1"
             + (" AND UpdatedAt > ?" if since else ""))
    new_n = db.q(new_q, [since] if since else [])[0]["n"]
    tot_n = db.q(f"SELECT COUNT(*) AS n FROM {db.t('TranslationChunks')} WHERE IsReviewed = 1")[0]["n"]
    need = C.RETRAIN_MIN_NEW_CHUNKS
    print(f"Tập val cố định: {sorted(val) or '(CHƯA CÓ: tạo seed/val_chapters.txt, ví dụ 10-12)'}")
    if cur:
        print(f"Adapter đang dùng: #{cur[0]['ModelVersionId']} ({cur[0]['TemplateVersion']}, "
              f"{cur[0]['TrainExamples']} mẫu, tạo {cur[0]['CreatedAt']})")
    else:
        print("Chưa có adapter nào đang dùng.")
    print(f"Chunk gold ngoài tập val: gán nhãn tay {base['hand']}, nhập tự động {base['auto']}, "
          f"review Stage 4 {dict(base['review']) or 0}")
    print(f"Chunk đã review (Stage 4): tổng {tot_n}; MỚI kể từ adapter đang dùng: {new_n} (ngưỡng gợi ý {need})")
    if new_n >= need:
        print("=> ĐỦ để cân nhắc train lại. Khi bạn muốn: `python -m src.STAGE2_FINE_TUNE_MODEL.legacy_ctx.cli export-train --out out` (val lấy từ "
              "seed/val_chapters.txt), upload drive_bundle, chạy notebook 01, rồi `import-model --activate`.")
    else:
        print(f"=> Chưa đủ (còn thiếu {need - new_n}). Bạn vẫn có thể train lại bất cứ lúc nào.")
