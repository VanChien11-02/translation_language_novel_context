r"""s3_suggest_rules.py - ĐỀ XUẤT rule xưng hô cho pronoun_rules.csv chỉ từ BẢN GỐC TIẾNG ANH (chương mới, chưa có bản dịch người, chưa gắn nhãn).

Khác suggest_pronoun_rules.py (Stage 1: cần annotation_sheet.xlsx + bản dịch VI, nên chỉ chọn được đại từ CÓ THẬT trong bản dịch):
ở đây không có bằng chứng tiếng Việt, API chỉ có thể suy ra quan hệ từ bối cảnh. Vì vậy:
  - mọi dòng đều có `confidence` + `evidence` (trích nguyên văn từ bản gốc, hoặc rule mẫu), và được Python kiểm lại;
  - đại từ chỉ được chọn trong TỪ VỰNG CHO PHÉP (các đại từ đã dùng trong rule đã duyệt + bộ đại từ tiếng Việt thông dụng);
  - `confirmed` LUÔN để trống: load_world chỉ đọc rule đã duyệt (Y), nên chưa duyệt thì chưa ảnh hưởng prompt;
  - dòng `confidence = low` không vào pronoun_rules.csv mà vào pronoun_rules_review.csv kèm lý do.

STATE: cùng một cặp có thể xưng hô khác nhau theo trạng thái (vd Saori -> Sensei: 'hostile' = ta / ngươi, 'panic' = em / thầy).
  - mỗi cặp được đề xuất một dòng state='*'; dòng state riêng (hostile, panic...) CHỈ khi đoạn trích cho thấy đại từ thật sự đổi;
  - state phải thuộc danh sách hợp lệ của Stage 1 (steps.step1_read_excel.STATES); dòng state phải có dòng '*' (đã có hoặc vừa đề xuất)
    và phải KHÁC dòng '*' (nếu trùng thì thừa, bị loại);
  - ở chế độ không nhãn (Stage 3) mỗi dòng state là MỘT lựa chọn thêm cho model, nên đừng thêm dòng state khi chưa chắc;
  - mốc thời gian (start_chapter / start_para / end_chapter / end_para) để TRỐNG: nếu trạng thái chỉ đúng trong một đoạn truyện
    (vd 'ta / ngươi' trước 3:59) thì bạn tự điền mốc khi duyệt.

Cặp được chọn: hai nhân vật (đã có trong characters.csv) đứng gần nhau (cách <= 2 đoạn) trong >= 2 cửa sổ 14 đoạn mà chưa có rule nào giữa họ
(speaker -> listener, mode speech; mỗi chiều xét riêng). Gợi ý MẪU (Sensei <-> học sinh) lấy từ các rule đã duyệt, đưa vào prompt chứ không sao chép mù.

  python s3_suggest_rules.py --en ..\data\source_en\chap101_en.txt --chapters 101 --seed-dir ..\seed --offline        (0đ, chỉ gợi ý theo mẫu)
  python s3_suggest_rules.py --en ... --chapters 91-100 --seed-dir ..\seed --style-guide ..\seed\style_guide.txt    (gọi Gemini, xem trước)
  python s3_suggest_rules.py --en ... --chapters 91-100 --seed-dir ..\seed --apply                                  (nối vào CSV, confirmed trống)
"""
import argparse
import csv
import hashlib
import json
import os
import re
import shutil
import sys
import time
from collections import Counter, defaultdict
from dataclasses import dataclass
from itertools import combinations

import s3_common as C

import seed_layout

RULE_FIELDS = ["speaker", "listener", "mode", "state", "self", "address", "refer", "start_chapter", "start_para", "end_chapter", "end_para", "confirmed", "note"]
REVIEW_FIELDS = RULE_FIELDS + ["reason"]
PROMPT_VERSION = "en1"
WINDOW = 14                                                              # cửa sổ đoạn ~ một chunk
BASE_VOCAB = ["tôi", "tao", "tớ", "mình", "em", "anh", "chị", "cô", "chú", "bác", "ông", "bà", "thầy", "cậu", "mày", "ta", "ngươi", "ngài",
              "chàng", "nàng", "con", "cháu", "chúng tôi", "chúng ta", "các em", "các cậu", "bọn tôi", "bọn ta",
              "hắn", "hắn ta", "cô ấy", "cô ta", "anh ấy", "anh ta", "ông ta", "bà ta", "họ", "bọn họ"]
