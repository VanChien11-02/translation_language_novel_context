"""Orchestration for individual steps, automatic runs and resuming a reviewed plan."""
from pathlib import Path
import shutil

from . import import_plan
from . import review_excel
from . import run_history as history
import stage1
from . import training_inputs as inputs


def export(cfg, folder, result, apply, expected):
    from .bundle_export import export_bundle

    if cfg["skip_check"] and apply:
        raise ValueError("--skip-check chỉ dành cho xem trước.")
    output = export_bundle(cfg, folder, apply=apply, include_reviewed=cfg["include_reviewed"],
                           review_limit=cfg["review_limit"], skip_check=cfg["skip_check"], expected=expected)
    result["db_plan"] = output["plan"]
    result["metrics"].update(output["metrics"])
    result["bundle"] = output["bundle"]
    for warning in output["warnings"]:
        history.issue(result, warning, step="export")
    history.step(result, "export", "Đã công bố bundle." if apply else "Đã kiểm tra, chưa công bố bundle.")
    result["status"] = "APPLIED" if apply else "READY"
    result["next_action"] = "Có thể kiểm tra bundle với Stage 2." if apply else "Thêm --apply để công bố bundle."


def process(cfg, folder, result, apply, offline, previous):
    cmd = result["command"]
    if cmd == "audit-seed":
        if apply or previous:
            raise ValueError("audit-seed chỉ đọc. Chạy mới để đối chiếu lại.")
        from .seed_audit import audit
        audit(cfg, result, offline)
        return
    if cmd in ("replay", "prepare") and Path(cfg["out_dir"]).resolve().is_relative_to(stage1.ROOT / "data/export"):
        raise ValueError("Chọn --out ngoài data/export khi chạy lại.")
    if cmd == "export":
        export(cfg, folder, result, apply, previous.get("db_plan"))
        return
    if cmd in ("check", "align", "qa", "suggest") and apply:
        raise ValueError(f"{cmd} là bước chỉ đọc. Hãy dùng ingest hoặc run để ghi.")
    if cmd in ("run", "replay"):
        from .bundle_export import validate_options
        validate_options(cfg, cfg["include_reviewed"], cfg["review_limit"])
    replay = cmd in ("replay", "prepare")
    if not replay and not cfg["chapters"]:
        raise ValueError("Hãy chỉ định --chapters, ví dụ 106-110.")
    labels = inputs.labels(cfg, result) if replay else []
    clean = inputs.seed_checks(Path(cfg["seed_dir"]), labels, result)
    if cmd == "suggest":
        from .seed_proposals import show
        show(cfg, folder, result, previous)
        return
    plan = {}
    if not replay or (cmd == "replay" and cfg["chapters"]):
        plan = inputs.daily(cfg, result, {int(r["chapter"]) for r in labels})
    if any(i["level"] == "REVIEW" for i in result["issues"]):
        result["status"] = "REVIEW"
        result["next_action"] = "Sửa các ô vàng, lưu, đóng Excel rồi dùng resume với --review."
        if cmd in ("ingest", "run", "replay"):
            history.step(result, "ingest", "Chờ duyệt Excel.", "NOT_RUN")
        return
    if cmd in ("check", "align", "qa"):
        result["next_action"] = "Đã kiểm tra xong. Dùng ingest hoặc run để xem kế hoạch nhập."
        return
    if replay and apply and not clean:
        raise ValueError("Cần đối chiếu seed trước khi chạy lại với --apply.")
    if apply and cfg["skip_check"]:
        raise ValueError("--skip-check chỉ dành cho xem trước.")
    if offline:
        history.step(result, "ingest", "Chưa kiểm tra đích SQL do --no-db.", "NOT_RUN")
    else:
        import_plan.execute(cfg, result, labels, plan, apply, previous.get("db_plan"))
    if not apply:
        if cmd in ("run", "replay"):
            history.step(result, "export", "Chờ nhập dữ liệu.", "NOT_RUN")
        result["status"] = "READY"
        result["next_action"] = "Xem kế hoạch trước khi dùng resume --run " + result["run_id"] + " --apply."
        if replay and not cfg["replay_db"]:
            result["next_action"] = "Chạy lại với --replay-db và CTX_CONN cho DB riêng sau khi đối chiếu seed."
        return
    if cmd in ("run", "replay"):
        export(cfg, folder, result, True, result.get("db_plan"))
    else:
        result["status"] = "APPLIED" if result["applied"] else "PASS"
        result["next_action"] = "Đã kiểm tra xong kế hoạch nhập. Có thể xem trước bằng export."


