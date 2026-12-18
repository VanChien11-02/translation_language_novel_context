r"""Bước 6c: kiểm tra ngược chiều (bản dịch có đúng rule xưng hô không) và kiểm tra thô không nhãn.
Chỉ ĐỌC (từ Excel, cặp file .txt hoặc DB), không sửa dữ liệu. Có thể xuất báo cáo bằng --out.

Ví dụ:
  # 1. Kiểm tra ngược chiều trên Excel đã gán nhãn (mục B.4)
  python step6c_qa_pronouns.py --xlsx E:\...\annotation_sheet_annotated.xlsx --seed E:\...\seed

  # 2. Kiểm tra thô KHÔNG NHÃN trên Excel chưa gán nhãn (hoặc cặp .txt mới)
  python step6c_qa_pronouns.py --unlabeled --xlsx E:\...\annotation_sheet.xlsx --seed E:\...\seed
  python step6c_qa_pronouns.py --unlabeled --en ch3_4_en.txt --vi ch3_4_vi.txt --seed E:\...\seed
"""
import argparse
import difflib
import os
import re
import sys
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
STAGE1_DIR = os.path.abspath(os.path.join(HERE, ".."))
SHARED_DIR = os.path.abspath(os.path.join(STAGE1_DIR, "..", "shared"))
for _d in (STAGE1_DIR, SHARED_DIR):
    if _d not in sys.path:
        sys.path.insert(0, _d)

import pronoun_qa as QA
import dialogue_qa
from check_chapter_files import CH_SRC, CH_TGT, LOOKS_SRC, LOOKS_TGT, read_paras, split
from steps.step1_read_excel import read_rows
from steps.step4_seed_lookup import read_csv
from steps.step5_pronoun_rules import pos
from steps.step9_context import has_pronouns, parse_names, word_rx

NEEDS_RULE = ("speech", "thought")


def load_seed(seed_dir):
    chars = read_csv(os.path.join(seed_dir, "characters.csv"))
    rules = read_csv(os.path.join(seed_dir, "pronoun_rules.csv"))
    gloss_path = os.path.join(seed_dir, "glossary.csv")
    gloss = read_csv(gloss_path) if os.path.exists(gloss_path) else []
    return chars, rules, gloss


def resolve_csv_rule(rules, spk, lst, mode, state, p):
    """Giống resolve_rule của bước 6 nhưng đọc trực tiếp từ pronoun_rules.csv (không cần DB)."""
    cands = []
    for r in rules:
        if (r.get("confirmed") or "").strip().upper() != "Y":
            continue
        if r["speaker"] != spk or (r.get("mode") or "speech") != mode:
            continue
        st = pos(r.get("start_chapter") or 0, r.get("start_para") or 0)
        en = pos(r["end_chapter"], r.get("end_para") or 0) if r.get("end_chapter") else None
        if st <= p and (en is None or p < en):
            prio = 0 if (r.get("state") or "*") == "*" else 10
            cands.append((prio, st, r))
    want_lst = lst or ""
    for want_state in (state or "normal", "*"):
        hit = [item for item in cands if (item[2].get("listener") or "") == want_lst and (item[2].get("state") or "*") == want_state]
        if hit:
            return max(hit, key=lambda x: (x[0], x[1]))[2]
    return None


def rows_from_txt(en_path, vi_path):
    """Ghép nhanh 2 file .txt theo từng chương (dùng align_clean.align) khi chưa có Excel."""
    import align_clean as AC

    en_p, _ = read_paras(en_path)
    vi_p, _ = read_paras(vi_path)
    en_ch, _, _ = split(en_p, CH_SRC, LOOKS_SRC)
    vi_ch, _, _ = split(vi_p, CH_TGT, LOOKS_TGT)
    rows = []
    for ch in sorted(set(en_ch) & set(vi_ch)):
        src = [AC.norm_src(p) for p in en_ch[ch]["paras"]]
        tgt = [AC.clean_target(p)[0] for p in vi_ch[ch]["paras"]]
        for si, ti, _ in AC.align(src, tgt):
            if not si:
                continue
            tvi = " ".join(tgt[j] for j in ti) if ti else ""
            for n_, i in enumerate(si):
                s = src[i]
                rows.append(dict(
                    chapter=ch,
                    para=i + 1,
                    mode=AC.guess_mode(s),
                    speaker="",
                    listener="",
                    state="normal",
                    confirmed="Y",
                    source_en=s,
                    target_vi=tvi if n_ == 0 else "(gộp với đoạn trên)",
                ))
    return rows


