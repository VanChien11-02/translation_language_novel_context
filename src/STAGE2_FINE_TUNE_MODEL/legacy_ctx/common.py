"""Tiện ích và kiểm tra schema của pipeline lịch sử."""

import csv
import hashlib
import os
import re
from .runtime import legacy_home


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
        print("\n=> Chạy:  python -m src.STAGE2_FINE_TUNE_MODEL.legacy_ctx.cli init-db   (SQL Server: sql/001_patch_v3.sql, nhớ backup trước)")
    elif not quiet:
        print("Schema đủ cho pipeline.")
    return bad


def cmd_init_db(db, full=False):
    if db.dialect == "sqlite":
        db.init_sqlite()
        print("Đã tạo schema SQLite (chạy thử).")
        return
    name = "020_schema_full_v3.sql" if full else "001_patch_v3.sql"
    path = os.path.join(legacy_home(), "sql", name)
    n = db.run_script(open(path, encoding="utf-8-sig").read())
    print(f"Đã chạy {n} batch từ sql/{name}")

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
