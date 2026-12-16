"""Train + chấm một model trên bundle template v1 (cùng siêu tham số cho mọi model để so sánh công bằng).

Kaggle (bật Internet, GPU T4):
  !pip install -q unsloth
  !python compare_models.py --model gemma-3-4b --data-dir /kaggle/input/<dataset>/drive_bundle --out-dir /kaggle/working/runs
Chạy thử nhanh (vài phút, kiểm tra pipeline):  thêm  --max-steps 8 --eval-n 2

THỬ SAMPLING KHÁC KHÔNG CẦN TRAIN LẠI (nạp adapter đã lưu ở <out-dir>/<model>/adapter):
  !python compare_models.py --model gemma-3-4b --data-dir ... --out-dir /kaggle/working/runs \
      --eval-only --tag _greedy --greedy --rep-penalty 1.1 --eval-sets labeled
Kết quả ghi vào <out-dir>/<model><tag>/ nên nằm cạnh lần chạy gốc; compare_results.py sẽ gom tất cả.

Ghi chú: adapter lưu bằng model.save_pretrained; nạp lại bằng Unsloth from_pretrained(<thư mục adapter>).
Phần train đã chạy thật trên Kaggle T4 (Qwen3-4B, Gemma 3 4B); chế độ --eval-only và các tham số sampling MỚI thêm, chưa chạy thật.
"""
import argparse
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)


def resolve_data_dir(path):
    """Thư mục bundle phải chứa manifest.json + prompt_template.py. Tự thử <path>/drive_bundle và báo rõ nếu không thấy."""
    for cand in (path, os.path.join(path, "drive_bundle")):
        if os.path.exists(os.path.join(cand, "manifest.json")) and os.path.exists(os.path.join(cand, "prompt_template.py")):
            return cand
    where = os.listdir(path) if os.path.isdir(path) else "(thư mục không tồn tại)"
    sys.exit(f"--data-dir={path!r} không phải thư mục bundle (cần manifest.json và prompt_template.py).\n"
             f"Nội dung hiện có: {where}\nTìm bằng:  find /kaggle -name manifest.json")


