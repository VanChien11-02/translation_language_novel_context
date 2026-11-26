#!/usr/bin/env python3
"""
ctx.py - pipeline Stage 1.5 -> DB -> file train / pending_chunks

  python ctx.py init-db [--full]                DB trống: --full (sql/020). DB v2 sẵn có: patch (sql/001). SQLite: tạo schema chạy thử
  python ctx.py check-db                        kiểm tra bảng/cột cần thiết
  python ctx.py import-annotations FILE.xlsx    Excel đã gán nhãn -> ChapterParagraphs (+ Chapters, Characters)
  python ctx.py sync-seeds                      seed/*.csv|txt -> Characters, PronounRules, GlossaryTerms, ChapterScenes, StyleGuide
  python ctx.py build-context                   sinh ChapterScenes (khung), StoryEvents từ nhãn
  python ctx.py qa-rules                        đối chiếu bản dịch với PronounRules, liệt kê rule còn thiếu
  python ctx.py export-train --out DIR          xuất train.jsonl / val.jsonl (mức chunk, đúng template v1)
  python ctx.py import-model --file model_info.json [--activate]   ghi adapter vừa train vào ModelVersions
  python ctx.py import-translated --file translated_chunks.jsonl [--strict] [--dry-run]   bản dịch của model -> DB (nháp)
  python ctx.py export-pending --chapter N      xuất pending_chunks.json cho chương mới (đã gán nhãn, chưa dịch)
  python ctx.py all --xlsx FILE.xlsx            chạy tuần tự: import -> sync-seeds -> build-context -> qa-rules -> export-train

Thêm `--sqlite file.db` TRƯỚC tên lệnh để chạy thử trên SQLite thay vì SQL Server.
"""
import argparse
import csv
import hashlib
import json
import os
import random
import re
import sys
from collections import Counter, defaultdict

import config as C
import prompt_template as PT
import pronoun_qa as QA
import translation_qa as TQ
import align_clean as AC
from db import DB, utcnow

# --------------------------------------------------------------------------- tiện ích
def sha(s):
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def pos(ch, para):
    return int(ch) * 100000 + int(para)


def blank(v):
    return v is None or str(v).strip() == ""


def nz(v):
    return None if blank(v) else str(v).strip()


def read_csv(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = [{(k or "").strip(): (v or "").strip() for k, v in r.items()} for r in csv.DictReader(f)]
    return [r for r in rows if any(r.values())]


def write_csv(path, rows, fields):
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in fields})


def parse_names(label):
    return [x.strip() for x in str(label).split(",") if x.strip()]


def word_rx(term, flags=re.I):
    return re.compile(r"(?<![A-Za-z0-9])" + re.escape(term) + r"(?![A-Za-z0-9])", flags)


REQUIRED = {
    "Books": ["BookId", "BookKey", "Title", "StyleGuide"],
    "Chapters": ["ChapterId", "BookId", "ChapterNumber", "Title"],
    "Characters": ["CharacterId", "BookId", "Name", "Gender", "CharacterKind", "DisplayNameVI",
                   "ThirdPersonPronoun", "SpeechStyle"],
    "PronounRules": ["RuleId", "BookId", "SpeakerId", "ListenerId", "SceneState", "SelfPronoun", "AddressPronoun",
                     "IsConfirmed", "SpeechMode", "ReferPronoun", "StartChapter", "StartPara", "EndChapter", "EndPara"],
    "StoryEvents": ["EventId", "BookId", "ChapterId", "EventType", "ChapterNumber", "ParaIndex", "AffectsPronouns"],
    "StoryEventCharacters": ["EventId", "BookId", "CharacterId", "EffectState"],
    "GlossaryTerms": ["TermId", "BookId", "SourceTerm", "TargetTerm", "DoNotTranslate", "Variants"],
    "ChapterScenes": ["SceneId", "ChapterId", "SceneIndex", "StartPara", "EndPara", "Location", "Mood"],
    "ModelVersions": ["ModelVersionId", "BaseModel", "AdapterPath", "TemplateVersion", "TrainSetHash", "TrainExamples",
                      "Hyperparams", "EvalResult", "IsActive"],
    "TranslationJobs": ["JobId", "BookId", "ChapterId", "TemplateVersion", "JobStatus", "PendingFile", "ResultFile",
                        "ChunkCount", "FailedCount", "Notes", "ExportedAt", "ImportedAt"],
    "TranslationChunks": ["ChunkId", "ChapterId", "ChunkIndex", "SourceEN", "TargetVI", "SourceHash", "ContextHash",
                          "ModelName", "InputTokens", "OutputTokens", "UpdatedAt", "IsReviewed", "LastJobId",
                          "ParaStart", "ParaEnd", "TemplateVersion", "ModelVersionId", "QaFlags"],
    "TranslationCorrections": ["CorrectionId", "ChunkId", "ParagraphId", "DraftVI", "CorrectedVI", "ErrorType",
                               "CommentVI", "IsApproved", "CreatedAt"],
    "ChapterParagraphs": ["ParagraphId", "BookId", "ChapterNumber", "ParaIndex", "SourceEN", "TargetVI", "DraftVI", "Mode",
                          "SpeakerId", "ListenerId", "SceneState", "SceneBreak", "IsConfirmed", "LabelMode", "AlignConf",
                          "Flags"],
}


# --------------------------------------------------------------------------- kiểm tra DB
def cmd_check_db(db, quiet=False):
    bad = 0
    for t, cols in REQUIRED.items():
        have = db.columns(t)
        if not have:
            print(f"THIẾU BẢNG  {t}")
            bad += 1
            continue
        miss = [c for c in cols if c not in have]
        if miss:
            print(f"THIẾU CỘT   {t}: {', '.join(miss)}")
            bad += 1
    if bad:
        print("\n=> Chạy:  python ctx.py init-db   (SQL Server: sql/001_patch_v3.sql, nhớ backup trước)")
    elif not quiet:
        print("Schema đủ cho pipeline.")
    return bad


def cmd_init_db(db, full=False):
    if db.dialect == "sqlite":
        db.init_sqlite()
        print("Đã tạo schema SQLite (chạy thử).")
        return
    name = "020_schema_full_v3.sql" if full else "001_patch_v3.sql"
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sql", name)
    n = db.run_script(open(path, encoding="utf-8-sig").read())
    print(f"Đã chạy {n} batch từ sql/{name}")


# --------------------------------------------------------------------------- phiên làm việc
class Session:
    def __init__(self, db):
        self.db = db
        self.book_id = self._ensure_book()
        self._chars, self._chaps = {}, {}
        for r in db.q(f"SELECT CharacterId, Name FROM {db.t('Characters')} WHERE BookId = ?", [self.book_id]):
            self._chars[r["Name"]] = r["CharacterId"]
        for r in db.q(f"SELECT ChapterId, ChapterNumber FROM {db.t('Chapters')} WHERE BookId = ?", [self.book_id]):
            self._chaps[r["ChapterNumber"]] = r["ChapterId"]

    def _ensure_book(self):
        db = self.db
        r = db.q(f"SELECT BookId FROM {db.t('Books')} WHERE BookKey = ?", [C.BOOK_KEY])
        if r:
            return r[0]["BookId"]
        now = utcnow()
        return db.insert("Books", {"BookKey": C.BOOK_KEY, "Title": C.BOOK_TITLE, "StyleGuide": "",
                                   "CreatedAt": now, "OriginalLanguage": "en", "TargetLanguage": "vi",
                                   "BookStatus": "reading", "UpdatedAt": now}, "BookId")

    def chapter(self, n):
        if n not in self._chaps:
            now = utcnow()
            self._chaps[n] = self.db.insert("Chapters", {
                "BookId": self.book_id, "ChapterNumber": n, "Title": f"Chapter {n}", "ChapterStatus": "new",
                "CreatedAt": now, "UpdatedAt": now}, "ChapterId")
        return self._chaps[n]

    def character(self, label, chapter=None):
        """Trả về CharacterId cho nhãn (tự tạo nếu chưa có). 'Arona, Plana' => nhân vật nhóm."""
        if blank(label):
            return None
        names = parse_names(label)
        key = ", ".join(names)
        if len(names) > 1 or key in C.GROUP_NAMES:
            kind = "group"
            for n in names:
                if n not in C.GROUP_NAMES:
                    self.character(n, chapter)
        elif key == C.NARRATOR:
            kind = "narrator"
        else:
            kind = "person"
        if key not in self._chars:
            self._chars[key] = self.db.insert("Characters", {
                "BookId": self.book_id, "Name": key, "ReviewStatus": "suggested", "FirstSeenChapter": chapter,
                "CreatedAt": utcnow(), "CharacterKind": kind}, "CharacterId")
        return self._chars[key]


