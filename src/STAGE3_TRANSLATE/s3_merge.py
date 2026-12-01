"""s3_merge.py - GHÉP kết quả dịch thành file đọc cho từng chương (chế độ 'đọc' của Stage 3). Không cần DB: chỉ đọc file jsonl.

Với mỗi chương tạo trong --out:
  chuong_N_vi.txt        bản đọc: 'Chương N', các đoạn cách nhau một dòng trống, '***' giữa các cảnh
  chuong_N_vi_refs.txt   cùng nội dung nhưng mỗi đoạn có tham chiếu '[N-đoạn]' ở đầu (vd [101-57]) để báo lỗi ở Stage 4;
                         đoạn thuộc chunk cần xem lại (needs_review) có thêm dấu ⚠
  chuong_N_flags.csv     danh sách chunk: trạng thái, cờ cứng / mềm, số lần thử, chi tiết cờ, để biết chỗ nào nên đọc kỹ
Chunk failed hoặc chưa dịch được thay bằng dòng '【CHƯA DỊCH】 <câu tiếng Anh gốc>' để không mất mạch truyện.
Dấu '***' lấy từ trường scene_start của gói pending (có từ bản s3_export_pending mới); gói pending cũ thì không có '***'.

  python s3_merge.py --translated runs\\with_rules --pending out --out out\\doc
  python s3_merge.py --translated translated_chunks_ch101.jsonl --preview --out out\\doc

Tiêu đề chương ('Chương 101: Tên chương'): lấy theo thứ tự ưu tiên
  1. tiêu đề tiếng Việt do bạn đặt:  --title-vi 101="Cẩm nang du hành"   hoặc   --titles-vi titles_review.csv (cột chapter,title_vi)
  2. tiêu đề do MODEL dịch: translated_titles_chN.jsonl (cùng thư mục kết quả; s3_export_pending xuất pending_titles_chN.jsonl, s3_translate dịch)
  3. tiêu đề tiếng Anh: title_en trong manifest_pending_chN.json, hoặc --en <file EN> (dòng 'Chapter N: ...')
  4. không có: chỉ in 'Chương 101'.
Luôn ghi titles_review.csv (chapter, title_en, title_machine, title_vi, source): sửa ô title_vi rồi chạy lại với --titles-vi <file đó>.
"""
import argparse
import csv
import glob
import json
import os
import re
import sys
from collections import Counter

import s3_common as C
import s3_import as I
import s3_run as R
import s3_validate as V
from s3_run import find_title_files

import quality_checks as Q

OK_STATUS = ("ok", "needs_review")
MISSING = "【CHƯA DỊCH】"
PREVIEW = "XEM TRƯỚC, CHƯA XÁC THỰC"


def chunk_files(specs, prefix):
    paths = [p for p in I.expand_files(specs, f"{prefix}_chunks_ch*.jsonl")
             if p.endswith(".jsonl") and not os.path.basename(p).startswith(f"{prefix}_titles_")]
    if not paths:
        raise FileNotFoundError(f"không tìm thấy file {prefix}_chunks")
    return paths


def load_for_merge(translated_specs, *, run_id=None, fingerprint=None, preview=False, trust_legacy=False):
    chunk_paths = chunk_files(translated_specs, "translated")
    title_paths = find_title_files(translated_specs)
    chunks, titles = R.read_rows(chunk_paths), R.read_rows(title_paths)
    records = chunks + titles
    key, source, manifest = R.choose_run(records, chunk_paths + title_paths, run_id=run_id, fingerprint=fingerprint,
                                         allow_unmanifested=preview, require_flags=not preview)
    if not preview:
        R.require_strict_run(records, key, manifest)
    compat_mode, reasons = R.compatibility_info([row for _, row in records if R.run_key(row) == key], manifest)
    allow_legacy = preview and (trust_legacy or key is None)
    return (R.select_rows(chunks, key, trust_legacy=allow_legacy, preview=preview),
            R.select_rows(titles, key, trust_legacy=allow_legacy, preview=preview), key, source, manifest, compat_mode, reasons)


def qa_downgrade(row):
    if row.get("original_status") == "ok" and row.get("status") == "needs_review" and row.get("qa_version"):
        return {field: row.get(field) for field in
                ("chunk_id", "chapter", "status", "original_status", "rechecked_hard", "qa_version")}


