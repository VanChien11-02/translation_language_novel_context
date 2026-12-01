# Hướng dẫn chạy Stage 3 (dịch chương mới)

Tài liệu này chỉ nói về **package mới `src/STAGE3_TRANSLATE/`**. Mọi thứ trong `src/TRANSLATION_CHAPTER/` là code cũ: đừng chạy, đừng sửa.

---

> Hướng dẫn này áp dụng cho thư mục Stage 3 có `s3_run.py`, `s3_validate.py` và các test nằm trực tiếp trong `tests_s3/`. Ch.91–100 dùng cho development/regression.

## 1. Bức tranh tổng thể

```
 MÁY LOCAL (có SQL Server)                         COLAB / KAGGLE (có GPU)
 ─────────────────────────                         ───────────────────────
 0. s3_ingest.py      nhập chương EN vào DB
 1. s3_report.py      thiếu nhân vật / rule / thuật ngữ gì?
    extract_seed.py   (API) characters.csv + glossary.csv
    s3_suggest_rules.py (API) pronoun_rules.csv, từ bản gốc EN
    (bạn duyệt 3 file csv, nạp vào DB bằng lệnh Stage 1)
 2. s3_export_pending.py  ──► pending_chunks_chN.jsonl ─┐
                                                        ▼ (chép lên Drive)
                                         3. s3_translate.py  dịch từng chunk
                                                        │
 5. s3_import.py  ◄── translated_chunks_chN.jsonl ◄─────┘ (chép về)
 4. s3_merge.py   ──► chuong_N_vi.txt (file để đọc)
 6. s3_compare.py  (chỉ với chương ĐÃ có bản dịch người, vd 91-100)
```

Quy tắc dễ nhớ: **pending là ảnh chụp ngữ cảnh tại lúc xuất.** Sửa nhân vật / rule / glossary / nguồn xong thì phải xuất lại pending rồi dịch lại, không dùng lại file cũ.

## 2. Hai tình huống

| | A. Chương đã có bản dịch người (91–100) | B. Chương mới thật (101 trở đi) |
|---|---|---|
| Mục đích | đo chất lượng, so các lần chạy | dịch để đọc |
| Nhập vào DB | `step13_ingest.py` (có `--vi`), bạn đã làm | `s3_ingest.py` (chỉ `--en`) |
| Bước 1 → 3 | giống nhau | giống nhau |
| Bước 4, 5 | tuỳ chọn | có |
| Bước 6 (`s3_compare`) | có | không có bản người để so |

## 3. File nào dùng, file nào bỏ

**Dùng (Stage 3, trong `src/STAGE3_TRANSLATE/`):**

| File | Việc | Chạy ở | Cần |
|---|---|---|---|
| `s3_ingest.py` | nhập chương EN, làm sạch nguồn | local | DB |
| `s3_report.py` | báo cáo độ phủ trước khi dịch | local | DB |
| `s3_suggest_rules.py` | đề xuất `pronoun_rules.csv` từ bản gốc EN (API Gemini) | local | file EN + csv, API key; không cần DB |
| `s3_export_pending.py` | xuất gói chờ dịch | local | DB |
| `s3_translate.py` | dịch | Colab | GPU |
| `s3_import.py` | nhập kết quả vào `TranslationChunks`, `TranslationJobs` | local | DB |
| `s3_merge.py` | ghép file đọc | local | không |
| `s3_compare.py` | so với bản dịch người | local | DB |
| `s3_common.py`, `s3_db.py`, `s3_checks.py`, `s3_engine.py`, `s3_model.py`, `s3_run.py`, `s3_validate.py` | thư viện dùng chung, **không chạy trực tiếp** (`s3_run`: định danh lần chạy; `s3_validate`: kiểm kết quả dùng chung cho resume / import / merge) | | |
| `tests_s3/` (`test_s3_*.py`, `_paths.py`) | test; mọi file test phải `import _paths` ở đầu để thấy các `s3_*.py` ở thư mục cha | local | không |