HONORIFIC = ("san", "chan", "kun", "sama", "senpai", "sensei", "dono", "tan")
SEP = re.compile(r"\s*/\s*")


@dataclass(frozen=True)
class SuggestConfig:
    teacher: str = "Sensei"
    min_windows: int = 2          # cặp phải đứng chung cửa sổ từ ngần này lần
    min_mentions: int = 3         # mỗi người phải được nhắc từ ngần này lần
    snippets: int = 4             # số đoạn trích cho mỗi cặp
    snippet_chars: int = 450
    min_support: int = 2          # mẫu Sensei <-> học sinh cần ít nhất ngần này rule đã duyệt


# ------------------------------------------------------------------ đọc dữ liệu
def read_rows(path):
    """Đọc CSV (có hoặc không BOM). File không tồn tại -> []"""
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = [{(k or "").strip(): (v or "").strip() for k, v in r.items()} for r in csv.DictReader(f)]
    return [r for r in rows if any(r.values())]


def split_variants(v):
    return [x.strip() for x in re.split(r"[|;]", v or "") if x.strip()]


class Roster:
    """Nhân vật dạng 'person' trong characters.csv, nhận diện theo tên + biệt danh (cột aliases), phân biệt hoa thường, theo ranh giới từ."""

    def __init__(self, char_rows):
        self.rows = {r["name"]: r for r in char_rows if (r.get("kind") or "person") == "person" and r.get("name")}
        self.alias = {}
        for name, r in self.rows.items():
            for a in [name] + split_variants(r.get("aliases")):
                self.alias.setdefault(a.lower(), name)
        self.rx = {name: re.compile(r"(?<![A-Za-z0-9])(?:" + "|".join(self._alt(a) for a in sorted({name, *split_variants(r.get("aliases"))}, key=len, reverse=True))
                                    + r")(?![A-Za-z0-9])") for name, r in self.rows.items()}

    @staticmethod
    def _alt(a):
        """Chữ cái đầu không phân biệt hoa thường (biệt danh 'the man' phải khớp cả 'The man' đầu câu); phần còn lại phân biệt."""
        return f"[{a[0].upper()}{a[0].lower()}]{re.escape(a[1:])}" if a[0].isalpha() else re.escape(a)

    def canon(self, label):
        return self.alias.get((label or "").strip().lower())

    def present(self, text):
        return {n for n, rx in self.rx.items() if rx.search(text)}

    def vocab_names(self):
        return {r.get("display_vi") or n for n, r in self.rows.items()} | set(self.rows)


def load_en(path, wanted):
    """{chương: [đoạn]} từ file EN, cùng cách extract_seed.py đọc (check_chapter_files.read_paras + split)."""
    from check_chapter_files import CH_SRC, LOOKS_SRC, read_paras, split
    paras, _ = read_paras(path)
    chapters, _, _ = split(paras, CH_SRC, LOOKS_SRC)
    got = {ch: data["paras"] for ch, data in sorted(chapters.items()) if ch in wanted}
    if not got:
        raise SystemExit(f"không thấy chương {sorted(wanted)} trong {path}")
    return got


# ------------------------------------------------------------------ cặp còn thiếu rule
NEAR = 2                                                                 # hai người "đứng gần nhau" khi cách nhau <= NEAR đoạn


