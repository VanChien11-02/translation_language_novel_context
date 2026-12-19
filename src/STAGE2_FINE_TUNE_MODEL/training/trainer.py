"""Train và đánh giá các model trên bundle Stage 1.

Từ gốc dự án, dùng cấu hình Gemma-4-E4B qua stage2.py.
  python src/STAGE2_FINE_TUNE_MODEL/stage2.py --data-dir data/export/drive_bundle --preflight-only
Trên Kaggle, xem STAGE2_RUNBOOK.md và notebooks/train-gemma4-e4b.ipynb.
Đánh giá lại bằng --eval-only --adapter-dir DIR --tag _eval --eval-sets unlabeled.
"""
import argparse
import json
import os
import shutil
import sys
import time
from pathlib import Path

from . import model_adapter as MA, stage2_inputs as inputs, resume_utils as RU
from .tokenization import token_lengths, length_stats
from ..evaluation.evaluate import evaluate_sets, evaluate_new_chapters
from ..evaluation.result_archive import export_results
from ..integration.hub_sync import HubSync, make_push_callback

SHARED_DIR = Path(__file__).resolve().parents[2] / "shared"


def resolve_data_dir(path):
    """Thư mục bundle phải chứa manifest.json + prompt_template.py. Tự thử <path>/drive_bundle và báo rõ nếu không thấy."""
    for cand in (path, os.path.join(path, "drive_bundle")):
        if os.path.exists(os.path.join(cand, "manifest.json")) and os.path.exists(os.path.join(cand, "prompt_template.py")):
            return cand
    where = os.listdir(path) if os.path.isdir(path) else "(thư mục không tồn tại)"
    sys.exit(f"--data-dir={path!r} không phải thư mục bundle (cần manifest.json và prompt_template.py).\n"
             f"Nội dung hiện có: {where}\nTìm bằng:  find /kaggle -name manifest.json")


