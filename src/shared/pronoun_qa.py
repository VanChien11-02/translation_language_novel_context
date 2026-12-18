"""Kiểm tra xưng hô trong bản dịch theo rule. Dùng chung cho Stage 1 (QA), notebook train/inference."""
import re

# Thứ tự quan trọng: cụm dài trước từ ngắn ("anh ta"/"cô ta" trước "anh"/"cô"/"ta", "đàn ông" trước "ông")
PRON_RX = re.compile(
    r"(?<!\w)(chúng tôi|chúng em|tụi em|chúng ta|bọn tôi|bọn em|hai em|các em|các cậu|"
    r"chị ấy|anh ấy|anh ta|anh hùng|hắn ta|cô ấy|cô ta|cô gái|cô bé|em ấy|thầy ấy|"
    r"ông ấy|ông ta|ông bố|bà ấy|bà ta|đàn ông|người ta|bạn bè|"
    r"tôi|ta|tớ|em|thầy|anh|ngươi|cô(?! đơn)|ông|bạn|cậu|mày|tao|chàng|hắn)(?!\w)",
    re.I,
)
IGNORE = {
    "chúng ta", "chị ấy", "anh ấy", "anh ta", "anh hùng", "hắn ta", "cô ấy", "cô ta",
    "cô gái", "cô bé", "em ấy", "thầy ấy", "ông ấy", "ông ta", "ông bố",
    "bà ấy", "bà ta", "đàn ông", "người ta", "bạn bè",
}  # đại từ ngôi 3 / danh từ ghép: không phải xưng hô trực tiếp
FIRST = {"tụi em", "tôi", "ta", "tớ", "mình", "em", "thầy", "chúng tôi", "chúng em", "bọn tôi", "bọn em", "tao"}
SECOND = {"ngươi", "anh", "thầy", "bạn", "cậu", "các cậu", "mày", "ông", "cô", "hai em", "các em", "em", "chàng"}

# Đại từ ít mơ hồ vai trò: dùng để bắt lỗi đảo vai self <-> address mà không gây dương tính giả ở "em/thầy/anh/cô"
STRICT_FIRST = {"tụi em", "tôi", "ta", "tớ", "mình", "chúng tôi", "chúng em", "bọn tôi", "bọn em", "tao"}
STRICT_SECOND = {"ngươi", "hai em", "các em", "các cậu", "bạn", "mày"}


def _parse_tokens(field):
    toks = set()
    for t in re.split(r"[/,]", field or ""):
        t = t.strip().lower()
        if t:
            toks.add(t)
            parts = t.split()
            if len(parts) > 1 and parts[0] in ("chúng", "bọn", "tụi", "hai", "các"):
                toks.add(parts[-1])
    return toks


def split_role_tokens(self_p, address_p, refer_p=None):
    """Tách tập đại từ cho phép theo vai (self, address, refer) để kiểm tra cả đảo vai."""
    s_toks = _parse_tokens(self_p)
    a_toks = _parse_tokens(address_p)
    r_toks = _parse_tokens(refer_p)

    # Mở rộng số nhiều đúng theo từng vai (tránh 'em' ở address cho phép nhầm 'chúng em' ở self và ngược lại)
    if any("em" in t.split() for t in s_toks):
        s_toks |= {"em", "chúng em", "bọn em", "tụi em"}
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


DIRECT_SPEECH = re.compile(r'“([^“”]+)”|"([^"]+)"')
SENTENCE_END = re.compile(r"[.!?…]+(?:\s+|$)")
EN_ROLE = re.compile(r"^(I|we|you)\b", re.I)
EN_FIRST_PERSON = re.compile(r"\bI\b", re.I)
EN_SECOND_PERSON = re.compile(r"\byou(?:r|rs|rself|rselves)?\b", re.I)
VI_EXPERIENCER = re.compile(r"\bkhiến\s+(.+?)\s+(?:cảm\s+)?thấy\b", re.I)
VI_NOUN_MODIFIER = re.compile(r"^\s+(?:của|gái|trai|bé|giáo|ruột|họ)\b", re.I)
VI_PERSON_DESCRIPTION = re.compile(r"\b(?:cái|người|một)\s+(?:cô|anh|ông|thầy)\s+(?=tóc|mặc|đeo|cầm)\b", re.I)


