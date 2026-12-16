"""Bước 10c: so sánh các BIẾN THỂ cách chọn dòng <pronouns> cho prompt không nhãn. Chỉ ĐỌC từ DB, không ghi gì.
Đặt cùng thư mục với step10b_rule_coverage.py (src/STAGE1_PREPARE_DATA_TRAIN/steps).

Chưa sửa step10. Mỗi biến thể là một cách dựng danh sách dòng xưng hô; công cụ đo xem biến thể nào đưa ĐÚNG dòng
rule vào prompt cho nhiều câu thoại hơn, với cùng chi phí (số dòng / số ký tự).

Hai trục thay đổi so với step10 (giả thuyết rút ra từ kết quả step10b):
  presence  first | open     open  = coi là có mặt: (1) nhóm chung chung (Group, Crowd, nhóm có < 2 thành viên được
                              nêu tên, vd 'Arius Squad kids') và (2) nhân vật chính (Sensei), kể cả khi tên không xuất hiện
  order     first | recent   recent = trong nhóm 'có mặt ngoài chunk', người được nhắc GẦN chunk nhất xếp trước
                              (step10 xếp theo lần nhắc ĐẦU TIÊN trong văn bản)
  pair      none | hero | prior   thứ tự giữa các dòng rule cùng nhóm 'local/ngoài chunk':
                              hero  = cặp có Sensei (người nói hoặc người nghe) xếp trước
                              prior = cặp hay xuất hiện trong CÁC CHƯƠNG KHÁC (bỏ chính chương đang xét) xếp trước
  narr      all | local            dòng Narrator (cách người dẫn truyện gọi nhân vật): all = như step10
                              (mọi người có mặt, xếp TRƯỚC mọi dòng rule); local = chỉ người được nhắc tên trong chunk
Biến thể: base (= step10), open, recent, open+recent, narr_local, hero, prior, open+prior, combo, open+hero.
Nhóm cũ (base..open+recent) giữ nguyên để so sánh với kết quả đã có; nhóm mới cộng dồn từng bước:
  narr_local = base + narr local | hero = narr_local + pair hero | prior = narr_local + pair prior
  open+prior = prior + open      | combo = open+prior + order recent | open+hero = hero + open

CHỐT AN TOÀN: trước khi so sánh, base phải cho danh sách dòng y hệt step10 (LEGACY) và open+hero y hệt step10 (DEFAULT)
trên MỌI chunk; nếu lệch thì dừng.

Chi phí tính bằng SỐ DÒNG (trần) hoặc SỐ KÝ TỰ (ngân sách, thay cho số dòng cố định). Ký tự chỉ là thước đo gần đúng
của token; số token thật do step12 đo khi export.

Dùng thử:
  python step10c_rule_variants.py --chapters 1-10
  python step10c_rule_variants.py --scopes chapter window:12 --caps 12 16 20 --budgets 900 1200 1500
  python step10c_rule_variants.py --detail open+recent --detail-scope chapter --cap 16 --worst 15
"""
import argparse
import bisect
import os
import sys
from collections import Counter, defaultdict
from dataclasses import replace

_STAGE1_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _STAGE1_DIR not in sys.path:
    sys.path.insert(0, _STAGE1_DIR)

from steps import step10_unlabeled as S10
from steps import step10b_rule_coverage as B
from steps.step3_import_db import BOOK_KEY, get_book_id
from steps.step7_chunking import chunk_paras
from steps.step9_context import NO_LISTENER, PT, load_world, parse_names, word_rx

PROTAGONIST = "Sensei"
FAR = 10 ** 9
VARIANTS = {                      # tên -> (presence mở, kiểu xếp người, kiểu xếp cặp, dòng Narrator)
    "base": (False, "first", "none", "all"),
    "open": (True, "first", "none", "all"),
    "recent": (False, "recent", "none", "all"),
    "open+recent": (True, "recent", "none", "all"),
    "narr_local": (False, "first", "none", "local"),
    "hero": (False, "first", "hero", "local"),
    "prior": (False, "first", "prior", "local"),
    "open+prior": (True, "first", "prior", "local"),
    "combo": (True, "recent", "prior", "local"),
    "open+hero": (True, "first", "hero", "local"),
}
DEFAULT_SCOPES = ("chapter", "prev", "window:12")
DEFAULT_CAPS = (12, 16, 20, 24)
DEFAULT_BUDGETS = (900, 1200, 1500, 2000)


