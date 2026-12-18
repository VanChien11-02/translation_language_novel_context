r"""suggest_pronoun_rules.py - Tự động gợi ý các dòng mới cho seed/pronoun_rules.csv từ annotation_sheet.xlsx.

Quy tắc thiết kế (giống extract_seed.py & auto_label.py):
  - Mặc định CHỈ XEM TRƯỚC trên màn hình (hoặc xuất báo cáo --out), chưa sửa CSV.
  - Tự loại trừ:
      * Cặp thiếu rule nhưng 0 đoạn có đại từ (như Arona -> Saori chỉ nói "Thank you for saving Sensei!").
      * Dòng có speaker == listener (độc thoại gán nhầm chính mình vào listener).
  - Gom theo (speaker, listener, mode) với state='*' (chỉ tách state riêng nếu thực sự đổi đại từ như hostile).
  - Còn liệt kê luôn các vi phạm nhẹ trên rule CŨ (như Arona, Plana -> Sensei thiếu 'thầy' trong address) để bạn bổ sung nhanh.
  - Hỗ trợ 2 chế độ:
      * --offline : 0đ, phân loại vai bằng luật Python + thống kê tần suất.
      * Mặc định  : gọi Gemini 1 request duy nhất cho toàn bộ nhóm thiếu (kèm cache JSON trên đĩa).
  - Khi thêm --apply: tạo pronoun_rules.csv.bak và nối rule mới với cột confirmed ĐỂ TRỐNG để bạn kiểm lại rồi gõ Y (tránh tự duyệt mù).

Ví dụ:
  # 1. Xem trước hoàn toàn offline (0đ)
  python suggest_pronoun_rules.py --xlsx E:\...\annotation_sheet.xlsx --seed E:\...\seed --chapters 3-4 --offline

  # 2. Gợi ý bằng Gemini (1 request, có cache) và ghi bản nháp vào pronoun_rules.csv (confirmed để trống)
  python suggest_pronoun_rules.py --xlsx E:\...\annotation_sheet.xlsx --seed E:\...\seed --chapters 3-4 --apply
"""
import argparse
import hashlib
import json
import os
import re
import sys
import time
import warnings
from collections import Counter, defaultdict

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from auto_label import load_gemini
from extract_seed import append_csv
import seed_layout
from stage1 import parse_chapters
from steps.step1_read_excel import MODES, STATES, read_rows
from steps.step4_seed_lookup import read_csv
from steps.step5_pronoun_rules import pos
from steps.step6c_qa_pronouns import QA, resolve_csv_rule

PRONOUN_RULE_FIELDS = [
    "speaker", "listener", "mode", "state",
    "self", "address", "refer",
    "start_chapter", "start_para", "end_chapter", "end_para",
    "confirmed", "note",
]

PROMPT_VERSION = "v1"
SENSITIVE_THIRD_PERSON = {"hắn", "hắn ta", "ông ta", "cô ấy", "anh ấy", "cô ta", "anh ta", "bọn họ", "họ"}
VOCAB_STRICT_FIRST = QA.STRICT_FIRST | {"mình"}
VOCAB_STRICT_SECOND = QA.STRICT_SECOND


# ---------------------------------------------------------------- Đọc & gom nhóm còn thiếu rule
def _extract_tokens(en, vi, listener):
    tokens = []
    for m in QA.PRON_RX.finditer(vi or ""):
        t = m.group(0).lower()
        if t in QA.IGNORE:
            continue
        tokens.append(t)
    if listener == "Sensei" and re.search(r"\bSensei\b", vi or ""):
        tokens.append("Sensei")
    return tokens


