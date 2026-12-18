"""s3_checks.py - kiểm tra MỘT chunk ngay sau khi dịch (mục C của fix list).

Phân loại cờ:
  CẤU TRÚC (hỏng bản dịch, không dùng được):  no_output, para_mismatch, empty_para, think_tag
  CỨNG NỘI DUNG (dùng được nhưng phải xem lại): loop_hard, cjk, char_run_hard, length_extreme
  MỀM (chỉ cảnh báo cho Stage 4):               loop_soft, char_run, numbers, name_missing, meaning_check + các cờ mềm của translation_qa
                                               (glossary_missing, english_leftover, quote_unbalanced, quote_style, length_ratio)

Cờ cứng (cấu trúc và nội dung) kích hoạt chuỗi thử lại; cờ mềm thì không. Mọi ngưỡng nằm trong CheckConfig và là ĐỀ XUẤT,
cần hiệu chỉnh trên val (xem STAGE3_FIX_LIST mục 4). Hội thoại chỉ suy vai từ EN, không sửa bản dịch.
"""
import re
from dataclasses import dataclass

import s3_common  # noqa: F401  (đưa src/shared vào sys.path)
import quality_checks as Q
import translation_qa as TQ
import dialogue_qa
import pronoun_qa

STRUCTURAL = ("no_output", "para_mismatch", "empty_para", "think_tag")
CONTENT_HARD = ("loop_hard", "cjk", "char_run_hard", "length_extreme")
HARD = STRUCTURAL + CONTENT_HARD
SOFT = ("loop_soft", "char_run", "numbers", "name_missing", "meaning_check", "dialogue_review") + tuple(TQ.SOFT)
QA_VERSION = "3"


@dataclass(frozen=True)
class CheckConfig:
    loop_hard: int = 20                # cụm 3 từ (hoặc cụm ký tự) lặp từ ngần này lần, và nhiều hơn nguồn
    loop_soft: int = 6
    char_run_soft: int = 5             # chuỗi chữ cái giống nhau liên tiếp từ ngần này và dài hơn nguồn
    char_run_hard_min: int = 15        # cứng chỉ khi chuỗi dài từ ngần này VÀ dài hơn char_run_hard_factor lần chuỗi dài nhất ở nguồn
    char_run_hard_factor: float = 2.0  # (tiếng hét 'KAAAAAAA' dài hơn nguồn vài ký tự là bình thường; chuỗi mất kiểm soát thì dài hàng chục)
    length_hard: tuple = (0.4, 3.0)    # tỉ lệ ký tự bản dịch / nguồn của CẢ CHUNK; ngoài khoảng: cắt cụt hoặc bịa
    min_chars_for_length: int = 80
    # Từ tiếng Anh được giữ nguyên có chủ ý, không báo english_leftover (chữ thường). Gồm cả dạng số nhiều ('halos' khi có 'halo').
    # Thêm vào từ glossary: mọi từ của thuật ngữ mà bản dịch giữ nguyên ('Arius Squad' -> 'Arius Squad').
    leftover_allow: frozenset = frozenset({"darling", "sama", "senpai", "san", "kun", "chan", "salad", "manga", "miso", "haha", "hehe", "hihi"})


def _ids_found(text):
    return re.findall(r"^\[(P\d+)\]", text or "", re.M)


def _ids_problem(expected, found):
    """Mô tả vì sao danh sách nhãn [P#] của đầu ra khác nguồn (thiếu, thừa, lặp, sai thứ tự); None nếu khớp."""
    if found == expected:
        return None
    seen, dup = set(), []
    for x in found:
        if x in seen and x not in dup:
            dup.append(x)
        seen.add(x)
    return {"missing": [x for x in expected if x not in seen], "extra": [x for x in found if x not in expected],
            "duplicated": dup, "order_only": sorted(found) == sorted(expected), "expected": len(expected), "got": len(found)}


# ------------------------------------------------------------------ số (so ở mức chunk)
_EN_NUM = {"two": "hai", "four": "bốn", "six": "sáu", "seven": "bảy", "eight": "tám", "nine": "chín", "ten": "mười",
           "hundred": "trăm", "thousand": "nghìn", "million": "triệu", "billion": "tỷ"}
_DIGIT_NUM = {"2": "hai", "4": "bốn", "6": "sáu", "7": "bảy", "8": "tám", "9": "chín", "10": "mười"}


def _vi_number_words(text):
    out = set()
    for t in Q.number_tokens(text):
        out.add({"ngàn": "nghìn"}.get(t, _DIGIT_NUM.get(t, t)))
    return out


