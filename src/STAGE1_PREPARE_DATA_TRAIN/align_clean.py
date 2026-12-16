#!/usr/bin/env python3
r"""
Stage 1 - Align & Clean  (+ tạo bảng gán nhãn cho Stage 1.5)

Chạy:
    Chỉ đọc nhân vật từ sql
    python align_clean.py --source bản_gốc_1.txt --target bản_dịch.txt --out out_dir

    Vừa đọc từ SQL Server, vừa gộp thêm nhân vật mới từ characters.csv
    python align_clean.py --source bản_gốc_1.txt --target bản_dịch.txt --chars-csv seed/characters.csv --out E:\app\translation_language_novel_context\data\chapters_3_4\out

    Chỉ đọc nhân vật từ characters.csv, không đụng DB:
    python align_clean.py --source bản_gốc_1.txt --target bản_dịch.txt --no-db --out E:\app\translation_language_novel_context\data\chapters_3_4\out

Đầu ra (trong out_dir):
    aligned_pairs.csv       một dòng / đoạn gốc: source_en, target_vi, kind, conf, flags
    align_report.md         đoạn không ghép được, ghép độ tin cậy thấp, cảnh báo cần sửa tay
    annotation_sheet.xlsx   bảng gán nhãn Stage 1.5 (có dropdown, ô đoán tô vàng)
"""
import argparse, csv, math, os, re, sys
from collections import defaultdict

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from check_chapter_files import (
    CH_SRC,
    CH_TGT,
    JUNK,
    NOTE_BLOCK_HEAD,
    NOTE_PARA,
    SEP,
    read_paras as _read_paras_with_stats,
    strip_inline_notes,
)
from steps.step1_read_excel import MODES, STATES
from steps.step3_import_db import BOOK_KEY

KNOWN_CHARS = []
GROUPS = []

def load_chars_from_db(book_key=BOOK_KEY):
    from steps.step2_check_db import get_conn
    from steps.step3_import_db import get_book_id

    conn = get_conn()
    try:
        cur = conn.cursor()
        book_id = get_book_id(cur, book_key)
        cur.execute(
            "SELECT Name, CharacterKind FROM dbo.Characters "
            "WHERE BookId = ? ORDER BY CharacterId",
            (book_id,),
        )
        persons, groups = [], []
        for name, kind in cur.fetchall():
            if kind == "person":
                persons.append(name)
            elif kind == "group":
                groups.append(name)
        return persons, groups
    finally:
        conn.close()

# Sửa tự động trên bản dịch (đã chốt trong chot_db.md)
AUTO_FIXES = [
    (re.compile(r"Shcale"), "Schale"),
    (re.compile(r"Hội đồng [Hh]ọc [Ss]inh"), "Hội Học Sinh"),
    (re.compile(r"Huff\.\.\.\s*Huff\.\.\."), "Hộc...Hộc..."),
]
# Cảnh báo: không tự sửa vì phụ thuộc ngữ cảnh -> đưa vào báo cáo
FLAG_PATTERNS = [
    (re.compile(r"(?<!đàn )(?<!\w)ông(?!\w)"), "'ông' -> 'anh' nếu nói về Sensei"),
    (re.compile(r"(?<!\w)bạn(?!\w)"), "'bạn' -> xem lại (Plana/Arona nói với Sensei dùng 'thầy')"),
]


# ----------------------------------------------------------------- ĐỌC FILE
def read_paras(path):
    """Đọc file .txt và tách thành danh sách đoạn văn (đã chuẩn hóa NFC)."""
    return _read_paras_with_stats(path)[0]


def norm_src(p):
    p = p.replace("“", '"').replace("”", '"').replace("’", "'").replace("‘", "'")
    p = re.sub(r"\s+", " ", p).strip()
    p, _ = strip_inline_notes(p)
    return p


def curly_quotes(p):
    """Đổi " thẳng thành “ ” theo thứ tự mở/đóng trong từng đoạn."""
    out, open_q = [], True
    for ch in p:
        if ch == '"':
            out.append("“" if open_q else "”")
            open_q = not open_q
        else:
            out.append(ch)
    return "".join(out)


