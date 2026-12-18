"""Bước 13: nhập chương ĐÃ CÓ BẢN DỊCH nhưng KHÔNG CÓ NHÃN vào DB (để train kiểu không nhãn).
Đặt cùng thư mục với step3..step12; cần align_clean.py và check_chapter_files.py ở src/STAGE1_PREPARE_DATA_TRAIN.

Làm gì:
  1. Đọc hai file txt (EN + VI) bằng đúng code của align_clean (tiêu đề chương, lọc ghi chú/URL, chuẩn hóa ngoặc kép,
     căn đoạn bằng align_clean._align_chapter). KHÔNG sửa align_clean.
  2. Với từng chương tính chất lượng căn: số cặp high/mid/low, đoạn gộp, đoạn gốc thiếu bản dịch, đoạn dịch thừa,
     rủi ro = (low + thiếu + thừa) / số đoạn gốc. Chương vượt --max-risk bị loại, kèm lý do.
  3. Ghi vào ChapterParagraphs: Mode = para_mode.guess_mode (đúng hàm lúc dịch), SpeakerId/ListenerId trống,
     IsConfirmed = 0, AlignConf và Flags từ bước căn. Chương nhập xong đặt ChapterStatus (mặc định 'reviewed':
     đã có bản dịch của người) để Stage 3 không nhầm là chương chưa dịch.

An toàn:
  - Mặc định CHỈ CHẠY THỬ: làm hết mọi việc trong một transaction rồi HỦY. Thêm --apply mới lưu.
  - --chapters là bắt buộc (không có mặc định) để không nhập nhầm chương 1-10.
  - Chương đã có đoạn trong DB bị BỎ QUA. Chương có BẤT KỲ đoạn nào đã xác nhận nhãn (IsConfirmed = 1) không bao giờ bị
    ghi đè. --replace-unlabeled chỉ cho nhập lại chương cũ khi MỌI đoạn của nó chưa xác nhận.

Dùng thử:
  python step13_ingest.py --en ..\\data\\source_en\\chapter_1_100_en.txt --vi ..\\data\\target_vi\\chuong_1_100_vi.txt --chapters 11-30
  python step13_ingest.py --en ... --vi ... --chapters 11-30 --no-db --csv out\\align_11_30.csv      # chỉ xem bảng căn, không cần DB
  python step13_ingest.py --en ... --vi ... --chapters 11-30 --apply                                   # lưu thật
"""
import argparse
import csv
import json
import os
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

