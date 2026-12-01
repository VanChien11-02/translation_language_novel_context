"""s3_compare.py - so kết quả dịch của Stage 3 với bản dịch NGƯỜI trong DB (ChapterParagraphs.TargetVI). Chỉ ĐỌC DB.

Dùng cho các chương đã có bản dịch người (vd 91-100, chưa nằm trong tập train) để đo chất lượng và so các lần chạy với nhau
(vd chưa thêm rule vs đã thêm rule). Chỉ số (theo từng đoạn rồi gộp theo chương):
  chrF        : độ giống ký tự với bản dịch người (0-1). Bản dịch người là MỘT cách dịch tự do nên số tuyệt đối thấp; chỉ dùng để SO SÁNH
                giữa các lần chạy trên cùng dữ liệu, đừng coi 0.4 là 'dở'.
  tỉ lệ dài   : ký tự bản dịch máy / bản dịch người (đoạn lệch quá xa là cắt cụt hoặc bịa)
  tên riêng   : tỉ lệ tên riêng (viết hoa giữa câu) trong bản dịch người còn xuất hiện ở bản dịch máy (quality_checks.name_recall)
  xưng hô     : với đoạn THOẠI, tập đại từ ngôi 1/2 (tôi, em, thầy, ngươi, ông, ...) của máy có TRÙNG tập của người không. Chỉ là chẩn đoán thô
                (không biết ai nói với ai); liệt kê đại từ hay thừa / hay thiếu
  thuật ngữ   : với thuật ngữ glossary có trong nguồn: máy bỏ sót bao nhiêu lần khi người có dùng (lỗi thật), và bao nhiêu lần chính
                người cũng không dùng thuật ngữ đó (mâu thuẫn giữa glossary và bản dịch người)
Đoạn ghi chú ngoài truyện (xem s3_report.note_paragraphs) bị loại. Chunk 'failed' bị loại (đầu ra không đủ đoạn).

  python s3_compare.py --chapter 91-100 --runs baseline=runs_baseline --runs voi_rule=runs_new --out out/compare
"""
import argparse
import csv
import glob
import json
import os
import re
import statistics
from collections import Counter, defaultdict

import s3_common as C
import quality_checks as Q
import s3_report as R
from s3_run import compatibility_info

import step9_context as S9
import step12_export as S12

OK_STATUS = ("ok", "needs_review")

# đại từ / từ xưng hô ngôi 1-2 (và vài từ hay bị dùng nhầm), chỉ để chẩn đoán thô
ADDRESS = ["tôi", "tao", "tớ", "mình", "em", "ta", "thầy", "ngươi", "ông", "ngài", "cậu", "mày", "bà", "chú", "bác", "anh", "chị", "cô", "chàng", "nàng", "ngài"]
_THIRD = re.compile(r"(?<!\w)(?:cô|anh|ông|chị|cậu|bà|chú|bác|em|thầy|hắn|nàng|chàng) (?:ấy|ta|kia)(?!\w)")
_ADDR = re.compile(r"(?<!\w)(" + "|".join(sorted(set(ADDRESS), key=len, reverse=True)) + r")(?!\w)")


# ------------------------------------------------------------------ chỉ số
def chrf(hyp, ref, max_n=6, beta=2.0):
    """chrF đơn giản: trung bình độ chính xác / độ phủ của n-gram ký tự (n = 1..max_n, bỏ khoảng trắng, không phân biệt hoa thường),
    gộp bằng F-beta (beta = 2: coi trọng độ phủ hơn). Rỗng cả hai -> 1.0; chỉ một bên rỗng -> 0.0."""
    h, r = re.sub(r"\s+", "", hyp.lower()), re.sub(r"\s+", "", ref.lower())
    if not h and not r:
        return 1.0
    if not h or not r:
        return 0.0
    ps, rs = [], []
    for n in range(1, max_n + 1):
        gh = Counter(h[i:i + n] for i in range(len(h) - n + 1))
        gr = Counter(r[i:i + n] for i in range(len(r) - n + 1))
        if not gh or not gr:
            continue
        overlap = sum((gh & gr).values())
        ps.append(overlap / sum(gh.values()))
        rs.append(overlap / sum(gr.values()))
    if not ps:
        return 0.0
    p, rc = sum(ps) / len(ps), sum(rs) / len(rs)
    return 0.0 if p + rc == 0 else (1 + beta ** 2) * p * rc / (beta ** 2 * p + rc)


