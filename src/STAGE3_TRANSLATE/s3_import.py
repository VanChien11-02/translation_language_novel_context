"""s3_import.py - NHẬP KẾT QUẢ DỊCH (translated_chunks_chN.jsonl) vào SQL Server: TranslationChunks + TranslationJobs.

Chỉ nhập chunk qua đủ cổng kiểm tra:
  1. chunk có kết quả và status ok / needs_review (failed không nhập; --only-ok để bỏ cả needs_review);
  2. chọn cặp run_id và run_fingerprint trước khi lấy dòng cuối của mỗi chunk. Đối chiếu nguồn, ngữ cảnh, phạm vi đoạn và nhãn với pending.
     Kết quả thiếu định danh hoặc băm bị bỏ qua với lý do legacy_unverified.
  3. nguồn trong DB KHÔNG đổi từ lúc xuất gói chờ dịch (băm SHA-256 của các đoạn gốc khớp source_hash của gói pending);
  4. chưa có chunk cùng (chương, ChunkIndex) trong DB (--replace chỉ thay chunk CHƯA duyệt; chunk đã duyệt IsReviewed = 1 không bao giờ bị thay).

Cách lưu (QUY ƯỚC của package này, cần bạn xác nhận):
  SourceEN  = các đoạn gốc nối bằng '\\n' (không nhãn), SourceHash = băm của chính chuỗi đó, khớp cách băm khi xuất.
  TargetVI  = mỗi dòng '[P<số đoạn THẬT trong chương>] bản dịch' (khác nhãn P1..Pn trong prompt), nên từ TargetVI luôn suy ra được đoạn nào
              dịch thành gì mà không phải chia lại chunk. s3_merge dùng được trực tiếp định dạng này.
  QaFlags   = các cờ của s3_checks (cắt ở 200 ký tự), thêm 'needs_review' nếu chunk còn cờ cứng nội dung.
  ModelName = '<model>:<adapter>' (tối đa 100 ký tự).
  TranslationJobs lưu nguồn định danh run trong Notes. Mỗi job ứng với một chương, file pending và provenance.
  Nếu TranslationChunks có cột SnapshotId thì lưu thêm TranslationContextSnapshots (ngữ cảnh đã render vào prompt; ParaEnd là cận trên MỞ như
  trong gói pending). Chapters.ChapterStatus chỉ được nâng lên 'translating' / 'translated', không bao giờ hạ xuống.

Mặc định lập kế hoạch. --apply mới ghi DB sau khi kiểm tra schema. Nếu thiếu run_manifest.json, cần --run, --run-fingerprint và --model-version-id.

  python s3_import.py --pending out --translated runs\\with_rules            (chạy thử)
  python s3_import.py --pending out --translated runs\\with_rules --apply
"""
import argparse
import glob
import hashlib
import json
import os
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import s3_common as C
import s3_db as DB
import s3_run as R
import s3_validate as V

import quality_checks as Q
import step3_import_db as S3
import step12_export as S12

CHUNK_COLS = ["ChapterId", "ChunkIndex", "SourceEN", "TargetVI", "SourceHash", "ContextHash", "ModelName", "InputTokens", "OutputTokens",
              "QaFlags", "IsReviewed"]
JOB_COLS = ["BookId", "ChapterId", "ModelVersionId", "JobStatus", "PendingFile", "ResultFile", "ChunkCount", "FailedCount", "ExportedAt", "ImportedAt"]
SNAP_COLS = ["BookId", "ChapterNumber", "ParaStart", "ParaEnd", "ContextHash", "ContextJson"]
STATUS_RANK = {"new": 0, "annotated": 1, "translating": 2, "translated": 3, "reviewed": 4, "completed": 5}
PROVENANCE_MARKER = "[s3-provenance]"
JOB_IDENTITY = ("run_id", "run_fingerprint", "model_version_id", "pending_sha256")


# ------------------------------------------------------------------ đọc file
def expand_files(specs, pattern):
    """Mỗi phần tử là file, mẫu glob hoặc thư mục (lấy các file khớp `pattern` bên trong). Không thấy gì -> FileNotFoundError."""
    found = []
    for spec in specs:
        if os.path.isdir(spec):
            hits = glob.glob(os.path.join(spec, pattern))
        elif any(c in spec for c in "*?["):
            hits = glob.glob(spec)
        else:
            hits = [spec] if os.path.exists(spec) else []
        if not hits:
            raise FileNotFoundError(f"không tìm thấy file nào cho: {spec}")
        found.extend(hits)
    return sorted({os.path.abspath(p) for p in found})


