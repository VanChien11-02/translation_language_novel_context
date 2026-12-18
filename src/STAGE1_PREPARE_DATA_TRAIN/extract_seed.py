r"""extract_seed.py - tự động phát hiện nhân vật / nhóm / thuật ngữ mới từ file .txt
và đề xuất (hoặc nối vào) characters.csv / glossary.csv.

Chạy thử (chỉ lọc ứng viên bằng Python, không tốn API, không cần cài google-genai):
  python extract_seed.py --en source_en.txt --seed-dir ...\seed --offline

Chỉ quét một khoảng chương trong file lớn (vd 51-70 hoặc 51,55,60-70):
  python extract_seed.py --en chapter_1_100_en.txt --vi chuong_1_100_vi.txt --seed-dir ...\seed --chapters 51-70

Chạy thử với Gemini (chỉ gửi các đoạn đã lọc, chưa sửa CSV):
  python extract_seed.py --en source_en.txt --vi target_vi.txt --seed-dir ...\seed

Ghi nối vào characters.csv (và glossary.csv nếu có --with-glossary):
  python extract_seed.py --en source_en.txt --vi target_vi.txt --seed-dir ...\seed --apply

Quy tắc ghi (--apply): chỉ ghi vào CSV những mục ĐÁNG TIN:
  - nhân vật: tên phải xuất hiện nguyên văn trong bản gốc;
  - nhóm: mọi thành viên phải là nhân vật đã có (hoặc vừa được ghi), và chưa có nhóm cùng thành viên;
  - thuật ngữ: phải xuất hiện nguyên văn trong bản gốc.
Các mục còn lại KHÔNG bị bỏ: chúng được ghi vào characters_review.csv / glossary_review.csv (kèm cột reason)
để bạn xem và tự chuyển sang file chính nếu muốn. Trước khi ghi, file CSV cũ được sao lưu thành *.bak.
"""
import argparse
import csv
import hashlib
import os
import re
import shutil
import sys
import time
from collections import Counter
from pathlib import Path

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from check_chapter_files import CH_SRC, CH_TGT, LOOKS_SRC, LOOKS_TGT, read_paras, split
from slice_chapters import parse_chapters
from steps.step4_seed_lookup import read_csv
import seed_layout

STOP = {
    "i", "the", "a", "an", "and", "but", "or", "so", "yet", "for", "nor", "if",
    "when", "while", "then", "there", "here", "this", "that", "these", "those",
    "it", "he", "she", "they", "we", "you", "in", "on", "at", "by", "to",
    "from", "with", "of", "as", "even", "still", "just", "only",
    # thán từ / từ hay đứng đầu câu thoại (tránh nhận nhầm là tên riêng)
    "huh", "ugh", "okay", "ok", "yeah", "yes", "no", "well", "oh", "ah", "hey", "hmm", "damn",
    "please", "sorry", "thank", "thanks", "maybe", "let", "what", "why", "how", "who", "now",
    "wait", "sure", "right", "come", "look", "listen",
}
# từ gợi ý một cụm là tổ chức / địa danh (nên vào glossary, không phải characters)
ORG_HINT = {"team", "squad", "pmc", "market", "academy", "school", "council", "club", "union", "company",
            "corp", "gang", "force", "office", "district", "city", "tower", "building", "society",
            "committee", "department", "branch"}
CHAR_COLS = ["name", "kind", "gender", "display_vi", "third_person", "speech_style", "aliases", "description"]
GLOSS_COLS = ["source", "target", "type", "do_not_translate", "variants", "note"]


# ---------------------------------------------------------------- Schema đầu ra (nạp muộn: --offline không cần pydantic)
_MODELS = {}


