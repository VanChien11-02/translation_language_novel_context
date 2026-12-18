"""Xuất Stage 1 theo phiên bản. Mọi lần chạy kiểm tra cùng một bộ mẫu trước khi ghi."""
import json
from hashlib import sha256
import shutil
import tempfile
from contextlib import closing
from dataclasses import asdict
from pathlib import Path

import stage1
import step12_export as E
import train_utils


FILES = {"train.jsonl", "val.jsonl", "val_labeled.jsonl", "manifest.json",
         "prompt_template.py", "para_mode.py", "pronoun_qa.py", "train_utils.py"}
SEED = stage1.ROOT / "data" / "transfer_and_annotation" / "seed"


def _validate(out, stats, val):
    if stats["overlap"] or stats["example_leak"]:
        raise ValueError("Rò rỉ train/val trong mẫu hoặc ví dụ truy hồi.")
    if not out["train"] or not out["val"]:
        raise ValueError("Tập train hoặc val trống. Kiểm tra dữ liệu và cấu hình val.")
    for split, records in out.items():
        errors = train_utils.validate_records(records)
        if errors:
            raise ValueError(f"{split}: {errors[0]}")
        for r in records:
            span = range(r["para_start"], r["para_end"])
            if (r["book"] != E.BOOK_KEY or r["split"] != split or len(span) != len(r["paras"])
                    or any(E.in_val(val, r["chapter"], i) != (split != "train") for i in span)):
                raise ValueError(f"Sai sách hoặc ranh giới train/val tại chương {r['chapter']}.")


def _verify_bundle(bundle, out):
    if {f.name for f in bundle.iterdir() if f.is_file()} != FILES:
        raise ValueError("Bundle thiếu hoặc thừa file.")
    manifest = json.loads((bundle / "manifest.json").read_text(encoding="utf-8"))
    if (manifest["template_version"] != E.PT.TEMPLATE_VERSION
            or manifest["template_sha256"] != E._file_sha256(E.PT.__file__)
            or manifest["counts"] != {k: len(v) for k, v in out.items()}):
        raise ValueError("Phiên bản template, SHA-256 hoặc số mẫu không khớp.")
    hashes = {**manifest["sha256"], "prompt_template.py": manifest["template_sha256"],
              "para_mode.py": manifest["para_mode_sha256"]}
    for name, digest in hashes.items():
        if E._file_sha256(bundle / name) != digest:
            raise ValueError(f"SHA-256 của {name} không khớp manifest.")


def _publish(cfg, run_dir, out, report, styles, stats):
    dest = Path(cfg["out_dir"]).resolve()
    live = dest / "drive_bundle"
    versions = dest / "versions"
    for path in (live, versions):
        if path.resolve() != path or (path.exists() and not path.is_dir()):
            raise ValueError(f"Thư mục xuất không hợp lệ: {path}")
        for seed in (SEED, Path(cfg.get("seed_dir") or SEED)):
            if path.is_relative_to(seed.resolve()) or seed.resolve().is_relative_to(path):
                raise ValueError("Thư mục xuất trùng với seed.")
    versions.mkdir(parents=True, exist_ok=True)
    version = Path(tempfile.mkdtemp(prefix=run_dir.name + "-", dir=versions))
    extra = dict(auto_chapters=stats["auto_chapters"], unlabeled_val=stats["unlabeled_val"],
                 auto_policy=asdict(E.AUTO) if stats["auto_chapters"] else None,
                 example_selection=cfg.get("example_selection", "recent"))
    if "review" in stats:
        extra["review"] = stats["review"]
    E.write_files(version, out, report, cfg["val"], styles, cfg["scope"], extra)
    candidate = version / "drive_bundle"
    _verify_bundle(candidate, out)
    pending = version / "pending"
    previous = version / "previous"
    shutil.copytree(candidate, pending)
    _verify_bundle(pending, out)
    if live.exists():
        live.rename(previous)
    try:
        pending.rename(live)
    except BaseException:
        if previous.exists() and not live.exists():
            previous.rename(live)
        raise
    return str(live), str(version)


def validate_options(cfg, include_reviewed, review_limit):
    if review_limit is not None and (not include_reviewed or review_limit < 0):
        raise ValueError("--review-limit cần --include-reviewed và số không âm.")
    if include_reviewed and cfg["styles"] == "labeled":
        raise ValueError("--include-reviewed cần --styles both hoặc unlabeled.")
    if cfg["styles"] not in ("both", "labeled", "unlabeled") or cfg["scope"] not in ("chapter", "chunk"):
        raise ValueError("Cấu hình styles hoặc scope không hợp lệ.")
    if cfg.get("example_selection", "recent") not in ("recent", "diverse"):
        raise ValueError("example_selection phải là recent hoặc diverse.")
    for field in ("recent_paragraphs", "max_pron_lines"):
        n = cfg.get(field, 0)
        if n is None and field == "max_pron_lines":
            continue
        if type(n) is not int or n < 0:
            raise ValueError(f"{field} phải là số nguyên không âm.")
    for field in ("confirmed_aliases", "reorder_only_when_truncated"):
        if type(cfg.get(field, False)) is not bool:
            raise ValueError(f"{field} phải là boolean.")
    if not E.parse_val(cfg["val"]):
        raise ValueError("Hãy chỉ định chương val.")
    if int(cfg.get("max_seq") or 1) < 1:
        raise ValueError("max_seq phải dương.")


