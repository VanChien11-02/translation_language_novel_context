"""Xác nhận liên kết do người vận hành khai báo giữa trọng số hiện có và results.json."""
import argparse
import hashlib
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

import s3_common as C
import s3_run as R
import model_adapter as MA
import para_mode as PM
import prompt_template as PT

FILENAME = "adapter_attestation.json"


def _object(payload, name):
    try:
        value = json.loads(payload.decode("utf-8"))
    except (ValueError, UnicodeError) as e:
        raise C.CompatError(f"JSON không hợp lệ: {name}") from e
    if not isinstance(value, dict):
        raise C.CompatError(f"{name} phải là JSON object")
    return value


def _claims(directory, results, raw, bundle, model, files, digest):
    preset = MA.PRESETS[model]
    config = _object((directory / "adapter_config.json").read_bytes(), "adapter_config.json")
    hashes = bundle.get("sha256")
    if not isinstance(hashes, dict) or "train.jsonl" not in hashes or not all(
            isinstance(v, str) and re.fullmatch(r"[a-f0-9]{64}", v) for v in hashes.values()):
        raise C.CompatError("bundle.sha256 thiếu hoặc sai định dạng")
    C.verify_compat(bundle, PT.__file__, PM.__file__)
    if not bundle.get("template_sha256") or not bundle.get("para_mode_sha256"):
        raise C.CompatError("bundle thiếu hash template hoặc para_mode")
    args = results.get("args")
    rank = args.get("rank") if isinstance(args, dict) else None
    if type(rank) is not int or rank <= 0 or type(config.get("r")) is not int or rank != config["r"]:
        raise C.CompatError("rank trong results.json không khớp adapter_config.json.r")
    if results.get("eval_only") is not False:
        raise C.CompatError("cần results.json của lượt train (eval_only=false)")
    for field, actual, expected in (
        ("family", results.get("family"), preset["family"]),
        ("base_model", results.get("base_model"), model),
        ("hf_name", results.get("hf_name"), preset["name"]),
        ("base_model_name_or_path", config.get("base_model_name_or_path"), preset["name"]),
        ("peft_type", config.get("peft_type"), "LORA"),
        ("template_version", results.get("template_version"), bundle.get("template_version")),
        ("bundle_sha256", results.get("bundle_sha256"), hashes),
    ):
        if actual != expected:
            raise C.CompatError(f"{field} không khớp khi attest")
    weights = [v for k, v in files.items() if k.startswith("adapter_model.")]
    if len(weights) != 1:
        raise C.CompatError("cần đúng một file trọng số adapter")
    for field, actual in (("adapter_digest", digest), ("adapter_sha256", files.get("adapter_model.safetensors"))):
        if field in results and results[field] is not None and results[field] != actual:
            raise C.CompatError(f"results.json.{field} không khớp")
    return dict(schema_version=1, adapter_digest=digest, weights_sha256=weights[0],
                results_sha256=hashlib.sha256(raw).hexdigest(), model=model, family=preset["family"],
                template_version=PT.TEMPLATE_VERSION, bundle_sha256=hashes, rank=rank)


def _verify(record, expected):
    reason = record.get("reason")
    try:
        date = datetime.fromisoformat(record["attested_at"])
    except (KeyError, TypeError, ValueError) as e:
        raise C.CompatError("attestation thiếu hoặc sai ngày") from e
    if date.tzinfo is None or not isinstance(reason, str) or not reason.strip():
        raise C.CompatError("attestation thiếu lý do hoặc múi giờ")
    if R.canonical_json(record) != R.canonical_json(dict(expected, reason=reason, attested_at=record["attested_at"])):
        raise C.CompatError("adapter_attestation.json không khớp với trọng số, results.json hoặc bundle")


def load_evidence(directory, results_path, bundle, model, files, digest):
    directory = Path(directory)
    raw = Path(results_path).read_bytes() if results_path else b"{}"
    results = _object(raw, "results.json")
    artifact = directory / FILENAME
    recorded = bool(results.get("adapter_sha256") or results.get("adapter_digest"))
    if recorded and results.get("eval_only") is True:
        raise C.CompatError("metadata eval_only không cung cấp bằng chứng train_recorded")
    if not artifact.exists():
        return results, "train_recorded" if recorded else "unverified", None
    payload = artifact.read_bytes()
    _verify(_object(payload, artifact), _claims(directory, results, raw, bundle, model, files, digest))
    if recorded:
        return results, "train_recorded", None
    return dict(results, adapter_digest=digest), "attested", hashlib.sha256(payload).hexdigest()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adapter-dir", type=Path, required=True)
    parser.add_argument("--adapter-results", type=Path, required=True)
    parser.add_argument("--bundle-manifest", type=Path, required=True)
    parser.add_argument("--model", choices=sorted(MA.PRESETS), required=True)
    parser.add_argument("--reason", required=True)
    args = parser.parse_args(argv)
    try:
        files = {}
        digest = R.adapter_digest(args.adapter_dir, file_hashes=files)
        raw = args.adapter_results.read_bytes()
        claims = _claims(args.adapter_dir, _object(raw, args.adapter_results), raw,
                         _object(args.bundle_manifest.read_bytes(), args.bundle_manifest), args.model, files, digest)
        record = dict(claims, attested_at=datetime.now(timezone.utc).isoformat(), reason=args.reason.strip())
        _verify(record, claims)
        path = args.adapter_dir / FILENAME
        try:
            with path.open("x", encoding="utf-8") as f:
                json.dump(record, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
        except FileExistsError:
            existing = _object(path.read_bytes(), path)
            _verify(existing, claims)
            if existing["reason"] != record["reason"]:
                raise C.CompatError("attestation đã có lý do khác")
        print(path)
        return 0
    except (C.CompatError, OSError) as e:
        print("DỪNG:", e)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