def merge_chapter(chapter, rows, pending, expected_fp=None, trust_legacy=False, *, expected_run_id=None, preview=None, rejected=None, check_cfg=None):
    """Ghép một chương từ các dòng đã chọn và bản ghi pending tương ứng."""
    if preview is None:
        preview = not pending
    pend = sorted((r for r in pending.values() if r["chapter"] == chapter), key=lambda r: r["chunk_index"])
    entries, flags, invalid, downgrades = [], [], Counter(), []
    units = [(rec, rows.get(rec["chunk_id"])) for rec in pend]
    if not pend and preview:
        units = [(None, r) for r in sorted((r for r in rows.values() if r.get("chapter") == chapter),
                                           key=lambda r: r["chunk_index"] if type(r.get("chunk_index")) is int else -1)]
    for k, (rec, row) in enumerate(units):
        scene = bool(rec and rec.get("scene_start") and k > 0)
        reason = (rejected or {}).get(rec["chunk_id"], "") if row is None and rec is not None else ""
        if row is not None and rec is not None:
            reasons, row = V.check_result(rec, row, expected_fp, trust_legacy, expected_run_id=expected_run_id, check_cfg=check_cfg)
            reason = next(iter(reasons), "")
        if row is not None and not reason:
            status = row.get("status")
            if status not in OK_STATUS:
                reason = "failed" if status == "failed" else "bad_status"
            elif not row.get("para_ids") or len(row["para_ids"]) != len(row.get("para_numbers") or []):
                reason = "bad_para_ids"
        ok = row is not None and not reason
        if ok:
            parsed = Q.paragraphs(row.get("output", ""))
            kind = "review" if row["status"] == "needs_review" else "ok"
            pairs = [(num, parsed.get(pid)) for pid, num in zip(row["para_ids"], row["para_numbers"])]
            if any(not t for _, t in pairs):
                ok, reason = False, "bad_output"
        if reason:
            invalid[reason] += 1
        if ok:
            items = [(num, text, kind) for num, text in pairs]
        elif rec is not None:
            items = [(p["para"], f"{MISSING} {p['text']}", "missing") for p in rec["paras"]]
        else:
            lo, hi = row["para_start"], row["para_end"] - 1
            items = [(lo, f"{MISSING} (đoạn {lo}-{hi})", "missing")]
        for i, (num, text, kind_) in enumerate(items):
            entries.append(dict(para=num, text=text, kind=kind_, scene_before=scene and i == 0))
            if preview:
                entries[-1]["preview"] = True
        ref = row or {}
        legacy = bool(ok and V.is_legacy(ref))
        if ok and (downgrade := qa_downgrade(ref)):
            downgrades.append(downgrade)
        if preview:
            validated = "no"
        elif reason:
            validated = f"invalid:{reason}"
        elif row is None:
            validated = "missing"
        else:
            validated = "legacy_trusted" if legacy else "yes"
        flags.append(dict(chapter=chapter, chunk_index=(rec or ref).get("chunk_index"), para_start=(rec or ref).get("para_start"),
                          para_end=(rec or ref).get("para_end", 0) - 1, status=ref.get("status", "not_translated"), invalid_reason=reason,
                          validated=validated, validation_note="legacy_unverified" if legacy else "",
                          hard=",".join(ref.get("hard") or []), soft=",".join(ref.get("soft") or []),
                          original_status=ref.get("original_status", ""), rechecked_hard=",".join(ref.get("rechecked_hard") or []),
                          qa_version=ref.get("qa_version", ""), calls=ref.get("calls", ""), split=ref.get("split", ""),
                          details=json.dumps(ref.get("details", {}), ensure_ascii=False)[:300]))
    return dict(entries=entries, flags=flags, counts=Counter(e["kind"] for e in entries), invalid=invalid,
                validated=bool(pend) and not preview, qa_downgraded=downgrades)


def heading(chapter, title=None):
    return f"Chương {chapter}: {title}" if title else f"Chương {chapter}"


def render(chapter, entries, refs=False, title=None, *, preview=False, compat_banner=None):
    lines = [heading(chapter, title), ""]
    if preview:
        lines[:0] = [PREVIEW, *([compat_banner] if compat_banner else []), ""]
    for e in entries:
        if e["scene_before"]:
            lines += ["***", ""]
        prefix = f"[{chapter}-{e['para']}]{'⚠' if e['kind'] == 'review' else ''} " if refs else ""
        lines += [prefix + e["text"], ""]
    return "\n".join(lines)


