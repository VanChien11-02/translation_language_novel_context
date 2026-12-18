"""Bước 11: hai khối tham khảo còn lại của prompt: <prev> và <examples>.
Chỉ ĐỌC từ DB, không ghi gì. Cần step9_context.py, step10_unlabeled.py, prompt_template.py cùng thư mục.

  <prev>      2 đoạn NGAY TRƯỚC chunk (EN + bản dịch VI) để giữ mạch văn. Chỉ để tham khảo, không dịch lại.
              Kiểu có nhãn: không lấy qua đầu cảnh. Kiểu không nhãn: không biết cảnh nên chỉ không lấy ở đầu chương.
  <examples>  tối đa 2 câu thoại ĐÃ DUYỆT từ phần truyện TRƯỚC chunk (EN + VI) làm tiền lệ về xưng hô / giọng nói.
              Kiểu có nhãn: chọn theo (người nói, người nghe, state) của chunk, như code gốc.
              Kiểu không nhãn: chọn theo nhân vật CÓ MẶT (nhận ra từ văn bản), ưu tiên các cặp khác nhau.
Quy tắc an toàn: ví dụ và prev luôn nằm trước chunk, KHÔNG BAO GIỜ lấy từ phía sau (tránh lộ đáp án).

Dùng thử:
  python step11_prev_examples.py --show 2 4                       # kiểu có nhãn, đủ prev + examples
  python step11_prev_examples.py --show 2 4 --unlabeled           # kiểu không nhãn (scope mặc định: chapter)
  python step11_prev_examples.py --show 2 4 --unlabeled --target  # thêm bản dịch gold (như lúc train)
  python step11_prev_examples.py --show 2 4 --no-prev --no-examples
  python step11_prev_examples.py --stats"""
import argparse
from bisect import bisect_left
from hashlib import sha256
from collections import Counter

from step3_import_db import BOOK_KEY, get_book_id
from step7_chunking import chunk_paras
from step9_context import PT, build_context, load_world, para_records
from step10_unlabeled import (SCOPES, build_context_unlabeled, leaks_labels, para_records_unlabeled,
                              present_characters, scope_texts, scrubbed)

PREV_COUNT = 2         # số đoạn trước chunk đưa vào <prev>
MAX_EXAMPLES = 2
EXAMPLE_ROTATION_WINDOW = 24
MAX_EXAMPLE_CHARS = 300    # ví dụ quá dài chiếm chỗ vô ích
MIN_EXAMPLE_CHARS = 15     # ví dụ quá ngắn ("Ehehe.") không cho thấy gì về xưng hô
DEFAULT_SCOPE = "chapter"  # phạm vi 'ai có mặt' cho kiểu không nhãn (chọn từ --stats của bước 10)


def blank(t):
    return t is None or not str(t).strip()


def prev_ok(p):
    """Đoạn có dùng làm <prev> được không: có bản dịch, không phải đoạn '(gộp ...)', không căn kém (low/none).
    Đoạn từ chương nhập bằng step13 có p['align']; chương gán nhãn tay thì align = None và luôn được chấp nhận."""
    return (not blank(p["target"]) and not str(p["target"]).startswith("(gộp")
            and p.get("align") not in ("low", "none")
            and (p.get("conf") or "merge_2src_1tgt" not in (p.get("flags") or "")))


# ---------------------------------------------------------------- <prev>
def build_prev(w, chunk, ignore_breaks=False):
    """Trả về {'source': [...], 'target': [...]} hoặc None."""
    ch, p0 = chunk[0]["chapter"], chunk[0]["para"]
    if p0 <= 1 or (chunk[0]["brk"] and not ignore_breaks):
        return None                                     # đầu chương hoặc đầu cảnh: không có gì để nối
    by = {p["para"]: p for p in w["paras"][ch]}
    got, j = [], p0 - 1
    while j >= 1 and len(got) < PREV_COUNT and j in by:
        got.append(by[j])
        if by[j]["brk"] and not ignore_breaks:          # không đi ngược qua đầu cảnh
            break
        j -= 1
    got.reverse()
    if not got or not all(prev_ok(p) for p in got):
        return None
    return {"source": [p["source"] for p in got], "target": [p["target"] for p in got]}


