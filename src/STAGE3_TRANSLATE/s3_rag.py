"""s3_rag.py - chính sách RAG riêng cho Stage 3 (chọn <examples>, lọc <glossary> và <pronouns>), mặc định TẮT.

Vì sao có module này (đọc code Stage 1, xem STAGE3_RAG_AUDIT):
  - step11.pick_examples_unlabeled tính 'ai có mặt' trên văn bản CẢ CHƯƠNG rồi lấy 2 ví dụ MỚI NHẤT khớp điều kiện đó.
    Điều kiện giống nhau ở mọi chunk nên mọi chunk nhận cùng 2 ví dụ (RAG-04).
  - step10 chọn glossary chỉ bằng regex trên văn bản chunk, không xét người nói; ghi chú kiểu 'Câu cửa miệng của Shiroko'
    chỉ là chữ trong prompt (RAG-05).
Module này KHÔNG sửa code Stage 1 (adapter đã train trên cách chọn cũ). Nó chỉ đổi NỘI DUNG của các khối, giữ nguyên định dạng
template v2, và chỉ chạy khi có --rag-policy. Không có policy thì s3_export_pending cho đúng kết quả cũ.

Policy (JSON, mọi khoá đều tuỳ chọn):
{
  "examples": {"scope": "chunk" | "prev" | "chapter",   # nơi tìm tên để biết ai có mặt (mặc định chapter = như cũ)
               "max": 2,                                   # 0 = không dùng examples
               "require_local_speaker": true,              # ví dụ phải có người nói được NHẮC TÊN ngay trong chunk (hoặc Sensei)
               "spread": true},                            # ưu tiên ví dụ chưa dùng ở chunk trước của cùng chương
  "glossary": {"scoped": {"Yeah": ["Shiroko"]},            # chỉ giữ khi một trong các tên đó xuất hiện trong chunk
               "drop": ["Darling"],                        # bỏ hẳn
               "add": {"Americano": "Americano"}},         # thêm mục ĐÃ DUYỆT nếu nguồn có từ đó (src == vi thì ghi 'giữ nguyên')
  "rules": {"drop": ["Ako>Sensei:speech:hostile"]},        # bỏ rule ('*' = mọi giá trị)
  "context": {"scope": "chunk"}                            # nơi tìm tên để chọn <characters> và <pronouns> TRƯỚC khi cắt 32 dòng
}                                                          #   (tương đương R2 nhưng tự động; Sensei/nhóm/narrator vẫn luôn mở)
"""
import json
import re
from collections import Counter

EX_SCOPES = ("chunk", "prev", "chapter")


class PolicyError(ValueError):
    pass


def load_policy(path_or_dict):
    """Đọc và kiểm tra policy. Khoá lạ -> PolicyError (tránh gõ sai tên mà không được áp dụng)."""
    pol = path_or_dict
    if not isinstance(pol, dict):
        with open(path_or_dict, encoding="utf-8-sig") as f:   # chịu BOM do PowerShell ghi
            pol = json.load(f)
    allowed = {"examples": {"scope", "max", "require_local_speaker", "spread"},
               "glossary": {"scoped", "drop", "add"}, "rules": {"drop"}, "context": {"scope"}}
    for sec, val in pol.items():
        if sec not in allowed:
            raise PolicyError(f"khoá policy lạ: {sec!r}")
        unknown = set(val) - allowed[sec]
        if unknown:
            raise PolicyError(f"{sec}: khoá lạ {sorted(unknown)}")
    if (pol.get("context") or {}).get("scope", "chapter") not in EX_SCOPES:
        raise PolicyError(f"context.scope phải thuộc {EX_SCOPES}")
    ex = pol.get("examples") or {}
    if ex.get("scope", "chapter") not in EX_SCOPES:
        raise PolicyError(f"examples.scope phải thuộc {EX_SCOPES}")
    if not 0 <= int(ex.get("max", 2)) <= 4:
        raise PolicyError("examples.max phải trong 0..4")
    for spec in (pol.get("rules") or {}).get("drop", []):
        parse_rule_spec(spec)
    return pol


def parse_rule_spec(spec):
    try:
        pair, mode, state = spec.split(":")
        spk, lst = pair.split(">")
    except ValueError:
        raise PolicyError(f"rule sai cú pháp: {spec!r} (dùng 'Ako>Sensei:speech:hostile')")
    return spk.strip(), lst.strip(), mode.strip(), state.strip()