def collect_rule_gaps(xlsx_paths, seed_dir, chapters=None, include_unconfirmed=False):
    wanted = parse_chapters(chapters) if chapters else None
    rules = read_csv(os.path.join(seed_dir, "pronoun_rules.csv"))
    chars = read_csv(os.path.join(seed_dir, "characters.csv"))

    rows_by_key = {}
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        for p in xlsx_paths:
            for r in read_rows(p):
                ch, pa = int(r["chapter"]), int(r["para"])
                if wanted is not None and ch not in wanted:
                    continue
                if not include_unconfirmed and str(r.get("confirmed") or "").strip().upper() != "Y":
                    continue
                rows_by_key[(ch, pa)] = r

    rows = [rows_by_key[k] for k in sorted(rows_by_key)]

    existing_gaps = defaultdict(list)  # (rule_spk, rule_lst, mode, rule_state, tuple(bad)) -> [(ch, pa, vi)]
    self_listeners = defaultdict(list)  # (spk, mode) -> [(ch, pa, vi)]
    missing_groups = defaultdict(list)  # (spk, lst, mode) -> [item_dict]

    for r in rows:
        mode = str(r.get("mode") or "").strip()
        if mode not in ("speech", "thought"):
            continue
        spk = str(r.get("speaker") or "").strip()
        lst = str(r.get("listener") or "").strip()
        st = str(r.get("state") or "").strip() or "normal"
        if not spk:
            continue

        ch, pa = int(r["chapter"]), int(r["para"])
        en = str(r.get("source_en") or "").strip()
        vi = str(r.get("target_vi") or "").strip()
        if vi.startswith("(gộp"):
            continue

        rule = resolve_csv_rule(rules, spk, lst, mode, st, pos(ch, pa))
        if rule is not None:
            bad = QA.violations(vi, rule.get("self"), rule.get("address"), rule.get("refer"), strict_roles=True)
            if bad:
                gk = (rule["speaker"], rule.get("listener") or "", rule.get("mode") or mode,
                      rule.get("state") or "*", tuple(bad))
                existing_gaps[gk].append((ch, pa, vi))
            continue

        if lst and spk == lst:
            self_listeners[(spk, mode)].append((ch, pa, vi))
            continue

        toks = _extract_tokens(en, vi, lst)
        missing_groups[(spk, lst, mode)].append({
            "chapter": ch, "para": pa, "state": st,
            "en": en, "vi": vi, "tokens": toks,
        })

    return chars, rules, existing_gaps, self_listeners, missing_groups


# ---------------------------------------------------------------- Chế độ offline (0đ)
def _classify_token_offline(tok, spk, lst, vi):
    tl = tok.lower()
    if tok == "Sensei" and lst == "Sensei":
        return "address"
    if tl in VOCAB_STRICT_FIRST:
        return "self"
    if tl in VOCAB_STRICT_SECOND:
        return "address"
    if tl == "thầy":
        if spk == "Sensei":
            return "self"
        if lst == "Sensei":
            return "address"
        return "ignore"  # 2 người khác nhắc tới Sensei ở ngôi thứ 3
    if tl in ("chàng", "chàng yêu"):
        if lst in ("Sensei", ""):
            return "address"
        return "ignore"  # 2 người khác nhắc tới Sensei ở ngôi thứ 3
    if tl in SENSITIVE_THIRD_PERSON:
        return "refer" if (spk == "Group" or not lst) else "ignore"
    if tl == "em":
        if spk == "Sensei" and lst and lst != "Sensei":
            return "address"
        if lst == "Sensei" and spk != "Sensei":
            return "self"
        if re.search(r"\b(?:em\s+(?:sẽ|đã|đang|không|phải|vẫn|cũng|muốn|nghĩ|biết|thấy|xin|là|chỉ)|của\s+em)\b", vi, re.I):
            return "self"
        return "address"
    if tl in ("cậu", "cô", "anh", "chị", "ông"):
        if re.search(rf"\b{re.escape(tl)}\s+(?:ơi|nghĩ|đang|định|thấy|có|sao|làm\s+sao)\b|[,\s]{re.escape(tl)}\b", vi, re.I):
            return "address"
        if re.search(rf"\b{re.escape(tl)}\s+(?:sẽ|không|đã|muốn|cũng)\b", vi, re.I):
            return "self"
        return "address" if lst else "ignore"
    return "ignore"


