"""check_chapter_files.py - kiểm tra nhanh 2 file .txt (EN + VI) TRƯỚC KHI chạy align_clean.py.
Không cần cài thêm gì, không đụng DB, không ghi file.

  python check_chapter_files.py --en chapter_5_10_en.txt --vi chuong_5_10_vi.txt

Kiểm tra: mã hóa, tiêu đề chương hai file, số chương khớp nhau, số đoạn mỗi chương (EN so với VI),
dấu ngắt cảnh, dòng rác (URL, ghi chú tác giả...), dấu ngoặc kép. Kết quả: LỖI (phải sửa) / CẢNH BÁO (nên xem) / THÔNG TIN."""
import argparse
import re
import sys
import unicodedata
from collections import Counter

# Phải giống align_clean.py (bản đã vá cho tiêu đề dạng '##### Chapter 3: Tên #####')
CH_SRC = re.compile(r"^[#\s]*Chapter\s+(\d+)\s*[:.\-]\s*(.*?)[#\s]*$", re.I)
CH_TGT = re.compile(r"^[#\s]*Chương\s+(\d+)\s*[:.\-]\s*(.*?)[#\s]*$", re.I)
LOOKS_SRC = re.compile(r"^[#\s]*Chapter\b", re.I)
LOOKS_TGT = re.compile(r"^[#\s]*Chương\b", re.I)
SEP = re.compile(r"^(\*\s*){3}$|^[-_=]{3,}$")
JUNK = re.compile(r"^[+\-_=~\s]*$")
SUSPECT = re.compile(r"https?://|wattpad|author'?s? note|\bA/N\b|translator|\bTL note|ghi chú của (tác giả|dịch giả)|"
                     r"\bvote\b|\bcomment\b|next chapter|chương (sau|tiếp)", re.I)


def read_paras(path):
    raw = open(path, "rb").read()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as e:
        raise SystemExit(f"{path}: không phải UTF-8 ({e}). Hãy lưu lại dạng UTF-8.")
    stats = dict(nfd=sum(1 for c in text if unicodedata.combining(c)), nfc_ok=unicodedata.is_normalized("NFC", text),
                 crlf=text.count("\r\n"))
    text = unicodedata.normalize("NFC", text).replace("\r", "")
    out = []
    for blk in re.split(r"\n\s*\n", text):
        p = " ".join(x.strip() for x in blk.strip().split("\n")).strip()
        if p:
            out.append(p)
    return out, stats


