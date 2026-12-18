"""Chia đoạn, dựng ngữ cảnh và kiểm tra quy tắc."""

import json
import os
from collections import Counter, defaultdict
from .runtime import C, PT, QA, TQ, utcnow
from .common import blank, parse_names, sha, word_rx
from .catalog import Session, World


def cmd_build_context(db, out_dir="out"):
    w = World(db)
    s = Session(db)
    now = utcnow()
    # --- sự kiện đổi xưng hô từ nhãn
    ev_new = ev_total = 0
    last_state, last_rule = {}, {}      # theo (speaker, listener, mode), giữ qua các chương
    for ch, ps in sorted(w.paras.items()):
        chap_id = s.chapter(ch)
        for p in ps:
            if p["mode"] not in ("speech", "thought") or not p["conf"] or p["spk_id"] is None:
                continue
            key = (p["spk_id"], p["lst_id"], p["mode"])
            rule = w.resolve_rule(p["spk_id"], p["lst_id"], p["mode"], p["state"], p["pos"])
            old_state, old_rule = last_state.get(key), last_rule.get(key)
            last_state[key] = p["state"]
            if rule is not None:
                last_rule[key] = rule
            if old_state is None or old_state == p["state"] or rule is None:
                continue
            if old_rule is None:
                shifted = rule["SceneState"] != "*"          # vào một trạng thái có rule riêng
            else:
                shifted = (old_rule["SelfPronoun"], old_rule["AddressPronoun"]) != \
                          (rule["SelfPronoun"], rule["AddressPronoun"])
            if not shifted:
                continue
            ev_total += 1
            a = old_rule
            before = f"{a['SelfPronoun'] or '?'}/{a['AddressPronoun'] or '?'}" if a else "(mặc định/không rõ)"
            title = f"{p['spk']} → {p['lst'] or '(không rõ)'}: {old_state} → {p['state']}"
            desc = f"Xưng hô đổi: {before} → {rule['SelfPronoun'] or '?'}/{rule['AddressPronoun'] or '?'}"
            eid, how = db.upsert("StoryEvents",
                                 {"BookId": s.book_id, "ChapterId": chap_id, "ParaIndex": p["para"],
                                  "EventType": "pronoun_shift"},
                                 {"ChapterNumber": ch, "EventTitle": title, "DescriptionVI": desc,
                                  "EvidenceEN": p["source"][:500], "DetectionMethod": "label_diff",
                                  "AffectsPronouns": 1}, "EventId",
                                 insert_only={"ReviewStatus": "suggested", "CreatedAt": now})
            if how == "inserted":
                ev_new += 1
                db.x(f"INSERT INTO {db.t('StoryEventCharacters')} (EventId, BookId, CharacterId, EffectState) "
                     f"VALUES (?, ?, ?, ?)", [eid, s.book_id, p["spk_id"], p["state"]])
    db.commit()
    print(f"StoryEvents (pronoun_shift): {ev_total} điểm đổi xưng hô, mới {ev_new}.")


# --------------------------------------------------------------------------- 5. dựng chunk + context
def chunk_paras(paras, cuts, max_paras, max_chars, offset=0):
    """Chia các đoạn của MỘT chương. Luôn cắt tại: đầu cảnh (scene_break) và điểm đổi xưng hô (cuts)."""
    segs, cur = [], []
    for p in paras:
        if cur and (p["brk"] or p["para"] in cuts):
            segs.append(cur)
            cur = []
        cur.append(p)
    if cur:
        segs.append(cur)
    out = []
    for seg in segs:
        i = 0
        if offset and len(seg) > offset + 1:
            out.append(seg[:offset])
            i = offset
        cur, n = [], 0
        for p in seg[i:]:
            if cur and (len(cur) >= max_paras or n + len(p["source"]) > max_chars):
                out.append(cur)
                cur, n = [], 0
            cur.append(p)
            n += len(p["source"])
        if cur:
            out.append(cur)
    return out


