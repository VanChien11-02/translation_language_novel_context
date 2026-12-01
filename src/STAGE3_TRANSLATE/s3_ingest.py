"""s3_ingest.py - NHẬP CHƯƠNG MỚI (chỉ có tiếng Anh) vào DB và làm sạch nguồn, để Stage 3 dịch.

Khác step13_ingest.py (chương ĐÃ có bản dịch người, cần --vi): ở đây chỉ có --en. Dùng lại code của Stage 1:
  đọc / tách chương / chuẩn hóa ngoặc kép: align_clean (read_paras, norm_src, split_chapters)   | mode: para_mode.guess_mode
  chống ghi đè: step13_ingest.plan_chapter (chương đã có đoạn thì bỏ qua; chương có đoạn đã xác nhận nhãn không bao giờ bị ghi đè)

Làm sạch (thấy ở chương 91-100, xem s3_report):
  - bỏ chữ thừa đầu đoạn:  Text "Have a drink..."  ->  "Have a drink..."
  - bỏ KHỐI GHI CHÚ cuối chương (dòng giải nghĩa kanji, 'P/s:', ghi chú dịch giả); danh sách đoạn bị bỏ ghi ra --csv để kiểm tra
  - đánh lại số đoạn liên tục 1..n (đoạn nào bị bỏ đều nằm cuối chương nên không làm lệch cờ ngắt cảnh)
Ghi vào ChapterParagraphs: TargetVI = NULL, IsConfirmed = 0, Mode đoán bằng para_mode; ChapterStatus = 'new'.
Tiêu đề: dòng 'Chapter N: Tên chương' được ghi vào Chapters.Title (thay chỗ giữ chỗ 'Chapter N' của Stage 1, không đè tiêu đề thật).
Chương ĐÃ nhập từ trước mà chưa có tiêu đề: thêm --titles-only (chỉ sửa Title, không đụng tới các đoạn).

An toàn: mặc định CHẠY THỬ (làm hết trong một transaction rồi HỦY, lỗi schema / CHECK lộ ra ở đây); thêm --apply mới lưu.

  python s3_ingest.py --en ..\\data\\source_en\\chapter_101_en.txt --chapters 101 --csv out\\ingest_101_dropped.csv
  python s3_ingest.py --en chap101.txt --as-chapter 101            # file không có dòng 'Chapter 101: ...'
  python s3_ingest.py --en ... --chapters 101-105 --apply
"""
import argparse
import csv
import os
import sys
from collections import Counter
from datetime import datetime, timezone

import s3_common as C
import s3_db as DB
import s3_report as R

import align_clean as AC
import para_mode as PM  # noqa: F401  (qua step13.to_db_rows)
import step3_import_db as S3
import step13_ingest as S13

NEW_STATUS = "new"


# ------------------------------------------------------------------ đọc + làm sạch
def load_source(path, as_chapter=None):
    """{số chương: {'title', 'paras': [(text, scene_break_before)]}} từ file EN. Với as_chapter, file không cần dòng tiêu đề."""
    paras = [AC.norm_src(p) for p in AC.read_paras(path)]
    if as_chapter is not None:
        paras.insert(0, f"Chapter {int(as_chapter)}: ")
    chapters, _ = AC.split_chapters(paras, AC.CH_SRC)
    if not chapters:
        raise ValueError("không thấy dòng tiêu đề 'Chapter N: ...' nào trong file EN (hoặc dùng --as-chapter N)")
    return chapters


