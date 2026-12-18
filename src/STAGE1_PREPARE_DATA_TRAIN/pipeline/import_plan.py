"""Plan imports without DML. Apply in one transaction, never replacing existing chapters."""
from contextlib import closing
import re

import stage1
import step13_ingest as ingest
from .run_history import fingerprint, issue, step


def check_target(name, requested):
    if not requested or not re.fullmatch(r"\w+_(?:test|replay)", requested, re.I) or name != requested:
        raise ValueError("Chạy lại cần CTX_CONN trỏ đúng DB riêng và --replay-db có đuôi _Test hoặc _Replay.")


def import_labels(conn, rows, seed, result):
    import step3_import_db
    import step4_seed_lookup
    import step5_pronoun_rules
    import step6_resolve_rules as coverage

    stat, _ = step3_import_db.import_rows(conn, rows)
    if stat["cập nhật"]:
        raise ValueError("Phát hiện nhãn khác dữ liệu hiện có. Dừng để bảo vệ nhãn cũ.")
    step4_seed_lookup.run(conn, seed)
    _, cur, book_id = step5_pronoun_rules.run(conn, seed)
    total, _, missing, _ = coverage.analyze(coverage.load_paragraphs(cur, book_id),
                                             coverage.load_rules(cur, book_id))
    result["metrics"].update({"Đoạn cần quy tắc": total, "Thiếu quy tắc": sum(missing.values()),
                              "Nhãn mới": stat["thêm mới"]})


def execute(cfg, result, labels, plan, apply, previous):
    replay = result["command"] in ("replay", "prepare")
    if replay and not cfg.get("replay_db"):
        if apply:
            check_target(None, None)
        step(result, "ingest", "Chỉ kiểm kê. Chưa chỉ định DB chạy lại.", "NOT_RUN")
        return
    with closing(stage1.connect()) as conn:
        try:
            cur = conn.cursor()
            if apply:
                cur.execute("SET TRANSACTION ISOLATION LEVEL SERIALIZABLE")
            db, server = cur.execute("SELECT DB_NAME(), @@SERVERNAME").fetchone()
            if replay:
                check_target(db, cfg["replay_db"])
            errors = stage1.check_schema(conn, replay=replay)
            if errors:
                raise ValueError("Schema chưa đủ. " + ". ".join(errors))
            book = ingest.get_book_id(cur, ingest.BOOK_KEY)
            if labels:
                from .seed_audit import compare_labels, context
                if compare_labels(labels, context.load_world(cur, book), result):
                    raise ValueError("Nhãn Excel khác SQL. Đối chiếu bằng audit-seed trước khi nhập.")
            if cfg["include_reviewed"]:
                from step12_export import load_reviews
                load_reviews(cur, book, True)
            counts = {str(ch): list(ingest.existing_state(cur, book, ch))
                      for ch in sorted(set(plan) | {int(r["chapter"]) for r in labels})}
            before = dict(database=db, server=server, book=book, counts=counts)
            if previous and previous != before:
                raise ValueError("Đích SQL hoặc trạng thái chương đã thay đổi. Hãy xem trước lại.")
            result["db_plan"] = before
            skipped = [ch for ch in plan if counts[str(ch)][0]]
            if skipped:
                issue(result, f"Giữ nguyên các chương đã có trong DB {skipped}.", "INFO",
                      "Không nhập trùng.", step="ingest")
            insert = {ch: rows for ch, rows in plan.items() if ch not in skipped}
            result["metrics"].update({"Chương mới không nhãn": len(insert), "DB": db})
            if not apply:
                step(result, "ingest", "Đã kiểm tra đích và số đoạn. Chưa ghi SQL.", "READY")
                return
            if labels:
                import_labels(conn, labels, cfg["seed_dir"], result)
            if insert:
                outcomes = ingest.ingest(cur, book, insert, replace=False)
                if any(outcome[1] != "insert" for outcome in outcomes):
                    raise ValueError("Dữ liệu chương vừa thay đổi. Hãy xem trước lại.")
            if fingerprint(cfg, result["command"])[1] != result["source_hash"]:
                raise ValueError("Nguồn hoặc seed đã đổi trong lúc nhập.")
            if labels or insert:
                conn.commit()
                result["applied"] = True
            step(result, "ingest", f"Đã thêm {len(insert)} chương không nhãn. Giữ nguyên {len(skipped)} chương.")
        except BaseException:
            conn.rollback()
            raise