def split_chapters(paras, heading_re, drop_junk=True):
    """-> (chapters: {num: {'title','paras':[(text, scene_break_before)]}}, ignored_before_first)"""
    chapters, cur, ignored, brk = {}, None, [], False
    in_note_block, in_unclosed_note = False, False
    for p in paras:
        if not p:
            continue
        m = heading_re.match(p)
        if m:
            cur = int(m.group(1))
            if cur in chapters:
                raise ValueError(f"Trùng tiêu đề chương {cur}.")
            chapters[cur] = {"title": m.group(2).strip(), "paras": []}
            brk = False
            in_note_block = False
            in_unclosed_note = False
            continue
        if cur is None:
            ignored.append(p)
            continue
        if SEP.match(p):
            brk = True
            in_note_block = False
            in_unclosed_note = False
            continue
        if drop_junk:
            if JUNK.match(p) or in_note_block:
                continue
            if NOTE_BLOCK_HEAD.match(p):
                in_note_block = True
                continue
            if in_unclosed_note:
                in_unclosed_note = False
                if p.rstrip().endswith(")") or NOTE_PARA.match(p):
                    continue
            if NOTE_PARA.match(p):
                if p.lstrip().startswith("(") and not p.rstrip().endswith(")"):
                    in_unclosed_note = True
                continue
        chapters[cur]["paras"].append((p, brk))
        brk = False
    return chapters, ignored


# ----------------------------------------------------------------- ĐẶC TRƯNG
def kind(p):
    s = p.strip()
    if s[:1] in ('"', "“", "”"):
        return "speech"
    if s[:1] in ("'", "‘") and s[-1:] in ("'", "’"):
        return "thought"
    if s[:1] == "「":
        return "system"
    if len(s) <= 25:
        return "short"
    return "narr"


def kind_compat(a, b):
    if a == b:
        return 2.0 if a != "short" else 1.5
    if {a, b} == {"short", "narr"}:
        return 0.3
    return -1.2


def known_set(p):
    return {c for c in KNOWN_CHARS if c.lower() in p.lower()}


def name_tokens(p):
    return {t.lower() for t in re.findall(r"\b[A-ZĐ][\w]{2,}\b", p)}


def digits(p):
    return set(re.findall(r"\d+(?:[.,]\d+)?", p.replace(",", ".")))


def _features(text):
    return kind(text), known_set(text), name_tokens(text), digits(text), "?" in text, len(text)


def pair_score(s, t):
    return _score_features(_features(s), _features(t))


def _score_features(left, right):
    sk, a, names_s, ds, qs, ns = left
    tk, b, names_t, dt, qt, nt = right
    sc = kind_compat(sk, tk)
    if a or b:
        sc += 1.5 if a == b else (0.6 if a & b else -1.0)
    shared = names_s & names_t
    sc += min(1.5, 0.5 * len(shared))
    if ds or dt:
        sc += 1.0 if ds == dt else -0.6
    sc += 0.5 if qs == qt else -0.4
    if ns > 60 or nt > 60:
        lr = nt / max(ns, 1)
        if not (0.8 <= lr <= 2.0):
            sc -= min(2.0, abs(math.log(lr / 1.25)) * 1.5)
    return sc


GAP = -2.0
MERGE_PEN = -0.5


