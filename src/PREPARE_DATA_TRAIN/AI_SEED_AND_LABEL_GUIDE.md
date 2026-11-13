# Hướng dẫn: Tiền xử lý Seed, QA Đại từ, Stage 2 Eval & LLM Gán nhãn

Tài liệu này tổng hợp thiết kế, luồng xử lý và cách kiểm thử cho toàn bộ nhóm công cụ hỗ trợ chuẩn bị dữ liệu và kiểm tra chất lượng trong `src\PREPARE_DATA_TRAIN\` và `src\FINE-TUNE_MODEL\`.

---

## 1. Luồng xử lý tổng thể (từ `.txt` thô đến `drive_bundle`)

```text
  .txt (EN, VI)
     │
     ├─► [0] check_chapter_files.py            Kiểm tra định dạng, số đoạn, rác Wattpad (chỉ đọc)
     ├─► [0] extract_seed.py                   Tìm nhân vật / nhóm / thuật ngữ mới → characters.csv / glossary.csv
     ├─► [2] align_clean.py (Tầng 1)           Ghép EN–VI, sửa lỗi cơ bản, đoán nhãn nền → annotation_sheet.xlsx
     │
     ├─► [1] steps\step6c_qa_pronouns.py       QA đại từ: (a) thô không nhãn (--unlabeled) trên bản dịch mới
     │                                                      (b) ngược chiều trên Excel đã gán nhãn (mục B.4)
     │
     ├─► [4] auto_label.py (Tầng 2 LLM)        Gợi ý nhãn 2 lượt (llm_*), rà cam/xanh & gộp tự động (--merge-llm)
     ├─► [4b] suggest_pronoun_rules.py         Gom & gợi ý các tổ hợp thiếu rule cho pronoun_rules.csv
     │
     ├─► [3] stage1.py prepare / export        Nạp DB & xuất drive_bundle (kèm val_labeled.jsonl, pronoun_qa.py, train_utils.py)
     │        └─► Notebook 01 (Stage 2)        Train QLoRA & đo pronoun_violation_rate trên tập val
```

Nguyên tắc cốt lõi: **đo trước khi tin**, ưu tiên **độ chính xác của `speaker` / `listener`** (tránh làm hỏng khối `<pronouns>` khi train), và không tự động đánh dấu `confirmed = Y`.

> **Tổ chức thư mục & import chuẩn:** Các công cụ điều phối và AI (`check_chapter_files.py`, `extract_seed.py`, `align_clean.py`, `auto_label.py`, `suggest_pronoun_rules.py`, `stage1.py`) nằm tại `src\PREPARE_DATA_TRAIN\`; 12 bước lõi (`step1_read_excel.py` .. `step12_export.py`, `step6b_show_missing.py`, `step6c_qa_pronouns.py`, `stage1_12_buoc.md`) nằm trong package `steps\`. Toàn bộ codebase import thống nhất qua `from steps.stepX import ...` (có `pyrightconfig.json` ở gốc repo hỗ trợ IDE).

---

## 2. Tự động tìm nhân vật & thuật ngữ mới (`extract_seed.py`)

### 2.1. Cách hoạt động
1. **Đọc seed hiện có:** nạp `characters.csv` và `glossary.csv` (kể cả cột `variants` như `Shcale`, `Hội đồng Học Sinh`, `beastman`) để coi là **đã biết**.
2. **Tiền lọc bằng Python (`find_new_candidates`) để giảm ~90%+ token:**
   - Che toàn bộ tên đã biết trong bản EN.
   - Chỉ giữ cụm viết hoa **nằm giữa câu** hoặc cụm **≥ 2 từ viết hoa** chưa nằm trong danh sách loại trừ `STOP` (thán từ `Huh`, `Ugh`, `Okay`...).
   - Nếu bật `--with-glossary`, gọi thêm `looks_like_sfx()` để giữ các tiếng động ngắn đứng riêng 1 đoạn (`Creak.`, `Tuk.`, `Whoosh!`, `Squeeze!`), tránh lẫn câu thường như `Then it happened.`.
   - Gom tối đa `--ctx-per-candidate` đoạn ví dụ (mặc định `2`) cho mỗi ứng viên để LLM có đủ ngữ cảnh đoán `gender` và `third_person`.
3. **Gọi Gemini theo Schema (`ChapterExtract`):**
   - `NewCharacter`: `name`, `kind` (`person` / `group`), `gender` (`male` / `female` / `unknown` — tự đổi `"unknown"` → `""` khi xuất CSV), `display_vi`, `third_person`, `speech_style`, `description`.
   - `NewGlossary`: `source`, `target`, `type`, `do_not_translate` (`bool` → `0`/`1`), `variants`, `note`.
   - Có retry tối đa `3` lần (chờ `2s`, `4s`); nếu 1 chương lỗi thì bỏ qua chương đó và liệt kê ở cuối (không làm mất kết quả các chương khác).
4. **Phân loại an toàn trước khi ghi (`classify_chars`):**
   - **Ghi vào file chính** (`characters.csv` / `glossary.csv`, tạo bản sao lưu `*.bak` và ghi theo **đúng thứ tự header** hiện có của file):
     - Nhân vật `person` có tên xuất hiện nguyên văn ≥ 1 lần trong bản gốc.
     - Nhóm `group` có ≥ 2 thành viên đã nằm trong `characters.csv` (hoặc vừa được ghi) và chưa trùng tập thành viên.
     - Thuật ngữ xuất hiện nguyên văn ≥ 1 lần.
   - **Tách sang file cần xem** (`characters_review.csv` / `glossary_review.csv` kèm cột `reason`): tên gợi ý cho nhân vật ẩn danh không có trong text (như `Prefect Team Head`), nhóm thiếu thành viên, hoặc nhóm 1 tên.

### 2.2. Lệnh sử dụng
```powershell
cd E:\app\translation_language_novel_context\src\PREPARE_DATA_TRAIN