# ---------------------------------------------------------------- Chế độ 1: QA bản dịch gold (có nhãn)
def load_qa_pairs(path):
    """Index explicit exceptions by paragraph and roles. Do not add them to the prompt."""
    pairs = defaultdict(list)
    for r in read_csv(path):
        key = (int(r["chapter"]), int(r["para"]), r["speaker"], r["listener"], r["mode"])
        if not (r["self"] and r["address"] or r["mode"] == "thought" and r["self"]):
            raise ValueError(f"Cặp xưng hô chưa đầy đủ ở {key}")
        pairs[key].append((r["self"], r["address"]))
    return pairs


def run_labeled_qa(rows, rules, skip_unconfirmed=True, qa_pairs=None):
    checked, missing, viols = 0, Counter(), []
    for r in rows:
        if skip_unconfirmed and str(r.get("confirmed") or "").strip().upper() != "Y":
            continue
        mode = str(r.get("mode") or "").strip()
        spk = str(r.get("speaker") or "").strip()
        if mode not in NEEDS_RULE or not spk:
            continue
        tvi = str(r.get("target_vi") or "").strip()
        if not tvi or tvi.startswith("(gộp"):
            continue
        ch, pa = int(r["chapter"]), int(r["para"])
        lst = str(r.get("listener") or "").strip()
        state = str(r.get("state") or "normal").strip()
        rule = resolve_csv_rule(rules, spk, lst, mode, state, pos(ch, pa))
        if not rule or not has_pronouns(rule):
            missing[(spk, lst or "(trống)", mode, state)] += 1
            continue
        checked += 1
        review = QA.review_pronouns(tvi, rule.get("self"), rule.get("address"), rule.get("refer"),
                                    source=r.get("source_en"), mode=mode,
                                    alternatives=(qa_pairs or {}).get((ch, pa, spk, lst, mode), ()))
        if review["violations"] or review["role_suspicions"]:
            viols.append(dict(ch=ch, para=pa, spk=spk, lst=lst or "-", mode=mode, state=state,
                              bad=review["violations"], roles=review["role_suspicions"],
                              self=rule.get("self") or "-", addr=rule.get("address") or "-",
                              source=r.get("source_en") or "", target=tvi))
    return checked, missing, viols


# ---------------------------------------------------------------- Chế độ 2: QA thô không nhãn
def build_typo_checks(chars, gloss):
    """Tạo bộ kiểm tra biến thể sai từ glossary.csv và tên gần giống với nhân vật/thuật ngữ đã biết."""
    variant_checks = []
    for g in gloss:
        for v in re.split(r"[|;]", g.get("variants") or ""):
            v = v.strip()
            if v and v.lower() != g["source"].strip().lower():
                flags = 0 if g.get("type") == "sfx" else re.I
                variant_checks.append((v, g["target"], re.compile(r"(?<![A-Za-z0-9])" + re.escape(v) + r"(?![A-Za-z0-9])", flags)))

    known_words = set()
    for c in chars:
        if (c.get("kind") or "person") == "person":
            for w in re.findall(r"[A-Z][A-Za-z]{3,}", c.get("display_vi") or c["name"]):
                known_words.add(w)
    for g in gloss:
        for w in re.findall(r"[A-Z][A-Za-z]{3,}", g["source"] or ""):
            known_words.add(w)
    return variant_checks, sorted(known_words)


def near_typos(text, known_words):
    """Phát hiện từ ASCII viết hoa (như Sensi, Perfect) rất gần với tên nhân vật/thuật ngữ đã biết."""
    hits = []
    known_lower = {w.lower() for w in known_words}
    for tok in set(re.findall(r"(?<![^\W\d_])\b[A-Z][a-z]{3,}\b", text or "")):
        tl = tok.lower()
        if tl in known_lower:
            continue
        for kw in known_words:
            kl = kw.lower()
            if abs(len(tl) - len(kl)) > 1:
                continue
            if sorted(tl) == sorted(kl) or difflib.SequenceMatcher(None, tl, kl).ratio() >= 0.84:
                hits.append(f"{tok} ~ {kw}")
                break
    return sorted(hits)


