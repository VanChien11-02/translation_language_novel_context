"""Export evaluation data without copying model weights, caches or checkpoints."""

from collections import Counter
import json
from pathlib import Path
import zipfile


def _run_files(directory):
    report = json.loads((directory / "results.json").read_bytes())
    manifest = json.loads((directory / "bundle_manifest.json").read_bytes())
    if not manifest.get("sha256") or report.get("bundle_sha256") != manifest["sha256"]:
        raise ValueError(f"{directory}: results.json và manifest thuộc hai bundle khác nhau.")
    files = ["bundle_manifest.json", "results.json", "samples.jsonl"]
    expected = {key: data["n_samples"] for key, data in report["eval"].items()}
    with (directory / "samples.jsonl").open(encoding="utf-8") as stream:
        actual = Counter(json.loads(line)["set"] for line in stream if line.strip())
    if not actual or actual != expected:
        raise ValueError(f"{directory}: số mẫu val khác results.json.")
    if report.get("new_chapters"):
        with (directory / "new_chapters.jsonl").open(encoding="utf-8") as stream:
            chapters = (json.loads(line) for line in stream if line.strip())
            count = sum(1 for row in chapters if "chapter" in row)
        if count != report["new_chapters"]["n_samples"]:
            raise ValueError(f"{directory}: số chunk chương mới khác results.json.")
        files.append("new_chapters.jsonl")
    return files


def export_results(destination, runs, *, comparison=None, adapters=None):
    """Keep a single run at the ZIP root or group comparison runs by directory."""
    destination = Path(destination)
    files = {}
    for directory in runs:
        for name in _run_files(directory):
            key = name if len(runs) == 1 else f"{directory.name}/{name}"
            files[key] = directory / name
    destination.parent.mkdir(parents=True, exist_ok=True)
    stream = destination.open("xb")
    try:
        with stream, zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            if comparison is not None:
                archive.writestr("paired.md", comparison)
                archive.writestr("adapters.json", json.dumps(adapters, indent=2))
            for name, path in files.items():
                archive.write(path, name)
    except Exception:
        destination.unlink(missing_ok=True)
        raise
    print(f"Tải tệp {destination} ({destination.stat().st_size / 1024:.0f} KiB)")
    return destination