**Vẫn dùng, nhưng của Stage 1/2 (không sửa):** `extract_seed.py` (characters.csv, glossary.csv), `suggest_pronoun_rules.py` (chỉ cho chương đã gắn nhãn + có bản dịch), `src/shared/` (`prompt_template.py`, `para_mode.py`, `model_adapter.py`, `quality_checks.py`, `translation_qa.py`, `train_utils.py`...), `src/PREPARE_DATA_TRAIN/` (`steps/`, `align_clean.py`), `step13_ingest.py` (chỉ cho chương có bản dịch), `register_model_version.py`.

**Bỏ qua:**
- `src/TRANSLATION_CHAPTER/` (toàn bộ: notebook 01/02, `ctx.py` 1260 dòng, `infer_utils.py`, bản chép `translation_qa.py`).
- `src/FINE_TUNE_MODEL/ctx.py` (2047 dòng, các lệnh `ingest`, `export-pending`, `import-translated`, `merge` cũ): đã được thay bằng `s3_ingest`, `s3_export_pending`, `s3_import`, `s3_merge`.

> **Không sửa `prompt_template.py` và `para_mode.py`** sau khi train. Stage 3 so băm hai file này với `manifest.json` của bundle train; lệch là từ chối chạy (`CompatError`), vì dịch với prompt khác lúc train sẽ tệ mà không báo lỗi.

## 4. Chuẩn bị một lần

**Máy local.** Đặt biến cho gọn (PowerShell), rồi dùng đường dẫn tuyệt đối cho mọi `--out`:

```powershell
$S3  = "E:\app\translation_language_novel_context\src\STAGE3_TRANSLATE"
$BUN = "E:\app\translation_language_novel_context\data\export\drive_bundle"
$OUT = "E:\app\translation_language_novel_context\data\out"
Set-Location $S3
python -m unittest discover -s tests_s3
```

`$BUN\manifest.json` phải là manifest của **bundle đã dùng để train adapter** bạn sắp dùng.

`quality_checks.py` và `model_adapter.py` (Stage 2) phải nằm trong `src/shared` (khuyến nghị) hoặc một thư mục có trong `s3_common.setup_paths`; thiếu hai file này thì test và `s3_translate` báo lỗi import.

**Colab / Drive.** Thư mục `STAGE3_TRANSLATE` trên Drive phải có các file `s3_*.py` bản mới nhất (nhất là `s3_translate.py`, `s3_engine.py`, `s3_checks.py`, `s3_model.py`, `s3_common.py` của bạn). Bạn đã có thư mục `set_up` chạy được với chương 91–100; mỗi lần mình gửi bản sửa thì chép đè các file `s3_*.py` tương ứng lên Drive.

## 5. Quy trình chi tiết

### Bước 0. Nhập chương vào DB

**Tình huống A** (chương có bản dịch người): dùng lệnh Stage 1 như bạn đã làm, nhớ `--apply` ở lượt thứ hai.

```powershell
python "$S3\..\PREPARE_DATA_TRAIN\steps\step13_ingest.py" --en E:\app\translation_language_novel_context\data\source_en\chapter_1_100_en.txt --vi E:\app\translation_language_novel_context\data\target_vi\chuong_1_100_vi.txt --chapters 91-100
python "$S3\..\PREPARE_DATA_TRAIN\steps\step13_ingest.py" --en E:\app\translation_language_novel_context\data\source_en\chapter_1_100_en.txt --vi E:\app\translation_language_novel_context\data\target_vi\chuong_1_100_vi.txt --chapters 91-100 --apply
```

**Tình huống B** (chương mới, chỉ có tiếng Anh): lưu chương vào một file txt (các đoạn cách nhau dòng trống).

```powershell
# file có dòng "Chapter 101: Tên chương" ở đầu:
python $S3\s3_ingest.py --en E:\app\translation_language_novel_context\data\source_en\chapter_101_105_en.txt --chapters 101 --csv $OUT\ingest_101_dropped.csv
# file không có dòng tiêu đề:
python $S3\s3_ingest.py --en E:\app\translation_language_novel_context\data\source_en\chapter_101_105_en.txt --as-chapter 101 --csv $OUT\ingest_101_dropped.csv
```