def train_model(args, name, preset, Loader, PT, TU, cfg, out, run_name, train):
    import torch

    load_name = args.init_adapter or name
    if args.init_adapter:
        assert os.path.isdir(args.init_adapter), f"không thấy --init-adapter {args.init_adapter}"
    model, tok = Loader.from_pretrained(model_name=load_name, max_seq_length=args.max_seq, load_in_4bit=True, dtype=None)
    if preset["family"] == "gemma3":
        from unsloth.chat_templates import get_chat_template
        tok = get_chat_template(tok, chat_template="gemma-3")
    ttok = MA.text_tokenizer(tok)
    MA.install(PT, TU, preset["family"])

    if args.init_adapter:                                   # train tiếp: KHÔNG tạo LoRA mới
        try:
            Loader.for_training(model)
        except AttributeError:
            pass
        tr, tot = MA.ensure_lora_trainable(model)
        print(f"nạp adapter {args.init_adapter}: trainable {tr:,} / {tot:,} tham số")
        if tr == 0:
            sys.exit("Adapter đã nạp nhưng không có tham số LoRA nào trainable; dừng để khỏi train vô ích.")
    elif preset["loader"] == "model":
        model = Loader.get_peft_model(
            model, finetune_vision_layers=False, finetune_language_layers=True,
            finetune_attention_modules=True, finetune_mlp_modules=True,
            r=args.rank, lora_alpha=args.rank, lora_dropout=0, bias="none",
            random_state=args.seed)
    else:
        model = Loader.get_peft_model(
            model, r=args.rank, lora_alpha=args.rank, lora_dropout=0, bias="none",
            target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
            use_gradient_checkpointing="unsloth", random_state=args.seed)

    render_start = time.perf_counter()
    texts = TU.build_texts(ttok, train)
    render_seconds = time.perf_counter() - render_start
    scan_start = time.perf_counter()
    lengths = token_lengths(ttok, texts)
    scan_seconds = time.perf_counter() - scan_start
    stats = length_stats(lengths, args.max_seq)
    preparation = dict(render_seconds=round(render_seconds, 3), token_scan_seconds=round(scan_seconds, 3),
                       scanned_tokens_per_second=round(sum(lengths) / max(scan_seconds, 1e-9)))
    print("token:", stats, preparation)
    keep = [text for text, length in zip(texts, lengths) if length <= args.max_seq]
    dropped = len(texts) - len(keep)
    if dropped:
        print(f"CẢNH BÁO: bỏ {dropped} mẫu dài hơn max_seq={args.max_seq}")
    if dropped and args.require_full_bundle:
        sys.exit("Có mẫu vượt --max-seq trong chế độ toàn bộ bundle.")
    if not keep:
        sys.exit("Không còn mẫu train sau khi lọc độ dài.")
    n_train = len(keep)

    from datasets import Dataset
    from trl import SFTConfig, SFTTrainer
    from unsloth.chat_templates import train_on_responses_only
    ckpt_dir = os.path.join(out, "ckpt")
    sync = None
    if args.push_to_hub:
        from huggingface_hub import HfApi, snapshot_download
        token = os.environ.get("HF_TOKEN_WRITE") or os.environ.get("HF_TOKEN")
        assert token, "cần HF_TOKEN_WRITE (hoặc HF_TOKEN) có quyền ghi để dùng --push-to-hub"
        sync = HubSync(HfApi(token=token), args.push_to_hub, args.hub_subdir or run_name,
                       snapshot_download=lambda **kw: snapshot_download(token=token, **kw),
                       keep_last=args.hub_keep_last)
        sync.ensure_repo()
        if args.require_full_bundle and sync.remote_steps() and not args.resume:
            sys.exit("Đích Hub đã có checkpoint. Chọn --resume hub hoặc dùng --hub-subdir mới.")
    fp = RU.fingerprint(keep, vars(args))
    if args.require_full_bundle:
        fp["args"]["model_name"] = name
        fp["args"]["bundle_manifest_sha256"] = TU.sha256_file(os.path.join(args.data_dir, "manifest.json"))
        backend = getattr(ttok, "backend_tokenizer", None)
        if backend is not None:
            import hashlib
            fp["args"]["tokenizer_sha256"] = hashlib.sha256(backend.to_str().encode()).hexdigest()
    trainer_tokenizer = {"tokenizer": tok}
    sequence_options = {}
    if preset["family"] == "gemma4":
        trainer_tokenizer = {"processing_class": ttok}
        sequence_options = {"eos_token": cfg["end"], "max_length": args.max_seq}
    trainer = SFTTrainer(model=model, **trainer_tokenizer, train_dataset=Dataset.from_dict({"text": keep}), args=SFTConfig(
        dataset_text_field="text", per_device_train_batch_size=args.batch, gradient_accumulation_steps=args.grad_accum,
        num_train_epochs=args.epochs, max_steps=args.max_steps, learning_rate=args.lr, warmup_ratio=0.05,
        lr_scheduler_type="linear", optim="adamw_8bit", weight_decay=0.01, logging_steps=5, seed=args.seed,
        report_to="none", output_dir=ckpt_dir, packing=args.packing,
        save_strategy="steps" if args.save_steps else "no", save_steps=args.save_steps or 500,
        save_total_limit=args.save_total_limit, **sequence_options))
    try:                                                 # PHẢI chạy trước khi ghi resume_meta.json mới
        resume_path = RU.resolve_resume(args.resume, ckpt_dir, fp, sync, os.path.join(out, "hub_resume"))
    except RU.ResumeError as e:
        sys.exit(str(e))
    if args.require_full_bundle and args.resume == "hub" and resume_path is None:
        sys.exit("Repo Hub chưa có checkpoint dùng được trong thư mục của lần chạy.")
    if args.resume:
        print(f"tiếp tục từ {resume_path}" if resume_path else "--resume: chưa có checkpoint, train từ đầu")
    elif RU.list_checkpoints(ckpt_dir):
        print(f"CẢNH BÁO: {ckpt_dir} đã có checkpoint cũ nhưng không dùng --resume; checkpoint mới có thể lẫn với cũ. Nên đổi --tag hoặc xóa thư mục.")
    if args.save_steps:
        RU.write_meta(ckpt_dir, fp)                      # checkpoint nào cũng đi kèm dấu vân tay cấu hình + dữ liệu
        if sync:
            from transformers import TrainerCallback
            trainer.add_callback(make_push_callback(sync, TrainerCallback))
    trainer = train_on_responses_only(trainer, instruction_part=cfg["instruction_part"], response_part=cfg["response_part"])
    print("mặt nạ loss:", TU.check_masking(trainer.train_dataset, ttok, n=3))
    if not args.packing and len(trainer.train_dataset) == len(keep):
        kept_lengths = [n for n in lengths if n <= args.max_seq]
        longest = max(range(len(kept_lengths)), key=kept_lengths.__getitem__)
        first_per_style = {}
        for index, record in enumerate(r for r, n in zip(train, lengths) if n <= args.max_seq):
            first_per_style.setdefault(record["style"], index)
        indices = sorted({longest, *first_per_style.values()})
        print("mặt nạ loss mẫu dài nhất và từng kiểu:",
              TU.check_masking(trainer.train_dataset.select(indices), ttok, n=len(indices)))

    torch.cuda.reset_peak_memory_stats()
    t0 = time.time()
    res = trainer.train(resume_from_checkpoint=resume_path)
    train_sec, train_loss, steps = round(time.time() - t0), res.training_loss, res.global_step
    peak_gb = round(torch.cuda.max_memory_allocated() / 2**30, 2)
    model.save_pretrained(os.path.join(out, "adapter"))
    if sync:
        sync.push_final(os.path.join(out, "adapter"))          # đẩy adapter cuối NGAY, trước khi đánh giá
        sync.push_file(os.path.join(out, "bundle_manifest.json"))
    return model, ttok, dict(n_train=n_train, dropped_too_long=dropped, tokens=stats, train_loss=train_loss,
                             train_seconds=train_sec, optimizer_steps=steps, peak_vram_gb=peak_gb,
                             resumed_from=resume_path, preparation=preparation), sync


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", choices=sorted(MA.PRESETS))
    ap.add_argument("--config", type=Path, help="JSON chứa cấu hình train mặc định")
    ap.add_argument("--model-name", help="ghi đè tên model trên HF (mặc định theo preset)")
    ap.add_argument("--data-dir", required=True, help="thư mục drive_bundle (có manifest.json, train.jsonl, ...)")
    ap.add_argument("--out-dir", default="runs")
    ap.add_argument("--review-zip", type=Path, help="Ghi ZIP đánh giá gọn vào đường dẫn mới sau khi dịch xong.")
    ap.add_argument("--styles", default="labeled", help="kiểu mẫu train: labeled | unlabeled | labeled,unlabeled")
    ap.add_argument("--preflight-only", action="store_true", help="kiểm tra bundle v2 và số mẫu rồi thoát trước khi dùng GPU")
    ap.add_argument("--tokenizer-dir", type=Path, help="tokenizer cục bộ để đo độ dài trong preflight")
    ap.add_argument("--require-full-bundle", action="store_true",
                    help="kiểm tra bundle v2 và dừng nếu thiếu mẫu train sau khi lọc")
    ap.add_argument("--eval-sets", default="labeled,unlabeled", help="val_labeled (labeled) và/hoặc val (unlabeled)")
    ap.add_argument("--eval-n", type=int, default=None, help="chỉ dịch n mẫu đầu mỗi tập val (mặc định: tất cả)")
    ap.add_argument("--epochs", type=float, default=2.0)
    ap.add_argument("--max-steps", type=int, default=-1, help=">0: chạy thử ngắn")
    ap.add_argument("--lr", type=float, default=2e-4)
    ap.add_argument("--rank", type=int, default=16)
    ap.add_argument("--batch", type=int, default=1)
    ap.add_argument("--grad-accum", type=int, default=8)
    ap.add_argument("--max-seq", type=int, default=4096)
    ap.add_argument("--seed", type=int, default=13)
    ap.add_argument("--train-chapters", help="chỉ train các chương này, vd 31-50 hoặc 31-35,40 (mặc định: tất cả chương trong train.jsonl)")
    ap.add_argument("--replay-frac", type=float, default=0.0,
                    help="khi dùng --train-chapters: trộn thêm tỉ lệ này (0-1) của các mẫu CÒN LẠI (chương cũ), chọn ngẫu nhiên cố định theo --seed")
    ap.add_argument("--init-adapter", help="thư mục adapter LoRA để train TIẾP (cùng model gốc, cùng --rank); không tạo LoRA mới")
    ap.add_argument("--save-steps", type=int, default=0, help="lưu checkpoint (adapter + optimizer) mỗi N bước tối ưu; 0 = tắt")
    ap.add_argument("--save-total-limit", type=int, default=2, help="số checkpoint giữ lại trên đĩa")
    ap.add_argument("--resume", help="tiếp tục từ checkpoint: 'auto' (mới nhất trong <out>/<run>/ckpt), 'hub' (kéo từ repo HF), hoặc đường dẫn checkpoint-N")
    ap.add_argument("--push-to-hub", help="repo Hugging Face RIÊNG TƯ (tài-khoản/tên) để đẩy checkpoint, adapter cuối và results.json; cần token có quyền ghi (HF_TOKEN_WRITE hoặc HF_TOKEN)")
    ap.add_argument("--hub-subdir", help="thư mục con trên repo (mặc định: tên lần chạy)")
    ap.add_argument("--hub-keep-last", type=int, default=1, help="số checkpoint gần nhất giữ trên Hub")
    ap.add_argument("--packing", action="store_true",
                    help="gộp nhiều mẫu vào một hàng (Unsloth bật mặc định; ở đây MẶC ĐỊNH TẮT để số bước không phụ thuộc tokenizer)")
    # --- sampling khi dịch val (mặc định = cấu hình của các lần chạy trước, để so sánh được)
    ap.add_argument("--temperature", type=float, default=0.3)
    ap.add_argument("--top-p", type=float, default=0.9)
    ap.add_argument("--top-k", type=int, default=0, help="0 = tắt")
    ap.add_argument("--rep-penalty", type=float, default=1.05)
    ap.add_argument("--no-repeat-ngram", type=int, default=0, help="0 = tắt (tiếng Việt lặp âm tiết hợp lệ nên đặt thấp dễ hại)")
    ap.add_argument("--batch-size", type=int, default=4, help="Số chunk dịch mỗi lô đánh giá (mặc định 4). Dùng cùng giá trị khi so sánh adapter.")
    ap.add_argument("--new-chapters", type=Path, help="JSON chứa các chunk chưa có bản dịch tham chiếu để đối chiếu sau val")
    ap.add_argument("--batch-sort", choices=["source", "prompt"], default="source", help="cách gom chunk vào lô khi --batch-size > 1")
    ap.add_argument("--ban-cjk", action="store_true", help="cấm sinh token chữ Hán/Nhật/Hàn khi dịch (Qwen hay lẫn chữ Hán vào bản dịch tiếng Việt)")
    ap.add_argument("--greedy", action="store_true", help="không lấy mẫu ngẫu nhiên (bỏ qua temperature/top-p/top-k)")
    ap.add_argument("--sample-seed", type=int, default=None, help="seed khi sampling; chạy nhiều seed để đo tần suất vòng lặp")
    # --- chỉ đánh giá lại adapter đã train
    ap.add_argument("--eval-only", action="store_true", help="nạp adapter đã lưu và chỉ dịch val, không train")
    ap.add_argument("--adapter-dir", help="mặc định: <out-dir>/<model>/adapter")
    ap.add_argument("--tag", default="", help="hậu tố tên lần chạy, ví dụ _greedy")
    config_parser = argparse.ArgumentParser(add_help=False)
    config_parser.add_argument("--config", type=Path)
    path = config_parser.parse_known_args(argv)[0].config
    if path is not None:
        config = json.loads(path.read_text(encoding="utf-8"))
        allowed = {action.dest for action in ap._actions} - {"config", "help", "data_dir", "tokenizer_dir"}
        if not isinstance(config, dict) or not config.keys() <= allowed:
            ap.error("Cấu hình Stage 2 chứa khóa không được hỗ trợ.")
        ap.set_defaults(**config)
    args = ap.parse_args(argv)
    if args.review_zip and args.review_zip.exists():
        ap.error("ZIP đánh giá đã tồn tại. Chọn đường dẫn mới.")
    if args.batch_size < 1:
        ap.error("--batch-size phải từ 1 trở lên.")
    if args.model not in MA.PRESETS:
        ap.error("Chọn --model hoặc đặt model hợp lệ trong --config.")
    if args.max_seq < 1 or args.save_steps < 0 or args.save_total_limit < 1 or args.hub_keep_last < 1:
        ap.error("max-seq và số bản giữ lại phải dương; save-steps phải từ 0 trở lên.")
    if args.tokenizer_dir and not args.preflight_only:
        ap.error("--tokenizer-dir dùng cùng --preflight-only.")
    if args.preflight_only and args.eval_only:
        ap.error("Chọn một trong --preflight-only và --eval-only.")
    if args.require_full_bundle and args.push_to_hub and not args.save_steps and not args.eval_only:
        ap.error("Luồng toàn bộ bundle cần --save-steps để sao lưu checkpoint trong lúc train.")

    args.data_dir = resolve_data_dir(args.data_dir)
    if args.preflight_only or args.require_full_bundle:
        inputs.verify_bundle_files(args.data_dir, SHARED_DIR)
    sys.path.insert(0, args.data_dir)
    import prompt_template as PT
    import train_utils as TU

    man, train, val_unlabeled = TU.load_bundle(args.data_dir)
    val_labeled = TU.load_val_labeled(args.data_dir)
    if args.preflight_only or args.require_full_bundle:
        inputs.verify_splits(man, train, val_unlabeled, val_labeled, TU.validate_records)
    new_chapters = []
    if args.new_chapters:
        new_chapters = json.loads(args.new_chapters.read_text(encoding="utf-8"))
        inputs.verify_new_chapters(new_chapters, train, val_unlabeled, val_labeled)
    preset = MA.PRESETS[args.model]
    styles = {style.strip() for style in args.styles.split(",")}
    selection = None
    if not args.eval_only:
        train, selection = inputs.prepare_training(train, args, TU.validate_records)
        print(json.dumps({"train_selection": selection, "val": len(val_unlabeled),
                          "val_labeled": len(val_labeled), "val_spec": man.get("val"),
                          "prompt_template": PT.__file__, "train_utils": TU.__file__,
                          "model_adapter": MA.__file__}, ensure_ascii=False))
    if args.preflight_only:
        if args.tokenizer_dir:
            from transformers import AutoTokenizer
            options = {"extra_special_tokens": {}} if preset["family"] == "gemma4" else {}
            tok = MA.text_tokenizer(AutoTokenizer.from_pretrained(args.tokenizer_dir, local_files_only=True, **options))
            MA.install(PT, TU, preset["family"])
            texts = TU.build_texts(tok, train)
            lengths = token_lengths(tok, texts)
            over = [{"chapter": r["chapter"], "para_start": r["para_start"], "tokens": n}
                    for r, n in zip(train, lengths) if n > args.max_seq]
            print(json.dumps({"max_train_tokens": max(lengths), "over_limit": over}, ensure_ascii=False))
            if over and args.require_full_bundle:
                sys.exit("Có mẫu vượt --max-seq trong chế độ toàn bộ bundle.")
        else:
            print("Đã kiểm tra cấu trúc và số mẫu. Dùng --tokenizer-dir để đo token cục bộ.")
        return

    # Unsloth phải được import trước Transformers/TRL trong luồng GPU.
    from unsloth import FastLanguageModel, FastModel
    MA.silence_generation_length_warning()
    name = args.model_name or preset["name"]
    run_name = args.model + (args.tag or ("_eval" if args.eval_only else ""))
    base_out = os.path.join(args.out_dir, args.model)
    out = os.path.join(args.out_dir, run_name)
    os.makedirs(out, exist_ok=True)
    if not args.eval_only:
        shutil.copyfile(Path(args.data_dir) / "manifest.json", Path(out) / "bundle_manifest.json")
    Loader = FastLanguageModel if preset["loader"] == "language" else FastModel

    cfg = MA.FAMILIES[preset["family"]]
    training = dict.fromkeys(("n_train", "dropped_too_long", "tokens", "train_loss", "train_seconds",
                              "optimizer_steps", "peak_vram_gb", "resumed_from", "preparation"))
    sync = None

    if args.eval_only:
        tagged_adapter = Path(out) / "adapter"
        adapter = args.adapter_dir or str(tagged_adapter if tagged_adapter.is_dir() else Path(base_out) / "adapter")
        assert os.path.isdir(adapter), f"không thấy adapter ở {adapter}; chạy train trước hoặc truyền --adapter-dir"
        model, tok = Loader.from_pretrained(model_name=adapter, max_seq_length=args.max_seq, load_in_4bit=True, dtype=None)
        if preset["family"] == "gemma3":
            from unsloth.chat_templates import get_chat_template
            tok = get_chat_template(tok, chat_template="gemma-3")
        ttok = MA.text_tokenizer(tok)
        MA.install(PT, TU, preset["family"])
        prev = Path(adapter).parent / "results.json"
        if prev.is_file():
            previous = json.loads(prev.read_text(encoding="utf-8"))
            training = {field: previous.get(field) for field in training}
    else:
        model, ttok, training, sync = train_model(args, name, preset, Loader, PT, TU, cfg, out, run_name, train)

    # ---- đánh giá bằng đúng prompt inference
    Loader.for_inference(model)
    eval_start = time.perf_counter()
    summary, samples = evaluate_sets(model, ttok, PT, TU, args, val_unlabeled, val_labeled)
    eval_seconds = round(time.perf_counter() - eval_start, 3)
    if args.eval_only:
        shutil.copyfile(Path(args.data_dir) / "manifest.json", Path(out) / "bundle_manifest.json")

    report = dict(
        model=run_name, base_model=args.model, hf_name=name, family=preset["family"], template_version=man["template_version"],
        bundle_sha256=man.get("sha256"), styles=sorted(styles), eval_only=args.eval_only,
        init_adapter=args.init_adapter, train_chapters=args.train_chapters, replay_frac=args.replay_frac,
        save_steps=args.save_steps, hub_repo=args.push_to_hub,
        hub_subdir=(args.hub_subdir or run_name) if args.push_to_hub else None,
        train_selection=selection, eval_seconds=eval_seconds, args={k: str(v) if isinstance(v, Path) else v for k, v in vars(args).items()},
        eval=summary, libs=TU.lib_versions(), finished=TU.utcnow(), **training)
    with open(os.path.join(out, "samples.jsonl"), "w", encoding="utf-8") as f:
        for s in samples:
            f.write(json.dumps(s, ensure_ascii=False) + "\n")
    results_path = os.path.join(out, "results.json")
    TU.write_json(results_path, report)
    if new_chapters:
        report["new_chapters"] = evaluate_new_chapters(model, ttok, PT, TU, args, new_chapters, Path(out))
        report["finished"] = TU.utcnow()
        TU.write_json(results_path, report)
    if args.review_zip:
        export_results(args.review_zip, [Path(out)])
    if sync:
        if new_chapters:
            sync.push_file(os.path.join(out, "new_chapters.jsonl"))
        sync.push_file(os.path.join(out, "results.json"))
        sync.push_file(os.path.join(out, "samples.jsonl"))
    print(f"xong: {out}  (train {training['train_seconds']}s, đỉnh VRAM {training['peak_vram_gb']} GB)")


if __name__ == "__main__":
    main()
