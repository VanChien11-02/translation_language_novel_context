"""Run Stage 2 or build its portable Kaggle package."""

import argparse
import sys
import zipfile
from pathlib import Path

STAGE = Path(__file__).resolve().parent
if not __package__:
    sys.path.insert(0, str(STAGE.parent))
    __package__ = STAGE.name

from .training.stage2_inputs import BUNDLE_MODULES


def pack_kaggle(destination):
    destination = Path(destination)
    entries = [STAGE / name for name in ("__init__.py", "stage2.py", "stage2_config.json")]
    for group in ("training", "evaluation", "integration"):
        entries.extend(sorted((STAGE / group).glob("*.py")))
    entries.extend(STAGE.parent / "shared" / name for name in BUNDLE_MODULES)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(destination, mode="x", compression=zipfile.ZIP_DEFLATED) as archive:
        for file in entries:
            archive.write(file, file.relative_to(STAGE.parent).as_posix())
    print(destination.resolve())


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["pack"]:
        parser = argparse.ArgumentParser(description="Build a portable Stage 2 code ZIP.")
        parser.add_argument("--out", required=True)
        pack_kaggle(parser.parse_args(argv[1:]).out)
    else:
        from .training import trainer

        if "--config" not in argv and not any(arg.startswith("--config=") for arg in argv):
            argv = ["--config", str(STAGE / "stage2_config.json"), *argv]
        trainer.main(argv)


if __name__ == "__main__":
    main()
