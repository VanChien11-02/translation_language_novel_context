"""Kiểm tra xưng hô trong bản dịch theo rule. Dùng chung cho Stage 1 (QA), notebook train/inference."""
import re

# Thứ tự quan trọng: cụm dài trước từ ngắn ("anh ta"/"cô ta" trước "anh"/"cô"/"ta", "đàn ông" trước "ông")
PRON_RX = re.compile(
    r"(?<!\w)(chúng tôi|chúng em|chúng ta|bọn tôi|bọn em|hai em|các em|các cậu|"
    r"anh ấy|anh ta|anh hùng|hắn ta|cô ấy|cô ta|cô gái|cô bé|em ấy|thầy ấy|"
    r"ông ấy|ông ta|ông bố|bà ấy|bà ta|đàn ông|người ta|bạn bè|"
    r"tôi|ta|tớ|em|thầy|anh|ngươi|cô(?! đơn)|ông|bạn|cậu|mày|tao|chàng|hắn)(?!\w)",
    re.I,
)
IGNORE = {
    "chúng ta", "anh ấy", "anh ta", "anh hùng", "hắn ta", "cô ấy", "cô ta",
    "cô gái", "cô bé", "em ấy", "thầy ấy", "ông ấy", "ông ta", "ông bố",
    "bà ấy", "bà ta", "đàn ông", "người ta", "bạn bè",
}  # đại từ ngôi 3 / danh từ ghép: không phải xưng hô trực tiếp
FIRST = {"tôi", "ta", "tớ", "mình", "em", "thầy", "chúng tôi", "chúng em", "bọn tôi", "bọn em", "tao"}
SECOND = {"ngươi", "anh", "thầy", "bạn", "cậu", "các cậu", "mày", "ông", "cô", "hai em", "các em", "em", "chàng"}

# Đại từ ít mơ hồ vai trò: dùng để bắt lỗi đảo vai self <-> address mà không gây dương tính giả ở "em/thầy/anh/cô"
STRICT_FIRST = {"tôi", "ta", "tớ", "mình", "chúng tôi", "chúng em", "bọn tôi", "bọn em", "tao"}
STRICT_SECOND = {"ngươi", "hai em", "các em", "các cậu", "bạn", "mày"}


def _parse_tokens(field):
    toks = set()
    for t in re.split(r"[/,]", field or ""):
        t = t.strip().lower()
        if t:
            toks.add(t)
            parts = t.split()
            if len(parts) > 1 and parts[0] in ("chúng", "bọn", "hai", "các"):
                toks.add(parts[-1])
    return toks


def split_role_tokens(self_p, address_p, refer_p=None):
    """Tách tập đại từ cho phép theo vai (self, address, refer) để kiểm tra cả đảo vai."""
    s_toks = _parse_tokens(self_p)
    a_toks = _parse_tokens(address_p)
    r_toks = _parse_tokens(refer_p)

    # Mở rộng số nhiều đúng theo từng vai (tránh 'em' ở address cho phép nhầm 'chúng em' ở self và ngược lại)
    if any("em" in t.split() for t in s_toks):
        s_toks |= {"em", "chúng em", "bọn em"}
    if any("em" in t.split() for t in a_toks):
        a_toks |= {"em", "hai em", "các em"}
    if any("cậu" in t.split() for t in a_toks):
        a_toks |= {"cậu", "các cậu"}
    if s_toks & {"ta", "tôi"}:
        s_toks |= {"chúng tôi", "bọn tôi"}
    return s_toks, a_toks, r_toks


def allowed_tokens(self_p, address_p, refer_p=None):
    s_toks, a_toks, r_toks = split_role_tokens(self_p, address_p, refer_p)
    return s_toks | a_toks | r_toks


def violations(text, self_p, address_p, refer_p=None, strict_roles=True):
    """Các đại từ xuất hiện trong `text` nhưng ngoài rule hoặc sai vai self/address (đã sắp xếp)."""
    s_toks, a_toks, r_toks = split_role_tokens(self_p, address_p, refer_p)
    allowed = s_toks | a_toks | r_toks
    found = {m.group(1).lower() for m in PRON_RX.finditer(text or "")} - IGNORE
    bad = []
    for t in sorted(found):
        if t not in allowed:
            if not self_p and t in FIRST:
                continue  # chưa biết cách tự xưng -> không kết luận về đại từ ngôi 1
            if not address_p and t in SECOND:
                continue
            bad.append(t)
        elif strict_roles:
            if t in STRICT_FIRST and self_p and t not in s_toks and t not in r_toks:
                bad.append(f"{t}(sai vai self)")
            elif t in STRICT_SECOND and address_p and t not in a_toks and t not in r_toks:
                bad.append(f"{t}(sai vai address)")
    return bad


def unlabeled_violations(text, allowed_union):
    """Kiểm tra thô không nhãn: đại từ trong `text` không thuộc hợp các rule của nhân vật có mặt."""
    found = {m.group(1).lower() for m in PRON_RX.finditer(text or "")} - IGNORE
    return sorted(t for t in found if t not in allowed_union)


def _norm_listener(v):
    return None if v in (None, "", "*", "(không rõ người nghe)") else v


def find_rule_line(pronoun_lines, speaker, listener, mode, state):
    """Tìm dòng rule trong context['pronouns'] cho một đoạn: ưu tiên đúng state, rồi '*'."""
    want_lst = _norm_listener(listener)
    for want in (state or "normal", "*"):
        for r in pronoun_lines:
            if (r.get("speaker") == speaker and _norm_listener(r.get("listener")) == want_lst
                    and r.get("mode") == mode and r.get("state") == want):
                return r
    return None
