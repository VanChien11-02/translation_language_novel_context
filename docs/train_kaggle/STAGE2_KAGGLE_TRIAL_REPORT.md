# Stage 2 — Báo cáo thử nghiệm fine-tune Qwen3-4B và Gemma 3 4B trên Kaggle

> Báo cáo lịch sử của Qwen3 và Gemma 3. Các đường dẫn, lệnh và mốc val bên dưới thuộc những lần thử này. Xem [kết quả Gemma-4-E4B và quyết định 2E](../STAGE2_FINETUNE.md) để tra phiên bản đang sử dụng.

> **Trạng thái (cập nhật 26/11/2026).** Tài liệu gồm hai đợt:
> - **Đợt 1 (mục 1–10):** thử nghiệm trên bundle **template v1**, chỉ mẫu **labeled** của ch.1–4 và 6–9 (ch.10 làm val). Đã xong.
> - **Đợt 2 (mục 11–17):** bundle **template v2** có thêm ch.5 và dữ liệu **unlabeled ch.11–30**; hai model được train lại trên ch.1–30, rồi **train tiếp trên ch.31–50**, và **trên ch.51–90** (cả Qwen3-4B lẫn Gemma 3 4B). Val hiện tại: ch.10, 32, 33, 48, 58, 85; val_labeled: ch.10, 32, 48, 58, 85.
>   **Kết quả mới nhất ở mục 13.2–13.3 (ch.31–50), 13.5 (Qwen ch.51–90) và 13.6–13.7 (Gemma ch.51–90, cấu hình dịch).** Việc sửa lỗi xưng hô chuyển sang Stage 3 (danh sách việc ở `STAGE3_FIX_LIST.md`); kiểm tra lỗi chữ Hán của Qwen để sau; Gemma 3 12B hoãn đến sau khi hoàn thành toàn bộ dự án. Phần phân tích độ nhiễu, thiết kế val, lưu/tiếp tục train, chuyển nền tảng và ghi `ModelVersions` cũng nằm ở đây.
>
> Mục 1–10 giữ nguyên số liệu của Đợt 1; chỗ nào đã lỗi thời được ghi "(đã cập nhật ở Đợt 2)".
>
> **Model Gemma 3 12B chưa triển khai** cho đến khi Gemma 3 4B ổn định (điều kiện ở mục 17.4).
> Kiểm tra Stage 3 và Stage 4 để sau, sau khi xong Stage 2.

Ngày lập: 18/11/2026; cập nhật Đợt 2: 19/11/2026; cập nhật kết quả train tiếp ch.31–50 và quy trình lưu/ghi phiên bản: 20/11/2026; cập nhật Qwen ch.51–90 và quy tắc so sánh cùng bundle: 22/11/2026; cập nhật Gemma ch.51–90, chỉ số chữ lạ và cấu hình dịch: 25/11/2026. Các số liệu lấy từ log, `results.json`, `compare.md`, `issues.md` và các phân tích trên bundle đã gửi;
phần nào chưa kiểm chứng sẽ ghi rõ "chưa kiểm tra" hoặc "ước lượng". Chỗ cần bạn điền số được đánh dấu `<điền>`.

---

## 1. Tóm tắt

> *Bảng và kết luận dưới đây là của **Đợt 1** (v1, một chương val). Kết quả mới nhất sau khi train tiếp nằm ở mục 13.2–13.8 (tốc độ suy luận ở 13.9) và có thể đổi một số nhận định (đặc biệt về vòng lặp).*

| | Qwen3-4B | Gemma 3 4B |
|---|---|---|
| Fine-tune chạy được trên Kaggle T4 | Có | Có |
| Cấu trúc đầu ra `[P1]…[Pn]` đúng số đoạn | **100%** ở mọi cấu hình thử | 86–93% ở T=0.3 (1–2 chunk hỏng/lần chạy) |
| Vòng lặp / tràn đoạn / bỏ đoạn | **0** chunk trong 84 | **~5 chunk trong 56** ở T=0.3 |
| Vi phạm quy tắc xưng hô (prompt có nhãn, T=0.3) | 4,6% (17/372, 3 seed) | 5,0% (18/361, 3 seed) → **hòa trong mức nhiễu** |
| Lỗi số (vd. "chín" → "mười hai") | 1–2 đoạn/lần chạy | **5–8 đoạn/lần chạy**, ở mọi cấu hình |
| Thời gian train (600 mẫu, 2 epoch) | ~2263 s (≈38 phút) | ~3237 s (≈54 phút, chậm hơn ~43%) |
| VRAM đỉnh (`max_memory_allocated`) | 3,51 GB | 5,2 GB |

**Kết luận tạm thời:** giữ **Qwen3-4B** làm model chính. Gemma 3 4B chưa cho thấy lợi thế đo được, lại có ba kiểu lỗi cấu trúc và
lỗi số mang tính hệ thống. Các kết luận này dựa trên **14 chunk của một chương**, nên chỉ mang tính tham khảo (mục 7). *(Kết luận của Đợt 1; xem lại ở mục 13.3.)*

---

## 2. Dữ liệu

### 2.1 Nguồn và phạm vi
- Truyện: `blue-archive`. Xuất từ SQL Server bằng Stage 1 (`step12_export`), **template v1**, `scope = chapter`, `seed = 13`.
- Các chương có nhãn đã duyệt: 1–10. Cách dùng trong lần thử này:

| Phần | Chương | Số mẫu | Ghi chú |
|---|---|---|---|
| **train** | 1, 2, 3, 4, 6, 7, 8, 9 | 1125 (labeled 600 + unlabeled 525) | **Chương 5 không có mẫu nào** (đã bổ sung ở Đợt 2, mục 11) |
| **val** | 10 (toàn bộ) | 14 chunk | `val_labeled.jsonl` (prompt có nhãn) và `val.jsonl` (prompt không nhãn) |

- Số mẫu train theo chương: ch.1=69, ch.2=103, ch.3=158, ch.4=158, ch.6=143, ch.7=138, ch.8=202, ch.9=154.
- Mức chunk: `chunk` 781, `mid` 344 (`mid` là chunk bắt đầu giữa chương, để tăng mẫu). Có `prev` (đoạn trước) 724 mẫu, có `examples` 512 mẫu.
- Đã loại 47 mẫu trùng. Kiểm tra ranh giới train/val: **0 vi phạm**; ví dụ lấy từ đoạn val: **0**.

### 2.2 Trong lần thử này chỉ train bằng mẫu `labeled`
- Chạy với `--styles labeled` → **600 mẫu** (token: min 342, trung bình 1146, p95 1763, **max 2155**).
  Bundle còn 525 mẫu `unlabeled` (cùng đoạn, nhãn bị gỡ) nhưng **chưa dùng**.
- Hệ quả quan trọng: model học với prompt **có nhãn**, trong khi khi dịch chương mới (Stage 3) **không có nhãn**.
  Vì vậy số liệu "prompt không nhãn" (mục 6.4) chưa phản ánh chất lượng thực tế.

### 2.3 Định dạng một mẫu (v1)
Mỗi dòng `train.jsonl` gồm: `context` (`style_guide`, `scene`, `characters`, `pronouns`, `glossary`, `facts`), `paras`
(`id`, `para`, `mode`, `speaker`, `listener`, `state`, `text`), `prev`, `examples`, `target`, cùng các trường quản lý
(`chapter`, `para_start`, `para_end`, `granularity`, `style`, `split`, `source_hash`, `context_hash`).
Đáp án (`target`) có dạng `[P1] …\n[P2] …`.

### 2.4 Lưu ý lệch phiên bản (quan trọng)
Bundle dùng để thử nghiệm là **template v1** (nhãn trong prompt, dạng `[P1 | speech | Arona>Sensei | worried]`).
Repo hiện tại (`src/shared`) đã là **template v2** (không có người nói/nghe/state; chỉ `[P1 | speech]`, mode đoán từ văn bản).
→ **Adapter đã train trên v1 không dùng được với prompt v2.** Khi có dữ liệu unlabeled và export lại bằng v2, **phải train lại**
cả hai model.

> *(Đã cập nhật ở Đợt 2: bundle v2 đã được export và hai model đã được train lại trên ch.1–30; xem mục 11–13.)*

---

## 3. Môi trường Kaggle

| Mục | Giá trị (theo log) |
|---|---|
| GPU | Tesla T4, 1 GPU dùng để train (bộ nhớ khả dụng 14,562 GB), **không có bf16 (fp16)** |
| Python / Torch / CUDA | 3.13 / 2.11.0+cu130 / Toolkit 13.0 |
| Thư viện | Unsloth 2026.11.4–2026.11.5, Transformers 5.17.0 |
| Cần bật | **Internet = On** (tải model từ Hugging Face), secret `HF_TOKEN` |
| Cảnh báo vô hại | xformers không nạp được với torch 2.11 (Unsloth dùng attention của PyTorch); `HF_HUB_ENABLE_HF_TRANSFER` deprecated |

Model nạp ở 4-bit (`load_in_4bit=True`, `dtype=None`), `max_seq_length = 4096`.
Tên model mặc định theo preset trong `model_adapter.py` (nên kiểm tra lại trên Hugging Face vì tên có thể đổi; có thể ghi đè bằng `--model-name`):

| Preset | Tên Hugging Face (mặc định) | Loader |
|---|---|---|
| `qwen3-4b` | `unsloth/Qwen3-4B-bnb-4bit` | `FastLanguageModel` |
| `gemma-3-4b` | `unsloth/gemma-3-4b-it-unsloth-bnb-4bit` | `FastModel` |
| `gemma-3-12b` | `unsloth/gemma-3-12b-it-unsloth-bnb-4bit` | `FastModel` — **chưa chạy** |
| `gemma-2-9b` | `unsloth/gemma-2-9b-it-bnb-4bit` | `FastLanguageModel` — **chưa chạy** |

---

## 4. Thông số fine-tune (giống nhau cho cả hai model)

Hai model được train bằng cùng script `compare_models.py` với cùng siêu tham số để so sánh công bằng.

| Tham số | Giá trị |
|---|---|
| Phương pháp | QLoRA (4-bit) bằng Unsloth + TRL `SFTTrainer` |
| LoRA rank `r` / `lora_alpha` / dropout / bias | 16 / 16 / 0 / none |
| Tham số huấn luyện được | 33.030.144 / 4.055.498.240 (**0,81%**) — số liệu log của Qwen |
| Module LoRA — Qwen3 | `q,k,v,o,gate,up,down_proj`; `use_gradient_checkpointing="unsloth"` |
| Module LoRA — Gemma 3 | `finetune_language_layers=True`, attention + MLP bật, **`finetune_vision_layers=False`** |
| Learning rate / scheduler | 2e-4 / linear |
| Warmup | `warmup_ratio=0.05` (thư viện đã đổi tên thành `warmup_steps`, giá trị vẫn được chuyển tiếp) |
| Optimizer / weight decay | `adamw_8bit` / 0,01 |
| Epoch | 2 |
| Batch mỗi thiết bị × tích lũy gradient | 1 × 8 (batch hiệu dụng 8) |
| `max_seq_length` | 4096 (mẫu dài hơn bị bỏ; thực tế 0 mẫu bị bỏ) |
| Seed | 13 |
| `logging_steps` | 5 |
| Dữ liệu train | 600 mẫu `labeled`, ch.1–4, 6–9 |
| **Packing** | **Bật mặc định (Unsloth)** → 600 mẫu gộp thành **172 hàng**, 2 epoch = **44 bước tối ưu** (Qwen) |

### 4.1 Mặt nạ loss (chỉ tính loss trên đáp án)
Dùng `train_on_responses_only`; đã kiểm tra bằng `check_masking` (vùng tính loss bắt đầu bằng `[P1]`, không lẫn prompt, kết thúc bằng token cuối lượt).

| | Qwen3 | Gemma 3 |
|---|---|---|
| Đầu lượt user | `<\|im_start\|>user\n` | `<start_of_turn>user\n` |
| Đầu lượt trả lời | `<\|im_start\|>assistant\n` | `<start_of_turn>model\n` |
| Token cuối lượt | `<\|im_end\|>\n` | `<end_of_turn>\n` |
| Vai `system` | Có | **Không** → gộp `SYSTEM` vào đầu lượt user |
| Khối think | `enable_thinking=False` → khối `<think>\n\n</think>\n\n` rỗng nằm trong phần trả lời | Không có |

### 4.2 Kết quả train
| | Qwen3-4B | Gemma 3 4B |
|---|---|---|
| Thời gian | ~2263 s (log: 2271 s, 44 bước ≈ 45–52 s/bước) | ~3237 s |
| `train_loss` cuối | 0,7223 (giảm đều từ 1,18 xuống ~0,59) | ≈ 0,48 |
| VRAM đỉnh | 3,51 GB | 5,2 GB |

> **Không so sánh `train_loss` giữa hai model:** tokenizer khác nhau nên số token khác nhau; loss thấp hơn không có nghĩa học tốt hơn.

---

## 5. Cách đánh giá

- **Tập val:** 14 chunk của **chương 10** (9–14 đoạn/chunk, ~124 đoạn có kiểm tra xưng hô), dịch bằng đúng prompt inference.
- **Sinh văn bản mặc định:** `temperature=0.3, top_p=0.9, repetition_penalty=1.05`, `max_new_tokens = 1,5 × số token gold + 64`.
  Lần thử khác: greedy (`rep=1.1`) và `T=0.7, top_p=0.95, top_k=64`.
- **Chỉ số có sẵn (từ `train_utils`):** `para_ok` (đúng số đoạn), tỉ lệ vi phạm xưng hô (so với rule trong `<pronouns>` bằng `pronoun_qa`),
  độ giống gold (tỉ lệ ký tự, thô), `think_tag`.
