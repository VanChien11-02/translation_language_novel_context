"""Conservative EN turn hints and read-only consistency checks for Stage 1 and Stage 3."""
import re
from collections import defaultdict
from functools import lru_cache

import pronoun_qa as QA

PAUSE = re.compile(r'["“”…!? .]+')


@lru_cache(maxsize=8)
def _patterns(names):
    name = "(?:" + "|".join(map(re.escape, names)) + ")"
    person = rf"(?<![\w'’-])({name})(?![\w'’-])"
    verb = (r"(?:said|says|asked|asks|replied|answered|whispered|shouted|shouts|cried|"
            r"yelled|muttered|added|continued(?! to (?!speak))|called out|told|pleaded|"
            r"responded|spoke|appeals|opened (?:her|his) mouth)")
    # Restrict the actor to a clause head, so "X looked at Y and said" is not attributed to Y.
    lead = r"(?:^|,\s+|\b(?:And|Then|But|So|and then|but then|then|but) )"
    return (
        re.compile(rf"{lead}{person}(?:\s+[^,.!?]{{1,90}}?\band|\s+\w+ly)?\s+{verb}\b"
                   rf"(?:(?:\s+to|(?<=asked)|(?<=told))\s+{person})?"),
        re.compile(rf"^{verb}\s+{person}"),
        re.compile(rf"{lead}{person}\s+(?:turned to|look(?:s|ed) (?:intently )?at|faced)\s+{person}\s+and\s+{verb}\b"),
        re.compile(rf"^({name})['’]s (?:voice (?:gradually )?(?:grew|rose|trembled)|(?:heartfelt |desperate )?(?:appeal|plea|monologue)\b)"),
        re.compile(rf"(?:^|[!?,]\s*)({name})(?:-chan|-san|-sama|-senpai)?(?=\s*[,!?~….]|\s*$)"),
    )


def infer_turns(sources, names):
    """One contiguous passage. Never use VI, stored labels, or assumed A/B alternation."""
    names = tuple(sorted({n for n in names if n and n not in {"Group", "Crowd", "Narrator"}
                          and "," not in n}, key=lambda n: (-len(n), n)))
    texts = [(s or "").strip() for s in sources]
    hints = [{} for _ in texts]
    if not names:
        return hints
    tag, reverse, directed, voice, call = _patterns(names)
    for i, text in enumerate(texts):
        quotes = list(QA.DIRECT_SPEECH.finditer(text))
        if len(quotes) != 1 or PAUSE.fullmatch(text):
            continue
        quote = quotes[0]
        speech = (quote[1] or quote[2]).strip()
        speakers, listeners, cues = set(), set(), []
        # A name in "I saw Hanako" or "Hanako's book" is not a vocative.
        called = set()
        for m in call.finditer(speech):
            before, after = speech[:m.start()].strip(), speech[m.end():].strip()
            if before and after.startswith(","):
                continue
            if re.search(r"(?:\bI|\bme|\bno)$", before, re.I):
                continue
            if not before and after.startswith(".") and after.strip("."):
                continue
            called.add(m[1])
        if called and (re.search(r"\b(?:everyone|everybody|you two|you guys)\b", speech, re.I)
                       or re.search(r"\b[\w'-]+-(?:chan|san|sama|senpai),\s+[A-Z][\w'-]+-(?:chan|san|sama|senpai)\b", speech)):
            hints[i] = dict(ambiguous=True, evidence=["gọi cả nhóm"])
            continue
        if called:
            listeners.update(called)
            cues.append("gọi tên")
        tags = [text[:quote.start()], text[quote.end():]]
        if not any(t.strip() for t in tags):
            if i and not re.search('[“”"]', texts[i - 1]):
                lead = re.split(r"[.!?]\s+", texts[i - 1])[-1]
                if not re.search(r"\b(?:said (?:this|that)|asked .+ with|before|had once)\b", lead):
                    tags.append(lead)
            if i + 1 < len(texts) and not re.search('[“”"]', texts[i + 1]):
                # A separate "X asked." may introduce the next line.
                after = texts[i + 1]
                if not (i + 2 < len(texts) and texts[i + 2].startswith(('"', '“'))):
                    tags.append(after)
            # Retrospective narration can describe the last spoken words before a silent reply.
            if i + 2 < len(texts) and PAUSE.fullmatch(texts[i + 1]) and voice.match(texts[i + 2]):
                tags.append(texts[i + 2])
        for raw in tags:
            line = raw.strip(' ,:—-')
            match = directed.search(line) or tag.search(line) or reverse.match(line) or voice.match(line)
            if not match:
                continue
            speakers.add(match[1])
            if match.lastindex == 2:
                listeners.add(match[2])
            cues.append(match[0])
        if len(speakers) > 1 or len(listeners) > 1 or speakers & listeners:
            hints[i] = dict(ambiguous=True, evidence=cues)
        elif speakers or listeners:
            hints[i] = dict(speaker=next(iter(speakers), ""), listener=next(iter(listeners), ""),
                            evidence=cues)
    # A direct answer to a named person is stronger than alternating by paragraph parity.
    for i in range(1, len(texts)):
        prev, current = hints[i - 1], hints[i]
        if not prev.get("listener") or current.get("ambiguous") or texts[i - 1].count("?") != 1:
            continue
        if not re.search(r'\?[”"]$', texts[i - 1]) or not re.match(
                r'^[“"](?:[YN]-)?(?:yes|no|yeah|of course|I am|I\'m fine)\b', texts[i], re.I):
            continue
        if len(QA.DIRECT_SPEECH.findall(texts[i])) != 1:
            continue
        if current.get("speaker") not in (None, "", prev["listener"]) or current.get("listener") == prev["listener"]:
            continue
        if prev.get("speaker") and current.get("listener") and prev["speaker"] != current["listener"]:
            continue
        hints[i] = dict(speaker=prev["listener"], listener=current.get("listener") or prev.get("speaker", ""),
                        evidence=current.get("evidence", []) + ["đáp câu hỏi gọi tên"])
    # An ellipsis is not proof of a speaker switch. Bridge only matching named anchors.
    for i, h in enumerate(hints):
        if h or not QA.DIRECT_SPEECH.fullmatch(texts[i]):
            continue
        left, right = hints[max(0, i-2):i], hints[i+1:i+3]
        if len(left) == len(right) == 2 and left[0].get("speaker") and left[0]["speaker"] == right[1].get("speaker"):
            if (not left[1] and not right[0] and PAUSE.fullmatch(texts[i-1])
                    and re.match(r"^(?:And |Then )?(?:she|he) ", texts[i+1], re.I)
                    and not re.search('[“”"]', texts[i+1])):
                hints[i] = dict(speaker=left[0]["speaker"], listener="", evidence=["cùng người nói hai phía"])
    return hints


