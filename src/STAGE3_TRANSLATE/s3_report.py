"""s3_report.py - BÁO CÁO ĐỘ PHỦ trước khi dịch chương mới (mục G của fix list). Chỉ ĐỌC DB, chỉ CẢNH BÁO, không chặn gì.

Trả lời các câu hỏi: trước khi dịch các chương này, DB còn thiếu gì?
  1. Nhân vật / thuật ngữ MỚI: tên riêng và cụm viết hoa xuất hiện nhiều trong nguồn mà chưa có trong Characters / Glossary
     (ví dụ chương 91: 'Anubis' 18 lần, không có trong DB).
  2. Nhân vật CÓ trong DB nhưng chưa có rule xưng hô nào (làm người nói / người nghe) trong khoảng chương đang xét.
  3. CẶP nhân vật hay xuất hiện cùng một chunk mà chưa có rule nào giữa hai người (kể cả cặp có người mới).
  4. Thuật ngữ glossary xuất hiện trong nguồn (đếm số lần), để biết model đang được nhắc những gì.
  5. Nguồn BẨN: chữ thừa đầu đoạn ('Text "..."'), ghi chú của người dịch ở cuối chương ('P/s', giải nghĩa kanji), ký tự vô hình,
     đoạn quá dài (nghi dán thiếu dòng trống), chữ Hán trong nguồn.

Kết quả: bản tóm tắt in ra màn hình + file report_<chương>.md + các file CSV (UTF-8 có BOM, mở thẳng bằng Excel) trong --out.
Các danh sách ứng viên (tên, cặp xưng hô) chỉ là GỢI Ý để đưa vào công cụ API ở Stage 1 / sửa tay, không phải dữ liệu chuẩn.
Giới hạn: không phân biệt được hai 'người' cùng tên (vd 'Sensei' của thế giới khác, hay 'the man'); không đoán được người nói từng câu.

  python s3_report.py --chapter 92-100 --out out/report
"""
import argparse
import csv
import json
import os
import re
from collections import Counter, defaultdict
from dataclasses import dataclass

import s3_common as C

import step7_chunking as S7
import step9_context as S9
from step5_pronoun_rules import pos

STOP = frozenset("""
A An The This That These Those His Her Their Its Our My Your I I'm I'll I've I'd We You He She It They Him Them Us
And But Or So Then Now Well Yes No Yeah Oh Ah Uh Um Hey Hmm Huh Okay OK Please Sorry Thanks Thank
If When While As At In On Of To For From With Without By After Before Since Until Because Though Although However Meanwhile Suddenly Finally Still Even Just Only Also
What Who Why How Where Which Whose Whom Can Could Will Would Should Shall May Might Must Do Does Did Is Are Was Were Be Been Am Has Have Had
Mr Mrs Ms Miss Dr Chapter Part Text Note Narration Sensei
Haha Hehe Hihi Huh Ugh Argh Wow Whoa Aah Ahh Uwaa Every Other Another Some Any All Each Both Many Much One Two Three
Monday Tuesday Wednesday Thursday Friday Saturday Sunday January February March April June July August September October November December
""".split())

SPEECH_VERBS = frozenset("""said asked replied muttered whispered shouted yelled cried answered spoke smiled nodded looked sighed frowned laughed
stared turned raised lowered gripped glanced walked stood sat felt thought knew opened closed grinned blinked paused continued added""".split())

_CAP = r"[A-Z][A-Za-z0-9'’\-]*"
_LINK = r"(?:[ \t]+(?:of|the|de|no|van|von|la|le|du)){0,2}"              # 'Tamamo no Mae', 'Tea Party of the Year'
# không bắt đầu giữa một từ ('Hasis' trong 'Atra-Hasis'), cũng không ngay sau 'chữ + nháy' ('I'M', "Arona's" -> 'S'); nháy MỞ ('Atra-Hasis') thì được
_PHRASE = re.compile(rf"(?<![A-Za-z0-9])(?<![A-Za-z0-9]['’])(?<!-){_CAP}(?:{_LINK}[ \t]+{_CAP}){{0,3}}")
_SENT_END = re.compile(r"(?<=[.!?…])[\"”’')\]]*\s+")
_FEMALE, _MALE = re.compile(r"\b(she|her|hers|herself)\b", re.I), re.compile(r"\b(he|him|his|himself)\b", re.I)
_CJK = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\uf900-\ufaff]")
_ODD = re.compile(r"[\u200b-\u200f\u2060\ufeff\u202f]")
_STRAY_PREFIX = re.compile(r"^(?:Text|Note|Narration)\s*[:\-]?\s+(?=[\"“‘'])")
_NOTE_START = re.compile(r"^(?:P/?S|T/?N|A/?N|TL\s*note|Translator'?s?\s*note|Author'?s?\s*note|Note)\b\s*[:\-]?", re.I)
_KANJI_GLOSS = re.compile(r"^[\u3040-\u30ff\u3400-\u9fff]+\s*\([^)]*\)\s*:")


