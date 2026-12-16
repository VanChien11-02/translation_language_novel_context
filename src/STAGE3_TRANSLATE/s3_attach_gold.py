r"""s3_attach_gold.py - điền bản dịch NGƯỜI vào ChapterParagraphs.TargetVI cho chương đã nhập chỉ có tiếng Anh (s3_ingest).

Dùng khi muốn chạy s3_compare cho chương 101+ mà bạn tìm được bản dịch người. Khác step13_ingest --replace-unlabeled:
  - KHÔNG xoá và nạp lại đoạn. Chỉ UPDATE cột TargetVI của đoạn đã có; không đụng SourceEN, SourceHash, ParaIndex, Mode, nhãn,
    AlignConf, Flags, ChapterStatus. Số thứ tự đoạn vì thế giữ nguyên với bản dịch máy đã nhập.
  - Căn đoạn bằng đúng code của Stage 1 (align_clean) giữa văn bản EN LẤY TỪ DB và file VI.
  - Chỉ điền đoạn đang TRỐNG. Đoạn đã có TargetVI không bị ghi đè.
  - Mặc định CHẠY THỬ (làm hết trong một transaction rồi hủy). Thêm --apply mới lưu.
  - Chương có rủi ro căn đoạn cao hơn --max-risk bị loại; cặp căn độ tin cậy thấp và đoạn bị gộp không được điền (--include-low để điền).

CẢNH BÁO: đoạn chưa xác nhận nhãn mà có TargetVI sẽ được stage1.py export đưa vào train kiểu unlabeled. Nếu chương này là chương
kiểm tra (held-out), đừng export trong lúc đang gắn, hoặc chạy --detach để gỡ bản dịch người sau khi so xong.

  python s3_attach_gold.py --vi chuong_104_105_vi.txt --chapters 104-105 --csv E:\app\translation_language_novel_context\data\attach\attach_104_105.csv          # chạy thử
  python s3_attach_gold.py --vi chuong_104_105_vi.txt --chapters 104-105 --apply
  python s3_attach_gold.py --chapters 104-105 --detach --apply                                              # gỡ lại
"""
import argparse
import csv
import sys
from collections import defaultdict

import s3_common  # noqa: F401  (thêm src/shared, STAGE1_PREPARE_DATA_TRAIN và steps vào sys.path)

DEFAULT_MAX_RISK = 0.15
SEL_SQL = ("SELECT ParaIndex, SourceEN, SceneBreak, TargetVI, IsConfirmed FROM dbo.ChapterParagraphs "
           "WHERE BookId = ? AND ChapterNumber = ? ORDER BY ParaIndex")
UPD_SQL = ("UPDATE dbo.ChapterParagraphs SET TargetVI = ? WHERE BookId = ? AND ChapterNumber = ? AND ParaIndex = ? "
           "AND (TargetVI IS NULL OR TargetVI = '')")
DETACH_SQL = "UPDATE dbo.ChapterParagraphs SET TargetVI = NULL WHERE BookId = ? AND ChapterNumber = ? AND IsConfirmed = 0"


def load_vi(path):
    import align_clean as AC
    tgt_ch, _ = AC.split_chapters(AC.read_paras(path), AC.CH_TGT)
    if not tgt_ch:
        raise SystemExit("Không thấy tiêu đề 'Chương N: ...' nào trong file VI (--vi).")
    return tgt_ch


def plan_chapter(ch, db_rows, tgt_ch, max_risk=DEFAULT_MAX_RISK, include_low=False):
    """db_rows: [(ParaIndex, SourceEN, SceneBreak, TargetVI, IsConfirmed)]. Trả về dict(ok, reason, stats, rows).
    rows: [dict(para, action, conf, flags, source, vi)], action thuộc update / skip_*."""
    import step13_ingest as S13
    if not db_rows:
        return dict(ok=False, reason="chương không có đoạn nào trong DB", stats=None, rows=[])
    idx = [int(r[0]) for r in db_rows]
    if idx != list(range(1, len(idx) + 1)):
        return dict(ok=False, reason="ParaIndex trong DB không liên tục từ 1; không thể căn theo vị trí an toàn", stats=None, rows=[])
    if ch not in tgt_ch:
        return dict(ok=False, reason="không có chương này trong file VI", stats=None, rows=[])
    sp = [(str(r[1]), bool(r[2])) for r in db_rows]
    res = S13.align_chapter(ch, {ch: {"paras": sp}}, tgt_ch)
    ok, why = S13.judge(res, max_risk)
    stats = {k: res[k] for k in ("n_src", "n_tgt", "high", "mid", "low", "merged", "missing", "unmatched_vi", "risk", "len_ratio")}
    if not ok:
        return dict(ok=False, reason=why, stats=stats, rows=[])
    out = []
    for r in res["rows"]:
        db = db_rows[int(r["para"]) - 1]
        vi = (r.get("target_vi") or "").strip()
        if vi.startswith("(gộp"):
            action = "skip_merged"
        elif not vi or "target_missing" in r["flags"]:
            action = "skip_no_vi"
        elif r["conf"] == "low" and not include_low:
            action = "skip_low"
        elif (db[3] or "").strip():
            action = "skip_has_vi"
        else:
            action = "update"
        out.append(dict(para=int(db[0]), action=action, conf=r["conf"], flags=";".join(r["flags"]), source=str(db[1]), vi=vi))
    return dict(ok=True, reason="", stats=stats, rows=out)


