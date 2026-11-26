# Sổ tay chạy Stage 1 từ A–Z (Khi bổ sung các chương mới)

Tài liệu này là **checklist thực hành từng bước** từ lúc có 2 file `.txt` (bản gốc EN + bản dịch VI) cho đến khi nạp xong vào SQL Server và xuất gói `drive_bundle` cho Stage 2.

*(Trong các lệnh mẫu dưới đây, giả sử bạn đang thêm đợt **Chương 5–10**; hãy thay tên file/thư mục và số chương `5-10` tương ứng với đợt bạn làm).*

---

## Bước 0: Mở Terminal & kích hoạt môi trường (Làm 1 lần đầu phiên)

```powershell
cd E:\app\translation_language_novel_context
.\.venv\Scripts\Activate.ps1
cd src\PREPARE_DATA_TRAIN
```

- Đảm bảo trong file `.env` ở gốc repo (`E:\app\translation_language_novel_context\.env`) đã có `GEMINI_API_KEY=...`.

---

## Bước 1: Kiểm tra định dạng 2 file `.txt` (`check_chapter_files.py`)

Kiểm tra tiêu đề chương (`Chapter N: ...` / `Chương N: ...`), mã hóa UTF-8, độ lệch số đoạn EN–VI, số dấu ngắt cảnh `* * *` và các dòng rác Wattpad trước khi ghép:

```powershell
python check_chapter_files.py `
  --en E:\app\translation_language_novel_context\data\source_en\chapter_5_10_en.txt `
  --vi E:\app\translation_language_novel_context\data\target_vi\chuong_5_10_vi.txt
```

- **Tiêu chí qua bước:** Mục `LỖI` phải trống (0 lỗi). Nếu có dòng rác/ghi chú tác giả ở đầu/cuối chương làm lệch nhiều đoạn, sửa trực tiếp trong file `.txt` rồi chạy lại lệnh trên.

---

## Bước 2: Trích xuất nhân vật & thuật ngữ mới vào `seed\` (`extract_seed.py`)

Phát hiện nhân vật/nhóm/thuật ngữ/tiếng động mới chưa có trong `characters.csv` và `glossary.csv`:

```powershell
# 2.1. Chạy xem trước (chưa ghi vào CSV)
python extract_seed.py `
  --en E:\app\translation_language_novel_context\data\source_en\chapter_1_100_en.txt `
  --vi E:\app\translation_language_novel_context\data\target_vi\chuong_1_100_vi.txt `
  --seed-dir E:\app\translation_language_novel_context\data\transfer_and_annotation\seed `
  --chapters 51-70 `
  --with-glossary --model gemini-3.1-flash-lite

# 2.2. Ghi nối các mục hợp lệ vào characters.csv & glossary.csv (tự dùng lại cache từ bước 2.1, không gọi lại API)
python extract_seed.py `
  --en E:\app\translation_language_novel_context\data\source_en\chapter_1_100_en.txt `
  --vi E:\app\translation_language_novel_context\data\target_vi\chuong_1_100_vi.txt `
  --seed-dir E:\app\translation_language_novel_context\data\transfer_and_annotation\seed `
  --chapters 51-70 `
  --with-glossary --model gemini-3.1-flash-lite --apply
```

- **Việc cần làm sau khi chạy `--apply`:**
  1. Mở `seed\characters.csv`: kiểm tra các dòng mới ở cuối, chỉnh lại `description` (1–2 câu về ngoại hình, phe phái, câu cửa miệng) để bước sau LLM nhận diện nhân vật chuẩn xác.
  2. Mở `seed\glossary.csv`: kiểm tra các thuật ngữ mới ở cuối (xóa bớt chữ ở cột `note` nếu Gemini sinh ghi chú tiếng Anh dài dòng).
  3. Nếu script báo có tách mục sang `characters_review.csv` / `glossary_review.csv` (ví dụ nhân vật ẩn danh chưa có tên riêng), mở xem và copy dòng nào thực sự cần sang file chính.

---

## Bước 3: Ghép đoạn EN–VI & tạo file Excel gán nhãn (`align_clean.py`)