# --------------------------------------------------------------------------- 1. import Excel
def read_annotation_xlsx(path, sheet="Annotate"):
    from openpyxl import load_workbook
    wb = load_workbook(path, data_only=True)
    ws = wb[sheet] if sheet in wb.sheetnames else wb.worksheets[0]
    hdr = [str(c.value).strip() if c.value is not None else "" for c in ws[1]]
    need = ["chapter", "para", "mode", "speaker", "listener", "state", "confirmed", "scene_break", "source_en",
            "target_vi"]
    miss = [c for c in need if c not in hdr]
    if miss:
        raise SystemExit(f"Excel thiếu cột: {miss}")
    out = []
    for i, r in enumerate(ws.iter_rows(min_row=2, values_only=True), start=2):
        d = dict(zip(hdr, r))
        if all(v in (None, "") for v in d.values()):
            continue
        d["_row"] = i
        out.append(d)
    return out


def cmd_import_annotations(db, xlsx, sheet="Annotate", include_unconfirmed=False, force=False):
    rows = read_annotation_xlsx(xlsx, sheet)
    errors, warns, seen = [], [], set()
    clean = []
    skipped_unconf = 0
    for d in rows:
        loc = f"dòng Excel {d['_row']}"
        try:
            ch, pa = int(d["chapter"]), int(d["para"])
        except (TypeError, ValueError):
            errors.append(f"{loc}: chapter/para không phải số")
            continue
        mode = (nz(d["mode"]) or "").lower()
        if mode not in C.MODES:
            errors.append(f"{loc} (ch.{ch} đoạn {pa}): mode '{d['mode']}' không hợp lệ")
            continue
        if (ch, pa) in seen:
            errors.append(f"{loc}: trùng (chapter={ch}, para={pa})")
            continue
        seen.add((ch, pa))
        confirmed = str(d.get("confirmed") or "").strip().upper() == "Y"
        if not confirmed and not include_unconfirmed:
            skipped_unconf += 1
            continue
        speaker, listener, state = nz(d["speaker"]), nz(d["listener"]), nz(d["state"])
        if mode in ("speech", "thought") and not speaker:
            errors.append(f"{loc} (ch.{ch} đoạn {pa}): {mode} nhưng thiếu speaker")
            continue
        if state and state not in C.STATES:
            warns.append(f"ch.{ch} đoạn {pa}: state lạ '{state}' (thêm vào config.STATES nếu hợp lệ)")
        src = nz(d["source_en"])
        if not src:
            errors.append(f"{loc} (ch.{ch} đoạn {pa}): thiếu source_en")
            continue
        tgt = nz(d["target_vi"])
        if tgt and tgt.startswith("(gộp"):
            warns.append(f"ch.{ch} đoạn {pa}: target là '(gộp ...)': đoạn dịch bị gộp, cần xử lý tay")
        clean.append(dict(ch=ch, pa=pa, mode=mode, speaker=speaker, listener=listener, state=state, src=src, tgt=tgt,
                          brk=str(d.get("scene_break") or "").strip().upper() == "Y", conf=confirmed,
                          align=nz(d.get("align")), flags=nz(d.get("flags")), note=nz(d.get("note"))))
    by_ch = defaultdict(list)
    for r in clean:
        by_ch[r["ch"]].append(r["pa"])
    for ch, ps in by_ch.items():
        ps = sorted(ps)
        if ps != list(range(1, len(ps) + 1)):
            warns.append(f"ch.{ch}: chỉ số đoạn không liên tục 1..{len(ps)} (có thể do dòng chưa confirmed)")
    if errors and not force:
        print("LỖI (chưa ghi gì vào DB):")
        for e in errors[:50]:
            print("  -", e)
        raise SystemExit(f"{len(errors)} lỗi. Sửa Excel rồi chạy lại (hoặc --force để bỏ qua các dòng lỗi).")

    s = Session(db)
    stat = Counter()
    changed_src = []
    now = utcnow()
    for r in sorted(clean, key=lambda x: (x["ch"], x["pa"])):
        chap_id = s.chapter(r["ch"])
        spk = s.character(r["speaker"], r["ch"])
        lst = s.character(r["listener"], r["ch"])
        h = sha(r["src"])
        old = db.q(f"SELECT SourceHash FROM {db.t('ChapterParagraphs')} WHERE BookId = ? AND ChapterNumber = ? "
                   f"AND ParaIndex = ?", [s.book_id, r["ch"], r["pa"]])
        if old and old[0]["SourceHash"] != h:
            changed_src.append((r["ch"], r["pa"]))
        _, how = db.upsert("ChapterParagraphs",
                           {"BookId": s.book_id, "ChapterNumber": r["ch"], "ParaIndex": r["pa"]},
                           {"ChapterId": chap_id, "SourceEN": r["src"], "TargetVI": r["tgt"], "SourceHash": h,
                            "Mode": r["mode"], "SpeakerId": spk, "ListenerId": lst, "SceneState": r["state"],
                            "SceneBreak": int(r["brk"]), "IsConfirmed": int(r["conf"]),
                            "LabelMode": "full" if r["conf"] else "none", "AlignConf": r["align"],
                            "Flags": r["flags"], "Note": r["note"]}, "ParagraphId",
                           insert_only={"UpdatedAt": now})
        stat[how] += 1
    # đoạn có trong DB nhưng không còn trong Excel
    for ch in by_ch:
        have = {r["ParaIndex"] for r in db.q(f"SELECT ParaIndex FROM {db.t('ChapterParagraphs')} "
                                              f"WHERE BookId = ? AND ChapterNumber = ?", [s.book_id, ch])}
        gone = sorted(have - set(by_ch[ch]))
        if gone:
            warns.append(f"ch.{ch}: DB còn các đoạn {gone[:10]}{'...' if len(gone) > 10 else ''} không có trong Excel (không xóa)")
    db.commit()
    print(f"Import xong: thêm {stat['inserted']}, cập nhật {stat['updated']}, không đổi {stat['unchanged']}; "
          f"bỏ qua chưa confirmed: {skipped_unconf}; dòng lỗi bị bỏ: {len(errors)}")
    if changed_src:
        print(f"CẢNH BÁO: nội dung gốc đổi ở {len(changed_src)} đoạn {changed_src[:8]}: "
              f"nhãn/sự kiện/rule neo theo đoạn có thể đã lệch, hãy kiểm tra.")
    for w in warns[:30]:
        print("  !", w)
    if len(warns) > 30:
        print(f"  ... và {len(warns) - 30} cảnh báo khác")


# --------------------------------------------------------------------------- 2. seeds
def check_overlap(rows):
    """Không cho hai rule ĐÃ DUYỆT cùng (speaker, listener, mode, state) chồng khoảng hiệu lực."""
    groups = defaultdict(list)
    for r in rows:
        if r["confirmed"].upper() != "Y":
            continue
        st = pos(r["start_chapter"] or 0, r["start_para"] or 0)
        en = pos(r["end_chapter"], r["end_para"] or 0) if r["end_chapter"] else None
        groups[(r["speaker"], r["listener"], r["mode"] or "speech", r["state"] or "*")].append((st, en))
    errs = []
    for k, iv in groups.items():
        iv.sort()
        for (s1, e1), (s2, e2) in zip(iv, iv[1:]):
            if e1 is None or s2 < e1:
                errs.append(f"rule chồng khoảng hiệu lực: {k}")
                break
    return errs