def run_unlabeled_qa(rows, chars, rules, gloss):
    by_ch = defaultdict(list)
    for r in rows:
        by_ch[int(r["chapter"])].append(r)

    person_names = [c["name"] for c in chars if (c.get("kind") or "person") == "person"]
    group_names = {c["name"] for c in chars if c.get("kind") == "group"}
    variant_checks, known_words = build_typo_checks(chars, gloss)

    checked, pron_flags, typo_flags = 0, [], []
    for ch, ch_rows in sorted(by_ch.items()):
        ch_text = "\n".join(str(r.get("source_en") or "") for r in ch_rows)
        present = {n for n in person_names if word_rx(n).search(ch_text)}
        for g in group_names:
            members = [m for m in parse_names(g) if m not in ("Group", "Crowd")]
            if len(members) >= 2 and all(m in present for m in members):
                present.add(g)

        allowed_union = set()
        for r in rules:
            if (r.get("confirmed") or "").strip().upper() != "Y":
                continue
            spk = r["speaker"]
            lst = (r.get("listener") or "").strip()
            if spk in present and (not lst or lst in present):
                allowed_union |= QA.allowed_tokens(r.get("self"), r.get("address"), r.get("refer"))
        for c in chars:
            if c["name"] in present and c.get("third_person"):
                allowed_union |= QA.allowed_tokens("", "", c["third_person"])

        for r in ch_rows:
            pa = int(r["para"])
            s = str(r.get("source_en") or "").strip()
            tvi = str(r.get("target_vi") or "").strip()
            if not tvi or tvi.startswith("(gộp"):
                continue

            is_dialogue = s[:1] in ('"', "“", "'", "‘")
            if is_dialogue:
                checked += 1
                bad = QA.unlabeled_violations(tvi, allowed_union)
                if bad:
                    pron_flags.append(dict(ch=ch, para=pa, bad=bad, target=tvi))
            elif re.search(r"(?<!đàn )(?<!\w)ông(?!\w)", tvi, re.I):
                pron_flags.append(dict(ch=ch, para=pa, bad=["ông(lời dẫn?)"], target=tvi))

            t_hits = [f"variant '{v}' -> '{tgt}'" for v, tgt, rx in variant_checks if rx.search(tvi)]
            t_hits.extend(near_typos(tvi, known_words))
            if t_hits:
                typo_flags.append(dict(ch=ch, para=pa, hits=t_hits, target=tvi))

    return checked, pron_flags, typo_flags


def dialogue_report(rows, chars, rules, *, labeled=False, qa_pairs=None):
    """Run EN attribution first, then compare with translations and optional confirmed labels."""
    names = [c["name"] for c in chars if (c.get("kind") or "person") == "person"]
    chapters = defaultdict(list)
    for r in rows:
        chapters[int(r["chapter"])].append(r)
    totals, findings = Counter(), []
    for ch, chapter in sorted(chapters.items()):
        def resolve(spk, lst, state, para):
            rule = resolve_csv_rule(rules, spk, lst, "speech", state, pos(ch, para))
            return rule if rule and has_pronouns(rule) else None

        chapter.sort(key=lambda r: int(r["para"]))
        turns = dialogue_qa.review_turns(chapter, names, resolve, labeled=labeled, exceptions=qa_pairs)
        for row, turn in zip(chapter, turns):
            hint = turn["hint"]
            for field in ("speaker", "listener"):
                if hint.get(field):
                    totals[field] += 1
            if hint.get("speaker") and hint.get("listener"):
                totals["pair"] += 1
            if hint.get("ambiguous"):
                totals["ambiguous"] += 1
            if turn["issues"] or hint.get("ambiguous"):
                messages = turn["issues"] or ["Dấu hiệu EN mâu thuẫn hoặc có nhiều người nghe"]
                note = " · ".join(messages)
                if turn.get("speaker"):
                    note = f"{turn['speaker']} → {turn['listener'] or '?'} · {note}"
                if hint.get("evidence"):
                    note += " · " + ", ".join(hint["evidence"])
                findings.append(dict(chapter=ch, para=turn["para"], message=note,
                                     source=row["source_en"], target=row.get("target_vi") or ""))
    return totals, findings