# ---------------------------------------------------------------- paragraph trong phạm vi + khoảng cách tới chunk
def scope_items(chunks, index, i, spec):
    """[(khoảng cách, chỉ số đoạn trong chương)] theo thứ tự thời gian, cho các đoạn NGOÀI chunk i thuộc phạm vi spec.
    Khoảng cách = số đoạn giữa đoạn đó và chunk (1 = ngay sát)."""
    chunk = chunks[i]
    s, e = index[chunk[0]["pos"]], index[chunk[-1]["pos"]]
    kind, n = B.parse_scope(spec)
    if kind == "chunk":
        return []
    if kind == "prev":
        return [(s - index[p["pos"]], index[p["pos"]]) for p in chunks[i - 1]] if i > 0 else []
    if kind == "window":
        return [(s - j, j) for j in range(max(0, s - n), s)]
    return [((s - j) if j < s else (j - e), j) for j in range(len(index)) if j < s or j > e]   # chapter


def mention_sets(w, paras):
    """Với mỗi đoạn: tập CharacterId (người) được nhắc tên nguyên từ trong đoạn đó."""
    people = [c for c in w["chars"].values() if c["kind"] == "person"]
    rx = {c["id"]: word_rx(c["name"]) for c in people}
    return [{cid for cid, r in rx.items() if r.search(p["source"])} for p in paras]


def nearest_mentions(items, mentions):
    near = {}
    for dist, j in items:
        for cid in mentions[j]:
            if dist < near.get(cid, FAR):
                near[cid] = dist
    return near


# ---------------------------------------------------------------- presence / order
def open_presence(w, ids):
    """Thêm vào cuối danh sách 'có mặt': nhóm chung chung và nhân vật chính (dùng đúng hàm của step10)."""
    return S10.open_presence(w, ids, PROTAGONIST)


def rank_order(ids, local, near, mode):
    base = {cid: n for n, cid in enumerate(ids)}
    if mode == "first":
        return base
    key = lambda cid: (0, 0, base[cid]) if cid in local else (1, near.get(cid, FAR), base[cid])
    return {cid: n for n, cid in enumerate(sorted(ids, key=key))}


def pair_counts_by_chapter(w):
    """{chương: Counter[(speaker_id, listener_id)]} trên các câu thoại đã xác nhận nhãn."""
    out = {}
    for ch, paras in w["paras"].items():
        c = Counter()
        for p in paras:
            if p["conf"] and p["mode"] in ("speech", "thought") and p["spk_id"] is not None:
                c[(p["spk_id"], p["lst_id"])] += 1
        out[ch] = c
    return out


def prior_excluding(by_chapter, total, ch):
    """Tần suất cặp từ MỌI chương khác chương ch (để đo công bằng, không dùng nhãn của chính chương đang xét)."""
    return total - by_chapter.get(ch, Counter())


