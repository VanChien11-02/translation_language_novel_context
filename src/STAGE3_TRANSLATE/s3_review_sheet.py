"""s3_review_sheet.py - tạo file Excel ĐỌC/CHECK cho một khối chương: EN | bản người | bản máy (một hay nhiều lần chạy) | gợi ý ưu tiên.

Dùng cho giai đoạn kiểm tra chương có bản dịch người (ví dụ 91-105): bạn đọc theo thứ tự, lọc theo cột 'Ưu tiên', rồi điền quyết định
ở 4 cột bên phải. File này CHỈ ĐỌC từ DB và kết quả dịch; không ghi gì vào DB và không thay thế stage4.py (cách lưu chính thức vẫn là TXT).
Đoạn không có bản người hoặc không có bản máy vẫn hiện (s3_compare bỏ chúng), kèm lý do.

  python s3_review_sheet.py --chapter 104-105 --runs r2=<thư mục kết quả> --out out\\review\\doc_104_105.xlsx
  python s3_review_sheet.py --chapter 104-105 --runs r2=<thư mục r2> --runs r0=<thư mục r0> --out ...      # thêm cột bản máy r0 để đọc song song

Cột 'Ưu tiên' tính từ lần chạy ĐẦU. Nó chỉ là gợi ý để đọc trước (xem sheet 'Hướng dẫn'), không phải kết luận chất lượng.
"""
import argparse
import os
import statistics
from collections import Counter, defaultdict

import s3_common as C  # noqa: F401
from s3_compare import chrf, address_set, load_run, machine_paragraphs, filter_rows_by_db
import s3_report as R

CHRF_LOW = 0.30
LEN_LO, LEN_HI = 0.6, 1.6
PRIORITY_ORDER = {"Cao": 0, "Trung bình": 1, "Thấp": 2, "Không so được": 3}
DECISIONS = ["giữ bản người", "giữ bản máy", "sửa tay (ghi ở Bản final)", "cần rule/glossary", "bỏ qua"]
ERROR_CODES = ["pronoun", "terminology", "missing", "style", "meaning", "other"]    # trùng mã lỗi của stage4.py
HEADERS_FIXED_LEFT = ["Mã", "Chương", "Đoạn", "Loại", "Ưu tiên", "Lý do", "EN", "Bản người"]
HEADERS_REVIEW = ["Quyết định", "Bản final", "Loại lỗi", "Ghi chú"]


def _first_run(runs):
    return next(iter(runs))


def build_rows(w, chapters, runs, glossary=None):
    """runs: {nhãn: danh sách dòng kết quả}. Trả về (rows, glossary_stats). Mỗi đoạn không phải ghi chú là một dòng."""
    glossary = w["glossary"] if glossary is None else glossary
    main = _first_run(runs)
    mach = {lb: machine_paragraphs(filter_rows_by_db(w, [r for r in rows if r["chapter"] in chapters])[0]) for lb, rows in runs.items()}
    paras_by_ch = {ch: w["paras"].get(ch) or [] for ch in chapters}
    notes = R.note_paragraphs([p for ps in paras_by_ch.values() for p in ps])
    out, term = [], defaultdict(Counter)
    first_ref = {}
    for ch in chapters:
        for p in paras_by_ch[ch]:
            key = (ch, p["para"])
            if key in notes:
                continue
            gold = (p.get("target") or "").strip()
            row = dict(ref=f"{ch}-{p['para']}", chapter=ch, para=p["para"], mode=p["mode"], source=p["source"], gold=gold,
                       machine={lb: (mach[lb].get(key) or {}).get("text", "").strip() for lb in runs},
                       chrf={}, len_ratio=None, pron_gold="", pron_machine="", pron_match=None, soft=[], status=None, reasons=[], score=0.0)
            m_main = mach[main].get(key)
            if m_main:
                row["soft"], row["status"] = list(m_main.get("soft") or []), m_main.get("status")
            for lb in runs:
                if row["machine"][lb] and gold:
                    row["chrf"][lb] = round(chrf(row["machine"][lb], gold), 4)
            mm, score, why = row["machine"][main], 0.0, []
            if not mm:
                row["priority"] = "Không so được"
                why.append("thiếu bản máy (chunk lỗi hoặc không dịch)")
            elif not gold:
                row["priority"] = "Không so được"
                why.append("không có bản người")
                if row["soft"]:
                    why.append("cờ QA: " + ",".join(row["soft"]))
            else:
                row["len_ratio"] = round(len(mm) / max(len(gold), 1), 3)
                c = row["chrf"][main]
                if c < CHRF_LOW:
                    score += 2
                    why.append(f"chrF thấp ({c:.2f})")
                if not LEN_LO <= row["len_ratio"] <= LEN_HI:
                    score += 1
                    why.append(f"độ dài lệch ({row['len_ratio']:.2f})")
                if p["mode"] == "speech":
                    sg, sm = address_set(gold), address_set(mm)
                    if sg or sm:
                        row.update(pron_gold=",".join(sorted(sg)), pron_machine=",".join(sorted(sm)), pron_match=int(sg == sm))
                        if sg != sm:
                            score += 2
                            why.append(f"xưng hô khác: người [{row['pron_gold'] or '-'}] / máy [{row['pron_machine'] or '-'}]")
                for g in glossary:
                    if any(rx.search(p["source"]) for rx in g["rx"]):
                        t = g["tgt"].lower()
                        term[g["src"]]["n"] += 1
                        term[g["src"]]["tgt"] = g["tgt"]
                        first_ref.setdefault(g["src"], row["ref"])
                        if t in gold.lower():
                            term[g["src"]]["gold_has"] += 1
                            if t not in mm.lower():
                                term[g["src"]]["miss"] += 1
                                score += 2
                                why.append(f"thuật ngữ '{g['src']}' → '{g['tgt']}': người có dùng, máy bỏ")
                        else:
                            term[g["src"]]["gold_lacks"] += 1
                weak = [s for s in row["soft"] if s in ("meaning_check", "name_missing")]
                if weak:
                    score += 0.5 * len(weak)
                    why.append("cờ QA (độ tin cậy thấp): " + ",".join(weak))
                row["priority"] = "Cao" if score >= 3 else "Trung bình" if score >= 1.5 else "Thấp"
            row["score"], row["reasons"] = score, why
            out.append(row)
    gl = sorted(({"term": k, "tgt": v["tgt"], "n": v["n"], "gold_has": v["gold_has"], "machine_misses": v["miss"],
                  "gold_lacks": v["gold_lacks"], "first_ref": first_ref.get(k, "")} for k, v in term.items()),
                key=lambda r: (-r["machine_misses"], -r["gold_lacks"], r["term"]))
    return out, gl