def align(src, tgt):
    """DP: 1:1, 1:2, 2:1, bỏ nguồn, bỏ đích. Trả về list (src_idx[], tgt_idx[], score)."""
    n, m = len(src), len(tgt)
    left, right = list(map(_features, src)), list(map(_features, tgt))
    left_pairs = [_features(a + " " + b) for a, b in zip(src, src[1:])]
    right_pairs = [_features(a + " " + b) for a, b in zip(tgt, tgt[1:])]
    NEG = -1e9
    dp: list[list[float]] = [[NEG] * (m + 1) for _ in range(n + 1)]
    bp: list[list[tuple[int, int] | None]] = [[None] * (m + 1) for _ in range(n + 1)]
    dp[0][0] = 0.0
    for i in range(n + 1):
        for j in range(m + 1):
            cur = dp[i][j]
            if cur == NEG:
                continue
            def upd(ni, nj, val, move):
                if val > dp[ni][nj]:
                    dp[ni][nj], bp[ni][nj] = val, move
            if i < n and j < m:
                upd(i + 1, j + 1, cur + _score_features(left[i], right[j]), (1, 1))
            if i < n and j + 1 < m:
                upd(i + 1, j + 2, cur + _score_features(left[i], right_pairs[j]) + MERGE_PEN, (1, 2))
            if i + 1 < n and j < m:
                upd(i + 2, j + 1, cur + _score_features(left_pairs[i], right[j]) + MERGE_PEN, (2, 1))
            if i < n:
                upd(i + 1, j, cur + GAP, (1, 0))
            if j < m:
                upd(i, j + 1, cur + GAP, (0, 1))
    out, i, j = [], n, m
    while i > 0 or j > 0:
        step = bp[i][j]
        if step is None:
            break
        di, dj = step
        pi, pj = i - di, j - dj
        sc = None
        if di and dj:
            sc = _score_features((left if di == 1 else left_pairs)[pi], (right if dj == 1 else right_pairs)[pj])
        out.append((list(range(pi, i)), list(range(pj, j)), sc))
        i, j = pi, pj
    return out[::-1]


def conf_of(score):
    if score is None:
        return "none"
    return "high" if score >= 3.0 else ("mid" if score >= 1.5 else "low")


# ----------------------------------------------------------------- CHUẨN HÓA BẢN DỊCH
def clean_target(p):
    flags = []
    p, note_removed = strip_inline_notes(p)
    if re.search(r"https?://\S+", p):
        p = re.sub(r"\s*https?://\S+", "", p).strip()
        note_removed = True
    if note_removed:
        flags.append("tl_note_removed")
    for rx, rep in AUTO_FIXES:
        if rx.search(p):
            p = rx.sub(rep, p)
            flags.append("auto_fix")
    if '"' in p:
        p = curly_quotes(p)
        flags.append("quotes_normalized")
    if p.count("“") != p.count("”"):
        flags.append("unbalanced_quotes")
    for rx, msg in FLAG_PATTERNS:
        if rx.search(p):
            flags.append("check:" + msg)
    return p, sorted(set(flags))


# ----------------------------------------------------------------- ĐOÁN NHÃN (chỉ để điền sẵn)
def _name_rx():
    names = sorted(KNOWN_CHARS, key=len, reverse=True)
    return re.compile(r"\b(" + "|".join(re.escape(n) for n in names) + r")\b(?!'s)")


NAME_RX = _name_rx()
PROTAGONIST = "Sensei"


def subject_name(txt):
    """Tên nhân vật cuối cùng KHÔNG ở dạng sở hữu ('s): thường là chủ ngữ của câu dẫn."""
    best = None
    for m in _name_rx().finditer(txt):
        best = m.group(1)
    return best


def guess_mode(s):
    kd = kind(s)
    if kd == "speech":
        return "speech"
    if kd == "thought":
        return "thought"
    if kd == "system":
        return "system"
    if kd == "short" and len(s.split()) <= 3 and not known_set(s):
        return "sfx"
    return "narration"


THIRD_PERSON_SENSEI_EN = re.compile(
    r"\bSensei(?:'s|\s+(?:is|was|has|had|can|could|will|would|did|doesn't|didn't|felt|looked|turned|went|came|tried|said))\b"
    r"|\b(?:Where|Who|What|Is|Was)\s+(?:is|was)\s+Sensei\b"
    r"|\b(?:kill|find|hate|hated|protect|save|saving|for|about|of|to)\s+Sensei\b",
    re.I,
)
DIRECT_SENSEI_EN = re.compile(r"(?:^|[,“\"…\-]\s*)(?:S-)?Sensei(?=[,!?….”\"'\s]|$)")


