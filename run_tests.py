"""Run each suite in its own interpreter so stage-specific imports stay local."""
import argparse
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
OFFLINE = {
    "core": "tests",
    "shared": "src/shared",
    "stage1": "tests/stage1",
    "stage2": "tests/stage2",
    "stage3": "src/STAGE3_TRANSLATE/tests_s3",
    "stage4": "src/REVIEW_TRANSLATION",
}
SQL = {
    "sql3": ("stage3", "S3_TEST_DB_CONN", "test_s3_import_sql.py"),
    "sql4": ("stage4", "STAGE4_TEST_CONN", "test_review_store.py"),
}


def main():
    parser = argparse.ArgumentParser(description="Run offline tests by default. See tests/README.md.")
    parser.add_argument("suite", nargs="?", default="offline",
                        choices=["offline", *OFFLINE, "bundle", *SQL])
    args = parser.parse_args()
    env = dict(os.environ, PYTHONUTF8="1", HF_HUB_OFFLINE="1",
               BUNDLE="", PT_V1=os.getenv("PT_V1", ""), S3_TEST_DB_CONN="", STAGE4_TEST_CONN="")
    pattern = "test_*.py"
    suite = args.suite
    if suite == "bundle":
        bundle = Path(os.getenv("BUNDLE") or ROOT / "data/export/drive_bundle").resolve()
        for name in ("val.jsonl", "val_labeled.jsonl", "manifest.json"):
            if not (bundle / name).is_file():
                parser.error(f"Missing {bundle / name}. Set BUNDLE to a drive_bundle v2 directory.")
        env["BUNDLE"] = str(bundle)
        suite = "stage2"
    elif suite in SQL:
        suite, key, pattern = SQL[suite]
        if not os.getenv(key):
            parser.error(f"Set {key} to an isolated SQL Server test database.")
        env[key] = os.environ[key]

    failed = []
    for name in (OFFLINE if suite == "offline" else [suite]):
        directory = OFFLINE[name]
        paths = [ROOT]
        if name == "stage1":
            stage = ROOT / "src/STAGE1_PREPARE_DATA_TRAIN"
            paths.extend([stage, stage / "steps"])
        if name == "stage2":
            paths.append(ROOT / "src/shared")
        env["PYTHONPATH"] = os.pathsep.join(map(str, paths))
        print(f"\n== {name} ({args.suite}) ==", flush=True)
        command = [sys.executable, "-m", "unittest", "discover", "-b", "-s", directory, "-p", pattern]
        if subprocess.run(command, cwd=ROOT, env=env).returncode:
            failed.append(name)

    if failed:
        print("Failed:", ", ".join(failed), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
