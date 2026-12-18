"""s3_translate.py - dịch một gói pending_chunks_chN.jsonl trên Colab/Kaggle (GPU). Chạy được từ ô notebook:

    !python s3_translate.py --pending /content/pending_chunks_ch101.jsonl --out /content/translated_chunks_ch101.jsonl \\
        --adapter-dir /content/drive/MyDrive/adapters/qwen3-4b --model qwen3-4b \\
        --bundle-manifest /content/bundle/manifest.json --adapter-results /content/drive/MyDrive/adapters/qwen3-4b/results.json \\
        --train-jsonl /content/bundle/train.jsonl --sync-dir /content/drive/MyDrive/ctx_translate/translated

Nhiều chương một lần (nạp model MỘT lần): truyền thư mục, mẫu glob hoặc nhiều file cho --pending và dùng --out-dir:

    !python s3_translate.py --pending /content/drive/MyDrive/.../prepare --out-dir /content/drive/MyDrive/.../runs --adapter-dir ...

Chạy lại cùng lệnh sau khi bị ngắt: chunk đã xong được bỏ qua (cả chương đã xong thì qua rất nhanh), dòng cuối bị cắt dở được loại bỏ.
CHƯA chạy trên GPU thật trong môi trường soạn thảo (xem s3_model.py).
"""
import argparse
import glob
import json
import os
import re
import shutil
import sys
import tempfile
from collections import Counter
from dataclasses import asdict
from pathlib import Path

import s3_common as C
from s3_checks import CheckConfig
import s3_run as R
from s3_engine import EngineConfig, run_file

BUDGET_HEADROOM = 1.15            # trần sinh = phân vị 99 của tỉ lệ token trên train × hệ số này