def cmd_sync_seeds(db, seed_dir=None):
    seed_dir = seed_dir or C.SEED_DIR
    s = Session(db)
    now = utcnow()
    stat = defaultdict(Counter)

    p = os.path.join(seed_dir, "style_guide.txt")
    if os.path.exists(p):
        text = open(p, encoding="utf-8").read().strip()
        db.x(f"UPDATE {db.t('Books')} SET StyleGuide = ?, UpdatedAt = ? WHERE BookId = ?", [text, now, s.book_id])
        if len(text) > 600:
            print(f"  ! style_guide dài {len(text)} ký tự (>600): nó nằm trong MỌI prompt, nên rút gọn")

    for r in read_csv(os.path.join(seed_dir, "characters.csv")):
        cid = s.character(r["name"])
        _, how = db.upsert("Characters", {"BookId": s.book_id, "Name": r["name"]},
                           {"CharacterKind": r.get("kind") or "person", "Gender": nz(r.get("gender")),
                            "DisplayNameVI": nz(r.get("display_vi")), "ThirdPersonPronoun": nz(r.get("third_person")),
                            "SpeechStyle": nz(r.get("speech_style")), "Description": nz(r.get("description")),
                            "ReviewStatus": "confirmed"}, "CharacterId")
        stat["characters"][how] += 1

    for r in read_csv(os.path.join(seed_dir, "glossary.csv")):
        dnt = r.get("do_not_translate", "").strip() in ("1", "Y", "y", "true", "True")
        _, how = db.upsert("GlossaryTerms", {"BookId": s.book_id, "SourceTerm": r["source"]},
                           {"TargetTerm": r.get("target") or r["source"], "TermType": nz(r.get("type")),
                            "Notes": nz(r.get("note")), "DoNotTranslate": int(dnt), "Variants": nz(r.get("variants")),
                            "IsApproved": 1, "IsActive": 1}, "TermId", insert_only={"CreatedAt": now})
        stat["glossary"][how] += 1

    rules = read_csv(os.path.join(seed_dir, "pronoun_rules.csv"))
    errs = check_overlap(rules)
    if errs:
        raise SystemExit("LỖI pronoun_rules.csv:\n  - " + "\n  - ".join(errs))
    for r in rules:
        spk, lst = s.character(r["speaker"]), s.character(r.get("listener"))
        state = r.get("state") or "*"
        sc = int(r["start_chapter"]) if r.get("start_chapter") else 0
        sp = int(r["start_para"]) if r.get("start_para") else 0
        ec = int(r["end_chapter"]) if r.get("end_chapter") else None
        ep = int(r["end_para"]) if r.get("end_para") else None
        _, how = db.upsert("PronounRules",
                           {"BookId": s.book_id, "SpeakerId": spk, "ListenerId": lst,
                            "SpeechMode": r.get("mode") or "speech", "SceneState": state,
                            "StartChapter": sc, "StartPara": sp},
                           {"SelfPronoun": nz(r.get("self")), "AddressPronoun": nz(r.get("address")),
                            "ReferPronoun": nz(r.get("refer")), "EndChapter": ec, "EndPara": ep,
                            "Notes": nz(r.get("note")), "IsConfirmed": int(r.get("confirmed", "").upper() == "Y"),
                            "Priority": 0 if state == "*" else 10}, "RuleId")
        stat["pronoun_rules"][how] += 1

    for r in read_csv(os.path.join(seed_dir, "scenes.csv")):
        ch = int(r["chapter"])
        end = int(r["end_para"]) if r.get("end_para") else None
        filled = r.get("confirmed", "").upper() == "Y"
        _, how = db.upsert("ChapterScenes", {"ChapterId": s.chapter(ch), "SceneIndex": int(r["scene_index"])},
                           {"BookId": s.book_id, "StartPara": int(r["start_para"]), "EndPara": end,
                            "Location": nz(r.get("location")), "TimeOfDay": nz(r.get("time")), "Mood": nz(r.get("mood")),
                            "SummaryVI": nz(r.get("summary")),
                            "ReviewStatus": "confirmed" if filled else "suggested"}, "SceneId",
                           insert_only={"CreatedAt": now})
        stat["scenes"][how] += 1
    db.commit()
    for k, v in stat.items():
        print(f"  {k:15s} thêm {v['inserted']}, cập nhật {v['updated']}, không đổi {v['unchanged']}")


# --------------------------------------------------------------------------- 3. thế giới (đọc DB vào bộ nhớ)
class World:
    def __init__(self, db):
        self.db = db
        s = Session(db)
        self.book_id = s.book_id
        t = db.t
        b = db.q(f"SELECT StyleGuide FROM {t('Books')} WHERE BookId = ?", [self.book_id])
        self.style_guide = (b[0]["StyleGuide"] or "").strip() if b else ""
        self.chars = {}
        self.char_by_name = {}
        for r in db.q(f"SELECT CharacterId, Name, Gender, CharacterKind, DisplayNameVI, ThirdPersonPronoun, "
                      f"SpeechStyle FROM {t('Characters')} WHERE BookId = ?", [self.book_id]):
            self.chars[r["CharacterId"]] = r
            self.char_by_name[r["Name"]] = r
        # quy tắc xưng hô đã duyệt
        self.rule_idx = defaultdict(list)
        self.rules = {}
        for r in db.q(f"SELECT RuleId, SpeakerId, ListenerId, SpeechMode, SceneState, SelfPronoun, AddressPronoun, "
                      f"ReferPronoun, StartChapter, StartPara, EndChapter, EndPara, Priority FROM "
                      f"{t('PronounRules')} WHERE BookId = ? AND IsConfirmed = 1", [self.book_id]):
            r["start"] = pos(r["StartChapter"] or 0, r["StartPara"] or 0)
            r["end"] = None if r["EndChapter"] is None else pos(r["EndChapter"], r["EndPara"] or 0)
            r["prio"] = r["Priority"] or 0
            self.rule_idx[(r["SpeakerId"], r["SpeechMode"])].append(r)
            self.rules[r["RuleId"]] = r
        # thuật ngữ
        self.glossary = []
        for r in db.q(f"SELECT SourceTerm, TargetTerm, TermType, Notes, DoNotTranslate, Variants FROM "
                      f"{t('GlossaryTerms')} WHERE BookId = ? AND IsActive = 1 AND IsApproved = 1", [self.book_id]):
            forms = [r["SourceTerm"]] + [v.strip() for v in re.split(r"[|;]", r["Variants"] or "") if v.strip()]
            cs = (r["TermType"] == "sfx")
            r["rx"] = [word_rx(f, 0 if cs else re.I) for f in forms]
            self.glossary.append(r)
        # cảnh
        self.scenes = defaultdict(list)
        for r in db.q(f"SELECT c.ChapterNumber, s.SceneIndex, s.StartPara, s.EndPara, s.Location, s.TimeOfDay, "
                      f"s.Mood, s.SummaryVI FROM {t('ChapterScenes')} s JOIN {t('Chapters')} c "
                      f"ON c.ChapterId = s.ChapterId WHERE s.BookId = ? ORDER BY c.ChapterNumber, s.SceneIndex",
                      [self.book_id]):
            self.scenes[r["ChapterNumber"]].append(r)
        # sự thật theo thời gian (không bắt buộc)
        self.facts = []
        if db.table_exists("ContextFacts") and "StartChapter" in db.columns("ContextFacts"):
            for r in db.q(f"SELECT CharacterId, FactText, StartChapter, StartPara, EndChapter, EndPara FROM "
                          f"{t('ContextFacts')} WHERE BookId = ? AND ReviewStatus = 'confirmed'", [self.book_id]):
                r["start"] = pos(r["StartChapter"] or 0, r["StartPara"] or 0)
                r["end"] = None if r["EndChapter"] is None else pos(r["EndChapter"], r["EndPara"] or 0)
                self.facts.append(r)
        # đoạn văn
        self.paras = defaultdict(list)
        for r in db.q(f"SELECT ChapterNumber, ParaIndex, SourceEN, TargetVI, DraftVI, Mode, SpeakerId, ListenerId, SceneState, "
                      f"SceneBreak, IsConfirmed, LabelMode, AlignConf, Flags FROM {t('ChapterParagraphs')} WHERE BookId = ? "
                      f"ORDER BY ChapterNumber, ParaIndex", [self.book_id]):
            nm = lambda i: self.chars[i]["Name"] if i in self.chars else None
            self.paras[r["ChapterNumber"]].append(dict(
                chapter=r["ChapterNumber"], para=r["ParaIndex"], source=r["SourceEN"], target=r["TargetVI"],
                draft=r["DraftVI"],
                mode=r["Mode"], spk_id=r["SpeakerId"], lst_id=r["ListenerId"], spk=nm(r["SpeakerId"]),
                lst=nm(r["ListenerId"]), state=r["SceneState"], brk=bool(r["SceneBreak"]),
                conf=bool(r["IsConfirmed"]), lab=(r["LabelMode"] == "full" and bool(r["IsConfirmed"])),
                align=r["AlignConf"], flags=r["Flags"], pos=pos(r["ChapterNumber"], r["ParaIndex"])))
        self.pmap = {(c, p["para"]): p for c, ps in self.paras.items() for p in ps}
        # sự kiện đổi xưng hô (không bị từ chối)
        self.cuts = defaultdict(set)
        for r in db.q(f"SELECT ChapterNumber, ParaIndex FROM {t('StoryEvents')} WHERE BookId = ? "
                      f"AND AffectsPronouns = 1 AND ReviewStatus <> 'rejected' AND ParaIndex IS NOT NULL",
                      [self.book_id]):
            self.cuts[r["ChapterNumber"]].add(r["ParaIndex"])
        self.missing = Counter()

    # ---- xưng hô
    def resolve_rule(self, spk_id, lst_id, mode, state, p):
        if spk_id is None:
            return None
        cands = [r for r in self.rule_idx.get((spk_id, mode), [])
                 if r["start"] <= p and (r["end"] is None or p < r["end"])]
        state = state or "normal"
        for want in (state, "*"):
            hit = [r for r in cands if r["ListenerId"] == lst_id and r["SceneState"] == want]
            if hit:
                return max(hit, key=lambda r: (r["prio"], r["start"]))
        return None

    def scene_for(self, ch, para):
        for sc in self.scenes.get(ch, []):
            if sc["StartPara"] <= para and (sc["EndPara"] is None or para < sc["EndPara"]):
                return sc
        return None