- Dòng `Chapter 101: Tên chương` được ghi vào `Chapters.Title` (thay chỗ giữ chỗ `Chapter 101` của Stage 1, không đè tiêu đề thật). Chương đã nhập từ trước mà DB chưa có tiêu đề: `python $S3\s3_ingest.py --en E:\app\translation_language_novel_context\data\source_en\chapter_101_105_en.txt --chapters 101 --titles-only` (chạy thử), thêm `--apply` để lưu; lệnh này chỉ sửa `Title`, không đụng tới các đoạn.
- Lượt đầu là **chạy thử**: làm hết rồi hủy, DB không đổi. Đọc bảng tóm tắt và file csv các đoạn bị bỏ (chữ "Text" thừa, ghi chú cuối chương). Ổn thì chạy lại **thêm `--apply`**.
- Chương đã có đoạn trong DB bị bỏ qua. Nhập lại chương chưa gắn nhãn: thêm `--replace-unlabeled`.

### Bước 1. Báo cáo độ phủ, rồi bổ sung dữ liệu

**1a. Báo cáo** (cho biết còn thiếu gì):

```powershell
python $S3\s3_report.py --chapter 101 --out E:\app\translation_language_novel_context\data\report\report      # hoặc 91-100
```

Đọc `report_*.md`: nhân vật / thuật ngữ mới, nhân vật thiếu rule làm người nói, cặp hay đứng chung chunk mà chưa có rule, thuật ngữ glossary xuất hiện (soát mục mâu thuẫn, vd "Yeah → Nn"), nguồn bẩn.

**1b. `characters.csv` và `glossary.csv`:** dùng `extract_seed.py` như bạn đang làm, duyệt rồi nạp. **Làm bước này TRƯỚC 1c**, vì rule xưng hô chỉ đề xuất cho nhân vật đã có trong `characters.csv`.

Một "người" mang hai vai (vd "Sensei của thế giới khác", "the man") không được tự nhận ra: thêm tay thành một nhân vật riêng, đặt `aliases` là `the man | Other Sensei` (chữ cái đầu không phân biệt hoa thường, nên "The man" ở đầu câu cũng khớp).

**1c. `pronoun_rules.csv` (từ bản gốc tiếng Anh):**

```powershell
# xem trước (gọi Gemini, chưa sửa CSV):
python $S3\s3_suggest_rules.py --en E:\app\translation_language_novel_context\data\source_en\chapter_101_105_en.txt --chapters 101 --seed-dir E:\app\translation_language_novel_context\data\transfer_and_annotation\seed --style-guide E:\app\translation_language_novel_context\data\transfer_and_annotation\seed\style_guide.txt --out E:\app\translation_language_novel_context\data\analysis_en_chapter\rules
# hài lòng thì nối vào CSV:
python $S3\s3_suggest_rules.py --en E:\app\translation_language_novel_context\data\source_en\chapter_101_105_en.txt --chapters 101 --seed-dir E:\app\translation_language_novel_context\data\transfer_and_annotation\seed --style-guide E:\app\translation_language_novel_context\data\transfer_and_annotation\seed\style_guide.txt --out E:\app\translation_language_novel_context\data\analysis_en_chapter\rules --apply
# không gọi API, chỉ gợi ý theo mẫu Sensei <-> học sinh:
python $S3\s3_suggest_rules.py --en E:\app\translation_language_novel_context\data\source_en\chapter_101_105_en.txt --chapters 101 --seed-dir E:\app\translation_language_novel_context\data\transfer_and_annotation\seed --style-guide E:\app\translation_language_novel_context\data\transfer_and_annotation\seed\style_guide.txt --out E:\app\translation_language_novel_context\data\analysis_en_chapter\rules --offline --students "Himari,Juri"
```