def suggest_offline(missing_groups):
    suggestions, no_pronoun = [], []
    for (spk, lst, mode), items in sorted(missing_groups.items(), key=lambda kv: -len(kv[1])):
        with_pron = [it for it in items if it["tokens"]]
        if not with_pron:
            no_pronoun.append((spk, lst, mode, len(items)))
            continue

        role_counts = {"self": Counter(), "address": Counter(), "refer": Counter()}
        for it in with_pron:
            for tok in set(it["tokens"]):
                role = _classify_token_offline(tok, spk, lst, it["vi"])
                if role in role_counts:
                    role_counts[role][tok] += 1

        if not any(role_counts.values()):
            no_pronoun.append((spk, lst, mode, len(items)))
            continue

        fmt = lambda c: " / ".join(k for k, _ in c.most_common())
        states_seen = Counter(it["state"] for it in items)
        st_note = ", ".join(f"{s}:{n}" for s, n in states_seen.most_common(4))
        sample = with_pron[0]
        suggestions.append({
            "speaker": spk,
            "listener": lst,
            "mode": mode,
            "state": "*",
            "self": fmt(role_counts["self"]),
            "address": fmt(role_counts["address"]),
            "refer": fmt(role_counts["refer"]),
            "start_chapter": "",
            "start_para": "",
            "end_chapter": "",
            "end_para": "",
            "confirmed": "",
            "note": f"[gợi ý offline] {len(with_pron)}/{len(items)} đoạn có đại từ (states: {st_note}); vd [{sample['chapter']}:{sample['para']}]",
            "_count": len(items),
            "_with_pron": len(with_pron),
        })
    return suggestions, no_pronoun


# ---------------------------------------------------------------- Chế độ Gemini (1 request cho toàn batch)
def _pick_samples(items, limit=8):
    with_pron = [it for it in items if it["tokens"]]
    pool = with_pron or items
    picked, seen_states = [], set()
    for it in pool:
        if it["state"] not in seen_states:
            picked.append(it)
            seen_states.add(it["state"])
            if len(picked) >= limit:
                return picked
    for it in pool:
        if it not in picked:
            picked.append(it)
            if len(picked) >= limit:
                break
    return picked


