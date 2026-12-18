"""Các lệnh ctx.py của pipeline lịch sử."""

import argparse
import sys
from .runtime import open_database
from .common import cmd_check_db, cmd_init_db, parse_chapters
from .catalog import cmd_import_annotations, cmd_sync_seeds
from .context import cmd_build_context, cmd_qa_rules
from .exports import cmd_export_pending, cmd_export_train
from .translations import cmd_import_translated, cmd_ingest, cmd_merge
from .review import cmd_review_export, cmd_review_import, cmd_train_status, read_val_chapters
from .models import cmd_compare_models, cmd_import_model


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sqlite", help="dùng file SQLite thay vì SQL Server (chạy thử)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("init-db")
    p.add_argument("--full", action="store_true", help="DB TRỐNG: tạo toàn bộ schema v3 (sql/020). Mặc định: patch DB v2 (sql/001)")
    sub.add_parser("check-db")
    p = sub.add_parser("import-annotations")
    p.add_argument("xlsx")
    p.add_argument("--sheet", default="Annotate")
    p.add_argument("--include-unconfirmed", action="store_true")
    p.add_argument("--force", action="store_true")
    p = sub.add_parser("sync-seeds")
    p.add_argument("--seed-dir")
    p = sub.add_parser("build-context")
    p.add_argument("--out", default="out")
    p = sub.add_parser("qa-rules")
    p.add_argument("--out", default="out")
    p.add_argument("--chapters")
    p = sub.add_parser("export-train")
    p.add_argument("--out", default="out")
    p.add_argument("--chapters")
    p.add_argument("--val-chapters", default="",
                   help="ví dụ 10-12; bỏ trống = đọc seed/val_chapters.txt; 'none' = không có val")
    p.add_argument("--mode", choices=["mixed", "labeled", "unlabeled"], default="mixed",
                   help="mixed (mặc định): chương gán nhãn tay cho cả hai dạng; chương nhập tự động chỉ dạng không nhãn")
    p.add_argument("--record-snapshots", action="store_true")
    p.add_argument("--strict", action="store_true")
    p = sub.add_parser("export-pending")
    p.add_argument("--chapter", type=int, required=True)
    p.add_argument("--out", default="out")
    p.add_argument("--retranslate", action="store_true")
    p.add_argument("--unlabeled", action="store_true", help="ép dạng không nhãn kể cả chương đã gán nhãn tay")
    p = sub.add_parser("ingest")
    p.add_argument("--source", required=True, help="file TXT bản gốc (có thể nhiều chương: 'Chapter N: …')")
    p.add_argument("--target", help="file TXT bản dịch (có thể nhiều chương: 'Chương N: …'); bỏ trống nếu chưa dịch")
    p.add_argument("--chapters", help="ví dụ 3-12,15 (mặc định: tất cả chương có trong file bản gốc)")
    p.add_argument("--target-start-at", help="bỏ mọi đoạn đầu bản dịch trước đoạn bắt đầu bằng chuỗi này (phần mở đầu thừa)")
    p.add_argument("--out", default="out")
    p.add_argument("--overwrite", action="store_true", help="cho phép xóa bản dịch cũ nếu lần này không có bản dịch")
    p.add_argument("--line-paragraphs", action="store_true",
                   help="file bản gốc: mỗi DÒNG là một đoạn (khi các đoạn chỉ cách nhau một xuống dòng, không có dòng trống)")
    p = sub.add_parser("merge")
    p.add_argument("--chapters", help="ví dụ 3-5 (mặc định: tất cả)")
    p.add_argument("--out", default="out")
    p = sub.add_parser("import-translated")
    p.add_argument("--file", required=True, help="translated_chunks.jsonl do Notebook Inference sinh ra")
    p.add_argument("--out", default="out")
    p.add_argument("--strict", action="store_true", help="từ chối cả chunk có cờ mềm")
    p.add_argument("--dry-run", action="store_true", help="chỉ kiểm tra và báo cáo, không ghi DB")
    p.add_argument("--overwrite-reviewed", action="store_true")
    p = sub.add_parser("import-model")
    p.add_argument("--file", required=True, help="model_info.json do Notebook Train sinh ra")
    p.add_argument("--activate", action="store_true")
    p.add_argument("--force", action="store_true", help="kích hoạt dù tệ hơn adapter đang dùng trên cùng tập val")
    p = sub.add_parser("review-export", help="Stage 4: xuất sheet review cho các chunk chứa đoạn bạn báo sai")
    p.add_argument("--refs", help='ví dụ "101-57,101-60:63" (dạng [chương-đoạn] trong file có số đoạn)')
    p.add_argument("--refs-file", help="file TXT chứa danh sách đoạn (mỗi dòng/ngăn bằng dấu phẩy)")
    p.add_argument("--out", default="out")
    p = sub.add_parser("review-import", help="Stage 4: nhập sheet review đã sửa")
    p.add_argument("--file", required=True)
    p.add_argument("--out", default="out")
    p.add_argument("--force", action="store_true")
    sub.add_parser("train-status", help="Stage 4: đã đủ chunk đã review để train lại chưa?")
    p = sub.add_parser("compare-models", help="so hai adapter trên cùng tập val")
    p.add_argument("--new", type=int)
    p.add_argument("--old", type=int)
    p = sub.add_parser("all")
    p.add_argument("--xlsx", required=True)
    p.add_argument("--out", default="out")
    p.add_argument("--val-chapters", default="")
    a = ap.parse_args()

    ints = lambda s: [int(x) for x in s.split(",") if x.strip()] if s else []
    db = open_database(a.sqlite)
    try:
        if a.cmd == "init-db":
            cmd_init_db(db, a.full)
        elif a.cmd == "check-db":
            sys.exit(1 if cmd_check_db(db) else 0)
        else:
            if cmd_check_db(db, quiet=True):
                raise SystemExit("Schema chưa đủ; chạy init-db trước.")
            if a.cmd == "import-annotations":
                cmd_import_annotations(db, a.xlsx, a.sheet, a.include_unconfirmed, a.force)
            elif a.cmd == "sync-seeds":
                cmd_sync_seeds(db, a.seed_dir)
            elif a.cmd == "build-context":
                cmd_build_context(db, a.out)
            elif a.cmd == "qa-rules":
                cmd_qa_rules(db, a.out, sorted(parse_chapters(a.chapters) or []) or None)
            elif a.cmd == "export-train":
                vals = ([] if a.val_chapters == "none" else sorted(parse_chapters(a.val_chapters) or [])
                        if a.val_chapters else read_val_chapters())
                print(f"Tập val: {vals or '(không có)'}" + ("" if a.val_chapters else " (từ seed/val_chapters.txt)"))
                cmd_export_train(db, a.out, vals, sorted(parse_chapters(a.chapters) or []) or None,
                                 a.record_snapshots, a.strict, a.mode)
            elif a.cmd == "import-translated":
                cmd_import_translated(db, a.file, a.out, a.strict, a.dry_run, a.overwrite_reviewed)
            elif a.cmd == "import-model":
                cmd_import_model(db, a.file, a.activate, a.force)
            elif a.cmd == "review-export":
                txt = a.refs or ""
                if a.refs_file:
                    txt += " " + open(a.refs_file, encoding="utf-8-sig").read()
                cmd_review_export(db, txt, a.out)
            elif a.cmd == "review-import":
                cmd_review_import(db, a.file, a.out, a.force)
            elif a.cmd == "train-status":
                cmd_train_status(db)
            elif a.cmd == "compare-models":
                cmd_compare_models(db, a.new, a.old)
            elif a.cmd == "export-pending":
                cmd_export_pending(db, a.out, a.chapter, a.retranslate, a.unlabeled)
            elif a.cmd == "ingest":
                cmd_ingest(db, a.source, a.target, parse_chapters(a.chapters), a.target_start_at, a.out, a.overwrite,
                           a.line_paragraphs)
            elif a.cmd == "merge":
                cmd_merge(db, sorted(parse_chapters(a.chapters) or []), a.out)
            elif a.cmd == "all":
                cmd_import_annotations(db, a.xlsx)
                cmd_sync_seeds(db)
                cmd_build_context(db, a.out)
                cmd_qa_rules(db, a.out)
                cmd_export_train(db, a.out, sorted(parse_chapters(a.val_chapters) or []) or read_val_chapters())
    except BaseException:
        db.rollback()
        raise
    finally:
        db.conn.close()


if __name__ == "__main__":
    main()
