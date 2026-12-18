"""Bước 10: kiểu prompt KHÔNG NHÃN, mô phỏng đúng những gì Stage 3 (chương mới) có.
Chỉ ĐỌC từ DB, không ghi gì. Cần step9_context.py và prompt_template.py cùng thư mục.

Khác với kiểu đầy đủ nhãn (bước 9), kiểu này KHÔNG dùng speaker / listener / mode / state / scene_break:
  <characters> <- nhân vật được NHẮC TÊN trong văn bản của chunk (+ nhóm nếu mọi thành viên đều có mặt)
  <pronouns>   <- rule đã duyệt giữa các nhân vật có mặt (mô hình tự chọn rule hợp ngữ cảnh); cách chọn và xếp
                  thứ tự được điều khiển bởi PronounConfig (mặc định DEFAULT = 'open+hero', trần 32 dòng, đã đo ở
                  step10b/step10c; LEGACY = hành vi cũ của step10)
  <source>     <- [P1 | speech] văn bản   (template v2: không có người nói/nghe/state; mode đoán từ văn bản
                  bằng para_mode.guess_mode, đúng như lúc dịch chương mới)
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
from dataclasses import asdict, dataclass, replace

from step3_import_db import BOOK_KEY, get_book_id
from step7_chunking import chunk_paras
from step9_context import (GENDER_VI, NO_LISTENER, PT, load_world, parse_names, has_pronouns, render, word_rx,
                           character_mentions, glossary_for, search_text, may_match)

import para_mode as PM          # src/shared: đoán mode từ văn bản (dùng chung train / dịch)

GENERIC_GROUPS = ("Group", "Crowd")


@dataclass(frozen=True)
class PronounConfig:
    """Cách chọn và xếp dòng <pronouns> của prompt không nhãn (số liệu: step10b_rule_coverage / step10c_rule_variants).
    max_lines       : trần số dòng xưng hô trong một prompt
    open_presence   : coi nhóm chung chung (Group, Crowd, nhóm < 2 thành viên được nêu tên) và nhân vật chính là CÓ MẶT
                      dù tên không xuất hiện (chỉ để chọn dòng rule; khối <characters> vẫn chỉ gồm người được nhắc tên)
    hero_first      : trong cùng nhóm ưu tiên, cặp có nhân vật chính (người nói hoặc người nghe) xếp trước
    narrator_local  : dòng Narrator (cách người dẫn truyện gọi nhân vật) chỉ cho người được nhắc tên trong chunk
    protagonist     : tên nhân vật chính
    recent_paragraphs: ưu tiên chunk và N đoạn trước khi xét phần còn lại của chương
    confirmed_aliases: nhận diện thêm bí danh SQL đã xác nhận và không mơ hồ
    reorder_only_when_truncated: giữ thứ tự cả chương nếu mọi dòng đều vừa trần"""
    max_lines: int = 32
    open_presence: bool = True
    hero_first: bool = True
    narrator_local: bool = True
    protagonist: str = "Sensei"
    recent_paragraphs: int = 0
    confirmed_aliases: bool = False
    reorder_only_when_truncated: bool = False


DEFAULT = PronounConfig()
LEGACY = PronounConfig(max_lines=16, open_presence=False, hero_first=False, narrator_local=False)  # step10 trước đây
MAX_PRON_LINES = DEFAULT.max_lines       # giữ tên cũ cho các module đọc giá trị này


def set_default(**overrides):
    """Đổi cấu hình mặc định cho cả tiến trình (vd từ stage1_config.json hoặc --max-pron-lines). Trả về cấu hình mới."""
    global DEFAULT, MAX_PRON_LINES
    DEFAULT = replace(DEFAULT, **overrides)
    MAX_PRON_LINES = DEFAULT.max_lines
    return DEFAULT


def config_to_dict(cfg=None):
    """Dạng dict để ghi vào manifest.json của bundle."""
    return asdict(cfg or DEFAULT)


def config_from_dict(d):
    """Dựng lại PronounConfig từ manifest (bỏ qua khoá lạ), để Stage 3 dịch bằng ĐÚNG cấu hình đã train."""
    fields = PronounConfig.__dataclass_fields__
    return PronounConfig(**{k: v for k, v in (d or {}).items() if k in fields})


# ---------------------------------------------------------------- ai CÓ MẶT, chỉ dựa vào văn bản
def classify_aliases(pairs, names, forms):
    """One owner per spelling. Canonical names and glossary take precedence."""
    owners = {}
    for owner, alias in pairs:
        if alias and alias.strip():
            owners.setdefault(alias.strip().casefold(), set()).add(owner)
    terms = {term.casefold() for term in forms}
    canonical = {name.casefold(): cid for name, cid in names.items()}
    safe, ambiguous = {}, {}
    for alias, ids in owners.items():
        if len(ids) != 1:
            ambiguous[alias] = "Nhiều nhân vật"
        elif alias in terms:
            ambiguous[alias] = "Trùng thuật ngữ hoặc biến thể"
        elif alias in canonical:
            if canonical[alias] not in ids:
                ambiguous[alias] = "Trùng tên nhân vật khác"
        elif any(owner not in ids and word_rx(name).search(alias) for name, owner in canonical.items()):
            ambiguous[alias] = "Chứa tên nhân vật khác"
        else:
            safe[alias] = next(iter(ids))
    return safe, ambiguous


def alias_index(w):
    if "_aliases" not in w:
        names = {c["name"]: c["id"] for c in w["chars"].values()}
        forms = (f for g in w["glossary"] for f in (g.get("forms") or [g["src"]]))
        w["_aliases"] = classify_aliases(w.get("confirmed_aliases", ()), names, forms)
    return w["_aliases"]


def present_characters(w, text, use_aliases=False):
    """Danh sách CharacterId theo thứ tự xuất hiện đầu tiên trong văn bản.
    Người: tên xuất hiện nguyên từ trong text. Nhóm (vd 'Arona, Plana'): chỉ khi MỌI thành viên đều có mặt."""
    # Only active inside a single export with a fixed character catalogue.
    cache = w.get("_presence_cache")
    key = (use_aliases, text)
    if cache is not None and key in cache:
        return list(cache[key])
    hits = list(character_mentions(w["chars"].values(), text))
    if use_aliases:
        folded = search_text(text)
        for alias, cid in alias_index(w)[0].items():
            if w["chars"][cid]["kind"] == "person" and may_match(alias, folded):
                match = word_rx(alias).search(text)
                if match:
                    hits.append((match.start(), cid))
    ids = list(dict.fromkeys(i for _, i in sorted(hits)))
    present = set(ids)
    for c in sorted(w["chars"].values(), key=lambda c: c["id"]):
        if c["kind"] == "group":
            members = [n for n in parse_names(c["name"]) if n not in GENERIC_GROUPS]
            if len(members) >= 2 and all(n in w["by_name"] and w["by_name"][n]["id"] in present for n in members):
                ids.append(c["id"])
    if cache is not None:
        if len(cache) >= 8:
            del cache[next(iter(cache))]
        cache[key] = tuple(ids)
    return ids


def open_presence(w, ids, protagonist="Sensei"):
    """Thêm vào CUỐI danh sách 'có mặt': nhóm chung chung và nhân vật chính (nếu chưa có)."""
    ids = list(ids)
    have = set(ids)
    for c in sorted(w["chars"].values(), key=lambda c: c["id"]):
        if c["kind"] != "group" or c["id"] in have:
            continue
        members = [n for n in parse_names(c["name"]) if n not in GENERIC_GROUPS]
        if len(members) < 2:                       # nhóm đủ >= 2 thành viên vẫn theo quy tắc 'mọi thành viên có mặt'
            ids.append(c["id"])
            have.add(c["id"])
    hero = w["by_name"].get(protagonist)
    if hero is not None and hero["id"] not in have:
        ids.append(hero["id"])
    return ids


def build_context_unlabeled(w, chunk, scope_text="", cfg=None):
    """Trả về (ctx, truncated). KHÔNG đụng tới nhãn của đoạn, chỉ dùng chunk[i]['source'] và vị trí.
    scope_text: văn bản NGOÀI chunk (chunk trước / cả chương) dùng thêm để nhận ra ai có mặt.
    Văn bản của chính chunk đứng trước, nên nhân vật được nhắc trong chunk luôn xếp trước.
    cfg: PronounConfig (mặc định DEFAULT)."""
    cfg = cfg or DEFAULT
    text = "\n".join(p["source"] for p in chunk)
    pstart, pend = chunk[0]["pos"], chunk[-1]["pos"] + 1
    named = present_characters(w, text + ("\n" + scope_text if scope_text else ""), cfg.confirmed_aliases)
    ids = open_presence(w, named, cfg.protagonist) if cfg.open_presence else named
    order = {cid: n for n, cid in enumerate(ids)}
    idset = set(ids)
    hero = w["by_name"].get(cfg.protagonist)
    hero_id = hero["id"] if hero else None

    persons, groups = [], []
    for cid in named:                                      # <characters>: chỉ người/nhóm được nhắc tên
        c = w["chars"][cid]
        gender = GENDER_VI.get(c["gender"] or "", "?")
        if c["kind"] == "group":
            members = [n for n in parse_names(c["name"]) if n not in GENERIC_GROUPS]
            groups.append(dict(name=c["name"], gender=gender, note="gồm " + " + ".join(members)))
        else:
            persons.append(dict(name=c["name"], gender=gender, note=c["style"] or None))

    # Mỗi dòng có một khoá sắp xếp: dòng liên quan TRỰC TIẾP tới chunk (rel=0) đứng trước dòng chỉ liên quan
    # tới nhân vật được nhắc ở phần mang sang (rel=1). Nếu phải cắt bớt (max_lines) thì cắt cuối danh sách trước.
    def pair_priority(spk, lst):
        if cfg.hero_first:
            return 0 if (hero_id is not None and hero_id in (spk, lst)) else 1
        return 0

    local = set(present_characters(w, text, cfg.confirmed_aliases))               # có mặt NGAY TRONG chunk
    items = []
    for cid in ids:                                        # (a) người dẫn truyện gọi nhân vật
        c = w["chars"][cid]
        if c["kind"] == "person" and c["third"]:
            if cfg.narrator_local and cid not in local:
                continue
            items.append(((0 if cid in local else 1, 0, order[cid], -1, "", False, "", 0),
                          dict(speaker="Narrator", listener=c["name"], mode="narration", state="-", refer=c["third"])))
    for (spk, mode), rs in w["rules"].items():             # (b) rule giữa các nhân vật có mặt, còn hiệu lực trong chunk
        if spk not in idset:
            continue
        for r in rs:
            if not has_pronouns(r):
                continue
            if r["listener"] is not None and r["listener"] not in idset:
                continue
            if r["start"] < pend and (r["end"] is None or r["end"] > pstart):
                rel = 0 if (spk in local and (r["listener"] is None or r["listener"] in local)) else 1
                key = (rel, 1, pair_priority(spk, r["listener"]), order[spk], order.get(r["listener"], -1),
                       mode, r["state"] != "*", r["state"], r["id"])
                items.append((key, dict(speaker=w["chars"][spk]["name"],
                                        listener=w["chars"][r["listener"]]["name"] if r["listener"] is not None else NO_LISTENER,
                                        mode=mode, state=r["state"], self=r["self"], address=r["address"], refer=r["refer"])))
    items.sort(key=lambda x: x[0])
    lines = [d for _, d in items]
    should_reorder = not cfg.reorder_only_when_truncated or len(lines) > cfg.max_lines
    if cfg.recent_paragraphs and scope_text and should_reorder:
        chapter = w.get("paras", {}).get(chunk[0]["chapter"], ())
        a, b = chunk[0]["para"], chunk[-1]["para"]
        # A narrower Stage 3 scope must never be widened.
        if scope_text == "\n".join(p["source"] for p in chapter if not a <= p["para"] <= b):
            prior = [p["source"] for p in chapter if p["para"] < a]
            near = "\n".join(prior[-cfg.recent_paragraphs:])
            preferred = build_context_unlabeled(w, chunk, near, replace(
                cfg, recent_paragraphs=0, max_lines=len(lines)))[0]["pronouns"]
            # Keep only eligible chapter rules, including repeated records.
            rank = {tuple(row.items()): i for i, row in enumerate(preferred)}
            lines.sort(key=lambda row: rank.get(tuple(row.items()), len(preferred)))
    truncated = max(0, len(lines) - cfg.max_lines)
    lines = lines[:cfg.max_lines]

    gloss = glossary_for(w["glossary"], text)

    ctx = dict(style_guide=w["style_guide"], scene={}, characters=persons + groups,
               pronouns=lines, glossary=gloss, facts=[])
    return ctx, truncated


def known_person_names(w):
    """Tên các nhân vật (người) của sách: đầu vào của para_mode.guess_mode, giống danh sách align_clean dùng khi nhập chương."""
    return [c["name"] for c in w["chars"].values() if c["kind"] == "person"]


def para_records_unlabeled(chunk, w):
    """Cùng định dạng template, nhưng người nói / người nghe / trạng thái để trống (None). mode KHÔNG lấy từ nhãn mà được
    đoán từ văn bản bằng para_mode.guess_mode, đúng như lúc dịch chương mới, nên train và dịch khớp nhau."""
    known = known_person_names(w)
    return [dict(id=f"P{i}", para=p["para"], mode=PM.guess_mode(p["source"], known), speaker=None, listener=None,
                 state=None, text=p["source"])
            for i, p in enumerate(chunk, start=1)]


def render_unlabeled(w, chunk, with_target=False, scope_text="", cfg=None):
    ctx, truncated = build_context_unlabeled(w, chunk, scope_text, cfg)
    target = [p["target"] or "" for p in chunk] if with_target else None
    msgs = PT.build_messages(ctx, para_records_unlabeled(chunk, w), prev=None, examples=None, target=target)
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


def invisible_labeled_people(w, chunk, scope_text="", cfg=None):
    """Nhân vật xuất hiện trong NHÃN (người nói/nghe) nhưng không được coi là có mặt, tức là thông tin mà kiểu không nhãn
    không thể biết. 'Có mặt' tính theo cfg (mặc định DEFAULT): nhóm chung chung và nhân vật chính được tính là có mặt."""
    cfg = cfg or DEFAULT
    named = present_characters(w, "\n".join(p["source"] for p in chunk) + ("\n" + scope_text if scope_text else ""), cfg.confirmed_aliases)
    present = set(open_presence(w, named, cfg.protagonist)) if cfg.open_presence else set(named)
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
                print(f"\n! đã cắt bớt {truncated} dòng xưng hô (vượt {DEFAULT.max_lines})")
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