# 1. Chế độ offline (0đ, không cần google-genai/pydantic/dotenv)
python extract_seed.py `
  --en E:\app\translation_language_novel_context\data\source_en\chapter_3_4_en.txt `
  --seed-dir E:\app\translation_language_novel_context\data\transfer_and_annotation\seed `
  --with-glossary --offline

# 2. Chế độ Gemini xem trước (cần GEMINI_API_KEY trong .env ở gốc repo)
python extract_seed.py `
  --en E:\app\translation_language_novel_context\data\source_en\chapter_3_4_en.txt `
  --vi E:\app\translation_language_novel_context\data\target_vi\chuong_3_4_vi.txt `
  --seed-dir E:\app\translation_language_novel_context\data\transfer_and_annotation\seed `
  --with-glossary --model gemini-3.1-flash-lite

# 3. Ghi nối kết quả đáng tin vào CSV (+ tách mục cần xem sang *_review.csv)
python extract_seed.py `
  --en E:\app\translation_language_novel_context\data\source_en\chapter_3_4_en.txt `
  --vi E:\app\translation_language_novel_context\data\target_vi\chuong_3_4_vi.txt `
  --seed-dir E:\app\translation_language_novel_context\data\transfer_and_annotation\seed `
  --with-glossary --model gemini-3.1-flash-lite --apply
```

> **Lưu ý:** Dòng `flash-lite` (như `gemini-3.1-flash-lite`) nhanh và hạn mức RPM/RPD cao hơn `gemini-2.5-flash`, nhưng nên chạy xem trước (chưa `--apply`) trên 1–2 chương mới để kiểm tra chất lượng trước khi ghi.

---

## 3. Bước 1 & Bước 2: QA đại từ (`pronoun_qa.py`, `steps\step6c_qa_pronouns.py`) và Tầng 1 (`align_clean.py`)

### 3.1. Nâng cấp `src\FINE-TUNE_MODEL\pronoun_qa.py`
- Mở rộng `PRON_RX` với đại từ ngôi 1–3 (`chàng`, `hắn`, `tớ`, `bọn tôi`, `cô ta`, `thầy ấy`, `đàn ông`, `cô gái`...) và thêm `"anh ấy"` vào `IGNORE` (cùng `"chúng ta"`, `"anh ta"`, `"hắn ta"`, `"cô ấy"`, `"em ấy"`) để không bắt nhầm khi nhắc tới nhân vật ở ngôi thứ 3 *(chủ ý không thêm `"mình"` vì tiếng Việt dùng `"chính mình"` / `"của mình"` phản thân rất nhiều)*.
- **Tách vai `self` / `address` (`split_role_tokens`):**
  - Sửa lỗi cũ gộp chung `"em"` làm cho `Sensei` (`address="em"`) cho phép nhầm `"chúng em"`, hoặc `Arona, Plana` (`self="chúng em"`) cho phép nhầm `"hai em"`.
  - Bắt lỗi đảo vai (`STRICT_FIRST = {tôi, ta, chúng tôi, chúng em, tao, thầy}` vs `STRICT_SECOND = {ngươi, hai em, các em, bạn, mày}`).
- **Sửa `_norm_listener` trong `find_rule_line`:** coi `None`, `""`, `"*"`, `"(không rõ người nghe)"` là tương đương nhau (khớp đúng định dạng `NO_LISTENER` của `steps\step9_context.py`).
- Bổ sung `unlabeled_violations()` để kiểm tra bản dịch chưa gán nhãn.
- **Lưu ý đánh giá QA (`step6c_qa_pronouns.py`):** không bắt buộc `Vi phạm = 0` tuyệt đối; `Vi phạm > 0` vẫn chấp nhận được nếu là nhân vật nói với người nghe về người thứ 3 hoặc trích dẫn/thần chú đặc biệt.

### 3.2. Công cụ QA `steps\step6c_qa_pronouns.py`
Có 2 chế độ chạy ngay (không cần API, không đụng DB):
1. **Kiểm tra ngược chiều bản dịch gold (mục B.4):**
   ```powershell
   python steps\step6c_qa_pronouns.py `
     --xlsx E:\app\translation_language_novel_context\data\transfer_and_annotation\annotation_sheet_annotated.xlsx `
     --seed E:\app\translation_language_novel_context\data\transfer_and_annotation\seed
   ```