def guess_labels(rows):
    """Điền sẵn mode/speaker/listener/state bằng luật đơn giản (chỉ là ĐOÁN, bạn duyệt lại)."""
    hist = []  # người nói đã xác định của các đoạn speech gần nhất trong cảnh hiện tại
    for k, r in enumerate(rows):
        if r.get("scene_break"):
            hist.clear()
        s = r["source_en"]
        mode = guess_mode(s)
        r["mode"], r["speaker"], r["listener"], r["state"] = mode, "", "", "normal"
        if mode == "narration":
            r["speaker"] = "Narrator"
        elif mode == "thought":
            r["speaker"] = PROTAGONIST
        elif mode == "speech":
            spk = ""
            prev = rows[k - 1] if k > 0 else None
            if prev is not None and prev["mode"] == "narration" and not r.get("scene_break"):
                spk = subject_name(prev["source_en"]) or ""
            elif prev is not None and prev["mode"] == "speech" and hist:
                # đối thoại xen kẽ: lấy người nói khác gần nhất trong cùng cảnh
                for sp in reversed(hist[-6:]):
                    if sp != hist[-1]:
                        spk = sp
                        break
            vocative = (
                bool(DIRECT_SENSEI_EN.search(s))
                and not THIRD_PERSON_SENSEI_EN.search(s)
                and spk != PROTAGONIST
            )
            if spk:
                hist.append(spk)
            r["speaker"] = spk
            if spk and spk != PROTAGONIST:
                r["listener"] = PROTAGONIST
            elif spk == PROTAGONIST:
                r["listener"] = next((x for x in reversed(hist[:-1]) if x != PROTAGONIST), "")
            elif vocative:
                r["listener"] = PROTAGONIST
        r["guess"] = "Y"
    return rows


