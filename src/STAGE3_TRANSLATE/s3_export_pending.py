"""s3_export_pending.py - dựng GÓI CHỜ DỊCH (pending_chunks.jsonl) cho một chương mới.

Chỉ ĐỌC từ DB, không ghi gì vào DB. Dùng lại code Stage 1:
  chunk    : step7_chunking.chunk_paras            (14 đoạn / 1800 ký tự, không vắt qua cảnh, giống lúc train)
  prompt   : step11_prev_examples.render_full(labeled=False)   (không nhãn; ngữ cảnh + <pronouns> theo step10_unlabeled)
  phạm vi  : scope = 'chapter' (nhận ra nhân vật có mặt từ cả chương), như lúc export train

Quyết định của bản đầu: KHÔNG dùng <prev> (các chunk độc lập). <examples> vẫn dùng (lấy từ các chương trước đã có bản dịch người).
Cấu hình <pronouns> lấy từ manifest.json của bundle train (pronoun_config) để prompt giống lúc train.

Ví dụ:
  python s3_export_pending.py --chapter 101 --bundle-manifest ../../data/export/drive_bundle/manifest.json --out out
  python s3_export_pending.py --chapter 92-100 --bundle-manifest ... --out out      (mỗi chương một file pending riêng)
"""
import argparse
import json
import os
import re
import sys
from dataclasses import asdict

import s3_common as C
import s3_rag as RAG

import para_mode as PM
import prompt_template as PT
import step7_chunking as S7
import step9_context as S9
import step10_unlabeled as S10
import step11_prev_examples as S11
import step12_export as S12
from step5_pronoun_rules import pos

MAX_SEQ_DEFAULT = 3072          # max_seq của bản train hiện tại (token dài nhất trong train: 2891)
CHARS_PER_TOKEN = 3.0           # ước lượng thô, chỉ để cảnh báo


def apply_pronoun_config(cfg_dict):
    """Áp cấu hình <pronouns> của bundle train cho cả tiến trình (S10.DEFAULT). Trả về PronounConfig đã dùng."""
    cfg = S10.config_from_dict(cfg_dict) if cfg_dict else S10.DEFAULT
    S10.set_default(**asdict(cfg))
    return S10.DEFAULT


def build_pending_records(w, chapter, use_examples=True, max_paras=S7.MAX_PARAS, max_chars=S7.MAX_CHARS, policy=None):
    """w: thế giới nạp bởi step9.load_world (hoặc bản giả khi test). Trả về danh sách bản ghi chờ dịch của chương.
    Bản ghi có cùng dạng với một dòng val.jsonl của Stage 1 nhưng KHÔNG có 'target', 'prev' luôn là None."""
    if chapter not in w["paras"] or not w["paras"][chapter]:
        raise ValueError(f"chương {chapter} chưa có trong DB: chạy bước nhập chương (ingest) trước")
    paras = w["paras"][chapter]
    chunks = S7.chunk_paras(paras, max_paras, max_chars)
    errs = S7.check_chunks(paras, chunks, max_paras, max_chars)
    if errs:
        raise ValueError("chia chunk lỗi: " + "; ".join(errs))
    out = []
    usage = RAG.ExampleUsage()
    ex_pol = (policy or {}).get("examples")
    for idx, chunk in enumerate(chunks):
        scope_text = S12.chapter_scope_text(w, chunk, "chapter")
        custom_ex = bool(policy) and use_examples and ex_pol is not None
        ctx_scope = ((policy or {}).get("context") or {}).get("scope", "chapter")
        ctx_text = {"chapter": scope_text, "chunk": "", "prev": _prev_text(w, chapter, chunk)}[ctx_scope]
        msgs, ctx, extra = S11.render_full(w, chunk, labeled=False, with_target=False, scope_text=ctx_text,
                                           use_prev=False, use_examples=use_examples and not custom_ex)
        if ctx_scope != "chapter" and use_examples and not custom_ex:      # chỉ thu hẹp nhân vật/rule; giữ examples như baseline
            extra = dict(extra, examples=S11.render_full(w, chunk, labeled=False, with_target=False, scope_text=scope_text,
                                                         use_prev=False, use_examples=True)[2]["examples"])
        if ctx_scope != "chapter":
            rag_changes_ctx = {"context_scope": ctx_scope}
        else:
            rag_changes_ctx = {}
        prec = S10.para_records_unlabeled(chunk, w)
        rag_changes = dict(rag_changes_ctx)
        if custom_ex:                                                      # chọn examples theo policy (phạm vi riêng, spread)
            ex_scope = {"chapter": scope_text, "chunk": "", "prev": _prev_text(w, chapter, chunk)}[ex_pol.get("scope", "chapter")]
            picked = RAG.pick_examples(w, chunk, ex_scope, ex_pol, usage, S11.earlier, S10.present_characters)
            extra = dict(extra, examples=picked)
            rag_changes["examples"] = [(e["chapter"], e["para"]) for e in picked]
        if policy:
            rag_changes.update(RAG.apply_context_policy(ctx, "\n".join(p["source"] for p in chunk), policy))
        ex = S11.as_examples(extra["examples"])
        assert msgs[1]["content"] == PT.render_user(ctx, prec, None, ex) or policy, "prompt dựng khác template"
        src_hash = S12.sha("\n".join(p["source"] for p in chunk))
        first, last = chunk[0]["para"], chunk[-1]["para"]
        rec = {"template_version": PT.TEMPLATE_VERSION, "chapter": chapter, "chunk_index": idx,
               "para_start": first, "para_end": last + 1,           # para_end là cận trên mở, như bản ghi train
               "style": "unlabeled", "source_hash": src_hash, "context": ctx, "paras": prec, "prev": None,
               "examples": ex, "n_chars": sum(len(p["source"]) for p in chunk),
               "scene_start": bool(chunk[0]["brk"])}                    # chunk mở đầu một cảnh mới (s3_merge dùng để chèn '***')
        rec["chunk_id"] = C.make_chunk_id(chapter, first, rec["para_end"], src_hash)
        rec["context_hash"] = S12.sha(json.dumps({"c": ctx, "p": prec, "pv": None, "ex": ex, "v": PT.TEMPLATE_VERSION},
                                                 sort_keys=True, ensure_ascii=False))
        if rag_changes:
            rec["rag_trace"] = rag_changes                                  # chỉ để truy vết; không vào prompt, không vào context_hash
        out.append(rec)
    ids = [r["chunk_id"] for r in out]
    assert len(set(ids)) == len(ids), "chunk_id bị trùng"
    return out