# ---------------------------------------------------------------- <examples>
def example_pool(w):
    """Mọi câu thoại đủ điều kiện làm ví dụ, sắp theo vị trí tăng dần: [(pos, đoạn)]. Tính một lần."""
    if "_pool" not in w:
        pool = []
        for ch in sorted(w["paras"]):
            for p in w["paras"][ch]:
                if (p["mode"] == "speech" and p["conf"] and p["spk_id"] is not None and not blank(p["target"])
                    and MIN_EXAMPLE_CHARS <= len(p["source"]) <= MAX_EXAMPLE_CHARS):
                    pool.append((p["pos"], p))
        w["_pool"] = pool
    return w["_pool"]


def earlier(w, start):
    """Các đoạn đủ điều kiện nằm TRƯỚC (start - 2), mới nhất trước. Cách 2 đoạn để không trùng <prev>."""
    pool = example_pool(w)
    cut = bisect_left([x[0] for x in pool], start - 2)
    return [p for _, p in reversed(pool[:cut])]


def take(cands, k, distinct=False):
    """Lấy k ứng viên đầu. distinct=True: ưu tiên các cặp (người nói, người nghe) khác nhau."""
    if not distinct:
        return cands[:k]
    chosen, pairs = [], set()
    for p in cands:
        pair = (p["spk_id"], p["lst_id"])
        if pair not in pairs and len(chosen) < k:
            chosen.append(p)
            pairs.add(pair)
            if len(chosen) == k:
                return chosen
    for p in cands:
        if len(chosen) >= k:
            break
        if p not in chosen:
            chosen.append(p)
    return chosen


def pick_examples_labeled(w, chunk, k=MAX_EXAMPLES):
    """Như code gốc: khớp (người nói, người nghe, state) rồi đến (người nói, người nghe)."""
    keys = [(p["spk_id"], p["lst_id"], p["state"]) for p in chunk if p["mode"] == "speech" and p["spk_id"]]
    if not keys:
        return []
    cands = earlier(w, chunk[0]["pos"])
    chosen = []
    for level in (3, 2):
        for p in cands:
            if len(chosen) >= k:
                break
            if p in chosen:
                continue
            if any(p["spk_id"] == ks and p["lst_id"] == kl and (level == 2 or p["state"] == kt) for ks, kl, kt in keys):
                chosen.append(p)
    return chosen


def pick_examples_unlabeled(w, chunk, scope_text="", k=MAX_EXAMPLES):
    """CHỈ dùng văn bản của chunk để biết ai có mặt; nhãn của chính các ví dụ (đã duyệt trong DB) thì được dùng."""
    text = "\n".join(p["source"] for p in chunk) + ("\n" + scope_text if scope_text else "")
    present = set(present_characters(w, text))
    cands = earlier(w, chunk[0]["pos"])
    both = [p for p in cands if p["spk_id"] in present and p["lst_id"] in present]
    if w.get("_example_selection") == "diverse":
        start = chunk[0]["pos"]

        def rotate(pool):
            return sorted(pool[:EXAMPLE_ROTATION_WINDOW],
                          key=lambda p: sha256(f"{start}:{p['pos']}".encode()).digest())

        if len(both) >= k:
            return take(rotate(both), k, distinct=True)
        only_spk = [p for p in cands if p["spk_id"] in present and p["lst_id"] not in present]
        return both + take(rotate(only_spk), k - len(both), distinct=True)
    if len(both) >= k:
        return take(both, k, distinct=True)
    only_spk = [p for p in cands if p["spk_id"] in present and p["lst_id"] not in present]
    return take(both + only_spk, k, distinct=True)


def as_examples(paras):
    return [{"source": p["source"], "target": p["target"]} for p in sorted(paras, key=lambda p: p["pos"])] or None