- Cặp được chọn: hai nhân vật đứng **gần nhau (cách ≤ 2 đoạn)** trong ít nhất 2 cửa sổ 14 đoạn mà chưa có rule nào (mỗi chiều speaker → listener xét riêng; rule chưa duyệt vẫn tính là "đã có").
- Mỗi dòng có `confidence`, `basis` (honorific | context | analog | style_guide | guess) và `evidence` (trích nguyên văn bản gốc, hoặc `rule: A -> B`). Python kiểm lại: nhân vật phải có trong `characters.csv`, đại từ phải nằm trong từ vựng cho phép (đại từ đã dùng ở rule đã duyệt + bộ thông dụng), chiều phải đúng chiều được yêu cầu, không trùng rule có sẵn. Độ tin cậy `high` mà bằng chứng không khớp văn bản bị hạ xuống `low`.
- Với `--apply`: dòng `high`/`medium` được **nối vào `pronoun_rules.csv` với `confirmed` để trống** (có sao lưu `.bak`); dòng `low` hoặc không hợp lệ vào `pronoun_rules_review.csv` kèm lý do. Bản xem trước ở `rules_suggest_<chương>.md`.
- **Rule chỉ có hiệu lực sau khi bạn gõ `Y` vào cột `confirmed` và nạp vào DB.** Chưa gõ Y thì Stage 3 coi như chưa có.

**Về `state`.** Cùng một cặp có thể xưng hô khác nhau theo trạng thái (vd Saori → Sensei: `hostile` = ta / ngươi, `panic` = em / Sensei / thầy):
- mỗi chiều được đề xuất một dòng `*`; dòng state riêng **chỉ khi** đoạn trích cho thấy đại từ thật sự đổi; state phải thuộc danh sách của Stage 1 (`normal`, `worried`, `hostile`, `sarcastic`, `panic`, `regret`, `pleading`, `joking`, `serious`, `sad`, `tired`, `happy`, `suffer`, `chill`, `confused`, `angry`, `uncomfortable`, `recall`, `imagine`, `write`);
- dòng state bị loại nếu không có dòng `*` đi kèm, hoặc nếu giống hệt dòng `*`;
- mốc thời gian (`start_chapter`, `start_para`, `end_chapter`, `end_para`) để **trống**: nếu trạng thái chỉ đúng trước một đoạn truyện (vd ta / ngươi trước 3:59) thì bạn điền khi duyệt;
- ở chế độ không nhãn của Stage 3, mỗi dòng state là **một lựa chọn thêm** cho model, nên đừng giữ dòng state khi chưa chắc.

**Giới hạn:** tiếng Anh không cho biết đại từ tiếng Việt, API chỉ suy ra quan hệ từ bối cảnh và quy ước của các rule đã duyệt; với quan hệ lạ (vd Anubis ↔ Sensei thế giới khác) quyết định là của bạn, nên các dòng đó thường là `low` và vào file review. Mẫu "Sensei ↔ học sinh" (em / thầy) sai với người lớn hoặc đối địch (Black Suit, Madame...): dùng `--students` ở chế độ offline.

**1d. Duyệt và nạp.** Mở các CSV, sửa / xóa dòng, gõ `Y`, nạp vào DB bằng lệnh Stage 1 bạn vẫn dùng, rồi chạy lại `s3_report.py` để thấy mục 1–3 giảm.

### Bước 2. Xuất gói chờ dịch

```powershell
python $S3\s3_export_pending.py --chapter 101 --bundle-manifest $BUN\manifest.json --adapter-results E:\kaggle_model\save\adapter_gemma-3-4b_ch51_90\results.json --out $OUT\prepare

python $S3\s3_export_pending.py --chapter 92-100 --bundle-manifest $BUN\manifest.json --out $OUT\prepare     # nhiều chương
```

Mỗi chương ra `pending_chunks_chN.jsonl` và `manifest_pending_chN.json` (manifest có `title_en`, lấy từ `Chapters.Title`). Nếu DB đã có tiêu đề EN thì có thêm **`pending_titles_chN.jsonl`** (một dòng) để model dịch tiêu đề cùng lượt; nếu chưa có, lệnh báo `KHÔNG xuất (chưa có tiêu đề EN trong DB...)`. Thêm `--no-title` nếu không muốn dịch tiêu đề. Dòng `CẢNH BÁO` in ra (khối `<pronouns>` rỗng, prompt gần trần độ dài...) cần đọc. Bản đầu **không dùng `<prev>`**; thêm `--no-examples` nếu muốn thử bỏ `<examples>`.

Chép cả thư mục `prepare` lên Drive.

### Bước 3. Dịch (Colab, GPU)