def summarize(rows, runs):
    by = defaultdict(Counter)
    for r in rows:
        by[r["chapter"]][r["priority"]] += 1
        by[r["chapter"]]["đoạn"] += 1
        by[r["chapter"]]["thiếu bản người"] += int(not r["gold"])
    main = _first_run(runs)
    per = {}
    for ch, c in by.items():
        cs = [r["chrf"][main] for r in rows if r["chapter"] == ch and main in r["chrf"]]
        per[ch] = dict(c, chrf=round(statistics.mean(cs), 3) if cs else None)
    return per


def write_xlsx(rows, glossary, runs, path, meta=None):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.datavalidation import DataValidation

    labels = list(runs)
    wb = Workbook()
    ws0 = wb.active
    ws0.title = "Hướng dẫn"
    guide = [
        "File đọc/check chương có bản dịch người",
        "",
        "Cách dùng: sheet 'Đọc' liệt kê mọi đoạn theo thứ tự chương-đoạn. Lọc cột 'Ưu tiên' = Cao để xem trước. Cột xanh bên phải để bạn điền.",
        "'Mã' có dạng chương-đoạn (ví dụ 104-61), cùng kiểu số đoạn với file đọc và stage4.py.",
        "",
        "Cách tính 'Ưu tiên' (từ lần chạy đầu, chỉ là gợi ý đọc trước):",
        f"  +2 chrF < {CHRF_LOW}; +2 xưng hô (đại từ ngôi 1-2) khác bản người; +2 thuật ngữ glossary người dùng mà máy bỏ;",
        f"  +1 độ dài máy/người ngoài [{LEN_LO}; {LEN_HI}]; +0.5 mỗi cờ meaning_check / name_missing (độ tin cậy thấp).",
        "  Cao: tổng ≥ 3; Trung bình: ≥ 1.5; Thấp: còn lại. 'Không so được': thiếu bản người hoặc bản máy.",
        "",
        "Lưu ý: chrF và xưng hô khớp chỉ so với MỘT bản người, nên bản người khác phong cách vẫn bị điểm thấp. Hãy tin mắt đọc của bạn hơn con số.",
        "Bản người nên coi là chưa chuẩn: nếu bạn sửa, ghi vào 'Bản final', đừng sửa cột 'Bản người' để còn giữ mốc so sánh.",
        f"Quyết định: {' | '.join(DECISIONS)}",
        f"Loại lỗi (trùng mã stage4.py): {', '.join(ERROR_CODES)}",
    ]
    if meta:
        guide += ["", "Nguồn dữ liệu:"] + [f"  {k}: {v}" for k, v in meta.items()]
    for i, line in enumerate(guide, 1):
        ws0.cell(row=i, column=1, value=line)
    ws0["A1"].font = Font(bold=True, size=14)
    ws0.column_dimensions["A"].width = 140

    ws = wb.create_sheet("Đọc")
    machine_cols = [f"Bản máy [{lb}]" for lb in labels]
    chrf_cols = [f"chrF [{lb}]" for lb in labels]
    headers = HEADERS_FIXED_LEFT + machine_cols + chrf_cols + ["Cờ QA"] + HEADERS_REVIEW
    ws.append(headers)
    fills = {"Cao": "F8CBAD", "Trung bình": "FFE699", "Thấp": "E2EFDA", "Không so được": "D9D9D9"}
    review_fill = PatternFill("solid", fgColor="DDEBF7")
    for r in rows:
        ws.append([r["ref"], r["chapter"], r["para"], r["mode"], r["priority"], "; ".join(r["reasons"]), r["source"], r["gold"]]
                  + [r["machine"][lb] for lb in labels] + [r["chrf"].get(lb) for lb in labels]
                  + [",".join(r["soft"])] + ["", "", "", ""])
    widths = {"Mã": 9, "Chương": 8, "Đoạn": 7, "Loại": 10, "Ưu tiên": 13, "Lý do": 34, "EN": 48, "Bản người": 48, "Cờ QA": 18,
              "Quyết định": 20, "Bản final": 48, "Loại lỗi": 13, "Ghi chú": 28}
    for i, h in enumerate(headers, 1):
        ws.column_dimensions[get_column_letter(i)].width = widths.get(h, 48 if h.startswith("Bản máy") else 10)
        c = ws.cell(row=1, column=i)
        c.font = Font(bold=True)
        c.fill = review_fill if h in HEADERS_REVIEW else PatternFill("solid", fgColor="BDD7EE")
        c.alignment = Alignment(wrap_text=True, vertical="center")
    n = len(rows)
    pcol = headers.index("Ưu tiên") + 1
    for ri in range(2, n + 2):
        for ci in range(1, len(headers) + 1):
            ws.cell(row=ri, column=ci).alignment = Alignment(wrap_text=True, vertical="top")
        ws.cell(row=ri, column=pcol).fill = PatternFill("solid", fgColor=fills[ws.cell(row=ri, column=pcol).value])
        for h in HEADERS_REVIEW:
            ws.cell(row=ri, column=headers.index(h) + 1).fill = review_fill
    if n:
        d1 = DataValidation(type="list", formula1='"' + ",".join(x.replace(",", ";") for x in DECISIONS) + '"', allow_blank=True)
        d2 = DataValidation(type="list", formula1='"' + ",".join(ERROR_CODES) + '"', allow_blank=True)
        ws.add_data_validation(d1)
        ws.add_data_validation(d2)
        d1.add(f"{get_column_letter(headers.index('Quyết định') + 1)}2:{get_column_letter(headers.index('Quyết định') + 1)}{n + 1}")
        d2.add(f"{get_column_letter(headers.index('Loại lỗi') + 1)}2:{get_column_letter(headers.index('Loại lỗi') + 1)}{n + 1}")
    ws.freeze_panes = "H2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{max(n + 1, 2)}"

    wt = wb.create_sheet("Tổng quan")
    per = summarize(rows, runs)
    wt.append(["Chương", "Đoạn", "Cao", "Trung bình", "Thấp", "Không so được", "Thiếu bản người", f"chrF TB [{labels[0]}]"])
    for ch in sorted(per):
        c = per[ch]
        wt.append([ch, c.get("đoạn", 0), c.get("Cao", 0), c.get("Trung bình", 0), c.get("Thấp", 0), c.get("Không so được", 0),
                   c.get("thiếu bản người", 0), c.get("chrf")])
    for i in range(1, 9):
        wt.cell(row=1, column=i).font = Font(bold=True)
        wt.column_dimensions[get_column_letter(i)].width = 16

    wg = wb.create_sheet("Thuật ngữ")
    wg.append(["Thuật ngữ nguồn", "Glossary", "Số đoạn", "Người có dùng", "Máy bỏ sót", "Người không dùng", "Đoạn đầu tiên"])
    for g in glossary:
        wg.append([g["term"], g["tgt"], g["n"], g["gold_has"], g["machine_misses"], g["gold_lacks"], g["first_ref"]])
    for i in range(1, 8):
        wg.cell(row=1, column=i).font = Font(bold=True)
        wg.column_dimensions[get_column_letter(i)].width = 22
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    wb.save(path)
    return path