def message(exc):
    if isinstance(exc, (ValueError, SystemExit)):
        return str(exc)[:800]
    if isinstance(exc, OSError):
        return f"{type(exc).__name__} khi đọc hoặc ghi file {exc.filename or ''}."
    if type(exc).__module__ == "pyodbc":
        return "Lỗi SQL Server. Kiểm tra CTX_CONN, dịch vụ, quyền kết nối và schema."
    return f"{type(exc).__name__} trong Stage 1. Kiểm tra môi trường và dữ liệu."


def run(args):
    cfg = stage1.load_config(args)
    default_seed = stage1.ROOT / "data/transfer_and_annotation/seed"
    history.guard_paths(cfg, default_seed)
    root = Path(cfg["reports"])
    previous = {}
    cmd = args.cmd
    if cmd == "resume":
        folder, previous = history.open_run(root, args.run)
        cfg, cmd = previous["config"], previous["command"]
        history.guard_paths(cfg, default_seed)
        if cmd == "audit-seed":
            raise ValueError("Hãy chạy lại audit-seed để đọc dữ liệu hiện tại.")
        if previous["finished"]:
            raise ValueError("Lần chạy đã ghi xong. Hãy tạo lần chạy mới.")
    else:
        if cmd in ("prepare", "all", "export"):
            print("Lưu ý chuyển đổi. Mặc định chỉ xem trước. Cần --apply để ghi thật.")
        if cmd == "all":
            cmd = "replay"
        if cmd == "suggest":
            cfg.update(suggestions=args.kind, gemini=args.gemini)
        cfg.update(include_reviewed=getattr(args, "include_reviewed", False),
                   review_limit=getattr(args, "review_limit", None),
                   skip_check=getattr(args, "skip_check", False))
        if cmd in ("replay", "prepare") and Path(cfg["out_dir"]) == stage1.ROOT / "data/export" and not getattr(args, "out", None):
            cfg["out_dir"] = str(root / "replay_export")
        folder = root / "runs" / history.new_id()
        folder.mkdir(parents=True)
    result, snapshot = history.new_result(folder, cmd, cfg)
    result["answers"] = previous.get("answers", {}).copy()
    state = None
    try:
        if args.apply and args.no_db:
            raise ValueError("--no-db chỉ dùng khi xem trước.")
        if args.no_db and cmd == "export":
            raise ValueError("Xuất bundle cần kết nối SQL.")
        review = getattr(args, "review", None)
        if review:
            submitted = snapshot / "submitted.xlsx"
            review_excel._check_lock(Path(review))
            shutil.copyfile(review, submitted)
        result["files"], result["source_hash"] = history.fingerprint(cfg, cmd)
        if cmd in ("replay", "prepare", "audit-seed"):
            digest = history.seed_digest(result["files"])
            result["metrics"]["SHA-256 seed"] = digest
            if cfg.get("seed_sha256") and cfg["seed_sha256"] != digest:
                raise ValueError("Seed không khớp SHA-256 đã chốt.")
        if previous and previous["source_hash"] != result["source_hash"]:
            raise ValueError("Nguồn, cấu hình hoặc seed đã thay đổi. Tạo lần chạy mới để kiểm tra lại.")
        if review:
            origin = history.read(folder / "revisions" / str(previous["revision"]) / "result.json")
            if not origin["workbook"]:
                raise ValueError("Lần chạy không có mục chờ duyệt.")
            result["answers"].update(review_excel.read_review(submitted, origin))
        offline = args.no_db or (previous.get("offline", False) and not args.apply)
        process(cfg, folder, result, args.apply, offline, previous)
        state = dict(proposals=result.get("proposals"), run_id=folder.name, command=cmd, config=cfg, source_hash=result["source_hash"],
                     answers=result["answers"], revision=result["revision"], offline=offline,
                     db_plan=result.get("db_plan", previous.get("db_plan")), finished=result["status"] == "APPLIED")
    except (Exception, SystemExit) as exc:
        reason = message(exc)
        result["status"] = "ERROR"
        result["next_action"] = ("Đã ghi SQL. Kiểm tra lỗi và chạy riêng export." if result["applied"] else
                                 "Kiểm tra lỗi trước khi thử lại. Dữ liệu nguồn được giữ nguyên.")
        history.issue(result, reason, "ERROR", result["next_action"])
        history.step(result, cmd, reason, "ERROR")
        print(reason)
    history.save(folder, snapshot, result, state)
    print(f"{result['status']} · {folder.name} · v{result['revision']} · {result['next_action']}")
    print(folder / "dashboard.html")
    if result["workbook"]:
        print(folder / result["workbook"])
    return int(result["status"] == "ERROR")
