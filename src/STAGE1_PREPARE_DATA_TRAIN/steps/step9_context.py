"""Bước 9: dựng NGỮ CẢNH cho một chunk và in ra đúng prompt mà mô hình sẽ nhận.
Chỉ ĐỌC từ DB, không ghi gì. Cần file prompt_template.py (từ gói Stage 1) cùng thư mục.

Một prompt gồm các khối, mỗi khối lấy từ một nơi trong DB:
  <style_guide>  <- Books.StyleGuide
  <characters>   <- Characters (ai xuất hiện trong chunk: giới tính, văn phong)
  <pronouns>     <- PronounRules (+ cách người dẫn truyện gọi nhân vật) : tra bằng resolve_rule của bước 6
  <glossary>     <- GlossaryTerms (chỉ các thuật ngữ THỰC SỰ xuất hiện trong chunk)
  <source>       <- ChapterParagraphs (các đoạn tiếng Anh, đánh số [P1], [P2]...)

Dùng thử:
  python step9_context.py --show 2 4            # chương 2, chunk #4 (số chunk khớp với bước 7)
  python step9_context.py --show 2 4 --target   # thêm câu trả lời mẫu (bản dịch gold) như lúc train
  python step9_context.py --stats               # thống kê toàn bộ chunk: độ dài prompt, rule thiếu"""
import argparse
from functools import lru_cache
import os
import re
import sys
from collections import Counter, defaultdict

_STAGE1_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _STAGE1_DIR not in sys.path:
    sys.path.insert(0, _STAGE1_DIR)
# src/shared = bản chuẩn của các file dùng chung (prompt_template, pronoun_qa, para_mode...). Đứng TRƯỚC thư mục Stage 1
# để mọi bước dùng đúng bản chuẩn, không phụ thuộc các bản sao rải rác.
_SHARED_DIR = os.path.abspath(os.path.join(_STAGE1_DIR, "..", "shared"))
if os.path.isdir(_SHARED_DIR) and _SHARED_DIR not in sys.path:
    sys.path.insert(0, _SHARED_DIR)

from step3_import_db import BOOK_KEY, get_book_id
from step5_pronoun_rules import pos
from step6_resolve_rules import resolve_rule
from step7_chunking import chunk_paras

import prompt_template as PT

GENDER_VI = {"male": "nam", "female": "nữ"}
NO_LISTENER = "(không rõ người nghe)"   # thay cho dấu * mơ hồ trong dòng xưng hô khi rule không có người nghe


@lru_cache(maxsize=4096)
def word_rx(term, flags=re.I):
    """Khớp nguyên từ: 'Sensei' khớp 'Sensei,' nhưng 'Sen' không khớp 'Sensei'."""
    return re.compile(r"(?<![A-Za-z0-9])" + re.escape(term) + r"(?![A-Za-z0-9])", flags)


def character_rx(name):
    """Tránh nhận nhầm từ tiếng Anh thông dụng. Nhãn speaker/listener vẫn ưu tiên."""
    if name in {"Guard", "Agent", "Mine", "Key", "Hare", "Ui"}:
        return word_rx(name, 0)
    return word_rx(name)


def search_text(text):
    """Cheap negative filter. Keep the original regex for boundaries and positions."""
    # Case-insensitive ASCII patterns also match İ, ı, ſ and K under re.I.
    return text.replace("İ", "I").replace("ı", "i").casefold()


def may_match(term, folded):
    return not term.isascii() or term.lower() in folded


def character_mentions(characters, text):
    """Return (position, ID) for names, ignoring shorter names inside a full name."""
    folded = search_text(text)
    matches = []
    for c in characters:
        if c["kind"] == "person" and may_match(c["name"], folded):
            matches.extend((m.start(), -m.end(), c["id"]) for m in character_rx(c["name"]).finditer(text))
    seen = set()
    furthest_end = -1
    for start, negative_end, cid in sorted(matches):
        end = -negative_end
        if end <= furthest_end:
            continue
        furthest_end = end
        if cid not in seen:
            seen.add(cid)
            yield start, cid


def glossary_for(entries, text):
    folded = search_text(text)
    gloss = []
    for entry in entries:
        forms = entry.get("forms")
        if forms and not any(may_match(f, folded) for f in forms):
            continue
        if any(rx.search(text) for rx in entry["rx"]):
            gloss.append(dict(src=entry["src"], vi=entry["src"] if entry["keep"] else entry["tgt"],
                              note="giữ nguyên" if entry["keep"] else (entry["note"] or None)))
    return gloss


def parse_names(label):
    return [x.strip() for x in str(label).split(",") if x.strip()]