def models():
    if not _MODELS:
        from typing import Literal

        from pydantic import BaseModel

        class NewCharacter(BaseModel):
            name: str
            kind: Literal["person", "group"]
            gender: Literal["male", "female", "unknown"] = "unknown"
            display_vi: str = ""
            third_person: str = ""
            speech_style: str = ""
            aliases: str = ""
            description: str = ""

        class NewGlossary(BaseModel):
            source: str
            target: str
            type: Literal["place", "organization", "skill", "item", "honorific", "sfx", "term"]
            do_not_translate: bool = False
            variants: str = ""
            note: str = ""

        class ChapterExtract(BaseModel):
            characters: list[NewCharacter]
            glossary: list[NewGlossary] = []

        _MODELS.update(NewCharacter=NewCharacter, NewGlossary=NewGlossary, ChapterExtract=ChapterExtract)
    return _MODELS


# ---------------------------------------------------------------- Prompt & gọi Gemini
def build_prompt(ch_num, en_paras, vi_paras, known_chars, known_glossary, with_glossary):
    en_text = "\n".join(en_paras)
    vi_block = ""
    if vi_paras:
        vi_block = "\n\n[TRÍCH ĐOẠN BẢN DỊCH TIẾNG VIỆT TƯƠNG ỨNG]\n" + "\n".join(vi_paras)

    gloss_rule = (
        "2. `glossary`:\n"
        "   - Trích thêm các địa danh, tổ chức, biệt đội, thuật ngữ đặc thù, tiếng động (sfx) MỚI chưa có trong danh sách đã biết.\n"
        "   - `target` BẮT BUỘC là từ/cụm từ dịch trực tiếp xuất hiện trong bản VI (vd `BÙM!`, `BÍPÍPÍP!!!`, `Vạn Sự Ốc 68`), "
        "TUYỆT ĐỐI KHÔNG ghi câu giải thích mô tả (như `Tiếng nổ lớn`, `Tiếng súng liên thanh`) vào `target`; mọi giải thích ghi bằng tiếng Việt vào `note`.\n"
        if with_glossary
        else "2. `glossary`: Để danh sách rỗng [].\n"
    )

    return f"""Bạn đang phân tích các trích đoạn đã lọc của Chương {ch_num} (tiểu thuyết Blue Archive, bản gốc EN).
Nhiệm vụ: tìm NHÂN VẬT MỚI, NHÓM ĐỐI THOẠI MỚI (và thuật ngữ nếu được yêu cầu) CHƯA CÓ trong danh sách đã biết.

[NHÂN VẬT ĐÃ BIẾT - KHÔNG TRẢ LẠI]
{", ".join(known_chars) or "(trống)"}

[THUẬT NGỮ ĐÃ BIẾT - KHÔNG TRẢ LẠI]
{", ".join(known_glossary) or "(trống)"}

QUY TẮC QUAN TRỌNG:
1. `characters`:
   - `kind = "person"`: chỉ gồm nhân vật có tên riêng (vd: Wakamo, Chinatsu) hoặc nhân vật ẩn danh CÓ LỜI THOẠI quan trọng chưa có tên (vd đặt tên gợi ý ngắn bằng tiếng Anh như `Prefect Team Head` và giải thích rõ trong `description`).
   - KHÔNG đưa địa danh, trường học, tổ chức, phe phái (vd Gehenna, Trinity, Kaiser PMC, Prefect Team, Arius Squad, Black Market) vào `characters`.
   - KHÔNG đưa phần tên/họ nói lắp dở dang (vd `Rikuha` khi nhân vật định giới thiệu `Rikuhachima Aru`) thành nhân vật riêng.
   - `kind = "group"`: khi có từ 2 nhân vật cùng nói hoặc bị gọi chung cùng lúc (vd: `Saori, Wakamo`). Tên nhóm BẮT BUỘC ngăn cách bằng dấu phẩy + khoảng trắng (`, `).
   - `name` dùng tên gọi chính ngắn gọn nhất trong truyện (vd `Wakamo`, không ghi họ tên dài nếu truyện chỉ gọi tên).
   - `third_person`: nếu bản VI gọi rõ đại từ ngôi 3 (vd `cô / cô ấy`), điền vào; chưa chắc thì để trống `""`.
   - `description` và `speech_style` viết bằng tiếng Việt (nếu chưa rõ `speech_style` thì để trống `""`, không ghi `"unknown"`).
{gloss_rule}
[TRÍCH ĐOẠN BẢN GỐC TIẾNG ANH - CHƯƠNG {ch_num}]
{en_text}{vi_block}
"""