def suggest_with_gemini(missing_groups, chars, existing_rules, model, cache_dir):
    no_pronoun, active = [], {}
    for (spk, lst, mode), items in sorted(missing_groups.items(), key=lambda kv: -len(kv[1])):
        with_pron = [it for it in items if it["tokens"]]
        if not with_pron:
            no_pronoun.append((spk, lst, mode, len(items)))
        else:
            active[(spk, lst, mode)] = (items, with_pron)

    if not active:
        return [], no_pronoun, False

    from pydantic import BaseModel

    class RuleItem(BaseModel):
        speaker: str
        listener: str = ""
        mode: str = "speech"
        state: str = "*"
        self_pronoun: str = ""
        address_pronoun: str = ""
        refer_pronoun: str = ""
        note: str = ""

    class RuleExtract(BaseModel):
        items: list[RuleItem]

    char_lines = "\n".join(
        f"- {c['name']} ({c.get('kind','person')}, gender={c.get('gender') or '?'}): {c.get('display_vi','')}"
        for c in chars
    )
    ref_rules = "\n".join(
        f"- {r['speaker']} -> {r.get('listener') or '(trống)'} [{r.get('mode') or 'speech'}, {r.get('state') or '*'}]: "
        f"self='{r.get('self','')}', address='{r.get('address','')}', refer='{r.get('refer','')}'"
        for r in existing_rules if str(r.get("confirmed") or "").strip().upper() == "Y"
    )

    group_blocks = []
    for (spk, lst, mode), (items, with_pron) in active.items():
        states_seen = Counter(it["state"] for it in items)
        toks = Counter(t for it in with_pron for t in set(it["tokens"]))
        samples = "\n".join(
            f"  [{it['chapter']}:{it['para']} state={it['state']}] EN: {it['en']}\n    VI: {it['vi']}"
            for it in _pick_samples(items, limit=8)
        )
        group_blocks.append(
            f"=== {spk} -> {lst or '(trống)'} | mode={mode} | {len(with_pron)}/{len(items)} đoạn có đại từ "
            f"| states={dict(states_seen)} | tokens={dict(toks.most_common())} ===\n{samples}"
        )

    prompt = (
        f"[PROMPT {PROMPT_VERSION}] Bạn là chuyên gia biên tập xưng hô cho tiểu thuyết tiếng Việt.\n"
        f"Dưới đây là các cặp nhân vật (speaker -> listener, mode) hiện CHƯA CÓ rule trong pronoun_rules.csv.\n"
        f"Hãy đọc kỹ câu gốc EN và bản dịch VI để rút ra đại từ xưng hô chuẩn cho từng cặp.\n\n"
        f"### Danh sách nhân vật\n{char_lines}\n\n"
        f"### Rule mẫu đã duyệt (hãy giữ đúng phong cách & định dạng)\n{ref_rules}\n\n"
        f"### Các cặp chưa có rule và ví dụ\n" + "\n\n".join(group_blocks) + "\n\n"
        f"### Quy tắc bắt buộc\n"
        f"1. Mặc định mỗi cặp chỉ xuất 1 dòng với state='*'. Chỉ xuất thêm dòng có state cụ thể (vd 'hostile') nếu bản dịch VI THỰC SỰ đổi cặp đại từ ở trạng thái đó.\n"
        f"2. self_pronoun: cách speaker tự xưng (ngôi 1). address_pronoun: cách speaker gọi TRỰC TIẾP listener (ngôi 2). "
        f"   Nếu nhiều biến thể, ngăn cách bằng ' / ' theo thứ tự ưu tiên phổ biến nhất đứng đầu (vd 'thầy / Sensei').\n"
        f"3. CHỈ ĐƯỢC CHỌN ĐẠI TỪ CÓ THẬT trong mục `tokens={...}` và câu `VI:` của từng cặp; TUYỆT ĐỐI KHÔNG tự bịa đại từ theo suy đoán ngoài văn bản (ví dụ: câu VI dùng 'tôi' và 'cô' thì ghi 'tôi' và 'cô', tuyệt đối không bịa thành 'tớ / cậu').\n"
        f"4. KHÔNG đưa đại từ chỉ NGƯỜI THỨ BA vào self_pronoun hoặc address_pronoun (vd Iori nói với Chinatsu nhắc Sensei là 'hắn', hay Saori nói với Wakamo 'Tránh xa thầy ra' thì 'hắn'/'thầy' là người thứ 3, bỏ ra khỏi self/address).\n"
        f"5. refer_pronoun thường để trống ''; chỉ điền khi speaker=Group hoặc listener trống mà nhắc tới người thứ 3 là mục tiêu quy ước.\n"
        f"6. Nếu trong ví dụ thực tế cặp đó không dùng tự xưng hoặc không dùng từ gọi người nghe, để chuỗi rỗng '' ở cột tương ứng (đừng bịa thêm).\n"
        f"7. speaker, listener, mode giữ NGUYÊN Y HỆT tiêu đề mục '===' (nếu '(trống)' thì listener='')."
    )

    os.makedirs(cache_dir, exist_ok=True)
    digest = hashlib.sha256(f"{PROMPT_VERSION}|{model}|{prompt}".encode("utf-8")).hexdigest()[:16]
    cache_path = os.path.join(cache_dir, f"rules_{digest}.json")

    if os.path.exists(cache_path):
        raw = json.load(open(cache_path, encoding="utf-8"))
        from_cache = True
    else:
        client, types_mod = load_gemini()
        for attempt in range(3):
            try:
                resp = client.models.generate_content(
                    model=model,
                    contents=prompt,
                    config=types_mod.GenerateContentConfig(
                        response_mime_type="application/json",
                        response_schema=RuleExtract,
                    ),
                )
                raw = json.loads(resp.text)
                with open(cache_path, "w", encoding="utf-8") as f:
                    json.dump(raw, f, ensure_ascii=False, indent=2)
                from_cache = False
                break
            except Exception as e:
                if attempt == 2:
                    raise SystemExit(f"Lỗi gọi Gemini ({type(e).__name__}): {e}")
                time.sleep(2 * (attempt + 1))

    def _filter_real_tokens(field_str, valid_toks, full_vi_lower):
        kept = []
        for x in re.split(r"[/,]", field_str or ""):
            t = x.strip()
            if not t:
                continue
            tl = t.lower()
            if tl in valid_toks or re.search(rf"(?<!\w){re.escape(tl)}(?!\w)", full_vi_lower):
                kept.append(t)
        return " / ".join(kept)

    suggestions = []
    for it in raw.get("items", []):
        spk = (it.get("speaker") or "").strip()
        lst = (it.get("listener") or "").strip()
        if lst == "(trống)":
            lst = ""
        mode = (it.get("mode") or "speech").strip()
        if (spk, lst, mode) not in active:
            continue
        items_g, with_pron_g = active[(spk, lst, mode)]
        valid_toks = {t.lower() for x in with_pron_g for t in x["tokens"]}
        full_vi_lower = "\n".join(x["vi"].lower() for x in items_g)
        st = (it.get("state") or "*").strip() or "*"
        if st != "*" and st not in STATES:
            st = "*"
        sp = _filter_real_tokens(it.get("self_pronoun"), valid_toks, full_vi_lower)
        ad = _filter_real_tokens(it.get("address_pronoun"), valid_toks, full_vi_lower)
        rf = _filter_real_tokens(it.get("refer_pronoun"), valid_toks, full_vi_lower)
        if not (sp or ad or rf):
            # Nếu Gemini bịa đại từ không có trong văn bản -> fallback sang thống kê offline của cặp đó
            off_sugs, _ = suggest_offline({(spk, lst, mode): items_g})
            if off_sugs:
                sp, ad, rf = off_sugs[0]["self"], off_sugs[0]["address"], off_sugs[0]["refer"]
        if not (sp or ad or rf):
            continue
        suggestions.append({
            "speaker": spk,
            "listener": lst,
            "mode": mode,
            "state": st,
            "self": sp,
            "address": ad,
            "refer": rf,
            "start_chapter": "",
            "start_para": "",
            "end_chapter": "",
            "end_para": "",
            "confirmed": "",
            "note": f"[gợi ý Gemini] {(it.get('note') or '').strip()} ({len(with_pron_g)}/{len(items_g)} đoạn)".strip(),
            "_count": len(items_g),
            "_with_pron": len(with_pron_g),
        })
    return suggestions, no_pronoun, from_cache