def find_gaps(roster, rules, chapters_paras, cfg=SuggestConfig()):
    """[{'a','b','windows','missing': [(speaker, listener)...], 'items': [(chương, đoạn, text)]}] sắp theo số cửa sổ giảm dần.
    Một cặp 'tương tác' trong một cửa sổ 14 đoạn khi tên hai người xuất hiện cách nhau <= NEAR đoạn (cùng đoạn cũng tính); chỉ cùng cửa sổ
    nhưng cách xa thì KHÔNG tính (tránh đề xuất rule cho những người không hề nói chuyện với nhau).
    Rule đã có (kể cả chưa duyệt, mode speech hoặc trống) cho một chiều thì chiều đó không còn thiếu."""
    have = {(r.get("speaker"), r.get("listener")) for r in rules if (r.get("mode") or "speech") == "speech"}
    mentions, pair_windows, pair_items = Counter(), Counter(), defaultdict(list)
    for ch, paras in chapters_paras.items():
        pos = defaultdict(list)
        for i, p in enumerate(paras):
            for n in roster.present(p):
                pos[n].append(i)
                mentions[n] += 1
        for a, b in combinations(sorted(pos), 2):
            for start in range(0, len(paras), WINDOW):
                pa = [i for i in pos[a] if start <= i < start + WINDOW]
                pb = [i for i in pos[b] if start <= i < start + WINDOW]
                near = [(i, j) for i in pa for j in pb if abs(i - j) <= NEAR]
                if near:
                    pair_windows[(a, b)] += 1
                    pair_items[(a, b)].extend((ch, k + 1, paras[k]) for k in sorted({k for i, j in near for k in range(min(i, j), max(i, j) + 1)}))
    out = []
    for (a, b), n in pair_windows.most_common():
        if n < cfg.min_windows or mentions[a] < cfg.min_mentions or mentions[b] < cfg.min_mentions:
            continue
        missing = [(s, l) for s, l in ((a, b), (b, a)) if (s, l) not in have]
        if missing:
            out.append(dict(a=a, b=b, windows=n, missing=missing, items=pair_items[(a, b)]))
    return out


def pick_snippets(roster, gap, cfg=SuggestConfig()):
    """Ưu tiên đoạn có CẢ HAI tên và có lời thoại; rồi đoạn có cả hai tên; rồi đoạn có một tên và có lời thoại."""
    def score(it):
        _, _, t = it
        both = len(roster.present(t) & {gap["a"], gap["b"]}) == 2
        return (-int(both), -int('"' in t or "“" in t))
    seen, out = set(), []
    for ch, i, t in sorted(gap["items"], key=score):
        if (ch, i) not in seen:
            seen.add((ch, i))
            out.append((ch, i, t[:cfg.snippet_chars]))
        if len(out) >= cfg.snippets:
            break
    return sorted(out)


def honorific_cues(names, text):
    """Kính ngữ đi kèm tên trong cả văn bản: {'Himari': {'san': 3}} (bằng chứng mạnh về quan hệ)."""
    out = {}
    for n in names:
        c = Counter(m.group(1).lower() for m in re.finditer(rf"(?<![A-Za-z0-9]){re.escape(n)}-({'|'.join(HONORIFIC)})\b", text, re.I))
        if c:
            out[n] = dict(c)
    return out


# ------------------------------------------------------------------ mẫu từ rule đã duyệt
def confirmed(rules):
    return [r for r in rules if r.get("confirmed", "").upper() == "Y"]


def analog_patterns(rules, teacher="Sensei", min_support=2):
    """Mẫu hay gặp nhất của (self, address, refer) ở rule đã duyệt state '*' (hoặc trống), mode speech:
      'to_teacher'  : người khác -> Sensei;   'from_teacher': Sensei -> người khác.
    Chỉ trả về mẫu có >= min_support rule ủng hộ. Dạng: {'to_teacher': (self, address, refer, n) | None, 'from_teacher': ...}"""
    cnt = {"to_teacher": Counter(), "from_teacher": Counter()}
    for r in confirmed(rules):
        if (r.get("state") or "*") != "*" or (r.get("mode") or "speech") != "speech":
            continue
        key = (r.get("self", ""), r.get("address", ""), r.get("refer", ""))
        if r.get("listener") == teacher and r.get("speaker") != teacher:
            cnt["to_teacher"][key] += 1
        elif r.get("speaker") == teacher and r.get("listener") != teacher:
            cnt["from_teacher"][key] += 1
    out = {}
    for k, c in cnt.items():
        top = c.most_common(1)
        out[k] = (*top[0][0], top[0][1]) if top and top[0][1] >= min_support else None
    return out