Một lần chạy cho nhiều chương (model chỉ nạp một lần):

```python
!python /content/drive/MyDrive/Colab_Notebooks/AI_translation/STAGE3_TRANSLATE/s3_translate.py \
    --pending  /content/drive/MyDrive/Colab_Notebooks/AI_translation/prepare/out_ch101 \
    --out-dir  /content/drive/MyDrive/Colab_Notebooks/AI_translation/runs/ch101 \
    --adapter-dir /content/drive/MyDrive/Colab_Notebooks/AI_translation/adapter/gemma-3-4b_ch51_90/adapter_gemma-3-4b_1_90 \
    --model gemma-3-4b \
    --bundle-manifest /content/drive/MyDrive/Colab_Notebooks/AI_translation/drive_bundle/manifest.json \
    --adapter-results /content/drive/MyDrive/Colab_Notebooks/AI_translation/adapter/gemma-3-4b_ch51_90/results.json \
    --train-jsonl /content/drive/MyDrive/Colab_Notebooks/AI_translation/drive_bundle/train.jsonl
```

- `--model`: `gemma-3-4b` hoặc `qwen3-4b` (phải đúng loại adapter). Với Qwen mặc định bật cấm token chữ Hán.
- Strict là mặc định. Dùng manifest của gói pending mới và `--adapter-results` có bằng chứng hash từ lượt train hoặc đóng gói đã xác minh. `adapter_sha256` đối chiếu đúng file Safetensors. `adapter_digest` đối chiếu trọng số cùng cấu hình adapter. Stage 2 lưu metadata train trong `results.json`; `--eval-only` mặc định lưu số đo trong thư mục có hậu tố `_eval`. Nếu inference dùng bundle dữ liệu khác, thêm `--adapter-bundle-manifest` trỏ tới manifest của bundle train gốc. File `--train-jsonl` dùng đo budget phải khớp hash của bundle inference.
- Run cũ thiếu bằng chứng có thể dịch thử trong thư mục riêng với `--compat-override "thiếu hash trong results.json cũ"`. Run thử dùng cho resume cùng run, compare và merge `--preview`. Merge chính thức và import, kể cả dry-run, yêu cầu kết quả đã dịch strict. Khi có đủ bằng chứng, dịch lại vào thư mục strict mới.
- **Mỗi lần dịch ra một thư mục riêng** (`lan_01`, `voi_rule`...). Thư mục có `run_manifest.json` ghi định danh lần chạy (băm adapter, template, cấu hình). Chạy lại vào thư mục đó với **adapter, cấu hình hoặc template khác** thì lệnh in `DỪNG: thư mục ... thuộc lần chạy khác. Khác ở: ...` và thoát trước khi nạp GPU: dùng thư mục mới. `--run-id <tên>` đặt tên lần chạy (mặc định là tên thư mục).
- **Sửa rule / glossary / nhân vật rồi dịch lại vào cùng thư mục (thiết kế resume):** chunk nào có `context_hash` đổi sẽ tự được dịch lại (log: `N chunk có kết quả CŨ không còn hợp lệ, sẽ dịch lại: context_mismatch=...`), chunk không đổi được giữ. Nên vẫn dùng thư mục mới nếu muốn giữ bản cũ để so sánh.
- **Kết quả legacy** thiếu định danh hoặc hash được dịch lại khi resume (`legacy_unverified`).
- Một chương duy nhất: dùng `--pending <file>` và `--out <file>` thay cho `--out-dir`.
- Thư mục `--pending` có cả `pending_titles_chN.jsonl`: tiêu đề được dịch trong cùng lượt, kết quả ra `translated_titles_chN.jsonl` cạnh file chunk. Giữ cả pending title để ghép tiêu đề máy chính thức.
- **Bị ngắt giữa chừng:** chạy lại đúng lệnh cũ. Chunk đã xong bị bỏ qua; dòng cuối bị cắt dở tự bị loại.
- Dịch lại chunk chưa tốt: thêm `--redo failed,needs_review`.
- Mỗi lần chạy nên có thư mục riêng (`lan_01`, `voi_rule`...) để so sánh và không ghi đè.
- Tốc độ tham khảo (Gemma 3 4B, T4): khoảng 20 giây mỗi chunk, 3–5 phút mỗi chương.