def _dialogue(text, mode):
    """Return direct utterances, excluding narration around quoted text."""
    text = (text or "").strip()
    if mode == "thought" and len(text) > 2 and (text[0], text[-1]) in {("‘", "’"), ("'", "'")}:
        return [text[1:-1]]
    return [m.group(1) or m.group(2) for m in DIRECT_SPEECH.finditer(text)] or [text]


def _role_cues(source, target, self_tokens, address_tokens, refer_tokens):
    en = [s.strip() for s in SENTENCE_END.split(source) if s.strip()]
    vi = [s.strip() for s in SENTENCE_END.split(target) if s.strip()]
    if len(en) != len(vi):
        return []
    cues = []
    for number, (en_sentence, vi_sentence) in enumerate(zip(en, vi), 1):
        english = EN_ROLE.match(en_sentence)
        vi_match = PRON_RX.match(vi_sentence)
        # A separate vocative or a possessive can name a different person.
        if english and vi_match and not re.match(r"\s*(?:[,!?:]|(?:à|ơi|ạ)\b)", vi_sentence[vi_match.end():]):
            if not VI_NOUN_MODIFIER.match(vi_sentence[vi_match.end():]):
                role = "address" if english[0].casefold() == "you" else "self"
                other_person = EN_FIRST_PERSON if role == "address" else EN_SECOND_PERSON
                if not other_person.search(en_sentence):
                    cues.append((number, vi_match[0].casefold(), role, english[0]))
        # An English first-person clause can be recast with "khiến ... thấy" in VI.
        # Require a single experiencer candidate and no second person in the English sentence.
        experiencers = list(VI_EXPERIENCER.finditer(vi_sentence))
        if (len(experiencers) == 1 and len(EN_FIRST_PERSON.findall(en_sentence)) == 1
                and not EN_SECOND_PERSON.search(en_sentence)):
            token = experiencers[0].group(1).casefold()
            cues.append((number, token, "self", "I → khiến … thấy"))

    result = []
    for sentence, token, role, cue in cues:
        expected, opposite = ((self_tokens, address_tokens) if role == "self"
                              else (address_tokens, self_tokens))
        if expected and token in opposite and token not in (expected | refer_tokens | IGNORE):
            item = dict(sentence=sentence, token=token, role=role, cue=cue)
            if item not in result:
                result.append(item)
    return result


def review_pronouns(text, self_p, address_p, refer_p=None, *, source=None, mode="speech", alternatives=()):
    """Test complete pairs independently. A permitted alternate never widens the other role."""
    best = None
    for me, addr in [(self_p, address_p), *alternatives]:
        result = _review_pair(text, me, addr, refer_p, source=source, mode=mode)
        if not result["violations"] and not result["role_suspicions"]:
            return result
        if best is None or (len(result["violations"]), len(result["role_suspicions"])) < (
            len(best["violations"]), len(best["role_suspicions"])
        ):
            best = result
    return best


def _review_pair(text, self_p, address_p, refer_p, *, source, mode):
    """Keep lexical warnings separate from possible role swaps inferred from EN and VI."""
    target = _dialogue(text, mode)
    original = _dialogue(source, mode) if source else []
    # Multiple utterances can belong to different speakers. The label cannot disambiguate them.
    if len(target) > 1 or len(original) > 1:
        return {"violations": [], "role_suspicions": []}
    # In "cái cô tóc xanh", the title is part of a noun phrase.
    direct_pronouns = VI_PERSON_DESCRIPTION.sub(" ", target[0])
    bad = violations(direct_pronouns, self_p, address_p, refer_p)
    roles = (_role_cues(original[0], target[0], *split_role_tokens(self_p, address_p, refer_p))
             if original else [])
    # A short, parallel subject + verb clause provides a stronger cue than token membership.
    if original and (self_p, address_p) in (("chị", "em"), ("em", "chị")):
        en = re.match(r"^(I|You)\s+(think|know|believe|want|hope|need)\b", original[0], re.I)
        vi = re.match(r"^(chị|em)\s+(nghĩ|biết|tin|muốn|mong|cần)\b", direct_pronouns, re.I)
        if en and vi:
            first = en[1].casefold() == "i"
            token = vi[1].casefold()
            if token != (self_p if first else address_p) and not roles:
                roles.append(dict(sentence=1, token=token, role="self" if first else "address", cue=en[1]))
    return {"violations": bad, "role_suspicions": roles}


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