def call_gemini(client_holder, model, prompt, cache_dir=None, ch_num=None, use_cache=True, retries=3):
    """Gọi Gemini có lưu cache trên đĩa để lần chạy --apply kế tiếp dùng lại ngay, không gọi API lần 2."""
    M = models()
    cpath = None
    if cache_dir:
        os.makedirs(cache_dir, exist_ok=True)
        h = hashlib.sha256(f"{model}|{prompt}".encode("utf-8")).hexdigest()[:20]
        tag = f"ch{ch_num}_" if ch_num is not None else ""
        cpath = os.path.join(cache_dir, f"extract_{tag}{h}.json")
        if use_cache and os.path.exists(cpath):
            raw = open(cpath, encoding="utf-8").read()
            return M["ChapterExtract"].model_validate_json(raw), True

    from auto_label import load_gemini

    if client_holder.get("client") is None:
        client_holder["client"], client_holder["types"] = load_gemini()
    client, types = client_holder["client"], client_holder["types"]

    for attempt in range(1, retries + 1):
        try:
            resp = client.models.generate_content(
                model=model,
                contents=prompt,
                config=types.GenerateContentConfig(
                    temperature=0,
                    response_mime_type="application/json",
                    response_schema=M["ChapterExtract"],
                ),
            )
            parsed = M["ChapterExtract"].model_validate_json(resp.text)
            if cpath:
                with open(cpath, "w", encoding="utf-8") as f:
                    f.write(resp.text)
            return parsed, False
        except Exception as e:
            if attempt >= retries:
                raise
            wait = 2 ** attempt
            print(f"   lỗi gọi API ({type(e).__name__}: {str(e)[:80]}), thử lại sau {wait}s...")
            time.sleep(wait)
    raise RuntimeError("Gọi Gemini thất bại")


# ---------------------------------------------------------------- Hậu kiểm & ghi CSV
def count_hits(name, text):
    rx = re.compile(r"(?<![A-Za-z0-9])" + re.escape(name) + r"(?![A-Za-z0-9])", re.I)
    return len(rx.findall(text))


def append_csv(path, fieldnames, new_rows, backup=True):
    """Nối dòng vào CSV. Nếu file đã có thì GHI THEO ĐÚNG HEADER của file (không theo thứ tự cột mặc định)
    và sao lưu thành <file>.bak trước khi sửa."""
    exists = os.path.exists(path) and os.path.getsize(path) > 0
    cols, need_nl = list(fieldnames), False
    if exists:
        with open(path, encoding="utf-8-sig", newline="") as rf:
            header = next(csv.reader(rf), None)
        if header:
            missing = [c for c in fieldnames if c not in header]
            if missing:
                print(f"   ! {os.path.basename(path)} không có cột {missing}: các cột này bị bỏ qua khi ghi")
            cols = header
        if backup:
            shutil.copyfile(path, seed_layout.backup(path))
        with open(path, "rb") as rf:
            rf.seek(-1, os.SEEK_END)
            need_nl = rf.read(1) != b"\n"

    with open(path, "a", encoding="utf-8-sig", newline="") as f:
        if need_nl:
            f.write("\n")
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        if not exists:
            w.writeheader()
        for r in new_rows:
            w.writerow({c: r.get(c, "") for c in cols})


def looks_like_sfx(p, masked):
    """Tiếng động ngắn đứng riêng một đoạn: <=3 từ, không phải lời thoại; viết HOA, kết thúc bằng !/... hoặc chỉ 1 từ"""
    s = p.strip()
    if len(s) > 25 or len(s.split()) > 3 or s[:1] in ('"', "'", "“", "‘"):
        return False
    core = s.strip(" .,!?~…")
    if not core or core.lower() in STOP:
        return False
    if not masked.strip(" _.,!?~"):          # đoạn chỉ gồm tên đã biết
        return False
    return core.isupper() or s.endswith(("!", "...", "…")) or len(s.split()) == 1   # 'Creak.', 'Tuk.' cũng là tiếng động


