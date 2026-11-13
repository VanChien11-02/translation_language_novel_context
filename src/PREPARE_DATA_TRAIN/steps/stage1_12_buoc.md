# Stage 1 – Chuẩn bị dữ liệu train: 12 bước

Tài liệu này mô tả cách Stage 1 (chuẩn bị dữ liệu để fine-tune mô hình dịch Anh → Việt) được xây dựng lại thành 12 bước nhỏ, có thể chạy và kiểm tra riêng từng bước. Nội dung gồm: cách triển khai, lý do chia 12 bước, quan hệ với code cũ trong `stage_1.zip`, ưu nhược điểm và những điểm còn lỗi.

---

## 1. Tóm tắt trạng thái hiện tại

| Hạng mục | Kết quả / Trạng thái |
|---|---|
| Giai đoạn | **Đã hoàn tất Stage 1 cho Chương 1–10**, sẵn sàng cho Stage 2 (`01_train_qwen3_qlora.ipynb`) |
| Nguồn dữ liệu | 3 file Excel: Ch.1–2 (`annotation_sheet_annotated.xlsx`), Ch.3–4 (`chapters_3_4\out\annotation_sheet.xlsx`), Ch.5–10 (`chapters_5_10\out\annotation_sheet.xlsx`) |
| Công cụ hỗ trợ mới | `stage1.py`, `check_chapter_files.py`, `extract_seed.py`, `auto_label.py`, `suggest_pronoun_rules.py`, `steps\step6c_qa_pronouns.py` |
| Chuẩn hóa tên & nhãn | Hỗ trợ cột `aliases` trong `characters.csv`, `canon_char_label` (sắp xếp nhóm theo bảng chữ cái), `recall`/`imagine`/`write` chuẩn hóa theo Phương án A |
| Chia train/val mặc định | `"val": "10"` trong `stage1_config.json`, `styles: "both"`, `scope: "chapter"`, `tokenizer: "Qwen/Qwen3-4B"` |

Kết luận: Stage 1 đã hoàn chỉnh cho toàn bộ Chương 1–10. Chi tiết checklist 9 bước bổ sung chương mới xem tại `..\STAGE1_RUNBOOK.md`.

---

## 1b. Chạy nhanh: `stage1.py` (thay vì chạy 12 bước)

12 bước giúp hiểu và gỡ lỗi từng phần, nhưng chạy tay cả 12 lệnh thì tốn thời gian. File điều phối `stage1.py` gọi lại các file `step1..step12` (giữ nguyên, dùng như thư viện) nên chỉ cần 1-2 lệnh:

| Lệnh | Gồm các bước | Việc làm |
|---|---|---|
| `python stage1.py prepare` | 1–6, 8 | Kiểm tra Excel → kiểm tra DB → nạp đoạn/chương/nhân vật → seed (nhân vật, thuật ngữ, style guide) → rule xưng hô → khung cảnh → báo cáo rule còn thiếu. **Một giao dịch duy nhất**: lỗi ở đâu thì hủy toàn bộ |
| `python stage1.py export` | 7, 9–12 | Kiểm tra chunk và rò nhãn → xuất `train.jsonl`, `val.jsonl`, `val_labeled.jsonl`, `drive_bundle`. Dừng nếu phát hiện rò rỉ train/val |
| `python stage1.py all` | tất cả | `prepare` rồi `export` |

- Đường dẫn và tuỳ chọn đọc từ `stage1_config.json` đặt cạnh `stage1.py`; tham số dòng lệnh ghi đè.
- `--dry-run`: chạy thử, không lưu DB, không ghi file (với `all`, chỉ chạy phần `prepare` vì DB chưa được lưu).
- Khi khởi động `export`, script kiểm tra các file step 9/10/11 có đủ bản vá không và cảnh báo nếu thiếu.
- Các file `step*.py` vẫn dùng riêng được để gỡ lỗi (`--show`, `--explain`, `--stats`, `step6b_show_missing.py`).
- Những việc vẫn cần người quyết định, không tự động hóa: nội dung CSV seed, rule xưng hô cho các tổ hợp còn thiếu, chọn `--val`, sửa bản dịch gold.