def _rule_hit(r, spec):
    got = (r.get("speaker"), r.get("listener") or "", r.get("mode"), r.get("state"))
    return all(w == "*" or w == g for w, g in zip(spec, got))


def _word(name, text):
    return bool(re.search(r"(?<![A-Za-z])" + re.escape(name) + r"(?![A-Za-z])", text, re.I))


# ------------------------------------------------------------------ examples
class ExampleUsage:
    """Đếm số lần mỗi ví dụ đã được chọn trong chương, để chunk sau ưu tiên ví dụ khác (spread)."""

    def __init__(self):
        self.used = Counter()


def pick_examples(w, chunk, scope_text, ex_policy, usage, earlier, present_characters):
    """earlier / present_characters: hàm của step11 / step10 truyền vào (module này không import Stage 1 để test được độc lập).
    Trả về danh sách đoạn ví dụ (dạng đoạn của world), tối đa ex_policy['max'], có thể là 0."""
    k = int(ex_policy.get("max", 2))
    if k <= 0:
        return []
    own = "\n".join(p["source"] for p in chunk)
    local = set(present_characters(w, own))
    hero = w["by_name"].get("Sensei")
    if hero:
        local.add(hero["id"])
    present = set(present_characters(w, own + ("\n" + scope_text if scope_text else "")))
    need_local = ex_policy.get("require_local_speaker", True)
    cands = earlier(w, chunk[0]["pos"])

    def tier(p):
        s, l = p["spk_id"], p["lst_id"]
        if s in local and (l in present or l in local):
            return 0
        if s in present and l in present:
            return 1
        return 2 if s in present else 3

    pool = [p for p in cands if tier(p) <= (0 if need_local else 2)]
    spread = ex_policy.get("spread", True)
    order = {id(p): i for i, p in enumerate(pool)}                       # i nhỏ = mới hơn
    pool.sort(key=lambda p: (tier(p), usage.used[p["pos"]] if spread else 0, order[id(p)]))
    chosen, pairs = [], set()
    for p in pool:                                                       # cặp (người nói, người nghe) khác nhau trước
        pair = (p["spk_id"], p["lst_id"])
        if pair not in pairs and len(chosen) < k:
            chosen.append(p)
            pairs.add(pair)
    for p in pool:
        if len(chosen) >= k:
            break
        if p not in chosen:
            chosen.append(p)
    for p in chosen:
        usage.used[p["pos"]] += 1
    return chosen


# ------------------------------------------------------------------ glossary / rules (trên ctx đã dựng)
def apply_context_policy(ctx, chunk_text, policy):
    """Sửa ctx tại chỗ theo policy; trả về mô tả thay đổi (để ghi vào bản ghi)."""
    changes = {}
    g = policy.get("glossary") or {}
    scoped = {k.lower(): v for k, v in (g.get("scoped") or {}).items()}
    drop = {x.lower() for x in g.get("drop", [])}
    if scoped or drop or g.get("add"):
        kept, dropped = [], []
        for e in ctx.get("glossary") or []:
            low = (e.get("src") or "").lower()
            if low in drop:
                dropped.append(e["src"])
            elif low in scoped and not any(_word(n, chunk_text) for n in scoped[low]):
                dropped.append(e["src"] + " (người nói không có mặt)")
            else:
                kept.append(e)
        have = {(e.get("src") or "").lower() for e in kept}
        added = []
        for src, vi in (g.get("add") or {}).items():
            if src.lower() not in have and _word(src, chunk_text):
                kept.append(dict(src=src, vi=vi, note="giữ nguyên" if src == vi else None))
                added.append(src)
        ctx["glossary"] = kept
        if dropped:
            changes["glossary_dropped"] = dropped
        if added:
            changes["glossary_added"] = added
    specs = [parse_rule_spec(s) for s in (policy.get("rules") or {}).get("drop", [])]
    if specs:
        keep, gone = [], []
        for r in ctx.get("pronouns") or []:
            (gone if any(_rule_hit(r, s) for s in specs) else keep).append(r)
        ctx["pronouns"] = keep
        if gone:
            changes["rules_dropped"] = [f"{r['speaker']}>{r.get('listener')}:{r['mode']}:{r['state']}" for r in gone]
    return changes