def hard_windows(paras, cuts):
    by = {p["para"]: i for i, p in enumerate(paras)}
    out = []
    for e in sorted(cuts):
        if e not in by:
            continue
        a = max(by[e] - 1, 0)
        b = min(by[e] + 2, len(paras))
        win = paras[a:b]
        trimmed = [win[0]]
        for p in win[1:]:
            if p["brk"]:
                break
            trimmed.append(p)
        out.append(trimmed)
    return out


GENDER_VI = {"male": "nam", "female": "nữ"}


def _person_block(w, ids):
    persons, groups = [], []
    for i in ids:
        r = w.chars[i]
        if r["CharacterKind"] == "narrator":
            continue
        if r["CharacterKind"] == "group":
            members = [n for n in parse_names(r["Name"]) if n not in C.GROUP_NAMES]
            groups.append({"name": r["Name"], "gender": GENDER_VI.get(r["Gender"] or "", "?"),
                           "note": ("gồm " + " + ".join(members)) if members else "nhóm người"})
        else:
            persons.append({"name": r["Name"], "gender": GENDER_VI.get(r["Gender"] or "", "?"),
                            "note": r["SpeechStyle"] or None})
    return persons + groups


def _glossary_block(w, text):
    gloss = []
    for g in w.glossary:
        if any(rx.search(text) for rx in g["rx"]):
            if g["DoNotTranslate"]:
                gloss.append({"src": g["SourceTerm"], "vi": g["SourceTerm"], "note": "giữ nguyên"})
            else:
                gloss.append({"src": g["SourceTerm"], "vi": g["TargetTerm"], "note": g["Notes"] or None})
    return gloss


def _facts_block(w, ids, pstart, pend):
    return [f["FactText"] for f in w.facts
            if f["start"] < pend and (f["end"] is None or f["end"] > pstart)
            and (f["CharacterId"] is None or f["CharacterId"] in ids)]


def _rule_line(w, r):
    return {"speaker": w.chars[r["SpeakerId"]]["Name"],
            "listener": w.chars[r["ListenerId"]]["Name"] if r["ListenerId"] else None,
            "mode": r["SpeechMode"], "state": r["SceneState"], "self": r["SelfPronoun"],
            "address": r["AddressPronoun"], "refer": r["ReferPronoun"]}


def build_context_labeled(w, chunk):
    """Context khi chunk ĐÃ gán nhãn tay: chọn rule chính xác theo (speaker, listener, state) từng đoạn."""
    text = "\n".join(p["source"] for p in chunk)
    pstart, pend = chunk[0]["pos"], chunk[-1]["pos"] + 1
    ids = []

    def add(i):
        if i is not None and i not in ids:
            ids.append(i)
    for p in chunk:
        for i in (p["spk_id"], p["lst_id"]):
            add(i)
            if i in w.chars and w.chars[i]["CharacterKind"] == "group":
                for n in parse_names(w.chars[i]["Name"]):
                    if n in w.char_by_name:
                        add(w.char_by_name[n]["CharacterId"])
    for r in w.chars.values():
        if r["CharacterKind"] == "person" and word_rx(r["Name"]).search(text):
            add(r["CharacterId"])
    pron, seen = [], set()
    for i in ids:  # người dẫn truyện nhắc tới nhân vật
        r = w.chars[i]
        if r["CharacterKind"] == "person" and r["ThirdPersonPronoun"]:
            pron.append({"speaker": C.NARRATOR, "listener": r["Name"], "mode": "narration", "state": "-",
                         "refer": r["ThirdPersonPronoun"]})
    missing = []
    for p in chunk:
        if p["mode"] not in ("speech", "thought") or p["spk_id"] is None:
            continue
        rule = w.resolve_rule(p["spk_id"], p["lst_id"], p["mode"], p["state"], p["pos"])
        if rule is None:
            missing.append((p["spk"], p["lst"], p["mode"], p["state"] or "normal"))
            continue
        if rule["RuleId"] in seen:
            continue
        seen.add(rule["RuleId"])
        pron.append(_rule_line(w, rule))
    ctx = {"style_guide": w.style_guide, "scene": {}, "characters": _person_block(w, ids),
           "pronouns": pron, "glossary": _glossary_block(w, text), "facts": _facts_block(w, ids, pstart, pend)}
    return ctx, missing