---

## 2. Luồng tổng thể

```
bản gốc EN + bản dịch VI
        │  align_clean.py  (code cũ, không thay)
        ▼
Excel gán nhãn (277 đoạn)  ──►  [1] đọc + kiểm tra nhãn
                                  │
SQL Server (ContextTranslate) ◄───┤ [2] kiểm tra DB   [3] nạp đoạn/chương/nhân vật
        ▲                          │
        │   CSV tra cứu ─────────► [4] nhân vật + thuật ngữ + style guide
        │                          [5] quy tắc xưng hô
        │                          [6] kiểm tra rule bao phủ (6b: xem văn bản đoạn thiếu)
        │                          [8] cảnh (ChapterScenes)
        ▼
   cắt chunk [7] ─► dựng ngữ cảnh [9] ─► kiểu không nhãn [10] ─► prev + examples [11]
                                                              │
                                                              ▼
                                              [12] train.jsonl / val.jsonl / val_labeled.jsonl
                                                   + drive_bundle (lên Google Drive cho Stage 2)
```

---

## 3. Chi tiết 12 bước

Mỗi bước là một file `stepN_*.py` đặt trong package `steps/` (`src/PREPARE_DATA_TRAIN/steps/`). Các script ngoài và chính các bước trong `steps/` import thống nhất theo chuẩn `from steps.stepX import ...` (cần chạy lệnh từ `src/PREPARE_DATA_TRAIN/`, và `pyrightconfig.json` giúp VS Code/Pylance nhận diện sạch). Mọi bước ghi DB đều có `--dry-run` (chạy thử rồi hủy) và chạy lại không nhân đôi dữ liệu.

### Bước 1 – Đọc Excel và kiểm tra nhãn (`step1_read_excel.py`)
- **Việc làm:** đọc sheet `Annotate`, chuẩn hóa tên nhóm qua `canon_char_label`, kiểm tra trùng (chương, đoạn), `mode` (`MODES`), `speaker` (bắt buộc với speech/thought), `state` (`STATES` gồm 20 trạng thái, có `uncomfortable`, `recall`, `imagine`, `write`), `confirmed = Y`, có `source_en`.
- **Không đụng DB.** Dùng để bắt lỗi nhãn sớm với số dòng Excel cụ thể.
- **Lệnh:** `python steps\step1_read_excel.py annotation_sheet_annotated.xlsx`

### Bước 2 – Kiểm tra kết nối và bảng (`step2_check_db.py`)
- Kết nối SQL Server bằng `pyodbc`, kiểm tra các bảng/cột Stage 1 cần. Cung cấp `get_conn()` cho các bước sau.
- **Lệnh:** `python step2_check_db.py`

### Bước 3 – Nạp Excel vào DB (`step3_import_db.py`)
- Thứ tự: `Books` → `Chapters` → `Characters` → `ChapterParagraphs` (do khoá ngoại).
- Nhãn có dấu phẩy (`Arona, Plana`) thành nhân vật nhóm; `Group`/`Crowd` là nhóm chung; `Narrator` là người dẫn truyện.
- Mỗi đoạn nhận diện bằng (sách, chương, số đoạn). Chưa có thì thêm, khác thì cập nhật, giống thì bỏ qua.
- **Lệnh:** `python step3_import_db.py <xlsx> [--dry-run]`

### Bước 4 – Dữ liệu tra cứu (`step4_seed_lookup.py`)
- `characters.csv` → `Characters` (giới tính, cách gọi ngôi 3, phong cách nói); `glossary.csv` → `GlossaryTerms`; `style_guide.txt` → `Books.StyleGuide`.
- **Lệnh:** `python step4_seed_lookup.py <thư mục seed> [--dry-run]`

### Bước 5 – Quy tắc xưng hô (`step5_pronoun_rules.py`)
- `pronoun_rules.csv` → `PronounRules`. Khoá của rule: **speaker + listener + mode + state**; `state = *` là mặc định, state cụ thể là ngoại lệ.
- Kiểm tra trước khi ghi: rule chồng khoảng hiệu lực, tên nhân vật không có trong DB.
- **Điểm kỹ thuật quan trọng:** listener trống phải so sánh bằng `IS NULL` (so với `= NULL` luôn sai, sẽ nhân đôi rule mỗi lần chạy).
- **Lệnh:** `python step5_pronoun_rules.py <thư mục seed> [--dry-run]`

