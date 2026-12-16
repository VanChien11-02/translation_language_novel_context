# Stage 1 – Chuẩn bị dữ liệu train: hướng dẫn thêm chương mới

> [Quy trình thực hành](STAGE1_RUNBOOK.md) · [Huấn luyện Gemma-4-E4B](../FINE_TUNE_MODEL/README.md). Cấu hình tokenizer Qwen trong bộ dữ liệu cũ phục vụ đo độ dài. Không dùng số token đó làm giới hạn chính xác cho Gemma 4.

Tài liệu này dành cho lúc bạn có thêm chương (cả bản gốc EN và bản dịch VI) và muốn đưa chúng vào dữ liệu train. Sổ tay chạy nhanh từng bước (9 bước thực hành) nằm ở `STAGE1_RUNBOOK.md`; mô tả chi tiết thiết kế 12 bước lõi nằm ở `steps\stage1_12_buoc.md`; hướng dẫn chi tiết luồng AI (`extract_seed.py`, `auto_label.py`, `suggest_pronoun_rules.py`, `steps\step6c_qa_pronouns.py`, cách test và A/B test Stage 2) nằm ở `AI_SEED_AND_LABEL_GUIDE.md`. File này tổng hợp cấu trúc & quy ước dữ liệu Stage 1.

---

## 1. Tóm tắt nhanh (checklist cho mỗi đợt chương mới)

```
 1. Chuẩn bị 2 file .txt (EN, VI), kiểm tra bằng check_chapter_files.py        → mục 3
 2. Tìm nhân vật / thuật ngữ mới bằng extract_seed.py, cập nhật seed            → mục 4
 3. python align_clean.py ...        → ra annotation_sheet.xlsx                 → mục 5
 4. Đọc align_report.md, sửa chỗ ghép sai                                       → mục 5
 5. (Tuỳ chọn) Chạy steps\step6c_qa_pronouns.py --unlabeled soát lỗi thô        → mục 5
 6. Gán nhãn: chạy auto_label.py (LLM 2 lượt) + --merge-llm hoặc gán tay        → mục 6
 7. Gợi ý rule mới bằng suggest_pronoun_rules.py & QA bằng step6c_qa_pronouns.py → mục 6-7
 8. python stage1.py prepare --dry-run, rồi chạy thật                           → mục 7
 9. Xử lý rule xưng hô còn thiếu (nếu còn), chạy lại prepare                    → mục 7
10. python stage1.py export --dry-run, rồi chạy thật                            → mục 8
11. Upload drive_bundle lên Google Drive → Stage 2                              → mục 9
```

Làm theo **từng đợt nhỏ** (ví dụ 1–2 chương một lần, xem mục 10) thay vì cả 8 chương cùng lúc.

---

## 2. Cấu trúc thư mục & chuẩn bị môi trường