- **Chỉ số bổ sung (`quality_checks.py`, heuristic):** vòng lặp (cụm 3 từ hoặc cụm ký tự lặp ≥ 6 lần), đoạn lệch số so với gold, tỉ lệ nhớ tên riêng,
  và dòng `ĐOẠN` trong `issues.md` (thiếu/thừa `[P#]` so với gold).
- **Quy trình nhiều lần chạy:** `--eval-only` nạp lại adapter đã lưu, chạy nhiều seed (`--sample-seed`) và nhiều cấu hình sampling (`--tag`).

---

## 6. Kết quả

### 6.1 Lần chạy đầu (không seed, T=0.3)
| | para_ok | Vi phạm xưng hô | Giống gold |
|---|---|---|---|
| Qwen3-4B, prompt có nhãn | 100% | 8,1% (10/124) | 0,752 |
| Gemma 3 4B, prompt có nhãn | 92,9% | 5,9% (7/119) | 0,746 |

### 6.2 Các cấu hình sampling (tập `labeled`, 14 chunk)
| Cấu hình | Model | para_ok | Vi phạm xưng hô | Mẫu lặp | Đoạn lệch số |
|---|---|---|---|---|---|
| T=0.3, seed 1 | Qwen | 100% | 6/124 | 0 | 2 |
| | Gemma | 92,9% | 8/124 | 1 (tràn đoạn) | 7 |
| T=0.3, seed 2 | Qwen | 100% | 4/124 | 0 | 1 |
| | Gemma | 92,9% | 5/121 | 1 (lặp ký tự) | 5 |
| T=0.3, seed 3 | Qwen | 100% | 7/124 | 0 | 1 |
| | Gemma | 85,7% | 5/116 | 2 (lặp ký tự + lặp nặng) | 6 |
| Greedy, `rep=1.1` | Qwen | 100% | 6/124 | 0 | 2 |
| | Gemma | 92,9% | 9/124 | 0 (nhưng gộp 2 đoạn) | 8 |
| T=0.7, top-k 64, top-p 0.95 | Qwen | 100% | **17/124 (13,7%)** | 0 | 1 |
| | Gemma | 100% | 12/124 (9,7%) | 0 | 6 |

Cột "mẫu lặp" ở bảng này đã tính theo bản `quality_checks.py` mới nhất (có phát hiện lặp ký tự); các bảng `compare.md` cũ có thể đếm thiếu.

### 6.3 Các kiểu lỗi cấu trúc của Gemma 3 4B (ở T=0.3 và greedy)
| Kiểu lỗi | Ví dụ |
|---|---|
| **Lặp vô hạn ở mức ký tự** | ch.10 đoạn 71, tại P11 (gold là "(Ôm chặt)"): sinh `GriGriGri…`, mất P12–P14 (seed 2 và 3) |
| **Lặp nặng, mất cuối chunk** | ch.10 đoạn 94: một cụm lặp ~578 lần, chỉ ra 5/13 đoạn (lần chạy đầu và seed 3) |
| **Tràn đoạn (không dừng)** | ch.10 đoạn 57, seed 1: gold 14 đoạn, bản dịch 23 (bịa thêm P15–P23 lặp lại) |
| **Gộp đoạn** | ch.10 đoạn 107, greedy: P9 và P10 gộp làm một, mất `[P10]` |

Qwen3-4B **không có** lỗi cấu trúc nào trong 6 lần chạy (84 chunk).

### 6.4 Lỗi nội dung
- **Lỗi số của Gemma mang tính hệ thống:** nguồn "nine students" (gold "chín") bị dịch thành "mười", "hai mười", "sáu", hoặc "triệu", và đôi khi mất số "68" trong "Vạn Sự Ốc 68".
  Lặp lại ở mọi cấu hình, nên đổi sampling không sửa được. Tập train **không có đoạn nào chứa "nine"**, nên một phần có thể do thiếu dữ liệu.
  Qwen chủ yếu chỉ bỏ sót số ở một đoạn.
- **Xưng hô:** cả hai model đôi khi dùng "tao/ngươi" cho Hoshino trong cảnh thù địch dù rule không cho phép (khác đoạn ở mỗi model) — điểm yếu chung ở trạng thái giận dữ.
- **Nhiệt độ cao làm xưng hô xấu đi ở cả hai model** (Qwen 4,6% → 13,7% khi T=0.7).
- **Chỉ số tên riêng không dùng để quyết định:** các tên bị đánh dấu thiếu giống hệt nhau ở mọi model/cấu hình ("Trưởng, Kỷ, Luật, Helmet, Gang, …");
  gold viết "Hội Trưởng ủy Ban Kỷ Luật" với cách viết hoa không nhất quán nên bị báo nhầm.
- **Chỉ số lệch số có báo nhầm** (vd. gold "200" so với "hai trăm"); dùng để đọc tay, không phải điểm tuyệt đối.

### 6.5 Số liệu "prompt không nhãn" (chỉ lần chạy đầu)
Qwen 16,1% / Gemma 15,3% vi phạm xưng hô. **Không dùng để quyết định:** hai model chỉ được train bằng prompt có nhãn
nên đây là bài kiểm tra ngoài phân phối.

---

## 7. Điểm ổn và hạn chế

### 7.1 Điểm ổn
- Quy trình fine-tune và đánh giá **chạy ổn định trên Kaggle T4** cho cả hai model; mặt nạ loss đã được kiểm tra đúng.
- **Qwen3-4B ổn định:** 100% đúng số đoạn, không vòng lặp, xưng hô ~4,6–5,4%, ít lỗi số, train nhanh, ít VRAM.
- Lớp `model_adapter.py` làm template v1/v2 chạy được cho cả hai họ model mà **không sửa** `prompt_template.py` / `train_utils.py`
  (đã có 8 test offline; bản Qwen cho ra chuỗi giống hệt template gốc).
- Bộ công cụ so sánh **tái lập được** (seed cố định, ghi tham số vào `results.json`) và cho phép **đánh giá lại không cần train** (`--eval-only`).
- Gemma 3 4B xưng hô **ngang** Qwen và còn dư VRAM trên T4.

### 7.2 Hạn chế (cần biết khi diễn giải)
1. **Tập val nhỏ và hẹp:** 14 chunk, một chương (ch.10), ~124 đoạn. Qwen lặp lại cùng cấu hình dao động từ 4 đến 10 lỗi xưng hô,
   nên chênh lệch dưới ~3 điểm phần trăm là **nhiễu**. Chưa thể kết luận model nào xưng hô tốt hơn.
2. **Train hẹp:** chỉ ch.1–4, 6–9 (600 mẫu labeled); **chương 5 vắng mặt**; chưa có dữ liệu unlabeled.
3. **Lệch phiên bản:** adapter train trên template v1 (có nhãn) — phải train lại khi chuyển sang v2 (mục 2.4).
4. **Chưa đo trên prompt không nhãn đúng nghĩa** (cái mà Stage 3 thực sự dùng).
5. **Packing bật mặc định:** chỉ 44 bước cập nhật (mỗi bước ~32 nghìn token). Số bước phụ thuộc tokenizer nên **phép so sánh hai model có thể không hoàn toàn công bằng**;
   chưa kiểm tra log của Gemma và chưa thử `packing=False`. Cũng chưa so với cấu hình notebook Stage 2 gốc (không có trong các file đã gửi).
6. **Siêu tham số chưa được tinh chỉnh:** một cấu hình duy nhất (chọn mặc định hợp lý), không thử learning rate / rank / số epoch khác.
7. **Nguyên nhân lỗi lặp của Gemma chưa xác định:** có thể do fp16 trên T4 (không có bf16) hoặc do model/sampling; chưa thử T4 khác hay bf16.
8. **Chỉ số tự viết là heuristic:** độ giống gold là tỉ lệ ký tự (thô); lệch số và tên riêng có báo nhầm.
9. **Chế độ `--eval-only` và các tham số sampling mới** đã chạy được trên Kaggle ở lần thử này, nhưng chưa kiểm tra với bundle v2.
10. **Gemma 3 12B chưa chạy**, nên chưa biết kích thước lớn hơn có sửa được lỗi số và lỗi cấu trúc hay không.

> **Cập nhật Đợt 2.** Mục 2 (thiếu ch.5, chưa có unlabeled) và mục 3 (lệch phiên bản) đã được xử lý ở mục 11. Mục 4 (đo trên prompt không nhãn), 5 (packing),
> 1 (val nhỏ) được bàn ở mục 12–15. Các hạn chế mới (chỉ số xưng hô cần nhãn vàng, rule cho nhân vật mới, bẫy ch.25) nằm ở mục 14–16.

---

## 8. Các file trong dataset Kaggle `novel-bundle`

Khi chạy, sao chép toàn bộ vào `/kaggle/working` (`shutil.copytree`) vì `/kaggle/input` chỉ đọc.

| File / thư mục | Chức năng |
|---|---|
| `drive_bundle/` | Gói dữ liệu export từ Stage 1 (xem bảng dưới). |
| `gemma-3-4b-adapter/` | Adapter LoRA đã train: `adapter_config.json`, `adapter_model.safetensors`, `README.md`. Vị trí adapter Qwen: `qwen3-4b-adapter/`. |
| `compare_models.py` | Script chính: train QLoRA rồi dịch val và chấm điểm; hoặc `--eval-only` nạp adapter có sẵn. Tham số chính: `--model`, `--data-dir`, `--out-dir`, `--styles`, `--epochs`, `--max-steps`, `--lr`, `--rank`, `--batch`, `--grad-accum`, `--max-seq`, `--seed`, `--packing` (mặc định **tắt**), `--train-chapters` / `--replay-frac` / `--init-adapter` (train tiếp), **`--save-steps` / `--save-total-limit` / `--resume` (`auto`, `hub` hoặc đường dẫn) / `--push-to-hub` / `--hub-subdir`** (lưu định kỳ, tiếp tục, đẩy lên Hugging Face), `--eval-sets`, `--eval-n`, các tham số sampling (`--temperature`, `--top-p`, `--top-k`, `--rep-penalty`, `--no-repeat-ngram`, `--greedy`, `--sample-seed`), `--adapter-dir`, `--tag`. Ghi `optimizer_steps`, `init_adapter`, `train_chapters`, `replay_frac`, `resumed_from`, `save_steps`, `hub_repo`, `hub_subdir` vào `results.json`; mỗi mẫu trong `samples.jsonl` có thêm `source` và `gold_pron_bad`. Có `resolve_data_dir()` báo lỗi rõ khi sai `--data-dir`. Có `--ban-cjk`. Có `--batch-size` (mặc định 1) và `--batch-sort`; ghi `timing` (giây mỗi chunk, token/s, bước/s, hiệu suất lô). |
| `model_adapter.py` | Lớp tương thích model: `FAMILIES`, `PRESETS`, `install()`, `text_tokenizer()`, `evaluate()`. **Qwen là họ "native"** (`install()` không thay hàm nào nên luôn khớp đúng v1 hoặc v2; template v2 kết thúc bằng `<\|im_end\|>` không có `\n`). Gemma kết thúc bằng `<end_of_turn>` không có `\n`, vai `system` gộp vào lượt user. Thêm `count_trainable()` và `ensure_lora_trainable()` để kiểm tra khi train tiếp từ adapter. `cjk_token_ids()` và tham số `ban_cjk` của `evaluate()` (cấm token chữ Hán qua `suppress_tokens`; chưa chạy trên GPU). `evaluate()` dịch theo lô (đệm trái, gom theo độ dài nguồn) và đo thời gian; chưa chạy hết trên Qwen. |
| `compare_results.py` | Gom `runs/*/results.json` + `samples.jsonl` thành `compare.md` (cột: `para_ok`, vi phạm xưng hô, **vi phạm ròng** (trừ đoạn gold cũng bị báo), độ giống gold, mẫu lặp, lặp max, đoạn lệch số, tên riêng nhớ, sampling), `samples_compare.md` (đối chiếu gold và từng model; chạy với tham số `0` để in đầy đủ, mặc định cắt 900 ký tự và **không dùng để đếm đoạn**) và `issues.md` (vòng lặp, lệch số, dòng `ĐOẠN` cho thừa/thiếu `[P#]` so với gold). |
| `quality_checks.py` | Chỉ số heuristic: `loop_score` (lặp theo cụm 3 từ **và** theo cụm ký tự như `GriGriGri…`, bỏ qua chuỗi chỉ toàn dấu như `............`), `number_diffs`, `name_recall`, `aggregate`. Thêm `cjk_count`, `max_char_run`, `artifact_flags` (chữ Hán và chuỗi ký tự lặp so với gold **và nguồn**; mục 14.9). |
| `test_model_adapter.py` | Test offline (tokenizer và model giả) cho adapter, `evaluate()` và các hàm đếm tham số trainable; chạy `BUNDLE=<drive_bundle> python test_model_adapter.py`. Đã chạy trên cả bundle v1 lẫn v2. |
| `test_quality_checks.py` | Test cho các chỉ số heuristic (kể cả lặp ký tự, báo nhầm chuỗi dấu, tốc độ). |
| `data_select.py` | Chọn dữ liệu train theo chương (`parse_chapters`, `select_train`) và trộn lại một tỉ lệ mẫu cũ (replay), cố định theo `--seed`. |
| `paired_compare.py` | So sánh **theo cặp** hai (nhóm) lần chạy trên cùng các chunk val, lấy trung bình qua seed, bootstrap khoảng tin cậy 95% trên chunk (mục 14.6). Có `--split-at N` (tách chương ≤ N và > N), `--by-chapter`, và **kiểm tra băm bundle**: dừng nếu hai nhóm dùng `val.jsonl` / `val_labeled.jsonl` khác nhau (`--allow-different-bundle` để bỏ qua). |
| `rescore_runs.py` | Chấm lại các lần chạy đã có (`samples.jsonl`) bằng val/val_labeled hiện tại, cập nhật `results.json["eval"]`, giữ `.bak`, ghi `rescored_with`; cảnh báo khi prompt đã khác; báo lỗi rõ khi thiếu file (mục 14.8). |
| `test_data_select.py`, `test_paired_compare.py`, `test_rescore_runs.py` | Test offline cho các file trên (`test_rescore_runs.py` cần `BUNDLE=<drive_bundle>`). |
| `resume_utils.py` | Dấu vân tay dữ liệu và cấu hình (`fingerprint`, `verify`), `latest_checkpoint`, `resolve_resume`: **từ chối tiếp tục khi dữ liệu hoặc tham số khác lần đầu** (nếu không sẽ ra kết quả sai mà không báo lỗi). |
| `hub_sync.py` | `HubSync`: đẩy và kéo checkpoint, adapter, `results.json` lên repo Hugging Face riêng tư (chỉ giữ checkpoint mới nhất trên repo); callback đẩy mỗi lần lưu, lỗi mạng chỉ cảnh báo. |
| `register_model_version.py` | Tạo dòng cho `dbo.ModelVersions` từ `results.json` (và `samples.jsonl`); mặc định chỉ in (dry-run); có `--execute`, `--activate --yes`, `--expect-template` (mục 17.7). |
| `test_resume_utils.py`, `test_hub_sync.py`, `test_register_model_version.py` | Test offline cho ba file trên (giả lập API Hugging Face và DB; chưa chạy với mạng hoặc SQL Server thật). |