def write_chapter(out_dir, chapter, merged, title=None, *, preview=False, compat_banner=None):
    os.makedirs(out_dir, exist_ok=True)
    paths = []
    suffix = ".preview" if preview else ""
    for name, refs in ((f"chuong_{chapter}_vi.txt", False), (f"chuong_{chapter}_vi_refs.txt", True)):
        p = os.path.join(out_dir, name + suffix)
        with open(p, "w", encoding="utf-8", newline="\n") as f:
            f.write(render(chapter, merged["entries"], refs, title, preview=preview, compat_banner=compat_banner))
        paths.append(p)
    p = os.path.join(out_dir, f"chuong_{chapter}_flags.csv{suffix}")
    with open(p, "w", encoding="utf-8-sig", newline="") as f:
        wr = csv.DictWriter(f, fieldnames=["chapter", "chunk_index", "para_start", "para_end", "status", "invalid_reason", "validated",
                                           "validation_note", "hard", "soft", "original_status", "rechecked_hard", "qa_version",
                                           "calls", "split", "details"])
        wr.writeheader()
        wr.writerows(merged["flags"])
    paths.append(p)
    return paths


def titles_from_en(path):
    """{chương: tiêu đề EN} từ các dòng 'Chapter N: Tên chương' của file EN (cách đọc giống s3_ingest)."""
    import align_clean as AC
    paras = [AC.norm_src(p) for p in AC.read_paras(path)]
    chapters, _ = AC.split_chapters(paras, AC.CH_SRC)
    return {ch: (d.get("title") or "").strip() for ch, d in chapters.items() if (d.get("title") or "").strip()}


def titles_from_manifests(pending_specs):
    """{chương: title_en} từ manifest_pending_chN.json nằm cạnh các file pending (có từ bản s3_export_pending mới)."""
    out = {}
    for path in chunk_files(pending_specs, "pending") if pending_specs else []:
        parent, base = os.path.split(path)
        man = os.path.join(parent, os.path.splitext(base.replace("pending_chunks_", "manifest_pending_", 1))[0] + ".json")
        if os.path.exists(man):
            with open(man, encoding="utf-8") as f:
                d = json.load(f)
            if d.get("title_en"):
                out[d["chapter"]] = d["title_en"]
    return out