Thư mục code Stage 1 (`src\PREPARE_DATA_TRAIN\`) đã được phân chia gọn thành 2 tầng:

```
src\PREPARE_DATA_TRAIN\
├─ check_chapter_files.py        # [Bước 0] Kiểm tra & chuẩn hóa 2 file .txt (EN, VI)
├─ extract_seed.py               # [Bước 0] Tự động tìm nhân vật / nhóm / thuật ngữ mới cho seed\
├─ align_clean.py                # [Tầng 1] Ghép EN–VI, đoán nhãn nền -> annotation_sheet.xlsx
├─ auto_label.py                 # [Tầng 2] LLM gán nhãn 2 lượt (llm_*) & gộp sang cột chính (--merge-llm)
├─ suggest_pronoun_rules.py      # [Seed]   Tự động gom & gợi ý rule mới cho pronoun_rules.csv
├─ stage1.py                     # [Chính]  Lệnh điều phối 12 bước (prepare, export, all)
├─ stage1_config.json            # Cấu hình đường dẫn mặc định cho stage1.py
├─ STAGE1_RUNBOOK.md             # Checklist 9 bước chạy Stage 1 từ A–Z
├─ prompt_template.py            # Mẫu prompt v2 dùng chung cho train và dịch (bản đồng bộ từ src/shared)
├─ README.md                     # Tài liệu hướng dẫn tổng quan này
├─ AI_SEED_AND_LABEL_GUIDE.md    # Hướng dẫn chi tiết luồng AI gán nhãn & QA đại từ
├─ steps\                        # Package chứa 12 bước lõi (import chuẩn: from steps.stepX import ...)
│   ├─ __init__.py
│   ├─ step1_read_excel.py       # Đọc & kiểm tra hợp lệ annotation_sheet.xlsx
│   ├─ step2_check_db.py         # Kết nối & kiểm tra bảng SQL Server
│   ├─ step3_import_db.py        # Nạp đoạn văn & nhãn vào ChapterParagraphs
│   ├─ step4_seed_lookup.py      # Nạp characters.csv, glossary.csv, style_guide.txt vào DB
│   ├─ step5_pronoun_rules.py    # Nạp pronoun_rules.csv vào DB
│   ├─ step6_resolve_rules.py    # Giải quyết rule xưng hô cho từng đoạn
│   ├─ step6b_show_missing.py    # Hiển thị nguyên văn các đoạn chưa có rule trong DB
│   ├─ step6c_qa_pronouns.py     # QA đại từ ngược chiều (labeled) & soát thô (--unlabeled)
│   ├─ step7_chunking.py         # Chia chunk theo cảnh và độ dài
│   ├─ step8_scenes.py           # Tạo khung cảnh (ChapterScenes) từ scene_break
│   ├─ step9_context.py          # Dựng prompt kiểu có nhãn (labeled)
│   ├─ step10_unlabeled.py       # Dựng prompt kiểu không nhãn (unlabeled)
│   ├─ step11_prev_examples.py   # Gắn ngữ cảnh đoạn trước (prev) & ví dụ tương tự (examples)
│   ├─ step12_export.py          # Xuất train.jsonl, val.jsonl, val_labeled.jsonl & drive_bundle\
│   └─ stage1_12_buoc.md         # Thiết kế chi tiết 12 bước
├─ legacy\                       # Code pipeline cũ (lưu trữ)
└─ study\                        # Ghi chú nghiên cứu
```

| File / Thư mục | Vai trò |
|---|---|
| `check_chapter_files.py` | Kiểm tra nhanh 2 file `.txt` (EN, VI) trước khi ghép |
| `extract_seed.py` | Tự động tìm nhân vật / nhóm / thuật ngữ mới cho `seed\` |
| `align_clean.py` | Ghép bản gốc với bản dịch, tạo Excel gán nhãn (Tầng 1 rule-based) |
| `auto_label.py` | LLM gán nhãn gợi ý 2 lượt độc lập + chấm `resolve_rule` + gộp `--merge-llm` (Tầng 2) |
| `suggest_pronoun_rules.py` | Tự động gom & gợi ý dòng mới cho `pronoun_rules.csv` (`--offline` hoặc Gemini 1 request) |
| `stage1.py`, `stage1_config.json` | Lệnh chạy chính (`prepare`, `export`, `all`) |
| `steps\step6c_qa_pronouns.py` | Soát đại từ ngược chiều (`labeled`) và soát thô trước gán nhãn (`--unlabeled`) |
| `steps\step1_...py` → `step12_...py` | Các module package `steps` của 12 bước lõi (mọi script dùng chuẩn `from steps.stepX import ...`, có `pyrightconfig.json` ở gốc repo hỗ trợ IDE) |
| `prompt_template.py` | Mẫu prompt dùng chung cho train và dịch (đừng sửa nếu chưa định train lại) |

Cài thư viện (trong `.venv`):

```
pip install openpyxl pyodbc
pip install google-genai pydantic python-dotenv   # cần cho extract_seed.py và auto_label.py
pip install transformers                          # chỉ cần nếu muốn đo token (xem mục 8)
```

Nếu dùng `extract_seed.py` hoặc `auto_label.py` với Gemini API (khi chạy thật, không truyền `--offline` / `--dry-run`), thêm `GEMINI_API_KEY=...` vào file `.env` ở thư mục gốc repo.

Cấu hình `stage1_config.json` cạnh `stage1.py`. Khi có thêm Excel mới, **thêm vào danh sách `xlsx`**:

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

- `val`: phần dùng để kiểm tra, **không** đưa vào train. Xem mục 8.
- `tokenizer`: để trống (`null`) nếu chưa cài `transformers`.
- Đường dẫn trong JSON phải viết `\\` (hai dấu gạch chéo ngược).

Gợi ý cấu trúc thư mục dữ liệu:

```
data\
├─ transfer_and_annotation\
│   ├─ seed\                     characters.csv, glossary.csv, pronoun_rules.csv, style_guide.txt
│   └─ annotation_sheet_annotated.xlsx      (chương 1-2, đã xong)
├─ source_en\                    bản gốc
│   └─ chapter_3_4_en.txt
├─ target_vi\                    bản dịch
│   └─ chương_3_4_vi.txt
├─ export\                       train.jsonl, val.jsonl, val_labeled.jsonl, drive_bundle\
└─ out\                          kết quả của align_clean.py (annotation_sheet.xlsx, align_report.md, aligned_pairs.csv)
```

---

## 3. Chuẩn bị và kiểm tra 2 file `.txt` (`check_chapter_files.py`)

`align_clean.py` và `check_chapter_files.py` nhận biết chương bằng dòng tiêu đề:

| File | Dòng tiêu đề chương | Ví dụ |
|---|---|---|
| Bản gốc | `Chapter <số>: <tiêu đề>` (sau số phải có `:` hoặc `.` hoặc `-`; hỗ trợ cả dạng bọc `#` như `##### ... #####`) | `Chapter 3: The Long Run` hoặc `##### Chapter 3: The First Injury and Collaborator #####` |
| Bản dịch | `Chương <số>: <tiêu đề>` (hỗ trợ cả dạng bọc `#`) | `Chương 3: Cuộc chạy dài` |

Các quy ước còn lại:

- Lưu file dạng **UTF-8**.
- Đoạn văn **cách nhau bằng một dòng trống**. Xuống dòng đơn trong cùng một đoạn sẽ được nối lại.
- Dòng chỉ gồm `* * *` (hoặc `---`) báo **ngắt cảnh** và sẽ tự thành `scene_break = Y` ở đoạn kế tiếp.
- Số chương trong hai file phải khớp nhau. Chương có trong bản gốc mà thiếu trong bản dịch sẽ được ghi vào báo cáo.
- Nếu tiêu đề viết sai định dạng, script sẽ coi mọi thứ là "trước chương đầu" và bỏ qua, nên `annotation_sheet.xlsx` sẽ rỗng.

**Chữ dính do copy từ Wattpad** (ví dụ `andthis`, `eventhe`): `align_clean.py` không sửa. Nên sửa ngay trong cột `source_en` của Excel (chỉ sửa chữ, không thêm/xóa dòng).

### Chạy kiểm tra trước khi ghép

```powershell
cd E:\app\translation_language_novel_context\src\PREPARE_DATA_TRAIN
python check_chapter_files.py `
  --en E:\app\translation_language_novel_context\data\source_en\chapter_3_4_en.txt `
  --vi E:\app\translation_language_novel_context\data\target_vi\chuong_3_4_vi.txt
```

Script này **chỉ đọc**, không đụng DB và không ghi file, giúp kiểm tra nhanh trước khi chạy `align_clean.py`:
- Bảng số đoạn EN vs VI, độ lệch từng chương, số dấu ngắt cảnh `* * *` ở mỗi bên.
- Các **LỖI** phải sửa trước (file không phải UTF-8, không thấy tiêu đề chương, chương chỉ có ở 1 file).
- Các **CẢNH BÁO** nên xem (chương nhảy cóc, lệch số đoạn > 3%, dòng nghi là rác/URL/ghi chú tác giả Wattpad, số đoạn ngoặc kép không cân).

---

## 4. Cập nhật seed trước khi gán nhãn (`extract_seed.py`)

Các chương mới thường có nhân vật, thuật ngữ, quan hệ xưng hô mới. Cập nhật **trước** khi chạy `align_clean.py` vì danh sách nhân vật trong DB / `characters.csv` được dùng để tạo dropdown và đoán nhãn trong Excel.

### Tự động phát hiện nhân vật & thuật ngữ mới (`extract_seed.py`)

Script đọc sẵn `characters.csv` và `glossary.csv` để **che các tên đã biết**, chỉ lọc các đoạn có cụm viết hoa lạ (tiết kiệm ~90%+ token so với gửi cả chương), rồi dùng Gemini trả về đúng cấu trúc cột của CSV:

```powershell
cd E:\app\translation_language_novel_context\src\PREPARE_DATA_TRAIN

# 1a. Chạy thử với Gemini (chỉ in kết quả xem trước, CHƯA ghi file CSV)
python extract_seed.py `
  --en E:\app\translation_language_novel_context\data\source_en\chapter_3_4_en.txt `
  --vi E:\app\translation_language_novel_context\data\target_vi\chuong_3_4_vi.txt `
  --seed-dir E:\app\translation_language_novel_context\data\transfer_and_annotation\seed `
  --with-glossary

# 1b. Hoặc chạy 100% offline không cần API key (chỉ liệt kê ứng viên để tự chọn)
python extract_seed.py `
  --en E:\app\translation_language_novel_context\data\source_en\chapter_3_4_en.txt `
  --seed-dir E:\app\translation_language_novel_context\data\transfer_and_annotation\seed `
  --with-glossary --offline

# 2. Khi thấy danh sách gợi ý đã ổn, thêm --apply để nối vào characters.csv / glossary.csv
python extract_seed.py `
  --en E:\app\translation_language_novel_context\data\source_en\chapter_3_4_en.txt `
  --vi E:\app\translation_language_novel_context\data\target_vi\chuong_3_4_vi.txt `
  --seed-dir E:\app\translation_language_novel_context\data\transfer_and_annotation\seed `
  --with-glossary --apply
```

Lưu ý khi dùng `extract_seed.py`:
- Luôn chạy không có `--apply` trước để xem lại. Khi chạy `--apply`, file cũ được sao lưu `*.bak`; các mục chắc chắn (tên có trong text, nhóm đủ thành viên) được nối vào `characters.csv` / `glossary.csv`, còn mục gợi ý chưa chắc chắn (như nhân vật ẩn danh `Prefect Team Head`) sẽ tách ra `characters_review.csv` / `glossary_review.csv` kèm cột `reason` để bạn tự duyệt chuyển sang file chính nếu muốn.
- Chạy thử với model nhẹ/nhanh hơn bằng `--model gemini-3.1-flash-lite` (xem chi tiết tại `AI_SEED_AND_LABEL_GUIDE.md`).
- Với Stage 3 (chỉ có bản gốc EN, chưa có bản dịch), bỏ tham số `--vi`, script vẫn chạy bình thường.
- Nên điền ngắn gọn cột `description` (ngoại hình, vai trò, câu cửa miệng) trong `characters.csv` cho các nhân vật mới: cột này **không** vào prompt train (`step9_context.py`), chỉ dùng hỗ trợ LLM gán nhãn chính xác hơn.

### Quy ước các file trong `seed\`

Tất cả file nằm trong thư mục `seed\`, lưu dạng **CSV UTF-8**. Tên nhân vật phải **giống hệt nhau** ở mọi nơi (Excel, `characters.csv`, `pronoun_rules.csv`).

**`characters.csv`**: `name, kind, gender, display_vi, third_person, speech_style, aliases, description`
- `kind`: `person` (người), `group` (nhóm — tên thành viên được `canon_char_label` chuẩn hóa theo thứ tự chữ cái, vd `Arona, Plana`, `Saori, Wakamo`; hoặc nhóm chung `Group`, `Crowd`), `narrator`.
- `gender`: `male` hoặc `female`, để trống nếu chưa rõ (hiện trong prompt là `?`).
- `third_person`: cách người dẫn truyện gọi nhân vật (ví dụ Sensei là `anh / anh ta`).
- `aliases`: tên gọi khác / biệt danh, phân cách bằng `|` (vd `Prefect Team Head`, `Rikuha Aru`, `Takanashi Hoshino`) để `extract_seed.py` và `auto_label.py` nhận ra và quy về tên chính `name`.

**`glossary.csv`**: `source, target, type, do_not_translate, variants, note`
- `do_not_translate = 1` nghĩa là giữ nguyên (ví dụ `Schale`). `variants` là các biến thể viết sai cần nhận ra, ngăn cách bằng `|`.

**`pronoun_rules.csv`**: `speaker, listener, mode, state, self, address, refer, start_chapter, start_para, end_chapter, end_para, confirmed, note`
- Mỗi dòng nói: khi `speaker` nói với `listener` (ở `mode`, `state`) thì tự xưng là `self`, gọi người nghe là `address`, nhắc đến người nghe là `refer`.
- `state = *` là mặc định cho mọi trạng thái; state cụ thể (ví dụ `hostile`) là ngoại lệ và được ưu tiên.
- `listener` để trống nghĩa là độc thoại hoặc không rõ người nghe.
- `confirmed = Y` mới được dùng; dòng chưa duyệt vẫn được lưu nhưng bị bỏ qua.
- **Xưng hô thay đổi theo diễn biến truyện:** dùng `start_chapter/start_para` và `end_chapter/end_para` để giới hạn thời gian hiệu lực. Vị trí kết thúc là **vị trí đầu tiên KHÔNG còn hiệu lực**. Ví dụ rule hiệu lực đến hết chương 4: `end_chapter = 5`, `end_para` để trống. Hai rule đã duyệt cùng (speaker, listener, mode, state) không được chồng thời gian.
- Người nghe khớp chính xác: `Sensei → Arona` không áp dụng cho `Sensei → Arona, Plana`, nên nhóm cần dòng riêng.

Không bắt buộc phải thêm rule cho mọi cặp ngay. Bước `prepare` sẽ liệt kê các tổ hợp còn thiếu (mục 7), và chỉ những tổ hợp mà bản dịch thực sự dùng đại từ xưng hô mới cần rule.

---

## 5. Ghép bản gốc với bản dịch (`align_clean.py`)

`align_clean.py` dùng chung `MODES`, `STATES` từ `step1_read_excel.py` và `BOOK_KEY` từ `step3_import_db.py`. Danh sách nhân vật (`KNOWN_CHARS`, `GROUPS`) hỗ trợ 3 chế độ:

```powershell
cd E:\app\translation_language_novel_context\src\PREPARE_DATA_TRAIN

# Cách 1 (mặc định): đọc nhân vật từ SQL Server (dùng khi đã nạp seed lên DB trước)
python align_clean.py `
  --source E:\app\translation_language_novel_context\data\source_en\chapter_3_4_en.txt `
  --target E:\app\translation_language_novel_context\data\target_vi\chuong_3_4_vi.txt `
  --out E:\app\translation_language_novel_context\data\chapters_3_4\out

# Cách 2: đọc từ SQL Server và gộp thêm nhân vật mới từ characters.csv
python align_clean.py `
  --source E:\app\translation_language_novel_context\data\source_en\chapter_3_4_en.txt `
  --target E:\app\translation_language_novel_context\data\target_vi\chuong_3_4_vi.txt `
  --chars-csv E:\app\translation_language_novel_context\data\transfer_and_annotation\seed\characters.csv `
  --out E:\app\translation_language_novel_context\data\chapters_3_4\out

# Cách 3: bỏ qua SQL Server, chỉ đọc từ characters.csv
python align_clean.py `
  --no-db `
  --source E:\app\translation_language_novel_context\data\source_en\chapter_3_4_en.txt `
  --target E:\app\translation_language_novel_context\data\target_vi\chuong_3_4_vi.txt `
  --chars-csv E:\app\translation_language_novel_context\data\transfer_and_annotation\seed\characters.csv `
  --out E:\app\translation_language_novel_context\data\chapters_3_4\out
```

*(Nếu mới thêm nhân vật vào `characters.csv` mà chưa nạp lên DB bằng `step4_seed_lookup.py` hoặc `stage1.py prepare`, nhớ truyền `--chars-csv` như Cách 2 hoặc Cách 3 để dropdown Excel có đủ nhân vật mới.)*

Kết quả trong `--out`:

| File | Nội dung |
|---|---|
| `annotation_sheet.xlsx` | Bảng gán nhãn (sheet `Annotate`, kèm `Hướng dẫn` và `Lists` cho dropdown) |
| `align_report.md` | Báo cáo những chỗ cần xem lại |
| `aligned_pairs.csv` | Bản CSV các cặp đã ghép (để tham khảo) |

**Cảnh báo bình thường:** dòng `CẢNH BÁO: không thấy đoạn bắt đầu 'Bên trong một chiếc taxi' ...` có thể xuất hiện. Đó là đoạn cắt phần mở đầu riêng của chương 1, bỏ qua cho các chương khác.

**Đọc `align_report.md`** (mỗi mục là một loại việc cần xem):

| Mục trong báo cáo | Ý nghĩa | Việc cần làm |
|---|---|---|
| Chương/đoạn không ghép được | Bản dịch có đoạn thừa hoặc chương thiếu | Sửa trong file `.txt` rồi chạy lại, hoặc xử lý trong Excel |
| Đoạn gốc không có bản dịch | Cột `target_vi` trống | Điền bản dịch trong Excel. Nếu bỏ trống, các chunk chứa đoạn này **bị bỏ khỏi dữ liệu train** |
| Ghép độ tin cậy thấp (`low`) | Có thể ghép nhầm đoạn | Đối chiếu EN và VI trong Excel, sửa ô `target_vi` nếu sai |
| Cảnh báo cần sửa tay | Dấu ngoặc kép không cân, hoặc từ cần xem (`ông`, `bạn`) | Xem mục dưới |
| Dòng ghi `(gộp với đoạn trên)` | Hai đoạn gốc cùng ứng với một đoạn dịch | Chunk chứa dòng này bị bỏ khỏi train (báo là "đoạn dịch bị gộp" ở bước export). Chấp nhận mất, hoặc tách bản dịch cho từng đoạn |

Về các từ cần kiểm tra trong bản dịch (đã chốt trong quy ước):
- `ông` → `anh` khi nói về Sensei.
- `bạn` → xem lại, Plana/Arona nói với Sensei dùng `thầy`.

Script cũng tự sửa vài lỗi quen thuộc (`Shcale` → `Schale`, `Hội đồng học sinh` → `Hội Học Sinh`, `Huff... Huff...` → `Hộc...Hộc...`), đổi dấu `"` thẳng thành `“ ”`, và ở phần đoán nhãn nền (`guess_labels`) tự xóa lịch sử hội thoại khi qua `scene_break` cùng lọc lỗi gọi tên `Sensei` ở ngôi thứ ba.

### Kiểm tra nhanh đại từ & lỗi tên bằng `steps\step6c_qa_pronouns.py`
- **Trước khi gán nhãn xong (không cần nhãn):** rà đại từ bất thường (so với hợp rule của các nhân vật có mặt trong chương) và tên sai chính tả (`Sensi`...):
  ```powershell
  python steps\step6c_qa_pronouns.py --unlabeled `
    --xlsx E:\app\translation_language_novel_context\data\chapters_3_4\out\annotation_sheet.xlsx `
    --seed E:\app\translation_language_novel_context\data\transfer_and_annotation\seed
  ```
- **Sau khi gán nhãn xong (kiểm tra ngược chiều bản dịch gold):**
  ```powershell
  python steps\step6c_qa_pronouns.py `
    --xlsx E:\app\translation_language_novel_context\data\chapters_3_4\out\annotation_sheet.xlsx `
    --seed E:\app\translation_language_novel_context\data\transfer_and_annotation\seed
  ```

---

## 6. Gán nhãn trong Excel (Stage 1.5)

Mở `annotation_sheet.xlsx`, làm việc ở sheet **Annotate**. Cột `mode`, `speaker`, `listener`, `state` được **đoán tự động và tô vàng**, bạn chỉ kiểm tra và sửa.

*(Tuỳ chọn — Tầng 2 LLM)* Nếu sau thử nghiệm Stage 2 bạn thấy kiểu `labeled` có ích và muốn AI gợi ý thêm cho Ch.3–10, có thể chạy `auto_label.py` (chi tiết quy trình 2 lượt độc lập, tô màu xanh/cam theo hệ quả đại từ, chống automation bias và cách đo trên Ch.3 nằm ở `AI_SEED_AND_LABEL_GUIDE.md`). `auto_label.py` chỉ ghi vào các cột riêng `llm_*`, `qa_flag`, `confirmed_llm`, không đụng cột chính hay dòng đã `confirmed = Y`; khi duyệt xong chỉ cần đánh `Y` ở cột `confirmed_llm` (lúc đóng Excel) rồi chạy `python auto_label.py --xlsx ... --seed ... --merge-llm` để gộp sang `mode/speaker/listener/state` và `confirmed = Y`.

| Cột | Điền gì |
|---|---|
| `mode` | `speech` (lời nói), `thought` (suy nghĩ), `narration` (lời dẫn), `system` (tin nhắn hệ thống), `sfx` (tiếng động) |
| `speaker` | Người nói/nghĩ. Lời dẫn là `Narrator`. `speech` và `thought` **bắt buộc có speaker**. Suy nghĩ mặc định là `Sensei` |
| `listener` | Nói với ai. Để trống nếu độc thoại, lời dẫn, tiếng động. Nhóm chọn đúng tên trong dropdown (`Arona, Plana`, không phải `Arona\|Plana` như sheet Hướng dẫn ghi) |
| `state` | Một trong 20 trạng thái: `normal, worried, hostile, sarcastic, panic, regret, pleading, joking, serious, sad, tired, happy, suffer, chill, confused, angry, uncomfortable, recall, imagine, write`. Mặc định `normal` (nếu `recall`/`imagine` dùng ở `speech`/`thought`; `write` dùng kèm `mode = system`) |
| `confirmed` | Gõ `Y` khi đã kiểm tra dòng đó. **Mọi dòng được nạp đều phải có `Y`** |
| `scene_break` | `Y` ở đoạn **đầu tiên** của cảnh mới (đã tự điền nếu bản gốc có `* * *`) |
| `note` | Ghi chú tự do |

Không sửa: `chapter`, `para`. Cột `source_en` chỉ sửa chính tả, không thêm, xóa hay đổi thứ tự dòng.

**Mẹo để gán nhãn nhanh hơn:**
- Lọc theo `mode` (bộ lọc có sẵn ở hàng đầu). Ở chương 1–2, khoảng 60% đoạn là `speech`/`thought` (cần chú ý), khoảng 40% là lời dẫn, tiếng động, hệ thống (gần như tự điền đúng).
- Xem lướt lời dẫn rồi gõ `Y` hàng loạt; dành thời gian cho thoại.
- `state` chỉ cần chính xác ở những state có rule xưng hô riêng (hiện là `hostile`, `panic`); các state còn lại chỉ để mô tả cảm xúc.
- Làm **theo từng chương** và lưu thường xuyên. Có thể để chương chưa xong nằm nguyên trong file, vì `--chapters` (mục 7) cho phép chỉ nạp các chương đã xong.

---

## 7. Nạp vào DB: `stage1.py prepare`

```
cd E:\app\translation_language_novel_context\src\PREPARE_DATA_TRAIN
python stage1.py prepare --chapters 3 --dry-run     # chạy thử, DB không đổi
python stage1.py prepare --chapters 3               # chạy thật
```

- `--chapters 3-4,7` chỉ nạp các chương này từ Excel (bỏ qua chương chưa gán nhãn xong). Bỏ tham số này thì nạp mọi chương trong các file Excel ở `xlsx`.
- Chạy lại bao nhiêu lần cũng được: dòng không đổi sẽ ghi `không đổi`, sửa Excel thì ghi `cập nhật`.
- Cả lệnh chạy trong **một giao dịch**: lỗi ở đâu thì hủy toàn bộ.

Cách đọc kết quả:

| Dòng | Ý nghĩa | Khi nào cần làm gì |
|---|---|---|
| `[1/7] Excel: N đoạn...` | Kiểm tra nhãn trong Excel | Nếu báo lỗi, các dòng lỗi kèm tên file và **số dòng Excel**: sửa rồi chạy lại. Các lỗi thường gặp: `speech mà thiếu speaker`, `chưa confirmed = Y`, `state '...' không hợp lệ`, `trùng (chương, đoạn)` |
| `[2/7] DB: ...` | Kiểm tra bảng | Nếu thiếu bảng, chạy lại script `ContextTranslate_full.sql` |
| `[3/7] Đoạn/chương/nhân vật` | Số đoạn thêm/cập nhật/không đổi | `thêm mới` bằng số đoạn của chương là đúng |
| `[4/7] Seed ...` | Nạp `characters.csv`, `glossary.csv`, `style_guide.txt` | Dòng `! Có trong DB nhưng thiếu trong characters.csv: [...]` nghĩa là Excel có nhân vật chưa được khai báo (hoặc gõ sai tên): thêm vào `characters.csv` hoặc sửa tên trong Excel |
| `[5/7] Rule xưng hô` | Nạp `pronoun_rules.csv` | Lỗi `chưa có trong bảng Characters` là gõ sai tên; lỗi `rule chồng khoảng hiệu lực` là hai rule cùng khoá bị chồng thời gian |
| `[6/7] Cảnh` | Tạo khung cảnh từ `scene_break` | Dòng `!` (cảnh đã confirmed lệch biên) chỉ gặp ở chương 1–2, xem mục 11 |
| `[7/7] Rule bao phủ` | Số đoạn thoại chưa có rule và các tổ hợp thiếu | Chỉ là cảnh báo |

### Xử lý các tổ hợp "chưa có rule"

1. **Cách nhanh (tự động gợi ý):** chạy `suggest_pronoun_rules.py` trên Excel đã gán nhãn (xem trước bằng `--offline` hoặc Gemini 1 request, thêm `--apply` để nối bản nháp với `confirmed` để trống vào `pronoun_rules.csv`, rồi mở kiểm và gõ `Y`):
   ```powershell
   python suggest_pronoun_rules.py --xlsx E:\...\annotation_sheet.xlsx --seed E:\...\seed --chapters 3-4 --offline
   python suggest_pronoun_rules.py --xlsx E:\...\annotation_sheet.xlsx --seed E:\...\seed --chapters 3-4 --apply
   ```
2. Xem nguyên văn các đoạn thiếu trong DB: `python steps\step6b_show_missing.py` (in EN và VI của từng đoạn, nhóm theo tổ hợp).
3. Nếu bản dịch **có dùng đại từ xưng hô** (em, thầy, ngươi, ta...), thêm/duyệt dòng trong `pronoun_rules.csv` với `confirmed = Y`, rồi chạy lại `prepare`.
4. Nếu bản dịch **không có đại từ** (chỉ là "...", "KHÔNG!!!"), **không thêm rule**: thêm rule chỉ để hết cảnh báo là đặt đại từ mà bản dịch chưa hề dùng. Prompt thiếu dòng đó cũng không ảnh hưởng.
5. Nếu chưa chắc, để `confirmed` trống: rule vẫn được lưu nhưng chưa dùng.

Xem chi tiết một đoạn cụ thể: `python steps\step6_resolve_rules.py --explain <chương> <đoạn>`.

Với chương mới, **kiểm tra kỹ xem quan hệ xưng hô có đổi không** (truyện có những chỗ nhân vật đổi cách xưng hô theo diễn biến). Nếu đổi, thêm rule có `start_chapter/start_para` mới và đặt `end_...` cho rule cũ (mục 4).

---

## 8. Xuất dữ liệu: `stage1.py export`

```
python stage1.py export --dry-run
python stage1.py export
```

**Chọn phần val (`"val"` trong cấu hình hoặc `--val`).** Chia như sau:
- Với 10 chương, nên lấy **cả một chương làm val**, ví dụ `"val": "10"`, thay cho cảnh cuối chương 2 đã dùng khi mới có 2 chương. Có thể ghi nhiều phần: `"val": "2:78-,10"` hoặc `"val": "9,10"`.
- Giữ val **cố định** giữa các lần thử để so sánh được kết quả. Đổi val thì các số đo không còn so sánh được với lần trước.
- Phần val không bao giờ được dùng để train, và bản dịch của nó bị che khi dựng mẫu train.

Cách đọc báo cáo:

| Dòng | Ý nghĩa | Kết quả đúng |
|---|---|---|
| `[Kiểm tra]` | Kiểm tra chunk, rò nhãn trước khi xuất | `lỗi chunk/rò nhãn: 0`. Danh sách nhân vật "không nhận ra từ văn bản" chỉ để tham khảo |
| `Mẫu: train N, val M ...` | Số mẫu mỗi tập | `val` không nên quá ít (dưới 5 mẫu thì số đo nhiễu) |
| `Bỏ qua: ...` | Các chunk bị loại | `trùng` bình thường. `chưa confirmed`, `thiếu bản dịch`, `đoạn dịch bị gộp`: có dữ liệu bị mất, xem mục 5 |
| `KIỂM TRA: ... = 0 ... = 0` | Rò rỉ train/val | **Cả hai phải bằng 0**, nếu khác thì script dừng và không ghi file |
| `Độ dài ... số token ...` | Độ dài đo bằng tokenizer thật (cần `tokenizer` trong cấu hình) | Dùng để đặt `max_seq_length` ở Stage 2 |
| Khoá xưng hô chưa có rule | Tổ hợp thiếu rule trong các mẫu có nhãn | Xem mục 7 |

**Tham chiếu độ dài hiện tại** (chương 1–2): token lớn nhất là 1994 (train) và 2152 (val), mỗi token khoảng 3 ký tự. Khi thêm chương, đo lại: nếu số token lớn nhất vượt khoảng 2500 thì xem lại giới hạn chunk (`MAX_PARAS`, `MAX_CHARS` trong `step7_chunking.py`) hoặc `MAX_PRON_LINES` trong `step10_unlabeled.py`.

Kết quả được ghi vào `out_dir`: `train.jsonl`, `val.jsonl` (không nhãn, đúng điều kiện dịch chương mới), `val_labeled.jsonl`, `export_report.md`, và thư mục `drive_bundle\` (tự đóng gói kèm `prompt_template.py`, `pronoun_qa.py`, `train_utils.py`, `manifest.json`).

**Lưu phiên bản:** trước khi xuất lại, đổi tên thư mục `export` cũ (ví dụ `export_20261110`) nếu bạn còn cần dữ liệu cũ. `manifest.json` trong `drive_bundle` ghi mã băm của template và các file jsonl.

---

## 9. Sau khi xuất

1. Upload thư mục `drive_bundle` lên Google Drive.
2. Xem [Stage 2](../FINE_TUNE_MODEL/README.md) để chạy Gemma-4-E4B trên GPU và lưu adapter cùng kết quả val.
3. Nên làm thí nghiệm nhỏ so sánh `--styles both` vs `--styles unlabeled` trên Ch.1–2 trước khi quyết định có gán nhãn chi tiết toàn bộ Ch.3–10 hay không (xem hướng dẫn trong `AI_SEED_AND_LABEL_GUIDE.md`).

---

## 10. Khuyến nghị cho chương 3–10

Khối lượng gán nhãn là phần tốn thời gian nhất (chương 1–2 gồm 277 đoạn đã mất khá nhiều công). Với chương 3–10, khoảng 8 chương nữa, bạn nên:

1. **Làm thử 1–2 chương trước** (ví dụ chương 3–4), chạy `prepare` và `export` để thấy toàn bộ đường ống chạy đúng, rồi mới làm tiếp.
2. Xem số "đoạn thiếu bản dịch" và "ghép thấp" trong `align_report.md` của cả 8 chương **trước khi** gán nhãn, để biết chương nào cần dọn trước.
3. Nạp theo đợt bằng `--chapters` trong khi các chương còn lại đang gán nhãn dở.
4. Sau mỗi đợt, chạy `export` để xem số mẫu và token. Khi đủ dữ liệu, chọn val là chương cuối (mục 8) và chuyển sang Stage 2.
5. Với bản dịch gold, đọc lướt ở các đoạn có xưng hô (đặc biệt khi quan hệ nhân vật thay đổi), vì mô hình sẽ học đúng những gì có trong bản dịch.

---

## 11. Lỗi thường gặp

| Triệu chứng | Nguyên nhân thường gặp | Cách xử lý |
|---|---|---|
| `check_chapter_files.py` báo `không phải UTF-8` | File `.txt` lưu ở encoding khác (ANSI/UTF-16) | Mở lại bằng Notepad/VS Code và lưu dạng `UTF-8` |
| `extract_seed.py` báo `Thiếu GEMINI_API_KEY` | Chưa tạo `.env` ở gốc repo hoặc chưa điền key | Thêm `GEMINI_API_KEY=...` vào `.env`, hoặc chạy với `--offline` |
| `annotation_sheet.xlsx` rỗng hoặc thiếu chương | Tiêu đề chương sai định dạng (mục 3) | Chạy `check_chapter_files.py` kiểm tra, sửa tiêu đề rồi chạy lại `align_clean.py` |
| `Excel thiếu cột: [...]` | Sheet `Annotate` bị đổi tên cột hoặc xóa cột | Khôi phục đủ các cột `chapter, para, mode, speaker, listener, state, confirmed, scene_break, source_en, target_vi` |
| `Thiếu 'xlsx'` / `Thiếu 'seed_dir'` | Chưa điền `stage1_config.json` | Điền, hoặc truyền `--xlsx`, `--seed` |
| `Không thấy file: ...characters.csv` | Sai thư mục seed | Sửa `seed_dir` |
| `... cũng có trong <file khác>` | Hai file Excel cùng có (chương, đoạn) đó | Xóa các dòng trùng ở một file |
| `DB chưa đủ: thiếu bảng ...` | DB chưa tạo đủ bảng | Chạy `ContextTranslate_full.sql` |
| `! Có trong DB nhưng thiếu trong characters.csv` | Nhân vật mới hoặc gõ sai tên | Thêm vào `characters.csv` hoặc sửa tên trong Excel |
| `! PHIÊN BẢN: ...` | File `step9/10/11` của bạn thiếu bản vá | Dùng bản mới nhất của các file đó |
| `Bỏ qua: đoạn dịch bị gộp / thiếu bản dịch` | Chương có đoạn ghép chưa chuẩn | Xem `align_report.md` (mục 5) |
| `Dừng: ... rò nhãn / rò rỉ train/val` | Lỗi trong code hoặc dữ liệu | Không dùng kết quả; báo lại kèm toàn bộ thông báo |
| `Cần cài: pip install transformers` | Đặt `tokenizer` nhưng chưa cài | Cài, hoặc đặt `"tokenizer": null` |
| Đã đổi `scene_break` của chương 1–2 nhưng DB không cập nhật, có dòng `cảnh đã confirmed ... KHÔNG tự sửa` | Cảnh của chương 1–2 được đánh dấu `confirmed` từ trước | Trong SSMS chạy `UPDATE dbo.ChapterScenes SET ReviewStatus='suggested' WHERE ChapterId IN (SELECT ChapterId FROM dbo.Chapters WHERE ChapterNumber IN (1,2));` rồi `prepare` lại |
| Muốn xóa một nhân vật / thuật ngữ / rule đã nạp | Các bước nạp chỉ thêm và cập nhật, không xóa | Xóa trực tiếp trong DB (hoặc báo lại để viết công cụ) |

---

## 12. Đổi gì thì chạy lại gì

| Thay đổi | Chạy lại |
|---|---|
| Sửa nhãn hoặc bản dịch trong Excel | `stage1.py prepare` rồi `export` |
| Sửa `characters.csv` / `glossary.csv` / `style_guide.txt` / `pronoun_rules.csv` | `stage1.py prepare` rồi `export` |
| Đổi giới hạn chunk hoặc phần val | `stage1.py export` |
| Đổi `prompt_template.py` | `export`, rồi **train lại từ đầu** |
| Thêm chương mới | mục 1 (từ bước 1) |

---

## 13. Trạng thái hiện tại & lưu ý trước Stage 2–3

- **Dữ liệu Stage 1 (Chương 1–10) đã sẵn sàng qua Stage 2:** đủ 3 file Excel (Ch.1–2, Ch.3–4, Ch.5–10), `seed/` (kèm cột `aliases` và `canon_char_label`), QA đại từ (`steps\step6c_qa_pronouns.py`) và `stage1.py prepare` / `export`.
- **Stage 3 (dịch chương mới, không nhãn) chưa viết**; khi viết phải dùng lại đúng các hàm kiểu không nhãn ở `steps\step10_unlabeled.py` / `steps\step11_prev_examples.py` để khớp với lúc train.
- `<facts>` trong prompt luôn trống; `<scene>` hiện luôn là `-`.
- Chỉ hỗ trợ SQL Server.
- Danh sách chi tiết thiết kế 12 bước nằm ở [`steps\stage1_12_buoc.md`](steps/stage1_12_buoc.md).