### Trong `drive_bundle/` (từ Stage 1)
| File | Chức năng |
|---|---|
| `manifest.json` | Phiên bản template (`v1`), hash, số mẫu, cấu hình export (`val`, `scope`, `seed`, `train_styles`). Dùng để kiểm tra khớp phiên bản. |
| `train.jsonl` | 1125 mẫu train (600 labeled + 525 unlabeled). |
| `val.jsonl` | 14 chunk val, **prompt không nhãn**. |
| `val_labeled.jsonl` | 14 chunk val, **prompt có nhãn** (có người nói/nghe/state để chấm xưng hô). |
| `prompt_template.py` | Khuôn prompt (v1) dùng chung cho train và dịch. |
| `train_utils.py` | Nạp bundle, kiểm tra bản ghi, dựng văn bản train, mặt nạ loss, đo token, chấm điểm (`score_output`, `summarize`). |
| `pronoun_qa.py` | Kiểm tra xưng hô: so bản dịch với rule `<pronouns>` theo (speaker, listener, mode, state). |

### Ghi chú vận hành
- **Đặt `HF_TOKEN`:** Kaggle Secrets không tự thành biến môi trường. Đọc bằng `UserSecretsClient().get_secret("HF_TOKEN")` rồi gán `os.environ["HF_TOKEN"]` trước khi chạy script.
- **Chỉ dùng 1 GPU:** đặt `CUDA_VISIBLE_DEVICES=0` trước khi import torch.
- **Đừng để lẫn `prompt_template.py` v1 và v2** trong cùng thư mục chạy (script kiểm tra `template_version` trong manifest).
- Lưu kết quả bằng **Save Version** hoặc tải `runs/` về trước khi tắt phiên; `ckpt/` rất nặng và không cần giữ.
- Khi cập nhật script, thay cả bản trong `/kaggle/working` (chỗ thực sự chạy), không chỉ bản trong dataset.

---

## 9. Việc tiếp theo (hoàn thiện dữ liệu unlabeled rồi fine-tune lại hai model)

> *Cập nhật 19/11/2026:* mục 1–5 đã xong (mục 4 và 5 được cập nhật bên dưới). Kế hoạch chi tiết cho mục 6–9 nằm ở mục 15 (val), 16 (rule và nhãn vàng) và 17 (train tiếp, điều kiện cho Gemma 12B).

1. **[ĐÃ XONG — 18/11/2026] Hoàn thành dữ liệu unlabeled** (Stage 1, `step13_ingest` cho ch.11–30). Đã áp dụng `usable(chunk, style)` kèm lọc chất lượng căn đoạn trong `step12_export.py`:
   20 chương chưa gán nhãn tay (`IsConfirmed = 0`, ch.11–30) chỉ xuất ở kiểu `unlabeled` (thu được **484 mẫu train** sạch sau khi tự động loại các chunk có `cờ chất lượng bản dịch=32`, `đoạn dịch bị gộp=29`, `căn đoạn kém=11`, `thiếu bản dịch=7`).
2. **[ĐÃ XONG — 18/11/2026] Kiểm tra và nạp bổ sung chương 5:** xác định nguyên nhân trước đó là file Excel chương 5 (299 đoạn, `confirmed = Y`) hoàn tất sau thời điểm chạy `prepare`/`export` ngày 13/11. Đã chạy lại `stage1.py all` nạp đủ 299 đoạn của chương 5 vào SQL Server, đóng góp **178 mẫu train** (`112 labeled` + `66 unlabeled`).
3. **[ĐÃ XONG — 18/11/2026] Đồng bộ `shared` và export lại bằng template v2:** gói `data/export/drive_bundle/` mới nhất đã ở **`template_version = "v2"`** (`pronoun_config`: `open+hero`, `max_lines = 32`, `mode_source = "para_mode.guess_mode"`):
   - **`train.jsonl`: 1694 mẫu** (`708 labeled` từ ch.1–9 + `986 unlabeled` gồm `502` từ ch.1–9 và `484` từ ch.11–30; mức `chunk = 1177`, `mid = 517`; max token = `2621`).
   - **`val.jsonl` / `val_labeled.jsonl`: 14 mẫu** của chương 10 (max token = `2626`; kiểm tra rò rỉ train/val = `0`).
4. **[ĐÃ XONG — 19/11/2026] Kiểm tra adapter với bundle v2 trước khi train:** đã chạy `BUNDLE=<drive_bundle v2> python test_model_adapter.py` (cùng test chỉ số) trên bundle v2 thật. Test phát hiện một lỗi: template v2 kết thúc chuỗi train bằng `<|im_end|>` **không có `\n`** (để TRL không thêm EOS thứ hai) trong khi adapter bản cũ ép thêm `\n`. Đã sửa (Qwen thành họ native, Gemma dùng `<end_of_turn>` không `\n`), xem mục 12.1. Đây là test offline với tokenizer giả, chưa chạy trên GPU.
5. **[ĐÃ XONG — train lại ch.1–30; cần xác nhận cấu hình ở mục 12.3] Train lại cả hai model** trên gói `drive_bundle` v2 mới (1694 mẫu) với cùng siêu tham số, `--styles labeled,unlabeled`; **xác nhận và cân nhắc `packing=False`** (thêm `packing=False, save_strategy="no"` vào `SFTConfig`)
   để số bước cập nhật không phụ thuộc tokenizer. *(Bản script mới đặt `--packing` mặc định tắt và `save_strategy="no"`.)*
6. **Đánh giá chính trên prompt không nhãn** (đúng với Stage 3). Nên chạy ≥ 3 seed và báo cáo thêm: số chunk hỏng cấu trúc, lệch số, xưng hô.
7. **Mở rộng val:** thêm chương khác ngoài ch.10 và thêm chunk có số liệu (nguồn tiếng Anh có "nine", "twelve", "68"…) để phép đo bớt nhiễu.
8. **Bổ sung dữ liệu train** (tiếp tục `step13_ingest` cho ch.31–100 nếu cần) có số và các đoạn ngắn dạng hành động trong ngoặc, như "(Ôm chặt)".
9. **Điều kiện bắt đầu Gemma 3 12B (chỉ khi Gemma 3 4B ổn định):** (a) 0 chunk hỏng cấu trúc trên ≥ 3 seed ở cấu hình dịch thật;
   (b) `para_ok` 100%; (c) số đoạn lệch số tiệm cận Qwen; (d) đã xác định nguyên nhân lỗi lặp (fp16/T4 hay model). Khi đó chạy `--max-steps 8` trước để ước lượng thời gian
   và đối chiếu hạn mức GPU Kaggle.
10. *(Để sau)* Kiểm tra Stage 3 và Stage 4, trong đó có bước tự kiểm tra mỗi chunk dịch (đủ `[P1]…[Pn]`, không lặp) và dịch lại khi hỏng.

---

## 10. Lệnh tham khảo (Kaggle)

```python
# Cell 1 (trước khi import torch)
import os, shutil
os.environ["CUDA_VISIBLE_DEVICES"] = "0"
from kaggle_secrets import UserSecretsClient
os.environ["HF_TOKEN"] = UserSecretsClient().get_secret("HF_TOKEN")
SRC, DEST = "/kaggle/input/datasets/<tài-khoản>/novel-bundle", "/kaggle/working"
for item in os.listdir(SRC):
    s, d = os.path.join(SRC, item), os.path.join(DEST, item)
    shutil.copytree(s, d, dirs_exist_ok=True) if os.path.isdir(s) else shutil.copy2(s, d)
DATA = "/kaggle/working/drive_bundle"
```

```bash
# Cell 2
!pip install -q unsloth

# Train + đánh giá (mỗi model một lệnh)
!python compare_models.py --model qwen3-4b   --data-dir {DATA} --out-dir /kaggle/working/runs
!python compare_models.py --model gemma-3-4b --data-dir {DATA} --out-dir /kaggle/working/runs

# Đánh giá lại adapter đã lưu với cấu hình sampling khác
!python compare_models.py --model gemma-3-4b --data-dir {DATA} --out-dir /kaggle/working/runs \
    --eval-only --adapter-dir /kaggle/working/adapter --eval-sets labeled --tag _greedy --greedy --rep-penalty 1.1

# Gom kết quả (tham số 0 = in đầy đủ trong samples_compare.md)
!python /kaggle/working/compare_results.py /kaggle/working/runs 0
```

---

# ĐỢT 2 — Bundle v2, train lại ch.1–30, độ nhiễu và kế hoạch tiếp theo

## 11. Bundle v2 (ch.1–30)

### 11.1 Nội dung bundle (số liệu từ export của bạn, mình đã kiểm tra lại)
| Mục | Giá trị |
|---|---|
| Template | `v2` (hash `prompt_template.py`, `para_mode.py`, `train.jsonl`, `val.jsonl`, `val_labeled.jsonl` đều khớp `manifest.json`) |
| `pronoun_config` | `open+hero`, `max_lines = 32`, `mode_source = para_mode.guess_mode` |
| `train.jsonl` | **1694 mẫu** = 708 labeled (ch.1–9, gồm ch.5) + 986 unlabeled (502 từ ch.1–9 và 484 từ ch.11–30); mức `chunk` 1177, `mid` 517 |
| `val.jsonl`, `val_labeled.jsonl` | 14 mẫu mỗi file, **chương 10** (chương 10 chỉ nằm ở val) |
| Token lớn nhất | 2621 (train), 2626 (val) theo script export (so với 2446 ở Đợt 1) |
| Kiểm tra | `validate_records` không báo lỗi; rò rỉ train/val = 0 (không mẫu train nào có `prev`/`examples` chứa văn bản val; không trùng `source_hash`) |

- **Chương 5:** nguyên nhân thiếu ở Đợt 1 là file Excel chương 5 (299 đoạn, `confirmed = Y`) hoàn tất sau lần `prepare`/`export` ngày 13/11. Đã nạp lại và đóng góp 178 mẫu (112 labeled + 66 unlabeled).
- **Chương 11–30:** 484 mẫu, chỉ ở kiểu `unlabeled` (bản dịch chưa gán nhãn tay, `IsConfirmed = 0`), mỗi chương khoảng 15–54 mẫu. Các chunk bị loại tự động: cờ chất lượng bản dịch 32, đoạn dịch bị gộp 29, căn đoạn kém 11, thiếu bản dịch 7 (theo ghi chú của bạn ở mục 9).

### 11.2 Hai kiểu prompt khác nhau rõ rệt
| Nhóm mẫu | Số dòng `<pronouns>` trung bình |
|---|---|
| `labeled` (ch.1–9) | khoảng 5,6 (chỉ các rule của đúng cặp có nhãn trong chunk) |
| `unlabeled` ch.1–9 | khoảng 27,8 |
| `unlabeled` ch.11–30 | khoảng 26,5 |
| val (`val.jsonl`) | 32 (đạt trần `max_lines`) |

Kiểu `unlabeled` là kiểu Stage 3 thực sự dùng (không có nhãn trong prompt). Vì vậy **`val.jsonl` mới là tập đo chính**, còn `val_labeled.jsonl` đo "khi biết đúng nhãn thì có tuân thủ rule không" (và cung cấp nhãn vàng để chấm, mục 14.3).
Phân bố `mode` (speech, narration, thought) của ch.11–30 tương tự ch.1–9, nên bước đoán mode không lệch bất thường.

### 11.3 Chất lượng căn chỉnh ch.11–30 (heuristic)
- Tỉ lệ độ dài tiếng Việt trên tiếng Anh theo đoạn có trung vị 1,0–1,1 ở mọi chương. Ch.1–9 không có đoạn nào ngoài khoảng [0,5; 2,2].
- Ch.11–30 có khoảng **20 đoạn** ngoài khoảng đó (0–2,4% mỗi chương; nhiều nhất ở ch.11, 14, 15, 17, 27, 29). Phần lớn hợp lý (tiếng động, câu rất ngắn), nhưng **nên đọc tay**. Ví dụ đáng nghi: ch.15 đoạn 176 (nguồn "A shotgun blast." mà bản dịch dài hơn và thêm nội dung) và ch.11 đoạn 6 (có "Senei", có vẻ gõ thiếu chữ).