# --------------------------------------------------------------------------- 4. build-context (sinh dữ liệu dẫn xuất)
def cmd_build_context(db, out_dir="out"):
    os.makedirs(out_dir, exist_ok=True)
    w = World(db)
    s = Session(db)
    now = utcnow()
    # --- khung ChapterScenes từ scene_break
    created, todo = 0, []
    for ch, ps in w.paras.items():
        starts = [p["para"] for p in ps if p["brk"] or p["para"] == ps[0]["para"]]
        starts = sorted(set(starts))
        for i, st in enumerate(starts):
            en = starts[i + 1] if i + 1 < len(starts) else None
            ex = db.q(f"SELECT SceneId, StartPara, EndPara, Location, Mood, ReviewStatus FROM {db.t('ChapterScenes')} "
                      f"WHERE ChapterId = ? AND SceneIndex = ?", [s.chapter(ch), i + 1])
            if not ex:
                db.insert("ChapterScenes", {"BookId": s.book_id, "ChapterId": s.chapter(ch), "SceneIndex": i + 1,
                                            "StartPara": st, "EndPara": en, "ReviewStatus": "suggested",
                                            "CreatedAt": now}, "SceneId")
                created += 1
                ex = [{"Location": None, "Mood": None}]
            else:
                e = ex[0]
                if (e["StartPara"], e["EndPara"]) != (st, en):
                    if e["ReviewStatus"] == "confirmed":
                        print(f"  ! ch.{ch} cảnh {i+1}: biên trong DB ({e['StartPara']}-{e['EndPara']}) khác nhãn "
                              f"scene_break ({st}-{en}); cảnh đã confirmed nên KHÔNG tự sửa")
                    else:
                        db.x(f"UPDATE {db.t('ChapterScenes')} SET StartPara = ?, EndPara = ? WHERE SceneId = ?",
                             [st, en, e["SceneId"]])
            if all(p["lab"] for p in ps) and (not ex[0].get("Location") or not ex[0].get("Mood")):
                todo.append({"chapter": ch, "scene_index": i + 1, "start_para": st, "end_para": en or "",
                             "location": ex[0].get("Location") or "", "time": "", "mood": ex[0].get("Mood") or "",
                             "summary": "", "confirmed": ""})
    # --- sự kiện đổi xưng hô từ nhãn
    ev_new = ev_total = 0
    last_state, last_rule = {}, {}      # theo (speaker, listener, mode), giữ qua các chương
    for ch, ps in sorted(w.paras.items()):
        chap_id = s.chapter(ch)
        for p in ps:
            if p["mode"] not in ("speech", "thought") or not p["conf"] or p["spk_id"] is None:
                continue
            key = (p["spk_id"], p["lst_id"], p["mode"])
            rule = w.resolve_rule(p["spk_id"], p["lst_id"], p["mode"], p["state"], p["pos"])
            old_state, old_rule = last_state.get(key), last_rule.get(key)
            last_state[key] = p["state"]
            if rule is not None:
                last_rule[key] = rule
            if old_state is None or old_state == p["state"] or rule is None:
                continue
            if old_rule is None:
                shifted = rule["SceneState"] != "*"          # vào một trạng thái có rule riêng
            else:
                shifted = (old_rule["SelfPronoun"], old_rule["AddressPronoun"]) != \
                          (rule["SelfPronoun"], rule["AddressPronoun"])
            if not shifted:
                continue
            ev_total += 1
            a = old_rule
            before = f"{a['SelfPronoun'] or '?'}/{a['AddressPronoun'] or '?'}" if a else "(mặc định/không rõ)"
            title = f"{p['spk']} → {p['lst'] or '(không rõ)'}: {old_state} → {p['state']}"
            desc = f"Xưng hô đổi: {before} → {rule['SelfPronoun'] or '?'}/{rule['AddressPronoun'] or '?'}"
            eid, how = db.upsert("StoryEvents",
                                 {"BookId": s.book_id, "ChapterId": chap_id, "ParaIndex": p["para"],
                                  "EventType": "pronoun_shift"},
                                 {"ChapterNumber": ch, "EventTitle": title, "DescriptionVI": desc,
                                  "EvidenceEN": p["source"][:500], "DetectionMethod": "label_diff",
                                  "AffectsPronouns": 1}, "EventId",
                                 insert_only={"ReviewStatus": "suggested", "CreatedAt": now})
            if how == "inserted":
                ev_new += 1
                db.x(f"INSERT INTO {db.t('StoryEventCharacters')} (EventId, BookId, CharacterId, EffectState) "
                     f"VALUES (?, ?, ?, ?)", [eid, s.book_id, p["spk_id"], p["state"]])
    db.commit()
    print(f"ChapterScenes: tạo mới {created}. StoryEvents (pronoun_shift): {ev_total} điểm đổi xưng hô, mới {ev_new}.")
    if todo:
        path = os.path.join(out_dir, "scenes_to_fill.csv")
        write_csv(path, todo, ["chapter", "scene_index", "start_para", "end_para", "location", "time", "mood",
                               "summary", "confirmed"])
        print(f"  {len(todo)} cảnh còn thiếu địa điểm/cảm xúc -> điền vào seed/scenes.csv (mẫu: {path}), "
              f"đặt confirmed=Y rồi chạy lại sync-seeds")