def _prev_text(w, chapter, chunk):
    """Văn bản EN của đoạn ngay trước chunk (cho examples.scope = 'prev'), không vắt qua đầu chương."""
    a = chunk[0]["para"]
    return "\n".join(p["source"] for p in w["paras"][chapter] if a - 14 <= p["para"] < a)


def build_title_record(w, chapter, title_en):
    """Bản ghi chờ dịch cho TIÊU ĐỀ chương: một 'chunk' một đoạn (P1, mode narration), cùng dạng với bản ghi chunk để dùng chung engine dịch và kiểm tra.
    Ngữ cảnh chỉ gồm thuật ngữ / nhân vật xuất hiện TRONG tiêu đề (scope = chính tiêu đề), không dùng <examples> (ví dụ có sẵn toàn là thoại).
    kind = 'title', chunk_index = -1, para_start = 0: các script import / merge / compare không đụng tới (file riêng pending_titles_chN.jsonl)."""
    title = " ".join(title_en.split())
    pseudo = dict(chapter=chapter, para=0, source=title, target=None, mode="narration", spk_id=None, lst_id=None, spk=None, lst=None,
                  state=None, brk=False, conf=False, pos=pos(chapter, 0))
    msgs, ctx, extra = S11.render_full(w, [pseudo], labeled=False, with_target=False, scope_text=title, use_prev=False, use_examples=False)
    prec = S10.para_records_unlabeled([pseudo], w)
    ex = S11.as_examples(extra["examples"])
    assert msgs[1]["content"] == PT.render_user(ctx, prec, None, ex), "prompt tiêu đề dựng khác template"
    src_hash = S12.sha(title)
    rec = {"kind": "title", "template_version": PT.TEMPLATE_VERSION, "chapter": chapter, "chunk_index": -1, "para_start": 0, "para_end": 1,
           "style": "unlabeled", "source_hash": src_hash, "context": ctx, "paras": prec, "prev": None, "examples": ex, "n_chars": len(title),
           "scene_start": False, "title_en": title}
    rec["chunk_id"] = C.make_chunk_id(chapter, 0, 1, src_hash)
    rec["context_hash"] = S12.sha(json.dumps({"c": ctx, "p": prec, "pv": None, "ex": ex, "v": PT.TEMPLATE_VERSION}, sort_keys=True, ensure_ascii=False))
    return rec