@dataclass(frozen=True)
class ReportConfig:
    min_count: int = 2            # ứng viên (tên / thuật ngữ mới) phải xuất hiện từ ngần này lần
    min_mentions: int = 3         # nhân vật có trong DB phải được nhắc từ ngần này lần mới xét rule / cặp
    min_pair_chunks: int = 2      # cặp phải đứng chung chunk từ ngần này lần mới báo thiếu rule
    long_paragraph: int = 1500    # đoạn dài hơn ngần này ký tự bị cảnh báo
    max_candidates: int = 60


# ------------------------------------------------------------------ tiện ích văn bản
def sentences(text):
    return [s for s in _SENT_END.split(text) if s.strip()]


def _is_initial(text, start):
    """Từ bắt đầu một câu? Đúng khi: đầu đoạn; ngay sau dấu ngoặc kép / nháy MỞ (lời thoại, suy nghĩ); hoặc sau dấu .!?… (kể cả
    khi có ngoặc đóng ở giữa: 'Xong.” Anubis...'). Nháy thẳng \" ' là mở nếu đứng sau khoảng trắng hoặc đầu đoạn, ngược lại là đóng."""
    raw = text[:start].rstrip(" \t")
    if not raw:
        return True
    last = raw[-1]
    if last in "“‘«「":
        return True
    if last in "\"'" and (len(raw) == 1 or raw[-2].isspace() or raw[-2] in "([—-"):
        return True
    before = raw.rstrip("\"”’'»」)]")
    return (not before) or before[-1] in ".!?…"


def _next_word(text, end):
    m = re.match(r"['’]s\b|\s+([A-Za-z]+)", text[end:])
    if not m:
        return ""
    return "'s" if m.group(0).lower() in ("'s", "’s") else m.group(1).lower()


_HONORIFIC = re.compile(r"-(?:san|chan|kun|sama|senpai|sensei|dono|tan)$", re.I)
_CONTRACTION = re.compile(r"['’](?:s|re|ll|ve|d|m|t)$", re.I)


def _clean_token(tok):
    """Bỏ sở hữu / rút gọn ('Arona's', "They're") và kính ngữ ('Himari-san' -> 'Himari') để so với tên đã biết."""
    tok = _CONTRACTION.sub("", tok)
    tok = _HONORIFIC.sub("", tok)
    return tok.strip("-'’")


def _ignorable(tok):
    return (not tok or re.search(r"(.)\1{3,}", tok, re.I) is not None or (tok.isupper() and len(tok) >= 5) or any(ch.isdigit() for ch in tok))


def _known_tokens(w):
    """Từ (chữ thường) thuộc tên nhân vật hoặc thuật ngữ glossary đã có: ứng viên chỉ gồm các từ này thì không phải mới."""
    toks = set()
    for c in w["chars"].values():
        for name in S9.parse_names(c["name"]):
            toks.update(t.lower() for t in re.findall(r"[A-Za-z][A-Za-z'’\-]*", name))
    for g in w["glossary"]:
        toks.update(t.lower() for t in re.findall(r"[A-Za-z][A-Za-z'’\-]*", g["src"]))
    return toks