def address_set(text):
    """Tập từ xưng hô ngôi 1-2 trong một đoạn thoại (bỏ cụm ngôi 3 'cô ấy', 'anh ta'...)."""
    return set(_ADDR.findall(_THIRD.sub(" ", text.lower())))


# ------------------------------------------------------------------ đọc kết quả của một lần chạy
def load_run(path):
    """path: thư mục chứa translated_chunks_ch*.jsonl hoặc một file. Chunk có nhiều dòng thì dòng CUỐI thắng. Trả về danh sách dòng."""
    files = [path] if os.path.isfile(path) else glob.glob(os.path.join(path, "translated_chunks_ch*.jsonl"))
    if not files:
        raise FileNotFoundError(f"không thấy translated_chunks_ch*.jsonl trong {path}")
    last = {}
    for f in sorted(files):
        for r in C.read_jsonl(f, tolerant=True)[0]:
            if "chunk_id" in r:
                last[r["chunk_id"]] = r
    return list(last.values())


def machine_paragraphs(rows):
    """{(chương, số đoạn): {'text', 'chunk_id', 'status', 'soft', 'calls'}} từ các dòng kết quả (bỏ chunk failed)."""
    out = {}
    for r in rows:
        if r.get("status") not in OK_STATUS:
            continue
        parsed = Q.paragraphs(r.get("output", ""))
        for pid, num in zip(r["para_ids"], r["para_numbers"]):
            if pid in parsed:
                out[(r["chapter"], num)] = dict(text=parsed[pid], chunk_id=r["chunk_id"], status=r["status"], soft=r.get("soft", []),
                                                calls=r.get("calls", 1))
    return out


def filter_rows_by_db(w, rows):
    """Loại các dòng kết quả mà nguồn trong DB đã ĐỔI từ lúc dịch (source_sha khác băm các đoạn gốc hiện tại): so một bản dịch với nguồn khác là vô nghĩa.
    Dòng cũ thiếu source_sha được giữ nhưng đếm là 'unverified'. Trả về (giữ, số_bị_loại, số_chưa_xác_thực)."""
    keep, stale, unverified = [], 0, 0
    for r in rows:
        if r.get("source_sha") is None:
            unverified += 1
            keep.append(r)
            continue
        paras = {p["para"]: p["source"] for p in w["paras"].get(r["chapter"]) or []}
        texts = [paras.get(n) for n in range(r["para_start"], r["para_end"])]
        if any(t is None for t in texts) or S12.sha("\n".join(texts)) != r["source_sha"]:
            stale += 1
        else:
            keep.append(r)
    return keep, stale, unverified


