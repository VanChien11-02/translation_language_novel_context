"""Bước 10: kiểu prompt KHÔNG NHÃN, mô phỏng đúng những gì Stage 3 (chương mới) có.
Chỉ ĐỌC từ DB, không ghi gì. Cần step9_context.py và prompt_template.py cùng thư mục.

Khác với kiểu đầy đủ nhãn (bước 9), kiểu này KHÔNG dùng speaker / listener / mode / state / scene_break:
  <characters> <- nhân vật được NHẮC TÊN trong văn bản của chunk (+ nhóm nếu mọi thành viên đều có mặt)
  <pronouns>   <- mọi rule đã duyệt giữa các nhân vật có mặt (mô hình tự chọn rule hợp ngữ cảnh)
  <source>     <- [P1 | - | - | -] văn bản   (cùng định dạng template, nhưng nhãn là '-')
  <scene>      <- luôn trống

Dùng thử:
  python step10_unlabeled.py --compare 2 4      # đặt hai kiểu cạnh nhau (chỉ in các khối khác nhau)
  python step10_unlabeled.py --show 2 4         # in đầy đủ prompt kiểu không nhãn
  python step10_unlabeled.py --show 2 4 --target
  python step10_unlabeled.py --stats            # so sánh 3 phạm vi 'có mặt' + kiểm tra 'không rò nhãn'
  python step10_unlabeled.py --compare 2 4 --scope prev    # dùng thêm tên nhân vật ở chunk liền trước

Phạm vi xác định 'ai có mặt' (--scope):
  chunk   : chỉ tên được nhắc trong chính chunk này
  prev    : chunk này + chunk liền trước (nhân vật vừa nói chuyện thường đã được nhắc ở đó)
  chapter : toàn bộ chương (Stage 3 có sẵn cả file chương nên vẫn không cần nhãn)"""
import argparse
import copy
import re
from collections import Counter

from step3_import_db import BOOK_KEY, get_book_id
from step7_chunking import chunk_paras
from step9_context import (GENDER_VI, NO_LISTENER, PT, load_world, parse_names, render, word_rx)

MAX_PRON_LINES = 16          # giới hạn số dòng xưng hô trong một prompt (tránh prompt phình ra)
GENERIC_GROUPS = ("Group", "Crowd")


# ---------------------------------------------------------------- ai CÓ MẶT, chỉ dựa vào văn bản
def present_characters(w, text):
    """Danh sách CharacterId theo thứ tự xuất hiện đầu tiên trong văn bản.
    Người: tên xuất hiện nguyên từ trong text. Nhóm (vd 'Arona, Plana'): chỉ khi MỌI thành viên đều có mặt."""
    hits = []
    for c in w["chars"].values():
        if c["kind"] == "person":
            m = word_rx(c["name"]).search(text)
            if m:
                hits.append((m.start(), c["id"]))
    ids = [i for _, i in sorted(hits)]
    present = set(ids)
    for c in sorted(w["chars"].values(), key=lambda c: c["id"]):
        if c["kind"] == "group":
            members = [n for n in parse_names(c["name"]) if n not in GENERIC_GROUPS]
            if len(members) >= 2 and all(n in w["by_name"] and w["by_name"][n]["id"] in present for n in members):
                ids.append(c["id"])
    return ids