def build_context_unlabeled(w, chunk):
    """Context khi KHÔNG có nhãn (chế độ đọc): chỉ dựa vào văn bản.
    Nhân vật có mặt = tên xuất hiện trong chunk + PRESENT_WINDOW đoạn trước + nhân vật chính.
    <pronouns> = mọi rule đã duyệt (kể cả theo state) của các nhân vật có mặt, còn hiệu lực trong chunk;
    model tự suy ra ai nói với ai và chọn rule."""
    ch, p0 = chunk[0]["chapter"], chunk[0]["para"]
    text = "\n".join(p["source"] for p in chunk)
    window = [p for p in w.paras.get(ch, []) if p0 - C.PRESENT_WINDOW <= p["para"] < p0]
    ctext = "\n".join(p["source"] for p in window) + "\n" + text
    pstart, pend = chunk[0]["pos"], chunk[-1]["pos"] + 1
    ids = []

    def add(i):
        if i is not None and i not in ids:
            ids.append(i)
    prot = w.char_by_name.get(C.PROTAGONIST)
    if prot:
        add(prot["CharacterId"])
    for r in w.chars.values():            # nhóm chung chung (ví dụ học sinh bị lời nguyền, chưa biết tên): luôn có mặt
        if r["CharacterKind"] == "group" and r["Name"] in C.GROUP_NAMES:
            add(r["CharacterId"])
    for r in w.chars.values():
        if r["CharacterKind"] == "person" and word_rx(r["Name"]).search(ctext):
            add(r["CharacterId"])
    person_names = {w.chars[i]["Name"] for i in ids}
    for r in w.chars.values():            # nhóm có mặt khi MỌI thành viên có mặt
        if r["CharacterKind"] == "group":
            mem = [n for n in parse_names(r["Name"]) if n not in C.GROUP_NAMES]
            if mem and all(n in person_names for n in mem):
                add(r["CharacterId"])
    present = set(ids)
    direct = {i for i in present if w.chars[i]["CharacterKind"] == "person" and word_rx(w.chars[i]["Name"]).search(text)}
    cands = [r for r in w.rules.values()
             if r["SpeakerId"] in present and r["SpeechMode"] in ("speech", "thought")
             and (r["ListenerId"] is None or r["ListenerId"] in present)
             and r["start"] < pend and (r["end"] is None or r["end"] > pstart)]
    nm = lambda i: w.chars[i]["Name"] if i else ""
    cands.sort(key=lambda r: (not (r["SpeakerId"] in direct and (r["ListenerId"] is None or r["ListenerId"] in direct)),
                              nm(r["SpeakerId"]), nm(r["ListenerId"]), r["SceneState"] != "*", r["SceneState"]))
    cands = cands[:C.MAX_PRONOUN_LINES]
    cands.sort(key=lambda r: (nm(r["SpeakerId"]), nm(r["ListenerId"]), r["SceneState"] != "*", r["SceneState"]))
    pron = []
    for i in ids:
        r = w.chars[i]
        if r["CharacterKind"] == "person" and r["ThirdPersonPronoun"]:
            pron.append({"speaker": C.NARRATOR, "listener": r["Name"], "mode": "narration", "state": "-",
                         "refer": r["ThirdPersonPronoun"]})
    pron += [_rule_line(w, r) for r in cands]
    ctx = {"style_guide": w.style_guide, "scene": {}, "characters": _person_block(w, ids),
           "pronouns": pron, "glossary": _glossary_block(w, text), "facts": _facts_block(w, ids, pstart, pend)}
    return ctx, []


def build_context(w, chunk, labeled=True):
    return build_context_labeled(w, chunk) if labeled else build_context_unlabeled(w, chunk)