def number_problems(src_text, out_text):
    """Các số trong NGUỒN không thấy trong bản dịch (vd 'nine' -> bản dịch có 'mười hai' thay vì 'chín'). Heuristic, chỉ cảnh báo.
    Chỉ xét chiều 'thiếu' (số trong nguồn mà bản dịch không có); số viết bằng chữ tiếng Anh chỉ gồm các từ không mơ hồ."""
    out_words = _vi_number_words(out_text)
    out_digits = {t for t in Q.words(out_text) if t.isdigit()}
    missing = []
    for t in (x.lower() for x in Q.words(src_text)):
        if t in _EN_NUM:
            if _EN_NUM[t] not in out_words and t not in missing:
                missing.append(t)
        elif t.isdigit():
            vi = _DIGIT_NUM.get(t)
            ok = (vi in out_words) if vi else (t in out_digits or bool(out_words))
            if not ok and t not in missing:
                missing.append(t)
    return missing


def _names_missing(ctx, src_text, out_text):
    """Tên nhân vật (người, một từ) có trong NGUỒN và trong <characters> mà bản dịch không có nguyên vẹn. Cảnh báo, hay báo nhầm
    khi bản dịch thay tên bằng đại từ."""
    have = {w.lower() for w in Q.words(out_text)}
    miss = []
    for c in (ctx or {}).get("characters", []):
        name = c.get("name", "")
        if name and " " not in name and "," not in name and re.search(r"(?<![A-Za-z])" + re.escape(name) + r"(?![A-Za-z])", src_text):
            if name.lower() not in have:
                miss.append(name)
    return miss


# ------------------------------------------------------------------ english_leftover: bỏ các từ được giữ có chủ ý
def _leftover_allow(cfg, ctx):
    """Tập từ (chữ thường) không tính là 'còn sót tiếng Anh': danh sách cấu hình + từ của các thuật ngữ glossary mà bản dịch giữ nguyên."""
    allow = set(cfg.leftover_allow)
    for g in (ctx or {}).get("glossary") or []:
        src, vi = (g.get("src") or "").strip(), (g.get("vi") or "").strip()
        if src and src.lower() in vi.lower():
            allow.update(w.lower() for w in re.findall(r"[A-Za-z]+", src))
    return allow


def _drop_allowed_leftovers(infos, allow):
    """infos: danh sách {'i': số đoạn, 'words': [...]} của translation_qa. Bỏ từ nằm trong allow (kể cả số nhiều 'halos' khi có 'halo');
    mục nào hết từ thì bỏ hẳn, nên cờ biến mất nếu mọi từ đều được phép."""
    kept = []
    for info in infos:
        words = [w for w in (info or {}).get("words", []) if w.lower() not in allow and w.lower().rstrip("s") not in allow]
        if words:
            kept.append(dict(info, words=words))
    return kept


_EN_NEGATION = re.compile(r"\b(?:not|never|no)\b|\b\w+n['’]t\b", re.IGNORECASE)
_VI_NEGATION = re.compile(r"\b(?:không|chẳng|chả|chưa|đừng|chớ|đâu có|đâu hề)\b", re.IGNORECASE)
_EN_QUESTION = re.compile(r"""\?[!?"'’”»）)\]}]*(?=\s|$)""")


def meaning_reasons(source, translation):
    """Dấu hiệu phủ định hoặc câu hỏi có ở nguồn nhưng có thể bị thiếu trong bản dịch cùng đoạn."""
    reasons = []
    if _EN_NEGATION.search(source) and not _VI_NEGATION.search(translation):
        reasons.append("missing_negation")
    if _EN_QUESTION.search(source) and "?" not in translation and "？" not in translation:
        reasons.append("missing_question")
    return reasons