def load_pending(pending_specs):
    """Trả về pending theo chunk_id và thông tin file nguồn theo chương."""
    pending, files = {}, defaultdict(dict)
    for path in expand_files(pending_specs, "pending_chunks_ch*.jsonl"):
        path = Path(path)
        if path.name.startswith("pending_titles_"):
            continue
        payload = path.read_bytes()
        digest = hashlib.sha256(payload).hexdigest()
        exported = None
        try:
            if path.name.startswith("pending_chunks_"):
                manifest_path = path.with_name(path.stem.replace("pending_chunks_", "manifest_pending_", 1) + ".json")
                if manifest_path.is_file():
                    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                    if "pending_sha256" in manifest and manifest["pending_sha256"] != digest:
                        raise R.RunMismatch(f"digest pending không khớp manifest: {path}")
                    exported = manifest.get("created_at")
            records = [json.loads(line) for line in payload.split(b"\n") if line.strip()]
        except (ValueError, TypeError) as e:
            raise R.RunMismatch(f"pending hoặc manifest không hợp lệ: {path} ({e})") from e
        chapters = {rec["chapter"] for rec in records if rec.get("kind") != "title"}
        new_chapters = set()
        for chapter in chapters:
            previous = files.get(chapter)
            if previous and previous["pending_sha256"] != digest:
                raise R.RunMismatch(f"chương {chapter} có nhiều file pending khác digest, gồm {path}")
            if not previous:
                files[chapter].update(pending=path.name, pending_sha256=digest, exported_at=exported)
                new_chapters.add(chapter)
        for rec in records:
            if rec.get("kind") != "title" and rec["chapter"] in new_chapters:
                if rec["chunk_id"] in pending:
                    raise R.RunMismatch(f"chunk_id {rec['chunk_id']} bị trùng trong pending: {path}")
                pending[rec["chunk_id"]] = rec
    return pending, dict(files)


# ------------------------------------------------------------------ lập kế hoạch (thuần, không DB)
def qa_flags(row, limit=200):
    flags = list(row.get("reasons") or [])
    if "original_status" in row:
        flags[:0] = [f"original_status={row['original_status']}", f"qa_version={row['qa_version']}",
                     "rechecked_hard=" + "|".join(row["rechecked_hard"])]
    if row.get("status") == "needs_review" and "needs_review" not in flags:
        flags.insert(0, "needs_review")
    out = ""
    for f in flags:
        nxt = f if not out else out + "," + f
        if len(nxt) > limit:
            break
        out = nxt
    return out


def model_name(row):
    return f"{row.get('model') or 'unknown'}:{row.get('adapter') or '?'}"[:100]


def layout_conflicts(pending, existing):
    by_chapter = defaultdict(list)
    expected, conflicts = {}, []
    chapters = {rec["chapter"] for rec in pending.values()}
    for rec in pending.values():
        ch, idx = rec["chapter"], rec["chunk_index"]
        start, end = rec["para_start"], rec["para_end"]
        if (ch, idx) in expected:
            conflicts.append(f"chương {ch} có chunk index {idx} trùng trong pending")
        expected[ch, idx] = start, end
        if type(start) is not int or type(end) is not int or not 1 <= start < end:
            conflicts.append(f"chương {ch}, chunk {idx}: phạm vi pending không hợp lệ [{start}, {end})")
        else:
            by_chapter[ch].append((start, end, idx))
    for ch, pieces in by_chapter.items():
        end = 0
        for start, stop, idx in sorted(pieces):
            if start < end:
                conflicts.append(f"chương {ch}, chunk {idx}: pending [{start}, {stop}) chồng lấn phạm vi trước")
            end = max(end, stop)
    for (ch, idx), row in sorted(existing.items()):
        if ch not in chapters:
            continue
        actual = row["para_start"], row["para_end"]
        wanted = expected.get((ch, idx))
        if wanted != actual:
            conflicts.append(f"chương {ch}, chunk {idx} (DB id {row['chunk_id']}): phạm vi DB {actual}, pending {wanted or 'không có'}")
    return conflicts