# ----------------------------------------------------------------- XUẤT
def write_xlsx(rows, path):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment
    from openpyxl.worksheet.datavalidation import DataValidation
    from openpyxl.utils import get_column_letter

    F = "Arial"
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "Annotate"
    lst = wb.create_sheet("Lists")
    guide = wb.create_sheet("Hướng dẫn", 0)

    cols = ["chapter", "para", "mode", "speaker", "listener", "state", "confirmed",
            "scene_break", "source_en", "target_vi", "align", "flags", "note"]
    ws.append(cols)
    for c in range(1, len(cols) + 1):
        cell = ws.cell(1, c)
        cell.font = Font(name=F, bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="3C3489")
        cell.alignment = Alignment(vertical="center")
    yellow = PatternFill("solid", fgColor="FFF2CC")
    for r in rows:
        ws.append([r["chapter"], r["para"], r["mode"], r["speaker"], r["listener"], r["state"], "",
                   "Y" if r["scene_break"] else "", r["source_en"], r["target_vi"],
                   r["conf"], "; ".join(r["flags"]), ""])
    widths = {"A": 8, "B": 6, "C": 11, "D": 14, "E": 14, "F": 12, "G": 10, "H": 11,
              "I": 60, "J": 60, "K": 8, "L": 34, "M": 24}
    for k, w in widths.items():
        ws.column_dimensions[k].width = w
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            cell.font = Font(name=F, size=10)
            cell.alignment = Alignment(wrap_text=True, vertical="top")
        for idx in (2, 3, 4, 5):  # mode, speaker, listener, state: ô đoán
            row[idx].fill = yellow
    ws.freeze_panes = "C2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(cols))}{ws.max_row}"

    # Lists
    lists = {"A": ("mode", MODES), "B": ("speaker", ["Narrator"] + KNOWN_CHARS + GROUPS),
             "C": ("listener", KNOWN_CHARS + GROUPS), "D": ("state", STATES),
             "E": ("confirmed", ["Y"])}
    for col, (name, vals) in lists.items():
        lst[f"{col}1"] = name
        lst[f"{col}1"].font = Font(name=F, bold=True)
        for i, v in enumerate(vals, start=2):
            lst[f"{col}{i}"] = v
            lst[f"{col}{i}"].font = Font(name=F)
    last = ws.max_row
    def dv(col, lcol, n):
        if last < 2:
            return
        d = DataValidation(type="list", formula1=f"=Lists!${lcol}$2:${lcol}${n + 1}", allow_blank=True,
                           showErrorMessage=False)
        ws.add_data_validation(d)
        d.add(f"{col}2:{col}{last}")
    dv("C", "A", len(MODES)); dv("D", "B", len(lists["B"][1])); dv("E", "C", len(lists["C"][1]))
    dv("F", "D", len(STATES)); dv("G", "E", 1)

    # Hướng dẫn
    g = [
        ["Bảng gán nhãn Stage 1.5"],
        [""],
        ["Cột cần sửa/điền (ô tô vàng là ĐOÁN tự động, hãy kiểm tra):"],
        ["mode", "speech = lời nói; thought = suy nghĩ; narration = lời dẫn; system = tin nhắn hệ thống; sfx = tiếng động"],
        ["speaker", "Ai nói / ai nghĩ. Lời dẫn truyện = Narrator. Nếu chưa chắc để trống hoặc chọn 'Arona|Plana'."],
        ["listener", "Nói với ai (để trống nếu độc thoại hoặc lời dẫn)."],
        ["state", "Trạng thái cảm xúc/quan hệ của đoạn: " + ", ".join(STATES)],
        ["confirmed", "Gõ Y khi bạn đã kiểm tra dòng đó."],
        ["note", "Ghi chú tự do (ví dụ: 'đổi sang hostile từ đoạn này')."],
        [""],
        ["Không sửa: chapter, para (chỉ số đoạn trong bản gốc đã làm sạch), source_en."],
        ["Cột align = độ tin cậy ghép gốc-dịch (low/none cần xem lại target_vi); flags = cảnh báo từ script."],
        [""],
        ["Ví dụ một dòng đã điền:"],
        ["chapter", "para", "mode", "speaker", "listener", "state", "confirmed"],
        [2, 138, "speech", "Arona", "Sensei", "worried", "Y"],
    ]
    for row in g:
        guide.append(row)
    guide.column_dimensions["A"].width = 14
    guide.column_dimensions["B"].width = 100
    for row in guide.iter_rows():
        for c in row:
            c.font = Font(name=F, size=10)
    guide["A1"].font = Font(name=F, size=13, bold=True)
    guide["A3"].font = Font(name=F, size=10, bold=True)
    guide["A14"].font = Font(name=F, size=10, bold=True)
    wb.save(path)