def export_bundle(cfg: dict, run_dir: Path, *, apply: bool, include_reviewed: bool,
                  review_limit: int | None = None, skip_check: bool = False, expected=None) -> dict:
    validate_options(cfg, include_reviewed, review_limit)
    styles = ("labeled", "unlabeled") if cfg["styles"] == "both" else (cfg["styles"],)
    val = E.parse_val(cfg["val"])
    with closing(stage1.connect()) as conn:
        cur = conn.cursor()
        db, server = cur.execute("SELECT DB_NAME(), @@SERVERNAME").fetchone()
        book_id = E.get_book_id(cur, E.BOOK_KEY)
        reviews, managed = E.load_reviews(cur, book_id, include_reviewed)
        world = dict(E.load_world(cur, book_id), _presence_cache={})

    metrics, warnings = {}, stage1.check_versions()
    saved = E.S10.DEFAULT, E.S10.MAX_PRON_LINES
    try:
        E.S10.set_default(recent_paragraphs=cfg.get("recent_paragraphs", 0),
                          confirmed_aliases=cfg.get("confirmed_aliases", False),
                          reorder_only_when_truncated=cfg.get("reorder_only_when_truncated", False))
        if cfg.get("max_pron_lines") is not None:
            E.S10.set_default(max_lines=int(cfg["max_pron_lines"]))
        if not skip_check:
            n, errors, hidden, trunc = stage1.preflight(world, cfg["scope"])
            if errors:
                raise ValueError("Lỗi kiểm tra chunk: " + ", ".join(errors[:5]))
            metrics.update({"Chunk đã kiểm tra": n, "Prompt cắt dòng xưng hô": trunc,
                            "Nhân vật chưa nhận ra": len(hidden)})
        else:
            warnings.append("Đã bỏ qua kiểm tra chunk và rò nhãn theo --skip-check.")
        out, stats = E.build_all(world, val, styles, cfg["scope"], reviewed=reviews, managed=managed,
                                 review_limit=review_limit, allow_unlabeled_val=cfg.get("allow_unlabeled_val", False),
                                 example_selection=cfg.get("example_selection", "recent"))
        _validate(out, stats, val)
        metrics["DB"] = db
        metrics["Cách chọn ví dụ train"] = cfg.get("example_selection", "recent")
        metrics.update({f"Mẫu {k}": len(v) for k, v in out.items()})
        if "review" in stats:
            metrics["Chunk duyệt đã chọn"] = stats["review"]["selected"]["total"]
            metrics["Chương đang chờ duyệt hoặc chưa chọn"] = len(managed - reviews.keys())

        model = cfg.get("model") or "gemma-4-e4b"
        tok = None
        if cfg.get("tokenizer"):
            from transformers import AutoTokenizer
            # Transformers 4 expects a dict for Gemma 4 multimodal extra tokens.
            options = {"extra_special_tokens": {}} if model == "gemma-4-e4b" else {}
            tok = AutoTokenizer.from_pretrained(cfg["tokenizer"], **options)
        if tok is not None and cfg.get("max_seq"):
            metrics["Mẫu train rút gợi ý tùy chọn"] = E.fit_train_budget(
                out["train"], tok, int(cfg["max_seq"]), model=model, strict=apply)
        plan = dict(database=db, server=server, book=book_id,
                    digest=sha256(json.dumps(out, sort_keys=True, ensure_ascii=False).encode()).hexdigest())
        if expected and any(plan.get(k) != v for k, v in expected.items() if k != "counts"):
            raise ValueError("Đích SQL hoặc nội dung bundle đã đổi. Xem trước lại trước khi xuất.")
        counts = {}
        report = E.summarize(out, stats, tok, cfg["val"], model=model, token_counts=counts)
        if counts:
            longest = max(max(lengths) for lengths in counts.values())
            metrics[f"Token tối đa ({model})"] = longest
            if cfg.get("max_seq") and longest > int(cfg["max_seq"]):
                warnings.append(f"Mẫu dài nhất có {longest} token, vượt max_seq={cfg['max_seq']}.")
        else:
            metrics[f"Token ({model})"] = "chưa đo"
        bundle = None
        if apply:
            bundle, metrics["Thư mục phiên bản"] = _publish(cfg, run_dir, out, report, styles, stats)
        return dict(metrics=metrics, warnings=warnings, bundle=bundle, plan=plan)
    finally:
        E.S10.DEFAULT, E.S10.MAX_PRON_LINES = saved