def vocabulary(roster, rules, extra=()):
    """Từ vựng đại từ cho phép: bộ thông dụng + mọi đại từ đã dùng trong rule đã duyệt + tên / display_vi nhân vật."""
    v = set(BASE_VOCAB) | set(extra) | roster.vocab_names()
    for r in confirmed(rules):
        for col in ("self", "address", "refer"):
            v.update(x for x in SEP.split(r.get(col, "")) if x)
    return {x.lower() for x in v}


# ------------------------------------------------------------------ prompt
def build_prompt(roster, rules, gaps_blocks, patterns, states, vocab, style_guide="", teacher="Sensei"):
    chars = "\n".join(f"- {n} (gender={r.get('gender') or '?'}, display_vi={r.get('display_vi') or n}): {r.get('description', '')[:200]}"
                      for n, r in roster.rows.items())
    ref = "\n".join(f"- {r['speaker']} -> {r.get('listener') or '(trống)'} [{r.get('mode') or 'speech'}, state={r.get('state') or '*'}]: "
                    f"self='{r.get('self', '')}', address='{r.get('address', '')}', refer='{r.get('refer', '')}'"
                    + (f"  ({r['note']})" if r.get("note") else "") for r in confirmed(rules))
    pat = []
    for k, label in (("to_teacher", f"nhân vật khác -> {teacher}"), ("from_teacher", f"{teacher} -> nhân vật khác")):
        p = patterns.get(k)
        pat.append(f"- {label}: " + (f"self='{p[0]}', address='{p[1]}', refer='{p[2]}' ({p[3]} rule đã duyệt)" if p else "(chưa đủ rule để rút mẫu)"))
    return (
        f"[PROMPT {PROMPT_VERSION}] Bạn là chuyên gia biên tập xưng hô cho tiểu thuyết Blue Archive dịch sang tiếng Việt.\n"
        f"Dưới đây là các cặp nhân vật CHƯA có rule xưng hô, kèm đoạn trích BẢN GỐC TIẾNG ANH. Hãy đề xuất cách xưng hô tiếng Việt.\n"
        f"Tiếng Anh KHÔNG cho biết đại từ tiếng Việt: hãy suy ra quan hệ (tuổi, vị thế, thân hay thù, kính ngữ -san/-chan/-sama/senpai) "
        f"từ bối cảnh, rồi chọn theo đúng quy ước của các rule đã duyệt bên dưới.\n\n"
        f"### Nhân vật\n{chars}\n\n### Rule đã duyệt (quy ước phải giữ)\n{ref}\n\n### Mẫu hay gặp ở rule đã duyệt\n" + "\n".join(pat) + "\n\n"
        + (f"### Style guide của bộ truyện\n{style_guide}\n\n" if style_guide else "")
        + "### Các cặp cần đề xuất\n" + "\n\n".join(gaps_blocks) + "\n\n"
        f"### Quy tắc bắt buộc\n"
        f"1. Chỉ xuất dòng cho các CHIỀU ghi ở 'Cần rule' của từng cặp (speaker -> listener đúng y hệt). mode luôn là 'speech'.\n"
        f"2. Mỗi chiều xuất MỘT dòng state='*'. Chỉ thêm dòng state riêng khi đoạn trích CHO THẤY đại từ thật sự đổi theo trạng thái; "
        f"state phải thuộc: {', '.join(states)}. Không có bằng chứng thì KHÔNG thêm dòng state. Mỗi dòng state phải KHÁC dòng '*' và giải thích điều kiện kích hoạt trong `note`.\n"
        f"3. self_pronoun: cách speaker tự xưng; address_pronoun: cách speaker gọi TRỰC TIẾP listener; refer_pronoun thường để rỗng. Nhiều biến thể thì ngăn cách ' / '.\n"
        f"4. CHỈ dùng đại từ trong danh sách: {', '.join(sorted(vocab))}.\n"
        f"5. Mẫu 'hay gặp' ở trên chỉ dành cho HỌC SINH <-> {teacher}. Người lớn, đối địch hoặc quan hệ lạ thì phải có bằng chứng khác trong đoạn trích. "
        f"'ngươi' / 'ta' chỉ dùng khi bối cảnh thù địch hoặc cổ trang RÕ RÀNG hoặc rule đã duyệt cho cặp tương tự dùng; mặc định chọn xưng hô lịch sự, trung tính.\n"
        f"6. `evidence`: trích NGUYÊN VĂN ngắn (<= 100 ký tự) từ đoạn trích, hoặc ghi 'rule: <speaker> -> <listener>' khi dựa vào rule mẫu. "
        f"`basis`: một trong honorific | context | analog | style_guide | guess.\n"
        f"7. `confidence`: high chỉ khi có bằng chứng rõ ràng (kính ngữ, xưng hô trong lời thoại, hoặc rule mẫu cùng loại quan hệ); medium khi suy luận hợp lý; "
        f"low khi chỉ đoán. Đừng bịa: thà ghi low."
    )