Chép thư mục kết quả về `$OUT\runs\lan_01`. `--sync-dir` đồng bộ `run_manifest.json` trước các JSONL chunk và tiêu đề. Giữ đúng gói pending đã dùng để dịch.

Nếu báo `checkpoint nguồn cũ hơn hoặc có lịch sử khác`, giữ cả hai bản. Khôi phục checkpoint trên Drive vào thư mục cục bộ mới rồi chạy lại cùng cấu hình. Đồng bộ chỉ ghi khi nguồn giữ nguyên các dòng đã có trên Drive và nối tiếp từ đó.

Nếu phiên bị tắt cưỡng bức khi đồng bộ và thư mục đích còn `.stage3-sync.lock`, chỉ xóa thư mục khóa sau khi xác nhận mọi tiến trình đồng bộ vào đó đã dừng.

**Đọc trạng thái mỗi chunk** (`translated_chunks_chN.jsonl`, dòng cuối của chunk quyết định):

| status | nghĩa |
|---|---|
| `ok` | không có cờ cứng |
| `needs_review` | đủ đoạn nhưng còn cờ cứng nội dung (chữ Hán, lặp, độ dài lạ...) |
| `failed` | thiếu hoặc sai nhãn `[P#]`, không dùng được |

**Không có cờ cứng không có nghĩa là dịch tốt.** Cờ chỉ bắt lỗi cấu trúc và vài lỗi bề mặt; xưng hô và nghĩa phải đọc hoặc so với bản người.

### Bước 4. Ghép file đọc

```powershell
python $S3\s3_merge.py --translated $OUT\runs\lan_01 --pending $OUT\prepare --out E:\app\translation_language_novel_context\data\merge\chuong_101 --title-vi "101=Thi Hành Án Tử Hình"
```

Merge chính thức chỉ xuất chương trong `--pending`. Lệnh chọn theo cả `run_id` và fingerprint trước khi lấy dòng cuối của từng chunk hoặc tiêu đề. Khi cần chọn giữa nhiều run, dùng `--run <id>` và `--run-fingerprint <fp>` nếu ID trùng. Nếu thiếu `run_manifest.json`, merge chính thức cần cả hai cờ. Nếu hai file của cùng run có bản ghi cuối khác nhau, chỉ truyền một nguồn kết quả, chẳng hạn bản Drive hoặc bản local.

Chunk thiếu bản dịch hợp lệ hiện thành `【CHƯA DỊCH】` kèm câu gốc. Cột `validated` có thể là `yes`, `missing` hoặc `invalid:<lý do>`. Dùng `--preview` để xuất file có hậu tố `.preview` và `validated=no`. File đọc của run thử ghi `CHẠY THỬ, THIẾU METADATA` và lý do. `--trust-legacy` chỉ cho phép dùng dòng cũ khi xem trước.

Cho mỗi chương: `chuong_N_vi.txt` (bản đọc), `chuong_N_vi_refs.txt` (mỗi đoạn có `[N-đoạn]`, dùng khi báo lỗi; đoạn có ⚠ thuộc chunk cần xem lại), `chuong_N_flags.csv`. Chunk lỗi hiện thành `【CHƯA DỊCH】` kèm câu gốc.

**Dòng đầu `Chương N: Tên chương`.** Tiêu đề lấy theo thứ tự:
1. tiêu đề tiếng Việt **bạn đặt**: `--title-vi 101="..."` (lặp lại cho nhiều chương) hoặc `--titles-vi titles_review.csv`;
2. tiêu đề **model dịch** từ dòng cuối trong run đã chọn, khi khớp `pending_titles_chN.jsonl`. Dòng cuối lỗi thì dùng tiêu đề dự phòng;
3. tiêu đề tiếng Anh: `title_en` trong `manifest_pending_chN.json`, hoặc `--en <file EN>`;
4. không có: chỉ in `Chương N`.