```powershell
python align_clean.py `
  --source E:\app\translation_language_novel_context\data\source_en\chapter_5_10_en.txt `
  --target E:\app\translation_language_novel_context\data\target_vi\chuong_5_10_vi.txt `
  --chars-csv E:\app\translation_language_novel_context\data\transfer_and_annotation\seed\characters.csv `
  --out E:\app\translation_language_novel_context\data\chapters_5_10\out
```

- **Việc cần làm:**
  - Mở đọc file `data\chapters_5_10\out\align_report.md`:
    - Nếu có đoạn ghép lệch (`low`) hoặc đoạn bị `(gộp với đoạn trên)`, mở `annotation_sheet.xlsx` chỉnh lại cột `target_vi` (tách đoạn bị gộp ra cho khớp 1–1 với `source_en`).
  - **Lưu ý quan trọng:** Từ bước này trở đi, mọi chỉnh sửa câu chữ hay chính tả đều sửa trực tiếp trên cột `source_en` / `target_vi` của `annotation_sheet.xlsx` (không chạy lại `align_clean.py` đè lên file Excel đã làm).

---

## Bước 4: Rà soát lỗi thô bản dịch trước khi gán nhãn (`step6c_qa_pronouns.py --unlabeled`)

Kiểm tra nhanh tên nhân vật viết sai chính tả (như `Sensi`), từ xưng hô lạ (`ông`, `bạn`, `hai người`) trong bản dịch:

```powershell
python steps\step6c_qa_pronouns.py --unlabeled `
  --xlsx E:\app\translation_language_novel_context\data\chapters_5_10\out\annotation_sheet.xlsx `
  --seed E:\app\translation_language_novel_context\data\transfer_and_annotation\seed `
  --out E:\app\translation_language_novel_context\data\chapters_5_10\out\qa_unlabeled_ch5_10.md
```

- Mở xem file `qa_unlabeled_ch5_10.md`, nếu phát hiện lỗi dịch/chính tả trong `target_vi` thì sửa trong `annotation_sheet.xlsx`, lưu và **đóng Excel** trước khi qua Bước 5.

---

## Bước 5: Gán nhãn tự động 2 lượt bằng LLM (`auto_label.py`)

> **Nhắc nhở:** Luôn **đóng file `annotation_sheet.xlsx` trong Excel** trước khi chạy lệnh ghi file. Khuyến nghị chạy từng cụm 1–2 chương (`--chapters 5-6`, `--chapters 7-8`, `--chapters 9-10`).
> - **Mẹo tiết kiệm quota & thời gian duyệt:** có thể lọc `mode = narration` trong Excel trước, rà nhanh và điền `confirmed = Y` cho các dòng lời dẫn đúng (không phải thoại/suy nghĩ), rồi đóng Excel trước khi chạy `auto_label.py` — script tự bỏ qua dòng đã `confirmed = Y`.

```powershell
# 5.1. Xem trước số cảnh và số request API dự kiến (không tốn quota)
python auto_label.py `
  --xlsx E:\app\translation_language_novel_context\data\chapters_5_10\out\annotation_sheet.xlsx `
  --seed E:\app\translation_language_novel_context\data\transfer_and_annotation\seed `
  --few-shot-xlsx E:\app\translation_language_novel_context\data\transfer_and_annotation\annotation_sheet_annotated.xlsx `
  --chapters 5-6 --dry-run

# 5.2. Chạy thật (thêm --delay 4.5 để an toàn dưới giới hạn 15 RPM của gemini-3.1-flash-lite;
# có sẵn timeout 45s/request, có thể thêm --retries 1 để bỏ qua nhanh khi server 503 quá tải)
python auto_label.py `
  --xlsx E:\app\translation_language_novel_context\data\chapters_5_10\out\annotation_sheet.xlsx `
  --seed E:\app\translation_language_novel_context\data\transfer_and_annotation\seed `
  --few-shot-xlsx E:\app\translation_language_novel_context\data\transfer_and_annotation\annotation_sheet_annotated.xlsx `
  --chapters 5-6 --delay 4.5
