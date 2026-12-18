"""SQL Server persistence for the current human review of a chapter."""
import json
import re

from review_text import _digest, _identity, supplements_settings
from s3_common import sha256_text
from s3_import import parse_job_provenance
from step10_unlabeled import config_to_dict


def validate_settings(settings):
    if settings is None:
        return
    if (not isinstance(settings, dict) or settings.get("scope") not in ("chapter", "chunk")
            or any(type(settings.get(k)) is not bool for k in ("use_prev", "use_examples"))
            or settings.keys() - {"scope", "use_prev", "use_examples", "pronoun_config"}):
        raise ValueError("Cấu hình prompt không hợp lệ.")
    if "pronoun_config" in settings:
        cfg = settings["pronoun_config"]
        defaults = config_to_dict()
        if isinstance(cfg, dict):
            cfg = {"recent_paragraphs": 0, "confirmed_aliases": False, "reorder_only_when_truncated": False, **cfg}
        if (not isinstance(cfg, dict) or cfg.keys() != defaults.keys()
                or any(type(cfg[k]) is not type(v) for k, v in defaults.items()) or min(cfg["max_lines"], cfg["recent_paragraphs"]) < 0):
            raise ValueError("pronoun_config không hợp lệ.")


def _machine_rows(cur, chapter_id, lock=""):
    return cur.execute(f"""
        SELECT t.ChunkId,t.ParaStart,t.ParaEnd,t.TargetVI,t.SourceEN,t.SourceHash,
               t.ModelVersionId,j.ModelVersionId,j.Notes,j.JobStatus,j.JobId
        FROM dbo.TranslationChunks t{lock}
        LEFT JOIN dbo.TranslationJobs j{lock} ON j.JobId=t.LastJobId AND j.ChapterId=t.ChapterId
        WHERE t.ChapterId=? ORDER BY t.ParaStart""", chapter_id).fetchall()


def _targets(start, end, target):
    marks = list(re.finditer(r"(?m)^\[P([0-9]+)\] ", target))
    if (start is None or end is None or not marks or marks[0].start() != 0
            or [int(m[1]) for m in marks] != list(range(start, end))):
        raise ValueError("TargetVI hoặc phạm vi đoạn của chunk không hợp lệ.")
    return [target[m.end():marks[i+1].start()-1 if i+1 < len(marks) else len(target)]
            for i, m in enumerate(marks)]


def verify_baseline(cur, chapter_id, baseline, *, _lock=""):
    """Verify every source and imported target. Return ParaIndex -> (ParagraphId, ChunkId, ModelVersionId)."""
    _identity(baseline)
    chapter, machine, mapping = _verified_machine(cur, chapter_id, baseline["run_id"], baseline["fingerprint"],
                                                 baseline.get("metadata", {}), _lock)
    if chapter != baseline["chapter"] or machine != baseline["paragraphs"]:
        raise ValueError("Nội dung hoặc thứ tự đoạn không khớp bản máy.")
    return mapping


def _verified_machine(cur, chapter_id, run, fingerprint, metadata, lock):
    rows = cur.execute(f"""
        SELECT c.ChapterNumber,p.ParaIndex,p.ParagraphId,p.SourceEN
        FROM dbo.Chapters c{lock} JOIN dbo.ChapterParagraphs p{lock}
        ON p.ChapterId=c.ChapterId AND p.BookId=c.BookId AND p.ChapterNumber=c.ChapterNumber
        WHERE c.ChapterId=? ORDER BY p.ParaIndex""", chapter_id).fetchall()
    sources = {i: (pid, en) for _, i, pid, en in rows}
    mapping, machine, jobs = {}, [], set()
    for chunk, start, end, target, source, digest, model, job_model, notes, status, job in _machine_rows(cur, chapter_id, lock):
        provenance = parse_job_provenance(notes)
        if (not provenance or status != "imported" or not model or model != job_model
                or model != provenance["model_version_id"] or model != metadata.get("model_version_id", model)
                or provenance["run_id"] != run or provenance["run_fingerprint"] != fingerprint
                or provenance["pending_sha256"] != metadata.get("pending_sha256", provenance["pending_sha256"])):
            raise ValueError("Run, model hoặc provenance của job không khớp bản máy.")
        jobs.add(job)
        texts = _targets(start, end, target)
        if any(i not in sources for i in range(start, end)):
            raise ValueError("Phạm vi chunk không khớp đoạn trong chương.")
        if source != "\n".join(sources[i][1] for i in range(start, end)) or sha256_text(source) != digest:
            raise ValueError("Nguồn chương đã thay đổi so với chunk nhập.")
        for i, text in enumerate(texts, start):
            mapping[i] = sources[i][0], chunk, model
            machine.append([i, text])
    if not rows or len(jobs) != 1 or [i for i, _ in machine] != list(sources):
        raise ValueError("Nội dung, thứ tự đoạn hoặc job nhập không khớp bản máy.")
    return rows[0][0], machine, mapping


