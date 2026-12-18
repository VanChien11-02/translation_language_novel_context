"""
QA bản dịch ở mức chunk. Dùng chung cho:
  - Notebook Inference (kiểm ngay sau khi model dịch, để quyết định thử lại)
  - ctx.py import-translated (cổng chặn cuối trước khi ghi vào SQL Server)

Cờ CỨNG (hard): cấu trúc hỏng -> không được import.
Cờ MỀM (soft): đáng xem lại nhưng vẫn import (gắn vào QaFlags để Stage 4 xử lý).
"""
import re
from typing import Dict, List, Optional

import pronoun_qa as QA

HARD = ("no_output", "para_mismatch", "empty_para", "think_tag")
SOFT = ("pronoun_violation", "pronoun_role_suspect", "glossary_missing", "english_leftover", "quote_unbalanced", "quote_style",
        "length_ratio")

WORD_RX = re.compile(r"[A-Za-z]{4,}")
# Từ tiếng Anh ngắn trùng với âm tiết tiếng Việt không dấu (tránh báo nhầm)
EN_VI_COLLISION = {"then", "thanh", "chan", "cang", "nang", "tang", "bang", "hang", "song", "sang", "long",
                   "nhan", "gian", "tien", "kien", "chen", "hoan", "luon", "muon", "thin", "ghin",
                   # từ mượn đã Việt hóa: không coi là "sót tiếng Anh"
                   "taxi", "internet", "video", "online", "game", "email", "phone", "wifi", "robot"}
LENGTH_RANGE = (0.7, 2.2)


def make_term(src: str, vi: str, variants: Optional[str] = None, case_sensitive: bool = False) -> Dict:
    forms = [src] + [v.strip() for v in re.split(r"[|;]", variants or "") if v.strip()]
    flags = 0 if case_sensitive else re.I
    return {"src": src, "vi": vi,
            "rx": [re.compile(r"(?<![A-Za-z0-9])" + re.escape(f) + r"(?![A-Za-z0-9])", flags) for f in forms]}


def terms_from_context(ctx_glossary: List[Dict]) -> List[Dict]:
    """Từ khối glossary trong context (chỉ có src/vi) -> danh sách term kiểm được."""
    return [make_term(g["src"], g["vi"]) for g in ctx_glossary or []]


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip().lower()


def check_chunk(src_paras: List[str], tgt_paras: List[str], modes: List[str],
                rules: List[Optional[Dict]], terms: List[Dict]):
    """
    src_paras/tgt_paras/modes/rules cùng độ dài. rules[i] = {"self","address","refer"} hoặc None.
    Trả về (flags, details); flags là danh sách tên cờ không trùng, details giải thích từng cờ.
    """
    flags: List[str] = []
    det: Dict[str, list] = {}

    def add(flag, info):
        if flag not in flags:
            flags.append(flag)
        det.setdefault(flag, []).append(info)

    n = len(src_paras)
    if len(tgt_paras) != n:
        add("para_mismatch", {"expected": n, "got": len(tgt_paras)})
        return flags, det
    for i, (s, t, m, r) in enumerate(zip(src_paras, tgt_paras, modes, rules)):
        t = t or ""
        if not t.strip():
            add("empty_para", {"i": i})
            continue
        if "<think>" in t or "</think>" in t:
            add("think_tag", {"i": i})
        if m in ("speech", "thought") and r:
            review = QA.review_pronouns(t, r.get("self"), r.get("address"), r.get("refer"), source=s, mode=m)
            if review["violations"]:
                add("pronoun_violation", {"i": i, "tokens": review["violations"]})
            if review["role_suspicions"]:
                add("pronoun_role_suspect", {"i": i, "cues": review["role_suspicions"]})
        if m not in ("sfx", "system"):
            sw = {w.lower() for w in WORD_RX.findall(s) if w.islower()}
            tw = {w for w in WORD_RX.findall(t) if w.islower()}
            left = sorted((sw & tw) - EN_VI_COLLISION)
            if left:
                add("english_leftover", {"i": i, "words": left[:6]})
        if t.count("“") != t.count("”"):
            add("quote_unbalanced", {"i": i})
        ss, ts = s.lstrip(), t.lstrip()
        if '"' in t or (m == "speech" and ss[:1] in ('"', "“") and ts[:1] != "“") \
                or (m == "thought" and ss[:1] in ("'", "‘") and ts[:1] not in ("'", "‘")) \
                or (m == "system" and ss[:1] == "「" and ts[:1] != "「"):
            add("quote_style", {"i": i})
    src_join, tgt_join = "\n".join(src_paras), "\n".join(tgt_paras)
    tn = _norm(tgt_join)
    for term in terms:
        if any(rx.search(src_join) for rx in term["rx"]) and _norm(term["vi"]) not in tn:
            add("glossary_missing", {"term": term["src"], "expected": term["vi"]})
    if len(src_join) >= 80:
        ratio = len(tgt_join) / max(len(src_join), 1)
        if not (LENGTH_RANGE[0] <= ratio <= LENGTH_RANGE[1]):
            add("length_ratio", {"ratio": round(ratio, 2)})
    return flags, det


def split_flags(flags):
    hard = [f for f in flags if f in HARD]
    soft = [f for f in flags if f not in HARD]
    return hard, soft