def main():
    import model_adapter as MA
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True, choices=sorted(MA.PRESETS))
    ap.add_argument("--model-name", help="ghi đè tên model trên HF (mặc định theo preset)")
    ap.add_argument("--data-dir", required=True, help="thư mục drive_bundle (có manifest.json, train.jsonl, ...)")
    ap.add_argument("--out-dir", default="runs")
    ap.add_argument("--styles", default="labeled", help="kiểu mẫu train: labeled | unlabeled | labeled,unlabeled")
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
    ap.add_argument("--packing", action="store_true",
                    help="gộp nhiều mẫu vào một hàng (Unsloth bật mặc định; ở đây MẶC ĐỊNH TẮT để số bước không phụ thuộc tokenizer)")
    # --- sampling khi dịch val (mặc định = cấu hình của các lần chạy trước, để so sánh được)
    ap.add_argument("--temperature", type=float, default=0.3)
    ap.add_argument("--top-p", type=float, default=0.9)
    ap.add_argument("--top-k", type=int, default=0, help="0 = tắt")
    ap.add_argument("--rep-penalty", type=float, default=1.05)
    ap.add_argument("--no-repeat-ngram", type=int, default=0, help="0 = tắt (tiếng Việt lặp âm tiết hợp lệ nên đặt thấp dễ hại)")
    ap.add_argument("--batch-size", type=int, default=1, help="dịch theo lô N chunk cùng lúc (nhanh hơn nhiều; mặc định 1 để giữ kết quả cũ). Đừng trộn batch-size khác nhau khi so sánh ghép cặp")
    ap.add_argument("--batch-sort", choices=["source", "prompt"], default="source", help="cách gom chunk vào lô khi --batch-size > 1")
    ap.add_argument("--ban-cjk", action="store_true", help="cấm sinh token chữ Hán/Nhật/Hàn khi dịch (Qwen hay lẫn chữ Hán vào bản dịch tiếng Việt)")
    ap.add_argument("--greedy", action="store_true", help="không lấy mẫu ngẫu nhiên (bỏ qua temperature/top-p/top-k)")
    ap.add_argument("--sample-seed", type=int, default=None, help="seed khi sampling; chạy nhiều seed để đo tần suất vòng lặp")
    # --- chỉ đánh giá lại adapter đã train
    ap.add_argument("--eval-only", action="store_true", help="nạp adapter đã lưu và chỉ dịch val, không train")
    ap.add_argument("--adapter-dir", help="mặc định: <out-dir>/<model>/adapter")
    ap.add_argument("--tag", default="", help="hậu tố tên lần chạy, ví dụ _greedy")
    args = ap.parse_args()

    # unsloth phải được import TRƯỚC transformers/trl
    from unsloth import FastLanguageModel, FastModel
    import torch
    MA.silence_generation_length_warning()          # bỏ cảnh báo lặp 'Both max_new_tokens and max_length ...' (vô hại)

    args.data_dir = resolve_data_dir(args.data_dir)
    sys.path.insert(0, args.data_dir)
    import prompt_template as PT
    import train_utils as TU

    preset = MA.PRESETS[args.model]
    name = args.model_name or preset["name"]
    run_name = args.model + args.tag
    base_out = os.path.join(args.out_dir, args.model)
    out = os.path.join(args.out_dir, run_name)
    os.makedirs(out, exist_ok=True)
    Loader = FastLanguageModel if preset["loader"] == "language" else FastModel

    man, train, val_unlabeled = TU.load_bundle(args.data_dir)
    val_labeled = TU.load_val_labeled(args.data_dir)
    styles = set(args.styles.split(","))
    cfg = MA.FAMILIES[preset["family"]]
    n_train = dropped = train_sec = peak_gb = train_loss = stats = steps = None
    sync = resume_path = None

    if args.eval_only:
        adapter = args.adapter_dir or os.path.join(base_out, "adapter")
        assert os.path.isdir(adapter), f"không thấy adapter ở {adapter}; chạy train trước hoặc truyền --adapter-dir"
        model, tok = Loader.from_pretrained(model_name=adapter, max_seq_length=args.max_seq, load_in_4bit=True, dtype=None)
        if preset["family"] == "gemma3":
            from unsloth.chat_templates import get_chat_template
            tok = get_chat_template(tok, chat_template="gemma-3")
        ttok = MA.text_tokenizer(tok)
        MA.install(PT, TU, preset["family"])
        prev = os.path.join(base_out, "results.json")          # lấy lại thông tin train của lần chạy gốc (nếu có)
        if os.path.exists(prev):
            p = json.load(open(prev, encoding="utf-8"))
            n_train, dropped, train_sec, peak_gb, train_loss, stats = (p.get(k) for k in (
                "n_train", "dropped_too_long", "train_seconds", "peak_vram_gb", "train_loss", "tokens"))
    else:
        train = [r for r in train if r.get("style") in styles]
        import data_select as DS
        train, sel = DS.select_train(train, DS.parse_chapters(args.train_chapters) if args.train_chapters else None,
                                     args.replay_frac, args.seed)
        if args.train_chapters:
            print(f"chọn chương {args.train_chapters}: mẫu mới {sel['new']} + replay {sel['replay']} (từ {sel['old_pool']} mẫu cũ)")
        elif args.replay_frac:
            sys.exit("--replay-frac chỉ có nghĩa khi có --train-chapters")
        problems = TU.validate_records(train)
        assert not problems, problems[:5]
        print(f"train: {len(train)} mẫu, kiểu {sorted(styles)}; template {man['template_version']}")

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
            model = FastModel.get_peft_model(model, finetune_vision_layers=False, finetune_language_layers=True,
                                             finetune_attention_modules=True, finetune_mlp_modules=True,
                                             r=args.rank, lora_alpha=args.rank, lora_dropout=0, bias="none",
                                             random_state=args.seed)
        else:
            model = FastLanguageModel.get_peft_model(
                model, r=args.rank, lora_alpha=args.rank, lora_dropout=0, bias="none",
                target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
                use_gradient_checkpointing="unsloth", random_state=args.seed)

        texts = TU.build_texts(ttok, train)
        stats = TU.token_stats(ttok, texts, cap=args.max_seq)
        print("token:", stats)
        keep = [t for t in texts if len(ttok(t, add_special_tokens=False)["input_ids"]) <= args.max_seq]
        dropped = len(texts) - len(keep)
        if dropped:
            print(f"CẢNH BÁO: bỏ {dropped} mẫu dài hơn max_seq={args.max_seq}")
        n_train = len(keep)

        from datasets import Dataset
        from trl import SFTConfig, SFTTrainer
        from unsloth.chat_templates import train_on_responses_only
        import resume_utils as RU
        ckpt_dir = os.path.join(out, "ckpt")
        sync = None
        if args.push_to_hub:
            from huggingface_hub import HfApi, snapshot_download
            from hub_sync import HubSync
            token = os.environ.get("HF_TOKEN_WRITE") or os.environ.get("HF_TOKEN")
            assert token, "cần HF_TOKEN_WRITE (hoặc HF_TOKEN) có quyền ghi để dùng --push-to-hub"
            sync = HubSync(HfApi(token=token), args.push_to_hub, args.hub_subdir or run_name,
                           snapshot_download=lambda **kw: snapshot_download(token=token, **kw))
            sync.ensure_repo()
        fp = RU.fingerprint(keep, vars(args))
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
        if args.resume:
            print(f"tiếp tục từ {resume_path}" if resume_path else "--resume: chưa có checkpoint, train từ đầu")
        elif RU.list_checkpoints(ckpt_dir):
            print(f"CẢNH BÁO: {ckpt_dir} đã có checkpoint cũ nhưng không dùng --resume; checkpoint mới có thể lẫn với cũ. Nên đổi --tag hoặc xóa thư mục.")
        if args.save_steps:
            RU.write_meta(ckpt_dir, fp)                      # checkpoint nào cũng đi kèm dấu vân tay cấu hình + dữ liệu
            if sync:
                from transformers import TrainerCallback
                from hub_sync import make_push_callback
                trainer.add_callback(make_push_callback(sync, TrainerCallback))
        trainer = train_on_responses_only(trainer, instruction_part=cfg["instruction_part"], response_part=cfg["response_part"])
        print("mặt nạ loss:", TU.check_masking(trainer.train_dataset, ttok, n=3))

        torch.cuda.reset_peak_memory_stats()
        t0 = time.time()
        res = trainer.train(resume_from_checkpoint=resume_path)
        train_sec, train_loss, steps = round(time.time() - t0), res.training_loss, res.global_step
        peak_gb = round(torch.cuda.max_memory_allocated() / 2**30, 2)
        model.save_pretrained(os.path.join(out, "adapter"))
        if sync:
            sync.push_final(os.path.join(out, "adapter"))          # đẩy adapter cuối NGAY, trước khi đánh giá

    # ---- đánh giá bằng đúng prompt inference
    Loader.for_inference(model)
    sets = {"labeled": val_labeled, "unlabeled": val_unlabeled}
    summary, samples = {}, []
    for key in args.eval_sets.split(","):
        recs = sets[key]
        if not recs:
            continue
        summ, results = MA.evaluate(
            model, ttok, recs, TU, PT, labeled_recs=val_labeled, n=args.eval_n, temperature=args.temperature,
            top_p=args.top_p, top_k=args.top_k or None, repetition_penalty=args.rep_penalty,
            no_repeat_ngram_size=args.no_repeat_ngram, greedy=args.greedy, seed=args.sample_seed, ban_cjk=args.ban_cjk, batch_size=args.batch_size, batch_sort=args.batch_sort)
        summary[key] = summ
        print(key, summ)
        print(f"  tốc độ: {summ['timing']['sec_per_chunk']}s/chunk, khoảng {summ['timing']['tok_per_s']} token/s, batch {summ['timing']['batch_size']}, "
              f"{summ['timing']['steps_per_s']} bước/s, hiệu suất lô {summ['timing']['decode_efficiency']}")
        labeled_index = TU.index_labeled_paras(val_labeled)
        for r, rec in zip(results, recs):
            gold_text = PT.render_target(rec["paras"], rec["target"])
            # đoạn mà CHÍNH bản gold cũng bị báo vi phạm (rule/nhãn chưa khớp): không tính lỗi của model ở đó
            gold_bad = [b["id"] for b in TU.score_output(rec, gold_text, labeled_index=labeled_index)["pron_bad"]]
            samples.append(dict(set=key, chapter=r["chapter"], para_start=r["para_start"], flags=r["flags"], gold_pron_bad=gold_bad,
                                mean_sim=round(r["mean_sim"], 4), pron_bad=r["pron_bad"], output=r["output"], seconds=r.get("seconds"), tokens_out=r.get("tokens_out"),
                                gold=PT.render_target(rec["paras"], rec["target"]),
                                source="\n".join(f"[{p['id']}] {p['text']}" for p in rec["paras"])))

    TU.write_json(os.path.join(out, "results.json"), dict(
        model=run_name, base_model=args.model, hf_name=name, family=preset["family"], template_version=man["template_version"],
        bundle_sha256=man.get("sha256"), styles=sorted(styles), eval_only=args.eval_only, n_train=n_train,
        init_adapter=args.init_adapter, train_chapters=args.train_chapters, replay_frac=args.replay_frac,
        resumed_from=resume_path, save_steps=args.save_steps, hub_repo=args.push_to_hub, hub_subdir=(args.hub_subdir or run_name) if args.push_to_hub else None,
        dropped_too_long=dropped, tokens=stats, args=vars(args), train_loss=train_loss, train_seconds=train_sec, optimizer_steps=steps,
        peak_vram_gb=peak_gb, eval=summary, libs=TU.lib_versions(), finished=TU.utcnow()))
    with open(os.path.join(out, "samples.jsonl"), "w", encoding="utf-8") as f:
        for s in samples:
            f.write(json.dumps(s, ensure_ascii=False) + "\n")
    if sync:
        sync.push_file(os.path.join(out, "results.json"))
        sync.push_file(os.path.join(out, "samples.jsonl"))
    print(f"xong: {out}  (train {train_sec}s, đỉnh VRAM {peak_gb} GB)")


if __name__ == "__main__":
    main()