def plan_import(pending, rows, sources, existing, replace=False, only_ok=False, expected_fp=None, *, expected_run_id=None, rejected=None,
                check_cfg=None, model_version_id=None):
    """Lập hành động ghi và lý do bỏ qua, chỉ công nhận chunk DB đã khớp đúng run."""
    plan, skipped = [], []
    rejected = rejected or {}
    allowed = ("ok",) if only_ok else V.OK_STATUS
    for cid, rec in pending.items():
        ch, t = rec["chapter"], rows.get(cid)
        current = existing.get((ch, rec["chunk_index"]))
        wanted_run = (expected_run_id, expected_fp, model_version_id)
        matched = current is not None and all(wanted_run) and (
            current["run_id"], current["run_fingerprint"], current["model_version_id"],
            current["para_start"], current["para_end"], current["source_hash"], current["context_hash"]
        ) == (*wanted_run, rec["para_start"], rec["para_end"], rec["source_hash"], rec.get("context_hash"))
        if current and current["is_reviewed"] and not matched:
            skipped.append((ch, cid, "protected_existing"))
            continue
        reason = None
        if t is None:
            reason = rejected.get(cid)
            if not reason and not matched:
                reason = "existing_conflict" if current else "not_translated"
        elif V.is_legacy(t):
            reason = "legacy_unverified"
        else:
            reasons, t = V.check_result(rec, t, expected_fp, expected_run_id=expected_run_id, check_cfg=check_cfg)
            if reasons:
                reason = reasons[0]
            elif t["status"] == "failed":
                reason = "failed"
            elif t["status"] not in allowed:
                reason = "needs_review_skipped"
            elif t.get("template_version") != rec.get("template_version"):
                raise R.RunMismatch(f"TemplateVersion của kết quả không khớp pending chunk {cid}")
        if reason:
            skipped.append((ch, cid, reason))
            continue
        if ch not in sources:
            skipped.append((ch, cid, "chapter_not_in_db"))
            continue
        span = list(range(rec["para_start"], rec["para_end"]))
        texts = [sources[ch].get(n) for n in span]
        if any(x is None for x in texts) or S12.sha("\n".join(texts)) != rec["source_hash"]:
            skipped.append((ch, cid, "source_changed"))
            continue
        target = None
        if t is not None:
            parsed = Q.paragraphs(t["output"])
            target = "\n".join(f"[P{n}] {parsed[pid]}" for pid, n in zip(t["para_ids"], span))
        if matched and (t is None or not replace or current["is_reviewed"] or target == current.get("target_vi")):
            skipped.append((ch, cid, "existing_match"))
            continue
        if current and not replace:
            skipped.append((ch, cid, "existing_conflict"))
            continue
        if current and (current["para_start"], current["para_end"]) != (rec["para_start"], rec["para_end"]):
            skipped.append((ch, cid, "layout_conflict"))
            continue
        if current and (current.get("has_correction") or current.get("has_example")):
            reason = "replace_blocked_correction" if current.get("has_correction") else "replace_blocked_example"
            skipped.append((ch, cid, reason))
            continue
        action, old_id = ("replace", current["chunk_id"]) if current else ("insert", None)
        plan.append(dict(action=action, old_chunk_id=old_id, chapter=ch, chunk_index=rec["chunk_index"], chunk_id=cid,
                         source_en="\n".join(texts), source_hash=rec["source_hash"], context_hash=rec["context_hash"],
                         target_vi=target,
                         model_name=model_name(t), in_tokens=t.get("tokens_in"), out_tokens=t.get("tokens_out"), qa_flags=qa_flags(t),
                         para_start=rec["para_start"], para_end=rec["para_end"], template_version=rec.get("template_version"),
                         old_range=current.get("stored_range", (current["para_start"], current["para_end"])) if current else None,
                         context_json=json.dumps({"context": rec["context"], "paras": rec["paras"], "prev": rec["prev"], "examples": rec["examples"]},
                                                 ensure_ascii=False, sort_keys=True)))
    return plan, skipped


def job_summary(chapter, pending, plan, skipped):
    """Số chunk của chương, số chunk đã có kết quả nhập được (mới nhập hoặc đã có sẵn trong DB), trạng thái job."""
    total = sum(1 for r in pending.values() if r["chapter"] == chapter)
    counts = Counter(why for c, _, why in skipped if c == chapter)
    ok = sum(1 for p in plan if p["chapter"] == chapter) + counts["existing_match"]
    status = "imported" if ok == total else ("failed" if ok == 0 else "partial")
    return dict(chunk_count=total, failed_count=total - ok, status=status, protected_existing=counts["protected_existing"])


# ------------------------------------------------------------------ đọc / ghi DB
def _in(n):
    return ",".join("?" * n)


REFERENCE_COLUMNS = (("TranslationCorrections", "ChunkId"), ("TranslationExamples", "SourceChunkId"))


def _check_reference_schema(cur):
    for table, field in REFERENCE_COLUMNS:
        if field.lower() not in {col["name"].lower() for col in DB.columns_of(cur, table)}:
            raise DB.SchemaError(f"{table}: không có cột {field}")