# ------------------------------------------------------------------ kiểm tra một chunk
def check_output(rec, text, cfg=None):
    """rec: bản ghi chờ dịch (có paras, context). text: đầu ra thô của model.
    Trả về dict: flags (tất cả), hard (cờ cứng), soft, structural (bool), details, parsed ({P#: bản dịch}), normalized (chuỗi
    '[P1] ...\\n[P2] ...' theo ĐÚNG thứ tự nguồn; rỗng nếu cấu trúc hỏng)."""
    cfg = cfg or CheckConfig()
    flags, det = [], {}

    def add(flag, info=None):
        if flag not in flags:
            flags.append(flag)
        if info is not None:
            det.setdefault(flag, []).append(info)

    paras = rec["paras"]
    expected = [p["id"] for p in paras]
    src_paras = [p["text"] for p in paras]
    src_join = "\n".join(src_paras)
    text = text or ""
    parsed = Q.paragraphs(text)

    if not text.strip():
        add("no_output")
    else:
        prob = _ids_problem(expected, _ids_found(text))
        if prob:
            add("para_mismatch", prob)
        if "<think>" in text or "</think>" in text:
            add("think_tag")
        if not prob:
            empties = [pid for pid in expected if not parsed.get(pid, "").strip()]
            if empties:
                add("empty_para", {"ids": empties})

    structural_ok = not any(f in flags for f in STRUCTURAL)
    body = "\n".join(parsed.get(pid, "") for pid in expected) if structural_ok else text   # chỉ phần dịch, không có nhãn [P#]

    # ---- nội dung: chạy trên toàn bộ đầu ra (kể cả khi cấu trúc hỏng, để biết lỗi nào đi kèm)
    if text.strip():
        lo, ls = Q.loop_score(body), Q.loop_score(src_join)
        if lo >= cfg.loop_hard and lo > ls:
            add("loop_hard", {"score": lo, "source": ls})
        elif lo >= cfg.loop_soft and lo > ls:
            add("loop_soft", {"score": lo, "source": ls})
        if Q.cjk_count(body) > Q.cjk_count(src_join):
            add("cjk", {"count": Q.cjk_count(body), "source": Q.cjk_count(src_join)})
        ro, rs = Q.max_char_run(body), Q.max_char_run(src_join)
        if ro >= cfg.char_run_soft and ro > rs:
            hard = ro >= cfg.char_run_hard_min and ro > cfg.char_run_hard_factor * rs
            add("char_run_hard" if hard else "char_run", {"run": ro, "source": rs})
        if len(src_join) >= cfg.min_chars_for_length:
            ratio = len(body) / max(len(src_join), 1)
            if not (cfg.length_hard[0] <= ratio <= cfg.length_hard[1]):
                add("length_extreme", {"ratio": round(ratio, 2)})

    # ---- các kiểm tra mềm cần đủ và đúng thứ tự đoạn
    if structural_ok and text.strip():
        tgt_paras = [parsed[pid] for pid in expected]
        for para, target in zip(paras, tgt_paras):
            for reason in meaning_reasons(para["text"], target):
                add("meaning_check", {"para": para.get("para"), "reason": reason})
        modes = [p.get("mode") for p in paras]
        terms = TQ.terms_from_context((rec.get("context") or {}).get("glossary"))
        tq_flags, tq_det = TQ.check_chunk(src_paras, tgt_paras, modes, [None] * len(paras), terms)
        context = rec.get("context") or {}
        names = [c["name"] for c in context.get("characters") or [] if c.get("name")]
        lines = context.get("pronouns") or []
        rows = [dict(chapter=rec.get("chapter"), para=p.get("para") or i + 1,
                     source_en=p["text"], target_vi=t)
                for i, (p, t) in enumerate(zip(paras, tgt_paras))]

        def resolve(speaker, listener, state, para):
            return pronoun_qa.find_rule_line(lines, speaker, listener, "speech", state)

        for i, turn in enumerate(dialogue_qa.review_turns(rows, names, resolve)):
            if turn["issues"]:
                add("dialogue_review", dict(i=i, **turn))
        allow = _leftover_allow(cfg, rec.get("context"))
        for f in tq_flags:
            if f not in TQ.SOFT:
                continue
            infos = tq_det.get(f, [None])
            if f == "english_leftover":
                infos = _drop_allowed_leftovers(infos, allow)
            for info in infos:
                add(f, info)
        miss = number_problems(src_join, body)
        if miss:
            add("numbers", {"missing": miss})
        nm = _names_missing(rec.get("context"), src_join, body)
        if nm:
            add("name_missing", {"names": nm})

    hard = [f for f in flags if f in HARD]
    soft = [f for f in flags if f not in HARD]
    normalized = "\n".join(f"[{pid}] {parsed[pid]}" for pid in expected) if structural_ok and text.strip() else ""
    return {"flags": flags, "hard": hard, "soft": soft, "structural": not structural_ok, "details": det,
            "parsed": parsed, "normalized": normalized}


def rank(result):
    """Ưu tiên cấu trúc và lỗi cứng. Hai cờ chỉ để đọc lại không đổi thứ tự."""
    n_struct = sum(f in STRUCTURAL for f in result["flags"])
    n_content = sum(f in CONTENT_HARD for f in result["flags"])
    return (n_struct, n_content, sum(f not in ("meaning_check", "dialogue_review") for f in result["soft"]))