# --------------------------------------------------------------------------- 5. dựng chunk + context
def chunk_paras(paras, cuts, max_paras, max_chars, offset=0):
    """Chia các đoạn của MỘT chương. Luôn cắt tại: đầu cảnh (scene_break) và điểm đổi xưng hô (cuts)."""
    segs, cur = [], []
    for p in paras:
        if cur and (p["brk"] or p["para"] in cuts):
            segs.append(cur)
            cur = []
        cur.append(p)
    if cur:
        segs.append(cur)
    out = []
    for seg in segs:
        i = 0
        if offset and len(seg) > offset + 1:
            out.append(seg[:offset])
            i = offset
        cur, n = [], 0
        for p in seg[i:]:
            if cur and (len(cur) >= max_paras or n + len(p["source"]) > max_chars):
                out.append(cur)
                cur, n = [], 0
            cur.append(p)
            n += len(p["source"])
        if cur:
            out.append(cur)
    return out


def hard_windows(paras, cuts):
    by = {p["para"]: i for i, p in enumerate(paras)}
    out = []
    for e in sorted(cuts):
        if e not in by:
            continue
        a = max(by[e] - 1, 0)
        b = min(by[e] + 2, len(paras))
        win = paras[a:b]
        trimmed = [win[0]]
        for p in win[1:]:
            if p["brk"]:
                break
            trimmed.append(p)
        out.append(trimmed)
    return out


GENDER_VI = {"male": "nam", "female": "nữ"}


def _person_block(w, ids):
    persons, groups = [], []
    for i in ids:
        r = w.chars[i]
        if r["CharacterKind"] == "narrator":
            continue
        if r["CharacterKind"] == "group":
            members = [n for n in parse_names(r["Name"]) if n not in C.GROUP_NAMES]
            groups.append({"name": r["Name"], "gender": GENDER_VI.get(r["Gender"] or "", "?"),
                           "note": ("gồm " + " + ".join(members)) if members else "nhóm người"})
        else:
            persons.append({"name": r["Name"], "gender": GENDER_VI.get(r["Gender"] or "", "?"),
                            "note": r["SpeechStyle"] or None})
    return persons + groups


def _glossary_block(w, text):
    gloss = []
    for g in w.glossary:
        if any(rx.search(text) for rx in g["rx"]):
            if g["DoNotTranslate"]:
                gloss.append({"src": g["SourceTerm"], "vi": g["SourceTerm"], "note": "giữ nguyên"})
            else:
                gloss.append({"src": g["SourceTerm"], "vi": g["TargetTerm"], "note": g["Notes"] or None})
    return gloss


def _scene_block(w, ch, p0):
    sc = w.scene_for(ch, p0)
    scene = {}
    if sc:
        scene = {"location": sc["Location"] or "-", "time": sc["TimeOfDay"] or "-", "mood": sc["Mood"] or "-"}
        if sc["SummaryVI"]:
            scene["summary"] = sc["SummaryVI"]
    return scene


def _facts_block(w, ids, pstart, pend):
    return [f["FactText"] for f in w.facts
            if f["start"] < pend and (f["end"] is None or f["end"] > pstart)
            and (f["CharacterId"] is None or f["CharacterId"] in ids)]


def _rule_line(w, r):
    return {"speaker": w.chars[r["SpeakerId"]]["Name"],
            "listener": w.chars[r["ListenerId"]]["Name"] if r["ListenerId"] else None,
            "mode": r["SpeechMode"], "state": r["SceneState"], "self": r["SelfPronoun"],
            "address": r["AddressPronoun"], "refer": r["ReferPronoun"]}


def build_context_labeled(w, chunk):
    """Context khi chunk ĐÃ gán nhãn tay: chọn rule chính xác theo (speaker, listener, state) từng đoạn."""
    ch, p0 = chunk[0]["chapter"], chunk[0]["para"]
    text = "\n".join(p["source"] for p in chunk)
    pstart, pend = chunk[0]["pos"], chunk[-1]["pos"] + 1
    ids = []

    def add(i):
        if i is not None and i not in ids:
            ids.append(i)
    for p in chunk:
        for i in (p["spk_id"], p["lst_id"]):
            add(i)
            if i in w.chars and w.chars[i]["CharacterKind"] == "group":
                for n in parse_names(w.chars[i]["Name"]):
                    if n in w.char_by_name:
                        add(w.char_by_name[n]["CharacterId"])
    for r in w.chars.values():
        if r["CharacterKind"] == "person" and word_rx(r["Name"]).search(text):
            add(r["CharacterId"])
    pron, seen = [], set()
    for i in ids:  # người dẫn truyện nhắc tới nhân vật
        r = w.chars[i]
        if r["CharacterKind"] == "person" and r["ThirdPersonPronoun"]:
            pron.append({"speaker": C.NARRATOR, "listener": r["Name"], "mode": "narration", "state": "-",
                         "refer": r["ThirdPersonPronoun"]})
    missing = []
    for p in chunk:
        if p["mode"] not in ("speech", "thought") or p["spk_id"] is None:
            continue
        rule = w.resolve_rule(p["spk_id"], p["lst_id"], p["mode"], p["state"], p["pos"])
        if rule is None:
            missing.append((p["spk"], p["lst"], p["mode"], p["state"] or "normal"))
            continue
        if rule["RuleId"] in seen:
            continue
        seen.add(rule["RuleId"])
        pron.append(_rule_line(w, rule))
    ctx = {"style_guide": w.style_guide, "scene": _scene_block(w, ch, p0), "characters": _person_block(w, ids),
           "pronouns": pron, "glossary": _glossary_block(w, text), "facts": _facts_block(w, ids, pstart, pend)}
    return ctx, missing


def build_context_unlabeled(w, chunk):
    """Context khi KHÔNG có nhãn (chế độ đọc): chỉ dựa vào văn bản.
    Nhân vật có mặt = tên xuất hiện trong chunk + PRESENT_WINDOW đoạn trước + nhân vật chính.
    <pronouns> = mọi rule đã duyệt (kể cả theo state) của các nhân vật có mặt, còn hiệu lực trong chunk;
    model tự suy ra ai nói với ai và chọn rule."""
    ch, p0 = chunk[0]["chapter"], chunk[0]["para"]
    text = "\n".join(p["source"] for p in chunk)
    window = [p for p in w.paras.get(ch, []) if p0 - C.PRESENT_WINDOW <= p["para"] < p0]
    ctext = "\n".join(p["source"] for p in window) + "\n" + text
    pstart, pend = chunk[0]["pos"], chunk[-1]["pos"] + 1
    ids = []

    def add(i):
        if i is not None and i not in ids:
            ids.append(i)
    prot = w.char_by_name.get(C.PROTAGONIST)
    if prot:
        add(prot["CharacterId"])
    for r in w.chars.values():            # nhóm chung chung (ví dụ học sinh bị lời nguyền, chưa biết tên): luôn có mặt
        if r["CharacterKind"] == "group" and r["Name"] in C.GROUP_NAMES:
            add(r["CharacterId"])
    for r in w.chars.values():
        if r["CharacterKind"] == "person" and word_rx(r["Name"]).search(ctext):
            add(r["CharacterId"])
    person_names = {w.chars[i]["Name"] for i in ids}
    for r in w.chars.values():            # nhóm có mặt khi MỌI thành viên có mặt
        if r["CharacterKind"] == "group":
            mem = [n for n in parse_names(r["Name"]) if n not in C.GROUP_NAMES]
            if mem and all(n in person_names for n in mem):
                add(r["CharacterId"])
    present = set(ids)
    direct = {i for i in present if w.chars[i]["CharacterKind"] == "person" and word_rx(w.chars[i]["Name"]).search(text)}
    cands = [r for r in w.rules.values()
             if r["SpeakerId"] in present and r["SpeechMode"] in ("speech", "thought")
             and (r["ListenerId"] is None or r["ListenerId"] in present)
             and r["start"] < pend and (r["end"] is None or r["end"] > pstart)]
    nm = lambda i: w.chars[i]["Name"] if i else ""
    cands.sort(key=lambda r: (not (r["SpeakerId"] in direct and (r["ListenerId"] is None or r["ListenerId"] in direct)),
                              nm(r["SpeakerId"]), nm(r["ListenerId"]), r["SceneState"] != "*", r["SceneState"]))
    cands = cands[:C.MAX_PRONOUN_LINES]
    cands.sort(key=lambda r: (nm(r["SpeakerId"]), nm(r["ListenerId"]), r["SceneState"] != "*", r["SceneState"]))
    pron = []
    for i in ids:
        r = w.chars[i]
        if r["CharacterKind"] == "person" and r["ThirdPersonPronoun"]:
            pron.append({"speaker": C.NARRATOR, "listener": r["Name"], "mode": "narration", "state": "-",
                         "refer": r["ThirdPersonPronoun"]})
    pron += [_rule_line(w, r) for r in cands]
    ctx = {"style_guide": w.style_guide, "scene": _scene_block(w, ch, p0), "characters": _person_block(w, ids),
           "pronouns": pron, "glossary": _glossary_block(w, text), "facts": _facts_block(w, ids, pstart, pend)}
    return ctx, []