### Bước 6 và 6b – Tra rule cho từng đoạn (`step6_resolve_rules.py`, `step6b_show_missing.py`)
- `resolve_rule`: thử state của đoạn, không có thì thử `*`; người nghe phải khớp chính xác.
- Báo cáo số đoạn đã/chưa có rule, xuất `missing_rules.csv` gợi ý. `--explain CH PARA` giải thích một đoạn. 6b in nguyên văn EN + VI của các đoạn thiếu rule.
- **Kết quả đáng nhớ:** 164 đoạn cần rule, 154 có, 10 thiếu. Xem văn bản thì thấy hầu hết đoạn thiếu **không chứa đại từ xưng hô** nên không cần thêm rule.
- **Lệnh:** `python step6_resolve_rules.py` · `python step6_resolve_rules.py --explain 2 15` · `python step6b_show_missing.py`

### Bước 7 – Cắt chunk (`step7_chunking.py`)
- Hai tầng: (1) cắt chương thành **cảnh** theo `scene_break`, chunk không vắt qua cảnh; (2) trong mỗi cảnh gom đoạn tới 14 đoạn hoặc 1800 ký tự.
- `--offset N` lệch biên chunk để tăng dữ liệu; mẩu đầu cảnh ngắn hơn 150 ký tự (`MIN_HEAD_CHARS`) thì không tách.
- Tự kiểm tra: không mất/trùng đoạn, không vắt qua cảnh, không vượt giới hạn.
- **Lệnh:** `python step7_chunking.py [--chapter 2] [--show 2 3] [--offset 2]`

### Bước 8 – Cảnh (`step8_scenes.py`)
- `scaffold` tạo khung cảnh từ `scene_break` và xuất `scenes_to_fill.csv`; `load` nạp bản đã điền; `show` xem.
- Hiện 4 cảnh (chương 1: 1; chương 2: 3), **để trống** địa điểm/thời gian/cảm xúc nên khối `<scene>` luôn là `-`.
- **Lệnh:** `python step8_scenes.py scaffold|load <csv>|show`

### Bước 9 – Dựng ngữ cảnh và prompt (`step9_context.py`)
- Prompt gồm: `<style_guide>`, `<scene>`, `<characters>`, `<pronouns>`, `<glossary>`, `<facts>`, `<source>`. Mỗi khối chỉ chứa thứ liên quan chunk (nhân vật có mặt, thuật ngữ xuất hiện).
- Dòng xưng hô cho rule không có người nghe hiện `(không rõ người nghe)` thay cho dấu `*` mơ hồ.
- **Lệnh:** `python step9_context.py --show 2 4 [--target]` · `--stats`

### Bước 10 – Kiểu prompt không nhãn (`step10_unlabeled.py`)
- Mô phỏng đúng Stage 3 (chương mới, không gán nhãn): không dùng speaker/listener/mode/state/scene_break. Nhân vật có mặt được nhận ra **chỉ từ văn bản**.
- `--scope chunk|prev|chapter` chọn nhận ra ai bằng tên trong chunk, chunk trước, hay cả chương. Đã chọn **`chapter`** (xóa gần hết nhân vật "ẩn", prompt dài thêm khoảng 25%).
- Có phép kiểm tra **không rò nhãn** (xóa hết nhãn rồi dựng lại, prompt phải giống hệt) và sắp xếp dòng xưng hô theo mức liên quan để nếu phải cắt (tối đa 16 dòng) thì cắt dòng ít liên quan trước.
- **Lệnh:** `python step10_unlabeled.py --compare 2 4 --scope chapter` · `--stats`