def write_title(out_dir, chapter, rec):
    """Ghi pending_titles_chN.jsonl (một dòng). Tên file khác pending_chunks_ để import / merge / compare không đọc nhầm."""
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, f"pending_titles_ch{chapter}.jsonl")
    with open(path, "w", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return path


def parse_chapter_spec(spec):
    """'91' | '92-100' | '91,93,95-97' -> danh sách chương tăng dần, không trùng. Sai cú pháp hoặc khoảng ngược -> ValueError."""
    out = []
    for part in str(spec).replace(" ", "").split(","):
        if not part:
            continue
        m = re.fullmatch(r"(\d+)(?:-(\d+))?", part)
        if not m:
            raise ValueError(f"chương không hợp lệ: {part!r} (dùng 91, 92-100 hoặc 91,93,95-97)")
        a, b = int(m.group(1)), int(m.group(2) or m.group(1))
        if b < a:
            raise ValueError(f"khoảng chương ngược: {part!r}")
        out.extend(range(a, b + 1))
    if not out:
        raise ValueError("chưa chọn chương nào")
    return sorted(set(out))


def export_chapters(w, chapters, out_dir, bundle_manifest, use_examples=True, titles=None, with_titles=True, policy=None):
    """Dựng và ghi gói chờ dịch cho từng chương (mỗi chương một cặp pending_chunks_chN.jsonl + manifest_pending_chN.json; nếu có tiêu đề EN
    và with_titles thì thêm pending_titles_chN.jsonl để model dịch tiêu đề cùng lượt).
    Chương chưa có trong DB thì bỏ qua và báo lại, không làm hỏng các chương khác.
    Trả về (danh sách (chương, đường dẫn, số chunk, cảnh báo, đường dẫn file tiêu đề hoặc None), danh sách chương thiếu)."""
    written, missing = [], []
    for ch in chapters:
        if not w["paras"].get(ch):
            missing.append(ch)
            continue
        recs = build_pending_records(w, ch, use_examples=use_examples, policy=policy)
        warns = preflight(recs)
        title_path = None
        if with_titles and (titles or {}).get(ch):
            title_path = write_title(out_dir, ch, build_title_record(w, ch, titles[ch]))
        path, _ = write_pending(out_dir, recs, ch, bundle_manifest, warns, use_examples, (titles or {}).get(ch), title_path=title_path, policy=policy)
        written.append((ch, path, len(recs), warns, title_path))
    return written, missing


def preflight(records, max_chars=S7.MAX_CHARS, max_seq=MAX_SEQ_DEFAULT):
    """Cảnh báo (không chặn). Ước lượng token thô: ký tự của prompt / 3."""
    warns = []
    for r in records:
        prompt_chars = len(PT.render_user(r["context"], r["paras"], r["prev"], r["examples"])) + len(PT.SYSTEM)
        est = int(prompt_chars / CHARS_PER_TOKEN)
        if est > max_seq - 600:                                      # chừa chỗ cho đáp án
            warns.append(f"chunk {r['chunk_id']} (đoạn {r['para_start']}-{r['para_end'] - 1}): prompt ≈ {est} token, "
                         f"gần trần max_seq {max_seq}")
        if len(r["paras"]) == 1 and r["n_chars"] > max_chars:
            warns.append(f"chunk {r['chunk_id']}: một đoạn dài {r['n_chars']} ký tự (> {max_chars}), nghi văn bản dán thiếu dòng trống")
        if not r["context"]["pronouns"]:
            warns.append(f"chunk {r['chunk_id']}: khối <pronouns> rỗng (chưa có rule cho nhân vật có mặt)")
    return warns


def load_titles(cur, book_id, chapters):
    """{chương: tiêu đề EN} từ Chapters.Title, bỏ qua chỗ giữ chỗ 'Chapter N' và giá trị rỗng. Lỗi truy vấn (vd thiếu cột) -> {} để không chặn việc xuất."""
    try:
        cur.execute(f"SELECT ChapterNumber, Title FROM dbo.Chapters WHERE BookId = ? AND ChapterNumber IN ({','.join('?' * len(chapters))})", (book_id, *chapters))
        return {n: t.strip() for n, t in cur.fetchall() if t and t.strip() and t.strip() != f"Chapter {n}"}
    except Exception as ex:                                              # noqa: BLE001
        print(f"CẢNH BÁO: không đọc được tiêu đề chương ({type(ex).__name__}): {ex}")
        return {}


def write_pending(out_dir, records, chapter, bundle_manifest, warnings, use_examples, title_en=None, *, title_path=None, policy=None):
    """Ghi pending_chunks_ch<N>.jsonl và manifest_pending_ch<N>.json vào out_dir. Trả về (đường dẫn jsonl, manifest)."""
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, f"pending_chunks_ch{chapter}.jsonl")
    with open(path, "w", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    man = {"kind": "pending", "chapter": chapter, "chunk_count": len(records), "template_version": PT.TEMPLATE_VERSION,
           "template_sha256": C.sha256_file(PT.__file__), "para_mode_sha256": C.sha256_file(PM.__file__),
           "pronoun_config": asdict(S10.DEFAULT), "scope": "chapter", "use_prev": False, "use_examples": use_examples,
           "max_paras": S7.MAX_PARAS, "max_chars": S7.MAX_CHARS, "pending_file": os.path.basename(path),
           "pending_sha256": C.sha256_file(path), "bundle_manifest_sha256": (bundle_manifest or {}).get("sha256"),
           "title_file": os.path.basename(title_path) if title_path else None,
           "title_sha256": C.sha256_file(title_path) if title_path else None,
           "title_en": title_en, "warnings": warnings, "created_at": C.utcnow()}
    if policy:                                                           # biến thể RAG: ghi policy để truy vết và để digest pending khác baseline
        man["rag_policy"] = policy
        man["rag_policy_sha256"] = C.sha256_text(json.dumps(policy, sort_keys=True, ensure_ascii=False))
    mpath = os.path.join(out_dir, f"manifest_pending_ch{chapter}.json")
    with open(mpath, "w", encoding="utf-8") as f:
        json.dump(man, f, ensure_ascii=False, indent=2)
    return path, man


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--chapter", required=True, help="một chương hoặc nhiều chương: 91, 92-100, 91,93,95-97")
    ap.add_argument("--bundle-manifest", required=True, help="manifest.json của drive_bundle dùng để train adapter")
    ap.add_argument("--adapter-results", help="results.json của lần train adapter (kiểm template và bundle)")
    ap.add_argument("--out", default="out")
    ap.add_argument("--no-examples", action="store_true", help="không đưa <examples> vào prompt")
    ap.add_argument("--no-title", action="store_true", help="không xuất tiêu đề chương để model dịch")
    ap.add_argument("--rag-policy", help="JSON chính sách RAG (xem s3_rag.py): examples theo phạm vi, glossary theo người nói, bỏ rule. Không có = như cũ")
    args = ap.parse_args(argv)
    try:
        chapters = parse_chapter_spec(args.chapter)
    except ValueError as e:
        ap.error(str(e))

    bman = json.load(open(args.bundle_manifest, encoding="utf-8"))
    ares = json.load(open(args.adapter_results, encoding="utf-8")) if args.adapter_results else None
    compat_warns = C.verify_compat(bman, PT.__file__, PM.__file__, ares)  # CompatError nếu template / para_mode lệch
    apply_pronoun_config(bman.get("pronoun_config"))

    from step2_check_db import get_conn                                   # import muộn: cần pyodbc
    conn = get_conn()
    try:
        cur = conn.cursor()
        book_id = S9.get_book_id(cur, S9.BOOK_KEY)
        w = S9.load_world(cur, book_id)                                   # nạp MỘT lần cho mọi chương
        titles = load_titles(cur, book_id, chapters)
    finally:
        conn.close()
    for x in compat_warns:
        print("CẢNH BÁO:", x)
    policy = RAG.load_policy(args.rag_policy) if args.rag_policy else None
    written, missing = export_chapters(w, chapters, args.out, bman, not args.no_examples, titles, not args.no_title, policy)
    for ch, path, n, warns, title_path in written:
        print(f"chương {ch}: {n} chunk -> {path}")
        print("  tiêu đề: " + (f"{titles[ch]!r} -> {title_path}" if title_path else "KHÔNG xuất (chưa có tiêu đề EN trong DB: dùng s3_ingest.py --titles-only, hoặc đã --no-title)"))
        for x in warns:
            print("  CẢNH BÁO:", x)
    if missing:
        print(f"chương chưa có trong DB, đã bỏ qua: {missing}. Nhập bằng step13_ingest.py (--chapters {','.join(map(str, missing))} --apply).")
        sys.exit(1 if not written else 2)


if __name__ == "__main__":
    main()
