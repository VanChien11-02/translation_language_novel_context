"""Chỉ số chất lượng chạy trên samples.jsonl (không cần GPU), bổ sung cho bảng của train_utils.summarize.
Đều là HEURISTIC để đánh dấu chỗ cần đọc tay, không phải điểm chất lượng tuyệt đối.

  loop_score     : số lần lặp nhiều nhất của một cụm 3 từ, hoặc của một cụm ký tự liên tiếp ('GriGriGri...'), trong bản dịch
  number_diffs   : đoạn mà tập số (chữ số + số viết bằng chữ) khác bản gold, ví dụ 'chín' vs 'mười hai'
  name_recall    : tỉ lệ tên riêng (từ viết hoa giữa câu) trong gold xuất hiện trong bản dịch
"""
import re
from collections import Counter

# Bỏ 'một', 'ba', 'năm', 'tư': quá đa nghĩa (mạo từ / cha / năm / thứ tư) nên gây báo nhầm.
NUM_WORDS = {"hai", "bốn", "sáu", "bảy", "tám", "chín", "mười", "trăm", "nghìn", "ngàn", "triệu", "tỷ"}
LOOP_AT = 6                       # >= ngưỡng này coi là vòng lặp (bản gold hiếm khi quá 3-4)

_WORD = re.compile(r"[^\W\d_]+(?:[’'][^\W\d_]+)*|\d+(?:[.,]\d+)*", re.UNICODE)
_PARA = re.compile(r"^\[(P\d+)\]\s*(.*?)(?=^\[P\d+\]|\Z)", re.S | re.M)


def words(text):
    return _WORD.findall(text)


def paragraphs(text):
    return {k: v.strip() for k, v in _PARA.findall(text)}


_CHAR_LOOP = re.compile(r"(.{2,20}?)\1{5,}", re.S)      # một cụm 2-20 ký tự lặp liên tiếp >= 6 lần, vd 'GriGriGri...'


def char_loop(text):
    """Số lần lặp liên tiếp nhiều nhất của một cụm ký tự ngắn (bắt vòng lặp không có dấu cách mà loop theo từ bỏ sót)."""
    return max((len(m.group(0)) // len(m.group(1)) for m in _CHAR_LOOP.finditer(text)
                if re.search(r"\w", m.group(1))), default=0)      # bỏ qua chuỗi chỉ toàn dấu như '............'


def loop_score(text):
    """max(cụm 3 từ lặp nhiều nhất, cụm ký tự lặp liên tiếp nhiều nhất)."""
    w = [x.lower() for x in words(text)]
    return max(max(Counter(zip(w, w[1:], w[2:])).values(), default=0), char_loop(text))


_CJK = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\uf900-\ufaff]")
RUN_AT = 5                                   # chuỗi >= 5 chữ cái giống nhau liên tiếp (vd 'yyyyy') mới đáng ngờ


def cjk_count(text):
    """Số ký tự Hán/Nhật/Hàn trong bản dịch (model Qwen đôi khi lẫn chữ Hán, vd 'khắt刻')."""
    return len(_CJK.findall(text))


def max_char_run(text):
    """Độ dài chuỗi chữ cái giống nhau liên tiếp dài nhất (không phân biệt hoa thường), vd 'yyyyy' -> 5; 'Ughh' -> 2."""
    return max((len(m.group(0)) for m in re.finditer(r"(?i)([^\W\d_])\1+", text)), default=0)


def number_tokens(text):
    return {w.lower() for w in words(text) if w.isdigit() or re.fullmatch(r"\d+(?:[.,]\d+)*", w) or w.lower() in NUM_WORDS}


def number_diffs(out_text, gold_text):
    """[(P#, chỉ có trong gold, chỉ có trong bản dịch)] cho các đoạn có tập số khác nhau."""
    out, gold, diffs = paragraphs(out_text), paragraphs(gold_text), []
    for pid, g in gold.items():
        if pid not in out:
            continue
        a, b = number_tokens(g), number_tokens(out[pid])
        if a != b:
            diffs.append((pid, sorted(a - b), sorted(b - a)))
    return diffs


def name_tokens(gold_text):
    """Từ viết hoa nằm GIỮA câu (không phải đầu đoạn/đầu câu) trong gold: tên người, địa danh, thuật ngữ."""
    names = []
    for para in paragraphs(gold_text).values():
        for m in re.finditer(r"(?<![\w’'])([^\W\d_]+)", para, re.UNICODE):
            tok, before = m.group(1), para[:m.start()].rstrip(" \t\"“”‘’'«»([「")
            if tok[0].isupper() and before and before[-1] not in ".!?…:" and not tok.isupper():
                names.append(tok)
            elif tok.isupper() and len(tok) >= 2 and before and before[-1] not in ".!?…:":
                names.append(tok)            # PMC, ...
    return names


def name_recall(out_text, gold_text):
    names = name_tokens(gold_text)
    have = {w.lower() for w in words(out_text)}
    missing = [n for n in names if n.lower() not in have]
    return len(names) - len(missing), len(names), missing


def analyze(sample):
    """sample: dòng của samples.jsonl. Trả về dict các chỉ số cho một mẫu."""
    hit, total, missing = name_recall(sample["output"], sample["gold"])
    return dict(loop=loop_score(sample["output"]), loop_gold=loop_score(sample["gold"]),
                cjk=cjk_count(sample["output"]), cjk_gold=cjk_count(sample["gold"]),
                run=max_char_run(sample["output"]), run_gold=max_char_run(sample["gold"]),
                num_diffs=number_diffs(sample["output"], sample["gold"]),
                names_hit=hit, names_total=total, names_missing=missing)


def aggregate(samples):
    rows = [analyze(s) for s in samples]
    n_hit, n_tot = sum(r["names_hit"] for r in rows), sum(r["names_total"] for r in rows)
    return dict(n=len(rows),
                max_loop=max((r["loop"] for r in rows), default=0),
                loop_samples=sum(r["loop"] >= LOOP_AT for r in rows),
                num_diff_paras=sum(len(r["num_diffs"]) for r in rows),
                cjk_chunks=sum(r["cjk"] > r["cjk_gold"] for r in rows),
                run_chunks=sum(r["run"] >= RUN_AT and r["run"] > r["run_gold"] for r in rows),
                name_recall=round(n_hit / n_tot, 4) if n_tot else None,
                names_missing=sum(len(r["names_missing"]) for r in rows))