2. **Kiểm tra thô không nhãn (trước khi gán `speaker`/`listener`):**
   - Dựng hợp các đại từ từ những rule có nhân vật xuất hiện trong chương + bắt `"ông"` trong lời dẫn + đối chiếu `variants` trong `glossary.csv` + bắt lỗi chính tả tên gần đúng (như `Sensi` gần `Sensei`).
   ```powershell
   python steps\step6c_qa_pronouns.py --unlabeled `
     --xlsx E:\app\translation_language_novel_context\data\chapters_3_4\out\annotation_sheet.xlsx `
     --seed E:\app\translation_language_novel_context\data\transfer_and_annotation\seed
   ```
   *(Hoặc truyền `--en ... --vi ...` thay cho `--xlsx`.)*

### 3.3. Nâng cấp Tầng 1 trong `align_clean.py` & `description` trong `characters.csv`
- Trong [`guess_labels`](file:///E:/app/translation_language_novel_context/src/PREPARE_DATA_TRAIN/align_clean.py):
  - **Xóa lịch sử `hist.clear()` khi gặp `scene_break = Y`** (chặn tràn nhân vật qua cảnh mới, như `Ako` tràn sang cảnh `Saori` ở `4:17–23`).
  - **Sửa bẫy `vocative` ngôi 3 cho `Sensei`:** bỏ gán nhầm `listener = Sensei` với các câu hỏi/kể ngôi 3 (`"Where is Sensei?"`, `"Sensei's..."`).
  - **Không suy ngược `state` từ bản dịch VI** và không dùng luật cứng kiểu `"thầy -> Sensei"` (đo thực nghiệm trên Ch.1–2 cho thấy luật cứng đó làm tụt độ chính xác vì học sinh cũng mở câu bằng `"Thầy cần..."`). Đo lại trên `164` đoạn `speech+thought` của Ch.1–2 sau chỉnh sửa cuối: xoá lịch sử khi qua `scene_break` giảm số lần đoán sai (khác rỗng) từ `51` xuống `40` cho `speaker` và từ `66` xuống `36` cho `listener` (đoán đúng `77` speaker, `80` listener; phần còn lại để trống thay vì đoán bừa).
- Trong [`characters.csv`](file:///E:/app/translation_language_novel_context/data/transfer_and_annotation/seed/characters.csv): đã điền cột `description` (1–2 câu ngoại hình, vai trò, dấu hiệu nhận diện) cho cả 18 nhân vật/nhóm. Cột này **không** đưa vào prompt train ở `step9_context.py`, chỉ dùng hỗ trợ LLM gán nhãn ở Bước 4.

---

## 4. Bước 3: Sửa chấm `val_labeled` & chạy thử nghiệm Stage 2

### 4.1. Những gì đã sửa ở `train_utils.py`, `step12_export.py` và `01_train_qwen3_qlora.ipynb`
1. **Tương thích `manifest.json`:** `load_bundle()` trong `train_utils.py` và các cell trong notebook nay đọc được cả `manifest.json` mới (`sha256["train.jsonl"]`, `counts`) lẫn bản cũ (`train_sha256`).
2. **Đóng gói đủ script vào `drive_bundle`:** `step12_export.py` tự copy thêm `pronoun_qa.py` và `train_utils.py` (cùng `prompt_template.py`) vào `drive_bundle/`.
3. **Chấm `pronoun_violation_rate` thật trên `val.jsonl`:**
   - Trước đây `val.jsonl` có `mode="-", speaker="-"` nên `score_output` bỏ qua toàn bộ, trả về `pronoun_violation_rate = None`.
   - Nay `load_val_labeled()` nạp thêm `val_labeled.jsonl`, `index_labeled_paras()` lập chỉ mục theo `(chapter, para)` (chịu được cả trường hợp `val.jsonl` và `val_labeled.jsonl` khác biên chunk do `scene_break`).
   - Notebook sinh bản dịch từ prompt `unlabeled` của `val.jsonl` (`N_GEN_EVAL = None` để chấm hết mọi chunk val), còn `score_output` tra nhãn thật từ `val_labeled.jsonl` để tính `pronoun_violation_rate`.

### 4.2. Cách chạy thí nghiệm A/B `(a) both` vs `(b) unlabeled` trên Chương 1–2
Mục tiêu: trả lời câu hỏi *"Kiểu `labeled` có thực sự giúp mô hình nghe `<pronouns>` tốt hơn khi chạy `unlabeled` không?"* trước khi tốn công gán nhãn Ch.3–10.

1. Xuất 2 gói dữ liệu trên cùng tập val cố định `2:78-`:
   ```powershell
   cd E:\app\translation_language_novel_context\src\PREPARE_DATA_TRAIN
   python stage1.py export --val 2:78- --styles both --out E:\app\translation_language_novel_context\data\export_ab_both
   python stage1.py export --val 2:78- --styles unlabeled --out E:\app\translation_language_novel_context\data\export_ab_unlabeled
   ```
2. Train 2 lần trên Colab bằng `01_train_qwen3_qlora.ipynb` (giữ nguyên `SEED`, `LR`, `MAX_SEQ_LEN`):
   - **Lần (a) `both`** (`125` mẫu train ở gói hiện tại): chạy `EPOCHS = 3`.
   - **Lần (b) `unlabeled`** (chỉ có 1 kiểu prompt nên số mẫu train còn khoảng một nửa): tăng gấp đôi epoch (ví dụ `EPOCHS = 6`) để **số optimizer steps tương đương nhau**, tránh việc `(a)` thắng chỉ vì được train nhiều bước hơn.
3. So sánh `pronoun_violation_rate`, `para_ok_rate` và đọc đối chiếu đầu ra trên cùng `8` chunk `val` (`55` câu có rule).
   - Nếu `(b)` đạt tương đương `(a)` → cân nhắc bỏ gán nhãn chi tiết ở Ch.3–10, chỉ cần `step6c_qa_pronouns.py --unlabeled` + cập nhật `pronoun_rules.csv`.
   - Nếu `(a)` vượt trội rõ → sang Bước 4 dùng `auto_label.py` tăng tốc gán nhãn Ch.3–10.

---

## 5. Bước 4: LLM hỗ trợ gán nhãn (`auto_label.py`)

### 5.1. Nguyên tắc thiết kế chống sai hệ thống
- **Chống rò rỉ vòng tròn:**
  - **Lượt 1 (chỉ đọc EN):** suy `mode`, `speaker`, `listener`, và **`state`** thuần từ cảm xúc trong bản gốc EN.
  - **Lượt 2 (đọc EN + VI + bảng `pronoun_rules.csv` đảo ngược):** dùng bản dịch VI như bằng chứng phụ để xác định đúng `speaker` / `listener`, **tuyệt đối không** dùng đại từ VI để suy `state`.
  - Lấy `speaker` / `listener` từ Lượt 2 (nếu có), lấy `state` từ Lượt 1.
- **Giàu ngữ cảnh truyện:** gửi **cả chương** làm ngữ cảnh chỉ đọc, gán theo từng **cảnh** (`scene_break`, cắt tiếp nếu > 80 đoạn), đính kèm `description` từ `characters.csv` và tối đa 8 ví dụ mẫu từ **Chương 1** (không lấy Ch.2+ để tránh rò rỉ khi thử trên Ch.2).
- **Cột riêng & bảo toàn dữ liệu:** chỉ ghi vào `llm_mode`, `llm_speaker`, `llm_listener`, `llm_state`, `llm_conf`, `llm_reason`, `qa_flag`, kèm cột trống `confirmed_llm`. Dòng đã `confirmed = Y` (hoặc `confirmed_llm = Y`) không bị đụng tới; script không bao giờ tự điền `confirmed = Y`. Sau khi rà trong Excel, chỉ cần điền `Y` ở cột `confirmed_llm` (thay vì chép tay lại cả 4 cột) rồi chạy `--merge-llm` để gộp sang cột chính + `confirmed = Y`.
- **Cache & JSON thô:** lưu trong `llm_cache/` theo SHA-256 của prompt + model, chạy lại khi lỗi mạng không tốn quota.

### 5.2. Quy tắc tô màu theo hệ quả đại từ
1. **Tô xanh nhạt (`green`):** 2 lượt cho ra **cùng bộ đại từ** ở `resolve_csv_rule` (dù khác tên nhân vật nếu cùng họ đại từ như `Sensei -> Arona` vs `Sensei -> Yuuka`), **không** vi phạm `pronoun_qa` trên `target_vi`, và không rơi vào `state` nhạy cảm (đọc động từ `pronoun_rules.csv`, hiện là `hostile`, `panic`).
2. **Tô cam (`orange` — cần rà kỹ):** gặp bất kỳ trường hợp nào sau:
   - Hai lượt ra `resolve_csv_rule` khác nhau.
   - Nhãn đề xuất mâu thuẫn với đại từ trong `target_vi` (qua `pronoun_qa`).
   - Nhân vật mới chưa có rule (`resolve_csv_rule` đều `None`) và 2 lượt lệch nhãn thô `(speaker, listener)`.
   - Có `state` nhạy cảm (`hostile`, `panic`...) hoặc LLM trả về `"không rõ"` / `conf = low`.

### 5.3. Lệnh chạy `auto_label.py`
```powershell
cd E:\app\translation_language_novel_context\src\PREPARE_DATA_TRAIN

# 1. Dry-run xem số cảnh và số request dự kiến (không gọi API)
python auto_label.py `
  --xlsx E:\app\translation_language_novel_context\data\chapters_3_4\out\annotation_sheet.xlsx `
  --seed E:\app\translation_language_novel_context\data\transfer_and_annotation\seed `
  --few-shot-xlsx E:\app\translation_language_novel_context\data\transfer_and_annotation\annotation_sheet_annotated.xlsx `
  --dry-run

# 2. Chạy thật trên Chương 3 (mặc định gemini-3.1-flash-lite, tự sao lưu .bak trước khi ghi cột llm_*)
#    Thêm --delay 4.5 để an toàn dưới giới hạn 15 RPM (mặc định timeout 45s/request, thêm --retries 1 nếu muốn bỏ qua nhanh khi 503)
python auto_label.py `
  --xlsx E:\app\translation_language_novel_context\data\chapters_3_4\out\annotation_sheet.xlsx `
  --seed E:\app\translation_language_novel_context\data\transfer_and_annotation\seed `
  --few-shot-xlsx E:\app\translation_language_novel_context\data\transfer_and_annotation\annotation_sheet_annotated.xlsx `
  --chapters 3 --delay 4.5
```

> **Tính năng đồng bộ tên & nhãn theo Phương án A:**
> - **Cột `aliases` & chuẩn hóa nhóm (`canon_char_label`):** Các biến thể tên trong `characters.csv` (như `Prefect Team Head` → `Hina`) tự động quy về tên chính khi chạy `extract_seed.py`, `auto_label.py` và `--merge-llm`; tên nhóm có dấu phẩy được sắp xếp thống nhất theo bảng chữ cái (`Wakamo, Saori` → `Saori, Wakamo`).
> - **Phương án A cho `mode`/`state`:** Khi `--merge-llm`, `llm_mode = write` tự chuẩn hóa thành `mode = system, state = write`; `recall` / `imagine` tự chuyển về `speech` / `thought` + `state = recall` / `imagine` để khớp schema SQL và Stage 3.

### 5.4. Cách rà Excel & đo điểm hòa vốn
- **Đo thước đo thật trên Chương 3** (không dùng Ch.2 để tin hoàn toàn vì `pronoun_rules.csv` và `description` được viết dựa trên Ch.1–2). Sau khi rà xong Ch.3 bằng tay, chạy lại chế độ chấm (truyền cùng `--few-shot-xlsx` để khớp cache) nhằm đo chính xác độ đúng của vùng xanh vs vùng cam:
  ```powershell
  python auto_label.py `
    --xlsx E:\app\translation_language_novel_context\data\chapters_3_4\out\annotation_sheet.xlsx `
    --seed E:\app\translation_language_novel_context\data\transfer_and_annotation\seed `
    --few-shot-xlsx E:\app\translation_language_novel_context\data\transfer_and_annotation\annotation_sheet_annotated.xlsx `
    --eval-gold E:\app\translation_language_novel_context\data\chapters_3_4\out\annotation_sheet.xlsx `
    --chapters 3
  ```
- **Chống thiên kiến tự động (automation bias):** luôn kiểm ngẫu nhiên **~10% số dòng xanh** mỗi chương (và có thể tự cài 3–5 nhãn sai mồi vào vùng xanh để tự kiểm độ tập trung). Nếu vùng xanh sai > 2–3% thì không kéo `Y` hàng loạt.
- **Điểm hòa vốn thời gian:** tự bấm giờ gán tay 30 dòng vs rà 30 dòng cam + 10% vùng xanh; nếu tổng thời gian rà vượt ~1/2 thời gian gán tay thì dừng tối ưu thêm.

---

## 6. Trình tự chạy thực tế ở Stage 1 (chưa cần qua Stage 2)

Mục này là hướng dẫn chạy từng bước từ đầu đến cuối ở Stage 1 để kiểm tra dữ liệu, nạp DB và xuất thử JSONL/báo cáo mà **chưa cần upload hay train trên Colab (Stage 2)**.

### 6.1. Chuẩn bị terminal (1 lần mỗi phiên)
```powershell
cd E:\app\translation_language_novel_context
.\.venv\Scripts\Activate.ps1
cd src\PREPARE_DATA_TRAIN
```

### 6.2. Sửa lỗi chính tả / bản dịch ở `.txt` hay `.xlsx`?
- **Chỉnh trực tiếp trong cột `target_vi` (hoặc `source_en`) của `.xlsx`** (chỉ sửa chữ, không thêm/xoá dòng hay đổi `chapter`, `para`) **nếu file Excel đã bắt đầu gán nhãn/duyệt**. Lý do:
  - `auto_label.py`, `step6c_qa_pronouns.py` (khi truyền `--xlsx`) và `stage1.py prepare` đều đọc trực tiếp từ `.xlsx`, không đọc lại `.txt`.
  - Với Ch.3–4 hiện tại, [`annotation_sheet.xlsx`](file:///E:/app/translation_language_novel_context/data/chapters_3_4/out/annotation_sheet.xlsx) đã có `176` dòng `narration`/`sfx` được đánh dấu `confirmed = Y`; nếu chạy lại `align_clean.py` từ `.txt` sẽ **ghi đè mất** phần đã duyệt này. *(Muốn lưu `.txt` đồng bộ để tham khảo sau này thì sửa thêm vào `.txt`, nhưng đừng chạy lại `align_clean.py` đè lên `.xlsx` đang làm.)*
- **Chỉ sửa trong `.txt` rồi chạy lại `align_clean.py` khi:** file `.xlsx` chưa gán nhãn gì, hoặc gặp lỗi ghép lệch hàng loạt / thiếu tiêu đề chương / sai ngắt cảnh `* * *` trong `align_report.md` cần dựng lại cấu trúc bảng từ đầu.

### 6.3. Các bước chạy cho Chương 3–4 (từ `annotation_sheet.xlsx` đã có)

> **Lưu ý cấu hình:** [`stage1_config.json`](file:///E:/app/translation_language_novel_context/src/PREPARE_DATA_TRAIN/stage1_config.json) hiện trỏ tới `data\chapters_3_10\out\annotation_sheet.xlsx` *(chưa tồn tại)* và `"val": "10"`. Vì vậy khi chạy riêng cho Ch.3–4, cần truyền `--xlsx` và `--val` tường minh ở Bước 5–6 (hoặc sửa lại config).

1. **Bước 1 — QA thô trước khi gán nhãn (`steps\step6c_qa_pronouns.py --unlabeled`):** xuất báo cáo ra file `.md` để sửa lỗi chính tả (`Sensi` → `Sensei`, `Perfect` → `Prefect`) và đại từ bất thường (`[4:208] ông`) trong cột `target_vi` của Excel:
   ```powershell
   python steps\step6c_qa_pronouns.py --unlabeled `
     --xlsx E:\app\translation_language_novel_context\data\chapters_3_4\out\annotation_sheet.xlsx `
     --seed E:\app\translation_language_novel_context\data\transfer_and_annotation\seed `
     --out E:\app\translation_language_novel_context\data\chapters_3_4\out\qa_unlabeled_ch3_4.md
   ```
2. **Bước 2 — (Tuỳ chọn) Chạy LLM gợi ý nhãn từng chương (`auto_label.py`):** chạy `--dry-run` trước, rồi chạy Ch.3 trước khi sang Ch.4 (thêm `--delay 4.5` để an toàn dưới giới hạn 15 RPM của `gemini-3.1-flash-lite`):
   ```powershell
   python auto_label.py `
     --xlsx E:\app\translation_language_novel_context\data\chapters_3_4\out\annotation_sheet.xlsx `
     --seed E:\app\translation_language_novel_context\data\transfer_and_annotation\seed `
     --few-shot-xlsx E:\app\translation_language_novel_context\data\transfer_and_annotation\annotation_sheet_annotated.xlsx `
     --dry-run

   python auto_label.py `
     --xlsx E:\app\translation_language_novel_context\data\chapters_3_4\out\annotation_sheet.xlsx `
     --seed E:\app\translation_language_novel_context\data\transfer_and_annotation\seed `
     --few-shot-xlsx E:\app\translation_language_novel_context\data\transfer_and_annotation\annotation_sheet_annotated.xlsx `
     --chapters 3 --delay 4.5

   python auto_label.py `
     --xlsx E:\app\translation_language_novel_context\data\chapters_3_4\out\annotation_sheet.xlsx `
     --seed E:\app\translation_language_novel_context\data\transfer_and_annotation\seed `
     --few-shot-xlsx E:\app\translation_language_novel_context\data\transfer_and_annotation\annotation_sheet_annotated.xlsx `
     --chapters 4 --delay 4.5
   ```
3. **Bước 3 — Rà Excel, đánh dấu `confirmed_llm = Y` và gộp tự động (`--merge-llm`):**
   - Trước khi ghi đè file Excel, **đóng `annotation_sheet.xlsx` trong Excel** (hoặc truyền `--out` sang file mới).
   - Nếu file Ch.3–4 được tạo trước khi có cột `confirmed_llm`, chạy 1 lần lệnh `--merge-llm` (lúc Excel đang đóng) để thêm cột `confirmed_llm` và khôi phục dropdown từ sheet `Lists`:
     ```powershell
     python auto_label.py `
       --xlsx E:\app\translation_language_novel_context\data\chapters_3_4\out\annotation_sheet.xlsx `
       --merge-llm
     ```
   - Mở Excel: sửa `target_vi` theo Bước 1, rà toàn bộ dòng màu cam (`qa_flag != ok`, sửa trực tiếp cột `llm_*` nếu cần và bỏ `"không rõ"` nếu muốn duyệt dòng đó) + kiểm ngẫu nhiên ~10% dòng màu xanh. Dòng nào đồng ý lấy nhãn `llm_*`, chỉ cần gõ `Y` vào cột **`confirmed_llm`**. Lưu và **đóng Excel**.
   - Chạy gộp các dòng `confirmed_llm = Y` sang `mode/speaker/listener/state` + `confirmed = Y` (thêm `--seed` để kiểm luôn tên nhân vật theo `characters.csv`; bản trước khi gộp được sao lưu vào `.before_merge.bak`):
     ```powershell
     # Xem trước sẽ gộp bao nhiêu dòng và có dòng nào còn lỗi 'không rõ'/sai tên không
     python auto_label.py `
       --xlsx E:\app\translation_language_novel_context\data\chapters_3_4\out\annotation_sheet.xlsx `
       --seed E:\app\translation_language_novel_context\data\transfer_and_annotation\seed `
       --merge-llm --dry-run

     # Gộp thật vào cột chính + confirmed = Y
     python auto_label.py `
       --xlsx E:\app\translation_language_novel_context\data\chapters_3_4\out\annotation_sheet.xlsx `
       --seed E:\app\translation_language_novel_context\data\transfer_and_annotation\seed `
       --merge-llm
     ```
   - Sau khi rà xong Ch.3, có thể đo độ chính xác thực tế bằng `--eval-gold` (lệnh ở mục 5.4).
4. **Bước 4 — QA ngược chiều & gợi ý tự động `pronoun_rules.csv` (`steps\step6c_qa_pronouns.py`, `suggest_pronoun_rules.py`):**
   - Đối chiếu bản dịch VI ở các dòng `confirmed = Y` với `pronoun_rules.csv`:
     ```powershell
     python steps\step6c_qa_pronouns.py `
       --xlsx E:\app\translation_language_novel_context\data\chapters_3_4\out\annotation_sheet.xlsx `
       --seed E:\app\translation_language_novel_context\data\transfer_and_annotation\seed `
       --chapters 3-4
     ```
   - Tự động gom các tổ hợp còn thiếu rule theo `(speaker, listener, mode)` (bỏ qua cặp `0` đại từ, cảnh báo dòng `speaker == listener`, chỉ ra cả rule cũ thiếu biến thể) rồi xuất gợi ý với `state='*'` bằng `--offline` (0đ) hoặc Gemini (chỉ 1 request cho cả batch, có cache). Khi thêm `--apply`, tool tạo `.bak` và nối dòng nháp vào `pronoun_rules.csv` với cột **`confirmed` để trống** để bạn kiểm lại rồi gõ `Y`:
     ```powershell
     # Xem trước offline (0đ) hoặc bỏ --offline để dùng Gemini 1 request
     python suggest_pronoun_rules.py `
       --xlsx E:\app\translation_language_novel_context\data\chapters_3_4\out\annotation_sheet.xlsx `
       --seed E:\app\translation_language_novel_context\data\transfer_and_annotation\seed `
       --chapters 3-4 --offline

     # Khi ổn, thêm --apply để nối bản nháp (confirmed để trống) vào pronoun_rules.csv
     python suggest_pronoun_rules.py `
       --xlsx E:\app\translation_language_novel_context\data\chapters_3_4\out\annotation_sheet.xlsx `
       --seed E:\app\translation_language_novel_context\data\transfer_and_annotation\seed `
       --chapters 3-4 --apply
     ```
5. **Bước 5 — Nạp vào SQL Server (`stage1.py prepare`):** truyền đủ các file Excel và lọc `--chapters` (ví dụ `3-4`, hoặc `3` nếu mới xong Ch.3):
   ```powershell
   python stage1.py prepare --dry-run `
     --xlsx E:\app\translation_language_novel_context\data\transfer_and_annotation\annotation_sheet_annotated.xlsx `
     --xlsx E:\app\translation_language_novel_context\data\chapters_3_4\out\annotation_sheet.xlsx `
     --chapters 3-4

   python stage1.py prepare `
     --xlsx E:\app\translation_language_novel_context\data\transfer_and_annotation\annotation_sheet_annotated.xlsx `
     --xlsx E:\app\translation_language_novel_context\data\chapters_3_4\out\annotation_sheet.xlsx `
     --chapters 3-4
   ```
   Nếu mục `[7/7] Rule bao phủ` báo tổ hợp thiếu rule: chạy `python steps\step6b_show_missing.py` để xem nguyên văn; chỉ những cặp có dùng đại từ xưng hô mới thêm vào `pronoun_rules.csv` (`confirmed = Y`), rồi chạy lại `stage1.py prepare`.
6. **Bước 6 — Xuất & kiểm tra đầu ra Stage 1 (`stage1.py export`, chưa cần qua Stage 2):** ghi đè `--val` (ví dụ `--val 4` hoặc `--val 2:78-`), kiểm tra [`export_report.md`](file:///E:/app/translation_language_novel_context/data/export/export_report.md) đảm bảo rò rỉ train/val bằng `0`:
   ```powershell
   python stage1.py export --dry-run --val 4
   python stage1.py export --val 4
   ```

### 6.4. Quy trình chuẩn khi nạp thêm Chương 5–10 (test tổng thể cuối cùng của Stage 1)
Khi bắt đầu làm đợt Chương 5–10, thực hiện tuần tự 7 bước sau:
1. **Kiểm tra file `.txt` thô:**
   ```powershell
   python check_chapter_files.py --en <ch5_10_en.txt> --vi <ch5_10_vi.txt>
   ```
2. **Trích xuất nhân vật & thuật ngữ mới vào `seed\`:**
   ```powershell
   python extract_seed.py --en <ch5_10_en.txt> --vi <ch5_10_vi.txt> `
     --seed-dir E:\app\translation_language_novel_context\data\transfer_and_annotation\seed `
     --with-glossary
   # Kiểm tra danh sách in ra, rồi chạy thêm --apply; điền ngắn gọn cột description trong characters.csv cho nhân vật mới
   ```
3. **Ghép đoạn & tạo `annotation_sheet.xlsx`:**
   ```powershell
   python align_clean.py --source <ch5_10_en.txt> --target <ch5_10_vi.txt> `
     --chars-csv E:\app\translation_language_novel_context\data\transfer_and_annotation\seed\characters.csv `
     --out E:\app\translation_language_novel_context\data\chapters_5_10\out
   ```
4. **QA thô bản dịch (`--unlabeled`) trước khi gán nhãn:**
   ```powershell
   python steps\step6c_qa_pronouns.py --unlabeled `
     --xlsx E:\app\translation_language_novel_context\data\chapters_5_10\out\annotation_sheet.xlsx `
     --seed E:\app\translation_language_novel_context\data\transfer_and_annotation\seed `
     --out E:\app\translation_language_novel_context\data\chapters_5_10\out\qa_unlabeled_ch5_10.md
   ```
5. **Chạy `auto_label.py` theo từng chương (hoặc cụm chương) & gộp bằng `--merge-llm`:**
   - Chạy `auto_label.py --xlsx ... --seed ... --few-shot-xlsx ... --chapters 5-6 --delay 4.5`.
   - Mở Excel rà dòng màu cam + 10% dòng màu xanh, điền `Y` vào cột `confirmed_llm`, lưu và **đóng Excel**.
   - Chạy `python auto_label.py --xlsx ... --seed ... --merge-llm --dry-run` rồi bỏ `--dry-run` để gộp sang cột chính. *(Nếu sửa lại `llm_*` sau khi đã gộp, chỉ cần chạy lại `--merge-llm` là cột chính tự đồng bộ lại, kể cả khi xóa trống `llm_listener`.)*
6. **Gợi ý rule mới (`suggest_pronoun_rules.py`) & QA ngược chiều (`steps\step6c_qa_pronouns.py`):**
   - Chạy `python suggest_pronoun_rules.py --xlsx ... --seed ... --chapters 5-10` (hoặc thêm `--offline`), kết quả xem trước tự lưu vào `seed\llm_cache\last_pronoun_suggestions.json`. Sau đó chạy `python suggest_pronoun_rules.py --seed ... --apply` để ghi thẳng từ file xem trước vào `pronoun_rules.csv` mà **không gọi API lần 2**; mở `pronoun_rules.csv` kiểm tra và gõ `Y` vào cột `confirmed`.
   - Chạy `python steps\step6c_qa_pronouns.py --xlsx ... --seed ... --chapters 5-10` để rà lại lỗi sai vai xưng hô (cho phép `Vi phạm > 0` nếu là ngoại lệ nhắc tới người thứ 3 hoặc trích dẫn đặc biệt).
7. **Cập nhật `stage1_config.json` (thêm file Excel Ch.5–10 vào danh sách `"xlsx"`, đặt `"val": "10"`) và chạy `stage1.py all`:**
   ```powershell
   python stage1.py all --dry-run
   python stage1.py all
   ```

---

## 7. Bộ lệnh test kiểm chứng nhanh (không tốn API)

```powershell
cd E:\app\translation_language_novel_context\src\PREPARE_DATA_TRAIN

# 1. Test QA ngược chiều trên Ch.1-2 gold (kỳ vọng: 0 vi phạm trên 155 câu có rule)
python steps\step6c_qa_pronouns.py `
  --xlsx E:\app\translation_language_novel_context\data\transfer_and_annotation\annotation_sheet_annotated.xlsx `
  --seed E:\app\translation_language_novel_context\data\transfer_and_annotation\seed

# 2. Test QA ngược chiều trên Ch.3-4 gold (kỳ vọng: 285 đoạn có rule, chỉ 1 câu thần chú [3:108] dùng 'ta')
python steps\step6c_qa_pronouns.py `
  --xlsx E:\app\translation_language_novel_context\data\chapters_3_4\out\annotation_sheet.xlsx `
  --seed E:\app\translation_language_novel_context\data\transfer_and_annotation\seed `
  --chapters 3-4

# 3. Test extract_seed offline
python extract_seed.py `
  --en E:\app\translation_language_novel_context\data\source_en\chapter_3_4_en.txt `
  --seed-dir E:\app\translation_language_novel_context\data\transfer_and_annotation\seed `
  --with-glossary --offline

# 4. Test auto_label dry-run (không gọi Gemini)
python auto_label.py `
  --xlsx E:\app\translation_language_novel_context\data\chapters_3_4\out\annotation_sheet.xlsx `
  --seed E:\app\translation_language_novel_context\data\transfer_and_annotation\seed `
  --few-shot-xlsx E:\app\translation_language_novel_context\data\transfer_and_annotation\annotation_sheet_annotated.xlsx `
  --dry-run

# 5. Test suggest_pronoun_rules offline (0đ)
python suggest_pronoun_rules.py `
  --xlsx E:\app\translation_language_novel_context\data\chapters_3_4\out\annotation_sheet.xlsx `
  --seed E:\app\translation_language_novel_context\data\transfer_and_annotation\seed `
  --chapters 3-4 --offline
```