def para_records(chunk, labeled=True):
    out = []
    for i, p in enumerate(chunk, start=1):
        d = {"id": f"P{i}", "para": p["para"], "mode": p["mode"], "text": p["source"]}
        if labeled:
            d.update(speaker=p["spk"], listener=p["lst"], state=p["state"] or "-")
        else:
            d.update(speaker=None, listener=None, state=None)
        out.append(d)
    return out


def build_prev(w, chunk, need_target):
    """2 đoạn ngay trước chunk, ĐI XUYÊN cảnh và xuyên chương (xưng hô vừa dùng tự được duy trì).
    refs = [[chương, đoạn], ...]. Khi train (need_target): chỉ dùng bản dịch GOLD (TargetVI), không bao giờ dùng bản nháp.
    Khi xuất pending: điền sẵn bản dịch đã có (gold hoặc nháp) cho đoạn ở chương trước; còn lại để None cho notebook điền."""
    ch, p0 = chunk[0]["chapter"], chunk[0]["para"]
    by = {p["para"]: p for p in w.paras.get(ch, [])}
    refs, j = [], p0 - 1
    while j >= 1 and len(refs) < 2 and j in by:
        refs.append((ch, j))
        j -= 1
    if len(refs) < 2:
        earlier = [c for c in w.paras if c < ch and w.paras[c]]
        if earlier:
            pc = max(earlier)
            for pa in reversed([p["para"] for p in w.paras[pc]][-(2 - len(refs)):]):
                refs.append((pc, pa))
    if not refs:
        return None
    refs.reverse()
    src, tgt = [], []
    for r in refs:
        p = w.pmap[r]
        src.append(p["source"])
        if need_target:
            t = p["target"] if not blank(p["target"]) else None
        else:
            t = p["target"] if not blank(p["target"]) else (p["draft"] if not blank(p["draft"]) else None)
        tgt.append(t)
    if need_target and any(t is None for t in tgt):
        return None
    return {"source": src, "target": tgt, "refs": [[c, a] for c, a in refs]}


def pick_examples(w, chunk, k=2):
    start = chunk[0]["pos"]
    keys = [(p["spk_id"], p["lst_id"], p["state"]) for p in chunk if p["mode"] == "speech" and p["spk_id"]]
    if not keys:
        return None
    chosen = []
    for level in (3, 2):  # khớp (speaker, listener, state) rồi (speaker, listener)
        for ch in sorted(w.paras, reverse=True):
            for p in reversed(w.paras[ch]):
                if len(chosen) >= k:
                    break
                if (p["pos"] >= start - 2 or p["mode"] != "speech" or not p["lab"] or blank(p["target"])
                        or len(p["source"]) > 300 or p in chosen):
                    continue
                for ks, kl, kt in keys:
                    if p["spk_id"] == ks and p["lst_id"] == kl and (level == 2 or p["state"] == kt):
                        chosen.append(p)
                        break
        if len(chosen) >= k:
            break
    if not chosen:
        return None
    chosen.sort(key=lambda p: p["pos"])
    return [{"source": p["source"], "target": p["target"]} for p in chosen]


def make_record(w, chunk, gran, split, with_target, rng, prev_prob=1.0, ex_prob=1.0, labeled=True):
    ctx, missing = build_context(w, chunk, labeled)
    prev = build_prev(w, chunk, need_target=with_target) if rng.random() < prev_prob else None
    ex = pick_examples(w, chunk) if (labeled and rng.random() < ex_prob) else None
    paras = para_records(chunk, labeled)
    rec = {"template_version": PT.TEMPLATE_VERSION, "book": C.BOOK_KEY, "chapter": chunk[0]["chapter"],
           "para_start": chunk[0]["para"], "para_end": chunk[-1]["para"] + 1, "granularity": gran, "split": split,
           "labeled": labeled, "source_hash": sha("\n".join(p["source"] for p in chunk)), "context": ctx,
           "paras": paras, "prev": prev, "examples": ex}
    rec["context_hash"] = sha(json.dumps({"c": ctx, "p": paras, "pv": prev, "ex": ex, "v": PT.TEMPLATE_VERSION},
                                         sort_keys=True, ensure_ascii=False))
    if with_target:
        rec["target"] = [p["target"] for p in chunk]
    return rec, missing