### 11.4 Điểm cần xác nhận
- **Số mẫu ch.1–9 (trừ ch.5) giảm từ 1125 xuống 1032.** Chỗ giảm nằm gần hết ở kiểu `unlabeled` (525 xuống 436), còn `labeled` gần như giữ nguyên (600 xuống 596). Có thể do bộ lọc chất lượng hoặc khử trùng mới ở v2; chưa xác nhận.
- **Thời gian train dự kiến (ước lượng trước khi chạy, chưa phải số đo):** số token tăng khoảng 4 lần so với Đợt 1, nên khoảng 2,5 giờ cho Qwen và 3,5 giờ cho Gemma với 2 epoch. Số thật điền ở mục 13.

## 12. Sửa lỗi và công cụ mới

### 12.1 Các lỗi đã sửa trong lúc chuẩn bị Đợt 2
| # | Vấn đề | Cách sửa |
|---|---|---|
| 1 | Adapter bản cũ ép `\n` sau `<\|im_end\|>`; template v2 cố ý không có `\n` (tránh TRL thêm EOS thứ hai) | Qwen là họ "native" (`install()` không thay hàm nào); Gemma kết thúc bằng `<end_of_turn>` không `\n` |
| 2 | Unsloth bật packing mặc định (Đợt 1 chỉ có 44 bước) | `--packing` mặc định **tắt**; thêm `save_strategy="no"`; ghi `optimizer_steps` vào `results.json` |
| 3 | Chỉ số lặp bỏ sót vòng lặp không dấu cách (`GriGriGri…`) | Thêm phát hiện lặp ở mức ký tự; bỏ qua chuỗi chỉ toàn dấu như `............` (lần đầu báo nhầm Qwen ở chunk 29) |
| 4 | `samples_compare.md` cắt mỗi bản ở 900 ký tự nên không dùng để đếm đoạn | `compare_results.py runs 0` in đầy đủ; `issues.md` có dòng `ĐOẠN` (thừa/thiếu `[P#]` so với gold) |
| 5 | Chương chưa gán nhãn bị bỏ khỏi `train.jsonl` | `usable(chunk, style)` ở Stage 1 chỉ đòi `IsConfirmed` với kiểu `labeled` (đã làm, kèm bộ lọc chất lượng của bạn) |

### 12.2 Công cụ mới
- `compare_models.py`: `--train-chapters`, `--replay-frac`, `--init-adapter` (train tiếp từ adapter; in số tham số trainable và **dừng nếu bằng 0**), `--packing`.
- `paired_compare.py`: so sánh theo cặp theo chunk, bootstrap khoảng tin cậy (mục 14.6).
- Chỉ số **vi phạm ròng** (bỏ các đoạn mà bản gold cũng bị báo; mục 14.4).
- Lưu định kỳ và tiếp tục theo bước, đẩy lên Hugging Face: `--save-steps`, `--resume`, `--push-to-hub` (mục 17.6).
- `register_model_version.py` ghi phiên bản adapter vào `dbo.ModelVersions` (mục 17.7).
- `paired_compare.py` có thêm `--split-at` (tách chương cũ/mới), `--by-chapter` và **tự dừng khi hai nhóm dùng bundle val khác nhau** (mục 14.8).
- `rescore_runs.py` chấm lại các lần chạy cũ bằng val/val_labeled hiện tại (chỉ dùng khi prompt không đổi; mục 14.8).
- `model_adapter.py`: `silence_generation_length_warning()` lọc cảnh báo lặp `max_new_tokens` và `max_length`, và `_max_length_unset()` tạm đặt `generation_config.max_length = None` khi đánh giá rồi khôi phục (đã có test offline; **chưa xác nhận trên Kaggle** cảnh báo hết hẳn).
- Các helper và chỉ số có test offline. Phần train tiếp từ adapter đã chạy thật ở lần ch.31–50 (mục 13.2); **phần lưu theo bước, tiếp tục từ checkpoint và đẩy lên Hugging Face thật chưa chạy**, nên chạy `--max-steps 8 --save-steps 4` trước.

### 12.3 Cách xác nhận lần train ch.1–30 dùng đúng script
Mở `results.json` của lần train đó và kiểm tra:
- Có khóa `optimizer_steps` và `args.packing = false` thì đã dùng bản script mới.
- Nếu **không có**, Qwen có thể đã train với `\n` thừa sau `<|im_end|>` và packing bật. Khi đó hãy ghi rõ điều này ở mục 13 khi so sánh.

## 13. Kết quả sau khi train tiếp ch.31–50

### 13.1 Mốc ch.1–30 (chưa có số liệu)
Các file bạn gửi chưa có kết quả của hai adapter **ch.1–30 trên val mới** (ch.10, 32, 33, 48). Nếu thiếu mốc này thì **chưa thể kết luận** train tiếp ch.31–50 đã cải thiện hay làm quên (mục 13.4). Bạn điền sau khi chạy `--eval-only`:

| Tập val | Model | `para_ok` | Chunk hỏng cấu trúc | Vi phạm ròng | Đoạn lệch số |
|---|---|---|---|---|---|
| unlabeled | Qwen3-4B (ch.1–30) | `<điền>` | `<điền>` | `<điền>` | `<điền>` |
| unlabeled | Gemma 3 4B (ch.1–30) | `<điền>` | `<điền>` | `<điền>` | `<điền>` |

### 13.2 Kết quả adapter sau train tiếp ch.31–50 (một lần chạy)
**Thiết lập (theo bạn mô tả và suy ra từ kết quả):**
- Xuất phát từ adapter ch.1–30, train tiếp trên ch.31–50 (không gồm các chương val). Thời gian train tiếp: **Qwen 2688 s (≈45 phút), Gemma 4183 s (≈70 phút, chậm hơn khoảng 56%)**.
- Val `val.jsonl` (prompt không nhãn): **ch.10, 32, 33, 48**, khoảng 58 chunk. Val `val_labeled.jsonl`: **ch.10, 32, 48**, khoảng 48 chunk. Số chunk suy ra từ `para_ok` (1 chunk hỏng ứng với 0,9792 và 0,9828); nên đối chiếu với `manifest.json`.
- Ch.33 không có nhãn vàng nên chỉ đo cấu trúc, lặp, lệch số, độ giống gold; xưng hô chấm trên ~297 đoạn của 3 chương (ch.10 một mình chỉ có 124 đoạn).
- Một lần chạy, T=0.3, top-p 0,9, `rep=1,05`, **một seed**.
- Còn cần bạn điền: nền tảng và GPU đã dùng khi train tiếp `<điền>`; tham số train tiếp (lr, epoch, `--replay-frac`, packing, số bước) `<điền>`; xác nhận `results.json` có `optimizer_steps`, `train_chapters = 31-50` `<điền>`.

| Run | Tập val | `para_ok` | Vi phạm xưng hô | Vi phạm ròng | Giống gold | Mẫu lặp (lặp max) | Đoạn lệch số | Tên riêng nhớ |
|---|---|---|---|---|---|---|---|---|
| Gemma 3 4B | labeled | 1,0 | 7,07% (21/297) | 17 | 0,730 | 0 (4) | 13 | 0,939 |
| Gemma 3 4B | unlabeled | 0,983 | 13,56% (40/295) | 34 | 0,719 | 1 (7) | 21 | 0,953 |
| Qwen3-4B | labeled | 0,979 | 9,12% (27/296) | 22 | 0,717 | 1 (119) | 12 | 0,948 |
| Qwen3-4B | unlabeled | 1,0 | 14,14% (42/297) | 35 | 0,717 | 0 (5) | 15 | 0,963 |

### 13.3 Đọc kết quả
1. **Pipeline train tiếp từ adapter chạy được** cho cả hai model, không có dấu hiệu hỏng nghiêm trọng. Hạn chế: chưa có mốc ch.1–30 nên chưa đo được tác dụng của việc train tiếp.
2. **Xưng hô hòa giữa hai model.** Tập không nhãn (điều kiện Stage 3): vi phạm ròng 34 so với 35 trên khoảng 296 đoạn. Tập có nhãn: 17 so với 22. Chênh lệch 1 đến 5 đoạn nằm trong mức nhiễu (sai số chuẩn của tỉ lệ khoảng 10% trên 300 đoạn là khoảng 1,7 điểm phần trăm, tức khoảng 5 đoạn); cần `paired_compare.py` để có khoảng tin cậy.
3. **Khoảng cách có nhãn và không nhãn vẫn lớn: gấp khoảng 1,5 đến 2 lần** (vi phạm ròng Gemma 5,7% so với 11,5%; Qwen 7,4% so với 11,8%). Đây là điểm yếu lớn nhất còn lại, vì khi dịch chương mới model phải tự suy ra người nói và người nghe. Hướng cải thiện nằm ở dữ liệu và rule (mục 16), không phải ở việc đổi model.
4. **Cấu trúc: 3 sự cố trên 2 × 106 lần dịch chunk** (mỗi model dịch 48 chunk có nhãn và 58 chunk không nhãn; Gemma 2 sự cố, Qwen 1):
   - Gemma, không nhãn, ch.32 đoạn 96: dừng sớm, thiếu P13 và P14 (gold 14 đoạn, bản dịch 12), không có vòng lặp.
   - Gemma, không nhãn, ch.33 đoạn 151: lặp nhẹ (một cụm 3 từ lặp 7 lần), chưa làm sai số đoạn.
   - **Qwen, có nhãn, ch.48 đoạn 125: vòng lặp nặng (một cụm lặp 119 lần), thiếu P13 và P14.** Đây là **lần đầu Qwen có lỗi cấu trúc** (Đợt 1: 0 trong 84 chunk), nhưng cùng chunk đó ở lần dịch không nhãn lại không lặp, nên phụ thuộc sampling.
   - So với Đợt 1, tỉ lệ chunk hỏng của Gemma giảm từ khoảng 9% (5/56) xuống khoảng 2% (2/106). Nhưng khác template, khác dữ liệu, khác val, chỉ một seed, nên **không kết luận được nguyên nhân**.
5. **Lệch số: phần lớn là nhiễu của chỉ số, không phải lỗi dịch số.** Trong số cờ lệch số, 9 trên 13 (Gemma) và 9 trên 12 (Qwen) ở tập có nhãn, và 10 trên 21 và 10 trên 15 ở tập không nhãn, là **cờ giống hệt nhau ở cả hai model**. Nhiều cờ xuất hiện thành cặp ở hai đoạn liền kề (một token như "hai" ở đoạn này của gold nhưng ở đoạn kế của bản dịch) hoặc do số bằng chữ so với chữ số ("trăm" so với "100"). Đây là báo nhầm do ranh giới đoạn lệch (mục 14.7). Cờ riêng của từng model: có nhãn Gemma 4 so với Qwen 3; không nhãn Gemma 11 so với Qwen 5.
6. **Lỗi "chín thành mười hai" của Gemma ở ch.10 không còn như Đợt 1.** Trên ch.10 hiện chỉ có 2 cờ ở Gemma (thiếu "68" và "mười") và 3 cờ ở Qwen (hai lần bỏ "chín", một lần bỏ "hai"). Có thể vì dữ liệu train nay đã có thêm các đoạn có số, nhưng khác nhiều thứ so với Đợt 1 nên chưa gán được nguyên nhân.
7. **Tên riêng và độ giống gold** (khoảng 0,72 và khoảng 0,94–0,96) gần như bằng nhau ở hai model và không phân biệt được.
8. **Chi phí:** Gemma chậm hơn khoảng 56% so với Qwen khi train tiếp (4183 s so với 2688 s).

### 13.4 Chưa kết luận được và việc cần làm để kết luận
> *Cập nhật 22/11/2026: mốc ch.1–50 (`base2`) đã có ở mục 13.5; mốc ch.1–30 trên val mới vẫn chưa có.*

1. **Mốc ch.1–30 trên cùng val** (`--eval-only` hai adapter ch.1–30): mới đo được tác dụng và mức quên của việc train tiếp ch.31–50, bằng `paired_compare.py` (A = sau, B = trước).
2. **Chạy lại ≥ 3 seed (hoặc greedy)** cho hai adapter ch.31–50, rồi `paired_compare.py` giữa Qwen và Gemma. Hiện mỗi model chỉ có một lần chạy nên 3 sự cố cấu trúc chỉ là giai thoại.
3. **Phân tích vi phạm xưng hô theo cặp nhân vật và theo đại từ** bằng `samples.jsonl` (trường `pron_bad`) để biết lỗi tập trung ở đâu; từ đó quyết định cần thêm rule hay thêm dữ liệu cho nhân vật nào.
4. **Nâng chỉ số lệch số lên mức chunk** để loại báo nhầm do ranh giới đoạn lệch (mục 14.7).
5. **Điều kiện cho Gemma 3 12B (mục 17.4) hiện chưa đạt:** (a) chưa đủ ≥ 3 seed và vẫn có 2 sự cố ở Gemma; (b) `para_ok` chưa 100% ở cả hai model (Gemma không nhãn 98,3%, Qwen có nhãn 97,9%); (c) lệch số riêng của từng model khá gần nhau; (d) chưa biết nguyên nhân lỗi lặp (độ chính xác fp16 hay do model) và chưa ghi nền tảng GPU đã dùng.

### 13.5 Qwen3-4B: train tiếp ch.51–90 (val: ch.10, 32, 33, 48, 58, 85)