# Keep these cues separate from the legacy word-based metric. "chị" can be either role.
_SUBJECT = re.compile(r"^(?:but[,! ]+|well[,! ]+|and |so )*(I|we|you)\b", re.I)
_VI = re.compile(r"^(?:(?:nhưng|vậy|ừ|và|thế)[,!\s]+)*"
                 r"((?:(?:bọn|tụi|chúng) )?(?:chị|em|tớ|tôi|tao|thầy|cậu|cô|mày|anh))\b"
                 r"(?!\s*(?:[,!?]|(?:ơi|à|ạ|ấy|ta|gái|trai|giáo|của|ruột|bé)\b))", re.I)
_ME = re.compile(r"\b(?:hơn|thăm|cần|ghét|yêu|tin|giúp|bảo vệ|gặp)\s+"
                 r"(tôi|em|chị|tớ|tao|thầy)\b(?!\s+(?:ấy|gái|trai|giáo|của)\b)", re.I)


def _signals(source, target):
    """Match parallel subjects, plus object 'me' when the clause has one clear referent."""
    en, vi = QA._dialogue(source, "speech"), QA._dialogue(target, "speech")
    if len(en) != 1 or len(vi) != 1:
        return {}
    a, b = [[s.strip() for s in QA.SENTENCE_END.split(t[0]) if s.strip()] for t in (en, vi)]
    found = defaultdict(set)
    if len(a) == len(b):
        for english, vietnamese in zip(a, b):
            subject, token = _SUBJECT.match(english), _VI.match(vietnamese)
            if subject and token:
                role = "address" if subject[1].lower() == "you" else "self"
                if not (role == "address" and re.search(r"\b(?:me|my|I)\b", english, re.I)):
                    found[role].add(token[1].lower().split()[-1])
            if re.search(r"\b(?:than|visit|need|hate|love|trust|help|protect|see)\s+me\b", english, re.I):
                objs = _ME.findall(vietnamese)
                if len(objs) == 1:
                    found["self"].add(objs[0].lower())
    # Embedded first person or a rephrased clause, even when sentence breaks differ.
    if re.search(r"\bwe(?:['’]re| are| help| do| will)\b", en[0], re.I):
        found_plural = re.findall(r"\b(?:chúng|tụi|bọn) (chị|em|tôi|tớ)\b", vi[0].lower())
        if found_plural:
            found["self"].update(found_plural)
    return found