def gap_block(roster, gap, snippets, cues):
    need = "; ".join(f"{s} -> {l}" for s, l in gap["missing"])
    lines = [f"=== {gap['a']} <-> {gap['b']} | cùng cửa sổ {gap['windows']} lần | Cần rule: {need} ==="]
    c = {k: v for k, v in cues.items() if k in (gap["a"], gap["b"])}
    if c:
        lines.append(f"Kính ngữ gặp trong văn bản: {json.dumps(c, ensure_ascii=False)}")
    lines += [f"  [{ch}:{i}] {t}" for ch, i, t in snippets]
    return "\n".join(lines)


# ------------------------------------------------------------------ gọi Gemini (có cache) và kiểm tra kết quả
def call_gemini(prompt, model, cache_dir, use_cache=True, retries=3):
    """Một request cho cả lô. Trả về (dict JSON, từ_cache). pydantic / google-genai chỉ cần khi thật sự gọi API."""
    os.makedirs(cache_dir, exist_ok=True)
    path = os.path.join(cache_dir, f"rules_en_{hashlib.sha256(f'{PROMPT_VERSION}|{model}|{prompt}'.encode('utf-8')).hexdigest()[:16]}.json")
    if use_cache and os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f), True
    from typing import Literal

    from pydantic import BaseModel

    class Item(BaseModel):
        speaker: str
        listener: str
        mode: str = "speech"
        state: str = "*"
        self_pronoun: str = ""
        address_pronoun: str = ""
        refer_pronoun: str = ""
        confidence: Literal["high", "medium", "low"] = "low"
        basis: str = "guess"
        evidence: str = ""
        note: str = ""

    class Out(BaseModel):
        items: list[Item]

    from auto_label import load_gemini                                   # của Stage 1
    client, types = load_gemini()
    for attempt in range(1, retries + 1):
        try:
            resp = client.models.generate_content(model=model, contents=prompt, config=types.GenerateContentConfig(
                temperature=0, response_mime_type="application/json", response_schema=Out))
            raw = json.loads(resp.text)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(raw, f, ensure_ascii=False, indent=2)
            return raw, False
        except Exception as e:                                           # noqa: BLE001
            if attempt >= retries:
                raise SystemExit(f"Lỗi gọi Gemini ({type(e).__name__}): {e}")
            time.sleep(2 ** attempt)


def _norm(s):
    return re.sub(r"\s+", " ", (s or "").replace("“", '"').replace("”", '"').replace("’", "'")).strip().lower()