# ------------------------------------------------------------------ so sánh một lần chạy với bản dịch người
def compare_run(w, chapters, rows):
    """Trả về dict: paragraphs (từng đoạn), per_chapter (gộp), overall, pronouns, glossary, statuses, stale_rows, unverified_rows."""
    compat_mode, compat_reasons = compatibility_info(rows)
    rows, stale_rows, unverified_rows = filter_rows_by_db(w, [r for r in rows if r["chapter"] in chapters])
    mach = machine_paragraphs(rows)
    paras_by_ch = {ch: w["paras"].get(ch) or [] for ch in chapters}
    notes = R.note_paragraphs([p for ps in paras_by_ch.values() for p in ps])
    gl = w["glossary"]
    recs, term = [], defaultdict(lambda: Counter())
    only_m, only_g = Counter(), Counter()
    chunk_samples = defaultdict(lambda: {"output": [], "gold": [], "chapter": None})
    for ch in chapters:
        for p in paras_by_ch[ch]:
            key = (ch, p["para"])
            m, gold = mach.get(key), p.get("target")
            if not m or not gold or key in notes:
                continue
            gm, mm = gold.strip(), m["text"].strip()
            rec = dict(chapter=ch, para=p["para"], mode=p["mode"], chrf=round(chrf(mm, gm), 4), len_ratio=round(len(mm) / max(len(gm), 1), 3),
                       pron_gold="", pron_machine="", pron_match="", chunk_id=m["chunk_id"], status=m["status"],
                       soft=",".join(m["soft"]), source=p["source"], gold=gm, machine=mm)
            if p["mode"] == "speech":
                sg, sm = address_set(gm), address_set(mm)
                if sg or sm:
                    rec.update(pron_gold=",".join(sorted(sg)), pron_machine=",".join(sorted(sm)), pron_match=int(sg == sm))
                    if sg != sm:
                        only_m.update(sm - sg)
                        only_g.update(sg - sm)
            for g in gl:
                if any(rx.search(p["source"]) for rx in g["rx"]):
                    t = g["tgt"].lower()
                    term[g["src"]]["n"] += 1
                    if t in gm.lower():
                        term[g["src"]]["gold_has"] += 1
                        term[g["src"]]["miss"] += 0 if t in mm.lower() else 1
                    else:
                        term[g["src"]]["gold_lacks"] += 1
                    term[g["src"]]["tgt"] = g["tgt"]
            recs.append(rec)
            cs = chunk_samples[m["chunk_id"]]
            cs["chapter"] = ch
            cs["output"].append(f"[P{p['para']}] {mm}")
            cs["gold"].append(f"[P{p['para']}] {gm}")
    # tên riêng, số, chữ lạ, lặp: gộp theo chunk bằng quality_checks.analyze (cùng dạng [P#])
    by_ch = defaultdict(lambda: Counter())
    for cs in chunk_samples.values():
        a = Q.analyze(dict(output="\n".join(cs["output"]), gold="\n".join(cs["gold"])))
        c = by_ch[cs["chapter"]]
        c["names_hit"] += a["names_hit"]
        c["names_total"] += a["names_total"]
        c["num_diff_paras"] += len(a["num_diffs"])
        c["cjk_chunks"] += int(a["cjk"] > a["cjk_gold"])
        c["loop_chunks"] += int(a["loop"] >= Q.LOOP_AT)
    per = {}
    for ch in chapters:
        rs = [r for r in recs if r["chapter"] == ch]
        if not rs:
            continue
        sp = [r for r in rs if r["pron_match"] != ""]
        crow = [x for x in rows if x["chapter"] == ch]
        c = by_ch[ch]
        per[ch] = dict(paras=len(rs), chrf=round(statistics.mean(r["chrf"] for r in rs), 4),
                       len_ratio_median=round(statistics.median(r["len_ratio"] for r in rs), 3),
                       len_outliers=sum(1 for r in rs if not 0.6 <= r["len_ratio"] <= 1.6),
                       name_recall=round(c["names_hit"] / c["names_total"], 4) if c["names_total"] else None,
                       num_diff_paras=c["num_diff_paras"], cjk_chunks=c["cjk_chunks"], loop_chunks=c["loop_chunks"],
                       speech_paras=len(sp), pron_match=round(sum(r["pron_match"] for r in sp) / len(sp), 4) if sp else None,
                       chunks=len(crow), retried=sum(1 for x in crow if x.get("calls", 1) > 1),
                       needs_review=sum(1 for x in crow if x.get("status") == "needs_review"), failed=sum(1 for x in crow if x.get("status") == "failed"))
    allr = recs
    sp_all = [r for r in allr if r["pron_match"] != ""]
    tot_hit, tot_n = sum(c["names_hit"] for c in by_ch.values()), sum(c["names_total"] for c in by_ch.values())
    overall = dict(paras=len(allr), chrf=round(statistics.mean(r["chrf"] for r in allr), 4) if allr else None,
                   name_recall=round(tot_hit / tot_n, 4) if tot_n else None,
                   pron_match=round(sum(r["pron_match"] for r in sp_all) / len(sp_all), 4) if sp_all else None,
                   speech_paras=len(sp_all), len_outliers=sum(v["len_outliers"] for v in per.values()),
                   term_miss=sum(t["miss"] for t in term.values()), term_gold_has=sum(t["gold_has"] for t in term.values()))
    glossary_rows = sorted(({"term": k, "tgt": v["tgt"], "n": v["n"], "gold_has": v["gold_has"], "machine_misses": v["miss"],
                             "gold_lacks": v["gold_lacks"]} for k, v in term.items()), key=lambda r: (-r["machine_misses"], -r["gold_lacks"], r["term"]))
    statuses = Counter(x.get("status") for x in rows if x["chapter"] in chapters)
    return dict(paragraphs=recs, per_chapter=per, overall=overall, glossary=glossary_rows, statuses=dict(statuses),
                stale_rows=stale_rows, unverified_rows=unverified_rows, compat_mode=compat_mode, compat_override_reasons=compat_reasons,
                only_machine=only_m.most_common(10), only_gold=only_g.most_common(10))


