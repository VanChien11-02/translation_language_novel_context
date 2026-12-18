"""Nhập Excel, đồng bộ seed và nạp dữ liệu sách."""

import os
import re
from collections import Counter, defaultdict
from .runtime import C, utcnow
from .common import blank, nz, parse_names, pos, read_csv, sha, word_rx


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
                      f"SpeechStyle FROM {t('Characters')} WHERE BookId = ? AND ReviewStatus <> 'rejected'", [self.book_id]):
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