def load_db_state(cur, book_id, chapters, *, lock_for_apply=False):
    """Đọc nguồn và provenance của các chunk hiện có cho planner."""
    chs = sorted(chapters)
    lock = " WITH (UPDLOCK, HOLDLOCK)" if lock_for_apply else ""
    cur.execute(f"SELECT ChapterNumber, ChapterId, ChapterStatus FROM dbo.Chapters{lock} "
                f"WHERE BookId = ? AND ChapterNumber IN ({_in(len(chs))})", (book_id, *chs))
    ids, statuses = {}, {}
    for n, cid, st in cur.fetchall():
        ids[n], statuses[n] = cid, st
    cur.execute(f"SELECT ChapterNumber, ParaIndex, SourceEN FROM dbo.ChapterParagraphs{lock} "
                f"WHERE BookId = ? AND ChapterNumber IN ({_in(len(chs))})", (book_id, *chs))
    sources = defaultdict(dict)
    for n, i, text in cur.fetchall():
        sources[n][i] = text
    names = {c["name"].lower() for c in DB.columns_of(cur, "TranslationChunks")}
    job_link = next((name for name in ("LastJobId", "JobId") if name.lower() in names), None)
    required = {"parastart", "paraend", "modelversionid"}
    if not job_link or required - names:
        missing = sorted(required - names) + ([] if job_link else ["LastJobId/JobId"])
        raise DB.SchemaError("TranslationChunks thiếu cột: " + ", ".join(missing))
    _check_reference_schema(cur)
    snapshot_cols, snapshot_join = "NULL, NULL", ""
    if "snapshotid" in names:
        snapshot_cols = "s.ParaStart, s.ParaEnd"
        snapshot_lock = " WITH (HOLDLOCK)" if lock_for_apply else ""
        snapshot_join = (f" LEFT JOIN dbo.TranslationContextSnapshots s{snapshot_lock} ON s.SnapshotId = c.SnapshotId AND s.BookId = ch.BookId "
                         "AND s.ChapterNumber = ch.ChapterNumber AND s.ContextHash = c.ContextHash")
    ref_cols = ", ".join(f"CASE WHEN EXISTS (SELECT 1 FROM dbo.{table}{lock} WHERE {field} = c.ChunkId) THEN 1 ELSE 0 END"
                         for table, field in REFERENCE_COLUMNS)
    cur.execute("SELECT ch.ChapterNumber, c.ChunkIndex, c.ChunkId, c.IsReviewed, c.ParaStart, c.ParaEnd, "
                f"c.SourceHash, c.ContextHash, c.ModelVersionId, c.TargetVI, j.Notes, {snapshot_cols}, {ref_cols} FROM dbo.TranslationChunks c{lock} "
                "JOIN dbo.Chapters ch ON ch.ChapterId = c.ChapterId "
                f"LEFT JOIN dbo.TranslationJobs j ON j.JobId = c.{job_link} AND j.ChapterId = c.ChapterId AND j.ModelVersionId = c.ModelVersionId"
                f"{snapshot_join} WHERE ch.BookId = ? AND ch.ChapterNumber IN ({_in(len(chs))})", (book_id, *chs))
    existing = {}
    for n, i, cid, reviewed, start, end, source_hash, context_hash, mv, target, notes, s_start, s_end, correction, example in cur.fetchall():
        stored_range = start, end
        if s_start is not None and s_end is not None:
            if start not in (None, s_start) or end not in (None, s_end):
                start, end = None, None
            else:
                start, end = s_start, s_end
        provenance = parse_job_provenance(notes) or {}
        if provenance.get("model_version_id") != mv:
            provenance = {}
        existing[n, i] = dict(chunk_id=cid, is_reviewed=bool(reviewed), para_start=start, para_end=end,
                              source_hash=source_hash, context_hash=context_hash, model_version_id=mv, target_vi=target, stored_range=stored_range,
                              has_correction=bool(correction), has_example=bool(example),
                              run_id=provenance.get("run_id"), run_fingerprint=provenance.get("run_fingerprint"))
    return ids, statuses, dict(sources), existing


def _one(cur):
    r = cur.fetchone()
    return r[0] if r else None


def parse_job_provenance(notes):
    blocks = [line[len(PROVENANCE_MARKER):] for line in (notes or "").splitlines() if line.startswith(PROVENANCE_MARKER)]
    if len(blocks) != 1:
        return None
    try:
        data = json.loads(blocks[0])
        if any(not isinstance(data[field], str) or not data[field].strip()
               for field in ("run_id", "run_fingerprint", "pending_sha256")):
            return None
        if type(data["model_version_id"]) is not int or data["model_version_id"] <= 0:
            return None
        digest = data["pending_sha256"]
        if len(digest) == 64 and all(char in "0123456789abcdef" for char in digest):
            return data
    except (ValueError, KeyError, TypeError):
        return None