def apply_plan(cur, book_id, ch, plan):
    n = 0
    for r in plan["rows"]:
        if r["action"] == "update":
            cur.execute(UPD_SQL, (r["vi"], book_id, ch, r["para"]))
            n += max(cur.rowcount, 0)
    return n


def detach(cur, book_id, ch):
    cur.execute("SELECT COUNT(*) FROM dbo.ChapterParagraphs WHERE BookId = ? AND ChapterNumber = ? AND IsConfirmed = 1", (book_id, ch))
    if cur.fetchone()[0]:
        raise SystemExit(f"chương {ch} có đoạn đã xác nhận nhãn; --detach từ chối (có thể xoá bản dịch gold thật).")
    cur.execute(DETACH_SQL, (book_id, ch))
    return max(cur.rowcount, 0)


def summarize(rows):
    c = defaultdict(int)
    for r in rows:
        c[r["action"]] += 1
    return dict(c)


def main(argv=None):
    from s3_export_pending import parse_chapter_spec
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--vi", help="file VI có tiêu đề 'Chương N: ...' (không cần khi --detach)")
    ap.add_argument("--chapters", required=True)
    ap.add_argument("--max-risk", type=float, default=DEFAULT_MAX_RISK)
    ap.add_argument("--include-low", action="store_true", help="cũng điền cặp căn độ tin cậy thấp")
    ap.add_argument("--detach", action="store_true", help="gỡ TargetVI của chương (chỉ đoạn chưa xác nhận nhãn)")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--csv", help="ghi từng đoạn: hành động, độ tin cậy, nguồn, bản dịch người")
    args = ap.parse_args(argv)
    try:
        chapters = parse_chapter_spec(args.chapters)
    except ValueError as e:
        ap.error(str(e))
    if not args.detach and not args.vi:
        ap.error("cần --vi (hoặc --detach)")
    tgt_ch = None if args.detach else load_vi(args.vi)

    from step2_check_db import get_conn
    from step9_context import get_book_id, BOOK_KEY
    conn = get_conn()
    all_rows, fail = [], False
    try:
        cur = conn.cursor()
        book_id = get_book_id(cur, BOOK_KEY)
        for ch in chapters:
            if args.detach:
                print(f"chương {ch}: gỡ TargetVI của {detach(cur, book_id, ch)} đoạn")
                continue
            cur.execute(SEL_SQL, (book_id, ch))
            plan = plan_chapter(ch, cur.fetchall(), tgt_ch, args.max_risk, args.include_low)
            if not plan["ok"]:
                fail = True
                print(f"chương {ch}: BỎ QUA - {plan['reason']}" + (f" | {plan['stats']}" if plan["stats"] else ""))
                continue
            n = apply_plan(cur, book_id, ch, plan)
            s = plan["stats"]
            print(f"chương {ch}: EN {s['n_src']} / VI {s['n_tgt']} | high {s['high']} mid {s['mid']} low {s['low']} | "
                  f"rủi ro {s['risk']:.1%} | dài VI/EN {s['len_ratio']:.2f} | hành động {summarize(plan['rows'])} | ghi {n}")
            all_rows += [dict(r, chapter=ch) for r in plan["rows"]]
        conn.commit() if args.apply else conn.rollback()
        print("\nĐã lưu vào DB." if args.apply else "\n[CHẠY THỬ] đã HỦY, DB không đổi. Thêm --apply để lưu.")
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    if args.csv and all_rows:
        with open(args.csv, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=["chapter", "para", "action", "conf", "flags", "source", "vi"])
            w.writeheader()
            w.writerows(all_rows)
        print("đã ghi", args.csv)
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