def build_context_unlabeled(w, chunk, scope_text=""):
    """Trả về (ctx, truncated). KHÔNG đụng tới nhãn của đoạn, chỉ dùng chunk[i]['source'] và vị trí.
    scope_text: văn bản NGOÀI chunk (chunk trước / cả chương) dùng thêm để nhận ra ai có mặt.
    Văn bản của chính chunk đứng trước, nên nhân vật được nhắc trong chunk luôn xếp trước."""
    text = "\n".join(p["source"] for p in chunk)
    pstart, pend = chunk[0]["pos"], chunk[-1]["pos"] + 1
    ids = present_characters(w, text + ("\n" + scope_text if scope_text else ""))
    order = {cid: n for n, cid in enumerate(ids)}
    idset = set(ids)

    persons, groups = [], []
    for cid in ids:
        c = w["chars"][cid]
        gender = GENDER_VI.get(c["gender"] or "", "?")
        if c["kind"] == "group":
            members = [n for n in parse_names(c["name"]) if n not in GENERIC_GROUPS]
            groups.append(dict(name=c["name"], gender=gender, note="gồm " + " + ".join(members)))
        else:
            persons.append(dict(name=c["name"], gender=gender, note=c["style"] or None))

        # Mỗi dòng có một khoá sắp xếp: dòng liên quan TRỰC TIẾP tới chunk (rel=0) đứng trước dòng chỉ liên quan
    # tới nhân vật được nhắc ở phần mang sang (rel=1). Nếu phải cắt bớt (MAX_PRON_LINES) thì cắt rel=1 trước.
    local = set(present_characters(w, text))               # có mặt NGAY TRONG chunk
    items = []
    for cid in ids:                                        # (a) người dẫn truyện gọi nhân vật
        c = w["chars"][cid]
        if c["kind"] == "person" and c["third"]:
            items.append(((0 if cid in local else 1, 0, order[cid], -1, "", False, "", 0),
                          dict(speaker="Narrator", listener=c["name"], mode="narration", state="-", refer=c["third"])))
    for (spk, mode), rs in w["rules"].items():             # (b) rule giữa các nhân vật có mặt, còn hiệu lực trong chunk
        if spk not in idset:
            continue
        for r in rs:
            if r["listener"] is not None and r["listener"] not in idset:
                continue
            if r["start"] < pend and (r["end"] is None or r["end"] > pstart):
                rel = 0 if (spk in local and (r["listener"] is None or r["listener"] in local)) else 1
                key = (rel, 1, order[spk], order.get(r["listener"], -1), mode, r["state"] != "*", r["state"], r["id"])
                items.append((key, dict(speaker=w["chars"][spk]["name"],
                                        listener=w["chars"][r["listener"]]["name"] if r["listener"] is not None else NO_LISTENER,
                                        mode=mode, state=r["state"], self=r["self"], address=r["address"], refer=r["refer"])))
    items.sort(key=lambda x: x[0])
    lines = [d for _, d in items]
    truncated = max(0, len(lines) - MAX_PRON_LINES)
    lines = lines[:MAX_PRON_LINES]

    gloss = []                                             # thuật ngữ: giống kiểu có nhãn (chỉ dựa vào văn bản)
    for g in w["glossary"]:
        if any(rx.search(text) for rx in g["rx"]):
            gloss.append(dict(src=g["src"], vi=g["src"] if g["keep"] else g["tgt"],
                              note="giữ nguyên" if g["keep"] else (g["note"] or None)))

    ctx = dict(style_guide=w["style_guide"], scene={}, characters=persons + groups,
               pronouns=lines, glossary=gloss, facts=[])
    return ctx, truncated


def para_records_unlabeled(chunk):
    """Cùng định dạng template, nhưng mode / người nói / trạng thái đều là '-' (chưa biết)."""
    return [dict(id=f"P{i}", para=p["para"], mode="-", speaker="-", listener=None, state="-", text=p["source"])
            for i, p in enumerate(chunk, start=1)]


def render_unlabeled(w, chunk, with_target=False, scope_text=""):
    ctx, truncated = build_context_unlabeled(w, chunk, scope_text)
    target = [p["target"] or "" for p in chunk] if with_target else None
    msgs = PT.build_messages(ctx, para_records_unlabeled(chunk), prev=None, examples=None, target=target)
    return msgs, ctx, truncated


# ---------------------------------------------------------------- kiểm tra: không rò nhãn
def scrubbed(chunk):
    """Bản sao của chunk với MỌI nhãn bị xóa (chỉ còn văn bản và vị trí)."""
    out = copy.deepcopy(chunk)
    for p in out:
        p.update(spk=None, lst=None, spk_id=None, lst_id=None, mode=None, state=None, brk=False, conf=False)
    return out


def leaks_labels(w, chunk, scope_text=""):
    """True nếu prompt kiểu không nhãn thay đổi khi xóa nhãn, tức là nó đang lén dùng nhãn."""
    a = render_unlabeled(w, chunk, scope_text=scope_text)[0][1]["content"]
    b = render_unlabeled(w, scrubbed(chunk), scope_text=scope_text)[0][1]["content"]
    return a != b


def invisible_labeled_people(w, chunk, scope_text=""):
    """Nhân vật xuất hiện trong NHÃN (người nói/nghe) nhưng không được nhắc tên trong văn bản,
    tức là thông tin mà kiểu không nhãn không thể biết."""
    present = set(present_characters(w, "\n".join(p["source"] for p in chunk) + ("\n" + scope_text if scope_text else "")))
    seen = set()
    for p in chunk:
        for i in (p["spk_id"], p["lst_id"]):
            if i is not None and i in w["chars"] and w["chars"][i]["kind"] != "narrator" and i not in present:
                seen.add(w["chars"][i]["name"])
    return seen


# ---------------------------------------------------------------- phạm vi "có mặt"
SCOPES = ("chunk", "prev", "chapter")


