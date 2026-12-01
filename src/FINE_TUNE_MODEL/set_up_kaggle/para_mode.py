# para_mode.py - đoán 'mode' của một đoạn nguồn CHỈ từ văn bản (không cần nhãn).
#
# Dùng chung cho:
#   - step10_unlabeled: prompt không nhãn lúc TRAIN giữ mode = guess_mode(...) thay cho '-'
#   - align_clean / ingest: gán Mode cho chương mới
#   - Stage 3: dựng prompt lúc DỊCH
# Train và dịch PHẢI gọi đúng hàm này với cùng danh sách tên nhân vật, nếu không prompt hai bên sẽ lệch nhau.
#
# Logic chép nguyên từ align_clean.kind / align_clean.guess_mode; khác biệt duy nhất: danh sách tên nhân vật
# được truyền vào (known_names) thay vì đọc từ biến toàn cục KNOWN_CHARS.
from typing import Iterable, Set

MODES = ("speech", "thought", "system", "sfx", "narration")


def kind(p: str) -> str:
    """Loại đoạn theo dấu ngoặc và độ dài: speech | thought | system | short | narr."""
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


def names_in(text: str, known_names: Iterable[str]) -> Set[str]:
    """Tên nhân vật (không phân biệt hoa thường) xuất hiện như một đoạn chuỗi con của text."""
    low = text.lower()
    return {c for c in known_names if c.lower() in low}


def guess_mode(text: str, known_names: Iterable[str] = ()) -> str:
    """speech | thought | system theo dấu ngoặc; đoạn ngắn (<= 25 ký tự, <= 3 từ) không chứa tên nhân vật là sfx;
    còn lại là narration."""
    kd = kind(text)
    if kd == "speech":
        return "speech"
    if kd == "thought":
        return "thought"
    if kd == "system":
        return "system"
    if kd == "short" and len(text.split()) <= 3 and not names_in(text, known_names):
        return "sfx"
    return "narration"