# ---------------------------------------------------------------- lắp prompt đầy đủ
def render_full(w, chunk, labeled=True, with_target=False, scope_text="", use_prev=True, use_examples=True, cfg=None):
    """Trả về (msgs, ctx, extra) với extra = {'prev':..., 'examples': [đoạn ví dụ]}."""
    if labeled:
        ctx, _ = build_context(w, chunk)
        paras = para_records(chunk)
        ex = pick_examples_labeled(w, chunk) if use_examples else []
    else:
        ctx, _ = build_context_unlabeled(w, chunk, scope_text, cfg=cfg)
        paras = para_records_unlabeled(chunk, w)
        ex = pick_examples_unlabeled(w, chunk, scope_text) if use_examples else []
    prev = build_prev(w, chunk, ignore_breaks=not labeled) if use_prev else None
    target = [p["target"] or "" for p in chunk] if with_target else None
    msgs = PT.build_messages(ctx, paras, prev=prev, examples=as_examples(ex), target=target)
    return msgs, ctx, dict(prev=prev, examples=ex)


def leaks_full(w, chunk, scope_text=""):
    """Kiểu không nhãn + prev + examples có lén dùng nhãn của chunk không?"""
    a = render_full(w, chunk, False, scope_text=scope_text)[0][1]["content"]
    b = render_full(w, scrubbed(chunk), False, scope_text=scope_text)[0][1]["content"]
    return a != b


# ---------------------------------------------------------------- CLI
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--show", nargs=2, type=int, metavar=("CHAPTER", "CHUNK_INDEX"))
    ap.add_argument("--unlabeled", action="store_true", help="kiểu không nhãn (mặc định: có nhãn)")
    ap.add_argument("--scope", choices=SCOPES, default=DEFAULT_SCOPE)
    ap.add_argument("--target", action="store_true")
    ap.add_argument("--no-prev", action="store_true")
    ap.add_argument("--no-examples", action="store_true")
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
            chunks = chunk_paras(w["paras"][ch])
            chunk, st = chunks[idx], scope_texts(chunks, args.scope)[idx]
            msgs, ctx, extra = render_full(w, chunk, not args.unlabeled, args.target, st,
                                           not args.no_prev, not args.no_examples)
            for m in msgs:
                print(f"\n######## role: {m['role']} ########")
                print(m["content"])
            print("\n" + "=" * 70)
            print(f"Chương {ch} chunk #{idx} ({'không nhãn, scope=' + args.scope if args.unlabeled else 'có nhãn'}): "
                  f"prev {'có' if extra['prev'] else 'không'} | ví dụ {len(extra['examples'])} "
                  f"{[(e['chapter'], e['para']) for e in extra['examples']]} | prompt {len(msgs[1]['content'])} ký tự")
        else:
            print(f"{'kiểu':<11}{'chunk':>6}{'có prev':>9}{'có ví dụ':>10}{'ví dụ TB':>10}{'prompt TB':>11}"
                  f"{'lớn nhất':>10}{'+đáp án max':>13}{'ví dụ phía sau':>16}{'rò nhãn':>9}")
            for labeled in (True, False):
                n = has_prev = has_ex = n_ex = future = leaks = 0
                lens, tot = [], []
                for ch in sorted(w["paras"]):
                    chunks = chunk_paras(w["paras"][ch])
                    for chunk, st in zip(chunks, scope_texts(chunks, DEFAULT_SCOPE)):
                        n += 1
                        msgs, _, extra = render_full(w, chunk, labeled, True, st)
                        has_prev += 1 if extra["prev"] else 0
                        has_ex += 1 if extra["examples"] else 0
                        n_ex += len(extra["examples"])
                        future += sum(1 for e in extra["examples"] if e["pos"] >= chunk[0]["pos"] - 2)
                        lens.append(len(msgs[1]["content"]))
                        tot.append(len(msgs[1]["content"]) + len(msgs[2]["content"]))
                        if not labeled:
                            leaks += leaks_full(w, chunk, st)
                print(f"{'có nhãn' if labeled else 'không nhãn':<11}{n:>6}{has_prev:>9}{has_ex:>10}"
                      f"{n_ex / n:>10.2f}{sum(lens) // n:>11}{max(lens):>10}{max(tot):>13}{future:>16}"
                      f"{('-' if labeled else leaks):>9}")
            print("\n'ví dụ phía sau' và 'rò nhãn' phải bằng 0. Độ dài tính bằng ký tự (chưa đo token).")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