_HERE = os.path.dirname(os.path.abspath(__file__))
_STAGE1_DIR = os.path.abspath(os.path.join(_HERE, ".."))
for _p in (_HERE, _STAGE1_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import step9_context  # noqa: F401,E402  (thêm src/shared vào sys.path trước khi import para_mode)
import align_clean as AC  # noqa: E402
import para_mode as PM  # noqa: E402
from step3_import_db import BOOK_KEY, clean, get_book_id, get_or_create_chapter, one, sha  # noqa: E402

DEFAULT_MAX_RISK = 0.15
REVIEWED_PARAGRAPHS = Path(_STAGE1_DIR).parents[1] / "data/transfer_and_annotation/stage1_reviewed_paragraphs.json"
DEFAULT_STATUS = "reviewed"
STATUSES = ("new", "annotated", "translating", "translated", "reviewed", "completed")

INSERT_SQL = ("INSERT INTO dbo.ChapterParagraphs (BookId, ChapterId, ChapterNumber, ParaIndex, SourceEN, TargetVI, "
              "SourceHash, Mode, SceneBreak, IsConfirmed, AlignConf, Flags) "
              "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)")
COUNT_SQL = ("SELECT COUNT(*), COALESCE(SUM(CASE WHEN IsConfirmed = 1 THEN 1 ELSE 0 END), 0) "
             "FROM dbo.ChapterParagraphs WHERE BookId = ? AND ChapterNumber = ?")


# ---------------------------------------------------------------- tham số
def parse_chapters(text):
    """'11-30' hoặc '11,15,20-22' -> [11, 15, 20, 21, 22]."""
    out = set()
    for part in str(text).split(","):
        part = part.strip()
        if not part:
            continue
        try:
            if "-" in part:
                a, b = (int(x) for x in part.split("-", 1))
                if a > b:
                    raise ValueError
                out.update(range(a, b + 1))
            else:
                out.add(int(part))
        except ValueError:
            raise ValueError(f"danh sách chương không hợp lệ: {text!r} (ví dụ: 11-30 hoặc 11,15,20-22)")
    if not out:
        raise ValueError("danh sách chương rỗng")
    return sorted(out)


# ---------------------------------------------------------------- đọc + căn đoạn (dùng lại code align_clean)
def load_chapters(src_path, tgt_path):
    src_ch, _ = AC.split_chapters([AC.norm_src(p) for p in AC.read_paras(src_path)], AC.CH_SRC)
    tgt_ch, _ = AC.split_chapters(AC.read_paras(tgt_path), AC.CH_TGT)
    if not src_ch:
        raise SystemExit("Không thấy tiêu đề 'Chapter N: ...' nào trong file EN (--en).")
    if not tgt_ch:
        raise SystemExit("Không thấy tiêu đề 'Chương N: ...' nào trong file VI (--vi).")
    return src_ch, tgt_ch


def is_merged_follower(row):
    return str(row.get("target_vi") or "").startswith("(gộp")


def align_chapter(ch, src_ch, tgt_ch):
    """Căn một chương bằng AC._align_chapter rồi tính số đo chất lượng."""
    sp, tp = src_ch[ch]["paras"], tgt_ch[ch]["paras"]
    stats, report = defaultdict(int), []
    rows = AC._align_chapter(ch, sp, tp, stats, report)
    n_src = len(sp)
    merged = sum(1 for r in rows if is_merged_follower(r))
    missing = sum(1 for r in rows if "target_missing" in r["flags"])
    low = sum(1 for r in rows if r["conf"] == "low" and not is_merged_follower(r))
    unmatched = stats["source_missing"]
    src_chars = sum(len(p) for p, _ in sp)
    tgt_chars = sum(len(p) for p, _ in tp)
    return dict(chapter=ch, rows=rows, n_src=n_src, n_tgt=len(tp), high=stats["high"], mid=stats["mid"],
                low_pairs=stats["low"], low=low, merged=merged, missing=missing, unmatched_vi=unmatched,
                notes_removed=sum(1 for r in rows if "tl_note_removed" in r["flags"]),
                bad_quotes=sum(1 for r in rows if "unbalanced_quotes" in r["flags"]),
                risk=(low + missing + unmatched) / max(1, n_src),
                len_ratio=(tgt_chars / src_chars) if src_chars else 0.0, report=report)


def judge(res, max_risk):
    """(được nhận?, lý do)."""
    if res["n_tgt"] == 0:
        return False, "không có đoạn dịch"
    if res["risk"] > max_risk:
        return False, f"rủi ro căn đoạn {res['risk']:.0%} > {max_risk:.0%}"
    return True, ""


def align_chapters(src_ch, tgt_ch, chapters, max_risk=DEFAULT_MAX_RISK):
    results, notes = {}, []
    for ch in chapters:
        if ch not in src_ch:
            notes.append(f"chương {ch}: không có ở file EN, bỏ qua")
            continue
        if ch not in tgt_ch:
            notes.append(f"chương {ch}: không có ở file VI, bỏ qua")
            continue
        res = align_chapter(ch, src_ch, tgt_ch)
        res["accepted"], res["reason"] = judge(res, max_risk)
        results[ch] = res
    return results, notes


# ---------------------------------------------------------------- hàng ghi vào DB
def to_db_rows(rows, known_names):
    reviewed = json.loads(REVIEWED_PARAGRAPHS.read_text(encoding="utf-8")) if REVIEWED_PARAGRAPHS.is_file() else {}
    out = []
    for r in rows:
        src = clean(r["source_en"])
        if src is None:
            raise ValueError(f"chương {r['chapter']} đoạn {r['para']}: đoạn gốc rỗng")
        target = clean(r["target_vi"])
        item = dict(chapter=int(r["chapter"]), para=int(r["para"]), source_en=src, target_vi=target,
                    mode=PM.guess_mode(src, known_names), scene_break=1 if r["scene_break"] else 0,
                    conf=r["conf"], flags=("; ".join(r["flags"])[:400] or None))
        patch = reviewed.get(f"{item['chapter']}:{item['para']}")
        if patch and patch["original"] == [sha(src), sha(target or "")]:
            item.update(patch["fields"])
        out.append(item)
    return out


def plan_chapter(n_existing, n_confirmed, replace):
    """-> ('insert' | 'replace' | 'skip', lý do). Đoạn đã xác nhận nhãn không bao giờ bị ghi đè."""
    if n_confirmed > 0:
        return "skip", f"đã có {n_confirmed} đoạn xác nhận nhãn, không ghi đè"
    if n_existing > 0 and not replace:
        return "skip", f"đã có {n_existing} đoạn trong DB (--replace-unlabeled để nhập lại)"
    if n_existing > 0:
        return "replace", f"thay {n_existing} đoạn chưa xác nhận"
    return "insert", ""


def existing_state(cur, book_id, ch):
    row = one(cur, COUNT_SQL, (book_id, ch))
    return int(row[0]), int(row[1])


def ingest(cur, book_id, chapters_rows, replace=False, status=DEFAULT_STATUS, now=None):
    """Ghi các chương đã lọc. Trả về [(chương, hành động, số đoạn, lý do)]. Không commit: người gọi quyết định."""
    now = now or datetime.now(timezone.utc).replace(tzinfo=None)      # DATETIME2 trong SQL Server không có múi giờ
    cache, outcomes = {}, []
    for ch in sorted(chapters_rows):
        rows = chapters_rows[ch]
        action, reason = plan_chapter(*existing_state(cur, book_id, ch), replace)
        if action == "skip":
            outcomes.append((ch, action, 0, reason))
            continue
        chapter_id = get_or_create_chapter(cur, book_id, ch, cache)
        if action == "replace":
            cur.execute("DELETE FROM dbo.ChapterParagraphs WHERE BookId = ? AND ChapterNumber = ?", (book_id, ch))
        cur.executemany(INSERT_SQL, [(book_id, chapter_id, ch, r["para"], r["source_en"], r["target_vi"],
                                      sha(r["source_en"]), r["mode"], r["scene_break"], r["conf"], r["flags"])
                                     for r in rows])
        cur.execute("UPDATE dbo.Chapters SET ChapterStatus = ?, TranslatedAt = ?, UpdatedAt = ? WHERE ChapterId = ?",
                    (status, now, now, chapter_id))
        outcomes.append((ch, action, len(rows), reason))
    return outcomes


# ---------------------------------------------------------------- báo cáo
COLUMNS = ("chapter", "n_src", "n_tgt", "high", "mid", "low", "merged", "missing", "unmatched_vi", "risk", "len_ratio",
           "accepted", "reason")


def print_table(results, notes, max_risk):
    print(f"{'chương':<8}{'EN':>5}{'VI':>5}{'high':>6}{'mid':>5}{'low':>5}{'gộp':>5}{'thiếu':>6}{'thừa VI':>8}"
          f"{'rủi ro':>8}{'dài VI/EN':>10}  kết quả")
    for ch in sorted(results):
        r = results[ch]
        verdict = "nhận" if r["accepted"] else f"LOẠI: {r['reason']}"
        print(f"{ch:<8}{r['n_src']:>5}{r['n_tgt']:>5}{r['high']:>6}{r['mid']:>5}{r['low']:>5}{r['merged']:>5}"
              f"{r['missing']:>6}{r['unmatched_vi']:>8}{r['risk']:>8.1%}{r['len_ratio']:>10.2f}  {verdict}")
    acc = [r for r in results.values() if r["accepted"]]
    rej = [r for r in results.values() if not r["accepted"]]
    n_rows = sum(len(r["rows"]) for r in acc)
    print(f"\nNhận {len(acc)}/{len(results)} chương ({n_rows} đoạn), ngưỡng rủi ro {max_risk:.0%}. "
          f"Loại: {[r['chapter'] for r in rej] or 'không có'}")
    print(f"Ghi chú đã lọc khỏi bản dịch: {sum(r['notes_removed'] for r in results.values())} đoạn | "
          f"đoạn dịch ngoặc kép không cân: {sum(r['bad_quotes'] for r in results.values())}")
    for n in notes:
        print("!", n)


def write_csv(results, path):
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(COLUMNS)
        for ch in sorted(results):
            r = results[ch]
            w.writerow([r[c] if c not in ("risk", "len_ratio") else round(r[c], 4) for c in COLUMNS])


def print_outcomes(outcomes, applied):
    print("\nKết quả ghi DB" + ("" if applied else " (CHẠY THỬ, sẽ hủy)") + ":")
    for ch, action, n, reason in outcomes:
        print(f"  chương {ch}: {action}" + (f" {n} đoạn" if n else "") + (f" ({reason})" if reason else ""))


# ---------------------------------------------------------------- CLI
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--en", required=True, help="file EN (có tiêu đề 'Chapter N: ...')")
    ap.add_argument("--vi", required=True, help="file VI (có tiêu đề 'Chương N: ...')")
    ap.add_argument("--chapters", required=True, help="chương cần nhập, vd 11-30 hoặc 11,15,20-22 (bắt buộc)")
    ap.add_argument("--max-risk", type=float, default=DEFAULT_MAX_RISK, help="loại chương có rủi ro căn đoạn cao hơn")
    ap.add_argument("--replace-unlabeled", action="store_true", help="nhập lại chương đã có nhưng chưa xác nhận nhãn")
    ap.add_argument("--status", choices=STATUSES, default=DEFAULT_STATUS, help="ChapterStatus sau khi nhập")
    ap.add_argument("--apply", action="store_true", help="lưu thật (mặc định chỉ chạy thử rồi hủy)")
    ap.add_argument("--no-db", action="store_true", help="chỉ căn và in bảng, không đọc/ghi DB")
    ap.add_argument("--chars-csv", help="seed/characters.csv: thêm tên nhân vật cho guess_mode (cùng cờ của align_clean)")
    ap.add_argument("--csv", help="ghi bảng chất lượng từng chương ra file csv")
    args = ap.parse_args(argv)
    chapters = parse_chapters(args.chapters)

    AC._load_known_chars(args.chars_csv, args.no_db)
    known = list(AC.KNOWN_CHARS)
    src_ch, tgt_ch = load_chapters(args.en, args.vi)
    print(f"Căn {len(chapters)} chương ({chapters[0]}..{chapters[-1]}) ...")
    results, notes = align_chapters(src_ch, tgt_ch, chapters, args.max_risk)
    print_table(results, notes, args.max_risk)
    if args.csv:
        write_csv(results, args.csv)
        print(f"Đã ghi {args.csv}")
    if args.no_db:
        print("\n[--no-db] chưa kiểm tra và chưa ghi DB.")
        return 0
    if not known:
        print("\nCẢNH BÁO: danh sách nhân vật trống, guess_mode sẽ coi mọi câu ngắn là tiếng động (sfx).")

    accepted = {ch: to_db_rows(r["rows"], known) for ch, r in results.items() if r["accepted"]}
    if not accepted:
        print("\nKhông có chương nào được nhận.")
        return 1
    from step2_check_db import get_conn
    conn = get_conn()
    try:
        cur = conn.cursor()
        outcomes = ingest(cur, get_book_id(cur, BOOK_KEY), accepted, args.replace_unlabeled, args.status)
        if args.apply:
            conn.commit()
        else:
            conn.rollback()
        print_outcomes(outcomes, args.apply)
        print("\nĐã lưu vào DB." if args.apply else "\n[CHẠY THỬ] đã HỦY, DB không đổi. Thêm --apply để lưu.")
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