def build_context(w, chunk, labeled=True):
    return build_context_labeled(w, chunk) if labeled else build_context_unlabeled(w, chunk)


def para_records(chunk, labeled=True):
    out = []
    for i, p in enumerate(chunk, start=1):
        d = {"id": f"P{i}", "para": p["para"], "mode": p["mode"], "text": p["source"]}
        if labeled:
            d.update(speaker=p["spk"], listener=p["lst"], state=p["state"] or "-")
        else:
            d.update(speaker=None, listener=None, state=None)
        out.append(d)
    return out


def build_prev(w, chunk, need_target):
    """2 đoạn ngay trước chunk, ĐI XUYÊN cảnh và xuyên chương (xưng hô vừa dùng tự được duy trì).
    refs = [[chương, đoạn], ...]. Khi train (need_target): chỉ dùng bản dịch GOLD (TargetVI), không bao giờ dùng bản nháp.
    Khi xuất pending: điền sẵn bản dịch đã có (gold hoặc nháp) cho đoạn ở chương trước; còn lại để None cho notebook điền."""
    ch, p0 = chunk[0]["chapter"], chunk[0]["para"]
    by = {p["para"]: p for p in w.paras.get(ch, [])}
    refs, j = [], p0 - 1
    while j >= 1 and len(refs) < 2 and j in by:
        refs.append((ch, j))
        j -= 1
    if len(refs) < 2:
        earlier = [c for c in w.paras if c < ch and w.paras[c]]
        if earlier:
            pc = max(earlier)
            for pa in reversed([p["para"] for p in w.paras[pc]][-(2 - len(refs)):]):
                refs.append((pc, pa))
    if not refs:
        return None
    refs.reverse()
    src, tgt = [], []
    for r in refs:
        p = w.pmap[r]
        src.append(p["source"])
        if need_target:
            t = p["target"] if not blank(p["target"]) else None
        else:
            t = p["target"] if not blank(p["target"]) else (p["draft"] if not blank(p["draft"]) else None)
        tgt.append(t)
    if need_target and any(t is None for t in tgt):
        return None
    return {"source": src, "target": tgt, "refs": [[c, a] for c, a in refs]}


def pick_examples(w, chunk, k=2):
    start = chunk[0]["pos"]
    keys = [(p["spk_id"], p["lst_id"], p["state"]) for p in chunk if p["mode"] == "speech" and p["spk_id"]]
    if not keys:
        return None
    chosen = []
    for level in (3, 2):  # khớp (speaker, listener, state) rồi (speaker, listener)
        for ch in sorted(w.paras, reverse=True):
            for p in reversed(w.paras[ch]):
                if len(chosen) >= k:
                    break
                if (p["pos"] >= start - 2 or p["mode"] != "speech" or not p["lab"] or blank(p["target"])
                        or len(p["source"]) > 300 or p in chosen):
                    continue
                for ks, kl, kt in keys:
                    if p["spk_id"] == ks and p["lst_id"] == kl and (level == 2 or p["state"] == kt):
                        chosen.append(p)
                        break
        if len(chosen) >= k:
            break
    if not chosen:
        return None
    chosen.sort(key=lambda p: p["pos"])
    return [{"source": p["source"], "target": p["target"]} for p in chosen]


def make_record(w, chunk, gran, split, with_target, rng, prev_prob=1.0, ex_prob=1.0, labeled=True):
    ctx, missing = build_context(w, chunk, labeled)
    prev = build_prev(w, chunk, need_target=with_target) if rng.random() < prev_prob else None
    ex = pick_examples(w, chunk) if (labeled and rng.random() < ex_prob) else None
    paras = para_records(chunk, labeled)
    rec = {"template_version": PT.TEMPLATE_VERSION, "book": C.BOOK_KEY, "chapter": chunk[0]["chapter"],
           "para_start": chunk[0]["para"], "para_end": chunk[-1]["para"] + 1, "granularity": gran, "split": split,
           "labeled": labeled, "source_hash": sha("\n".join(p["source"] for p in chunk)), "context": ctx,
           "paras": paras, "prev": prev, "examples": ex}
    rec["context_hash"] = sha(json.dumps({"c": ctx, "p": paras, "pv": prev, "ex": ex, "v": PT.TEMPLATE_VERSION},
                                         sort_keys=True, ensure_ascii=False))
    if with_target:
        rec["target"] = [p["target"] for p in chunk]
    return rec, missing


def record_snapshot(db, book_id, rec):
    sid, _ = db.upsert("TranslationContextSnapshots",
                       {"BookId": book_id, "ChapterNumber": rec["chapter"], "ParaStart": rec["para_start"],
                        "ParaEnd": rec["para_end"], "ContextHash": rec["context_hash"]},
                       {"TemplateVersion": rec["template_version"],
                        "ContextJson": json.dumps({k: rec[k] for k in ("context", "paras", "prev", "examples")},
                                                  ensure_ascii=False)},
                       "SnapshotId", insert_only={"CreatedAt": utcnow()})
    rec["snapshot_id"] = sid


def usable_for_train(chunk, labeled=True):
    if labeled and not all(p["lab"] for p in chunk):
        return "chưa gán nhãn tay"
    if any(blank(p["target"]) for p in chunk):
        return "thiếu bản dịch"
    if any(p["target"].startswith("(gộp") for p in chunk):
        return "đoạn dịch bị gộp"
    auto = [p for p in chunk if not p["lab"] and (p["align"] or "") != "review"]
    if auto:                                  # có đoạn do ghép TỰ ĐỘNG: chỉ nhận cặp ghép đáng tin
        lows = sum(1 for p in auto if (p["align"] or "") in ("low", "none"))
        src = sum(len(p["source"]) for p in chunk)
        tgt = sum(len(p["target"]) for p in chunk)
        lo, hi = TQ.LENGTH_RANGE
        if lows >= 2 or (src >= 80 and not (lo <= tgt / src <= hi)):
            return "ghép gốc-dịch đáng ngờ"
    return None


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
    here = os.path.dirname(os.path.abspath(__file__))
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


def parse_chapters(s):
    """'3-12,15' -> {3,...,12,15}; rỗng -> None (tất cả)."""
    out = set()
    for part in (s or "").split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            out |= set(range(int(a), int(b) + 1))
        else:
            out.add(int(part))
    return out or None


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
    here = os.path.dirname(os.path.abspath(__file__))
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


# --------------------------------------------------------------------------- Stage 4: review và học lại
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


def _model_metrics(row):
    ev = json.loads(row["EvalResult"]) if row.get("EvalResult") else {}
    ev = ev or {}
    gen = ev.get("generation") or {}
    return {"val_loss": ev.get("val_loss"), "pron_exact": gen.get("pronoun_set_exact_rate"),
            "pron_jaccard": gen.get("pronoun_set_jaccard"), "para_ok": gen.get("para_ok_rate"),
            "val_chapters": ev.get("val_chapters")}