# ------------------------------------------------------------------ so hai lần chạy
def diff_runs(a, b, top=100):
    """So từng đoạn của lần chạy b với lần chạy a (cùng đoạn): thay đổi chrF. Trả về (đoạn tệ đi, đoạn tốt lên) mỗi nhóm tối đa `top`."""
    ia = {(r["chapter"], r["para"]): r for r in a["paragraphs"]}
    rows = []
    for r in b["paragraphs"]:
        o = ia.get((r["chapter"], r["para"]))
        if o:
            rows.append(dict(chapter=r["chapter"], para=r["para"], mode=r["mode"], chrf_a=o["chrf"], chrf_b=r["chrf"],
                             delta=round(r["chrf"] - o["chrf"], 4), pron_gold=r["pron_gold"], pron_a=o["pron_machine"], pron_b=r["pron_machine"],
                             source=r["source"], gold=r["gold"], machine_a=o["machine"], machine_b=r["machine"]))
    rows.sort(key=lambda x: x["delta"])
    worse = [x for x in rows if x["delta"] < 0][:top]
    better = [x for x in reversed(rows) if x["delta"] > 0][:top]
    return worse, better


# ------------------------------------------------------------------ xuất báo cáo
def _fmt(v):
    return "-" if v is None else (f"{v:.3f}" if isinstance(v, float) else str(v))


def render_markdown(results, chapters):
    labels = list(results)
    L = [f"# So sánh với bản dịch người: chương {chapters[0]}-{chapters[-1]}", "",
         "chrF so với MỘT bản dịch người nên chỉ có ý nghĩa khi so giữa các lần chạy. 'xưng hô' là chẩn đoán thô (xem đầu s3_compare.py).", "",
         "## Tổng quan", "", "| lần chạy | đoạn | chrF | tên riêng | xưng hô khớp | đoạn lệch độ dài | thuật ngữ máy bỏ sót / người có dùng |", "|---|---|---|---|---|---|---|"]
    for lb in labels:
        o = results[lb]["overall"]
        L.append(f"| {lb} | {o['paras']} | {_fmt(o['chrf'])} | {_fmt(o['name_recall'])} | {_fmt(o['pron_match'])} ({o['speech_paras']} đoạn thoại) | "
                 f"{o['len_outliers']} | {o['term_miss']} / {o['term_gold_has']} |")
    for lb in labels:
        res = results[lb]
        compat = res.get("compat_mode", "legacy")
        reasons = " | ".join(res.get("compat_override_reasons", []))
        L += ["", f"## {lb}: theo chương", "", "Chế độ tương thích: " + compat + (f" ({reasons})" if reasons else ""), "",
              "| chương | đoạn | chrF | độ dài (trung vị) | tên riêng | số lệch | chữ Hán | xưng hô khớp | chunk | thử lại | review | failed |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|"]
        for ch, v in res["per_chapter"].items():
            L.append(f"| {ch} | {v['paras']} | {_fmt(v['chrf'])} | {_fmt(v['len_ratio_median'])} | {_fmt(v['name_recall'])} | {v['num_diff_paras']} | "
                     f"{v['cjk_chunks']} | {_fmt(v['pron_match'])} | {v['chunks']} | {v['retried']} | {v['needs_review']} | {v['failed']} |")
        if res.get("stale_rows") or res.get("unverified_rows"):
            L += ["", f"> Lưu ý: {res.get('stale_rows', 0)} chunk bị loại vì nguồn trong DB đã đổi từ lúc dịch (dịch lại để so); "
                      f"{res.get('unverified_rows', 0)} chunk cũ thiếu source_sha nên không xác thực được."]
        L += ["", "Xưng hô: đại từ máy dùng mà người KHÔNG dùng (nhiều nhất): " + (", ".join(f"{w} ×{n}" for w, n in res["only_machine"]) or "-"),
              "Xưng hô: đại từ người dùng mà máy KHÔNG dùng (nhiều nhất): " + (", ".join(f"{w} ×{n}" for w, n in res["only_gold"]) or "-"), "",
              "Thuật ngữ: máy bỏ sót khi người có dùng / mâu thuẫn (người cũng không dùng):", ""]
        for g in res["glossary"][:8]:
            L.append(f"- {g['term']} → {g['tgt']}: {g['n']} đoạn, máy bỏ sót {g['machine_misses']}/{g['gold_has']}, người không dùng {g['gold_lacks']}")
    if len(labels) > 1:
        a = labels[0]
        L += ["", f"## Thay đổi so với '{a}'", "", "| lần chạy | Δ chrF | Δ tên riêng | Δ xưng hô khớp |", "|---|---|---|---|"]
        for lb in labels[1:]:
            oa, ob = results[a]["overall"], results[lb]["overall"]
            d = lambda k: None if oa[k] is None or ob[k] is None else round(ob[k] - oa[k], 4)  # noqa: E731
            L.append(f"| {lb} | {_fmt(d('chrf'))} | {_fmt(d('name_recall'))} | {_fmt(d('pron_match'))} |")
    return "\n".join(L) + "\n"