### Bước 11 – `<prev>` và `<examples>` (`step11_prev_examples.py`)
- `<prev>`: 2 đoạn ngay trước chunk (EN + VI) để giữ mạch văn.
- `<examples>`: tối đa 2 câu thoại đã duyệt, dài 15–300 ký tự, **nằm trước chunk ít nhất 2 đoạn**. Kiểu có nhãn chọn theo (người nói, người nghe, state); kiểu không nhãn chọn theo nhân vật có mặt.
- Quy tắc an toàn: không bao giờ lấy từ phía sau chunk (tránh lộ đáp án).
- **Lệnh:** `python step11_prev_examples.py --show 2 4 [--unlabeled] [--target]` · `--stats`

### Bước 12 – Xuất dữ liệu (`step12_export.py`)
- Chia train/val theo `--val` (mặc định `2:78-`). Bản dịch của đoạn val bị "che" khi dựng mẫu train nên không thể lọt vào `<prev>`/`<examples>`.
- Mỗi chunk train xuất ở cả hai kiểu (có nhãn và không nhãn); kiểu không nhãn cắt chunk bỏ qua `scene_break`. Lệch biên 0/2/4 đoạn, thêm chunk ngắn (≤5 đoạn / 700 ký tự); `<prev>` ở 70% mẫu train, `<examples>` ở 50%; mẫu val luôn đủ.
- Đầu ra: `train.jsonl`, `val.jsonl` (không nhãn, đúng điều kiện Stage 3), `val_labeled.jsonl`, `export_report.md`, thư mục `drive_bundle` (gồm các file jsonl, `prompt_template.py`, `manifest.json` có mã băm).
- **Lệnh:** `python step12_export.py --out <thư mục> [--dry-run] [--tokenizer Qwen/Qwen3-4B]`

---

## 4. Vì sao chia thành 12 bước

1. **Yêu cầu ban đầu:** code gốc (`ctx.py`, 1260 dòng) quá khó đọc, bạn muốn hiểu và kiểm tra từng bước nhỏ.
2. **Mỗi bước = một khái niệm + một phép kiểm tra + một bất biến.** Nếu bước N sai thì dừng ở N, không phải gỡ lỗi cả đường ống.
3. **Dữ liệu thật lộ vấn đề sớm.** Hầu hết sửa đổi trong quá trình này đến từ việc nhìn kết quả thật của từng bước:
   - Bước 5: bẫy `NULL` làm nhân đôi rule khi listener trống.
   - Bước 6/6b: phần lớn "thiếu rule" thực ra là đoạn không có đại từ, không nên bịa rule.
   - Bước 6b: phát hiện đoạn 1:71 dịch `Why?` thành `Làm thế nào?`.
   - Bước 7: chunk quá ngắn do `--offset` → thêm `MIN_HEAD_CHARS`.
   - Bước 9: chữ `None` lọt vào prompt, dấu `*` mơ hồ.
   - Bước 10: nhãn có ở dữ liệu train nhưng **không có ở chương mới** → thêm kiểu không nhãn; nhân vật không được nhắc tên → chọn scope `chapter`; trần 16 dòng xưng hô → sắp xếp theo mức liên quan.
   - Bước 11: ví dụ quá ngắn như `Ehehe.` → ngưỡng tối thiểu 15 ký tự.
   - Bước 12: cần che bản dịch val khi dựng mẫu train.
4. **Lộ trình ban đầu chỉ có 8 bước**; các bước 10–12 hình thành sau khi phát hiện chênh lệch giữa dữ liệu train (có nhãn) và Stage 3 (không nhãn).
5. **Mỗi bước có thể chạy lại độc lập** khi dữ liệu thay đổi (xem mục 8).

---

## 5. 12 bước này có thay thế code cũ trong `stage_1.zip` không?

**Trả lời ngắn:** thay **phần Stage 1** của `ctx.py` (cho SQL Server), không thay toàn bộ gói.

