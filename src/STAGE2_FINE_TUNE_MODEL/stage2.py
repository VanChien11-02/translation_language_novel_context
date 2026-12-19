"""Run Stage 2 or build its portable Kaggle package."""

import argparse
import json
import sys
import zipfile
from pathlib import Path

STAGE = Path(__file__).resolve().parent
if not __package__:
    sys.path.insert(0, str(STAGE.parent))
    __package__ = STAGE.name

from .training.stage2_inputs import BUNDLE_MODULES, verify_new_chapters


def dialogue_chapters(path):
    """Freeze only the unhinted, unseen inputs from the Stage 1 dialogue experiment."""
    with zipfile.ZipFile(path) as source:
        records = json.loads(source.read("records.json"))
        rows = [json.loads(source.read(f"prompts/{r['prompt']}.json")) for r in records
                if r["split"] == "new" and r["variant"] == "A"]
    verify_new_chapters(rows)
    if {r["chapter"] for r in rows} != set(range(106, 111)):
        raise ValueError("Cần đủ chương 106–110 của phương án A.")
    return rows


def pack_kaggle(destination, dialogue_archive=None):
    destination = Path(destination)
    chapters = dialogue_chapters(dialogue_archive) if dialogue_archive else None
    entries = [STAGE / name for name in ("__init__.py", "stage2.py", "stage2_config.json", "adapter_registry.json")]
    for group in ("training", "evaluation", "integration"):
        entries.extend(sorted((STAGE / group).glob("*.py")))
    entries.extend(STAGE.parent / "shared" / name for name in BUNDLE_MODULES)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(destination, mode="x", compression=zipfile.ZIP_DEFLATED) as archive:
        for file in entries:
            archive.write(file, file.relative_to(STAGE.parent).as_posix())
        if chapters:
            archive.writestr("new_chapters.json", json.dumps(chapters, ensure_ascii=False))
    print(destination.resolve())


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["export-results"]:
        from .evaluation.result_archive import export_results

        parser = argparse.ArgumentParser(description="Export a completed evaluation to a small ZIP.")
        parser.add_argument("--run-dir", type=Path, required=True)
        parser.add_argument("--out", type=Path, required=True)
        args = parser.parse_args(argv[1:])
        export_results(args.out, [args.run_dir])
    elif argv[:1] == ["pack"]:
        parser = argparse.ArgumentParser(description="Build a portable Stage 2 code ZIP.")
        parser.add_argument("--out", required=True)
        parser.add_argument("--dialogue-archive", type=Path, help="Include Stage 1 variant A inputs for chapters 106–110")
        args = parser.parse_args(argv[1:])
        pack_kaggle(args.out, args.dialogue_archive)
    else:
        from .training import trainer

        if "--config" not in argv and not any(arg.startswith("--config=") for arg in argv):
            argv = ["--config", str(STAGE / "stage2_config.json"), *argv]
        trainer.main(argv)


if __name__ == "__main__":
    main()