**Cấu hình lần train (theo bạn mô tả):**
| Mục | Giá trị |
|---|---|
| Xuất phát | adapter ch.1–50 (33.030.144 tham số huấn luyện, 0,81% tổng số) |
| Dữ liệu | 1221 mẫu template v2, cả `labeled` và `unlabeled`: 714 mẫu mới + 507 mẫu replay (`--replay-frac 0.25`) |
| Siêu tham số | 1 epoch, `--lr 1e-4` (warmup, giảm tuyến tính), batch 1 × tích lũy 8 (hiệu dụng 8), **153 bước**, lưu checkpoint mỗi 30 bước |
| Độ dài chuỗi | trung bình 1921 token, tối đa 2891 (đề xuất `max_seq` 3072) |
| Chế độ batch | Unsloth tự dùng padding-free, không gộp packing |
| Phần cứng | 1 GPU Tesla T4 (14,56 GB), không BF16, không FlashAttention |
| Kết quả train | 3448 s (khoảng 57,5 phút), VRAM đỉnh 3,33 GB, `train_loss` 0,7228 |

**Val:** `val.jsonl` gồm ch.10, 32, 33, 48, 58, 85; `val_labeled.jsonl` gồm ch.10, 32, 48, 58, 85. Ch.58 và 85 thuộc khoảng 51–90 nhưng **được giữ lại, không train**. Số chunk: 89 (không nhãn, trong đó 58 chunk chương ≤ 50 và 31 chunk chương > 50) và 80 (có nhãn: 48 và 32).

**Bài học bundle (đã xảy ra):** lần so sánh đầu giữa mốc `base` và `ch51_90` cho kết quả "xưng hô tệ đi" (A−B = +0,152, CI [+0,037; +0,275]) là **artifact**. Hai nhóm dùng bundle khác nhau: băm `val.jsonl` là `c50cc78e` so với `b240d67b`, `val_labeled.jsonl` là `44261d36` so với `7ee05f33`. Prompt (số dòng `<pronouns>`) và cách chấm đều khác nhau, thể hiện ở số đoạn được kiểm (578 so với 681) và số đoạn gold bị báo (khoảng 26–28 so với 8–10). Đã chạy lại mốc ch.1–50 bằng `--eval-only` với bundle hiện tại (`base2`) rồi so lại; quy tắc ở mục 14.8.

**Kết quả so sánh theo cặp** (A = sau train tiếp ch.51–90; B = mốc ch.1–50 trên **cùng bundle**; mỗi bên 3 seed và 1 lần greedy, lấy trung bình theo chunk; số trong ngoặc vuông là CI 95%):

*Tập không nhãn (điều kiện Stage 3):*
| Nhóm chunk | Chunk | Xưng hô ròng (A−B) | Lệch số (A−B) | Hỏng cấu trúc (A−B) | Giống gold (A−B) |
|---|---|---|---|---|---|
| Tất cả | 89 | −0,042 [−0,138; +0,051] | −0,020 [−0,056; +0,014] | +0,006 [−0,008; +0,025] | +0,004 [0,000; +0,007] |
| Chương ≤ 50 | 58 | −0,004 [−0,121; +0,112] | −0,017 [−0,073; +0,034] | +0,013 [0,000; +0,039] | −0,001 [−0,005; +0,003] |
| Chương > 50 | 31 | −0,113 [−0,282; +0,040] | −0,024 [−0,065; 0,000] | −0,008 [−0,024; 0,000] | **+0,012** [+0,006; +0,017] |

*Tập có nhãn:*
| Nhóm chunk | Chunk | Xưng hô ròng (A−B) | Lệch số (A−B) | Hỏng cấu trúc (A−B) | Giống gold (A−B) |
|---|---|---|---|---|---|
| Tất cả | 80 | −0,094 [−0,197; +0,006] | **−0,044** [−0,084; −0,013] | −0,006 [−0,028; +0,009] | **+0,006** [+0,002; +0,011] |
| Chương ≤ 50 | 48 | −0,042 [−0,172; +0,083] | −0,036 [−0,094; +0,005] | −0,010 [−0,047; +0,016] | +0,001 [−0,004; +0,005] |
| Chương > 50 | 32 | **−0,172** [−0,336; −0,008] | **−0,055** [−0,117; −0,016] | 0,000 [0,000; 0,000] | **+0,015** [+0,008; +0,022] |

Giá trị tuyệt đối của vi phạm xưng hô ròng mỗi chunk (A so với B): không nhãn tất cả 0,888 so với 0,930; không nhãn chương > 50 0,702 so với 0,815; có nhãn tất cả 0,647 so với 0,741; có nhãn chương > 50 0,523 so với 0,695.

*Theo từng chương (vi phạm xưng hô ròng mỗi chunk, A−B; số âm là sau train tốt hơn; không có CI vì mỗi chương chỉ vài chunk):*
| Chương | Chunk (không nhãn / có nhãn) | A−B không nhãn | A−B có nhãn |
|---|---|---|---|
| 10 | 14 / 14 | −0,125 | −0,179 |
| 32 | 13 / 14 | +0,038 | +0,179 |
| 33 | 13 / không có | không có nhãn | không có |
| 48 | 18 / 20 | +0,056 | −0,100 |
| 58 (mới) | 21 / 21 | −0,083 | −0,214 |
| 85 (mới) | 10 / 11 | −0,175 | −0,091 |

**Đọc kết quả**
1. **Không có dấu hiệu quên ở chương cũ (≤ 50):** xưng hô, lệch số, độ giống gold đều không đổi ở cả hai tập (mọi CI chứa 0). Điểm cần xem tay duy nhất là cấu trúc ở không nhãn (+0,013, CI [0,000; +0,039]): ch.33 có một cụm 3 từ lặp 6–7 lần ở nhiều lần chạy sau, nhẹ và chưa làm sai số đoạn trong các lần đã xem; cần đọc chunk đó (ch.33 đoạn 151).
2. **Cải thiện nhất quán ở chương mới (58, 85), nhưng nhỏ:** tập có nhãn, xưng hô ròng giảm 0,172 mỗi chunk (CI loại 0; 12 chunk tốt hơn so với 1 chunk xấu hơn), lệch số giảm 0,055 (CI loại 0), độ giống gold +0,015. Tập không nhãn cùng chiều (xưng hô −0,113, chưa phân biệt được vì CI chứa 0; độ giống gold +0,012, CI loại 0). Theo chương không nhãn, ch.58 và 85 tốt lên (−0,083 và −0,175); ch.10 tốt lên, ch.32 và 48 xấu nhẹ (nhiễu).
3. **Tác dụng đo được là tác dụng của việc train,** không lẫn với tác dụng của rule mới trong prompt, vì mốc B là adapter ch.1–50 chạy bằng đúng prompt hiện tại.
4. **Khoảng cách có nhãn và không nhãn vẫn còn:** vi phạm ròng không nhãn cao hơn có nhãn khoảng 1,4 lần (0,888 so với 0,647; hai tập chunk không hoàn toàn trùng nhau). Mức tuyệt đối vẫn khoảng 0,5–0,9 vi phạm mỗi chunk; đây vẫn là điểm yếu chính (mục 16).

**Hạn chế của kết luận**
- **Chương mới chỉ có hai (58 và 85, khoảng 31 chunk),** nên "cải thiện ở chương mới" dựa trên hai chương; chưa biết với các chương khác sau ch.90.
- **Có khoảng 24 khoảng tin cậy trong các bảng trên,** nên một vài kết quả "có ý nghĩa" có thể là ngẫu nhiên. Mẫu hình nhất quán (chương mới tốt lên ở nhiều chỉ số và cả hai tập, chương cũ không đổi) đáng tin hơn từng CI riêng lẻ.
- **CI hơi lạc quan** vì các chunk cùng chương không độc lập.
- **Lệch số và độ giống gold là heuristic** (mục 14.7); chênh lệch độ giống gold nhỏ (≤ 0,015).
- **Chưa có Gemma 3 4B cho ch.51–90.**

**Việc tiếp theo cho nhánh này:** đọc tay ch.33 đoạn 151 và ch.85 đoạn 1 (cụm lặp 6 lần xuất hiện ở mọi lần chạy, kể cả greedy; có thể là báo nhầm của ngưỡng lặp); thêm 1–2 chương val mới trong khoảng > 50; train Gemma 3 4B ch.51–90 với cùng cấu hình và cùng bundle, kèm mốc `--eval-only` cho Gemma.

### 13.6 Gemma 3 4B: train tiếp ch.51–90 (cùng val, cùng bundle với 13.5)

**Phạm vi:** mốc là adapter Gemma ch.1–50 (`base`), sau là adapter ch.51–90 (`ch51_90`); mỗi bên 3 seed và 1 lần greedy, cùng bundle hiện tại (mẫu số chấm 676–681 đoạn, gold bị báo 24 ở mọi lần chạy; `rescore_runs.py` không phải sửa gì và không có cảnh báo prompt khác). Cấu hình train ch.51–90 của Gemma: `<điền>` (thời gian, số bước, tham số).

**So sánh theo cặp (A = sau, B = mốc; CI 95% trong ngoặc vuông):**

*Tập không nhãn:*
| Nhóm chunk | Chunk | Xưng hô ròng (A−B) | Lệch số (A−B) | Hỏng cấu trúc (A−B) | Chữ lạ (A−B) | Giống gold (A−B) |
|---|---|---|---|---|---|---|
| Tất cả | 89 | −0,073 [−0,208; +0,056] | −0,028 [−0,081; +0,022] | −0,020 [−0,051; +0,003] | −0,006 [−0,031; +0,020] | **+0,009** [+0,001; +0,017] |
| Chương ≤ 50 | 58 | −0,060 [−0,228; +0,095] | −0,060 [−0,134; +0,004] | −0,022 [−0,065; +0,009] | −0,009 [−0,047; +0,030] | +0,004 [−0,004; +0,014] |
| Chương > 50 | 31 | −0,097 [−0,315; +0,129] | +0,032 [−0,032; +0,105] | −0,016 [−0,048; 0,000] | 0,000 | **+0,018** [+0,004; +0,032] |

*Tập có nhãn:*
| Nhóm chunk | Chunk | Xưng hô ròng (A−B) | Lệch số (A−B) | Hỏng cấu trúc (A−B) | Chữ lạ (A−B) | Giống gold (A−B) |
|---|---|---|---|---|---|---|
| Tất cả | 80 | −0,106 [−0,269; +0,053] | −0,006 [−0,044; +0,034] | −0,003 [−0,019; +0,009] | −0,003 [−0,022; +0,016] | **+0,007** [+0,002; +0,011] |
| Chương ≤ 50 | 48 | 0,000 [−0,182; +0,193] | −0,042 [−0,089; 0,000] | +0,005 [0,000; +0,016] | 0,000 [−0,031; +0,031] | 0,000 [−0,006; +0,006] |
| Chương > 50 | 32 | −0,266 [−0,586; 0,000] | +0,047 [0,000; +0,125] | −0,016 [−0,047; 0,000] | −0,008 [−0,023; 0,000] | **+0,016** [+0,009; +0,023] |

*Theo từng chương (vi phạm xưng hô ròng mỗi chunk, A−B; số âm là sau train tốt hơn):*
| Chương | Không nhãn | Có nhãn |
|---|---|---|
| 10 | +0,054 | +0,143 |
| 32 | −0,596 | −0,161 |
| 33 | không có nhãn | không có |
| 48 | +0,194 | +0,013 |
| 58 (mới) | −0,048 | −0,452 |
| 85 (mới) | −0,200 | +0,091 |

**Đọc kết quả**
1. **Không có dấu hiệu quên** (mọi CI chương ≤ 50 chứa 0). Xu hướng cải thiện xưng hô ở chương mới cùng chiều với Qwen nhưng **chưa có ý nghĩa thống kê** (CI chứa 0 hoặc sát 0), và biến động giữa các chương lớn (ch.48 xấu đi, ch.32 tốt lên nhiều).
2. **Dấu hiệu nhất quán duy nhất là độ giống gold tăng nhẹ** (+0,007 đến +0,018) và tên riêng nhớ được tốt hơn (khoảng 0,88 lên 0,93–0,94). Cả hai nhỏ, heuristic.
3. **Cấu trúc đỡ hơn nhưng chưa phân biệt được:** ở mốc, ch.32 đoạn 96 (14 đoạn còn 12) và ch.58 đoạn 225 (14 còn 13) bị dừng sớm ở 2 trong 4 lần chạy; sau train không còn ở các lần chạy không nhãn.
4. **Không có chữ Hán trong mọi lần chạy của Gemma** (0 chunk), trái với Qwen ở Đợt 1 (6 trên 28 chunk).

**Sự cố cấu trúc của Gemma** (từ `issues.md`):
| Lần chạy | Chunk | Hiện tượng |
|---|---|---|
| mốc `s2`, `s3` (có nhãn) | ch.58 đoạn 43 | vòng lặp nặng (543 và 548 lần), 14 đoạn còn 6 |
| sau `s1` (không nhãn), `s2` (có nhãn) | ch.10 đoạn 1 | vòng lặp nặng (568 và 548 lần), 14 đoạn còn 6 |
| mốc `s1`, `s2` (không nhãn) | ch.32 đoạn 96; ch.58 đoạn 225 | dừng sớm, thiếu đoạn cuối |
| **cả 4 lần greedy** | không có | `para_ok` 100% |

Vòng lặp nặng chỉ xuất hiện ở sampling (T=0,3), không bao giờ ở greedy, và đổi chunk giữa mốc và sau (ch.58 đoạn 43 ở mốc, ch.10 đoạn 1 ở sau); nên là bẫy theo chunk cộng với ngẫu nhiên.