def validate(items, roster, rules, gaps, states, vocab, snippets_text, cues_text=""):
    """Kiểm tra từng dòng API trả về. Trả về (ok, review): ok là dòng CSV (dict RULE_FIELDS); review là (dòng, lý do)."""
    need = {(s, l) for g in gaps for s, l in g["missing"]}
    have = {(r.get("speaker"), r.get("listener"), r.get("mode") or "speech", r.get("state") or "*") for r in rules}
    hay = _norm(snippets_text + "\n" + cues_text)
    parsed, review, seen = [], [], set()
    for it in items:
        spk, lst = roster.canon(it.get("speaker")), roster.canon(it.get("listener"))
        mode, state = (it.get("mode") or "speech").strip(), (it.get("state") or "*").strip()
        row = dict.fromkeys(RULE_FIELDS, "")
        row.update(speaker=spk or it.get("speaker", ""), listener=lst or it.get("listener", ""), mode=mode, state=state,
                   self=(it.get("self_pronoun") or "").strip(), address=(it.get("address_pronoun") or "").strip(), refer=(it.get("refer_pronoun") or "").strip())
        conf, basis, ev = (it.get("confidence") or "low").lower(), it.get("basis") or "guess", (it.get("evidence") or "").strip()
        verified = bool(ev) and (_norm(ev) in hay or _norm(ev).startswith("rule:"))
        if conf == "high" and not verified:
            conf = "low"
            ev += "  [bằng chứng KHÔNG khớp văn bản]"
        row["note"] = f"[API từ EN, {conf}, {basis}] {it.get('note', '')}".strip() + (f" | bằng chứng: {ev}" if ev else "")
        reason = None
        if not spk or not lst:
            reason = "nhân vật không có trong characters.csv"
        elif spk == lst:
            reason = "speaker trùng listener"
        elif (spk, lst) not in need:
            reason = "không nằm trong các chiều được yêu cầu"
        elif mode != "speech":
            reason = f"mode {mode!r} không hợp lệ (chỉ speech)"
        elif state != "*" and state not in states:
            reason = f"state {state!r} không thuộc danh sách hợp lệ"
        elif (spk, lst, mode, state) in have:
            reason = "đã có rule cùng khoá"
        elif (spk, lst, mode, state) in seen:
            reason = "trùng dòng khác trong kết quả API"
        else:
            bad = [x for col in ("self", "address", "refer") for x in SEP.split(row[col]) if x and x.lower() not in vocab]
            if bad:
                reason = f"đại từ ngoài từ vựng cho phép: {bad}"
        if reason:
            review.append((row, reason))
            continue
        seen.add((spk, lst, mode, state))
        parsed.append((row, conf))
    ok = []
    star = {(r["speaker"], r["listener"]): r for r, _ in parsed if r["state"] == "*"}
    for r in rules:
        if (r.get("state") or "*") == "*":
            star.setdefault((r.get("speaker"), r.get("listener")), r)
    for row, conf in parsed:
        base = star.get((row["speaker"], row["listener"]))
        if row["state"] != "*":
            if base is None:
                review.append((row, "dòng state không có dòng '*' của cùng chiều"))
                continue
            if all((row[c] or "") == (base.get(c) or "") for c in ("self", "address", "refer")):
                review.append((row, "dòng state trùng dòng '*' (thừa)"))
                continue
        if conf == "low":
            review.append((row, "độ tin cậy thấp: cần quyết định tay"))
            continue
        ok.append(row)
    return ok, review


def offline_rows(gaps, patterns, teacher="Sensei", students=None):
    """0đ: chỉ các cặp có Sensei, theo mẫu đã duyệt. Mẫu này là mẫu HỌC SINH <-> Sensei: sai với người lớn / đối địch (Black Suit, Madame...),
    nên nếu truyền `students` (tập tên) thì chỉ áp dụng cho các nhân vật đó; không truyền thì áp dụng cho mọi người và ghi cảnh báo vào note.
    Trả về (rows, chưa_xử_lý [(speaker, listener)])."""
    rows, left = [], []
    for g in gaps:
        for spk, lst in g["missing"]:
            other = lst if spk == teacher else spk
            p = patterns.get("from_teacher" if spk == teacher else "to_teacher") if teacher in (spk, lst) else None
            if p is None or (students is not None and other not in students):
                left.append((spk, lst))
                continue
            row = dict.fromkeys(RULE_FIELDS, "")
            row.update(speaker=spk, listener=lst, mode="speech", state="*", self=p[0], address=p[1], refer=p[2],
                       note=f"[gợi ý offline, medium, analog] sao theo mẫu {p[3]} rule đã duyệt {'Sensei' if spk == teacher else '... -> Sensei'}; "
                            f"chỉ đúng nếu {other} là học sinh, người lớn / đối địch thì sửa")
            rows.append(row)
    return rows, left