# ---------------------------------------------------------------- Áp dụng an toàn vào CSV
def _rule_key(r):
    return (
        (r.get("speaker") or "").strip(),
        (r.get("listener") or "").strip(),
        (r.get("mode") or "speech").strip(),
        (r.get("state") or "*").strip() or "*",
        str(r.get("start_chapter") or "").strip(),
        str(r.get("start_para") or "").strip(),
    )


def _is_valid_char_or_group(name, valid_names):
    if not name:
        return True
    if name in valid_names:
        return True
    if "," in name:
        parts = [p.strip() for p in name.split(",") if p.strip()]
        return len(parts) >= 2 and all(p in valid_names for p in parts)
    return False


def apply_rule_suggestions(seed_dir, suggestions, chars):
    rules_path = os.path.join(seed_dir, "pronoun_rules.csv")
    review_path = seed_layout.proposal(seed_dir, "pronoun_rules_review.csv")
    valid_names = {c["name"] for c in chars if (c.get("name") or "").strip()}
    existing = read_csv(rules_path) if os.path.exists(rules_path) else []
    pending = seed_layout.proposal(seed_dir, "pronoun_rules.csv")
    if pending != rules_path and os.path.isfile(pending):
        existing.extend(read_csv(pending))
    rules_path = pending
    have_keys = {_rule_key(r) for r in existing}

    to_add, to_review, dup_cnt = [], [], 0
    for r in suggestions:
        row = {k: r.get(k, "") for k in PRONOUN_RULE_FIELDS}
        bad = []
        if not _is_valid_char_or_group(row["speaker"], valid_names):
            bad.append(f"speaker '{row['speaker']}' chưa có trong characters.csv")
        if row["listener"] and not _is_valid_char_or_group(row["listener"], valid_names):
            bad.append(f"listener '{row['listener']}' chưa có trong characters.csv")
        if bad:
            rev = dict(row, reason="; ".join(bad))
            to_review.append(rev)
            continue
        k = _rule_key(row)
        if k in have_keys:
            dup_cnt += 1
            continue
        have_keys.add(k)
        to_add.append(row)

    if to_add:
        append_csv(rules_path, PRONOUN_RULE_FIELDS, to_add, backup=True)
    if to_review:
        append_csv(review_path, PRONOUN_RULE_FIELDS + ["reason"], to_review, backup=False)

    return len(to_add), len(to_review), dup_cnt, rules_path, review_path