def build_lines(w, chunk, scope_text, near, open_ids=False, order_mode="first", pair_mode="none",
                narr_mode="all", prior=None):
    """Toàn bộ dòng xưng hô (chưa cắt trần) theo thứ tự ưu tiên.
    Với (False, 'first', 'none', 'all') phải trùng step10 từng dòng."""
    text = "\n".join(p["source"] for p in chunk)
    pstart, pend = chunk[0]["pos"], chunk[-1]["pos"] + 1
    ids = S10.present_characters(w, text + ("\n" + scope_text if scope_text else ""))
    local = set(S10.present_characters(w, text))
    if open_ids:
        ids = open_presence(w, ids)
    order = rank_order(ids, local, near, order_mode)
    idset = set(ids)
    hero = w["by_name"].get(PROTAGONIST)
    hero_id = hero["id"] if hero else None

    def pair_priority(spk, lst):
        if pair_mode == "hero":
            return 0 if (hero_id is not None and hero_id in (spk, lst)) else 1
        if pair_mode == "prior":
            return -(prior or {}).get((spk, lst), 0)
        return 0

    items = []
    for cid in ids:
        c = w["chars"][cid]
        if c["kind"] == "person" and c["third"]:
            if narr_mode == "local" and cid not in local:
                continue
            items.append(((0 if cid in local else 1, 0, order[cid], -1, "", False, "", 0),
                          dict(speaker="Narrator", listener=c["name"], mode="narration", state="-", refer=c["third"])))
    for (spk, mode), rs in w["rules"].items():
        if spk not in idset:
            continue
        for r in rs:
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
    return [d for _, d in items]


def cumulative_chars(lines):
    """cum[i] = số ký tự của i+1 dòng đầu khi đưa vào prompt (mỗi dòng + 1 ký tự xuống dòng)."""
    out, total = [], 0
    for ln in lines:
        total += len(PT._pronoun_line(ln)) + 1
        out.append(total)
    return out


# ---------------------------------------------------------------- chốt an toàn
def _compare_with_step10(w, chapters, spec, label, mine_fn, ref_fn):
    """So danh sách dòng của biến thể (mine_fn) với step10 (ref_fn) trên MỌI chunk; lệch thì dừng."""
    for ch in chapters:
        paras = w["paras"].get(ch, [])
        if not paras:
            continue
        chunks = chunk_paras(paras)
        index = {p["pos"]: i for i, p in enumerate(paras)}
        mentions = mention_sets(w, paras)
        for i, chunk in enumerate(chunks):
            items = scope_items(chunks, index, i, spec)
            mine_text = "\n".join(paras[j]["source"] for _, j in items)
            mine = mine_fn(chunk, mine_text, nearest_mentions(items, mentions))
            ref = ref_fn(chunk, B.scope_texts(paras, chunks, spec)[i])
            if mine != ref:
                diff = next((k for k, (a, b) in enumerate(zip(mine, ref)) if a != b), min(len(mine), len(ref)))
                raise RuntimeError(f"{label} KHÁC step10: chương {ch} chunk #{i} (đoạn {chunk[0]['para']}-{chunk[-1]['para']}), "
                                   f"phạm vi {spec}, lệch từ dòng {diff} ({len(mine)} dòng so với {len(ref)}). Dừng.")


def guard_baseline(w, chapters, spec, lines_fn=None):
    """Biến thể base phải trùng step10 (cấu hình LEGACY) trên mọi chunk, nếu không thì dừng (RuntimeError).
    lines_fn được chọn lúc gọi (mặc định: build_lines hiện hành) để chốt kiểm đúng hàm đang dùng để đo."""
    lines_fn = lines_fn or build_lines
    _compare_with_step10(w, chapters, spec, "base",
                         lambda chunk, text, near: lines_fn(w, chunk, text, near, False, "first"),
                         lambda chunk, st: B.full_lines(w, chunk, st))


def guard_production(w, chapters, spec):
    """Cấu hình DEFAULT của step10 phải trùng biến thể open+hero đã đo. Bỏ qua nếu DEFAULT đã đổi sang cấu hình khác."""
    cfg = S10.DEFAULT
    if (cfg.open_presence, cfg.hero_first, cfg.narrator_local, cfg.protagonist) != (True, True, True, PROTAGONIST):
        return
    unlimited = replace(cfg, max_lines=B.UNLIMITED)
    _compare_with_step10(w, chapters, spec, "open+hero (DEFAULT)",
                         lambda chunk, text, near: build_lines(w, chunk, text, near, True, "first", "hero", "local"),
                         lambda chunk, st: S10.build_context_unlabeled(w, chunk, st, unlimited)[0]["pronouns"])