# ------------------------------------------------------------------ ghi file
def append_rows(path, fields, rows, backup=True):
    """Nối dòng vào CSV theo ĐÚNG header của file đang có (cột thiếu bỏ qua, cột lạ để trống); sao lưu .bak trước khi sửa."""
    exists = os.path.exists(path) and os.path.getsize(path) > 0
    cols, need_nl = list(fields), False
    if exists:
        with open(path, encoding="utf-8-sig", newline="") as f:
            header = next(csv.reader(f), None)
        if header:
            cols = header
        if backup:
            shutil.copyfile(path, seed_layout.backup(path))
        with open(path, "rb") as f:
            f.seek(-1, os.SEEK_END)
            need_nl = f.read(1) != b"\n"
    with open(path, "a", encoding="utf-8-sig", newline="") as f:
        if need_nl:
            f.write("\n")
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        if not exists:
            w.writeheader()
        for r in rows:
            w.writerow({c: r.get(c, "") for c in cols})


def render_preview(ok, review, left, gaps, tag):
    L = [f"# Đề xuất rule xưng hô từ bản gốc EN: {tag}", "", f"{len(gaps)} cặp thiếu rule; {len(ok)} dòng đề xuất, {len(review)} dòng cần xem, {len(left)} chiều chưa xử lý.", "",
         "`confirmed` để trống: gõ Y sau khi duyệt thì rule mới có hiệu lực. Dòng state chỉ là lựa chọn thêm cho model, đừng giữ nếu không chắc. "
         "Mốc thời gian (start/end) để trống: điền nếu trạng thái chỉ đúng trong một đoạn truyện.", "",
         "## Đề xuất", "", "| speaker → listener | state | self | address | refer | ghi chú |", "|---|---|---|---|---|---|"]
    L += [f"| {r['speaker']} → {r['listener']} | {r['state']} | {r['self']} | {r['address']} | {r['refer']} | {r['note'][:160].replace('|', '/')} |" for r in ok]
    L += ["", "## Cần xem (không vào pronoun_rules.csv)", "", "| speaker → listener | state | self | address | lý do |", "|---|---|---|---|---|"]
    L += [f"| {r['speaker']} → {r['listener']} | {r['state']} | {r['self']} | {r['address']} | {why} |" for r, why in review]
    if left:
        L += ["", "## Chưa xử lý (ở chế độ offline chỉ xử lý được các cặp có Sensei)", ""] + [f"- {s} → {l}" for s, l in left]
    return "\n".join(L) + "\n"