**Gợi ý so sánh chéo Qwen và Gemma** (không ghép cặp; cùng bundle và cùng 681 đoạn kiểm; cần `paired_compare.py` để có CI): vi phạm xưng hô ròng sau train, không nhãn: Gemma 65–67, Qwen 76–83; có nhãn: Gemma 39–48, Qwen 47–57 (Gemma thấp hơn khoảng 14%, và ở cả 4 lần chạy). Lệch số không nhãn: Gemma 20–26, Qwen 17–19 cờ heuristic (Qwen ít hơn). Tên riêng nhớ và độ giống gold gần như bằng nhau.

### 13.7 Cấu hình dịch mặc định cho Stage 3 (rút ra từ số liệu hai model)
| Cấu hình | Gemma | Qwen |
|---|---|---|
| Greedy (`rep=1,1`) | 0 vòng lặp nặng, `para_ok` 100% (4/4 lần đánh giá) | 0 vòng lặp nặng (2/2 sau train) |
| Sampling T=0,3 (`rep=1,05`) | vòng lặp nặng 4/12 lần đánh giá; `para_ok` < 100% ở 6/12 | vòng lặp nặng 1/6 lần đánh giá sau train |

- **Đề xuất:** dùng **greedy** làm mặc định dịch; kiểm tra mỗi chunk (đủ `[P1]…[Pn]`, không lặp, không chữ Hán, không chuỗi ký tự lặp vượt nguồn); nếu hỏng thì dịch lại bằng cấu hình khác (seed khác hoặc `--ban-cjk` cho Qwen), cuối cùng đánh dấu để người đọc.
- **Về xưng hô, greedy không rõ ràng tệ hơn sampling sau train** (Gemma không nhãn: 66 so với 65–67), nhưng ở mốc cũ greedy tệ hơn (83 so với 65–73). Số lần chạy ít; nên đo thêm trên val lớn hơn trước khi chốt.
- Cảnh báo cỡ mẫu: 4 lần greedy mỗi model và khoảng 80–90 chunk mỗi lần; một sự cố hiếm (khoảng 1 trên 80 chunk) có thể không xuất hiện ở greedy chỉ vì ít mẫu.

### 13.8 So sánh trực tiếp Qwen3-4B và Gemma 3 4B sau ch.51–90 (ghép cặp, cùng bundle)

A = Qwen (3 seed + greedy), B = Gemma (3 seed + greedy); A−B, số trong ngoặc vuông là CI 95%.

*Tập không nhãn (89 chunk; ≤ 50: 58; > 50: 31):*
| Nhóm | Xưng hô ròng | Lệch số | Hỏng cấu trúc | Chữ lạ | Giống gold |
|---|---|---|---|---|---|
| Tất cả | +0,146 [−0,065; +0,360] | −0,067 [−0,163; +0,008] | +0,017 [−0,006; +0,048] | **+0,084** [+0,031; +0,143] | **−0,011** [−0,018; −0,004] |
| Chương ≤ 50 | +0,241 [−0,034; +0,526] | −0,078 [−0,216; +0,026] | +0,009 [−0,013; +0,039] | **+0,086** [+0,013; +0,159] | **−0,010** [−0,019; −0,002] |
| Chương > 50 | −0,032 [−0,331; +0,266] | −0,048 [−0,153; +0,016] | +0,032 [0,000; +0,097] | +0,081 [0,000; +0,194] | −0,012 [−0,025; +0,002] |

*Tập có nhãn (80 chunk; ≤ 50: 48; > 50: 32):*
| Nhóm | Xưng hô ròng | Lệch số | Hỏng cấu trúc | Chữ lạ | Giống gold |
|---|---|---|---|---|---|
| Tất cả | +0,106 [−0,078; +0,300] | −0,028 [−0,119; +0,041] | +0,013 [−0,006; +0,041] | **+0,141** [+0,078; +0,209] | **−0,014** [−0,021; −0,008] |
| Chương ≤ 50 | +0,078 [−0,161; +0,333] | −0,047 [−0,182; +0,052] | 0,000 [−0,016; +0,016] | **+0,167** [+0,078; +0,266] | **−0,013** [−0,023; −0,004] |
| Chương > 50 | +0,148 [−0,125; +0,461] | 0,000 [−0,086; +0,078] | +0,031 [0,000; +0,094] | **+0,102** [+0,016; +0,203] | **−0,016** [−0,026; −0,007] |

**Đọc kết quả**
1. **Xưng hô, lệch số, hỏng cấu trúc: chưa phân biệt được** giữa hai model ở mọi nhóm (CI chứa 0), dù điểm ước lượng xưng hô nghiêng nhẹ về Gemma (thấp hơn khoảng 15%).
2. **Gemma tốt hơn rõ về "chữ lạ"** (chữ Hán và chuỗi ký tự lặp): 0,028 so với 0,112 (không nhãn) và 0,169 (có nhãn) chunk bị báo. Phần lớn chênh lệch có khả năng là chữ Hán của Qwen (Gemma không có chữ Hán ở lần chạy nào). **Lưu ý:** giá trị Gemma 0,028 giống hệt lần so sánh trước, nên rất có thể bản `paired_compare.py` đã dùng là bản chỉ so với gold; bản mới (so với nguồn) sẽ loại các trường hợp sao chép trung thực, và nên đếm riêng chữ Hán (mục 14.9, và đoạn mã trong `STAGE3_FIX_LIST.md` mục 7).
3. **Gemma cao hơn Qwen về độ giống gold, nhỏ nhưng nhất quán ở cả sáu chương** (−0,0006 đến −0,020; số chunk Gemma tốt hơn so với Qwen tốt hơn là 60 so với 29, và 55 so với 25).
4. **Chi phí:** Gemma train chậm hơn Qwen khoảng 1,4 đến 1,6 lần; tốc độ suy luận chưa đo.
5. **Kết luận:** hai model gần như ngang nhau về lỗi chính (xưng hô) và Gemma nhỉnh hơn về chữ lạ và độ giống gold. Hai ứng viên cho Stage 3 (`STAGE3_FIX_LIST.md` mục 7): Gemma mặc định (ít chữ lạ, độ giống gold cao hơn) hoặc Qwen mặc định kèm `--ban-cjk` (suy luận nhanh hơn khoảng 1,65 đến 2 lần, mục 13.9); chốt sau khi đo Qwen với `--ban-cjk` trên toàn val.

### 13.9 Tốc độ suy luận khi đánh giá (T4)
`--eval-only` trên toàn bộ val (169 chunk gồm hai tập) mất hơn 1 giờ, tức khoảng 21 giây mỗi chunk. Đo 8 chunk, greedy `rep=1,1`:
| Batch | Giây mỗi chunk | Token/s | Bước sinh/s | Hiệu suất lô |
|---|---|---|---|---|
| 1 | 29,06 | 16,0 | khoảng 16 | 1,0 |
| 2 | 20,67 | 22,5 | 11,94 | 0,94 |
| 4 | 18,73 | 25,0 | 7,51 | 0,83 |
| 8 | 17,27 | 27,1 | 4,62 | 0,73 |

*Qwen3-4B (cùng 8 chunk):*
| Batch | Giây mỗi chunk | Token/s | Bước sinh/s | Hiệu suất lô |
|---|---|---|---|---|
| 1 | 17,60 | 26,4 | 26,47 | 1,0 |
| 8 | 8,48 | 54,6 | 9,33 | 0,73 |

- **Qwen nhanh hơn Gemma khoảng 1,65 lần (batch 1) và 2,0 lần (batch 8);** dịch theo lô nhanh hơn 2,07 lần ở Qwen và 1,68 lần ở Gemma. Mô hình thời gian mỗi bước: Gemma khoảng 41 ms + 22 ms × batch (4 điểm đo), Qwen khoảng 28 ms + 10 ms × batch (chỉ 2 điểm).
- Thời gian mỗi bước sinh của Gemma ≈ 41 ms + 22 ms × batch, nên dịch theo lô nhanh hơn tối đa khoảng 2,8 lần (thực tế khoảng 1,7 lần ở batch 8). Nguyên nhân chính là chi phí theo từng chuỗi, không phải GPU rảnh như dự đoán ban đầu.
- Chất lượng không đổi rõ rệt giữa các batch trên 8 chunk (vi phạm xưng hô 8 đến 9, độ giống gold 0,733 đến 0,736), nhưng bản dịch không giống hệt nhau; **không trộn batch khác nhau trong một phép so sánh ghép cặp.**
- Ước lượng toàn val (169 chunk): Gemma khoảng 83 phút (batch 1) và 42 phút (batch 8); Qwen khoảng 50 phút và 24 phút. Tùy chọn mới: `--batch-size`, `--batch-sort`; log và `results.json` có `timing` (xem `STAGE3_FIX_LIST.md` mục L).
- Giảm thời gian ngay: quét seed chỉ trên `unlabeled`, dùng greedy và 1 đến 2 seed.

## 14. Độ nhiễu của phép đo và độ tin cậy của chỉ số xưng hô

### 14.1 Vì sao số đo nhiễu
1. **Val nhỏ:** 14 chunk của một chương. Ở Đợt 1, riêng Qwen cùng cấu hình dao động từ 4 đến 10 lỗi xưng hô, nên chênh lệch dưới khoảng 3 điểm phần trăm giữa các lần chạy là nhiễu.
2. **Sampling ngẫu nhiên:** mỗi lần chạy ra số hơi khác. Khi quyết định chọn model, dùng greedy (không phụ thuộc seed) cộng vài seed để kiểm tra độ bền.
3. **Gộp đoạn khi so sánh:** mọi model dịch cùng các chunk, chunk khó thì model nào cũng sai. So từng chunk (ghép cặp) loại bỏ phần này.
4. **Chỉ số heuristic:** có báo nhầm (mục 14.4).

### 14.2 Bẫy chương 25 (quan trọng)
Hai adapter ch.1–30 **đã học ch.25**, nên ch.25 **không dùng làm val** cho chúng (số đo sẽ đẹp giả). Chương 10 vẫn sạch (chỉ nằm ở val). Chương 31–50 chưa từng được train nên dùng làm val sạch cho adapter hiện tại.
Muốn dùng ch.25 làm val thì phải train lại từ đầu mà bỏ ch.25 (xuất `--val` có ch.25).

### 14.3 Chấm xưng hô trên val không nhãn hoạt động thế nào
- Model chỉ thấy prompt không nhãn (`val.jsonl`). Việc chấm lại tra **nhãn vàng** (người nói, người nghe, trạng thái) theo cặp (chương, đoạn) trong `val_labeled.jsonl`, rồi so với rule của đúng cặp đó.
- Hệ quả: **chương nào không có trong `val_labeled.jsonl` thì không chấm được xưng hô** (0 đoạn được kiểm), dù vẫn đo được cấu trúc, lặp, lệch số, độ giống gold.
- Đoạn không có dòng rule cũng bị bỏ qua.

### 14.4 Độ tin cậy của phép chấm (đo trên val chương 10, bundle v2)
| Kiểm tra | Kết quả |
|---|---|
| Đoạn val / được kiểm xưng hô | 188 / 124 (122 thoại + một số suy nghĩ có rule; 59 đoạn dẫn truyện và 2 hiệu ứng không được kiểm) |
| Bản **gold** bị báo vi phạm (dương tính giả) | 3/124 (2,4%), đều có "tôi" hoặc "chúng tôi" |
| Lỗi thay ngẫu nhiên một đại từ được phát hiện, **có nhãn vàng** | 57/75 = 76% |
| Cùng phép thử, **không nhãn** (hợp rule cả cảnh) | 19/75 = 25% |
| Chỉ số "tập đại từ giống gold" (không nhãn, không rule) | bắt 29/30 (Qwen) và 25/26 (Gemma) đoạn bị rule báo, nhưng **báo nhầm 43% / 36%** đoạn không vi phạm (độ chính xác khoảng 29%) |

Kết luận: **cần nhãn vàng** để đo xưng hô; chỉ số không nhãn chỉ nên dùng để tìm đoạn đáng đọc tay, không làm số đo chính. Trong 75 lần thay, 9 lần thay bằng đại từ vẫn thuộc rule của cặp đó nên không thể bị bắt.
Phép thử chỉ thay một đại từ ngẫu nhiên, **chưa đại diện cho mọi kiểu sai xưng hô**.
Vì gold có sẵn khoảng 2,4% bị báo, tỉ lệ vi phạm 4–8% của model có sẵn một mức nền; dùng **vi phạm ròng** (loại các đoạn gold cũng bị báo, lưu trong `samples.jsonl` ở trường `gold_pron_bad`) khi so sánh.

### 14.5 Một số đoạn gold bị báo là dấu hiệu cần xem lại rule hoặc nhãn
Ba đoạn trên (ch.10) đều dính "tôi"/"chúng tôi". Nên xem lại rule của các cặp đó (Saori, Sensei) trước khi mở rộng val.

### 14.6 So sánh theo cặp (`paired_compare.py`)
Ví dụ trên 14 chunk của Đợt 1 (tập `unlabeled`, A = Qwen, B = Gemma, một lượt chạy mỗi model):
| Chỉ số | A−B | CI 95% | Kết luận |
|---|---|---|---|
| Vi phạm xưng hô / chunk | +0,07 | [−0,50, +0,64] | chưa phân biệt được |
| Đoạn lệch số / chunk | −0,50 | [−0,86, −0,21] | Qwen tốt hơn |

Khoảng tin cậy hơi **lạc quan**, vì các chunk cùng chương không độc lập. Thêm **chương** val có giá trị hơn thêm chunk hay seed.