# ---------------------------------------------------------------- chạy nhiều biến thể
def evaluate_variants(w, chapters, spec, variants=tuple(VARIANTS), only_confirmed=True, guard=True):
    if guard:
        guard_baseline(w, chapters, spec)
        guard_production(w, chapters, spec)
    out = {v: dict(spec=spec, variant=v, records=[], line_counts=[], chunk_cums=[], missing=[], skipped=0)
           for v in variants}
    by_chapter = pair_counts_by_chapter(w)
    total = sum(by_chapter.values(), Counter())
    for ch in chapters:
        paras = w["paras"].get(ch, [])
        if not paras:
            continue
        chunks = chunk_paras(paras)
        index = {p["pos"]: i for i, p in enumerate(paras)}
        mentions = mention_sets(w, paras)
        prior = prior_excluding(by_chapter, total, ch)
        for i, chunk in enumerate(chunks):
            items = scope_items(chunks, index, i, spec)
            text = "\n".join(paras[j]["source"] for _, j in items)
            near = nearest_mentions(items, mentions)
            golds, miss, skip = B.gold_dialogue(w, chunk, only_confirmed)
            for v in variants:
                open_ids, order_mode, pair_mode, narr_mode = VARIANTS[v]
                lines = build_lines(w, chunk, text, near, open_ids, order_mode, pair_mode, narr_mode, prior)
                cum = cumulative_chars(lines)
                r = out[v]
                r["line_counts"].append(len(lines))
                r["chunk_cums"].append(cum)
                r["missing"] += miss
                r["skipped"] += skip
                for g in golds:
                    idx = B.locate(lines, g)
                    r["records"].append({**g, "idx": idx,
                                         "cum": {k: (cum[x] if x is not None else None) for k, x in idx.items()}})
    return out


# ---------------------------------------------------------------- thước đo theo ngân sách ký tự
def coverage_budget(records, level, budget):
    if not records:
        return None
    return sum(1 for r in records if r["cum"][level] is not None and r["cum"][level] <= budget) / len(records)


def avg_chars_at_cap(chunk_cums, cap):
    vals = [c[min(cap, len(c)) - 1] if c else 0 for c in chunk_cums]
    return sum(vals) / len(vals)


def avg_use_at_budget(chunk_cums, budget):
    """(số ký tự TB thực dùng, số dòng TB) khi lấy các dòng đầu cho tới khi chạm ngân sách."""
    chars, lines = [], []
    for c in chunk_cums:
        k = bisect.bisect_right(c, budget)
        chars.append(c[k - 1] if k else 0)
        lines.append(k)
    return sum(chars) / len(chars), sum(lines) / len(lines)


# ---------------------------------------------------------------- in báo cáo
def cell(p, extra):
    return f"{'   -  ' if p is None else f'{100 * p:5.1f}%'} ({extra})"


def print_scope(results, caps, budgets, ref_cap):
    any_r = next(iter(results.values()))
    n = len(any_r["records"])
    print("\n" + "=" * 78)
    print(f"Phạm vi: {any_r['spec']} | câu thoại tính độ phủ: {n} | chưa có rule (không tính): {len(any_r['missing'])}")
    if not n:
        print("Không có câu thoại nào để đo.")
        return
    print("\nA. Độ phủ chính xác theo TRẦN SỐ DÒNG  (trong ngoặc: ký tự TB của khối <pronouns>)")
    print(f"{'biến thể':<14}" + "".join(f"{'@' + str(c):>16}" for c in caps) + f"{'@∞':>16}")
    for v, r in results.items():
        row = f"{v:<14}"
        for c in list(caps) + [B.UNLIMITED]:
            chars = avg_chars_at_cap(r["chunk_cums"], c)
            text = cell(B.coverage(r["records"], "exact", c), "%.0fc" % chars)
            row += f"{text:>16}"
        print(row)

    print("\nB. Độ phủ chính xác theo NGÂN SÁCH KÝ TỰ  (trong ngoặc: số dòng TB thực dùng)")
    print(f"{'biến thể':<14}" + "".join(f"{'<=' + str(b) + 'c':>16}" for b in budgets))
    for v, r in results.items():
        row = f"{v:<14}"
        for b in budgets:
            _, nl = avg_use_at_budget(r["chunk_cums"], b)
            text = cell(coverage_budget(r["records"], "exact", b), "%.1fd" % nl)
            row += f"{text:>16}"
        print(row)

    print(f"\nC. Tại trần {ref_cap} dòng: lý do mất  (cắt / người nói vắng / người nghe vắng / khác)")
    for v, r in results.items():
        rc = B.reason_counts(r["records"], ref_cap)
        print(f"{v:<14}{rc['cut']:>5} / {rc['speaker_absent']:>4} / {rc['listener_absent']:>4} / {rc['other']:>3}")
    print_pron_table(results, caps)