def scope_texts(chunks, scope):
    """Với mỗi chunk của MỘT chương, trả về văn bản ngoài chunk dùng thêm để nhận ra nhân vật."""
    texts = ["\n".join(p["source"] for p in c) for c in chunks]
    out = []
    for i in range(len(chunks)):
        if scope == "prev":
            out.append(texts[i - 1] if i > 0 else "")
        elif scope == "chapter":
            out.append("\n".join(t for j, t in enumerate(texts) if j != i))
        else:
            out.append("")
    return out


# ---------------------------------------------------------------- CLI
def block(content, tag):
    m = re.search(rf"<{tag}>\n(.*?)\n</{tag}>", content, re.S)
    return m.group(1) if m else "(không thấy khối)"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--show", nargs=2, type=int, metavar=("CHAPTER", "CHUNK_INDEX"))
    ap.add_argument("--compare", nargs=2, type=int, metavar=("CHAPTER", "CHUNK_INDEX"))
    ap.add_argument("--target", action="store_true")
    ap.add_argument("--stats", action="store_true")
    ap.add_argument("--scope", choices=SCOPES, default="chunk", help="phạm vi xác định ai có mặt (mặc định: chunk)")
    args = ap.parse_args()
    if not (args.show or args.compare or args.stats):
        ap.error("chọn --compare, --show hoặc --stats")

    from step2_check_db import get_conn
    conn = get_conn()
    try:
        cur = conn.cursor()
        w = load_world(cur, get_book_id(cur, BOOK_KEY))

        def pick(ch, idx):
            chunks = chunk_paras(w["paras"][ch])
            return chunks[idx], scope_texts(chunks, args.scope)[idx]

        if args.compare:
            chunk, st = pick(*args.compare)
            a = render(w, chunk)[0][1]["content"]
            b = render_unlabeled(w, chunk, scope_text=st)[0][1]["content"]
            for title, content in (("KIỂU ĐẦY ĐỦ NHÃN (bước 9)", a),
                                   (f"KIỂU KHÔNG NHÃN (bước 10, scope={args.scope})", b)):
                print("\n" + "#" * 70 + f"\n# {title}\n" + "#" * 70)
                for tag in ("characters", "pronouns", "source"):
                    print(f"<{tag}>\n{block(content, tag)}\n")
            print(f"Độ dài prompt: có nhãn {len(a)} ký tự | không nhãn {len(b)} ký tự")
            hidden = invisible_labeled_people(w, chunk, st)
            if hidden:
                print("Có trong nhãn nhưng không được nhận ra là có mặt (kiểu không nhãn không thấy):", sorted(hidden))
        elif args.show:
            chunk, st = pick(*args.show)
            msgs, ctx, truncated = render_unlabeled(w, chunk, args.target, st)
            for m in msgs:
                print(f"\n######## role: {m['role']} ########")
                print(m["content"])
            if truncated:
                print(f"\n! đã cắt bớt {truncated} dòng xưng hô (vượt {MAX_PRON_LINES})")
        else:
            print(f"{'phạm vi':<9}{'chunk':>6}{'prompt TB':>11}{'lớn nhất':>10}{'bị cắt':>8}{'rò nhãn':>9}"
                  f"{'chunk có người ẩn':>19}{'tổng lượt ẩn':>14}")
            details = {}
            for scope in SCOPES:
                lens, leaks, trunc, hid_chunks, hid_total, names, n = [], 0, 0, 0, 0, Counter(), 0
                for ch in sorted(w["paras"]):
                    chunks = chunk_paras(w["paras"][ch])
                    for chunk, st in zip(chunks, scope_texts(chunks, scope)):
                        n += 1
                        msgs, ctx, t = render_unlabeled(w, chunk, scope_text=st)
                        lens.append(len(msgs[1]["content"]))
                        trunc += 1 if t else 0
                        leaks += leaks_labels(w, chunk, st)
                        hid = invisible_labeled_people(w, chunk, st)
                        hid_chunks += 1 if hid else 0
                        hid_total += len(hid)
                        names.update(hid)
                details[scope] = names
                print(f"{scope:<9}{n:>6}{sum(lens) // len(lens):>11}{max(lens):>10}{trunc:>8}{leaks:>9}"
                      f"{hid_chunks:>19}{hid_total:>14}")
            print("\nNhân vật còn bị ẩn (số chunk) theo từng phạm vi:")
            for scope in SCOPES:
                txt = ", ".join(f"{k} {v}" for k, v in details[scope].most_common()) or "(không có)"
                print(f"  {scope:<8}: {txt}")
            print("\n'rò nhãn' phải bằng 0 ở mọi dòng.")
    finally:
        conn.close()


if __name__ == "__main__":
    main()