def main(argv=None):
    from s3_export_pending import parse_chapter_spec
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--en", required=True, help="file EN (có dòng 'Chapter N: ...')")
    ap.add_argument("--chapters", required=True, help="vd 101 hoặc 91-100")
    ap.add_argument("--seed-dir", required=True, help="thư mục chứa characters.csv và pronoun_rules.csv")
    ap.add_argument("--style-guide", help="file văn bản style guide đưa vào prompt")
    ap.add_argument("--teacher", default=SuggestConfig.teacher)
    ap.add_argument("--model", default="gemini-3.1-flash-lite")
    ap.add_argument("--offline", action="store_true", help="không gọi API: chỉ gợi ý theo mẫu cho các cặp có Sensei")
    ap.add_argument("--students", help="(offline) tên các học sinh, cách nhau bằng dấu phẩy: chỉ áp mẫu cho họ, vd Himari,Juri")
    ap.add_argument("--apply", action="store_true", help="nối vào pronoun_rules.csv (confirmed trống) và pronoun_rules_review.csv")
    ap.add_argument("--no-cache", action="store_true")
    ap.add_argument("--out", default="out/rules")
    ap.add_argument("--cache-dir")
    ap.add_argument("--min-windows", type=int, default=SuggestConfig.min_windows)
    ap.add_argument("--min-mentions", type=int, default=SuggestConfig.min_mentions)
    args = ap.parse_args(argv)
    cfg = SuggestConfig(teacher=args.teacher, min_windows=args.min_windows, min_mentions=args.min_mentions)
    try:
        wanted = set(parse_chapter_spec(args.chapters))
    except ValueError as e:
        ap.error(str(e))

    rules_path, review_path = os.path.join(args.seed_dir, "pronoun_rules.csv"), seed_layout.proposal(args.seed_dir, "pronoun_rules_review.csv")
    roster, rules = Roster(read_rows(os.path.join(args.seed_dir, "characters.csv"))), read_rows(rules_path)
    pending = seed_layout.proposal(args.seed_dir, "pronoun_rules.csv")
    if pending != rules_path and os.path.isfile(pending):
        rules.extend(read_rows(pending))
    rules_path = pending
    chapters_paras = load_en(args.en, wanted)
    gaps = find_gaps(roster, rules, chapters_paras, cfg)
    patterns = analog_patterns(rules, cfg.teacher, cfg.min_support)
    print(f"{len(gaps)} cặp thiếu rule ({sum(len(g['missing']) for g in gaps)} chiều).")
    tag = f"{min(chapters_paras)}-{max(chapters_paras)}"
    ok, review, left = [], [], []
    if gaps and args.offline:
        students = {x.strip() for x in args.students.split(",") if x.strip()} if args.students else None
        ok, left = offline_rows(gaps, patterns, cfg.teacher, students)
    elif gaps:
        ok, review = run_api(roster, rules, gaps, chapters_paras, patterns, cfg, args)
    os.makedirs(args.out, exist_ok=True)
    preview = os.path.join(args.out, f"rules_suggest_{tag}.md")
    with open(preview, "w", encoding="utf-8") as f:
        f.write(render_preview(ok, review, left, gaps, tag))
    print(f"đã ghi {preview}: {len(ok)} đề xuất, {len(review)} cần xem, {len(left)} chưa xử lý.")
    if args.apply:
        if ok:
            append_rows(rules_path, RULE_FIELDS, ok)
        if review:
            append_rows(review_path, REVIEW_FIELDS, [dict(r, reason=why) for r, why in review])
        print(f"ĐÃ GHI: {len(ok)} dòng vào {rules_path} (confirmed trống), {len(review)} dòng vào {review_path}. Duyệt rồi gõ Y vào cột confirmed.")
    else:
        print("[XEM TRƯỚC] chưa sửa CSV. Thêm --apply để nối.")
    return 0


def valid_states():
    from steps.step1_read_excel import STATES                            # của Stage 1
    return list(STATES)


def run_api(roster, rules, gaps, chapters_paras, patterns, cfg, args):
    all_text = "\n".join(p for ps in chapters_paras.values() for p in ps)
    cues = honorific_cues(roster.rows, all_text)
    blocks, snippet_text = [], ""
    for g in gaps:
        sn = pick_snippets(roster, g, cfg)
        blocks.append(gap_block(roster, g, sn, cues))
        snippet_text += "\n".join(t for _, _, t in sn) + "\n"
    style = ""
    if args.style_guide:
        with open(args.style_guide, encoding="utf-8") as f:
            style = f.read().strip()
    states, vocab = valid_states(), vocabulary(roster, rules)
    prompt = build_prompt(roster, rules, blocks, patterns, states, vocab, style, cfg.teacher)
    raw, cached = call_gemini(prompt, args.model, args.cache_dir or os.path.join(args.out, "cache"), not args.no_cache)
    print("(dùng cache)" if cached else "(đã gọi Gemini)")
    return validate(raw.get("items", []), roster, rules, gaps, states, vocab, snippet_text, json.dumps(cues, ensure_ascii=False))


if __name__ == "__main__":
    sys.exit(main())