### 14.7 Chỉ số "đoạn lệch số": báo nhầm do ranh giới đoạn lệch
Trên kết quả ch.31–50, từ khoảng một nửa đến ba phần tư cờ lệch số (48–75% tùy model và tập val) **giống hệt nhau ở hai model**, và nhiều cờ đi theo cặp ở hai đoạn liền kề (cùng một token xuất hiện ở đoạn khác nhau giữa gold và bản dịch). Nguyên nhân thường là ranh giới đoạn trong bản dịch khác gold hoặc số bằng chữ so với chữ số ("trăm" và "100"), chứ không phải sai số.
Cách khắc phục đề xuất: so tập số ở **mức chunk** thay vì từng đoạn (và chuẩn hóa chữ số sang chữ), rồi chỉ dùng cờ riêng của từng model để so sánh. Chưa làm; mình có thể thêm vào `quality_checks.py` nếu bạn muốn.

### 14.8 Quy tắc: chỉ so sánh các lần chạy dùng cùng bundle val

**Sự cố đã xảy ra (22/11/2026):** các lần chạy mốc và các lần sau train dùng `val.jsonl` và `val_labeled.jsonl` khác nhau vì giữa hai lần bạn đã thêm rule và nhãn (chủ yếu cho chương mới). Kết quả so sánh đầu cho thấy một "suy giảm" xưng hô không có thật (mục 13.5).

**Dấu hiệu nhận ra:** với cùng một tập val mà số đoạn được kiểm xưng hô (`pronoun_checked`) khác nhau, hoặc số đoạn gold bị báo (vi phạm gộp trừ vi phạm ròng) khác nhau rõ; hoặc băm `val.jsonl` / `val_labeled.jsonl` trong `results.json` khác nhau. Kiểm tra nhanh:
```python
import json, glob
for p in sorted(glob.glob("/kaggle/working/runs/*/results.json")):
    b = json.load(open(p)).get("bundle_sha256") or {}
    print(p.split("/")[-2].ljust(28), {k: (v or "")[:8] for k, v in b.items() if k in ("val.jsonl", "val_labeled.jsonl", "train.jsonl")})
```

**Quy tắc:** chỉ so sánh các lần chạy có **cùng băm `val.jsonl` và `val_labeled.jsonl`**. Mỗi khi thêm rule, đổi nhãn, thêm chương val hay export lại val, coi mọi lần chạy cũ là chưa so sánh được cho tới khi xử lý.

**Cách xử lý theo nguyên nhân:**
| Nguyên nhân | Cách xử lý |
|---|---|
| `val.jsonl` đổi (prompt khác, vd thêm rule vào `<pronouns>`) | Chạy lại các lần mốc bằng `--eval-only` với bundle hiện tại, dùng tag mới (vd `_base2_*`), cùng cấu hình dịch và cùng số seed với nhóm so sánh |
| Chỉ `val_labeled.jsonl` đổi (prompt giữ nguyên, chỉ nhãn hoặc rule chấm đổi) | `rescore_runs.py --data-dir <bundle hiện tại> <các thư mục chạy>` chấm lại từ `samples.jsonl`, không cần dịch lại |

**Công cụ bảo vệ:**
- `paired_compare.py` đọc băm trong `results.json` và **dừng kèm cảnh báo** khi hai nhóm khác bundle (`--allow-different-bundle` để bỏ qua, không khuyến nghị).
- `rescore_runs.py` in cảnh báo nếu lần chạy được dịch bằng `val.jsonl` khác bundle hiện tại (chấm lại không sửa được prompt đã dùng), giữ bản sao `.bak` và ghi `rescored_with` vào `results.json`.
- Dọn các lần chạy cũ khỏi thư mục `runs/` (chuyển sang `runs_old/`) để `compare.md` không lẫn kết quả không so được.

### 14.9 Chữ lạ và chuỗi ký tự lặp: so với câu nguồn
- **Chỉ số mới:** `chunk lẫn chữ Hán` và `chunk chuỗi ký tự lặp` (chuỗi từ 5 chữ cái giống nhau liên tiếp trở lên, vd `yyyyy`). Trên kết quả Đợt 1 của Qwen, 6 trong 28 chunk có chữ Hán, có khi cả câu (`Cô咬住嘴唇，想着某个人`, `lời诅咒`, `绑架`); Gemma không có.
- **Nguyên nhân `khẩn cấpyyyyy` (ch.33 đoạn 151):** câu nguồn là `emergencyyyy`, Qwen sao chép và kéo dài thêm; Gemma dịch sạch ("khẩn cấp lắm"). Đây là sao chép nguồn, không phải lỗi sinh ngẫu nhiên, nên cùng một lỗi ở greedy và ở mọi seed.
- **Hệ quả cho chỉ số:** nhiều chunk bị báo "chuỗi ký tự lặp" ổn định ở mọi lần chạy (vd ch.85 đoạn 28 ở 16/16 lần chạy Gemma; ch.48 đoạn 139, 127, 141; ch.33 đoạn 57) có thể chỉ là sao chép trung thực chữ kéo dài trong nguồn mà gold đã rút gọn. Chỉ số được cập nhật để so với **cả gold và nguồn** (trường `source` trong `samples.jsonl`): chỉ báo khi bản dịch kéo dài hơn cả hai. Cần chạy lại `compare_results.py` để có số đúng (không cần dịch lại).
- **Cách xử lý chữ Hán cho Qwen:** tùy chọn `--ban-cjk` (cấm token chữ Hán khi sinh, dùng `suppress_tokens`); đã có test offline, **chưa chạy trên GPU**; kiểm tra Qwen trên các lần chạy mới nhất để sau.
- **Lỗi khác đọc tay (Qwen):** ch.85 đoạn 1 có lẫn chữ Hán trong câu và đảo xưng hô (suy sai người nói) ở hầu hết các lần chạy; lỗi suy sai người nói là đặc trưng của điều kiện không nhãn (mục 16).

## 15. Thiết kế tập val mới: 5 chương val, 4 chương val_labeled

Phần này ghi lại ý định của bạn (khoảng 5 chương val, 4 chương val_labeled) kèm đề xuất cụ thể để bạn xác nhận.

### 15.1 Cấu hình đề xuất
| Tập | Số chương | Gồm | Dùng để đo |
|---|---|---|---|
| `val.jsonl` (prompt không nhãn) | 5 | ch.10 và 4 chương từ 31–50 | cấu trúc `[P#]`, lặp, lệch số, độ giống gold, và xưng hô ở các chương có nhãn |
| `val_labeled.jsonl` (nhãn vàng) | 4 | ch.10 (đã có nhãn) và 3 chương mới có nhãn | chấm xưng hô theo nhãn vàng |

Chương thứ năm (không nhãn) chỉ đo được các chỉ số không cần nhãn. `val_labeled` phải **nằm trong** tập chương của `val`.

### 15.2 Cỡ ước lượng (theo ch.10, thay đổi theo độ dài chương)
- Khoảng 14 chunk mỗi chương, nên khoảng 70 chunk cho 5 chương (gấp 5 lần hiện tại).
- Xưng hô: khoảng 124 đoạn được kiểm mỗi chương, nên khoảng 500 đoạn trên 4 chương. Sai số chuẩn giảm khoảng một nửa so với một chương (ước lượng thô).

### 15.3 Tiêu chí chọn chương
- Chưa từng train (31–50), nhiều thoại, có nhân vật mới chưa có rule (mục 16), có số liệu (kiểu "nine", "twelve", "68"), và trải đều các mạch truyện.
- Một chương không nhãn nên chọn chương có ít nhân vật mới, để phần chỉ đo cấu trúc không bị lẫn.

### 15.4 Quy tắc bắt buộc
1. **Cố định val** từ nay; không đổi sau này, nếu không các số đo của các lần train không so sánh được.
2. **Loại vĩnh viễn khỏi train:** export với `--val` gồm các chương đó để `train.jsonl` tự bỏ chúng.
3. **Chương trong `val_labeled`** phải được **confirmed nhãn** trong SQL Server (Stage 1.5) và có **dòng rule** cho các cặp xuất hiện trong chương (tùy cách Stage 1 của bạn tạo `PronounRules`).
4. **Chương không nhãn** vẫn export được kiểu `unlabeled` mà không cần confirmed (nhờ bản sửa `usable()`).
5. Kiểm tra sau export: hash trong `manifest.json`, rò rỉ train/val = 0, `val_labeled` ⊂ `val`.
6. Giữ ch.10 làm chương chung giữa mọi lần đo, để có điểm nối với Đợt 1.

### 15.5 Danh sách việc
- [x] Chọn chương val (thực tế: ch.10, 32, 33, 48) và xác nhận có bản dịch gold.
- [x] Gán nhãn và confirm các chương val_labeled (thực tế: ch.10, 32, 48), thêm rule còn thiếu.
- [x] Export bundle mới có val như trên (kiểm tra thêm hash, rò rỉ train/val = 0 và `val_labeled` ⊂ `val` nếu chưa làm).
- [ ] `--eval-only` cho adapter ch.1–30 trên val mới (mốc để so sánh), dùng greedy hoặc ≥ 3 seed.
- [ ] `paired_compare.py` giữa hai model và trước/sau train tiếp.

### 15.6 Cấu hình thực tế đang dùng
Val hiện tại gồm **6 chương (10, 32, 33, 48, 58, 85)** và val_labeled **5 chương (10, 32, 48, 58, 85)** (đề xuất ban đầu ở 15.1 là 5 và 4). Ch.58 và 85 thuộc 51–90 nhưng được giữ lại, không train. Số chunk: 89 không nhãn (58 chương ≤ 50 và 31 chương > 50) và 80 có nhãn (48 và 32). Ch.33 không có nhãn vàng nên chỉ đo cấu trúc, lặp, lệch số, độ giống gold.
Chương mới (> 50) mới chỉ có hai chương, nên các kết luận về chương mới còn mỏng; nếu có thể, thêm 1–2 chương val > 50. **Mỗi lần đổi val, rule hoặc nhãn phải chạy lại mốc (mục 14.8).**

## 16. Rule xưng hô và nhãn vàng

### 16.1 Hiện trạng (từ bundle v2)
- **112 dòng rule** khác nhau (người nói, người nghe, mode, state); **20 nhân vật** có rule. Nhiều nhất: Sensei 19, Narrator 15, Aru 12, Saori 11, Misaki 8, Hiyori 7, Wakamo 7, Mutsuki 7. Có 30 nhân vật trong danh sách `characters` của prompt.
- Val chương 10 có **32 cặp** (người nói, người nghe) khác nhau, tập trung quanh Sensei (Sensei–Wakamo 16 đoạn, Sensei–Group 13, Wakamo–Sensei 12, Aru–Sensei 11).

### 16.2 Nhân vật mới ở ch.11–30 chưa có rule (heuristic)
Tên viết hoa xuất hiện từ 8 lần trở lên trong nguồn ch.11–30 mà không có trong danh sách nhân vật, rule hay glossary hiện có: Shiroko (89 lần), Hifumi (88), Hanako (84), Koharu (49), Serika (40), Peroro (26). Danh sách này lẫn cả từ thường ("Yeah", "Well", "Ugh"), nên cần bạn rà lại.

### 16.3 Hệ quả
- Prompt train unlabeled ch.11–30 **thiếu rule** cho các nhân vật này, nên model phải tự đoán xưng hô.
- Chỉ số xưng hô **không kiểm được** họ: đoạn không có dòng rule bị bỏ qua.

### 16.4 Ưu tiên
1. Nhãn vàng và rule cho các **chương val** (quyết định bạn có đo được hay không).
2. Rule cho các nhân vật mới chính (xưng hô với Sensei và với nhau).
3. **Không cần** gán nhãn toàn bộ ch.11–50: đường train không nhãn không dùng nhãn đoạn.

### 16.5 Khối lượng ước lượng
Ch.10 có 122 đoạn thoại và vài đoạn suy nghĩ cần nhãn; với 3 chương mới khoảng 400 đoạn (theo ch.10, thay đổi theo chương). Có thể dùng nhãn nháp bằng AI rồi duyệt tay; nhãn nháp vẫn cần kiểm lại vì dễ nhầm người nói ở các câu thoại không có dấu hiệu rõ.

## 17. Train tiếp ch.31–50 và việc tiếp theo

### 17.1 Hai cách
| | Train tiếp từ adapter | Train lại từ đầu trên ch.1–50 |
|---|---|---|
| Thời gian | ngắn hơn khoảng 3 lần (chỉ 20 chương mới cộng một phần mẫu cũ) | khoảng 1,3 lần lần train ch.1–30 (dữ liệu tăng khoảng 28%) |
| Rủi ro | **quên** dữ liệu cũ; optimizer và lịch lr bắt đầu lại | không |
| Phù hợp | thử nghiệm giữa chừng | bản chính thức, hoặc mốc "train lại sau 10 chương" trong sơ đồ |

### 17.2 Cách giảm rủi ro quên khi train tiếp
- Trộn replay 20–30% mẫu cũ (`--replay-frac 0.25`), lr thấp hơn (khoảng 5e-5 đến 1e-4), 1 epoch.
- **Đo quên** bằng cùng val cố định trước và sau train tiếp, qua `paired_compare.py` (A = sau, B = trước).
- Nếu lỗi tăng rõ (chunk hỏng cấu trúc, lệch số, vi phạm ròng) thì bỏ bản train tiếp và train lại từ đầu.
- **Bắt buộc train lại từ đầu** khi đổi template, model, `--rank` hay siêu tham số, hoặc khi kết quả val tụt.