def write_outputs(results, chapters, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    paths = []

    def csv_file(name, rows, fields):
        p = os.path.join(out_dir, name)
        with open(p, "w", encoding="utf-8-sig", newline="") as f:
            wr = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
            wr.writeheader()
            wr.writerows(rows)
        paths.append(p)

    for lb, res in results.items():
        rows = sorted(res["paragraphs"], key=lambda r: r["chrf"])             # đoạn giống bản người ít nhất lên đầu để xem trước
        csv_file(f"compare_{lb}_paragraphs.csv", rows, ["chapter", "para", "mode", "chrf", "len_ratio", "pron_gold", "pron_machine", "pron_match",
                                                        "status", "soft", "source", "gold", "machine"])
        csv_file(f"compare_{lb}_glossary.csv", res["glossary"], ["term", "tgt", "n", "gold_has", "machine_misses", "gold_lacks"])
    labels = list(results)
    for lb in labels[1:]:
        worse, better = diff_runs(results[labels[0]], results[lb])
        fields = ["chapter", "para", "mode", "chrf_a", "chrf_b", "delta", "pron_gold", "pron_a", "pron_b", "source", "gold", "machine_a", "machine_b"]
        csv_file(f"diff_{labels[0]}_vs_{lb}_worse.csv", worse, fields)
        csv_file(f"diff_{labels[0]}_vs_{lb}_better.csv", better, fields)
    md = os.path.join(out_dir, f"compare_{chapters[0]}-{chapters[-1]}.md")
    with open(md, "w", encoding="utf-8") as f:
        f.write(render_markdown(results, chapters))
    return [md] + paths


def main(argv=None):
    from s3_export_pending import parse_chapter_spec
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--chapter", required=True)
    ap.add_argument("--runs", action="append", required=True, help="THƯ_MỤC hoặc NHÃN=THƯ_MỤC; lặp lại để so nhiều lần chạy (lần đầu là mốc)")
    ap.add_argument("--out", default="out/compare")
    args = ap.parse_args(argv)
    try:
        chapters = parse_chapter_spec(args.chapter)
    except ValueError as e:
        ap.error(str(e))
    runs = {}
    for spec in args.runs:
        label, _, path = spec.partition("=") if "=" in spec else (os.path.basename(os.path.normpath(spec)), "", spec)
        runs[label] = load_run(path)
    from step2_check_db import get_conn                                   # import muộn: cần pyodbc
    conn = get_conn()
    try:
        cur = conn.cursor()
        w = S9.load_world(cur, S9.get_book_id(cur, S9.BOOK_KEY))
    finally:
        conn.close()
    results = {lb: compare_run(w, chapters, rows) for lb, rows in runs.items()}
    paths = write_outputs(results, chapters, args.out)
    print(render_markdown(results, chapters))
    print("đã ghi:")
    for p in paths:
        print("  ", p)


if __name__ == "__main__":
    main()