def split(paras, head_re, looks_re):
    chapters, cur, ignored, odd = {}, None, [], []
    for p in paras:
        m = head_re.match(p)
        if m:
            cur = int(m.group(1))
            if cur in chapters:
                odd.append(f"chương {cur} xuất hiện hai lần")
            chapters[cur] = dict(title=m.group(2), paras=[], sep=0, junk=0, suspect=[])
            continue
        if looks_re.match(p) and len(p) < 120:
            odd.append(f"dòng giống tiêu đề nhưng KHÔNG khớp định dạng: {p[:80]!r}")
        if cur is None:
            ignored.append(p)
            continue
        if SEP.match(p):
            chapters[cur]["sep"] += 1
            continue
        if JUNK.match(p):
            chapters[cur]["junk"] += 1
            continue
        chapters[cur]["paras"].append(p)
        if SUSPECT.search(p):
            chapters[cur]["suspect"].append(p[:90])
    return chapters, ignored, odd


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--en", required=True)
    ap.add_argument("--vi", required=True)
    a = ap.parse_args()

    errors, warns, infos = [], [], []
    en_p, en_s = read_paras(a.en)
    vi_p, vi_s = read_paras(a.vi)
    en, en_ign, en_odd = split(en_p, CH_SRC, LOOKS_SRC)
    vi, vi_ign, vi_odd = split(vi_p, CH_TGT, LOOKS_TGT)

    for name, st in (("EN", en_s), ("VI", vi_s)):
        if st["nfd"] and not st["nfc_ok"]:
            infos.append(f"{name}: có {st['nfd']} ký tự tổ hợp (chữ có dấu dạng NFD). align_clean.py tự chuyển sang NFC nên không sao")
        if st["crlf"]:
            infos.append(f"{name}: xuống dòng kiểu Windows (CRLF), không sao")
    if not en:
        errors.append("EN: KHÔNG thấy tiêu đề chương nào (dạng 'Chapter 3: Tên' hoặc '##### Chapter 3: Tên #####'). "
                      "align_clean.py sẽ không tạo được Excel")
    if not vi:
        errors.append("VI: KHÔNG thấy tiêu đề chương nào (dạng 'Chương 3: Tên')")
    for m in en_odd:
        warns.append("EN: " + m)
    for m in vi_odd:
        warns.append("VI: " + m)
    if en_ign:
        infos.append(f"EN: {len(en_ign)} khối nằm trước chương đầu sẽ bị bỏ qua (thường là phần đầu file: tên truyện, tác giả, nguồn). "
                     f"Khối đầu: {en_ign[0][:70]!r}")
    if vi_ign:
        warns.append(f"VI: {len(vi_ign)} khối nằm trước chương đầu sẽ bị bỏ qua. Khối đầu: {vi_ign[0][:70]!r}")

    if en and vi:
        only_en, only_vi = sorted(set(en) - set(vi)), sorted(set(vi) - set(en))
        if only_en:
            errors.append(f"Chương chỉ có ở EN: {only_en}")
        if only_vi:
            errors.append(f"Chương chỉ có ở VI: {only_vi}")
        nums = sorted(set(en) | set(vi))
        gaps = [n for n in range(nums[0], nums[-1] + 1) if n not in nums]
        if gaps:
            warns.append(f"Số chương bị nhảy cóc: thiếu {gaps}")
        infos.append(f"Chương: {nums[0]}–{nums[-1]} ({len(nums)} chương)")

    print(f"{'chương':<8}{'đoạn EN':>9}{'đoạn VI':>9}{'lệch':>6}{'ngắt cảnh EN':>14}{'ngắt cảnh VI':>14}  tiêu đề EN")
    for ch in sorted(set(en) & set(vi)):
        ne, nv = len(en[ch]["paras"]), len(vi[ch]["paras"])
        diff = nv - ne
        mark = ""
        if diff and abs(diff) / max(ne, 1) > 0.03:
            mark = "  <- lệch nhiều"
            warns.append(f"Chương {ch}: EN {ne} đoạn, VI {nv} đoạn (lệch {diff:+d}); ghép sẽ có nhiều dòng 'gộp' / thiếu bản dịch")
        elif diff:
            infos.append(f"Chương {ch}: lệch {diff:+d} đoạn, align_clean sẽ tự gộp/tách")
        print(f"{ch:<8}{ne:>9}{nv:>9}{diff:>6}{en[ch]['sep']:>14}{vi[ch]['sep']:>14}  {en[ch]['title'][:40]}{mark}")
        if en[ch]["sep"] == 0 and vi[ch]["sep"] > 0:
            infos.append(f"Chương {ch}: ngắt cảnh chỉ có ở bản VI ({vi[ch]['sep']}); scene_break trong Excel lấy từ bản dịch")
        if vi[ch]["sep"] == 0 and en[ch]["sep"] == 0:
            infos.append(f"Chương {ch}: KHÔNG có dấu ngắt cảnh ở cả hai bản, chương sẽ là một cảnh duy nhất")
        for side, d in (("EN", en), ("VI", vi)):
            for s in d[ch]["suspect"][:3]:
                warns.append(f"{side} chương {ch}: dòng nghi là rác/ghi chú: {s!r}")

    for name, d in (("EN", en), ("VI", vi)):
        allp = [p for c in d.values() for p in c["paras"]]
        straight = sum(p.count('"') for p in allp)
        curly = sum(p.count("“") + p.count("”") for p in allp)
        unbalanced = sum(1 for p in allp if p.count('"') % 2 == 1 or p.count("“") != p.count("”"))
        infos.append(f"{name}: dấu ngoặc kép thẳng {straight}, cong {curly}; đoạn ngoặc kép không cân: {unbalanced}")

    print()
    for title, items in (("LỖI (phải sửa trước khi chạy align_clean.py)", errors), ("CẢNH BÁO (nên xem)", warns), ("THÔNG TIN", infos)):
        if items:
            print(f"## {title}")
            for it in items:
                print("-", it)
            print()
    verdict = "KHÔNG ĐẠT" if errors else ("ĐẠT (có cảnh báo)" if warns else "ĐẠT")
    print("KẾT LUẬN:", verdict)
    sys.exit(1 if errors else 0)


if __name__ == "__main__":
    main()