def titles_vi(pairs, csv_path=None):
    """{chương: tiêu đề tiếng Việt} từ các cặp 'N=Tên chương' (--title-vi) và/hoặc file csv có cột chapter,title_vi (--titles-vi). Cặp đứng sau thắng."""
    out = {}
    if csv_path:
        with open(csv_path, encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                if (r.get("title_vi") or "").strip():
                    out[int(r["chapter"])] = r["title_vi"].strip()
    for p in pairs or []:
        n, sep, t = p.partition("=")
        if not sep or not n.strip().isdigit() or not t.strip():
            raise ValueError(f"--title-vi phải có dạng SỐ=Tên chương, nhận được: {p!r}")
        out[int(n)] = t.strip()
    return out


def clean_title(text):
    """Gọn dòng, bỏ ngoặc kép bao quanh và tiền tố 'Chương N:' nếu model lỡ lặp lại."""
    t = " ".join((text or "").split()).strip(" \"“”'")
    return re.sub(r"^Chương\s*\d+\s*[:.\-–]\s*", "", t).strip()


def load_pending_titles(pending_chunk_paths):
    """Đọc pending_titles_chN.jsonl cạnh từng file pending_chunks_chN.jsonl."""
    out = {}
    for path in pending_chunk_paths:
        parent, base = os.path.split(path)
        if base.startswith("pending_chunks_"):
            sibling = os.path.join(parent, base.replace("pending_chunks_", "pending_titles_", 1))
            if os.path.isfile(sibling):
                for rec in C.read_jsonl(sibling):
                    out[rec["chunk_id"]] = rec
    return out


def titles_machine(rows, pending_titles=None, expected_fp=None, trust_legacy=False, *, expected_run_id=None, issues=None, downgrades=None,
                   check_cfg=None):
    """{chương: tiêu đề} từ các dòng cuối đã chọn. pending_titles=None dùng khi xem trước không có pending."""
    out = {}
    if issues is None:
        issues = Counter()
    for cid, row in rows.items():
        if pending_titles is not None:
            rec = pending_titles.get(cid)
            if rec is None:
                issues["no_pending_title"] += 1
                continue
            reasons, row = V.check_result(rec, row, expected_fp, trust_legacy, expected_run_id=expected_run_id, check_cfg=check_cfg)
            if reasons:
                issues[reasons[0]] += 1
                continue
        if row.get("status") not in OK_STATUS or not row.get("para_ids"):
            continue
        title = clean_title(Q.paragraphs(row.get("output", "")).get(row["para_ids"][0], ""))
        if title:
            out[row["chapter"]] = title
            if V.is_legacy(row):
                issues["legacy_trusted"] += 1
            if downgrades is not None and (downgrade := qa_downgrade(row)):
                downgrades.append(downgrade)
    return out


def resolve_title(chapter, vi, machine, en_manifest, en_file):
    """(tiêu đề, nguồn) với nguồn 'vi' (bạn đặt) | 'machine' (model dịch) | 'en' (tiếng Anh) | None. Ưu tiên theo thứ tự đó."""
    if chapter in vi:
        return vi[chapter], "vi"
    if chapter in machine:
        return machine[chapter], "machine"
    en = en_manifest.get(chapter) or en_file.get(chapter)
    return (en, "en") if en else (None, None)


def write_titles_review(out_dir, rows, *, preview=False):
    """titles_review.csv (UTF-8 có BOM, mở bằng Excel): chapter, title_en, title_machine, title_vi, source.
    title_vi được điền sẵn bằng tiêu đề đang dùng nếu là của bạn hoặc của model; chỉ cần sửa ô đó rồi chạy lại s3_merge với --titles-vi <file này>."""
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, "titles_review.csv.preview" if preview else "titles_review.csv")
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["chapter", "title_en", "title_machine", "title_vi", "source"])
        w.writeheader()
        w.writerows(rows)
    return path


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--translated", nargs="+", required=True, help="file / thư mục / glob translated_chunks_chN.jsonl")
    ap.add_argument("--pending", nargs="+", help="file / thư mục / glob pending_chunks_chN.jsonl (bắt buộc khi ghép chính thức)")
    ap.add_argument("--preview", action="store_true", help="xem trước, ghi file .preview với nhãn chưa xác thực")
    ap.add_argument("--run", metavar="RUN_ID", help="chọn lần chạy theo run_id")
    ap.add_argument("--run-fingerprint", help="chọn fingerprint khi run_id có nhiều ứng viên")
    ap.add_argument("--out", default="out/doc")
    ap.add_argument("--title-vi", action="append", metavar="N=TÊN", help="tiêu đề tiếng Việt của chương, vd 101=\"Cẩm nang du hành\" (lặp lại cho nhiều chương)")
    ap.add_argument("--titles-vi", metavar="CSV", help="file csv (UTF-8) cột chapter,title_vi")
    ap.add_argument("--en", help="file EN gốc: lấy tiêu đề tiếng Anh từ dòng 'Chapter N: ...' nếu chưa có tiêu đề tiếng Việt")
    ap.add_argument("--trust-legacy", action="store_true", help="cho phép dùng dòng cũ thiếu định danh hoặc băm khi xem trước")
    args = ap.parse_args(argv)
    if not args.preview and not args.pending:
        print("DỪNG: ghép chính thức cần --pending. Dùng --preview để xem kết quả chưa xác thực.")
        return 2
    try:
        vi = titles_vi(args.title_vi, args.titles_vi)
    except ValueError as e:
        ap.error(str(e))
    try:
        chunks, titles, key, identity_source, manifest, compat_mode, reasons = load_for_merge(
            args.translated, run_id=args.run, fingerprint=args.run_fingerprint, preview=args.preview, trust_legacy=args.trust_legacy)
        check_cfg = V.manifest_check_config(manifest)
        pending_paths = chunk_files(args.pending, "pending") if args.pending else []
        pending = {rec["chunk_id"]: rec for path in pending_paths for rec in C.read_jsonl(path)}
    except (R.RunMismatch, FileNotFoundError) as e:
        print("DỪNG:", e)
        return 2
    if not args.preview and not pending:
        print("DỪNG: gói pending không có chunk để ghép.")
        return 2
    run_id, fingerprint = key or (None, None)
    qa_source = "manifest" if check_cfg is not None else "default"
    print(f"qa_config_source: {qa_source}" + (" (không có cấu hình QA của run)" if check_cfg is None else ""))
    trust_legacy = args.preview and (args.trust_legacy or key is None)
    compat_banner = None
    if args.preview and compat_mode != "strict":
        details = " | ".join(reasons) or "run cũ hoặc không ghi lý do override"
        compat_banner = f"CHẠY THỬ, THIẾU METADATA: {details}"
    for w in chunks.warnings + titles.warnings:
        print("CẢNH BÁO:", w)
    ignored = chunks.ignored + titles.ignored
    if ignored:
        print("Dòng kết quả bị bỏ qua:", ", ".join(f"{reason}={n}" for reason, n in sorted(ignored.items())))
    en_manifest, en_file = titles_from_manifests(pending_paths), (titles_from_en(args.en) if args.en else {})
    title_issues, downgrades = Counter(), []
    pending_titles = load_pending_titles(pending_paths) if args.pending else None
    machine = titles_machine(titles.rows, pending_titles, fingerprint, trust_legacy, expected_run_id=run_id,
                             issues=title_issues, downgrades=downgrades, check_cfg=check_cfg)
    if title_issues:
        print("Kiểm tra tiêu đề:", ", ".join(f"{reason}={n}" for reason, n in sorted(title_issues.items())))
    pending_chapters = {r["chapter"] for r in pending.values()}
    result_chapters = {r["chapter"] for r in chunks.rows.values() if type(r.get("chapter")) is int}
    skipped_chapters = sorted(result_chapters - pending_chapters) if not args.preview else []
    if skipped_chapters:
        print("Chương ngoài pending bị bỏ qua:", ", ".join(map(str, skipped_chapters)))
    chapters = sorted(pending_chapters | result_chapters if args.preview else pending_chapters)
    if args.preview:
        print(PREVIEW)
        if compat_banner:
            print(compat_banner)
    if pending and not any("scene_start" in r for r in pending.values()):
        print("Gói pending cũ (không có scene_start): không chèn '***'. Xuất lại bằng s3_export_pending.py mới nếu cần.")
    review = []
    legacy_used = title_issues["legacy_trusted"]
    for ch in chapters:
        merged = merge_chapter(ch, chunks.rows, pending, fingerprint, trust_legacy,
                               expected_run_id=run_id, preview=args.preview, rejected=chunks.rejected, check_cfg=check_cfg)
        title, src = resolve_title(ch, vi, machine, en_manifest, en_file)
        write_chapter(args.out, ch, merged, title, preview=args.preview, compat_banner=compat_banner)
        legacy_used += sum(f["validation_note"] == "legacy_unverified" for f in merged["flags"])
        downgrades.extend(merged["qa_downgraded"])
        c = merged["counts"]
        note = {"vi": "", "machine": f" | tiêu đề do MODEL dịch: {title!r} (sửa trong titles_review.csv)",
                "en": f" | tiêu đề: dùng bản TIẾNG ANH {title!r} (thêm --title-vi {ch}=... hoặc xuất / dịch tiêu đề)",
                None: " | CHƯA có tiêu đề (dùng --title-vi, --en hoặc xuất tiêu đề bằng s3_export_pending.py)"}[src]
        bad = "".join(f" | {n} chunk KHÔNG HỢP LỆ ({why}) -> hiện CHƯA DỊCH" for why, n in merged["invalid"].items())
        print(f"chương {ch}: {c['ok']} đoạn ok, {c['review']} cần xem lại (⚠), {c['missing']} chưa dịch{bad}{note}")
        review.append(dict(chapter=ch, title_en=en_manifest.get(ch) or en_file.get(ch) or "", title_machine=machine.get(ch, ""),
                           title_vi=title if src in ("vi", "machine") else "", source=src or "-"))
    if legacy_used:
        print(f"Kết quả cũ đã dùng: legacy_unverified={legacy_used}")
    path = write_titles_review(args.out, review, preview=args.preview)
    name = "merge_summary.json.preview" if args.preview else "merge_summary.json"
    with open(os.path.join(args.out, name), "w", encoding="utf-8") as f:
        json.dump(dict(run_id=run_id, run_fingerprint=fingerprint, identity_source=identity_source, qa_config_source=qa_source,
                       compat_mode=compat_mode, compat_override_reasons=reasons, preview=args.preview, ignored=ignored, skipped_chapters=skipped_chapters,
                       legacy_unverified=legacy_used, title_issues=title_issues,
                       qa_downgraded=downgrades), f, ensure_ascii=False, indent=2)
    print(f"đã ghi vào {args.out} (tiêu đề để chỉnh tay: {path})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