def _load_known_chars(chars_csv, no_db):
    """Nạp danh sách nhân vật/nhóm từ SQL Server và/hoặc characters.csv."""
    persons, groups = [], []
    if not no_db:
        try:
            persons, groups = load_chars_from_db(BOOK_KEY)
        except Exception as e:  # DB tắt / chưa cài pyodbc: vẫn chạy được bằng characters.csv
            print(f"CẢNH BÁO: không đọc được nhân vật từ SQL Server ({type(e).__name__}: {str(e)[:120]}). "
                  f"Sẽ chỉ dùng --chars-csv (thêm --no-db để tắt cảnh báo này).", file=sys.stderr)
    if chars_csv:
        with open(chars_csv, encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                name = (r.get("name") or "").strip()
                kind = (r.get("kind") or "person").strip()
                if not name:
                    continue
                if kind == "person" and name not in persons:
                    persons.append(name)
                elif kind == "group" and name not in groups:
                    groups.append(name)
    KNOWN_CHARS[:] = persons
    GROUPS[:] = groups
    if not KNOWN_CHARS:
        print("CẢNH BÁO: danh sách nhân vật trống nên không đoán được speaker/listener. "
              "Hãy truyền --chars-csv seed/characters.csv hoặc bật kết nối SQL Server.", file=sys.stderr)


def _align_chapter(ch, sp, tp_raw, stats, report):
    """Ghép các đoạn EN và VI của một chương, trả về danh sách row và cập nhật stats/report."""
    if tp_raw is None:               # chương mới: chỉ có bản gốc
        stats["no_target"] += len(sp)
        return [dict(chapter=ch, para=i, source_en=txt, target_vi="", conf="none",
                     flags=["no_target"], scene_break=brk, score=None)
                for i, (txt, brk) in enumerate(sp, start=1)]

    tgt_clean, tgt_flags, tgt_brk = [], [], []
    for t, brk in tp_raw:
        c, f = clean_target(t)
        tgt_clean.append(c); tgt_flags.append(f); tgt_brk.append(brk)
    src_txt = [p for p, _ in sp]
    ch_rows = []
    for si, ti, sc in align(src_txt, tgt_clean):
        conf = conf_of(sc)
        if si and not ti:
            for i in si:
                ch_rows.append(dict(chapter=ch, para=i + 1, source_en=src_txt[i], target_vi="",
                                    conf="none", flags=["target_missing"], scene_break=sp[i][1], score=None))
                stats["target_missing"] += 1
            continue
        if ti and not si:
            for j in ti:
                report.append(f"- Ch.{ch}: đoạn dịch #{j+1} không có nguồn: “{tgt_clean[j][:90]}”")
                stats["source_missing"] += 1
            continue
        tvi = " ".join(tgt_clean[j] for j in ti)
        fl = sorted({x for j in ti for x in tgt_flags[j]})
        if len(si) == 2:
            fl.append("merge_2src_1tgt"); stats["merge_2_1"] += 1
        if len(ti) == 2:
            fl.append("merge_1src_2tgt"); stats["merge_1_2"] += 1
        brk = any(tgt_brk[j] for j in ti) or any(sp[i][1] for i in si)
        for n_, i in enumerate(si):
            ch_rows.append(dict(chapter=ch, para=i + 1, source_en=src_txt[i],
                                target_vi=tvi if n_ == 0 else "(gộp với đoạn trên)",
                                conf=conf, flags=list(fl), scene_break=(brk if n_ == 0 else False), score=sc))
        stats[conf] += 1
    return ch_rows


def _write_report(out_dir, src_ch, tgt_ch, tgt_ign, rows, stats, report):
    """Xuất báo cáo align_report.md và in phần đầu ra màn hình."""
    report_path = os.path.join(out_dir, "align_report.md")
    with open(report_path, "w", encoding="utf-8") as f:
        f.write("# Báo cáo Align & Clean\n\n")
        f.write(f"- Đoạn nguồn: {sum(len(c['paras']) for c in src_ch.values())} "
                f"({', '.join(f'ch.{k}: {len(v['paras'])}' for k, v in sorted(src_ch.items()))})\n")
        if tgt_ch:
            f.write(f"- Đoạn dịch: {sum(len(c['paras']) for c in tgt_ch.values())}\n")
            f.write(f"- Bỏ khỏi bản dịch: {len(tgt_ign)} đoạn trước 'Chương 1'\n")
        else:
            f.write(f"- Chế độ chỉ có bản gốc: {stats['no_target']} đoạn, chưa có bản dịch\n")
        f.write(f"- Độ tin cậy ghép: high={stats['high']}, mid={stats['mid']}, low={stats['low']}, "
                f"gộp 2 nguồn→1 dịch={stats['merge_2_1']}, 1 nguồn→2 dịch={stats['merge_1_2']}\n")
        f.write(f"- Nguồn không có bản dịch: {stats['target_missing']}; bản dịch không có nguồn: {stats['source_missing']}\n\n")
        if report:
            f.write("## Chương/đoạn không ghép được\n\n" + "\n".join(report) + "\n\n")
        f.write("## Đoạn gốc không có bản dịch\n\n")
        miss = [r for r in rows if "target_missing" in r["flags"]]
        f.write("\n".join(f"- Ch.{r['chapter']} đoạn {r['para']}: “{r['source_en'][:90]}”" for r in miss) or "(không có)")
        f.write("\n\n## Các đoạn bị gộp (cần kiểm tra để tách 1-1 trên Excel)\n\n")
        merged_rows = [
            r for r in rows
            if any(x in ("merge_2src_1tgt", "merge_1src_2tgt") for x in r["flags"])
            or str(r.get("target_vi") or "").startswith("(gộp")
        ]
        for r in merged_rows:
            mfl = [x for x in r["flags"] if x.startswith("merge_")]
            f.write(
                f"- Ch.{r['chapter']} đoạn {r['para']} ({', '.join(mfl) or 'gộp'})\n"
                f"  - EN: {r['source_en'][:120]}\n"
                f"  - VI: {r['target_vi'][:120]}\n"
            )
        if not merged_rows:
            f.write("(không có)\n")
        f.write("\n## Ghép độ tin cậy thấp (cần xem lại)\n\n")
        low = [r for r in rows if r["conf"] == "low"]
        for r in low:
            f.write(f"- Ch.{r['chapter']} đoạn {r['para']}\n  - EN: {r['source_en'][:110]}\n  - VI: {r['target_vi'][:110]}\n")
        if not low:
            f.write("(không có)\n")
        f.write("\n## Cảnh báo cần sửa tay trong bản dịch\n\n")
        warn = [r for r in rows if any(x.startswith("check:") or x == "unbalanced_quotes" for x in r["flags"])]
        for r in warn:
            fl = [x for x in r["flags"] if x.startswith("check:") or x == "unbalanced_quotes"]
            f.write(f"- Ch.{r['chapter']} đoạn {r['para']}: {'; '.join(fl)}\n  - VI: {r['target_vi'][:140]}\n")
        if not warn:
            f.write("(không có)\n")
    print(open(report_path, encoding="utf-8").read()[:3000])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", required=True)
    ap.add_argument("--target", help="bỏ trống nếu là chương mới chưa có bản dịch")
    ap.add_argument("--chars-csv", help="seed/characters.csv: nạp danh sách nhân vật cho dropdown + đoán nhãn")
    ap.add_argument("--out", default="out")
    ap.add_argument("--no-db", action="store_true", help="không đọc danh sách nhân vật từ SQL Server")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    _load_known_chars(a.chars_csv, a.no_db)

    src_ch, _ = split_chapters([norm_src(p) for p in read_paras(a.source)], CH_SRC)
    if not src_ch:
        raise SystemExit("Không tìm thấy tiêu đề 'Chapter ...' nào trong --source (kiểm tra lại đúng file EN chưa).")
    tgt_ch, tgt_ign = (split_chapters(read_paras(a.target), CH_TGT) if a.target else (None, []))

    rows, report, stats = [], [], defaultdict(int)
    for ch in sorted(src_ch):
        sp = src_ch[ch]["paras"]
        if tgt_ch is not None and ch not in tgt_ch:
            report.append(f"- Chương {ch}: không có trong bản dịch.")
            continue
        rows.extend(_align_chapter(ch, sp, tgt_ch[ch]["paras"] if tgt_ch is not None else None, stats, report))

    for ch in sorted({r["chapter"] for r in rows}):
        guess_labels([r for r in rows if r["chapter"] == ch])

    with open(os.path.join(a.out, "aligned_pairs.csv"), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["book_key", "chapter", "para", "source_en", "target_vi", "conf", "flags", "scene_break"])
        for r in rows:
            w.writerow([BOOK_KEY, r["chapter"], r["para"], r["source_en"], r["target_vi"], r["conf"],
                        "; ".join(r["flags"]), "Y" if r["scene_break"] else ""])
    write_xlsx(rows, os.path.join(a.out, "annotation_sheet.xlsx"))
    _write_report(a.out, src_ch, tgt_ch, tgt_ign, rows, stats, report)


if __name__ == "__main__":
    main()