def load_review(cur, chapter_id):
    row = cur.execute("""
        SELECT RunId,RunFingerprint,BaselineHash,ReadUpto,ReviewStatus,Revision,PromptSettings
        FROM dbo.ChapterReviewProgress WITH (HOLDLOCK) WHERE ChapterId=?""", chapter_id).fetchone()
    if row is None:
        return None
    run, fingerprint, digest, upto, status, revision, settings = row
    _, machine, mapping = _verified_machine(cur, chapter_id, run, fingerprint, {}, " WITH (HOLDLOCK)")
    if _digest(machine) != digest:
        raise ValueError("SHA-256 của bản máy hiện tại không khớp với phiên review đã lưu.")
    targets = dict(machine)
    links = cur.execute("""
        SELECT p.ParaIndex,l.Flagged,l.ModelVersionId,c.CorrectionId,c.CorrectedVI,c.ErrorType,l.ParagraphId
        FROM dbo.ChapterReviewParagraphs l JOIN dbo.ChapterParagraphs p ON p.ParagraphId=l.ParagraphId
        LEFT JOIN dbo.TranslationCorrections c ON c.CorrectionId=l.CorrectionId
        WHERE l.ChapterId=? AND l.RunId=? AND l.RunFingerprint=? AND l.BaselineHash=?""",
        chapter_id, run, fingerprint, digest).fetchall()
    expected = {i: (pid, model) for i, (pid, _, model) in mapping.items()} if revision else {}
    if {i: (pid, model) for i, _, model, _, _, _, pid in links} != expected:
        raise ValueError("Liên kết đoạn hoặc model không khớp với review đã lưu.")
    settings = json.loads(settings) if settings else None
    validate_settings(settings)
    return dict(run_id=run, fingerprint=fingerprint, sha256=digest, read_upto=upto, status=status,
                revision=revision, prompt_settings=settings,
                paragraphs={i: dict(text=corrected if cid else targets[i], machine_text=targets[i], flagged=bool(flag), error_type=error,
                                    correction_id=cid, model_version_id=model)
                            for i, flag, model, cid, corrected, error, _ in links})


def managed_chapters(cur, book_id):
    return cur.execute("""SELECT c.ChapterNumber,c.ChapterId,r.ReviewStatus
        FROM dbo.Chapters c JOIN dbo.ChapterReviewProgress r WITH (HOLDLOCK) ON r.ChapterId=c.ChapterId
        WHERE c.BookId=? ORDER BY c.ChapterNumber""", book_id).fetchall()


def load_reviewed_chapters(cur, book_id):
    """Return verified, finalized targets keyed by chapter number and paragraph index."""
    chapters = {}
    for number, chapter_id, status in managed_chapters(cur, book_id):
        if status != "done":
            continue
        review = load_review(cur, chapter_id)
        paragraphs = {}
        for i, p in review["paragraphs"].items():
            edited = p["text"] != p["machine_text"]
            state = "edited" if edited else "accepted"
            if p["flagged"] or i > review["read_upto"]:
                state = "flagged"
            paragraphs[i] = dict(status=state, text=p["text"], error_type=p["error_type"])
        chapters[number] = dict(paragraphs=paragraphs, prompt_settings=review["prompt_settings"])
    return chapters


def persist_review(cur, chapter_id, baseline, expected_revision, changes, progress):
    if cur.connection.autocommit:
        raise ValueError("Cần transaction do caller quản lý.")
    cur.execute("IF @@TRANCOUNT=0 BEGIN TRANSACTION")
    cur.execute("SAVE TRANSACTION stage4_save")
    try:
        return _persist(cur, chapter_id, baseline, expected_revision, changes, progress)
    except Exception:
        if cur.execute("SELECT XACT_STATE()").fetchval() == 1:
            cur.execute("ROLLBACK TRANSACTION stage4_save")
        raise