def find_new_candidates(en_ch, known_names, include_short_sfx=False, ctx_n=2):
    """Quét cụm viết hoa lạ. Trả về (counts, first_ctx, all_ctx); all_ctx giữ tối đa ctx_n đoạn ví dụ cho mỗi ứng viên."""
    known_sorted = sorted(known_names, key=len, reverse=True)
    known_rx = (
        re.compile(r"(?<![A-Za-z0-9])(" + "|".join(re.escape(k) for k in known_sorted) + r")(?![A-Za-z0-9])", re.I)
        if known_sorted else None
    )
    counts = Counter()
    all_ctx = {}  # candidate -> [(ch, para_idx, para_text), ...]
    for ch, data in sorted(en_ch.items()):
        for idx, p in enumerate(data["paras"], 1):
            masked = known_rx.sub(" _ ", p) if known_rx else p
            hits = []
            # 1) Từ/cụm viết hoa ở giữa câu (sau chữ thường hoặc dấu , ; : -)
            for m in re.finditer(r"(?<=[a-z,;:\-]\s)([A-Z][a-zA-Z]{2,}(?:\s+[A-Z][a-zA-Z]{2,})*)\b", masked):
                parts = m.group(1).split()
                while parts and parts[0].lower() in STOP:
                    parts.pop(0)
                if parts:
                    hits.append(" ".join(parts))
            # 2) Cụm >= 2 từ viết hoa ở đầu câu / đầu lời thoại (vd: Prefect Team, Black Market...)
            for m in re.finditer(r"(?:^|[.!?]\s+|[\"'‘“]\s*)([A-Z][a-zA-Z]{2,}(?:\s+[A-Z][a-zA-Z]{2,})+)\b", masked):
                parts = m.group(1).split()
                while parts and parts[0].lower() in STOP:
                    parts.pop(0)
                if len(parts) >= 2:
                    hits.append(" ".join(parts))
            # 3) Tiếng động ngắn đứng riêng 1 đoạn (khi trích glossary)
            if include_short_sfx and looks_like_sfx(p, masked):
                hits.append(p.strip())
            for w in hits:
                counts[w] += 1
                lst = all_ctx.setdefault(w, [])
                if len(lst) < ctx_n and not any(c == ch and i == idx for c, i, _ in lst):
                    lst.append((ch, idx, p))
    first_ctx = {w: v[0] for w, v in all_ctx.items()}
    return counts, first_ctx, all_ctx


def split_variants(v):
    return [x.strip() for x in re.split(r"[|;]", v or "") if x.strip()]


def classify_chars(found, old_chars):
    """Chia ứng viên thành (đáng tin -> ghi vào CSV, cần xem -> chỉ ghi vào file review kèm lý do)."""
    persons = {r["name"].strip().lower() for r in old_chars if (r.get("kind") or "person") == "person"}
    persons |= {c["name"].lower() for c in found if c["kind"] == "person" and (c["_hits"] or 0) >= 1}
    group_sets = {frozenset(x.strip().lower() for x in r["name"].split(",")) for r in old_chars if r.get("kind") == "group"}
    ok, review = [], []
    for c in found:
        if c["kind"] == "person":
            if (c["_hits"] or 0) >= 1:
                ok.append(c)
            else:
                review.append((c, "tên không xuất hiện nguyên văn trong bản gốc (có thể là tên gợi ý cho nhân vật ẩn danh)"))
            continue
        members = sorted({x.strip() for x in c["name"].split(",") if x.strip()}, key=lambda s: s.lower())
        if len(members) >= 2:
            c["name"] = ", ".join(members)
        unknown = [m for m in members if m.lower() not in persons]
        key = frozenset(m.lower() for m in members)
        if len(members) < 2:
            review.append((c, "nhóm chỉ có 1 thành viên"))
        elif unknown:
            review.append((c, f"thành viên chưa có trong characters.csv: {unknown}"))
        elif key in group_sets:
            review.append((c, "đã có nhóm cùng thành viên (có thể khác thứ tự)"))
        else:
            ok.append(c)
            group_sets.add(key)
    return ok, review