```

---

## Bước 6: Rà nhãn trên Excel & gộp sang cột chính (`--merge-llm`)

1. **Mở `annotation_sheet.xlsx` trong Excel:**
   - Các cột `llm_mode`, `llm_speaker`, `llm_listener`, `llm_state`, `qa_flag`, `confirmed_llm` nằm ở bên phải.
   - **Ô màu cam (`qa_flag != ok`):** Kiểm tra kỹ và sửa trực tiếp trên các cột `llm_mode`, `llm_speaker`, `llm_listener`, `llm_state` (nhớ thay chữ `"không rõ"` bằng tên nhân vật thật hoặc xóa trống nếu là độc thoại).
   - **Ô màu xanh (`qa_flag = ok`):** Đọc lướt kiểm tra xác suất ~10% số dòng.
   - Khi đã đồng ý với nhãn ở các cột `llm_*`, điền **`Y`** vào cột **`confirmed_llm`**.
   - Lưu file (`Ctrl + S`) và **đóng hẳn Excel**.

2. **Chạy lệnh gộp từ `llm_*` sang `mode`, `speaker`, `listener`, `state` + `confirmed = Y`:**

```powershell
# 6.1. Chạy thử (--dry-run) để kiểm tra xem còn dòng nào sót 'không rõ' hay sai tên nhân vật không
python auto_label.py `
  --xlsx E:\app\translation_language_novel_context\data\chapters_5_10\out\annotation_sheet.xlsx `
  --seed E:\app\translation_language_novel_context\data\transfer_and_annotation\seed `
  --chapters 5-6 --merge-llm --dry-run

# 6.2. Khi "Bỏ qua do lỗi dữ liệu llm_*: 0 dòng", chạy gộp thật
python auto_label.py `
  --xlsx E:\app\translation_language_novel_context\data\chapters_5_10\out\annotation_sheet.xlsx `
  --seed E:\app\translation_language_novel_context\data\transfer_and_annotation\seed `
  --chapters 5-6 --merge-llm
```

*(Nếu sau khi gộp bạn mở Excel sửa lại cột `llm_*` ở bất kỳ dòng nào, chỉ cần đóng Excel và chạy lại lệnh `--merge-llm` ở trên là cột chính tự động đồng bộ lại).*

---

## Bước 7: Bổ sung rule xưng hô mới & QA ngược chiều (`suggest_pronoun_rules.py` & `step6c_qa_pronouns.py`)

Sau khi gộp nhãn xong, kiểm tra các cặp nhân vật mới chưa có trong `seed\pronoun_rules.csv`:

```powershell
# 7.1. Xem gợi ý các rule xưng hô còn thiếu (bỏ --offline để dùng Gemini 1 request, hoặc thêm --offline nếu muốn chạy 0đ)
python suggest_pronoun_rules.py `
  --xlsx E:\app\translation_language_novel_context\data\chapters_5_10\out\annotation_sheet.xlsx `
  --seed E:\app\translation_language_novel_context\data\transfer_and_annotation\seed `
  --chapters 5-10

# 7.2. Ghi nối các dòng vừa xem trước vào cuối seed\pronoun_rules.csv (cột confirmed để trống để bạn tự kiểm)
# Lưu ý: không cần truyền lại --xlsx hay gọi lại Gemini API vì script tự đọc từ seed\llm_cache\last_pronoun_suggestions.json
python suggest_pronoun_rules.py `
  --seed E:\app\translation_language_novel_context\data\transfer_and_annotation\seed `
  --apply
```

> **Cơ chế dùng lại kết quả xem trước:** Khi chạy bước `7.1` (có hoặc không có `--offline`), toàn bộ đề xuất được lưu ngay vào `seed\llm_cache\last_pronoun_suggestions.json`. Khi chạy lại kèm `--apply` (có thể bỏ gọn `--xlsx`), script nạp thẳng từ file JSON này để ghi vào `pronoun_rules.csv`, tuyệt đối không gọi lại Gemini API lần 2.

- **Mở `seed\pronoun_rules.csv`:**
  - Kiểm tra các dòng mới được thêm ở cuối file (chỉnh lại `self`, `address`, `refer` nếu cần; xóa những dòng mà bạn không muốn tạo rule), rồi gõ **`Y`** vào cột **`confirmed`**.
- **Chạy QA ngược chiều để kiểm tra nhãn và đại từ trong bản dịch so với `pronoun_rules.csv`:**

```powershell
python steps\step6c_qa_pronouns.py `
  --xlsx E:\app\translation_language_novel_context\data\chapters_5_10\out\annotation_sheet.xlsx `
  --seed E:\app\translation_language_novel_context\data\transfer_and_annotation\seed `
  --chapters 5-10