def compare_metrics(new, old, tol_pron=0.02, tol_para=0.05, tol_loss=1.10):
    """(True|False|None, lý do). None = không so sánh được (tập val khác nhau hoặc chưa ghi)."""
    if not new["val_chapters"] or new["val_chapters"] != old["val_chapters"]:
        return None, ["không so sánh được: tập val khác nhau hoặc chưa được ghi trong model_info"]
    reasons = []
    if new["pron_exact"] is not None and old["pron_exact"] is not None and new["pron_exact"] < old["pron_exact"] - tol_pron:
        reasons.append(f"độ khớp bộ đại từ giảm: {old['pron_exact']} → {new['pron_exact']}")
    if new["para_ok"] is not None and old["para_ok"] is not None and new["para_ok"] < old["para_ok"] - tol_para:
        reasons.append(f"tỷ lệ giữ đúng đoạn giảm: {old['para_ok']} → {new['para_ok']}")
    if new["val_loss"] is not None and old["val_loss"] is not None and new["val_loss"] > old["val_loss"] * tol_loss:
        reasons.append(f"val_loss tăng: {old['val_loss']:.4f} → {new['val_loss']:.4f}")
    if new["pron_exact"] is None and new["val_loss"] is None:
        return None, ["adapter mới không có số đo để so sánh"]
    return (not reasons), reasons


def _print_compare(new, old, nid, oid):
    print(f"  {'chỉ số':26s} {'cũ #' + str(oid):>12s} {'mới #' + str(nid):>12s}")
    for k, label in (("pron_exact", "pronoun_set_exact_rate"), ("pron_jaccard", "pronoun_set_jaccard"),
                     ("para_ok", "para_ok_rate"), ("val_loss", "val_loss")):
        f = lambda v: "-" if v is None else f"{v:.4f}"
        print(f"  {label:26s} {f(old[k]):>12s} {f(new[k]):>12s}")
    print(f"  tập val: cũ {old['val_chapters']} · mới {new['val_chapters']}")


def cmd_import_model(db, path, activate=False, force=False):
    """Ghi kết quả Stage 2 (model_info.json) vào ModelVersions. Khi --activate: so với adapter đang dùng trên CÙNG
    tập val; nếu tệ hơn đáng kể thì KHÔNG kích hoạt (trừ khi --force)."""
    info = json.load(open(path, encoding="utf-8-sig"))
    miss = [k for k in ("base_model", "adapter_path", "template_version") if blank(info.get(k))]
    if miss:
        raise SystemExit(f"model_info.json thiếu: {miss}")
    if info["template_version"] != PT.TEMPLATE_VERSION:
        print(f"  ! template_version của adapter ({info['template_version']}) khác prompt_template hiện tại "
              f"({PT.TEMPLATE_VERSION}): KHÔNG dùng adapter này với pending_chunks mới")
    ev = dict(info.get("eval_result") or {})
    ev["val_chapters"] = info.get("val_chapters")
    mid, how = db.upsert("ModelVersions",
                         {"AdapterPath": info["adapter_path"], "TrainSetHash": info.get("train_set_hash")},
                         {"BaseModel": info["base_model"], "TemplateVersion": info["template_version"],
                          "TrainExamples": info.get("train_examples"),
                          "Hyperparams": json.dumps(info.get("hyperparams"), ensure_ascii=False),
                          "EvalResult": json.dumps(ev, ensure_ascii=False)},
                         "ModelVersionId", insert_only={"IsActive": 0, "CreatedAt": utcnow()})
    activated = False
    if activate:
        old = db.q(f"SELECT ModelVersionId, EvalResult FROM {db.t('ModelVersions')} WHERE IsActive = 1 "
                   f"AND ModelVersionId <> ?", [mid])
        ok, reasons = True, []
        if old:
            ok, reasons = compare_metrics(_model_metrics({"EvalResult": json.dumps(ev)}), _model_metrics(old[0]))
            _print_compare(_model_metrics({"EvalResult": json.dumps(ev)}), _model_metrics(old[0]), mid,
                           old[0]["ModelVersionId"])
        if ok is False and not force:
            print("  ! KHÔNG kích hoạt adapter mới (tệ hơn adapter đang dùng):")
            for x in reasons:
                print("    -", x)
            print("    Dùng --force nếu vẫn muốn đổi. Adapter vẫn được ghi vào ModelVersions.")
        else:
            if ok is None:
                print("  !", "; ".join(reasons))
            db.x(f"UPDATE {db.t('ModelVersions')} SET IsActive = 0 WHERE ModelVersionId <> ?", [mid])
            db.x(f"UPDATE {db.t('ModelVersions')} SET IsActive = 1 WHERE ModelVersionId = ?", [mid])
            activated = True
    db.commit()
    print(f"ModelVersions #{mid} ({how}){' - đang kích hoạt' if activated else ''}: {info['adapter_path']}")


def cmd_compare_models(db, new_id=None, old_id=None):
    rows = db.q(f"SELECT ModelVersionId, AdapterPath, EvalResult, IsActive, CreatedAt FROM {db.t('ModelVersions')} "
                f"ORDER BY ModelVersionId")
    if len(rows) < 2 and not (new_id and old_id):
        raise SystemExit("Cần ít nhất hai adapter trong ModelVersions để so sánh.")
    by = {r["ModelVersionId"]: r for r in rows}
    nid = new_id or rows[-1]["ModelVersionId"]
    oid = old_id or next((r["ModelVersionId"] for r in rows if r["IsActive"] and r["ModelVersionId"] != nid),
                         rows[-2]["ModelVersionId"])
    new, old = _model_metrics(by[nid]), _model_metrics(by[oid])
    _print_compare(new, old, nid, oid)
    ok, reasons = compare_metrics(new, old)
    print("  =>", {True: "mới KHÔNG tệ hơn: có thể kích hoạt", False: "mới TỆ HƠN: " + "; ".join(reasons),
                   None: reasons[0] if reasons else ""}[ok])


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
        print("=> ĐỦ để cân nhắc train lại. Khi bạn muốn: `python ctx.py export-train --out out` (val lấy từ "
              "seed/val_chapters.txt), upload drive_bundle, chạy notebook 01, rồi `import-model --activate`.")
    else:
        print(f"=> Chưa đủ (còn thiếu {need - new_n}). Bạn vẫn có thể train lại bất cứ lúc nào.")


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


# --------------------------------------------------------------------------- 6. QA xưng hô
def cmd_qa_rules(db, out_dir="out", chapters=None):
    os.makedirs(out_dir, exist_ok=True)
    w = World(db)
    miss, flags = Counter(), []
    miss_ex = defaultdict(list)
    checked = 0
    for ch in sorted(chapters or w.paras):
        for p in w.paras.get(ch, []):
            if p["mode"] not in ("speech", "thought") or p["spk_id"] is None or not p["conf"]:
                continue
            rule = w.resolve_rule(p["spk_id"], p["lst_id"], p["mode"], p["state"], p["pos"])
            if rule is None:
                k = (p["spk"], p["lst"], p["mode"], p["state"] or "normal")
                miss[k] += 1
                miss_ex[k].append(f"{ch}:{p['para']}")
                continue
            if blank(p["target"]):
                continue
            checked += 1
            bad = QA.violations(p["target"], rule["SelfPronoun"], rule["AddressPronoun"], rule["ReferPronoun"])
            if bad:
                flags.append((ch, p["para"], p["spk"], p["lst"], p["state"], sorted(bad), p["target"]))
    rep = ["# Báo cáo qa-rules", f"- Đã đối chiếu {checked} đoạn thoại/suy nghĩ có rule; "
           f"{len(flags)} đoạn có đại từ ngoài rule; {sum(miss.values())} đoạn chưa có rule.", "",
           "## Khoá chưa có rule (thêm vào seed/pronoun_rules.csv)", ""]
    for k, n in miss.most_common():
        rep.append(f"- {k[0]} → {k[1] or '(không rõ)'} | {k[2]} | {k[3]}: {n} đoạn (vd {', '.join(miss_ex[k][:3])})")
    if not miss:
        rep.append("(không có)")
    rep += ["", "## Đoạn có đại từ ngoài rule (cảnh báo: có thể là lời nhắc tới người khác hoặc trích dẫn)", ""]
    for ch, pa, a, b, st, bad, tx in flags:
        rep.append(f"- ch.{ch} đoạn {pa} ({a} → {b or '-'}, {st}): lạ {bad}\n  - {tx[:150]}")
    if not flags:
        rep.append("(không có)")
    path = os.path.join(out_dir, "qa_rules_report.md")
    open(path, "w", encoding="utf-8").write("\n".join(rep) + "\n")
    print("\n".join(rep[:2]) + f"\n  chi tiết: {path}")