def register_review(cur, chapter_id, baseline, *, allow_supplement=True):
    if cur.connection.autocommit:
        raise ValueError("Cần transaction do caller quản lý.")
    row = cur.execute("""
        SELECT Revision,RunId,RunFingerprint,BaselineHash FROM dbo.ChapterReviewProgress WITH (UPDLOCK,HOLDLOCK)
        WHERE ChapterId=?""", chapter_id).fetchone()
    identity = (baseline["run_id"], baseline["fingerprint"], baseline["sha256"])
    if row and tuple(row[1:]) != identity:
        raise ValueError("File review cũ hoặc sai run. Hãy đối chiếu revision trước khi lưu.")
    mapping = verify_baseline(cur, chapter_id, baseline, _lock=" WITH (UPDLOCK,HOLDLOCK)")
    settings = baseline.get("metadata", {}).get("prompt_settings")
    validate_settings(settings)
    existing = load_review(cur, chapter_id) if row else None
    if existing and existing["prompt_settings"] != settings:
        if allow_supplement and settings is None:
            return mapping, existing
        if not allow_supplement or not supplements_settings(existing["prompt_settings"], settings):
            raise ValueError("Cấu hình prompt không khớp với phiên review đã lưu.")
        cur.execute("UPDATE dbo.ChapterReviewProgress SET PromptSettings=? WHERE ChapterId=?",
                    json.dumps(settings, ensure_ascii=False), chapter_id)
        existing["prompt_settings"] = settings
    if not row:
        cur.execute("""INSERT dbo.ChapterReviewProgress
                    (ChapterId,RunId,RunFingerprint,BaselineHash,ReadUpto,ReviewStatus,Revision,PromptSettings)
                    VALUES (?,?,?,?,NULL,'in_progress',0,?)""", chapter_id, *identity,
                    json.dumps(settings, ensure_ascii=False) if settings is not None else None)
    return mapping, existing


def _persist(cur, chapter_id, baseline, expected_revision, changes, progress):
    mapping, existing = register_review(cur, chapter_id, baseline, allow_supplement=False)
    if expected_revision != (existing["revision"] if existing else 0):
        raise ValueError("File review cũ. Hãy đối chiếu revision trước khi lưu.")
    identity = (baseline["run_id"], baseline["fingerprint"], baseline["sha256"])
    upto, status = progress["read_upto"], progress["status"]
    if (set(changes) != mapping.keys() or status not in ("in_progress","done")
            or (upto is not None and (type(upto) is not int or upto not in mapping))
            or (status == "done" and upto is None)):
        raise ValueError("Danh sách đoạn hoặc tiến độ review không hợp lệ.")
    for i, machine in baseline["paragraphs"]:
        pid, chunk, model = mapping[i]
        val = changes[i]
        text, flag, error = val["text"], val["flagged"], val.get("error_type")
        if (not isinstance(text, str) or not text.strip() or type(flag) is not bool
                or error not in (None,"pronoun","emotion","terminology","meaning","style","missing","other")
                or (status == "done" and i > upto and not flag)):
            raise ValueError(f"Trạng thái, nội dung hoặc loại lỗi đoạn {i} không hợp lệ.")
        old = existing["paragraphs"].get(i) if existing else None
        cid = old["correction_id"] if old else None
        if text != machine or error is not None:
            if cid is None:
                cid = cur.execute("""
                    INSERT dbo.TranslationCorrections(ChunkId,ParagraphId,DraftVI,CorrectedVI,ErrorType)
                    OUTPUT inserted.CorrectionId VALUES (?,?,?,?,?)""", chunk,pid,machine,text,error).fetchval()
            elif (old["text"],old["error_type"]) != (text,error):
                cur.execute("UPDATE dbo.TranslationCorrections SET CorrectedVI=?,ErrorType=? WHERE CorrectionId=?",
                            text,error,cid)
        else:
            cid = None
        if old is None:
            cur.execute("""INSERT dbo.ChapterReviewParagraphs
                (ChapterId,RunId,RunFingerprint,BaselineHash,ParagraphId,ModelVersionId,CorrectionId,Flagged)
                VALUES (?,?,?,?,?,?,?,?)""", chapter_id,*identity,pid,model,cid,flag)
        elif (old["flagged"],old["correction_id"]) != (flag,cid):
            cur.execute("""UPDATE dbo.ChapterReviewParagraphs SET Flagged=?,CorrectionId=?
                WHERE ChapterId=? AND RunId=? AND RunFingerprint=? AND BaselineHash=? AND ParagraphId=?""",
                flag,cid,chapter_id,*identity,pid)
            if cid is None and old["correction_id"] is not None:
                cur.execute("DELETE dbo.TranslationCorrections WHERE CorrectionId=?",old["correction_id"])
    revision = expected_revision + 1
    cur.execute("""UPDATE dbo.ChapterReviewProgress SET ReadUpto=?,ReviewStatus=?,Revision=?,
                SavedAt=SYSUTCDATETIME() WHERE ChapterId=?""", upto,status,revision,chapter_id)
    return revision