| File trong zip | Trạng thái | Ghi chú |
|---|---|---|
| `ctx.py` (1260 dòng) | **Thay một phần** | 12 bước tái hiện phần Stage 1 (nhập nhãn, nạp seed, kiểm tra rule, chunk, cảnh, dựng ngữ cảnh, prev/examples, xuất train). Các lệnh Stage 3/4 (`export-pending`, `import-translated`, tạo `StoryEvents`, QA bản dịch) **chưa có bản thay thế**. Ngoài ra `ctx.py` hiện không chạy được vì import `pronoun_qa.py` và `translation_qa.py` mà zip không có |
| `db.py` | Không còn dùng | Thay bằng `pyodbc` trực tiếp (bước 2). Bản mới chỉ hỗ trợ SQL Server, không có SQLite |
| `config.py` | Không còn dùng | Hằng số nằm trong từng bước (`MAX_PARAS`, `PREV_PROB`...) |
| `align_clean.py` | **Vẫn dùng** | Là công cụ tạo Excel gán nhãn từ bản gốc EN và bản dịch VI (đầu Stage 1), 12 bước bắt đầu từ Excel đã có |
| `prompt_template.py` | **Vẫn dùng, không đổi** | Được import bởi bước 9–12 và nằm trong `drive_bundle`. Mọi thay đổi ở đây buộc train lại |
| `characters.csv`, `glossary.csv`, `pronoun_rules.csv`, `style_guide.txt` | **Vẫn dùng** làm đầu vào bước 4–5 | |
| `scenes.csv` | Thay bằng `scenes_to_fill.csv` | Bước 8 tự tạo khung từ `scene_break` |
| `001_patch_v3.sql` | Không cần | Bạn dùng `ContextTranslate_full.sql` (đã gồm toàn bộ schema) |
| `selftest_sqlite.py`, `README.md` | Lỗi thời với Stage 1 | Dành cho code cũ |

**Khuyến nghị:** chuyển các file cũ không dùng (`ctx.py`, `db.py`, `config.py`, `selftest_sqlite.py`, `README.md`) vào thư mục `legacy/` để tham khảo, đừng chạy `ctx.py` song song trên cùng DB. Khi làm Stage 3, có thể dùng `ctx.py` làm tài liệu tham khảo cho phần export-pending / import-translated.

### Chức năng của gói cũ chưa có trong 12 bước
- Chunk "cửa sổ khó" quanh điểm đổi xưng hô và cắt chunk theo `StoryEvents` (bảng này hiện trống, chưa có lệnh tạo).
- QA đại từ trong bản dịch (`pronoun_qa`, `translation_qa`).
- Ghi `TranslationContextSnapshots` (lưu lại ngữ cảnh đã dùng cho mỗi lần dịch).
- Hỗ trợ SQLite.

### Chức năng mới so với gói cũ
- Kiểu prompt **không nhãn** và phép kiểm tra không rò nhãn.
- Phạm vi "ai có mặt" (`scope`), sắp xếp dòng xưng hô theo mức liên quan.
- Chia train/val kèm che bản dịch val, kiểm tra ranh giới, `manifest.json` có mã băm.
- Mọi bước có `--dry-run`, nhiều bước có `--explain`, `--show`, `--stats`.

---

## 6. Ưu điểm và nhược điểm

### Ưu điểm
- **Dễ hiểu:** mỗi file ngắn, có chú thích tiếng Việt và ví dụ lệnh; mỗi bước giải thích được bằng một câu.
- **Kiểm tra được từng bước**, có dữ liệu thật để đối chiếu bằng mắt.
- **An toàn khi chạy lại:** thao tác ghi DB đều idempotent, có `--dry-run`, ghi trong giao dịch và hủy khi lỗi.
- **Lỗi được báo sớm** kèm vị trí (số dòng Excel, chương:đoạn).
- **Phản ánh đúng điều kiện Stage 3** (không nhãn), giảm rủi ro mô hình học dựa vào thông tin chỉ có lúc train.
- **Chống rò rỉ dữ liệu val** bằng cơ chế che bản dịch và kiểm tra tự động.
- Chạy thật được (code cũ thì không, vì thiếu module).

