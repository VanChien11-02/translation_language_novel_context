"""Stage 2 preflight and train selection. Importing this module needs no GPU."""

import hashlib
import json
from collections import Counter
from pathlib import Path

from .data_select import parse_chapters, select_train

STYLES = {"labeled", "unlabeled"}
SPLITS = ("train", "val", "val_labeled")
BUNDLE_MODULES = ("prompt_template.py", "para_mode.py", "pronoun_qa.py", "train_utils.py")


def verify_bundle_files(directory, code_directory):
    """Check v2 metadata and verify code before importing the bundle modules."""
    directory = Path(directory)
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("template_version") != "v2":
        raise ValueError("Preflight Stage 2 cần bundle template v2.")
    hashes = manifest.get("sha256") or {}
    for split in SPLITS:
        name = f"{split}.jsonl"
        if not hashes.get(name) or not (directory / name).is_file():
            raise ValueError(f"Bundle thiếu file hoặc SHA-256 của {name}.")
    for name in BUNDLE_MODULES:
        bundled = directory / name
        packaged = Path(code_directory) / name
        if not bundled.is_file() or not packaged.is_file():
            raise ValueError(f"Thiếu {name} trong bundle hoặc bộ code Kaggle.")
        if name in ("prompt_template.py", "para_mode.py"):
            hash_key = "template_sha256" if name == "prompt_template.py" else "para_mode_sha256"
            if hashlib.sha256(bundled.read_bytes()).hexdigest() != manifest.get(hash_key):
                raise ValueError(f"{name} khác SHA-256 trong manifest.")
        if bundled.read_text(encoding="utf-8-sig") != packaged.read_text(encoding="utf-8-sig"):
            raise ValueError(f"{name} trong bundle khác bộ code Kaggle.")
    return manifest


def count_styles(rows):
    return dict(Counter(r.get("style", "unknown") for r in rows))


def paragraph_positions(rows):
    return {(r["chapter"], p.get("para", r["para_start"] + index))
            for r in rows for index, p in enumerate(r["paras"])}


def summarize_train(rows):
    return {
        "samples": len(rows),
        "styles": count_styles(rows),
        "chapters": sorted({r["chapter"] for r in rows}),
        "unique_paragraphs": len(paragraph_positions(rows)),
    }


def verify_splits(manifest, train, val, val_labeled, validate_records):
    splits = dict(train=train, val=val, val_labeled=val_labeled)
    positions = {}
    for split, rows in splits.items():
        if not rows or len(rows) != (manifest.get("counts") or {}).get(split):
            raise ValueError(f"Số mẫu {split} khác manifest hoặc tập rỗng.")
        problems = validate_records(rows)
        if problems:
            raise ValueError(f"{split}: {problems[0]}")
        allowed = STYLES if split == "train" else {"labeled" if split == "val_labeled" else "unlabeled"}
        if any(r.get("split") != split or r.get("style") not in allowed for r in rows):
            raise ValueError(f"Sai split hoặc style trong {split}.")
        positions[split] = paragraph_positions(rows)
    held_out = positions["val"] | positions["val_labeled"]
    if positions["train"] & held_out:
        raise ValueError("Phát hiện đoạn trùng giữa train và val.")


def verify_new_chapters(rows, *splits):
    if not rows or any(r.get("target") is not None or not r.get("paras") for r in rows):
        raise ValueError("Chương mới cần có đoạn nguồn và chưa có bản tham chiếu.")
    if len(paragraph_positions(rows)) != sum(len(r["paras"]) for r in rows):
        raise ValueError("Trùng đoạn trong chương mới.")
    known = {r["chapter"] for split in splits for r in split}
    if any(r["chapter"] in known for r in rows):
        raise ValueError("Chương mới trùng với train hoặc val.")


def prepare_training(train, args, validate_records):
    styles = {style.strip() for style in args.styles.split(",")}
    if not styles <= STYLES:
        raise ValueError("--styles nhận labeled, unlabeled hoặc cả hai.")
    if args.replay_frac and not args.train_chapters:
        raise ValueError("--replay-frac cần --train-chapters.")
    by_style = [record for record in train if record.get("style") in styles]
    chapters = parse_chapters(args.train_chapters) if args.train_chapters else None
    if args.train_chapters and not chapters:
        raise ValueError("--train-chapters không có chương hợp lệ.")
    selected, selection = select_train(by_style, chapters, args.replay_frac, args.seed)
    if not selected:
        raise ValueError("Không có mẫu train phù hợp bộ lọc.")
    if args.require_full_bundle and len(selected) != len(train):
        raise ValueError(f"Cần đủ {len(train)} mẫu. Bộ lọc hiện chọn {len(selected)} mẫu.")
    problems = validate_records(selected)
    if problems:
        raise ValueError(problems[0])
    report = {
        "styles": sorted(styles),
        "before_filters": summarize_train(train),
        "after_style_filter": len(by_style),
        "selection": selection,
        "selected": summarize_train(selected),
    }
    return selected, report