# ------------------------------------------------------------------ 1. ứng viên mới
def find_candidates(w, paras, cfg=ReportConfig()):
    """Tên riêng / cụm viết hoa chưa có trong DB. paras: danh sách đoạn (dict có 'chapter', 'para', 'source').
    Từ đơn chỉ tính khi xuất hiện GIỮA câu ít nhất một lần (tránh 'Suddenly', 'Meanwhile' đầu câu); cụm nhiều từ tính mọi lần.
    Trả về danh sách dict sắp theo số lần giảm dần."""
    known = _known_tokens(w)
    stat = {}
    for p in paras:
        text = p["source"]
        seen_here = set()
        sents = sentences(text)
        for m in _PHRASE.finditer(text):
            toks = [_clean_token(t) for t in m.group(0).split()]
            initial = _is_initial(text, m.start())
            while toks and initial and toks[0] in STOP:          # 'The Tea Party' đầu câu -> 'Tea Party'
                toks = toks[1:]
                initial = False if len(toks) > 0 else initial
            toks = [t for t in toks if not _ignorable(t)]
            toks = [t for t in toks if t.lower() not in known and t not in STOP]
            if not toks:
                continue
            key = " ".join(toks)
            s = stat.setdefault(key.lower(), dict(name=key, count=0, mid=0, paras=set(), first=(p["chapter"], p["para"]),
                                                  person_hits=0, sample="", sents=[]))
            s["count"] += 1
            s["mid"] += 0 if (initial and len(toks) == 1) else 1
            s["paras"].add((p["chapter"], p["para"]))
            if _next_word(text, m.end()) in SPEECH_VERBS or _next_word(text, m.end()) == "'s":
                s["person_hits"] += 1
            if not s["sample"]:
                s["sample"] = next((x for x in sents if key in x), text)[:140]
            if key not in seen_here:                                     # mỗi (ứng viên, đoạn) chỉ lấy câu một lần
                seen_here.add(key)
                for i, x in enumerate(sents):
                    if key in x:
                        s["sents"].append(x)
                        if i + 1 < len(sents) and re.match(r"(?:She|He|Her|His)\b", sents[i + 1]):
                            s["sents"].append(sents[i + 1])             # 'Anubis nodded. She gripped...': đại từ ở câu kế
    out = []
    for s in stat.values():
        single = " " not in s["name"]
        if s["count"] < cfg.min_count or (single and s["mid"] < 1):
            continue
        fem = sum(len(_FEMALE.findall(x)) for x in s["sents"])
        mal = sum(len(_MALE.findall(x)) for x in s["sents"])
        hint = "nữ" if fem >= 2 and fem > 2 * mal else "nam" if mal >= 2 and mal > 2 * fem else "?"
        out.append(dict(name=s["name"], count=s["count"], paras=len(s["paras"]), first=f"{s['first'][0]}:{s['first'][1]}",
                        guess="nhân vật?" if (single and s["person_hits"] >= 1) else ("cụm/thuật ngữ?" if not single else "chưa rõ"),
                        gender_hint=hint if single and s["person_hits"] >= 1 else "", person_hits=s["person_hits"], sample=s["sample"]))
    out.sort(key=lambda r: (-r["count"], r["name"]))
    return out[:cfg.max_candidates]