def format_report(suggestions, no_pronoun, existing_gaps, self_listeners):
    lines = ["# Báo cáo gợi ý rule xưng hô", ""]
    lines.append(f"## 1. Rule mới đề xuất ({len(suggestions)} dòng)")
    if not suggestions:
        lines.append("(không có đề xuất mới)")
    for r in suggestions:
        lines.append(
            f"- **{r['speaker']} -> {r['listener'] or '(trống)'}** "
            f"[{r['mode']}, state=`{r['state']}`, {r['_with_pron']}/{r['_count']} đoạn có đại từ]: "
            f"self=`{r['self'] or '-'}` | address=`{r['address'] or '-'}` | refer=`{r['refer'] or '-'}`"
        )
        if r.get("note"):
            lines.append(f"  - note: {r['note']}")

    lines.append(f"\n## 2. Cặp thiếu rule nhưng 0 đoạn có đại từ (không cần thêm: {len(no_pronoun)} cặp)")
    for spk, lst, mode, n in no_pronoun:
        lines.append(f"- {spk} -> {lst or '(trống)'} [{mode}]: {n} đoạn")

    lines.append(f"\n## 3. Rule CŨ cần xem lại / bổ sung biến thể ({len(existing_gaps)} nhóm)")
    if not existing_gaps:
        lines.append("(không có vi phạm trên rule cũ)")
    for (spk, lst, mode, st, bad), hits in sorted(existing_gaps.items(), key=lambda kv: -len(kv[1])):
        ex = ", ".join(f"[{ch}:{pa}]" for ch, pa, _ in hits[:5])
        lines.append(f"- {spk} -> {lst or '(trống)'} [{mode}, {st}]: gặp {list(bad)} ({len(hits)} đoạn: {ex})")

    if self_listeners:
        lines.append(f"\n## 4. Cảnh báo gán nhầm listener = speaker ({len(self_listeners)} cặp)")
        for (spk, mode), hits in sorted(self_listeners.items()):
            ex = ", ".join(f"[{ch}:{pa}]" for ch, pa, _ in hits[:5])
            lines.append(f"- {spk} -> {spk} [{mode}]: nên xoá trống listener nếu là độc thoại ({ex})")

    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--xlsx", action="append", help="file Excel gán nhãn (có thể lặp nhiều lần; có thể lược bỏ khi chạy --apply từ bản xem trước)")
    ap.add_argument("--seed", required=True, help="thư mục chứa characters.csv, pronoun_rules.csv")
    ap.add_argument("--chapters", help="chỉ quét các chương này, vd 3-4")
    ap.add_argument("--include-unconfirmed", action="store_true", help="quét cả dòng chưa confirmed=Y")
    ap.add_argument("--model", default="gemini-3.1-flash-lite")
    ap.add_argument("--offline", action="store_true", help="chỉ dùng Python, không gọi Gemini")
    ap.add_argument("--cache-dir", help="thư mục lưu cache JSON Gemini")
    ap.add_argument("--no-cache", action="store_true", help="bắt buộc tính/gọi lại API thay vì lấy dữ liệu lần xem trước")
    ap.add_argument("--apply", action="store_true", help="nối rule gợi ý từ lần xem trước (hoặc chạy mới) vào pronoun_rules.csv")
    ap.add_argument("--out", help="tuỳ chọn: ghi báo cáo chi tiết ra file .md")
    a = ap.parse_args()

    seed_cache_dir = seed_layout.cache(a.seed)
    os.makedirs(seed_cache_dir, exist_ok=True)
    last_preview_path = os.path.join(seed_cache_dir, "last_pronoun_suggestions.json")

    # Nếu chạy --apply và đã có dữ liệu xem trước ở lần chạy ngay trước -> lấy luôn, không gọi API lần 2
    if a.apply and not a.no_cache and os.path.exists(last_preview_path):
        saved = json.load(open(last_preview_path, encoding="utf-8"))
        # Kiểm tra nếu người dùng có truyền --xlsx/--chapters/--offline thì phải khớp hoặc người dùng chỉ truyền --apply nhanh
        same_ctx = True
        if a.chapters and saved.get("chapters") and str(a.chapters) != str(saved.get("chapters")):
            same_ctx = False
        if a.offline and not str(saved.get("mode_tag", "")).startswith("offline"):
            same_ctx = False
        if same_ctx and saved.get("suggestions"):
            chars = read_csv(os.path.join(a.seed, "characters.csv"))
            suggestions = saved["suggestions"]
            print(f"[Lấy lại {len(suggestions)} rule từ lần xem trước ({saved.get('mode_tag', 'cache')}) — không gọi lại API]")
            added, rev_cnt, dup_cnt, rules_path, review_path = apply_rule_suggestions(a.seed, suggestions, chars)
            print(f"[--apply] Đã nối {added} rule mới vào {rules_path} (confirmed ĐỂ TRỐNG để bạn kiểm và gõ Y; "
                  f"bỏ qua trùng={dup_cnt}).")
            if rev_cnt:
                print(f"[--apply] Có {rev_cnt} rule tên lạ được tách sang {review_path}.")
            return

    if not a.xlsx:
        ap.error("Cần truyền --xlsx (trừ khi chạy --apply ngay sau khi đã xem trước).")

    chars, rules, existing_gaps, self_listeners, missing_groups = collect_rule_gaps(
        a.xlsx, a.seed, chapters=a.chapters, include_unconfirmed=a.include_unconfirmed
    )

    if a.offline:
        suggestions, no_pronoun = suggest_offline(missing_groups)
        mode_tag = "offline"
    else:
        cache_dir = a.cache_dir or os.path.join(os.path.dirname(os.path.abspath(a.xlsx[0])), "llm_cache")
        suggestions, no_pronoun, from_cache = suggest_with_gemini(
            missing_groups, chars, rules, a.model, cache_dir
        )
        mode_tag = f"Gemini ({a.model}, {'cache' if from_cache else 'API'})"

    # Lưu kết quả xem trước để lệnh --apply kế tiếp dùng lại ngay không cần gọi API lần 2
    with open(last_preview_path, "w", encoding="utf-8") as f:
        json.dump({
            "chapters": a.chapters,
            "mode_tag": mode_tag,
            "suggestions": suggestions,
            "no_pronoun": no_pronoun,
        }, f, ensure_ascii=False, indent=2)

    report = format_report(suggestions, no_pronoun, existing_gaps, self_listeners)
    print(f"[Chế độ: {mode_tag}]\n")
    print(report)

    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            f.write(report + "\n")
        print(f"\nĐã ghi báo cáo vào: {a.out}")

    if a.apply:
        added, rev_cnt, dup_cnt, rules_path, review_path = apply_rule_suggestions(a.seed, suggestions, chars)
        print(f"\n[--apply] Đã nối {added} rule mới vào {rules_path} (confirmed ĐỂ TRỐNG để bạn kiểm và gõ Y; "
              f"bỏ qua trùng={dup_cnt}).")
        if rev_cnt:
            print(f"[--apply] Có {rev_cnt} rule tên lạ được tách sang {review_path}.")
    elif suggestions:
        print("\n[CHƯA GHI FILE] Thêm --apply nếu muốn nối các rule trên vào pronoun_rules.csv (sẽ lấy sẵn kết quả trên, không gọi lại API).")


if __name__ == "__main__":
    main()