def _job_id(cur, chapter_id, provenance):
    cur.execute("SELECT JobId, Notes FROM dbo.TranslationJobs WITH (UPDLOCK, HOLDLOCK) "
                "WHERE ChapterId = ? AND ModelVersionId = ? ORDER BY JobId DESC", (chapter_id, provenance["model_version_id"]))
    for job_id, notes in cur.fetchall():
        previous = parse_job_provenance(notes)
        if previous and all(previous[field] == provenance[field] for field in JOB_IDENTITY):
            return job_id
    return None


def write_all(cur, book_id, chapter_ids, statuses, plan, pending, skipped, files, model_version_id=None, use_snapshots=True, now=None, *, provenance):
    """Ghi job + chunk + (snapshot) + trạng thái chương. Không commit. Trả về [(chương, job_status, số chunk ghi)]."""
    now = now or datetime.now(timezone.utc).replace(tzinfo=None)
    job_info = {}
    for ch in chapter_ids:
        context = dict(provenance, pending_sha256=files[ch]["pending_sha256"])
        notes = PROVENANCE_MARKER + R.canonical_json(context)
        if len(notes.encode("utf-16-le")) > 1000:
            raise R.RunMismatch(f"chương {ch}: provenance vượt giới hạn 500 ký tự của TranslationJobs.Notes")
        job_info[ch] = context, notes
    chunk_cols, job_cols = DB.columns_of(cur, "TranslationChunks"), DB.columns_of(cur, "TranslationJobs")
    names = {c["name"].lower() for c in chunk_cols}
    job_link = next((name for name in ("LastJobId", "JobId") if name.lower() in names), None)
    if not job_link:
        raise DB.SchemaError("TranslationChunks: không có cột LastJobId/JobId")
    with_snap = use_snapshots and "snapshotid" in names
    chunk_extra = [job_link] + (["SnapshotId"] if with_snap else []) + ["ModelVersionId", "ParaStart", "ParaEnd"]
    if "templateversion" in names:
        chunk_extra.append("TemplateVersion")
    job_template = any(c["name"].lower() == "templateversion" for c in job_cols)
    job_insert_cols = JOB_COLS + ["Notes"] + (["TemplateVersion"] if job_template else [])
    DB.check_insert(chunk_cols, "TranslationChunks", CHUNK_COLS + chunk_extra)
    DB.check_insert(job_cols, "TranslationJobs", job_insert_cols)
    if any(p["action"] == "replace" for p in plan):
        _check_reference_schema(cur)
    snap_template = False
    if with_snap:
        snap_cols = DB.columns_of(cur, "TranslationContextSnapshots")
        snap_template = any(c["name"].lower() == "templateversion" for c in snap_cols)
        DB.check_insert(snap_cols, "TranslationContextSnapshots", SNAP_COLS + (["TemplateVersion"] if snap_template else []))
    templates = defaultdict(set)
    for rec in pending.values():
        templates[rec["chapter"]].add(rec.get("template_version"))
    if job_template or snap_template or "TemplateVersion" in chunk_extra:
        for ch, versions in templates.items():
            if len(versions) != 1 or not next(iter(versions)):
                raise R.RunMismatch(f"chương {ch}: pending thiếu hoặc có nhiều template_version")
    outcome = []
    for ch in sorted(templates):
        info, js = files.get(ch, {}), job_summary(ch, pending, plan, skipped)
        if ch not in chapter_ids:
            continue
        chapter_id, mine = chapter_ids[ch], [p for p in plan if p["chapter"] == ch]
        exported = datetime.strptime(info["exported_at"], "%Y-%m-%d %H:%M:%S") if info.get("exported_at") else now
        jargs = (model_version_id, js["status"], info.get("result"), js["chunk_count"], js["failed_count"], exported, now)
        context, notes = job_info[ch]
        job_id = _job_id(cur, chapter_id, context)
        if job_id is None:
            params = (book_id, chapter_id, jargs[0], jargs[1], info.get("pending"), *jargs[2:], notes)
            if job_template:
                params += (next(iter(templates[ch])),)
            cur.execute(f"INSERT INTO dbo.TranslationJobs ({', '.join(job_insert_cols)}) "
                        f"OUTPUT INSERTED.JobId VALUES ({_in(len(params))})", params)
            job_id = _one(cur)
        else:
            cur.execute("UPDATE dbo.TranslationJobs SET ModelVersionId = ?, JobStatus = ?, ResultFile = COALESCE(?, ResultFile), "
                        "ChunkCount = ?, FailedCount = ?, ImportedAt = ? WHERE JobId = ?", (*jargs[:5], now, job_id))
        for p in mine:
            vals = [chapter_id, p["chunk_index"], p["source_en"], p["target_vi"], p["source_hash"], p["context_hash"], p["model_name"],
                    p["in_tokens"], p["out_tokens"], p["qa_flags"], 0]
            extra_vals = {job_link: job_id, "ModelVersionId": model_version_id, "TemplateVersion": p["template_version"],
                          "ParaStart": p["para_start"], "ParaEnd": p["para_end"]}
            if with_snap:
                extra_vals["SnapshotId"] = _snapshot(cur, book_id, p, snap_template)
            vals.extend(extra_vals[name] for name in chunk_extra)
            cols = CHUNK_COLS + chunk_extra
            if p["action"] != "replace":
                cur.execute(f"INSERT INTO dbo.TranslationChunks ({', '.join(cols)}) VALUES ({_in(len(cols))})", tuple(vals))
                continue
            changes = [f"{name} = ?" for name in cols[2:]]
            guards = ["ChunkId = ?", "ChapterId = ?", "ChunkIndex = ?", "IsReviewed = 0"]
            params = [*vals[2:]]
            if "updatedat" in names:
                changes.append("UpdatedAt = ?")
                params.append(now)
            if not with_snap and "snapshotid" in names:
                changes.append("SnapshotId = NULL")
            params.extend((p["old_chunk_id"], chapter_id, p["chunk_index"]))
            for column, old in zip(("ParaStart", "ParaEnd"), p["old_range"]):
                if old is None:
                    guards.append(f"{column} IS NULL")
                else:
                    guards.append(f"{column} = ?")
                    params.append(old)
            for table, field in REFERENCE_COLUMNS:
                guards.append(f"NOT EXISTS (SELECT 1 FROM dbo.{table} WITH (UPDLOCK, HOLDLOCK) WHERE {field} = ?)")
                params.append(p["old_chunk_id"])
            cur.execute(f"UPDATE dbo.TranslationChunks SET {', '.join(changes)} WHERE {' AND '.join(guards)}", tuple(params))
            if cur.rowcount != 1:
                raise R.RunMismatch(f"chunk {p['old_chunk_id']} đã thay đổi hoặc có tham chiếu sau khi lập kế hoạch")
        new = "translated" if js["status"] == "imported" else "translating"
        before = tuple(status for status, rank in STATUS_RANK.items() if rank < STATUS_RANK[new])
        if statuses.get(ch) in before:
            cur.execute("UPDATE dbo.Chapters SET ChapterStatus = ?, TranslatedAt = ?, UpdatedAt = ? "
                        f"WHERE ChapterId = ? AND ChapterStatus IN ({_in(len(before))})", (new, now, now, chapter_id, *before))
        outcome.append((ch, js["status"], len(mine)))
    return outcome