def mark_surnames(w, paras, candidates):
    """Tên viết theo thứ tự Nhật 'Takanashi Hoshino': nếu ứng viên đơn đứng ngay trước (hoặc sau) tên một nhân vật ĐÃ CÓ trong DB
    ở ít nhất nửa số lần xuất hiện thì đó là họ của nhân vật ấy, không phải nhân vật mới: đổi 'guess' và bỏ gợi ý giới tính."""
    names = sorted({n for c in w["chars"].values() if c["kind"] == "person" for n in S9.parse_names(c["name"]) if len(n) >= 3},
                   key=len, reverse=True)
    if not names:
        return candidates
    alt = "|".join(re.escape(n) for n in names)
    text = "\n".join(p["source"] for p in paras)
    for cd in candidates:
        if " " in cd["name"]:
            continue
        x = re.escape(cd["name"])
        hits = Counter(m.group(1) or m.group(2) for m in re.finditer(rf"\b{x}\s+({alt})\b|\b({alt})\s+{x}\b", text))
        if hits and sum(hits.values()) >= max(1, cd["count"] // 2):
            cd.update(guess=f"họ của {hits.most_common(1)[0][0]}", gender_hint="")
    return candidates


# ------------------------------------------------------------------ 2-3. nhân vật có trong DB, rule, cặp
def _active_rules(w, lo, hi):
    """[(speaker_id, listener_id)] của các rule đã duyệt còn hiệu lực ở bất kỳ điểm nào trong [lo, hi] (vị trí = pos(chương, đoạn))."""
    out = []
    for (spk, _mode), lst in w["rules"].items():
        for r in lst:
            if r["start"] <= hi and (r["end"] is None or r["end"] > lo):
                out.append((spk, r["listener"]))
    return out


def character_table(w, paras, lo, hi, cfg=ReportConfig()):
    rules = _active_rules(w, lo, hi)
    as_spk, as_lst = Counter(s for s, _ in rules), Counter(l for _, l in rules if l is not None)
    text = "\n".join(p["source"] for p in paras)
    rows = []
    for c in w["chars"].values():
        if c["kind"] != "person":
            continue
        n = len(S9.word_rx(c["name"], 0).findall(text))
        if n == 0:
            continue
        rows.append(dict(name=c["name"], id=c["id"], mentions=n, rules_as_speaker=as_spk[c["id"]], rules_as_listener=as_lst[c["id"]],
                         gender=c["gender"] or "", note="" if as_spk[c["id"]] else ("THIẾU rule" if n >= cfg.min_mentions else "")))
    rows.sort(key=lambda r: -r["mentions"])
    return rows


def pair_gaps(w, chapters_paras, candidates, lo, hi, cfg=ReportConfig()):
    """Cặp (a, b) đứng chung chunk >= min_pair_chunks lần mà chưa có rule cụ thể nào giữa hai người (cả hai chiều).
    Người xét: nhân vật trong DB được nhắc >= min_mentions lần, và ứng viên 'nhân vật?' (chưa có trong DB nên luôn thiếu rule)."""
    known = {c["id"]: c for c in w["chars"].values() if c["kind"] == "person"}
    all_text = "\n".join(p["source"] for ps in chapters_paras.values() for p in ps)
    actors = {}                                                          # tên -> (regex, id hoặc None)
    for c in known.values():
        rx = S9.word_rx(c["name"], 0)
        if len(rx.findall(all_text)) >= cfg.min_mentions:
            actors[c["name"]] = (rx, c["id"])
    for cd in candidates:
        if cd["guess"] == "nhân vật?" and " " not in cd["name"]:
            actors[cd["name"]] = (S9.word_rx(cd["name"], 0), None)
    pairs = Counter()
    for ps in chapters_paras.values():
        for chunk in S7.chunk_paras(ps, S7.MAX_PARAS, S7.MAX_CHARS):
            text = "\n".join(p["source"] for p in chunk)
            here = sorted(n for n, (rx, _) in actors.items() if rx.search(text))
            for i, a in enumerate(here):
                for b in here[i + 1:]:
                    pairs[(a, b)] += 1
    rules = set(_active_rules(w, lo, hi))
    out = []
    for (a, b), n in pairs.most_common():
        if n < cfg.min_pair_chunks:
            continue
        ia, ib = actors[a][1], actors[b][1]
        ab = ia is not None and ib is not None and (ia, ib) in rules
        ba = ia is not None and ib is not None and (ib, ia) in rules
        if ab or ba:
            continue
        out.append(dict(a=a, b=b, chunks=n, a_in_db=ia is not None, b_in_db=ib is not None,
                        why="có người chưa có trong DB" if (ia is None or ib is None) else "chưa có rule giữa hai người"))
    return out


# ------------------------------------------------------------------ 4. glossary
def glossary_hits(w, paras):
    text = "\n".join(p["source"] for p in paras)
    rows = []
    for g in w["glossary"]:
        n = sum(len(rx.findall(text)) for rx in g["rx"])
        if n:
            rows.append(dict(src=g["src"], tgt=g["tgt"], keep=g["keep"], count=n))
    rows.sort(key=lambda r: (-r["count"], r["src"]))
    return rows


# ------------------------------------------------------------------ 5. nguồn bẩn
TAIL_WINDOW = 12                                                          # chỉ tìm khối ghi chú trong ngần này đoạn cuối chương


def _trailing_notes(chapter, items):
    """items: [(số đoạn, là_ghi_chú)] của một chương. Khối ghi chú cuối chương bắt đầu ở đoạn ghi chú ĐẦU TIÊN trong TAIL_WINDOW đoạn cuối
    và kéo tới hết chương, nếu ghi chú chiếm hơn một nửa khối đó (các dòng giải nghĩa nằm xen giữa các dòng ghi chú cũng được tính vào khối)."""
    tail = items[-TAIL_WINDOW:]
    first = next((i for i, (_, is_note) in enumerate(tail) if is_note), None)
    if first is None:
        return []
    block = tail[first:]
    if sum(1 for _, n in block if n) * 2 <= len(block):
        return []
    return [(chapter, block[0][0], "trailing_notes",
             f"đoạn {block[0][0]}-{block[-1][0]} ({len(block)} đoạn) có vẻ là ghi chú cuối chương: nên kiểm tra và loại")]


def note_paragraphs(paras):
    """{(chương, đoạn)} của các đoạn không phải truyện: dòng ghi chú / giải nghĩa kanji và cả khối ghi chú cuối chương.
    Dùng để loại khỏi phân tích tên, cặp, glossary (và khỏi phép so sánh với bản dịch người)."""
    notes, by_ch = set(), defaultdict(list)
    for p in paras:
        t = p["source"]
        is_note = bool(_NOTE_START.match(t) or _KANJI_GLOSS.match(t))
        if is_note:
            notes.add((p["chapter"], p["para"]))
        by_ch[p["chapter"]].append((p["para"], is_note))
    for ch, items in by_ch.items():
        for _, first, code, _ in _trailing_notes(ch, items):
            notes.update((ch, n) for n, _ in items if n >= first)
    return notes


def source_warnings(paras, cfg=ReportConfig()):
    """[(chương, đoạn, mã, mô tả)]. Thêm mã 'trailing_notes' cho các đoạn ghi chú liên tiếp ở CUỐI chương (nên loại khỏi bản dịch)."""
    out, by_ch = [], defaultdict(list)
    for p in paras:
        t = p["source"]
        codes = []
        if _STRAY_PREFIX.match(t):
            codes.append(("stray_prefix", f"chữ thừa đầu đoạn: {t[:12]!r}"))
        if _NOTE_START.match(t):
            codes.append(("translator_note", "ghi chú của người dịch / tác giả"))
        elif _KANJI_GLOSS.match(t):
            codes.append(("kanji_gloss", "dòng giải nghĩa chữ Hán"))
        if _ODD.search(t):
            codes.append(("odd_chars", "ký tự vô hình (zero-width...) trong nguồn"))
        if _CJK.search(t) and not any(c[0] == "kanji_gloss" for c in codes):
            codes.append(("cjk_in_source", "có chữ Hán/Nhật/Hàn trong nguồn"))
        if len(t) > cfg.long_paragraph:
            codes.append(("long_paragraph", f"đoạn dài {len(t)} ký tự (nghi dán thiếu dòng trống)"))
        for code, msg in codes:
            out.append((p["chapter"], p["para"], code, msg))
        by_ch[p["chapter"]].append((p["para"], bool({c[0] for c in codes} & {"translator_note", "kanji_gloss"})))
    for ch, items in by_ch.items():                                      # ghi chú cuối chương
        out.extend(_trailing_notes(ch, items))
    out.sort(key=lambda r: (r[0], r[1], r[2]))
    return out


# ------------------------------------------------------------------ tổng hợp
def build_report(w, chapters, cfg=ReportConfig()):
    chapters_paras = {ch: w["paras"][ch] for ch in chapters if w["paras"].get(ch)}
    missing = [ch for ch in chapters if ch not in chapters_paras]
    all_paras = [p for ch in sorted(chapters_paras) for p in chapters_paras[ch]]
    if not all_paras:
        raise ValueError(f"không có chương nào trong DB: {chapters}")
    notes = note_paragraphs(all_paras)                                    # phân tích tên / cặp / glossary chỉ trên phần truyện
    paras = [p for p in all_paras if (p["chapter"], p["para"]) not in notes]
    chapters_paras = {ch: [p for p in ps if (p["chapter"], p["para"]) not in notes] for ch, ps in chapters_paras.items()}
    first, last = min(chapters_paras), max(chapters_paras)
    lo, hi = pos(first, 0), pos(last, 99999)
    cands = mark_surnames(w, paras, find_candidates(w, paras, cfg))
    return dict(chapters=sorted(chapters_paras), missing_chapters=missing, n_paras=len(all_paras),
                candidates=cands, characters=character_table(w, paras, lo, hi, cfg),
                pair_gaps=pair_gaps(w, chapters_paras, cands, lo, hi, cfg), glossary=glossary_hits(w, paras),
                warnings=source_warnings(all_paras, cfg), n_notes=len(notes))


def render_markdown(rep, top=15):
    L = [f"# Báo cáo độ phủ: chương {rep['chapters'][0]}-{rep['chapters'][-1]} ({rep['n_paras']} đoạn)", ""]
    if rep["missing_chapters"]:
        L += [f"> Chương chưa có trong DB (đã bỏ qua): {rep['missing_chapters']}", ""]
    new = [c for c in rep["candidates"] if c["guess"] == "nhân vật?"]
    L += ["## 1. Nhân vật / thuật ngữ mới (chưa có trong DB)", ""]
    L += ["Gợi ý để đưa vào công cụ API Stage 1 hoặc sửa tay. Cột 'giới tính' chỉ là ước lượng từ đại từ gần tên."] if rep["candidates"] else ["Không có."]
    L += ["", "| tên | số lần | đoạn đầu | đoán | giới tính | câu mẫu |", "|---|---|---|---|---|---|"]
    for c in rep["candidates"][:top]:
        L.append(f"| {c['name']} | {c['count']} | {c['first']} | {c['guess']} | {c['gender_hint']} | {c['sample'][:80].replace('|', '/')} |")
    L += ["", f"## 2. Nhân vật có trong DB nhưng THIẾU rule làm người nói ({sum(1 for c in rep['characters'] if c['note'])})", ""]
    miss = [c for c in rep["characters"] if c["note"]]
    L += [f"- {c['name']}: nhắc {c['mentions']} lần, 0 rule làm người nói, {c['rules_as_listener']} rule làm người nghe" for c in miss] or ["Không có."]
    L += ["", f"## 3. Cặp hay đứng cùng chunk mà chưa có rule ({len(rep['pair_gaps'])})", ""]
    L += [f"- {g['a']} ↔ {g['b']}: {g['chunks']} chunk ({g['why']})" for g in rep["pair_gaps"][:top]] or ["Không có."]
    L += ["", "## 4. Thuật ngữ glossary xuất hiện", ""]
    L += [f"- {g['src']} → {g['tgt']}{' (giữ nguyên)' if g['keep'] else ''}: {g['count']} lần" for g in rep["glossary"][:top]] or ["Không có."]
    L += ["", f"## 5. Nguồn bẩn ({len(rep['warnings'])} cảnh báo)", ""]
    for code, n in Counter(x[2] for x in rep["warnings"]).most_common():
        L.append(f"- {code}: {n}")
    L += [f"- chương {ch}, đoạn {pa}: {msg}" for ch, pa, code, msg in rep["warnings"] if code in ("trailing_notes", "stray_prefix")][:top]
    return "\n".join(L) + "\n"


def write_report(rep, out_dir):
    """Ghi report_<a>-<b>.md và các CSV (UTF-8 BOM). Trả về danh sách đường dẫn."""
    os.makedirs(out_dir, exist_ok=True)
    tag = f"{rep['chapters'][0]}-{rep['chapters'][-1]}"
    paths = []

    def csv_file(name, rows, fields):
        path = os.path.join(out_dir, f"report_{tag}_{name}.csv")
        with open(path, "w", encoding="utf-8-sig", newline="") as f:
            wr = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
            wr.writeheader()
            wr.writerows(rows)
        paths.append(path)

    csv_file("candidates", rep["candidates"], ["name", "count", "paras", "first", "guess", "gender_hint", "person_hits", "sample"])
    csv_file("characters", rep["characters"], ["name", "id", "mentions", "rules_as_speaker", "rules_as_listener", "gender", "note"])
    csv_file("pair_gaps", rep["pair_gaps"], ["a", "b", "chunks", "a_in_db", "b_in_db", "why"])
    csv_file("glossary_hits", rep["glossary"], ["src", "tgt", "keep", "count"])
    csv_file("source_warnings", [dict(chapter=c, para=p, code=k, message=m) for c, p, k, m in rep["warnings"]],
             ["chapter", "para", "code", "message"])
    md = os.path.join(out_dir, f"report_{tag}.md")
    with open(md, "w", encoding="utf-8") as f:
        f.write(render_markdown(rep))
    return [md] + paths


def main(argv=None):
    from s3_export_pending import parse_chapter_spec
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--chapter", required=True, help="một chương hoặc nhiều chương: 91, 92-100, 91,93,95-97")
    ap.add_argument("--out", default="out")
    ap.add_argument("--min-count", type=int, default=ReportConfig.min_count)
    args = ap.parse_args(argv)
    try:
        chapters = parse_chapter_spec(args.chapter)
    except ValueError as e:
        ap.error(str(e))
    from step2_check_db import get_conn                                   # import muộn: cần pyodbc
    conn = get_conn()
    try:
        cur = conn.cursor()
        w = S9.load_world(cur, S9.get_book_id(cur, S9.BOOK_KEY))
    finally:
        conn.close()
    rep = build_report(w, chapters, ReportConfig(min_count=args.min_count))
    paths = write_report(rep, args.out)
    print(render_markdown(rep))
    print("đã ghi:")
    for p in paths:
        print("  ", p)


if __name__ == "__main__":
    main()