# ---------------------------------------------------------------- nạp "thế giới" từ DB
def load_world(cur, book_id):
    w = dict(book_id=book_id)
    cur.execute("SELECT StyleGuide FROM dbo.Books WHERE BookId = ?", (book_id,))
    w["style_guide"] = (cur.fetchone()[0] or "").strip()

    cur.execute("SELECT CharacterId, Name, Gender, CharacterKind, ThirdPersonPronoun, SpeechStyle "
                "FROM dbo.Characters WHERE BookId = ? AND ReviewStatus <> 'rejected'", (book_id,))
    w["chars"] = {r[0]: dict(id=r[0], name=r[1], gender=r[2], kind=r[3], third=r[4], style=r[5])
                  for r in cur.fetchall()}
    w["by_name"] = {c["name"]: c for c in w["chars"].values()}

    cur.execute("SELECT a.CharacterId, a.AliasName FROM dbo.CharacterAliases a "
                "JOIN dbo.Characters c ON c.CharacterId=a.CharacterId "
                "WHERE c.BookId=? AND c.ReviewStatus <> 'rejected' AND a.IsConfirmed=1", (book_id,))
    w["confirmed_aliases"] = [(cid, name) for cid, name in cur.fetchall()]

    # rule xưng hô ĐÃ DUYỆT (cùng dạng với bước 6, thêm cột refer để đưa vào prompt)
    cur.execute("SELECT RuleId, SpeakerId, ListenerId, SpeechMode, SceneState, SelfPronoun, AddressPronoun, "
                "ReferPronoun, StartChapter, StartPara, EndChapter, EndPara, Priority "
                "FROM dbo.PronounRules WHERE BookId = ? AND IsConfirmed = 1", (book_id,))
    idx = defaultdict(list)
    for (rid, spk, lst, mode, state, me, addr, ref, sc, sp, ec, ep, prio) in cur.fetchall():
        idx[(spk, mode)].append(dict(id=rid, listener=lst, state=state, self=me, address=addr, refer=ref,
                                     priority=prio or 0, start=pos(sc or 0, sp or 0),
                                     end=None if ec is None else pos(ec, ep or 0)))
    w["rules"] = idx

    cur.execute("SELECT SourceTerm, TargetTerm, TermType, Notes, DoNotTranslate, Variants "
                "FROM dbo.GlossaryTerms WHERE BookId = ? AND IsActive = 1 AND IsApproved = 1", (book_id,))
    w["glossary"] = []
    for src, tgt, ttype, note, keep, variants in cur.fetchall():
        forms = [src] + [v.strip() for v in re.split(r"[|;]", variants or "") if v.strip()]
        flags = 0 if ttype == "sfx" else re.I           # tiếng động phân biệt hoa/thường
        w["glossary"].append(dict(src=src, tgt=tgt, type=ttype, note=note, keep=bool(keep), forms=forms, rx=[word_rx(f, flags) for f in forms]))

    cur.execute("SELECT p.ChapterNumber, p.ParaIndex, p.SourceEN, p.TargetVI, p.Mode, p.SpeakerId, p.ListenerId, "
                "p.SceneState, p.SceneBreak, p.IsConfirmed, p.AlignConf, p.Flags FROM dbo.ChapterParagraphs p "
                "WHERE p.BookId = ? ORDER BY p.ChapterNumber, p.ParaIndex", (book_id,))
    w["paras"] = defaultdict(list)
    for ch, para, src, tgt, mode, spk, lst, state, brk, conf, align, flags in cur.fetchall():
        name = lambda i: w["chars"][i]["name"] if i in w["chars"] else None
        w["paras"][ch].append(dict(chapter=ch, para=para, source=src or "", target=tgt, mode=mode, spk_id=spk,
                                   lst_id=lst, spk=name(spk), lst=name(lst), state=state, brk=bool(brk),
                                   conf=bool(conf), align=align, flags=flags or "", pos=pos(ch, para)))
    return w


# ---------------------------------------------------------------- TRÁI TIM: dựng ngữ cảnh một chunk
def has_pronouns(rule):
    """Retain blank historical keys for audit, never render them as guidance."""
    return any((rule.get(field) or "").strip() for field in ("self", "address", "refer"))