def clean_chapter(chapter, paras, keep_notes=False):
    """paras: [(text, scene_break_before)] của một chương. Trả về (rows, dropped, flags_total):
      rows    : [{'chapter', 'para' (1..n sau khi làm sạch), 'source_en', 'target_vi': None, 'conf': None, 'flags': [...], 'scene_break'}]
      dropped : [(số đoạn GỐC, 'trailing_note', text)] các đoạn của khối ghi chú cuối chương. Chữ thừa đầu đoạn chỉ bị cắt (cờ
                'stray_prefix_removed'), đoạn vẫn được giữ."""
    stripped = []                                                         # (số đoạn gốc, text sau khi cắt chữ thừa, brk, flags)
    for i, (text, brk) in enumerate(paras, start=1):
        t, flags = text, []
        m = R._STRAY_PREFIX.match(t)
        if m:
            t = t[m.end():].strip()
            flags.append("stray_prefix_removed")
        stripped.append((i, t, brk, flags))
    items = [(i, bool(R._NOTE_START.match(t) or R._KANJI_GLOSS.match(t))) for i, t, _, _ in stripped]
    first_note = None
    if not keep_notes:
        tail = R._trailing_notes(chapter, items)
        first_note = tail[0][1] if tail else None
    rows, dropped = [], []
    for i, t, brk, flags in stripped:
        if first_note is not None and i >= first_note:                    # khối ghi chú nằm cuối chương nên không có đoạn truyện nào theo sau
            dropped.append((i, "trailing_note", t))
            continue
        if R._NOTE_START.match(t) or R._KANJI_GLOSS.match(t):
            flags.append("note_like")                                      # ghi chú nằm giữa chương: giữ lại nhưng đánh dấu
        rows.append(dict(chapter=chapter, para=len(rows) + 1, source_en=t, target_vi=None, conf=None, flags=flags, scene_break=bool(brk)))
    return rows, dropped


def prepare(chapters_src, wanted, keep_notes=False):
    """-> ({chương: {'rows', 'dropped', 'n_raw', 'warnings'}}, [ghi chú]). Chương không có trong file được ghi vào ghi chú."""
    out, notes = {}, []
    for ch in wanted:
        if ch not in chapters_src:
            notes.append(f"chương {ch}: không có trong file EN, bỏ qua")
            continue
        raw = chapters_src[ch]["paras"]
        rows, dropped = clean_chapter(ch, raw, keep_notes)
        if not rows:
            notes.append(f"chương {ch}: không còn đoạn nào sau khi làm sạch, bỏ qua")
            continue
        warns = R.source_warnings([dict(chapter=ch, para=r["para"], source=r["source_en"]) for r in rows])
        out[ch] = dict(rows=rows, dropped=dropped, n_raw=len(raw), warnings=warns, title=(chapters_src[ch].get("title") or "").strip())
    return out, notes


# ------------------------------------------------------------------ ghi DB
def placeholder_title(ch):
    return f"Chapter {ch}"                                                # step3.get_or_create_chapter ghi tiêu đề giữ chỗ này khi tạo chương


def update_titles(cur, book_id, titles):
    """Ghi tiêu đề tiếng Anh {chương: title} vào Chapters.Title, CHỈ khi tiêu đề hiện tại là rỗng hoặc chỗ giữ chỗ 'Chapter N'
    (không bao giờ đè tiêu đề thật). Trả về [(chương, 'update' | 'keep' | 'skip', ghi chú)]. Không commit."""
    out = []
    for ch, title in sorted(titles.items()):
        if not title:
            out.append((ch, "skip", "file EN không có tiêu đề cho chương này"))
            continue
        cur.execute("SELECT ChapterId, Title FROM dbo.Chapters WHERE BookId = ? AND ChapterNumber = ?", (book_id, ch))
        row = cur.fetchone()
        if not row:
            out.append((ch, "skip", "chương chưa có trong DB"))
        elif (row[1] or "").strip() and (row[1] or "").strip() != placeholder_title(ch):
            out.append((ch, "keep", f"đã có tiêu đề: {row[1]!r}"))
        else:
            cur.execute("UPDATE dbo.Chapters SET Title = ? WHERE ChapterId = ?", (title, row[0]))
            out.append((ch, "update", title))
    return out