### Nhược điểm
- **Nhiều file (13 file, kể cả 6b) với import chéo** (bước 12 phụ thuộc bước 3, 7, 9, 10, 11). Không có một lệnh duy nhất chạy cả Stage 1.
- **Lặp code:** nạp rule ở bước 6 và bước 9, nạp đoạn ở bước 7 và bước 9, `scene_ranges` ở bước 8.
- **Các file nằm trong thư mục `test/` và chưa đóng gói:** chưa có `requirements.txt`, tên `stepN_*` chưa phản ánh vai trò.
- **Chưa có bộ test tự động** được lưu lại (các phép thử bằng DB giả lập là tạm thời), chỉ có các phép tự kiểm tra bên trong script (`Kiểm tra: OK`, `rò nhãn`, `KIỂM TRA`).
- **Chỉ SQL Server** (cần ODBC Driver và `pyodbc`).
- **Bản vá thủ công:** vài bước (9, 10, 11) được sửa bằng cách bạn dán đoạn vá, nên dễ lệch phiên bản giữa máy bạn và bản đã test.
- **Phần Stage 3/4 và QA bản dịch chưa có** (xem mục 5).

---

## 7. Điểm còn lỗi, rủi ro và việc chưa làm

### A. Trạng thái các mục kiểm tra trước Stage 2 (đã hoàn tất cho Ch.1–10)
1. **Đo token thật:** đã bật `"tokenizer": "Qwen/Qwen3-4B"` trong `stage1_config.json` để `stage1.py export` đo token trực tiếp bằng tokenizer của model.
2. **Rà bản dịch & kiểm tra dấu/khoảng trắng:** `check_chapter_files.py` + `align_clean.py` + `steps\step6c_qa_pronouns.py --unlabeled` xử lý ngay ở đầu quy trình khi thêm chương mới.
3. **Kiểm tra phiên bản module & đường dẫn:** `stage1.py export` tự kiểm tra `check_versions()`; `pyrightconfig.json` ở gốc repo + `from steps.stepX import ...` thống nhất import sạch giữa CLI và IDE.

### B. Chức năng đã hoàn thiện vs đang chờ Stage 3
4. **Kiểm tra ngược chiều & gợi ý rule tự động:** **Đã hoàn thành** trong [`steps\step6c_qa_pronouns.py`](step6c_qa_pronouns.py), [`src\FINE-TUNE_MODEL\pronoun_qa.py`](../../FINE-TUNE_MODEL/pronoun_qa.py) và [`suggest_pronoun_rules.py`](../suggest_pronoun_rules.py). *(Lưu ý: QA ngược chiều chấp nhận `Vi phạm > 0` nếu là lời nói với người nghe về người thứ 3 hoặc trích dẫn đặc biệt).*
5. **`StoryEvents` và chunk cửa sổ khó:** chưa triển khai (thuộc mở rộng sau).
6. **`<facts>` luôn trống** (bảng `ContextFacts` chưa dùng).
7. **Script đánh giá trên `val.jsonl`:** thuộc Stage 2 (`01_train_qwen3_qlora.ipynb` đã chấm `pronoun_violation_rate` trên `val.jsonl` nhờ `val_labeled.jsonl`) và Stage 3.5.

### C. Rủi ro thiết kế
8. **Đồng nhất train – dịch thật (train/inference parity):** Stage 3 phải gọi lại **đúng các hàm của bước 9–11** (kiểu không nhãn, `scope=chapter`, prev, examples). Mã Stage 3 chưa viết; nếu viết lại riêng sẽ dễ lệch.
9. **Lệch `<prev>` giữa train và dịch:** lúc train `<prev>` là bản dịch gold, lúc dịch là bản dịch do chính mô hình sinh ra (có lỗi, nhiễu hơn).
10. **Dữ liệu rất nhỏ:** 125 mẫu train nhưng chồng lấn mạnh (lệch biên, chunk ngắn, hai kiểu prompt trên cùng đoạn) nên lượng thông tin thật ít hơn nhiều; val chỉ có 8 mẫu nên số đo nhiễu. Nên xem đây là chặng thử nghiệm.
11. **Nhân vật không được nhắc tên** (Group, Taxi Driver, Black Suit) vẫn "ẩn" ở kiểu không nhãn; trần 16 dòng xưng hô sẽ chật dần khi nhân vật tăng, và chưa có ngân sách theo token.
12. **Chất lượng bản dịch gold:** có chỗ dịch thoáng hoặc thêm ý (ví dụ câu chứa "monkey's paw" ở đoạn 1:76 được dịch rất khác nguyên văn). Mô hình sẽ học cả lối dịch thoáng này.
13. **Giới tính nhân vật phụ chưa điền** (Black Suit, Taxi Driver hiện là `?`).
14. **Khối `<scene>` đang rỗng** (chỉ tốn vài chục ký tự, không hại, nhưng chưa mang thông tin).