```

- **Đánh giá kết quả:** lý tưởng là `Vi phạm: 0`, nhưng **`Vi phạm > 0` vẫn chấp nhận được nếu đều là ngoại lệ hợp lệ** — ví dụ:
  - Nhân vật A đang nói với B nhưng nhắc tới người thứ 3 khác giới/khác vai (nên xuất hiện `ông ấy`, `hắn`, `chị ấy`, `cô ta`...);
  - Câu trích dẫn lại lời người khác, hoặc câu thần chú/tự sự đặc biệt (`ta`...);
  - Đổi cách gọi theo cảm xúc nhất thời hoặc câu không thực sự sai vai xưng hô.
  Chỉ cần đảm bảo không còn lỗi gán nhầm `speaker` / `listener` thật sự.

---

## Bước 8: Nạp vào SQL Server (`stage1.py prepare`)

1. Mở file `src\PREPARE_DATA_TRAIN\stage1_config.json`, đảm bảo danh sách `"xlsx"` có đủ các file Excel đã làm:
   ```json
   {
     "xlsx": [
       "E:\\app\\translation_language_novel_context\\data\\transfer_and_annotation\\annotation_sheet_annotated.xlsx",
       "E:\\app\\translation_language_novel_context\\data\\chapters_3_4\\out\\annotation_sheet.xlsx",
       "E:\\app\\translation_language_novel_context\\data\\chapters_5_10\\out\\annotation_sheet.xlsx"
     ],
     "seed_dir": "E:\\app\\translation_language_novel_context\\data\\transfer_and_annotation\\seed",
     "out_dir": "E:\\app\\translation_language_novel_context\\data\\export",
     "val": "10",
     "scope": "chapter",
     "styles": "both",
     "tokenizer": "Qwen/Qwen3-4B"
   }
   ```
2. Chạy lệnh nạp vào DB (dùng `--chapters` nếu bạn mới làm xong một phần, ví dụ `1-6`; hoặc bỏ `--chapters` khi đã làm xong cả `1-10`):

```powershell
# 8.1. Chạy thử (--dry-run)
python stage1.py prepare --chapters 1-6 --dry-run

# 8.2. Chạy thật lưu vào SQL Server
python stage1.py prepare --chapters 1-6
```

- **Tiêu chí qua bước:** `[1/7] Excel: ... 0 lỗi nhãn` và cuối lệnh báo `=> Đã lưu vào DB.`
- *(Nếu muốn xem nguyên văn các đoạn được liệt kê ở mục `[7/7] Rule bao phủ`, chạy `python steps\step6b_show_missing.py`; những đoạn cảm thán không chứa đại từ thì không cần thêm rule).*

---

## Bước 9: Xuất dữ liệu train/val & gói `drive_bundle` (`stage1.py export`)

Khi đã nạp đủ các chương vào DB (ví dụ Chương 1–10, chọn Chương 10 làm tập `val` trong `stage1_config.json`):

```powershell
# 9.1. Kiểm tra thử trước khi xuất
python stage1.py export --dry-run

# 9.2. Xuất thật ra thư mục data\export\ và data\export\drive_bundle\
python stage1.py export
```

- **Kiểm tra cuối cùng trước khi qua Stage 2:**
  1. Dòng `[Kiểm tra]` báo `lỗi chunk/rò nhãn: 0`.
  2. Dòng `KIỂM TRA: mẫu vi phạm ranh giới train/val = 0 (phải 0); ví dụ lấy từ đoạn val trong mẫu train = 0 (phải 0)`.
  3. Trong `data\export\drive_bundle\` có đủ 8 file: `train.jsonl`, `val.jsonl`, `val_labeled.jsonl`, `manifest.json`, `prompt_template.py`, `para_mode.py`, `pronoun_qa.py`, `train_utils.py`.

---

## Bước 10: Nhập cuốn chiếu từng đợt chương KHÔNG gán nhãn tay (`step13_ingest.py`)

Hướng dẫn chi tiết cách chạy từng đợt (`11–30`, `31–50`, `51–70`, `71–90`) kèm giải thích toàn bộ cột/dòng đầu ra đã được chuyển sang tài liệu riêng tại:
👉 **[`docs/STAGE1_UNLABELED_BATCH_RUNBOOK.md`](../../docs/STAGE1_UNLABELED_BATCH_RUNBOOK.md)**