**Chỉnh tiêu đề do model dịch.** Mỗi lần ghép đều tạo `titles_review.csv` (cột `chapter`, `title_en`, `title_machine`, `title_vi`, `source`; mở bằng Excel). Sửa ô `title_vi`, lưu (giữ UTF-8), rồi chạy lại cùng lệnh thêm `--titles-vi <đường dẫn titles_review.csv>`. Đọc và ghi cùng một file vẫn an toàn. `--title-vi` thắng cả CSV lẫn model.

### Bước 5. Nhập vào DB

```powershell
python $S3\s3_import.py --pending $OUT\prepare --translated $OUT\runs\lan_01             # chạy thử
python $S3\s3_import.py --pending $OUT\prepare --translated $OUT\runs\lan_01 --apply     # lưu thật
```

- Lượt chạy mặc định lập kế hoạch. Thêm `--apply` để lưu vào DB.
- Import dùng cùng validator như merge và loại kết quả legacy. Cả hai lệnh lấy ngưỡng QA từ manifest khi có và ghi `qa_config_source: default` khi phải dùng ngưỡng mặc định.
- Import đối chiếu model version, template và base model với DB ở cả hai chế độ. Khi thiếu `run_manifest.json`, cung cấp đủ `--run <id> --run-fingerprint <fp> --model-version-id <id>`. Với manifest, truyền `--model-version-id` nếu kết quả thiếu ID. Báo cáo lập kế hoạch in nguồn định danh và job lưu giá trị này khi áp dụng.
- Nếu registry có hash adapter, import đối chiếu các hash cùng loại từ manifest hoặc kết quả. Lệnh cảnh báo khi run cũ thiếu hash tương ứng. `adapter_sha256` là hash file Safetensors và `adapter_digest` bao gồm trọng số lẫn cấu hình.
- `existing_match` là chunk trong DB đã khớp phạm vi, nguồn, ngữ cảnh, model và run. `protected_existing` là chunk đã duyệt cần giữ nhưng chưa xác minh thuộc run đang nhập. Summary đếm riêng các chunk được bảo vệ. Job dùng digest của pending, nên tái xuất cùng tên với nội dung khác tạo job mới.
- Dry-run báo xung đột bố cục trước khi ghi. `--replace` cập nhật tại chỗ và chỉ áp dụng khi chunk giữ nguyên phạm vi, chưa duyệt và chưa được correction/example tham chiếu. Trước lần `--apply` đầu tiên trên DB thật, tạo và xác nhận backup thành công, rồi chạy dry-run và xem danh sách thay thế.
- `TargetVI` lưu dạng `[P<số đoạn thật>] bản dịch` mỗi dòng.

### Bước 6. So với bản dịch người (chỉ tình huống A)

```powershell
python $S3\s3_compare.py --chapter 91-100 --runs baseline=$OUT\runs\baseline --runs voi_rule=$OUT\runs\lan_02 --out $OUT\compare
```

Lần `--runs` đầu là mốc. Kết quả: `compare_91-100.md` (chrF, tên riêng, xưng hô, thuật ngữ, theo chương), csv từng đoạn (tệ nhất lên đầu) và csv đoạn tốt lên / tệ đi giữa hai lần chạy. chrF chỉ có ý nghĩa khi **so giữa các lần chạy**, vì bản người chỉ là một cách dịch.

## 6. Khi sửa gì thì chạy lại bước nào

| Bạn đã sửa | Chạy lại từ |
|---|---|
| nhân vật / rule / glossary (csv, nạp vào DB) | bước 2 (xuất lại pending) → 3 (cùng thư mục: chỉ chunk có `context_hash` đổi được dịch lại; thư mục mới: dịch lại tất cả) → 4 → 5 |
| nội dung nguồn của chương trong DB | bước 2 |
| adapter hoặc `--model` | bước 3, thư mục run mới |
| chỉ muốn dịch lại chunk lỗi | bước 3 với `--redo failed,needs_review` |
| `prompt_template.py` / `para_mode.py` | **không sửa**; phải train lại |

## 7. Lỗi thường gặp