### D. Kỹ thuật và bảo trì
15. **Xóa dòng trong CSV không xóa dữ liệu trong DB** (nhân vật, thuật ngữ, rule). Các bước nạp chỉ thêm/cập nhật. Cảnh thừa chỉ được cảnh báo.
16. **Gõ sai tên nhân vật trong Excel** sẽ tạo thêm nhân vật mới ở bước 3. Chỉ được bắt ở bước 4 (cảnh báo "có trong DB nhưng thiếu trong characters.csv") và bước 5 (tên trong CSV rule không có trong DB), nên cần đọc các cảnh báo này.
17. **Rule xưng hô khớp người nghe chính xác:** nhóm (`Arona, Plana`) và từng cá nhân cần rule riêng.
18. **Đổi `prompt_template.py` đòi hỏi train lại** (template nằm trong `drive_bundle` kèm mã băm trong `manifest.json` để Stage 2 kiểm tra).
19. **Chạy trên Windows/PowerShell** với đường dẫn tuyệt đối; `missing_rules.csv` và `scenes_to_fill.csv` được ghi vào thư mục hiện hành.

---

## 8. Chạy lại bước nào khi có thay đổi

| Thay đổi | Chạy lại |
|---|---|
| Sửa nhãn hoặc bản dịch trong Excel | 1 → 3 → (nếu đổi `scene_break`: 8 `scaffold`) → 12 |
| Sửa `characters.csv` / `glossary.csv` / `style_guide.txt` | 4 → 12 |
| Sửa `pronoun_rules.csv` | 5 → 6 (kiểm tra thiếu rule) → 12 |
| Đổi giới hạn chunk (`MAX_PARAS`, `MAX_CHARS`) | 7 (xem lại) → 12 |
| Đổi `prompt_template.py` | 12, rồi **train lại** |
| Đổi phần train/val (`--val`) | 12 |
| Thêm chương mới để train | `align_clean.py` → gán nhãn → 1 → 3 → (4/5 nếu có nhân vật hoặc rule mới) → 6 → 8 → 12 (chọn lại `--val`) |

---

## 9. Quyết định thiết kế đã chốt

- Một prompt template dùng chung cho train và dịch; train theo chunk chứ không theo từng câu.
- Hai kiểu prompt trộn khi train (có nhãn và không nhãn); Stage 3 luôn dùng kiểu không nhãn.
- Phạm vi nhận ra nhân vật có mặt: **cả chương** (`scope=chapter`).
- Thông tin cảnh (địa điểm/thời gian/cảm xúc) để trống.
- Chương 1 giữ nguyên 1 cảnh.
- Rule thiếu mà đoạn không có đại từ thì **không** thêm rule.
- Chia train/val: val = chương 2 từ đoạn 78; train = phần còn lại.
- Xác suất `<prev>` 70%, `<examples>` 50% ở mẫu train; mẫu val luôn đủ.
- Lệch biên chunk 0/2/4 đoạn, chunk ngắn tối đa 5 đoạn hoặc 700 ký tự, seed cố định 13 (chạy lại cho kết quả giống hệt).

---

## 10. Bước tiếp theo

1. Stage 1 cho Chương 1–10 đã hoàn tất; giữ `drive_bundle` mới nhất từ `stage1.py export`.
2. Chuyển sang **Stage 2**: upload `drive_bundle` lên Google Drive, chạy notebook [`01_train_qwen3_qlora.ipynb`](../../FINE-TUNE_MODEL/01_train_qwen3_qlora.ipynb), theo dõi `pronoun_violation_rate` trên tập `val` (Chương 10) và lưu LoRA adapter.
3. Sau đó viết **Stage 3 / 3.5** bằng cách **tái dùng các hàm của bước 9–11** (`from steps.step10_unlabeled import ...`, `from steps.step11_prev_examples import ...`), đảm bảo parity với lúc train.