def main(argv=None, *, proposal_cache=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--en", required=True)
    ap.add_argument("--vi", help="tuỳ chọn: bản dịch tiếng Việt nếu đã có")
    ap.add_argument("--seed-dir", required=True)
    ap.add_argument("--chapters", help="lọc chương cần quét, vd 51-70 hoặc 51,55,60-70 (mặc định: toàn bộ)")
    # ap.add_argument("--model", default="gemini-2.5-flash")
    ap.add_argument("--model", default="gemini-3.1-flash-lite")
    ap.add_argument("--with-glossary", action="store_true")
    ap.add_argument("--offline", action="store_true", help="chỉ lọc ứng viên bằng Python, không gọi Gemini")
    ap.add_argument("--apply", action="store_true", help="ghi nối vào CSV (mặc định chỉ xem trước)")
    ap.add_argument("--no-cache", action="store_true", help="bắt buộc gọi lại Gemini API thay vì dùng cache lần chạy trước")
    ap.add_argument("--ctx-per-candidate", type=int, default=2, help="số đoạn ví dụ gửi cho mỗi ứng viên (mặc định 2)")
    a = ap.parse_args(argv)

    chars_path = os.path.join(a.seed_dir, "characters.csv")
    gloss_path = os.path.join(a.seed_dir, "glossary.csv")
    old_chars = read_csv(chars_path)
    old_gloss = read_csv(gloss_path) if os.path.exists(gloss_path) else []
    side = seed_layout.auxiliary(a.seed_dir)
    if side and proposal_cache is None:
        for items, file in ((old_chars, "characters.csv"), (old_gloss, "glossary.csv")):
            pending = side / "review" / file
            if pending.is_file():
                items.extend(read_csv(pending))

    seen_chars = {r["name"].strip().lower() for r in old_chars}
    for r in old_chars:                                    # họ tên đầy đủ / biệt danh trong aliases cũng coi là đã biết
        seen_chars |= {v.lower() for v in split_variants(r.get("aliases"))}
    seen_gloss = {r["source"].strip().lower() for r in old_gloss}
    for r in old_gloss:                                    # biến thể viết sai (vd Shcale) cũng coi là đã biết
        seen_gloss |= {v.lower() for v in split_variants(r.get("variants"))}

    en_p, _ = read_paras(a.en)
    en_ch, _, _ = split(en_p, CH_SRC, LOOKS_SRC)
    if not en_ch:
        raise SystemExit("Không tìm thấy chương nào trong file EN. Hãy chạy check_chapter_files.py để kiểm tra tiêu đề.")

    wanted = None
    if a.chapters:
        try:
            wanted = parse_chapters(a.chapters)
        except ValueError as e:
            raise SystemExit(f"LỖI --chapters: {e}")
        en_ch = {ch: data for ch, data in en_ch.items() if ch in wanted}
        if not en_ch:
            raise SystemExit(f"Không có chương nào khớp --chapters {a.chapters} trong file EN.")
        kept = sorted(en_ch)
        missing_en = sorted(wanted - set(kept))
        print(f"Lọc chương (--chapters {a.chapters}): {len(kept)} chương (Ch.{kept[0]}..Ch.{kept[-1]})"
              + (f"; thiếu trong EN: {missing_en}" if missing_en else ""))

    vi_ch = {}
    if a.vi:
        vi_p, _ = read_paras(a.vi)
        vi_ch, _, _ = split(vi_p, CH_TGT, LOOKS_TGT)
        if wanted is not None:
            vi_ch = {ch: data for ch, data in vi_ch.items() if ch in wanted}
            missing_vi = sorted(set(en_ch) - set(vi_ch))
            if missing_vi:
                print(f"! Cảnh báo: thiếu bản dịch VI cho các chương {missing_vi}")

    all_en = "\n".join(p for c in en_ch.values() for p in c["paras"])
    known_all = [r["name"] for r in old_chars] + [r["source"] for r in old_gloss]
    for r in old_chars:
        known_all += split_variants(r.get("aliases"))
    for r in old_gloss:
        known_all += split_variants(r.get("variants"))
    counts, first_ctx, all_ctx = find_new_candidates(en_ch, known_all, include_short_sfx=a.with_glossary,
                                                    ctx_n=max(1, a.ctx_per_candidate))

    if a.offline:
        rows = sorted(((count_hits(w, all_en), w) for w in counts), reverse=True)
        if proposal_cache is not None:
            return [("character", dict(name=w, _hits=total, _ch=first_ctx[w][0], _para=first_ctx[w][1]))
                    for total, w in rows]
        print(f"Ứng viên mới lọc được ({len(counts)}), xếp theo số lần xuất hiện thật trong văn bản:")
        for total, w in rows:
            ch, idx, p = first_ctx[w]
            hint = "  [gợi ý: tổ chức/địa danh -> glossary]" if any(t.lower() in ORG_HINT for t in w.split()) else ""
            print(f"  - {w:<24} (x{total}) [Ch.{ch}:{idx}]{hint} {p[:100]}")
        return

    client_holder = {"client": None}
    cache_dir = str(proposal_cache) if proposal_cache is not None else seed_layout.cache(a.seed_dir)
    found_chars, found_gloss, failed = [], [], []

    for ch in sorted(en_ch):
        en_all = en_ch[ch]["paras"]
        picked_idx = sorted({idx for lst in all_ctx.values() for (c_num, idx, _) in lst if c_num == ch})
        if not picked_idx:
            print(f"Ch.{ch}: không có ứng viên mới -> bỏ qua gọi Gemini.")
            continue

        en_filtered = [f"[Đoạn {i}] {en_all[i - 1]}" for i in picked_idx]
        vi_all = vi_ch.get(ch, {}).get("paras", [])
        vi_filtered = None
        if vi_all:
            if len(vi_all) == len(en_all):
                vi_indices = picked_idx
            else:
                # Nếu số đoạn EN/VI hơi lệch, lấy thêm lân cận +-1 để không sót câu dịch tương ứng
                vi_indices = sorted({j for i in picked_idx for j in (i - 1, i, i + 1) if 1 <= j <= len(vi_all)})
            vi_filtered = [f"[Đoạn {j}] {vi_all[j - 1]}" for j in vi_indices]

        known_c = [r["name"] for r in old_chars] + [r["name"] for r in found_chars]
        known_g = [r["source"] for r in old_gloss] + [r["source"] for r in found_gloss]
        prompt = build_prompt(ch, en_filtered, vi_filtered, known_c, known_g, a.with_glossary)
        try:
            res, from_cache = call_gemini(
                client_holder, a.model, prompt,
                cache_dir=cache_dir, ch_num=ch, use_cache=not a.no_cache,
            )
            if from_cache:
                print(f"Ch.{ch}: lấy từ cache ({len(en_filtered)}/{len(en_all)} đoạn, không gọi lại API)...")
            else:
                print(f"Ch.{ch}: đã gửi {len(en_filtered)}/{len(en_all)} đoạn đã lọc tới {a.model}...")
        except Exception as e:                             # một chương lỗi không làm mất kết quả các chương khác
            print(f"   ! Ch.{ch}: gọi Gemini thất bại ({type(e).__name__}: {str(e)[:120]}), bỏ qua chương này")
            failed.append(ch)
            continue

        for c in res.characters:
            name = ", ".join(x.strip() for x in c.name.split(",")) if c.kind == "group" else c.name.strip()
            if not name or name.lower() in seen_chars:
                continue
            seen_chars.add(name.lower())
            seen_chars |= {v.lower() for v in split_variants(getattr(c, "aliases", ""))}
            hits = count_hits(name, all_en) if c.kind == "person" else None
            found_chars.append(dict(
                name=name, kind=c.kind, gender="" if c.gender == "unknown" else c.gender,
                display_vi=c.display_vi or name, third_person=c.third_person,
                speech_style=c.speech_style, aliases=getattr(c, "aliases", ""), description=c.description,
                _hits=hits, _ch=ch,
            ))

        for g in res.glossary:
            src = g.source.strip()
            if not src or src.lower() in seen_gloss:
                continue
            seen_gloss.add(src.lower())
            found_gloss.append(dict(
                source=src, target=g.target.strip(), type=g.type,
                do_not_translate=1 if g.do_not_translate else 0, variants=g.variants, note=g.note,
                _hits=count_hits(src, all_en), _ch=ch,
            ))

    if proposal_cache is not None:
        if failed:
            raise ValueError(f"Gemini chưa hoàn tất chương {failed}.")
        return [("character", r) for r in found_chars] + [("glossary", r) for r in found_gloss]
    ok_chars, review_chars = classify_chars(found_chars, old_chars)
    ok_gloss = [g for g in found_gloss if g["_hits"] >= 1]
    review_gloss = [(g, "thuật ngữ không xuất hiện nguyên văn trong bản gốc") for g in found_gloss if g["_hits"] < 1]

    print(f"\nPhát hiện {len(found_chars)} nhân vật/nhóm mới: {len(ok_chars)} đáng tin, {len(review_chars)} cần xem")
    for c in ok_chars:
        hits_txt = f" [hits={c['_hits']}]" if c["_hits"] is not None else ""
        print(f"  + [SẼ GHI] Ch.{c['_ch']}: {c['name']} ({c['kind']}, {c['gender'] or '?'}){hits_txt} - {c['description']}")
    for c, why in review_chars:
        print(f"  ? [CẦN XEM, không ghi vào characters.csv] Ch.{c['_ch']}: {c['name']} ({c['kind']}) - {why}")

    if a.with_glossary:
        print(f"\nPhát hiện {len(found_gloss)} thuật ngữ/SFX mới: {len(ok_gloss)} đáng tin, {len(review_gloss)} cần xem")
        for g in ok_gloss:
            print(f"  + [SẼ GHI] Ch.{g['_ch']}: {g['source']} -> {g['target']} [{g['type']}]")
        for g, why in review_gloss:
            print(f"  ? [CẦN XEM] Ch.{g['_ch']}: {g['source']} -> {g['target']} [{g['type']}] - {why}")
    if failed:
        print(f"\n! Các chương gọi API thất bại (chạy lại để thử): {failed}")

    if not a.apply:
        print("\n[XEM TRƯỚC] Chưa ghi file. Thêm --apply để nối vào CSV (sẽ dùng lại cache, không gọi lại API).")
        return

    if ok_chars:
        chars_path = seed_layout.proposal(a.seed_dir, "characters.csv")
        append_csv(chars_path, CHAR_COLS, ok_chars)
        print(f"Đã nối {len(ok_chars)} dòng vào {chars_path}")
    if review_chars:
        p = seed_layout.proposal(a.seed_dir, "characters_review.csv")
        append_csv(p, CHAR_COLS + ["reason"], [dict(c, reason=why) for c, why in review_chars], backup=False)
        print(f"Đã ghi {len(review_chars)} dòng CẦN XEM vào {p}")
    if a.with_glossary and ok_gloss:
        gloss_path = seed_layout.proposal(a.seed_dir, "glossary.csv")
        append_csv(gloss_path, GLOSS_COLS, ok_gloss)
        print(f"Đã nối {len(ok_gloss)} dòng vào {gloss_path}")
    if a.with_glossary and review_gloss:
        p = seed_layout.proposal(a.seed_dir, "glossary_review.csv")
        append_csv(p, GLOSS_COLS + ["reason"], [dict(g, reason=why) for g, why in review_gloss], backup=False)
        print(f"Đã ghi {len(review_gloss)} dòng CẦN XEM vào {p}")


if __name__ == "__main__":
    main()