def print_pron_table(results, caps):
    print("\nD. Độ phủ theo CẶP ĐẠI TỪ: có dòng nào cùng (mode, tự xưng, gọi, nhắc đến) trong khối, bất kể ai nói")
    print(f"{'biến thể':<14}" + "".join(f"{'@' + str(c):>9}" for c in caps) + f"{'@∞':>9}")
    for v, r in results.items():
        row = f"{v:<14}"
        for c in list(caps) + [B.UNLIMITED]:
            row += f"{B.pct(B.coverage(r['records'], 'pron', c)):>9}"
        print(row)


# ---------------------------------------------------------------- CLI
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--chapters", help="vd 1-10 (mặc định: mọi chương có thoại đã xác nhận)")
    ap.add_argument("--scopes", nargs="+", default=list(DEFAULT_SCOPES))
    ap.add_argument("--variants", nargs="+", default=list(VARIANTS), choices=list(VARIANTS))
    ap.add_argument("--caps", nargs="+", type=int, default=list(DEFAULT_CAPS))
    ap.add_argument("--budgets", nargs="+", type=int, default=list(DEFAULT_BUDGETS))
    ap.add_argument("--cap", type=int, default=S10.DEFAULT.max_lines, help="trần dùng cho bảng C và --worst")
    ap.add_argument("--detail", choices=list(VARIANTS), help="biến thể dùng cho --worst")
    ap.add_argument("--detail-scope", help="phạm vi dùng cho --worst (mặc định: phạm vi đầu tiên)")
    ap.add_argument("--worst", type=int, default=0, metavar="N")
    ap.add_argument("--include-unconfirmed", action="store_true")
    args = ap.parse_args()
    for s in args.scopes + ([args.detail_scope] if args.detail_scope else []):
        B.parse_scope(s)
    if "base" not in args.variants:
        args.variants = ["base"] + args.variants

    from steps.step2_check_db import get_conn
    conn = get_conn()
    try:
        cur = conn.cursor()
        w = load_world(cur, get_book_id(cur, BOOK_KEY))
    finally:
        conn.close()

    chapters = B.parse_chapters(args.chapters) if args.chapters else B.auto_chapters(w)
    print(f"Chương: {chapters[0]}..{chapters[-1]} ({len(chapters)} chương) | biến thể: {', '.join(args.variants)}")
    print("Chốt an toàn: base == step10 (LEGACY) và open+hero == step10 (DEFAULT) trên mọi chunk ...")
    all_res = {}
    for s in args.scopes:
        all_res[s] = evaluate_variants(w, chapters, s, args.variants, not args.include_unconfirmed)
    print("OK (hai chốt đều trùng step10 ở mọi phạm vi).")
    for s in args.scopes:
        print_scope(all_res[s], args.caps, args.budgets, args.cap)
    if args.worst:
        spec = args.detail_scope or args.scopes[0]
        var = args.detail or "combo"
        res = all_res.get(spec) or evaluate_variants(w, chapters, spec, [var], not args.include_unconfirmed)
        print(f"\n(chi tiết cho biến thể {var})")
        B.print_worst(res[var], args.cap, args.worst)


if __name__ == "__main__":
    main()