def _snapshot(cur, book_id, p, with_template=False):
    key = (book_id, p["chapter"], p["para_start"], p["para_end"], p["context_hash"])
    tpl = ", TemplateVersion" if with_template else ""
    cur.execute(f"SELECT SnapshotId, ContextJson{tpl} FROM dbo.TranslationContextSnapshots WITH (UPDLOCK, HOLDLOCK) "
                "WHERE BookId = ? AND ChapterNumber = ? AND ParaStart = ? AND ParaEnd = ? AND ContextHash = ?", key)
    previous = cur.fetchone()
    if previous is not None:
        try:
            same = R.canonical_json(json.loads(previous[1])) == R.canonical_json(json.loads(p["context_json"]))
        except (TypeError, ValueError):
            same = False
        if not same or (with_template and previous[2] != p["template_version"]):
            raise R.RunMismatch(f"snapshot {previous[0]} có nội dung hoặc template không khớp chunk {p['chunk_id']}")
        return previous[0]
    cols = SNAP_COLS + (["TemplateVersion"] if with_template else [])
    params = (*key, p["context_json"], *((p["template_version"],) if with_template else ()))
    cur.execute(f"INSERT INTO dbo.TranslationContextSnapshots ({', '.join(cols)}) "
                f"OUTPUT INSERTED.SnapshotId VALUES ({_in(len(params))})", params)
    return _one(cur)