def _read_metadata(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (UnicodeError, ValueError) as e:
        raise C.CompatError(f"metadata JSON không hợp lệ: {path}") from e
    if not isinstance(data, dict):
        raise C.CompatError(f"metadata phải là JSON object: {path}")
    return data


def _pending_manifest(path):
    path = Path(path)
    match = re.fullmatch(r"pending_(?:chunks|titles)_ch(\d+)\.jsonl", path.name)
    return path.with_name(f"manifest_pending_ch{match[1]}.json") if match else None


def check_inputs(pending_path, bundle_manifest, adapter_results=None, *, preset, adapter_dir, adapter_files, adapter_digest,
                 train_sha256=None, adapter_bundle_manifest=None, compat_mode="strict"):
    """Chặn mâu thuẫn ở mọi mode và báo danh sách bằng chứng thiếu cho experimental."""
    import model_adapter as MA
    import para_mode as PM
    import prompt_template as PT
    import step10_unlabeled as S10

    missing = []

    def check(field, actual, expected=None):
        if actual is None or actual == "":
            missing.append(field)
        elif expected is not None and actual != expected:
            raise C.CompatError(f"{field} không khớp: {actual!r} != {expected!r}")

    def bundle_hashes(value, field):
        check(field, value)
        if value is not None:
            if not isinstance(value, dict) or any(not isinstance(h, str) or not re.fullmatch(r"[a-f0-9]{64}", h)
                                                  for h in value.values()):
                raise C.CompatError(f"{field} có digest SHA-256 không hợp lệ")
            check(f"{field}.train.jsonl", value.get("train.jsonl"))
        return value

    def pronouns(manifest, label):
        cfg = manifest.get("pronoun_config")
        expected = asdict(S10.PronounConfig())
        if cfg is None:
            missing.append(f"{label}.pronoun_config")
            return None
        if not isinstance(cfg, dict) or cfg.keys() - expected.keys():
            raise C.CompatError(f"{label}.pronoun_config không hợp lệ")
        cfg = {"recent_paragraphs": 0, "confirmed_aliases": False, "reorder_only_when_truncated": False, **cfg}
        for field, default in expected.items():
            if field not in cfg:
                missing.append(f"{label}.pronoun_config.{field}")
            elif type(cfg[field]) is not type(default):
                raise C.CompatError(f"{label}.pronoun_config.{field} sai kiểu dữ liệu")
        if cfg["recent_paragraphs"] < 0:
            raise C.CompatError(f"{label}.recent_paragraphs phải không âm")
        if cfg.get("max_lines", 0) < 0:
            raise C.CompatError(f"{label}.pronoun_config.max_lines phải không âm")
        return cfg

    def verify_prompt(manifest, label):
        for field in ("template_version", "template_sha256", "para_mode_sha256"):
            value = manifest.get(field)
            if value is not None and not isinstance(value, str):
                raise C.CompatError(f"{label}.{field} sai kiểu dữ liệu")
            check(f"{label}.{field}", value)
        check(f"{label}.scope", manifest.get("scope"), "chapter")
        try:
            C.verify_compat(manifest, PT.__file__, PM.__file__, allow_missing_version=True)
        except C.CompatError as e:
            raise C.CompatError(f"{label}: {e}") from e

    verify_prompt(bundle_manifest, "bundle")
    bundle_pronouns = pronouns(bundle_manifest, "bundle")
    hashes = bundle_hashes(bundle_manifest.get("sha256"), "bundle.sha256")
    if train_sha256 is not None:
        check("bundle.sha256.train.jsonl", (hashes or {}).get("train.jsonl"), train_sha256)

    adapter = adapter_results or {}
    if not adapter:
        missing.append("--adapter-results")
    check("adapter_results.template_version", adapter.get("template_version"), PT.TEMPLATE_VERSION)
    check("adapter_results.family", adapter.get("family"), preset["family"])
    base = adapter.get("hf_name")
    check("adapter_results.hf_name", base.casefold() if isinstance(base, str) else base, preset["name"].casefold())
    if (base_key := adapter.get("base_model")) is not None:
        resolved = MA.PRESETS.get(base_key, {}).get("name", base_key) if isinstance(base_key, str) else base_key
        check("adapter_results.base_model", resolved.casefold() if isinstance(resolved, str) else resolved, preset["name"].casefold())
    config_path = Path(adapter_dir) / "adapter_config.json"
    peft = _read_metadata(config_path) if config_path.is_file() else {}
    peft_base = peft.get("base_model_name_or_path")
    check("adapter_config.json.base_model_name_or_path", peft_base.casefold() if isinstance(peft_base, str) else peft_base,
          preset["name"].casefold())
    if "peft_type" in peft:
        check("adapter_config.json.peft_type", peft["peft_type"], "LORA")
    weight_names = set(adapter_files) - {"adapter_config.json"}
    if len(weight_names) != 1:
        raise C.CompatError("adapter phải có đúng một file trọng số")
    for field, actual in (("adapter_sha256", adapter_files.get("adapter_model.safetensors")), ("adapter_digest", adapter_digest)):
        declared = adapter.get(field)
        if declared not in (None, "") and (not actual or declared != actual):
            raise C.CompatError(f"adapter_results.{field} không khớp adapter")
    training = bundle_hashes(adapter.get("bundle_sha256"), "adapter_results.bundle_sha256")
    if adapter_bundle_manifest is not None:
        original = bundle_hashes(adapter_bundle_manifest.get("sha256"), "adapter-bundle-manifest.sha256")
        if training is not None and original is not None and original != training:
            raise C.CompatError("--adapter-bundle-manifest không khớp adapter_results.bundle_sha256")
        verify_prompt(adapter_bundle_manifest, "adapter-bundle-manifest")
        original_pronouns = pronouns(adapter_bundle_manifest, "adapter-bundle-manifest")
        if original_pronouns is not None and bundle_pronouns is not None and any(
                original_pronouns[field] != bundle_pronouns[field] for field in original_pronouns.keys() & bundle_pronouns.keys()):
            raise C.CompatError("pronoun_config của bundle huấn luyện khác bundle inference")
    elif training is not None and hashes is not None and training != hashes:
        missing.append("--adapter-bundle-manifest cho bundle dữ liệu khác")

    path = Path(pending_path)
    mp = _pending_manifest(path)
    if mp is None or not mp.is_file():
        missing.append(f"manifest_pending cạnh {path.name}")
    else:
        pending = _read_metadata(mp)
        is_title = path.name.startswith("pending_titles_")
        prefix = "title" if is_title else "pending"
        if is_title and "title_file" in pending and pending["title_file"] is None:
            raise C.CompatError(f"{mp.name} xác nhận chương không xuất title: {path.name}")
        check(f"{mp.name}.{prefix}_file", pending.get(f"{prefix}_file"), path.name)
        check(f"{mp.name}.{prefix}_sha256", pending.get(f"{prefix}_sha256"), C.sha256_file(path))
        check(f"{mp.name}.chapter", pending.get("chapter"), int(re.search(r"ch(\d+)", path.name)[1]))
        verify_prompt(pending, mp.name)
        exported_pronouns = pronouns(pending, mp.name)
        if exported_pronouns is not None and bundle_pronouns is not None and any(
                exported_pronouns[field] != bundle_pronouns[field] for field in exported_pronouns.keys() & bundle_pronouns.keys()):
            raise C.CompatError("pronoun_config của gói pending khác bundle inference")
        check(f"{mp.name}.bundle_manifest_sha256", pending.get("bundle_manifest_sha256"), hashes)
    if missing and compat_mode == "strict":
        raise C.CompatError("strict thiếu bằng chứng: " + ", ".join(dict.fromkeys(missing)))
    return list(dict.fromkeys(missing))


def make_identity(*, model_key, preset, adapter_dir, train_jsonl, max_seq, ban_cjk, engine_cfg, check_cfg=None, pt_path=None, pm_path=None,
                  adapter_files=None, compat_mode="strict"):
    """Định danh của lần chạy (s3_run.build_identity): adapter (băm trọng số), model, template, và MỌI cấu hình có thể làm đầu ra đổi
    (max_seq, cấm chữ Hán, chuỗi thử lại, ngưỡng kiểm tra, cách đặt trần sinh). Tính TRƯỚC khi nạp model; băm adapter chỉ đọc file một lần."""
    import para_mode as PM
    import prompt_template as PT
    import s3_model as M
    config = {"max_seq": max_seq, "ban_cjk": bool(ban_cjk), "engine": asdict(engine_cfg), "check": asdict(check_cfg or CheckConfig()),
              "budget": {"train_jsonl_sha256": C.sha256_file(train_jsonl) if train_jsonl else None, "headroom": BUDGET_HEADROOM,
                         "default_ratio": M.DEFAULT_RATIO}}
    return R.build_identity(preset=model_key, family=preset["family"], base_model=preset["name"], template_version=PT.TEMPLATE_VERSION,
                            template_sha256=C.sha256_file(pt_path or PT.__file__), para_mode_sha256=C.sha256_file(pm_path or PM.__file__),
                            adapter_digest=R.adapter_digest(adapter_dir, file_hashes=adapter_files), config=config, compat_mode=compat_mode)


def _chapter_key(path):
    m = re.search(r"ch(\d+)", os.path.basename(path))
    return (int(m.group(1)) if m else 10 ** 9, os.path.basename(path))


def expand_pending(specs):
    """Mỗi phần tử là một file, một mẫu glob (pending_chunks_ch9*.jsonl) hoặc một thư mục (lấy mọi pending_chunks_ch*.jsonl VÀ pending_titles_ch*.jsonl bên trong).
    Trả về danh sách file không trùng, sắp theo số chương. Không tìm thấy gì -> FileNotFoundError."""
    found = []
    for spec in specs:
        if os.path.isdir(spec):
            hits = glob.glob(os.path.join(spec, "pending_chunks_ch*.jsonl"))
            titles = set(glob.glob(os.path.join(spec, "pending_titles_ch*.jsonl")))
            for body in hits:
                mp = _pending_manifest(body)
                if mp is None or not mp.is_file():
                    continue
                info = _read_metadata(mp)
                if "title_file" not in info:
                    continue
                name = os.path.basename(body).replace("pending_chunks_", "pending_titles_", 1)
                title = os.path.join(spec, name)
                if info["title_file"] is None:
                    titles.discard(title)
                elif info["title_file"] != name or not os.path.isfile(title):
                    raise C.CompatError(f"{mp.name}: thiếu hoặc sai file title đã khai báo {name}")
                else:
                    titles.add(title)
            hits += sorted(titles)
        elif any(c in spec for c in "*?["):
            hits = glob.glob(spec)
        else:
            hits = [spec] if os.path.exists(spec) else []
        if not hits:
            raise FileNotFoundError(f"không tìm thấy file pending nào cho: {spec}")
        found.extend(hits)
    uniq = {os.path.abspath(p): p for p in found}
    return sorted(uniq.values(), key=_chapter_key)


def out_path_for(pending_path, out=None, out_dir=None):
    """--out chỉ dùng được cho MỘT file pending. Với nhiều file dùng --out-dir:
    pending_chunks_chN.jsonl -> translated_chunks_chN.jsonl, pending_titles_chN.jsonl -> translated_titles_chN.jsonl."""
    if out:
        return out
    name = os.path.basename(pending_path)
    new = re.sub(r"^pending_", "translated_", name, count=1)
    if new == name:
        new = "translated_" + name
    return os.path.join(out_dir, new)


def sync_copy(path, sync_dir, *, payload=None):
    """Chép nguyên tử; dùng payload nếu caller đã kiểm tra nội dung nguồn."""
    os.makedirs(sync_dir, exist_ok=True)
    dst = os.path.join(sync_dir, os.path.basename(path))
    if os.path.abspath(dst) == os.path.abspath(path) or (os.path.exists(dst) and os.path.samefile(path, dst)):
        return False
    with tempfile.NamedTemporaryFile(dir=sync_dir, delete=False) as f:
        tmp = f.name
    try:
        if payload is None:
            shutil.copyfile(path, tmp)
        else:
            Path(tmp).write_bytes(payload)
        os.replace(tmp, dst)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return True


def sync_result(path, sync_dir):
    """Đồng bộ manifest trước, chỉ chép JSONL vào thư mục của cùng run."""
    os.makedirs(sync_dir, exist_ok=True)
    lock = os.path.join(sync_dir, ".stage3-sync.lock")
    try:
        os.mkdir(lock)
    except FileExistsError as e:
        raise R.RunMismatch(f"{sync_dir} đang đồng bộ hoặc còn khóa cũ tại {lock}") from e
    try:
        return _sync_result(path, sync_dir)
    finally:
        os.rmdir(lock)


def _sync_result(path, sync_dir):
    run_dir = os.path.dirname(os.path.abspath(path))
    manifest = R.load_manifest(run_dir)
    if manifest is None:
        raise R.RunMismatch(f"thiếu {R.manifest_path(run_dir)}")
    key = R.run_key(manifest)
    synced = R.load_manifest(sync_dir)
    if synced is not None and R.run_key(synced) != key:
        raise R.RunMismatch(f"{sync_dir} thuộc run khác: {R.run_key(synced)}")
    target = os.path.join(sync_dir, os.path.basename(path))
    prior = {target}
    payload = None
    unchanged = False
    if synced is None:
        prior.update(glob.glob(os.path.join(sync_dir, "translated_chunks_ch*.jsonl")))
        prior.update(glob.glob(os.path.join(sync_dir, "translated_titles_ch*.jsonl")))
    for dest in sorted(prior):
        if not os.path.isfile(dest) or os.path.samefile(path, dest):
            continue
        if dest == target:
            payload = Path(path).read_bytes()
            previous = Path(dest).read_bytes()
            checkpoint = C.repair_jsonl_tail(previous) if synced is not None else previous
            unchanged = payload == previous
            if not unchanged and not payload.startswith(checkpoint):
                raise R.RunMismatch(f"{dest}: checkpoint nguồn cũ hơn hoặc có lịch sử khác. "
                                    "Giữ file đích và khôi phục từ checkpoint mới nhất trước khi chạy tiếp")
            if synced is not None:
                continue
        rows, broken = C.read_jsonl(dest, tolerant=True)
        if not broken and all(isinstance(row, dict) and R.run_key(row) == key for row in rows):
            continue
        raise R.RunMismatch(f"{dest} có kết quả không thuộc run được đồng bộ")
    if synced != manifest:
        sync_copy(R.manifest_path(run_dir), sync_dir)
    return False if unchanged else sync_copy(path, sync_dir, payload=payload)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pending", required=True, nargs="+", help="file pending, mẫu glob hoặc thư mục chứa pending_chunks_ch*.jsonl")
    ap.add_argument("--out", help="file kết quả (chỉ khi --pending là MỘT file)")
    ap.add_argument("--out-dir", help="thư mục kết quả: mỗi pending_chunks_chN.jsonl ra translated_chunks_chN.jsonl")
    ap.add_argument("--adapter-dir", required=True)
    ap.add_argument("--model", required=True, help="khoá trong model_adapter.PRESETS, vd gemma-4-e4b, gemma-3-4b hoặc qwen3-4b")
    ap.add_argument("--bundle-manifest", required=True)
    ap.add_argument("--adapter-results")
    ap.add_argument("--adapter-bundle-manifest", help="manifest của bundle huấn luyện nếu dùng bundle inference khác")
    ap.add_argument("--compat-override", metavar="REASON", help="chạy thử khi thiếu bằng chứng; cần ghi lý do")
    ap.add_argument("--train-jsonl", help="để đo tỉ lệ token đầu ra/nguồn và đặt trần sinh; không có thì dùng trần rộng")
    ap.add_argument("--max-seq", type=int, default=4096)
    ap.add_argument("--ban-cjk", choices=["auto", "on", "off"], default="auto", help="auto = bật cho Qwen, tắt cho Gemma")
    ap.add_argument("--max-calls", type=int, default=EngineConfig.max_calls)
    ap.add_argument("--redo", default="failed", help="các status được dịch lại khi chạy tiếp, ví dụ failed,needs_review")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--sync-dir", help="đồng bộ run_manifest.json và file kết quả mỗi 10 chunk và khi xong")
    ap.add_argument("--model-version-id", type=int, help="ModelVersionId trong DB, ghi vào từng dòng kết quả")
    ap.add_argument("--run-id", help="tên lần chạy ghi trong run_manifest.json (mặc định: tên thư mục kết quả)")
    args = ap.parse_args(argv)

    try:
        pendings = expand_pending(args.pending)
    except (C.CompatError, OSError) as e:
        print("DỪNG:", e)
        return 2
    if bool(args.out) == bool(args.out_dir):
        ap.error("chọn đúng một trong --out (một file pending) hoặc --out-dir (nhiều file)")
    if args.out and len(pendings) > 1:
        ap.error(f"--out chỉ dùng cho một file pending, đang có {len(pendings)} file: dùng --out-dir")
    outs = [out_path_for(p, args.out, args.out_dir) for p in pendings]
    print(f"{len(pendings)} file pending: " + ", ".join(os.path.basename(p) for p in pendings))

    reason = " ".join(args.compat_override.split()) if args.compat_override is not None else None
    if reason == "":
        ap.error("--compat-override cần lý do")
    mode = "experimental" if reason is not None else "strict"

    import model_adapter as MA
    if args.model not in MA.PRESETS:
        ap.error(f"--model {args.model!r} không có trong model_adapter.PRESETS: {', '.join(MA.PRESETS)}")
    preset = MA.PRESETS[args.model]
    ban = (preset["family"] == "qwen3") if args.ban_cjk == "auto" else (args.ban_cjk == "on")
    cfg = EngineConfig(max_calls=args.max_calls, ban_cjk=ban)
    check_cfg = CheckConfig()
    adapter_files = {}
    run_dir = args.out_dir or os.path.dirname(os.path.abspath(args.out))
    try:                                                                  # định danh lần chạy TRƯỚC khi nạp GPU: sai là dừng ngay
        identity = make_identity(model_key=args.model, preset=preset, adapter_dir=args.adapter_dir, train_jsonl=args.train_jsonl,
                                 max_seq=args.max_seq, ban_cjk=ban, engine_cfg=cfg, check_cfg=check_cfg, adapter_files=adapter_files,
                                 compat_mode=mode)
        bman = _read_metadata(args.bundle_manifest)
        original = _read_metadata(args.adapter_bundle_manifest) if args.adapter_bundle_manifest else None
        from s3_attest_adapter import load_evidence
        ares, evidence, attestation_sha = load_evidence(args.adapter_dir, args.adapter_results,
                                                       original if original is not None else bman, args.model,
                                                       adapter_files, identity["adapter_digest"])
        if attestation_sha:
            identity.update(adapter_evidence=evidence, attestation_sha256=attestation_sha)
        elif mode == "strict" and evidence == "unverified":
            identity["adapter_evidence"] = evidence
        missing = set()
        for p in pendings:
            missing.update(check_inputs(p, bman, ares, preset=preset, adapter_dir=args.adapter_dir, adapter_files=adapter_files,
                                        adapter_digest=identity["adapter_digest"], train_sha256=identity["config"]["budget"]["train_jsonl_sha256"],
                                        adapter_bundle_manifest=original, compat_mode=mode))
        compatibility = dict(adapter_evidence=evidence, override_reason=reason, missing=sorted(missing), bundle_sha256=bman.get("sha256"),
                             adapter_bundle_sha256=(ares or {}).get("bundle_sha256"))
        manifest = R.setup_run(run_dir, identity, args.run_id, adapter_sha256=adapter_files.get("adapter_model.safetensors"),
                               compatibility=compatibility)
    except (R.RunMismatch, C.CompatError, OSError) as e:
        print("DỪNG:", e)
        return 2
    run_id, expected_fp = R.run_key(manifest)
    print(f"run_id={run_id}  fingerprint={expected_fp}  (thư mục {run_dir})")
    if reason:
        print(f"CHẠY THỬ, THIẾU METADATA: {reason}")
        for item in sorted(missing):
            print("  thiếu:", item)

    import s3_model as M                                                  # sau kiểm tra: nạp model tốn thời gian
    import prompt_template as PT
    model, tok, info = M.load_model(args.model, args.adapter_dir, args.max_seq)
    budget = M.TokenBudget()
    if args.train_jsonl:
        recs = C.read_jsonl(args.train_jsonl)
        m = M.measure_ratio(recs, lambda t: len(tok(t, add_special_tokens=False)["input_ids"]), PT.render_target, only_style="unlabeled")
        print("tỉ lệ token đầu ra/nguồn trên train:", m)
        if m["ratio"]:
            budget = M.TokenBudget(ratio=round(m["ratio"] * BUDGET_HEADROOM, 2))     # chừa 15% trên phân vị 99
    else:
        print(f"CẢNH BÁO: không có --train-jsonl, dùng trần rộng ratio = {M.DEFAULT_RATIO}")
    generate = M.make_generate(model, tok, budget)

    meta = {"model_version_id": args.model_version_id, "model": info["preset"], "family": info["family"], "run_id": run_id,
            "adapter": os.path.basename(os.path.normpath(args.adapter_dir)), "adapter_digest": identity["adapter_digest"], "hw": M.hw_info(),
            "budget_ratio": budget.ratio}
    if manifest.get("adapter_sha256"):
        meta["adapter_sha256"] = manifest["adapter_sha256"]
    if reason:
        meta["compat_override_reason"] = reason
    meta["compat_mode"] = mode
    meta["adapter_evidence"] = evidence
    if attestation_sha:
        meta["attestation_sha256"] = attestation_sha

    def sync(path):
        sync_result(path, args.sync_dir)

    total, stale_total, summaries = {}, Counter(), []
    for p, o in zip(pendings, outs):
        print(f"=== {os.path.basename(p)} -> {o}")
        stats = run_file(p, o, generate, cfg, check_cfg=check_cfg, meta=meta, redo=tuple(args.redo.split(",")), limit=args.limit,
                         sync_fn=sync if args.sync_dir else None, expected_fp=expected_fp, expected_run_id=run_id, expected_compat_mode=mode)
        print("xong:", json.dumps(stats, ensure_ascii=False))
        with open(o + ".summary.json", "w", encoding="utf-8") as f:
            json.dump({"stats": stats, "meta": meta, "run_fingerprint": expected_fp, "finished": C.utcnow()}, f, ensure_ascii=False, indent=2)
        summaries.append((os.path.basename(p), stats))
        for k, v in stats.items():
            if isinstance(v, dict):
                stale_total.update(v)
            else:
                total[k] = round(total.get(k, 0) + v, 1)
    if len(summaries) > 1:
        print("TỔNG:", json.dumps(dict(total, stale=dict(stale_total)), ensure_ascii=False))
        for name, st in summaries:
            if st["needs_review"] or st["failed"]:
                print(f"  {name}: needs_review={st['needs_review']} failed={st['failed']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