# --------------------------------------------------------------------------- CLI
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sqlite", help="dùng file SQLite thay vì SQL Server (chạy thử)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("init-db")
    p.add_argument("--full", action="store_true", help="DB TRỐNG: tạo toàn bộ schema v3 (sql/020). Mặc định: patch DB v2 (sql/001)")
    sub.add_parser("check-db")
    p = sub.add_parser("import-annotations")
    p.add_argument("xlsx")
    p.add_argument("--sheet", default="Annotate")
    p.add_argument("--include-unconfirmed", action="store_true")
    p.add_argument("--force", action="store_true")
    p = sub.add_parser("sync-seeds")
    p.add_argument("--seed-dir")
    p = sub.add_parser("build-context")
    p.add_argument("--out", default="out")
    p = sub.add_parser("qa-rules")
    p.add_argument("--out", default="out")
    p.add_argument("--chapters")
    p = sub.add_parser("export-train")
    p.add_argument("--out", default="out")
    p.add_argument("--chapters")
    p.add_argument("--val-chapters", default="",
                   help="ví dụ 10-12; bỏ trống = đọc seed/val_chapters.txt; 'none' = không có val")
    p.add_argument("--mode", choices=["mixed", "labeled", "unlabeled"], default="mixed",
                   help="mixed (mặc định): chương gán nhãn tay cho cả hai dạng; chương nhập tự động chỉ dạng không nhãn")
    p.add_argument("--record-snapshots", action="store_true")
    p.add_argument("--strict", action="store_true")
    p = sub.add_parser("export-pending")
    p.add_argument("--chapter", type=int, required=True)
    p.add_argument("--out", default="out")
    p.add_argument("--retranslate", action="store_true")
    p.add_argument("--unlabeled", action="store_true", help="ép dạng không nhãn kể cả chương đã gán nhãn tay")
    p = sub.add_parser("ingest")
    p.add_argument("--source", required=True, help="file TXT bản gốc (có thể nhiều chương: 'Chapter N: …')")
    p.add_argument("--target", help="file TXT bản dịch (có thể nhiều chương: 'Chương N: …'); bỏ trống nếu chưa dịch")
    p.add_argument("--chapters", help="ví dụ 3-12,15 (mặc định: tất cả chương có trong file bản gốc)")
    p.add_argument("--target-start-at", help="bỏ mọi đoạn đầu bản dịch trước đoạn bắt đầu bằng chuỗi này (phần mở đầu thừa)")
    p.add_argument("--out", default="out")
    p.add_argument("--overwrite", action="store_true", help="cho phép xóa bản dịch cũ nếu lần này không có bản dịch")
    p.add_argument("--line-paragraphs", action="store_true",
                   help="file bản gốc: mỗi DÒNG là một đoạn (khi các đoạn chỉ cách nhau một xuống dòng, không có dòng trống)")
    p = sub.add_parser("merge")
    p.add_argument("--chapters", help="ví dụ 3-5 (mặc định: tất cả)")
    p.add_argument("--out", default="out")
    p = sub.add_parser("import-translated")
    p.add_argument("--file", required=True, help="translated_chunks.jsonl do Notebook Inference sinh ra")
    p.add_argument("--out", default="out")
    p.add_argument("--strict", action="store_true", help="từ chối cả chunk có cờ mềm")
    p.add_argument("--dry-run", action="store_true", help="chỉ kiểm tra và báo cáo, không ghi DB")
    p.add_argument("--overwrite-reviewed", action="store_true")
    p = sub.add_parser("import-model")
    p.add_argument("--file", required=True, help="model_info.json do Notebook Train sinh ra")
    p.add_argument("--activate", action="store_true")
    p.add_argument("--force", action="store_true", help="kích hoạt dù tệ hơn adapter đang dùng trên cùng tập val")
    p = sub.add_parser("review-export", help="Stage 4: xuất sheet review cho các chunk chứa đoạn bạn báo sai")
    p.add_argument("--refs", help='ví dụ "101-57,101-60:63" (dạng [chương-đoạn] trong file có số đoạn)')
    p.add_argument("--refs-file", help="file TXT chứa danh sách đoạn (mỗi dòng/ngăn bằng dấu phẩy)")
    p.add_argument("--out", default="out")
    p = sub.add_parser("review-import", help="Stage 4: nhập sheet review đã sửa")
    p.add_argument("--file", required=True)
    p.add_argument("--out", default="out")
    p.add_argument("--force", action="store_true")
    sub.add_parser("train-status", help="Stage 4: đã đủ chunk đã review để train lại chưa?")
    p = sub.add_parser("compare-models", help="so hai adapter trên cùng tập val")
    p.add_argument("--new", type=int)
    p.add_argument("--old", type=int)
    p = sub.add_parser("all")
    p.add_argument("--xlsx", required=True)
    p.add_argument("--out", default="out")
    p.add_argument("--val-chapters", default="")
    a = ap.parse_args()

    ints = lambda s: [int(x) for x in s.split(",") if x.strip()] if s else []
    db = DB.sqlite(a.sqlite) if a.sqlite else DB.sqlserver(C.SQLSERVER_CONN)
    try:
        if a.cmd == "init-db":
            cmd_init_db(db, a.full)
        elif a.cmd == "check-db":
            sys.exit(1 if cmd_check_db(db) else 0)
        else:
            if cmd_check_db(db, quiet=True):
                raise SystemExit("Schema chưa đủ; chạy init-db trước.")
            if a.cmd == "import-annotations":
                cmd_import_annotations(db, a.xlsx, a.sheet, a.include_unconfirmed, a.force)
            elif a.cmd == "sync-seeds":
                cmd_sync_seeds(db, a.seed_dir)
            elif a.cmd == "build-context":
                cmd_build_context(db, a.out)
            elif a.cmd == "qa-rules":
                cmd_qa_rules(db, a.out, sorted(parse_chapters(a.chapters) or []) or None)
            elif a.cmd == "export-train":
                vals = ([] if a.val_chapters == "none" else sorted(parse_chapters(a.val_chapters) or [])
                        if a.val_chapters else read_val_chapters())
                print(f"Tập val: {vals or '(không có)'}" + ("" if a.val_chapters else " (từ seed/val_chapters.txt)"))
                cmd_export_train(db, a.out, vals, sorted(parse_chapters(a.chapters) or []) or None,
                                 a.record_snapshots, a.strict, a.mode)
            elif a.cmd == "import-translated":
                cmd_import_translated(db, a.file, a.out, a.strict, a.dry_run, a.overwrite_reviewed)
            elif a.cmd == "import-model":
                cmd_import_model(db, a.file, a.activate, a.force)
            elif a.cmd == "review-export":
                txt = a.refs or ""
                if a.refs_file:
                    txt += " " + open(a.refs_file, encoding="utf-8-sig").read()
                cmd_review_export(db, txt, a.out)
            elif a.cmd == "review-import":
                cmd_review_import(db, a.file, a.out, a.force)
            elif a.cmd == "train-status":
                cmd_train_status(db)
            elif a.cmd == "compare-models":
                cmd_compare_models(db, a.new, a.old)
            elif a.cmd == "export-pending":
                cmd_export_pending(db, a.out, a.chapter, a.retranslate, a.unlabeled)
            elif a.cmd == "ingest":
                cmd_ingest(db, a.source, a.target, parse_chapters(a.chapters), a.target_start_at, a.out, a.overwrite,
                           a.line_paragraphs)
            elif a.cmd == "merge":
                cmd_merge(db, sorted(parse_chapters(a.chapters) or []), a.out)
            elif a.cmd == "all":
                cmd_import_annotations(db, a.xlsx)
                cmd_sync_seeds(db)
                cmd_build_context(db, a.out)
                cmd_qa_rules(db, a.out)
                cmd_export_train(db, a.out, sorted(parse_chapters(a.val_chapters) or []) or read_val_chapters())
    except BaseException:
        db.rollback()
        raise
    finally:
        db.conn.close()


if __name__ == "__main__":
    main()