# ------------------------------------------------------------------ chạy
def print_summary(plan, skipped, outcome, apply):
    by = Counter(p["chapter"] for p in plan)
    sk = defaultdict(Counter)
    for ch, _, why in skipped:
        sk[ch][why] += 1
    for ch, cid, why in skipped:
        if why == "protected_existing" or why.startswith("replace_blocked_"):
            print(f"chương {ch}, chunk {cid}: {why}")
    for p in plan:
        if p["action"] == "replace":
            print(f"chương {p['chapter']}, chunk {p['chunk_id']}: thay DB id {p['old_chunk_id']}")
    for ch in sorted(set(by) | set(sk)):
        job = next((o[1] for o in outcome if o[0] == ch), "-")
        if protected := sk[ch]["protected_existing"]:
            job += f" ({protected} chunk được bảo vệ)"
        print(f"chương {ch}: nhập {by[ch]} chunk; bỏ " + (", ".join(f"{k}={v}" for k, v in sk[ch].items()) or "0") + f"; job={job}")
    print(f"\nTổng: nhập {len(plan)} chunk ({sum(1 for p in plan if p['action'] == 'replace')} thay thế), bỏ {len(skipped)}.")
    print(f"protected_existing={sum(counts['protected_existing'] for counts in sk.values())}")
    print("Đã LƯU vào DB." if apply else "[KẾ HOẠCH] Thêm --apply để lưu.")