| Thấy | Nguyên nhân / cách xử lý |
|---|---|
| `--chapter: invalid int value: '92-100'` | đang chạy `s3_export_pending.py` bản cũ: thay bằng bản mới |
| `SameFileError` khi đồng bộ | `s3_translate.py` bản cũ: thay bản mới (vô hại, dữ liệu vẫn nguyên) |
| `CompatError ... băm SHA-256 lệch` | `manifest.json` không phải của bundle đã train adapter, hoặc `prompt_template.py` / `para_mode.py` bị sửa |
| `chương N chưa có trong DB` | chưa nhập chương (bước 0) |
| `SchemaError` | schema DB khác giả định: gửi nguyên thông báo cho mình |
| Chương ghép ra chỉ có dòng `Chương 101`, không có tên | chưa có tiêu đề: chạy `s3_ingest.py --titles-only --apply`, xuất lại pending (sẽ có `pending_titles_chN.jsonl`) và dịch; hoặc ghép với `--title-vi 101="..."` / `--en <file EN>` |
| `DỪNG: thư mục ... thuộc lần chạy khác` | thư mục kết quả đã có `run_manifest.json` của adapter / cấu hình khác: dịch ra thư mục mới (dòng `Khác ở:` cho biết khác gì) |
| `N chunk có kết quả CŨ không còn hợp lệ, sẽ dịch lại` | bình thường sau khi sửa rule (`context_mismatch`); `run_mismatch` cần kiểm tra nguồn gốc file; `legacy_unverified` là kết quả từ bản trước Đợt A |
| Merge / import báo `KHÔNG HỢP LỆ` hoặc bỏ qua với lý do trên | xem `invalid_reason` trong `chuong_N_flags.csv`; thường do dùng pending khác với lúc dịch: xuất lại pending rồi dịch lại, hoặc ghép đúng thư mục run |
| Báo cáo hiện tên mà bạn đã thêm vào csv | csv chưa được nạp vào DB |
| Nhiều cờ `glossary_missing` | xem `details` trong file kết quả: thường do glossary có mục chung chung (vd "Yeah") hoặc xung đột với bản dịch người |
| Đã chạy `s3_suggest_rules.py --apply` nhưng prompt không đổi | rule mới có `confirmed` trống: gõ `Y` rồi nạp vào DB, sau đó xuất lại pending |
| `s3_suggest_rules.py` báo 0 cặp | cặp chưa đủ "đứng gần nhau" (≤ 2 đoạn) ≥ 2 cửa sổ, hoặc người đó chưa có trong `characters.csv`, hoặc đã có rule (kể cả chưa duyệt) |
| Cờ `english_leftover` | cờ mềm, nhiều mục là báo nhầm (tiếng động, từ giữ nguyên); chỉnh `leftover_allow` trong `s3_checks.CheckConfig` |

## 8. Đã kiểm chứng đến đâu

- **Đã chạy với dữ liệu thật của bạn:** `s3_export_pending`, `s3_translate` (Gemma 3 4B, T4), `s3_report`.
- **Mới test bằng dữ liệu giả hoặc file chương 91 (chưa chạy trên DB thật):** `s3_ingest`, `s3_import`, `s3_compare`, `s3_merge`. Luôn chạy thử (không `--apply`) trước.
- **Mới test bằng Gemini giả và văn bản chương 91 (chưa gọi API thật):** `s3_suggest_rules.py` (đã thấy nó tìm ra cặp Black Suit ↔ Sensei và Anubis ↔ Black Suit trên văn bản thật). Luôn xem trước (không `--apply`) và đọc `rules_suggest_*.md`.
- Luồng chọn run, validator và đồng bộ manifest được kiểm tra bằng dữ liệu giả. Lần đầu chạy `s3_translate.py`, băm adapter được tính một lần và `run_manifest.json` được tạo.
- **Chưa thử trên GPU:** đường chạy Qwen3 (cấm token chữ Hán), chặn lặp `LoopStop`, model dự phòng.
- **Chưa có:** Stage 4 (bảng sửa lỗi theo `[N-đoạn]`, ghi `TranslationCorrections`), huấn luyện lại.
- Các ngưỡng cờ trong `CheckConfig` là đề xuất, cần hiệu chỉnh thêm.

## 9. Công việc tiếp theo

- S3-05 kiểm chứng đầy đủ trên GPU và Drive.
- Xem trước nhiều run bằng `--all-runs` được để sang đợt sau.