def main(argv=None):
    from s3_export_pending import parse_chapter_spec
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--chapter", required=True)
    ap.add_argument("--runs", action="append", required=True, help="THƯ_MỤC hoặc NHÃN=THƯ_MỤC; lần đầu là bản chính để tính ưu tiên")
    ap.add_argument("--out", default="out/review/doc.xlsx")
    args = ap.parse_args(argv)
    try:
        chapters = parse_chapter_spec(args.chapter)
    except ValueError as e:
        ap.error(str(e))
    runs = {}
    for spec in args.runs:
        label, _, path = spec.partition("=") if "=" in spec else (os.path.basename(os.path.normpath(spec)), "", spec)
        runs[label] = load_run(path)
    import step9_context as S9
    from step2_check_db import get_conn
    conn = get_conn()
    try:
        cur = conn.cursor()
        w = S9.load_world(cur, S9.get_book_id(cur, S9.BOOK_KEY))
    finally:
        conn.close()
    rows, gl = build_rows(w, chapters, runs)
    path = write_xlsx(rows, gl, runs, args.out, meta={"chương": args.chapter, **{f"run {k}": a for k, a in zip(runs, args.runs)}})
    c = Counter(r["priority"] for r in rows)
    print(f"{len(rows)} đoạn: {dict(c)}")
    print("đã ghi", path)


if __name__ == "__main__":
    main()