def record_snapshot(db, book_id, rec):
    sid, _ = db.upsert("TranslationContextSnapshots",
                       {"BookId": book_id, "ChapterNumber": rec["chapter"], "ParaStart": rec["para_start"],
                        "ParaEnd": rec["para_end"], "ContextHash": rec["context_hash"]},
                       {"TemplateVersion": rec["template_version"],
                        "ContextJson": json.dumps({k: rec[k] for k in ("context", "paras", "prev", "examples")},
                                                  ensure_ascii=False)},
                       "SnapshotId", insert_only={"CreatedAt": utcnow()})
    rec["snapshot_id"] = sid


def usable_for_train(chunk, labeled=True):
    if labeled and not all(p["lab"] for p in chunk):
        return "chưa gán nhãn tay"
    if any(blank(p["target"]) for p in chunk):
        return "thiếu bản dịch"
    if any(p["target"].startswith("(gộp") for p in chunk):
        return "đoạn dịch bị gộp"
    auto = [p for p in chunk if not p["lab"] and (p["align"] or "") != "review"]
    if auto:                                  # có đoạn do ghép TỰ ĐỘNG: chỉ nhận cặp ghép đáng tin
        lows = sum(1 for p in auto if (p["align"] or "") in ("low", "none"))
        src = sum(len(p["source"]) for p in chunk)
        tgt = sum(len(p["target"]) for p in chunk)
        lo, hi = TQ.LENGTH_RANGE
        if lows >= 2 or (src >= 80 and not (lo <= tgt / src <= hi)):
            return "ghép gốc-dịch đáng ngờ"
    return None

def cmd_qa_rules(db, out_dir="out", chapters=None):
    os.makedirs(out_dir, exist_ok=True)
    w = World(db)
    miss, flags = Counter(), []
    miss_ex = defaultdict(list)
    checked = 0
    for ch in sorted(chapters or w.paras):
        for p in w.paras.get(ch, []):
            if p["mode"] not in ("speech", "thought") or p["spk_id"] is None or not p["conf"]:
                continue
            rule = w.resolve_rule(p["spk_id"], p["lst_id"], p["mode"], p["state"], p["pos"])
            if rule is None:
                k = (p["spk"], p["lst"], p["mode"], p["state"] or "normal")
                miss[k] += 1
                miss_ex[k].append(f"{ch}:{p['para']}")
                continue
            if blank(p["target"]):
                continue
            checked += 1
            bad = QA.violations(p["target"], rule["SelfPronoun"], rule["AddressPronoun"], rule["ReferPronoun"])
            if bad:
                flags.append((ch, p["para"], p["spk"], p["lst"], p["state"], sorted(bad), p["target"]))
    rep = ["# Báo cáo qa-rules", f"- Đã đối chiếu {checked} đoạn thoại/suy nghĩ có rule; "
           f"{len(flags)} đoạn có đại từ ngoài rule; {sum(miss.values())} đoạn chưa có rule.", "",
           "## Khoá chưa có rule (thêm vào seed/pronoun_rules.csv)", ""]
    for k, n in miss.most_common():
        rep.append(f"- {k[0]} → {k[1] or '(không rõ)'} | {k[2]} | {k[3]}: {n} đoạn (vd {', '.join(miss_ex[k][:3])})")
    if not miss:
        rep.append("(không có)")
    rep += ["", "## Đoạn có đại từ ngoài rule (cảnh báo: có thể là lời nhắc tới người khác hoặc trích dẫn)", ""]
    for ch, pa, a, b, st, bad, tx in flags:
        rep.append(f"- ch.{ch} đoạn {pa} ({a} → {b or '-'}, {st}): lạ {bad}\n  - {tx[:150]}")
    if not flags:
        rep.append("(không có)")
    path = os.path.join(out_dir, "qa_rules_report.md")
    open(path, "w", encoding="utf-8").write("\n".join(rep) + "\n")
    print("\n".join(rep[:2]) + f"\n  chi tiết: {path}")