def passages(rows):
    """Keep neighboring evidence inside one continuous passage."""
    segments = []
    for row in rows:
        if (not segments or row.get("chapter") != segments[-1][-1].get("chapter")
                or int(row["para"]) != int(segments[-1][-1]["para"]) + 1
                or str(row.get("scene_break") or "").upper() in ("Y", "TRUE", "1")):
            segments.append([])
        segments[-1].append(row)
    return segments


def review_turns(rows, names, rule_for, *, labeled=False, exceptions=None):
    """Rows sorted by chapter and para. Return audit information, never mutate rows."""
    results = []
    names = tuple(names)
    for segment in passages(rows):
        recent = {}
        hints = infer_turns([r["source_en"] for r in segment], names)
        for r, hint in zip(segment, hints):
            pa = int(r["para"])
            source, target = r["source_en"], r.get("target_vi") or ""
            trusted = labeled and str(r.get("confirmed") or "").upper() == "Y"
            issues = []
            result = dict(para=pa, hint=hint, issues=issues)
            results.append(result)
            if trusted and r.get("mode") != "speech":
                if r.get("mode") != "narration":
                    recent.clear()
                continue
            if trusted:
                speaker, listener = r.get("speaker") or "", r.get("listener") or ""
                state = r.get("state") or "normal"
                for field, actual in (("speaker", speaker), ("listener", listener)):
                    guess = hint.get(field)
                    if guess and actual != guess and actual not in ("Group", "Crowd") and "," not in actual:
                        label = "Người nói" if field == "speaker" else "Người nghe"
                        issues.append(f"{label} · nhãn {actual or 'trống'}, EN gợi ý {guess}")
            else:
                speaker, listener = hint.get("speaker"), hint.get("listener")
                state = "*"
            if not trusted and (hint.get("ambiguous") or not QA.DIRECT_SPEECH.search(source or "")):
                if hint.get("ambiguous"):
                    recent.clear()
                continue
            if (not target or target.startswith("(gộp") or len(QA._dialogue(source, "speech")) > 1
                    or len(QA._dialogue(target, "speech")) > 1):
                recent.clear()
                continue
            signals = _signals(source, target)
            for role, values in signals.items():
                if len(values) > 1:
                    issues.append(("Đổi tự xưng" if role == "self" else "Đổi cách gọi") +
                                  " trong cùng lượt · " + " / ".join(sorted(values)))
            if not speaker or speaker == listener or listener in ("Group", "Crowd") or "," in listener:
                if not PAUSE.fullmatch(source):
                    recent.clear()
                continue
            result.update(speaker=speaker, listener=listener)
            rule = rule_for(speaker, listener, state, pa) if listener else {}
            exception_key = (int(r.get("chapter") or 0), pa, speaker, listener, "speech")
            alternatives = (exceptions or {}).get(exception_key, ())
            key = (speaker, listener)
            if listener and not rule:
                recent.pop(key, None)
                continue
            if any(not any(QA.review_pronouns(target, me, addr, rule.get("refer"), source=source).values())
                   for me, addr in alternatives):
                recent.pop(key, None)
                continue
            me, addr = rule.get("self"), rule.get("address")
            if not trusted and rule:
                review = QA.review_pronouns(target, me, addr, rule.get("refer"), source=source)
                if review["violations"]:
                    issues.append("Ngoài cặp suy từ EN · " + ", ".join(review["violations"]))
            allowed = QA.split_role_tokens(me, addr, rule.get("refer"))
            for role, expected, opposite in (("self", allowed[0], allowed[1]), ("address", allowed[1], allowed[0])):
                for token in sorted(signals.get(role, ())):
                    if expected and token in opposite - expected - allowed[2]:
                        issues.append(("Nghi đảo vai tự xưng" if role == "self" else "Nghi đảo vai gọi") + f" · {token}")
            previous = recent.get(key)
            if previous and pa - previous[0] <= 5 and previous[1] == (state, me, addr):
                for role, label in (("self", "tự xưng"), ("address", "cách gọi")):
                    then, now = previous[2].get(role, set()), signals.get(role, set())
                    if len(then) == len(now) == 1 and then != now:
                        issues.append(f"Đổi {label} từ đoạn {previous[0]} · {next(iter(then))} → {next(iter(now))}")
            if signals:
                recent[key] = pa, (state, me, addr), signals
    return results