def build_context(w, chunk):
    """Trả về (ctx, missing). missing = các khoá (speaker, listener, mode, state) chưa có rule."""
    text = "\n".join(p["source"] for p in chunk)

    # 1) Ai xuất hiện: speaker/listener của các đoạn + thành viên nhóm + tên được nhắc trong văn bản
    ids = []

    def add(i):
        if i is not None and i not in ids:
            ids.append(i)

    for p in chunk:
        for i in (p["spk_id"], p["lst_id"]):
            add(i)
            if i in w["chars"] and w["chars"][i]["kind"] == "group":
                for n in parse_names(w["chars"][i]["name"]):
                    if n in w["by_name"]:
                        add(w["by_name"][n]["id"])
    named = {cid for _, cid in character_mentions(w["chars"].values(), text)}
    for cid in w["chars"]:
        if cid in named:
            add(cid)

    persons, groups = [], []
    for i in ids:
        c = w["chars"][i]
        if c["kind"] == "narrator":
            continue
        gender = GENDER_VI.get(c["gender"] or "", "?")
        if c["kind"] == "group":
            members = [n for n in parse_names(c["name"]) if n not in ("Group", "Crowd")]
            groups.append(dict(name=c["name"], gender=gender,
                               note=("gồm " + " + ".join(members)) if members else "nhóm người"))
        else:
            persons.append(dict(name=c["name"], gender=gender, note=c["style"] or None))

    # 2) Xưng hô: (a) người dẫn truyện gọi từng nhân vật, (b) rule cho từng cặp nói chuyện trong chunk
    pron, seen, missing = [], set(), []
    for i in ids:
        c = w["chars"][i]
        if c["kind"] == "person" and c["third"]:
            pron.append(dict(speaker="Narrator", listener=c["name"], mode="narration", state="-", refer=c["third"]))
    for p in chunk:
        if p["mode"] not in ("speech", "thought") or p["spk_id"] is None:
            continue
        rule = resolve_rule(w["rules"], p["spk_id"], p["lst_id"], p["mode"], p["state"], p["pos"])
        if rule is None:
            key = (p["spk"], p["lst"], p["mode"], p["state"] or "normal")
            if key not in missing:
                missing.append(key)
            continue
        if not has_pronouns(rule) or rule["id"] in seen:
            continue
        seen.add(rule["id"])
        pron.append(dict(speaker=p["spk"], listener=p["lst"] or NO_LISTENER, mode=p["mode"], state=rule["state"],
                         self=rule["self"], address=rule["address"], refer=rule["refer"]))

    # 3) Thuật ngữ: chỉ những mục xuất hiện trong chunk
    gloss = glossary_for(w["glossary"], text)

    ctx = dict(style_guide=w["style_guide"], scene={}, characters=persons + groups,
               pronouns=pron, glossary=gloss, facts=[])
    return ctx, missing


def para_records(chunk):
    """Đánh nhãn [P1], [P2]... cho các đoạn của chunk."""
    return [dict(id=f"P{i}", para=p["para"], mode=p["mode"], speaker=p["spk"] or "-", listener=p["lst"],
                 state=p["state"] or "-", text=p["source"]) for i, p in enumerate(chunk, start=1)]


def render(w, chunk, with_target=False):
    ctx, missing = build_context(w, chunk)
    paras = para_records(chunk)
    target = [p["target"] or "" for p in chunk] if with_target else None
    msgs = PT.build_messages(ctx, paras, prev=None, examples=None, target=target)
    return msgs, ctx, missing


# ---------------------------------------------------------------- CLI
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--show", nargs=2, type=int, metavar=("CHAPTER", "CHUNK_INDEX"))
    ap.add_argument("--target", action="store_true", help="in thêm câu trả lời mẫu (bản dịch gold)")
    ap.add_argument("--stats", action="store_true")
    args = ap.parse_args()
    if not (args.show or args.stats):
        ap.error("chọn --show CHAPTER INDEX hoặc --stats")

    from step2_check_db import get_conn
    conn = get_conn()
    try:
        cur = conn.cursor()
        w = load_world(cur, get_book_id(cur, BOOK_KEY))
        if args.show:
            ch, idx = args.show
            chunk = chunk_paras(w["paras"][ch])[idx]
            msgs, ctx, missing = render(w, chunk, args.target)
            for m in msgs:
                print(f"\n######## role: {m['role']} ########")
                print(m["content"])
            print("\n" + "=" * 70)
            print(f"Chương {ch} chunk #{idx}: đoạn {chunk[0]['para']}-{chunk[-1]['para']} | "
                  f"{len(ctx['characters'])} nhân vật | {len(ctx['pronouns'])} dòng xưng hô | "
                  f"{len(ctx['glossary'])} thuật ngữ | prompt {len(msgs[1]['content'])} ký tự")
            if missing:
                print("Chưa có rule xưng hô cho:", missing)
        else:
            rows, miss_all = [], Counter()
            for ch in sorted(w["paras"]):
                for i, chunk in enumerate(chunk_paras(w["paras"][ch])):
                    msgs, ctx, missing = render(w, chunk, True)
                    rows.append((ch, i, len(msgs[1]["content"]), len(msgs[2]["content"])))
                    for m in missing:
                        miss_all[m] += 1
            ins = [r[2] for r in rows]
            outs = [r[3] for r in rows]
            print(f"{len(rows)} chunk | prompt: nhỏ nhất {min(ins)}, lớn nhất {max(ins)}, "
                  f"trung bình {sum(ins) // len(ins)} ký tự | đáp án (bản dịch): lớn nhất {max(outs)} ký tự")
            big = max(rows, key=lambda r: r[2] + r[3])
            print(f"Chunk dài nhất (prompt + đáp án): chương {big[0]} #{big[1]} = {big[2] + big[3]} ký tự")
            if miss_all:
                print("\nKhoá xưng hô chưa có rule (số chunk bị ảnh hưởng):")
                for k, n in miss_all.most_common():
                    print(f"  {k}: {n}")
    finally:
        conn.close()


if __name__ == "__main__":
    main()