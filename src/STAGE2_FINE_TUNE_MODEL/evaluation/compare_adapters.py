"""Evaluate two saved adapters in separate GPU processes and collect small review files."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile

from . import paired_compare
from .result_archive import export_results


def compare_adapters(entry, bundle, output, repo, baseline, candidate, token, batch_size, *, revision=None):
    from huggingface_hub import HfApi, snapshot_download

    if not baseline or not candidate or baseline == candidate:
        raise ValueError("Cần hai đường dẫn adapter khác nhau trên Hub.")
    probe = entry.parents[1] / "new_chapters.json"
    command = [sys.executable, str(entry), "--data-dir", str(bundle), "--batch-size", str(batch_size)]
    if probe.is_file():
        command.extend(["--new-chapters", str(probe)])
    subprocess.run([*command, "--preflight-only"], check=True)
    revision = HfApi(token=token).model_info(repo, revision=revision).sha
    output.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(dir=output, prefix="stage2d-"))
    print(f"Kết quả so sánh tại {root}", flush=True)
    # Pin both folders to the same snapshot. Avoid downloading optimizer checkpoints.
    runs = {}
    for label, folder in (("baseline", baseline), ("candidate", candidate)):
        snapshot = snapshot_download(repo_id=repo, revision=revision, token=token,
                                     allow_patterns=[f"{folder}/adapter/*"])
        adapter = Path(snapshot) / folder / "adapter"
        if not (adapter / "adapter_config.json").is_file() or not (adapter / "adapter_model.safetensors").is_file():
            raise FileNotFoundError(f"Thiếu cấu hình hoặc trọng số trong {folder}/adapter")
        runs[label] = adapter

    for label, adapter in runs.items():
        subprocess.run([*command, "--eval-only", "--eval-sets", "unlabeled", "--greedy",
                        "--adapter-dir", str(adapter), "--tag", "_" + label, "--out-dir", str(root)],
                       check=True)

    baseline_dir = root / "gemma-4-e4b_baseline"
    candidate_dir = root / "gemma-4-e4b_candidate"
    problems = paired_compare.check_same_bundle([str(candidate_dir)], [str(baseline_dir)])
    problems.extend(paired_compare.check_generation([candidate_dir, baseline_dir]))
    if problems:
        raise ValueError(" / ".join(problems))
    new = paired_compare.load_group([candidate_dir], "unlabeled")
    old = paired_compare.load_group([baseline_dir], "unlabeled")
    expected = json.loads((bundle / "manifest.json").read_text(encoding="utf-8"))["counts"]["val"]
    if new.keys() != old.keys() or len(new) != expected:
        raise ValueError("Hai lượt cần đủ cùng các chunk val không nhãn.")
    rows, count = paired_compare.compare(new, old)
    report = paired_compare.render(rows, count, candidate, baseline)
    report += "\n\n" + paired_compare.render_by_chapter(paired_compare.by_chapter_rows(new, old))
    print(report)
    adapters = dict(repo=repo, revision=revision, baseline=baseline, candidate=candidate)
    return export_results(root.with_suffix(".zip"), [baseline_dir, candidate_dir],
                          comparison=report, adapters=adapters)