def ingest_en(cur, book_id, chapters_rows, replace=False, status=NEW_STATUS, now=None, align_conf=None, titles=None):
    """Ghi các chương (đã qua S13.to_db_rows). Trả về [(chương, hành động, số đoạn, lý do)]. Không commit.
    align_conf: giá trị cột AlignConf cho mọi đoạn (None = NULL; nơi gọi chọn 'none' nếu cột không cho NULL).
    titles: {chương: tiêu đề EN}; ghi vào Chapters.Title nếu đang là chỗ giữ chỗ."""
    now = now or datetime.now(timezone.utc).replace(tzinfo=None)
    cache, outcomes = {}, []
    for ch in sorted(chapters_rows):
        rows = chapters_rows[ch]
        action, reason = S13.plan_chapter(*S13.existing_state(cur, book_id, ch), replace)
        if action == "skip":
            outcomes.append((ch, action, 0, reason))
            continue
        chapter_id = S3.get_or_create_chapter(cur, book_id, ch, cache)
        if action == "replace":
            cur.execute("DELETE FROM dbo.ChapterParagraphs WHERE BookId = ? AND ChapterNumber = ?", (book_id, ch))
        cur.executemany(S13.INSERT_SQL, [(book_id, chapter_id, ch, r["para"], r["source_en"], None, S3.sha(r["source_en"]),
                                          r["mode"], r["scene_break"], align_conf, r["flags"]) for r in rows])
        cur.execute("UPDATE dbo.Chapters SET ChapterStatus = ?, UpdatedAt = ? WHERE ChapterId = ?", (status, now, chapter_id))
        if (titles or {}).get(ch):
            cur.execute("UPDATE dbo.Chapters SET Title = ? WHERE ChapterId = ? AND (Title IS NULL OR Title = ?)", (titles[ch], chapter_id, placeholder_title(ch)))
        outcomes.append((ch, action, len(rows), reason))
    return outcomes


def choose_align_conf(cur):
    """Kiểm tra schema ChapterParagraphs / Chapters rồi chọn giá trị AlignConf: NULL nếu cột cho phép, ngược lại 'none'."""
    cols = DB.columns_of(cur, "ChapterParagraphs")
    by = DB.check_insert(cols, "ChapterParagraphs", ["BookId", "ChapterId", "ChapterNumber", "ParaIndex", "SourceEN", "TargetVI", "SourceHash",
                                                    "Mode", "SceneBreak", "IsConfirmed", "AlignConf", "Flags"])
    DB.check_insert(DB.columns_of(cur, "Chapters"), "Chapters", ["BookId", "ChapterNumber", "Title"])   # cột get_or_create_chapter ghi
    return None if by["alignconf"]["nullable"] else "none"


# ------------------------------------------------------------------ báo cáo
def print_table(results, notes):
    print(f"{'chương':<8}{'đoạn gốc':>9}{'còn lại':>8}{'bỏ':>5}{'chữ thừa':>9}{'cảnh':>6}  mode")
    for ch in sorted(results):
        r = results[ch]
        modes = Counter(x.get("mode") or "?" for x in r.get("db_rows", []))
        stray = sum(1 for x in r["rows"] if "stray_prefix_removed" in x["flags"])
        scenes = sum(1 for x in r["rows"] if x["scene_break"])
        print(f"{ch:<8}{r['n_raw']:>9}{len(r['rows']):>8}{len(r['dropped']):>5}{stray:>9}{scenes:>6}  "
              + ", ".join(f"{k}={v}" for k, v in sorted(modes.items())))
        print(f"    tiêu đề: {r['title']!r}" if r.get("title") else "    CẢNH BÁO: không có tiêu đề (dòng 'Chapter N: ...' trống)")
        for d in r["dropped"][:8]:
            print(f"    bỏ đoạn gốc {d[0]} ({d[1]}): {d[2][:70]!r}")
        for code, n in Counter(w[2] for w in r["warnings"]).most_common():
            print(f"    cảnh báo {code}: {n}")
    for n in notes:
        print("!", n)