def dialogue_summary(totals, findings):
    return (f"Gợi ý người nói {totals['speaker']} · Người nghe {totals['listener']} · "
            f"Đủ hai vai {totals['pair']} · Mơ hồ {totals['ambiguous']} · Cần xem {len(findings)}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--xlsx", help="file Excel annotation_sheet")
    ap.add_argument("--en", help="file .txt bản gốc EN (dùng cùng --vi và --unlabeled)")
    ap.add_argument("--vi", help="file .txt bản dịch VI (dùng cùng --en và --unlabeled)")
    ap.add_argument("--seed", required=True, help="thư mục chứa characters.csv, pronoun_rules.csv, glossary.csv")
    ap.add_argument("--chapters", help="lọc chương, vd 1-2 hoặc 3,4")
    ap.add_argument("--unlabeled", action="store_true", help="chạy chế độ kiểm tra thô không dùng nhãn")
    ap.add_argument("--include-unconfirmed", action="store_true", help="kiểm luôn dòng chưa confirmed=Y trong Excel")
    ap.add_argument("--out", help="ghi báo cáo ra file .md")
    ap.add_argument("--rules", help="CSV quy tắc thử riêng, thay cho pronoun_rules.csv trong seed")
    ap.add_argument("--qa-pairs", help="CSV ngoại lệ QA theo chương, đoạn và vai cho dữ liệu có nhãn")
    a = ap.parse_args()

    if a.xlsx:
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            rows = read_rows(a.xlsx)
    elif a.en and a.vi:
        rows = rows_from_txt(a.en, a.vi)
        a.unlabeled = True
    else:
        ap.error("Cần truyền --xlsx hoặc cặp --en và --vi.")

    if a.chapters:
        from stage1 import parse_chapters
        wanted = parse_chapters(a.chapters)
        rows = [r for r in rows if int(r["chapter"]) in wanted]

    chars, rules, gloss = load_seed(a.seed)
    if a.rules:
        rules = read_csv(a.rules)
    lines = []

    pairs = load_qa_pairs(a.qa_pairs) if a.qa_pairs and not a.unlabeled else None
    if not a.unlabeled:
        checked, missing, viols = run_labeled_qa(
            rows, rules, skip_unconfirmed=not a.include_unconfirmed,
            qa_pairs=pairs)
        lines.append("# Báo cáo QA đại từ bản dịch gold (có nhãn)")
        lines.append(f"- Đoạn có quy tắc {checked} · Cảnh báo theo từ {sum(bool(v['bad']) for v in viols)}"
                     f" · Nghi đảo vai {sum(bool(v['roles']) for v in viols)} · Thiếu quy tắc {sum(missing.values())}")
        lines.append("\n## Đoạn bản tham chiếu cần đối chiếu")
        for v in viols:
            lines.append(f"- [{v['ch']}:{v['para']}] {v['spk']} → {v['lst']} · {v['mode']} · {v['state']}"
                         f" · Xưng {v['self']} · Gọi {v['addr']}")
            if v["bad"]:
                lines.append("  - Cảnh báo theo từ · " + ", ".join(v["bad"]))
            for cue in v["roles"]:
                role = "tự xưng" if cue["role"] == "self" else "gọi người nghe"
                lines.append(f"  - Nghi đảo vai · “{cue['token']}” ở vai {role} · Câu {cue['sentence']} · {cue['cue']}")
            lines.append(f"  - EN · {v['source']}\n  - VI · {v['target']}")
        if not viols:
            lines.append("Không có cảnh báo.")
        if missing:
            lines.append("\n## Tổ hợp chưa có rule (chỉ tham khảo)")
            for k, n in missing.most_common():
                lines.append(f"- {k}: {n} đoạn")
    else:
        checked, pron_flags, typo_flags = run_unlabeled_qa(rows, chars, rules, gloss)
        lines.append("# Báo cáo QA thô (không nhãn)")
        lines.append(f"- Đã kiểm tra: {checked} đoạn thoại/suy nghĩ | Nghi đại từ ngoài rule chương: {len(pron_flags)} | Nghi lỗi tên/thuật ngữ: {len(typo_flags)}")
        lines.append("\n## Đại từ ngoài hợp rule của nhân vật có mặt (hoặc 'ông' ở lời dẫn)")
        for p in pron_flags:
            lines.append(f"- [{p['ch']}:{p['para']}] **{p['bad']}**\n  - VI: {p['target'][:160]}")
        if not pron_flags:
            lines.append("(không có)")
        lines.append("\n## Nghi lỗi biến thể / chính tả tên & thuật ngữ")
        for t in typo_flags:
            lines.append(f"- [{t['ch']}:{t['para']}] {t['hits']}\n  - VI: {t['target'][:160]}")
        if not typo_flags:
            lines.append("(không có)")

    totals, findings = dialogue_report(rows, chars, rules, labeled=not a.unlabeled, qa_pairs=pairs)
    lines.extend(["\n## Hội thoại · gợi ý từ EN và cảnh báo mềm", dialogue_summary(totals, findings)])
    for item in findings:
        lines.append(f"- [{item['chapter']}:{item['para']}] {item['message']}\n"
                     f"  - EN · {item['source']}\n  - VI · {item['target']}")
    report = "\n".join(lines)
    print(report)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            f.write(report + "\n")
        print(f"\nĐã ghi báo cáo: {a.out}")


if __name__ == "__main__":
    main()