def _check_model_template(cur, model_version_id, pending, records, key, manifest):
    from model_adapter import PRESETS

    cur.execute("SELECT TemplateVersion, BaseModel, Hyperparams FROM dbo.ModelVersions WHERE ModelVersionId = ?", (model_version_id,))
    registered = cur.fetchone()
    if not registered:
        raise R.RunMismatch(f"ModelVersionId {model_version_id} không tồn tại")
    version, base_model, hyperparams = registered
    if not version or not base_model:
        raise R.RunMismatch(f"ModelVersionId {model_version_id} thiếu TemplateVersion hoặc BaseModel")
    identity = (manifest or {}).get("identity") or {}
    if identity.get("template_version") and identity["template_version"] != version:
        raise R.RunMismatch(f"TemplateVersion của model {model_version_id} không khớp run_manifest.json")
    if identity.get("base_model") and str(identity["base_model"]).casefold() != base_model.casefold():
        raise R.RunMismatch(f"BaseModel của model {model_version_id} không khớp run_manifest.json")
    run_records = [(path, row) for path, row in records if R.run_key(row) == key]
    if not identity.get("base_model") and not any(row.get("model") for _, row in run_records):
        raise R.RunMismatch(f"run thiếu thông tin model để đối chiếu BaseModel của ModelVersionId {model_version_id}")
    for path, row in run_records:
        model = row.get("model")
        if model in (None, ""):
            continue
        resolved = PRESETS.get(model, {}).get("name", model) if isinstance(model, str) else None
        if resolved is None or resolved.casefold() != base_model.casefold():
            raise R.RunMismatch(f"chunk {row['chunk_id']} trong {path} có model={model!r}, khác BaseModel của ModelVersionId {model_version_id}")
    for cid, rec in pending.items():
        if rec.get("template_version") != version:
            raise R.RunMismatch(f"TemplateVersion của model {model_version_id} không khớp pending chunk {cid}")
    try:
        params = json.loads(hyperparams) if hyperparams else {}
        if not isinstance(params, dict):
            raise ValueError("Hyperparams phải là JSON object")
    except (ValueError, TypeError) as e:
        raise R.RunMismatch(f"ModelVersionId {model_version_id} có Hyperparams không hợp lệ: {e}") from e
    # Registry adapter_sha256 băm riêng Safetensors. Stage 3 adapter_digest băm cả trọng số và cấu hình.
    for field, manifest_value in (("adapter_digest", identity.get("adapter_digest")),
                                  ("adapter_sha256", (manifest or {}).get("adapter_sha256"))):
        registered_hash = params.get(field)
        if not registered_hash:
            continue
        claims = [(path, row[field]) for path, row in run_records if row.get(field)]
        if manifest_value:
            claims.append(("run_manifest.json", manifest_value))
        if not claims:
            print(f"CẢNH BÁO: run thiếu {field} để đối chiếu với ModelVersionId {model_version_id}")
        for origin, value in claims:
            if not isinstance(value, str) or value.casefold() != str(registered_hash).casefold():
                raise R.RunMismatch(f"{field} trong {origin} không khớp ModelVersionId {model_version_id}")
    return version


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pending", nargs="+", required=True, help="file / thư mục / glob pending_chunks_chN.jsonl (kèm manifest_pending_chN.json nếu có)")
    ap.add_argument("--translated", nargs="+", required=True, help="file / thư mục / glob translated_chunks_chN.jsonl")
    ap.add_argument("--replace", action="store_true", help="thay chunk đã có nhưng CHƯA duyệt")
    ap.add_argument("--only-ok", action="store_true", help="bỏ cả chunk needs_review")
    ap.add_argument("--run", help="run_id của lần dịch cần nhập")
    ap.add_argument("--run-fingerprint", help="fingerprint của lần dịch cần nhập (bắt buộc cùng --run nếu thiếu manifest)")
    ap.add_argument("--model-version-id", type=int, help="ModelVersionId trong DB (bắt buộc nếu thiếu manifest hoặc dòng kết quả không khai báo)")
    ap.add_argument("--no-snapshots", action="store_true", help="không lưu TranslationContextSnapshots")
    ap.add_argument("--apply", action="store_true", help="lưu vào DB (mặc định chỉ lập kế hoạch)")
    args = ap.parse_args(argv)

    try:
        pending, files = load_pending(args.pending)
        paths = [p for p in expand_files(args.translated, "translated_chunks_ch*.jsonl")
                 if not os.path.basename(p).startswith("translated_titles_")]
        records = R.read_rows(paths)
        if not pending or not paths:
            raise R.RunMismatch("cần file chunk pending và kết quả dịch")
        key, identity_source, manifest = R.choose_run(records, paths, run_id=args.run, fingerprint=args.run_fingerprint, require_flags=True)
        evidence = R.require_strict_run(records + R.read_rows(R.find_title_files(args.translated)), key, manifest)
        check_cfg = V.manifest_check_config(manifest)
        selected = R.select_rows([(p, r) for p, r in records if r.get("kind") != "title"], key)
        rows = selected.rows
        mv = args.model_version_id
        if identity_source == "flags" and mv is None:
            raise R.RunMismatch("import thiếu run_manifest.json, cần --model-version-id")
        if mv is not None and mv <= 0:
            raise R.RunMismatch("--model-version-id phải là số nguyên dương")
        for path, row in records:
            model_id = row.get("model_version_id")
            if R.run_key(row) != key or model_id is None:
                continue
            if type(model_id) is not int or model_id <= 0 or (mv is not None and model_id != mv):
                raise R.RunMismatch(f"chunk {row['chunk_id']} trong {path} có model_version_id={model_id!r} không khớp model của run ({mv})")
            mv = model_id
        if mv is None:
            raise R.RunMismatch("dòng kết quả không khai báo ModelVersionId, cần --model-version-id")
    except R.RunMismatch as e:
        print("DỪNG:", e)
        return 2

    for cid, path in selected.paths.items():
        if cid in pending:
            files[pending[cid]["chapter"]].setdefault("result", os.path.basename(path))
    chapters = sorted({r["chapter"] for r in pending.values()})
    run_id, expected_fp = key
    provenance = dict(identity_source=identity_source, run_id=run_id, run_fingerprint=expected_fp, model_version_id=mv, **evidence)
    print(f"adapter_evidence: {evidence['adapter_evidence']}")
    print(f"identity_source: {identity_source}")
    qa_source = "manifest" if check_cfg is not None else "default"
    print(f"qa_config_source: {qa_source}" + (" (không có cấu hình QA của run)" if check_cfg is None else ""))
    if selected.ignored:
        print("Bỏ dòng ngoài lựa chọn: " + ", ".join(f"{k}={v}" for k, v in sorted(selected.ignored.items())))
    print(f"{len(pending)} chunk trong gói pending (chương {chapters[0]}-{chapters[-1]}), {len(rows)} có kết quả.")

    def work(cur):
        _check_model_template(cur, mv, pending, records, key, manifest)
        book_id = S3.get_book_id(cur, S3.BOOK_KEY)
        ids, statuses, sources, existing = load_db_state(cur, book_id, chapters, lock_for_apply=args.apply)
        if conflicts := layout_conflicts(pending, existing):
            raise R.RunMismatch("xung đột bố cục chunk:\n" + "\n".join(conflicts))
        plan, skipped = plan_import(pending, rows, sources, existing, args.replace, args.only_ok, expected_fp,
                                    expected_run_id=run_id, rejected=selected.rejected, check_cfg=check_cfg, model_version_id=mv)
        if args.apply:
            outcome = write_all(cur, book_id, ids, statuses, plan, pending, skipped, files, mv, not args.no_snapshots, provenance=provenance)
        else:
            outcome = [(ch, job_summary(ch, pending, plan, skipped)["status"], sum(p["chapter"] == ch for p in plan))
                       for ch in chapters if ch in ids]
        return plan, skipped, outcome

    try:
        plan, skipped, outcome = DB.run_transaction(work, args.apply)
    except (R.RunMismatch, DB.SchemaError) as e:
        print("DỪNG:", e)
        return 2
    print_summary(plan, skipped, outcome, args.apply)
    return 0


if __name__ == "__main__":
    sys.exit(main())