def write_dropped_csv(results, path):
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        wr = csv.writer(f)
        wr.writerow(["chapter", "orig_para", "reason", "text"])
        for ch in sorted(results):
            for i, reason, text in results[ch]["dropped"]:
                wr.writerow([ch, i, reason, text])


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--en", required=True, help="file EN (có dòng 'Chapter N: ...', hoặc dùng --as-chapter)")
    ap.add_argument("--chapters", help="chương cần nhập, vd 101 hoặc 101-105 (bắt buộc nếu không có --as-chapter)")
    ap.add_argument("--as-chapter", type=int, help="coi cả file là chương này (file không có dòng tiêu đề)")
    ap.add_argument("--keep-notes", action="store_true", help="không bỏ khối ghi chú cuối chương")
    ap.add_argument("--replace-unlabeled", action="store_true", help="nhập lại chương đã có nhưng chưa xác nhận nhãn")
    ap.add_argument("--status", choices=S13.STATUSES, default=NEW_STATUS)
    ap.add_argument("--apply", action="store_true", help="lưu thật (mặc định chỉ chạy thử rồi hủy)")
    ap.add_argument("--no-db", action="store_true", help="chỉ đọc và làm sạch, không đọc/ghi DB")
    ap.add_argument("--titles-only", action="store_true",
                    help="chỉ ghi tiêu đề EN vào Chapters.Title cho chương ĐÃ nhập trước đó (không đụng tới các đoạn); cần --apply để lưu")
    ap.add_argument("--chars-csv", help="seed/characters.csv bổ sung tên nhân vật cho guess_mode")
    ap.add_argument("--csv", help="ghi danh sách đoạn bị bỏ ra file csv để kiểm tra")
    args = ap.parse_args(argv)
    if args.as_chapter is None and not args.chapters:
        ap.error("cần --chapters hoặc --as-chapter")
    wanted = [args.as_chapter] if args.as_chapter is not None else S13.parse_chapters(args.chapters)

    chapters_src = load_source(args.en, args.as_chapter)
    if args.titles_only:
        titles = {ch: (chapters_src[ch].get("title") or "").strip() for ch in wanted if ch in chapters_src}
        outcomes = DB.run_transaction(lambda cur: update_titles(cur, S3.get_book_id(cur, S3.BOOK_KEY), titles), args.apply)
        for ch, action, note in outcomes:
            print(f"chương {ch}: {action}: {note}")
        print("\nĐã lưu vào DB." if args.apply else "\n[CHẠY THỬ] đã HỦY, DB không đổi. Thêm --apply để lưu.")
        return 0
    results, notes = prepare(chapters_src, wanted, args.keep_notes)
    AC._load_known_chars(args.chars_csv, args.no_db)
    known = list(AC.KNOWN_CHARS)
    for ch, r in results.items():
        r["db_rows"] = S13.to_db_rows(r["rows"], known)                   # Mode = para_mode.guess_mode, ngắt cảnh, cờ
    print_table(results, notes)
    if args.csv:
        write_dropped_csv(results, args.csv)
        print(f"đã ghi {args.csv}")
    if args.no_db or not results:
        print("\n[--no-db] chưa ghi DB." if args.no_db else "\nKhông có chương nào để nhập.")
        return 0 if args.no_db else 1
    if not known:
        print("\nCẢNH BÁO: danh sách nhân vật trống, guess_mode sẽ coi mọi câu ngắn là tiếng động (sfx).")

    def work(cur):
        conf = choose_align_conf(cur)
        return ingest_en(cur, S3.get_book_id(cur, S3.BOOK_KEY), {ch: r["db_rows"] for ch, r in results.items()},
                         args.replace_unlabeled, args.status, align_conf=conf, titles={ch: r["title"] for ch, r in results.items()})

    outcomes = DB.run_transaction(work, args.apply)
    S13.print_outcomes(outcomes, args.apply)
    print("\nĐã lưu vào DB." if args.apply else "\n[CHẠY THỬ] đã HỦY, DB không đổi. Thêm --apply để lưu.")
    if args.apply:
        print("Tiếp theo: s3_report.py --chapter N (thiếu nhân vật / rule?), rồi s3_export_pending.py --chapter N")
    return 0


if __name__ == "__main__":
    sys.exit(main())