### 17.3 Lệnh mẫu (Kaggle)
```bash
# Đánh giá adapter hiện có (ch.1–30) trên val mới, 3 seed; lặp lại với _s2, _s3
!python compare_models.py --model qwen3-4b --data-dir {DATA} --out-dir /kaggle/working/runs \
    --eval-only --adapter-dir /kaggle/working/adapter-qwen3-4b --eval-sets unlabeled,labeled --tag _s1 --sample-seed 1

# So sánh theo cặp
!python paired_compare.py runs/qwen3-4b_s1,runs/qwen3-4b_s2,runs/qwen3-4b_s3 \
    runs/gemma-3-4b_s1,runs/gemma-3-4b_s2,runs/gemma-3-4b_s3 --set unlabeled

# Train tiếp ch.31–50 (chạy thử --max-steps 8 --eval-n 2 trước)
!python compare_models.py --model qwen3-4b --data-dir {DATA} --out-dir /kaggle/working/runs \
    --styles labeled,unlabeled --train-chapters 31-50 --replay-frac 0.25 \
    --init-adapter /kaggle/working/adapter-qwen3-4b --lr 1e-4 --epochs 1 --tag _ch31_50
```
- `--rank` không có tác dụng khi dùng `--init-adapter` (lấy từ adapter).
- Adapter trong dataset hiện tại tên `adapter/` là của Gemma; nên đổi tên theo model (ví dụ `adapter-gemma-3-4b`, `adapter-qwen3-4b`) để khỏi nhầm.
- Các adapter cũ train trên v1 không dùng được với bundle v2.

### 17.4 Điều kiện bắt đầu Gemma 3 12B (chỉ khi Gemma 3 4B ổn định)
(a) 0 chunk hỏng cấu trúc trên ≥ 3 seed ở cấu hình dịch thật; (b) `para_ok` 100%; (c) số đoạn lệch số tiệm cận Qwen; (d) đã xác định nguyên nhân lỗi lặp (fp16 trên T4 hay do model).
Khi đó chạy `--max-steps 8` trước để ước lượng thời gian và đối chiếu hạn mức GPU Kaggle.

> *Cập nhật 25/11/2026:* nếu dịch bằng greedy, (a) và (b) đã đạt trong số liệu hiện có (Gemma 0 vòng lặp nặng, `para_ok` 100% ở 4/4 lần greedy), nhưng mẫu nhỏ; (c) Gemma vẫn có nhiều cờ lệch số hơn Qwen (20–26 so với 17–19, heuristic); (d) chưa biết nguyên nhân gốc của vòng lặp ở sampling. Lỗi chính còn lại (xưng hô khi không nhãn) chưa có bằng chứng là do kích thước model, nên chưa có lý do mạnh để chạy 12B. **Quyết định (26/11/2026): chưa train 12B; có thể làm sau khi hoàn thành toàn bộ dự án.**

### 17.5 Danh sách việc tiếp theo
- [x] Dữ liệu unlabeled ch.11–30 và sửa `usable()` ở Stage 1
- [x] Bổ sung ch.5, export bundle v2
- [x] Kiểm tra adapter với bundle v2 (sửa lỗi token cuối lượt)
- [x] Train lại ch.1–30 (theo bạn; xác nhận cả hai model và cấu hình ở mục 12.3 và 13)
- [x] Chọn val, gán nhãn val_labeled, export bundle val mới (hiện: val 10, 32, 33, 48, 58, 85; val_labeled 10, 32, 48, 58, 85)
- [x] Train tiếp ch.31–50 cho cả hai model, đánh giá một lần (mục 13.2)
- [x] Qwen3-4B: train tiếp ch.51–90, chạy lại mốc ch.1–50 (`base2`) bằng bundle hiện tại, so sánh theo cặp (mục 13.5)
- [x] Gemma 3 4B: train tiếp ch.51–90, so sánh với mốc ch.1–50 cùng bundle (mục 13.6)
- [x] Xác định nguyên nhân `khẩn cấpyyyyy` (nguồn `emergencyyyy`, mục 14.9)
- [ ] Điền các ô `<điền>` ở mục 13.1 và 13.2 (nền tảng, tham số train tiếp ch.31–50, mốc ch.1–30)
- [ ] Chạy lại `compare_results.py` với bản `quality_checks.py` mới (so với nguồn) để có số chữ lạ đúng; đọc tay vài chunk còn bị báo
- [ ] Qwen: chạy lại để đếm chữ Hán trên các lần chạy mới nhất; thử `--ban-cjk` (mục 14.9)
- [ ] Thêm 1–2 chương val > 50 để tăng độ tin cậy cho nhận định về chương mới (mục 13.5)
- [x] So sánh trực tiếp Qwen và Gemma sau ch.51–90 bằng `paired_compare.py` (mục 13.8)
- [ ] Chạy lại `paired_compare.py` bản mới (so với nguồn) và đếm riêng chữ Hán cho Qwen để tách chữ Hán khỏi sao chép chữ kéo dài
- [ ] Stage 3: dịch bằng greedy, kiểm tra mỗi chunk (đủ `[P#]`, không lặp, không chữ Hán, không chuỗi ký tự lặp vượt nguồn), dịch lại hoặc đánh dấu khi hỏng (mục 13.7 và `STAGE3_FIX_LIST.md`); xử lý lỗi xưng hô ở Stage 3 (suy ra người nói và người nghe trước khi dịch, mục 16)
- [ ] Điền cấu hình train của Gemma ch.51–90 (mục 13.6)
- [ ] Phân tích vi phạm xưng hô theo cặp nhân vật từ `samples.jsonl`; bổ sung rule hoặc dữ liệu cho nhân vật yếu (mục 16)
- [ ] Nâng chỉ số lệch số lên mức chunk (mục 14.7)
- [ ] Đẩy adapter lên Hugging Face (riêng tư) và ghi vào `dbo.ModelVersions` (mục 17.6–17.7); Qwen ch.51–90 là ứng viên `IsActive`, quyết định thuộc về bạn
- [ ] Xác nhận vì sao ch.1–9 giảm từ 1125 xuống 1032 mẫu (mục 11.4)
- [ ] Đọc tay khoảng 20 đoạn căn chỉnh đáng nghi ở ch.11–30 (mục 11.3)
- [ ] Chuẩn bị unlabeled ch.91 trở đi (nếu còn); quyết định train lại từ đầu trên ch.1–90 hay tiếp tục (mục 17.1–17.2)
- [ ] Gemma 3 12B (hoãn đến sau khi hoàn thành toàn bộ dự án; chỉ khi đủ điều kiện 17.4)
- [ ] *(Để sau)* Kiểm tra Stage 3 và Stage 4, gồm bước tự kiểm tra mỗi chunk dịch (đủ `[P1]…[Pn]`, không lặp) và dịch lại khi hỏng

### 17.6 Lưu theo bước, tiếp tục và chuyển nền tảng (Kaggle, Colab, Lightning AI)

**Khi nào cần:** hạn mức Kaggle hết, hoặc phiên Colab / Studio của Lightning bị ngắt giữa lần train. Script chỉ lưu adapter ở cuối nếu không bật `--save-steps`.

**Tùy chọn trong `compare_models.py`:**
| Tùy chọn | Tác dụng |
|---|---|
| `--save-steps N` | Lưu checkpoint đầy đủ (adapter và optimizer) mỗi N bước tối ưu; `--save-total-limit` (mặc định 2) giới hạn số bản trên đĩa |
| `--resume auto` | Tiếp tục từ checkpoint mới nhất trong `<out>/<run>/ckpt` |
| `--resume hub` | Kéo checkpoint mới nhất từ repo Hugging Face rồi tiếp tục (cần `--push-to-hub`) |
| `--resume <đường dẫn checkpoint-N>` | Tiếp tục từ một checkpoint cụ thể |
| `--push-to-hub <tài-khoản>/<repo>` | Đẩy checkpoint mỗi lần lưu (chỉ giữ bản mới nhất trên repo), adapter cuối (ngay sau khi train xong, trước đánh giá) và `results.json`; lỗi mạng chỉ cảnh báo |
| `--hub-subdir` | Thư mục con trên repo (mặc định là tên lần chạy) |

**Chốt an toàn:** khi tiếp tục, script so dấu vân tay của **dữ liệu train** và các tham số quan trọng (`--model`, `--styles`, `--train-chapters`, `--replay-frac`, `--seed`, `--epochs`, `--max-steps`, `--lr`, `--rank`, `--batch`, `--grad-accum`, `--max-seq`, `--packing`, `--init-adapter`) với lần đầu. **Khác thì từ chối và nêu rõ khác ở đâu.** Phải dùng cùng bundle và cùng tham số khi tiếp tục.

**Ví dụ:**
```python
import os
os.environ["HF_TOKEN_WRITE"] = <lấy từ secrets>      # token có quyền ghi chỉ cho repo này; đừng dán thẳng vào cell
!python compare_models.py --model qwen3-4b --data-dir {DATA} --out-dir runs --styles labeled,unlabeled \
    --train-chapters 31-50 --replay-frac 0.25 --init-adapter {ADAPTER} --lr 1e-4 --epochs 1 --tag _ch31_50 \
    --save-steps 30 --push-to-hub <tài-khoản>/novel-adapters
# phiên bị ngắt: chạy lại đúng lệnh trên và thêm  --resume hub  (hoặc --resume auto nếu đĩa còn checkpoint)
```

**Tải adapter về nền tảng mới:**
```python
from huggingface_hub import snapshot_download
snapshot_download("<tài-khoản>/novel-adapters", allow_patterns="qwen3-4b_ch31_50/adapter/*", local_dir="/content/adapters")
ADAPTER = "/content/adapters/qwen3-4b_ch31_50/adapter"       # thư mục chứa adapter_config.json
```

**Lưu ý khi chuyển nền tảng:**
- **Chỉ đẩy adapter và checkpoint, giữ repo riêng tư.** `drive_bundle` chứa văn bản truyện và bản dịch; nếu đưa lên Hugging Face thì chỉ dùng repo dataset riêng tư, hoặc dùng Google Drive.
- **Phần cứng khác có thể đổi số đo.** GPU hỗ trợ bf16 (A10G, L4 trở lên) làm `dtype=None` chọn bf16 thay cho fp16 của T4. Khi đó đánh giá lại adapter cũ **trên chính nền tảng mới** làm mốc, rồi so cùng phần cứng.
- **Kiểm tra sau khi tải:** so SHA256 của `adapter_model.safetensors`, cài đúng phiên bản thư viện (trường `libs` trong `results.json`), chạy `--eval-only --eval-n 2 --greedy` rồi so với kết quả cùng chunk trên nền tảng cũ.
- **Hạn mức free của Colab và Lightning thay đổi và các nguồn không thống nhất;** kiểm tra trên dashboard của bạn. Kaggle tính hạn mức theo tuần nên có thể chờ reset thay vì chuyển.
- **Chưa kiểm tra thật:** lưu theo bước, tiếp tục và đẩy lên Hugging Face đã có test offline (API giả) nhưng chưa chạy với GPU và mạng thật.

### 17.7 Ghi phiên bản adapter vào `dbo.ModelVersions`

**Bảng này lưu gì:** chỉ **siêu dữ liệu và đường dẫn**, không lưu trọng số: `BaseModel`, `AdapterPath`, `TemplateVersion` (phải khớp `prompt_template.py` của bundle), `Hyperparams` (JSON), `EvalResult` (JSON), `IsActive`. Bảng `TranslationJobs` có cột `ModelVersionId` nên mỗi lượt dịch ghi được adapter nào đã dịch chương đó, hữu ích khi Stage 4 sửa lỗi rồi train lại. Theo `DATABASE_SCHEMA_GUIDE.md` chưa thấy script nào ghi vào bảng này, nên có thể hiện đang nhập tay (suy ra từ tài liệu, chưa kiểm tra mã nguồn).

**Cách dùng:** trọng số ở Hugging Face (hoặc Drive), `AdapterPath` trỏ tới đó, ví dụ `hf://<tài-khoản>/novel-adapters/qwen3-4b_ch31_50/adapter`.
```bash
# 1) Kiểm tra cột thật của bảng (script chỉ chèn 6 cột trong tài liệu schema)
EXEC sp_help 'dbo.ModelVersions'

# 2) Dry-run: chỉ in câu lệnh, không ghi gì
python register_model_version.py --run-dir runs/qwen3-4b_ch31_50 \
    --adapter-path hf://<tài-khoản>/novel-adapters/qwen3-4b_ch31_50/adapter \
    --adapter-dir runs/qwen3-4b_ch31_50/adapter --expect-template v2

# 3) Ghi thật (cần biến môi trường CT_DB_CONN, không đặt trong mã hoặc notebook)
python register_model_version.py ... --execute

# 4) Đặt làm phiên bản mặc định để dịch (chỉ sau khi đánh giá đạt); các bản khác về IsActive = 0
python register_model_version.py ... --execute --activate --yes
```
**Ghi gì vào bảng:** `Hyperparams` gồm rank, lr, epoch, `train_chapters`, `replay_frac`, packing, số bước, số mẫu, hash bundle, phiên bản thư viện, SHA256 adapter (nếu truyền `--adapter-dir`); `EvalResult` gồm kết quả đánh giá từng tập val, cấu hình sampling và các chỉ số chất lượng (kể cả vi phạm ròng).

**Nên ghi:** mỗi adapter bạn đẩy lên Hugging Face (ch.1–30 và ch.31–50 cho cả hai model), với `IsActive = 0` cho tới khi có kết quả đánh giá đủ tin cậy (mục 13.4).
**Lưu ý:** chưa chạy với SQL Server thật (chỉ có test offline và dry-run trên `results.json` thật của Đợt 1). Nếu bảng thật có thêm cột NOT NULL không có mặc định thì `INSERT` sẽ lỗi; dùng bước 1 để kiểm tra.
