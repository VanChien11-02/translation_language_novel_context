# Stage 4 · Review chunk sai và học lại (chế độ luyện)

## Đọc và chốt cả chương bằng TXT

Từ thư mục gốc, sau khi import bản dịch strict của Stage 3 vào SQL Server, dùng cùng sách (BOOK_KEY) và thư mục review cho các lần mở/lưu. Cài migration `sql/stage4_review.sql` nếu DB chưa có bảng review.

```powershell
python src/REVIEW_TRANSLATION/stage4.py open --chapter 101 --pending out --translated runs/with_rules --workspace output/review/blue-archive
python src/REVIEW_TRANSLATION/stage4.py save --chapter 101 --workspace output/review/blue-archive --upto 57 --flag 58 --error 62=meaning
python src/REVIEW_TRANSLATION/stage4.py save --chapter 101 --workspace output/review/blue-archive --unflag 58
python src/REVIEW_TRANSLATION/stage4.py save --chapter 101 --workspace output/review/blue-archive --upto 62 --done
```

`open` nhận thêm `--run ID --run-fingerprint SHA` để chọn một lần dịch. Mở file có đuôi `_review.txt` ở đường dẫn lệnh in ra. Giữ nguyên hai dòng đầu, ID và thứ tự đoạn. Chỉ sửa nội dung tiếng Việt. Trong cùng một đoạn, thêm `\` trước dòng tiếp nối có dạng tham chiếu như `[101-58] ...`, dòng `***`, hoặc một dấu `\` đầu dòng cần giữ nguyên. Ví dụ nhập `\***` để lưu ba dấu sao trong lời dịch. Để tạo dấu gạch chéo đầu dòng, nhập hai dấu `\\`. File baseline JSON lưu bản máy để đối chiếu.

Ví dụ fixture chương 101 chạy từ đoạn 57 đến 62. Khi mở, terminal in `meaning_check [101-57] · kiểm tra phủ định` rồi in đường dẫn TXT. Sửa “Tôi đọc sách.” thành “Em đọc sách.” ở đoạn 62. Lần lưu đầu in `Cảnh báo [101-62] đã sửa sau mốc 57.` và `Chương 101 · in_progress · mốc 57 · revision 1`. Các gợi ý xưng hô in ID và câu còn dùng “tôi” để người đọc tự quyết định. Nếu nhiều đoạn cùng sai một cặp, kiểm tra `pronoun_rules.csv` trước khi dịch lại trong run mới.

Bỏ `--upto` để giữ mốc. Khi lùi mốc, trả lời `y` để xác nhận. Lặp `--flag ID`, `--unflag ID` và `--error ID=mã` khi cần. Mã lỗi gồm `pronoun`, `terminology`, `missing` (thiếu/lặp), `style`, `meaning`, `other`. Các đoạn sửa sau mốc vẫn lưu. Các chunk chỉ đủ điều kiện train sau khi chốt và chỉ khi mọi đoạn thuộc chunk đã được chấp nhận hoặc sửa.

Chương chưa từng lưu có thể chốt bằng `save --chapter 101 --done`. Sau lần lưu đầu, cần truyền rõ ID cuối cùng nếu mốc chưa ở cuối. Khi muốn chốt sớm, dùng `--upto 57 --done --force`. Fixture khi chốt sớm in `Chương 101 · done · mốc 57 · revision 3`; từ đoạn 58 đến 62 đều có cờ, bản sửa ở 62 vẫn còn. Có thể chạy lại lệnh chốt y hệt.

### Xuất dữ liệu TXT đã chốt và chọn replay

Dùng lại chính xác `--val` của bundle đang so sánh. Ví dụ chương 101 là chương mới và preset, rank khớp adapter cũ:

```powershell
python src/STAGE1_PREPARE_DATA_TRAIN/steps/step12_export.py --out output/stage4-export --val "2:78-" --include-reviewed
python -m src.STAGE2_FINE_TUNE_MODEL.training.trainer --model qwen3-4b --rank 16 --data-dir output/stage4-export/drive_bundle --styles labeled,unlabeled --train-chapters 101 --init-adapter runs/previous/adapter --replay-frac 0.25 --seed 13 --batch-size 4
```

Ngay sau khi mở chương thành công, revision 0 loại chương khỏi nguồn train cũ. Lệnh đầu xuất một mẫu unlabeled cho mỗi chunk đủ điều kiện của chương đã chốt, dùng cấu hình prev/examples/scope và pronoun_config đã lưu lúc mở chương. Nếu thiếu manifest_pending_chN.json hoặc manifest thiếu digest hay cấu hình prompt, vẫn có thể đọc, sửa và chốt chương. Trước khi xuất chunk của chương đó, khôi phục manifest gốc cạnh pending_chunks_chN.jsonl rồi chạy lại stage4.py open với cùng run và workspace. Mọi chương review có mặt trong danh sách val đều bị loại khỏi train. `--review-limit N` giới hạn chunk mới và ưu tiên chunk có bản sửa do người đọc gắn `meaning`. Xem số đủ điều kiện, bị loại, thực xuất trong `export_report.md`.

Lệnh thứ hai chạy trên máy train. Thay danh sách chương bằng các chương mới của đợt này. Replay lấy 25% số mẫu cũ còn lại sau lọc kiểu. Trong fixture CPU, export tạo 3 chunk mới (2 có sửa, 1 có sửa nghĩa) và 8 mẫu cũ. Selector lấy 3 mới + 2 replay; với limit 1, export chỉ ghi 1 chunk mới có sửa nghĩa.

### Đánh giá trước và sau khi học lại

Stage 4 dùng chung trainer Stage 2. Mặc định `--batch-size 4` dịch bốn chunk mỗi lô đánh giá. Tham số `--batch` điều khiển huấn luyện. Với Gemma-4-E4B, dùng cùng bundle và cùng tham số sinh để đo mức quên trên val không nhãn. Ví dụ dưới đây giả định hai adapter đã có trên máy và các thư mục đầu ra mới.

```powershell
python src/STAGE2_FINE_TUNE_MODEL/stage2.py --data-dir output/stage4-export/drive_bundle --eval-only --adapter-dir runs/previous/adapter --tag _before --eval-sets unlabeled --batch-size 4
python src/STAGE2_FINE_TUNE_MODEL/stage2.py --data-dir output/stage4-export/drive_bundle --eval-only --adapter-dir runs/after/adapter --tag _after --eval-sets unlabeled --batch-size 4
python -m src.STAGE2_FINE_TUNE_MODEL.evaluation.paired_compare runs/gemma-4-e4b_after runs/gemma-4-e4b_before --set unlabeled --by-chapter
```

### Đọc và sửa bằng Excel (cùng việc với TXT, kể cả chương không có bản người)

Excel chỉ là cách đọc dễ hơn. **Sửa trên Excel là sửa trên TXT**: `s3_review_sync.py` ghi lựa chọn của bạn vào đúng file `_review.txt` rồi sinh lệnh `stage4.py save`. Mọi thứ khác (mốc đọc, cờ, mã lỗi, chốt chương, export, replay) vẫn là của `stage4.py`. Cách này dùng được cho cả chương 250 trở đi: khi không có bản người, cột `Bản người` để trống.

> Đây **không phải** sheet `Review` của `ctx.py review-export` ở phần "Quy trình Excel đã có" bên dưới. Hai file Excel khác nhau, không dùng chung.

**Bước 1 · Mở chương như bình thường.** Chạy `stage4.py open ... --translated <thư mục kết quả dịch>` (xem phần đầu tài liệu).

**Bước 2 · Tạo Excel từ chính run đó** (cần kết nối DB, cùng môi trường với `s3_compare.py`):

```powershell
python src/STAGE3_TRANSLATE/s3_review_sheet.py --chapter 104-105 `
  --runs r2=output/ch104-105_r2-gemma-4-e4b-ch1-90-full-v1 `
  --out output/review/doc_104_105.xlsx
```

Thêm một lần `--runs r0=<thư mục khác>` để có cột bản máy thứ hai đọc song song. Cột `Ưu tiên` luôn tính từ lần chạy đầu. Sheet `Đọc` liệt kê mọi đoạn (kể cả đoạn thiếu bản người hoặc thiếu bản máy) theo thứ tự chương-đoạn; `Mã` có dạng `104-61`, cùng kiểu số đoạn với TXT. Sheet `Hướng dẫn` ghi công thức `Ưu tiên`; `Tổng quan` và `Thuật ngữ` để xem nhanh. `Ưu tiên` chỉ gợi ý đọc trước (chrF thấp, xưng hô khác bản người, thuật ngữ máy bỏ sót, độ dài lệch), không phải kết luận.

**Bước 3 · Điền bốn cột xanh bên phải:**

| `Quyết định` | Trong TXT | Với `stage4.py save` |
|---|---|---|
| giữ bản người | đoạn lấy chữ ở cột `Bản người` | không cờ |
| giữ bản máy | giữ hoặc trả về bản máy | không cờ |
| sửa tay | đoạn lấy chữ ở cột `Bản final` (có `Bản final` mà bỏ trống `Quyết định` cũng tính là sửa tay) | không cờ |
| cần rule/glossary | không đổi chữ | `--flag` |
| bỏ qua / trống | không làm gì | không làm gì |

`Loại lỗi` (`pronoun`, `terminology`, `missing`, `style`, `meaning`, `other`) thành `--error đoạn=mã` cho mọi dòng có điền. Cách ánh xạ cờ này suy ra từ `stage4.py`; `review_store.py` chưa được đối chiếu kỹ.

**Bước 4 · Đồng bộ vào TXT và lưu:**

```powershell
# chỉ xem: in số đoạn sẽ đổi, xung đột, lỗi nhập liệu và lệnh save
python src/REVIEW_TRANSLATION/s3_review_sync.py --xlsx output/review/doc_104_105.xlsx --chapter 104 --workspace output/review/blue-archive

# ghi vào TXT (có bản sao .bak) và chạy luôn stage4.py save
python src/REVIEW_TRANSLATION/s3_review_sync.py --xlsx output/review/doc_104_105.xlsx --chapter 104 --workspace output/review/blue-archive --upto 61 --apply --run

# chốt chương
python src/REVIEW_TRANSLATION/s3_review_sync.py --xlsx output/review/doc_104_105.xlsx --chapter 104 --workspace output/review/blue-archive --upto 126 --done --apply --run
```

Lệnh `save` luôn được in và ghi vào `chuong_N_save_command.txt` cạnh file review. Bạn tự đặt `--upto` (script chỉ gợi ý đoạn cuối của dãy đoạn đã quyết định liên tục từ đầu), vì bạn có thể nhảy sang đoạn `Cao` trước. `--upto`, `--done` và `--force` chỉ dùng khi một chương. Chạy lại sau khi đổi quyết định là an toàn: chỉ ghi phần thay đổi, và khi chương đã từng lưu (revision lớn hơn 0) script thêm `--unflag` cho các đoạn đã quyết định không cần cờ.

**Những chỗ script chủ động chặn** (không ghi gì khi gặp lỗi nhập liệu):

- Bản máy trong Excel khác baseline của Stage 4 (Excel từ run khác). Dùng `--ignore-run-mismatch` chỉ khi chắc chắn.
- Đoạn mà TXT đã được sửa tay khác cả bản máy lẫn lựa chọn trong Excel: bỏ qua và liệt kê là xung đột. `--force-overwrite` để Excel ghi đè.
- "giữ bản người" mà `Bản người` trống, "sửa tay" mà `Bản final` trống, quyết định hoặc mã lỗi không nhận ra.
- Ghi TXT xong được đọc lại bằng chính bộ đọc của Stage 4 để kiểm tra; hai dòng đầu, nhãn `[chương-đoạn]`, dấu `⚠` và `***` giữ nguyên.

Nên sửa `Bản final` thay vì sửa cột `Bản người`, để còn giữ nguyên mốc so sánh. Sửa trên Excel rồi sửa tiếp trên TXT cũng được, miễn là cùng đoạn đó thì lần đồng bộ sau sẽ báo xung đột thay vì ghi đè.

#### Gắn bản dịch người vào DB (chỉ cho chương có bản người)

Chương nhập bằng `s3_ingest.py` chỉ có tiếng Anh, nên cột `TargetVI` trống và `s3_compare.py`, cột `Bản người` đều rỗng. Điền bản người bằng:

```powershell
# chạy thử (mặc định, không lưu); csv cho thấy đoạn nào bị bỏ vì căn thấp hoặc bị gộp
python src/STAGE3_TRANSLATE/s3_attach_gold.py --vi <file_vi.txt> --chapters 104-105 --csv output/attach_104_105.csv
python src/STAGE3_TRANSLATE/s3_attach_gold.py --vi <file_vi.txt> --chapters 104-105 --apply
# gỡ lại khi so xong (từ chối nếu chương có đoạn đã xác nhận nhãn)
python src/STAGE3_TRANSLATE/s3_attach_gold.py --chapters 104-105 --detach --apply
```

Script chỉ `UPDATE TargetVI` của đoạn đang trống; không đụng `SourceEN`, số đoạn, nhãn, `Flags`, trạng thái chương. Chương có rủi ro căn đoạn trên 15% bị bỏ qua; cặp căn độ tin cậy thấp và đoạn bị gộp không được điền (`--include-low` để điền cả cặp thấp). Đoạn thiếu bản người làm chunk chứa nó bị loại khi export, nên nên điền tay các đoạn thiếu nếu muốn giữ chunk. **Cảnh báo:** đoạn chưa xác nhận nhãn mà có `TargetVI` sẽ được `step12_export.py` đưa vào train kiểu unlabeled. Chương dùng làm tập kiểm tra phải nằm trong `--val` khi export, hoặc phải `--detach` trước khi export.

#### Kế hoạch theo khối chương đang dùng (91–250)

Model chính: Gemma 4 E4B, train với `scope=chapter`. Tiếp tục từ adapter ch.1–90; chu kỳ 20 hoặc 50 chương.

1. Chọn vài chương cố định trong 91–250 làm val, không bao giờ train. Dùng đúng cùng `--val` và cùng bundle khi so các adapter.
2. Mỗi khối: dịch bằng adapter hiện tại, so với bản người (`s3_compare.py`) hoặc đọc bằng Excel ở trên, ghi lại lỗi hay gặp; **sau đó mới** train khối đó. Như vậy mỗi lần đo là dữ liệu chưa thấy.
3. Dữ liệu train của khối là bản đã biên tập (bản người sau khi bạn sửa, hoặc bản máy đã sửa ở chương không có bản người).
4. Chỉ đặt `IsActive` cho adapter mới khi đạt trên val cố định, theo cổng ở mục 11.

Các lệnh `compare_models.py` ở phần "Xuất dữ liệu TXT" ghi `--model qwen3-4b`. Với Gemma 4 E4B, đổi `--model`, `--init-adapter` và `--rank` cho khớp adapter ch.1–90; dùng preset `gemma-4-e4b` trong `src/STAGE2_FINE_TUNE_MODEL/training/model_adapter.py`.

**Đã kiểm chứng:** `s3_review_sheet.py` (4 test), `s3_review_sync.py` (9 test) và `s3_attach_gold.py` (6 test) chạy bằng dữ liệu giả. Chưa chạy với SQL Server thật, `stage4.py save` thật hay GPU. `s3_review_sheet.py` nhập `s3_compare.py`, nên cần cùng môi trường với `s3_compare.py` (có `openpyxl`, `quality_checks.py`).

## Quy trình Excel và luyện lại đã có

> Phần dưới mô tả quy trình Excel của `ctx.py` (`review-export` / `review-import`, sheet `Review`). Nó tách khỏi phần "Đọc và sửa bằng Excel" ở trên, và các lệnh tại đây chưa được chạy lại với Stage 3 strict.

> Tài liệu đọc để hiểu toàn bộ Stage 4. Khớp với template **v2** và các lệnh `review-export`, `review-import`, `train-status`, `compare-models`, `import-model`, `export-train` trong `ctx.py`.
> Đọc kèm `PROJECT_BLUEPRINT.md` (lộ trình, module) và `STAGE3_NEW_CHAPTER.md` (nơi sinh ra bản nháp và file đọc có số đoạn).

---

## 0. Đọc nhanh

**Stage 4 biến những chỗ bạn thấy dịch sai khi đọc thành dữ liệu để model tốt hơn.** Công của bạn tỉ lệ với số lỗi bạn muốn sửa, không tỉ lệ với số chương.

```
 đọc chNNN_vi_numbered.txt  ──►  ghi lại số đoạn sai (101-57, 101-60:63)
        │
        ▼  review-export        xuất CẢ chunk chứa đoạn đó thành một sheet Excel
 sửa sheet (bản dịch + nhãn đoán sẵn)  ──►  gõ Y
        │
        ▼  review-import        bản đã sửa thành dữ liệu "gold"; ghi lịch sử sửa
        │
        ▼  train-status         "đã đủ chunk mới để cân nhắc train lại chưa?" (chỉ báo)
        │
        ▼  (khi BẠN muốn)       export-train → notebook 01 → import-model --activate
                                adapter mới được so với adapter cũ trên tập val cố định;
                                tệ hơn thì KHÔNG được tự kích hoạt
```

**Năm điều quan trọng nhất cần nhớ**

1. **Báo lỗi theo đoạn** (số `chương-đoạn` trong file có số). Máy tự tìm chunk chứa đoạn đó.
2. **Sheet điền sẵn bản nháp** và nhãn đoán sẵn; bạn chỉ sửa chỗ sai và kiểm nhãn.
3. **Chỉ chunk bạn đã review mới thành dữ liệu train.** Bản nháp chưa sửa không bao giờ.
4. **Train lại khi bạn muốn.** Hệ thống chỉ đếm số chunk mới và gợi ý.
5. **Adapter mới phải qua cổng so sánh** trên tập val cố định trước khi được kích hoạt.

---

## 1. Stage 4 nằm ở đâu

| Stage | Việc | Nơi chạy |
|---|---|---|
| 1, 1.5 | Chuẩn bị dữ liệu, gán nhãn tay (chương 1–2) | local |
| 2 | Fine-tune, ra adapter | Colab |
| 3, 3.5 | Đưa chương mới vào, dịch, ghép file đọc | local + Colab |
| **4** | **Review chunk sai, học lại, so adapter** | **local + Colab (khi train lại)** |

Stage 4 là **chế độ luyện**: không bắt buộc. Nếu chỉ muốn đọc thì dừng ở Stage 3.5 + `merge`.

---

## 2. Khái niệm nền

| Khái niệm | Giải thích |
|---|---|
| **Bản nháp (draft)** | bản dịch của model (`DraftVI`), chưa được duyệt |
| **Gold** | bản dịch bạn đã xem và xác nhận (`TargetVI`), dùng để train |
| **Review sheet** | file Excel gồm các chunk bạn muốn sửa |
| **Correction** | một dòng lịch sử: bản nháp → bản đã sửa (`TranslationCorrections`) |
| **`AlignConf = review`** | đánh dấu đoạn có bản dịch gold do **bạn** review ở Stage 4 |
| **`IsReviewed`** | cờ của chunk (`TranslationChunks`): đã review đủ, được bảo vệ khỏi bị ghi đè |
| **Tập val cố định** | các chương không bao giờ dùng để train, chỉ để so adapter |
| **Cổng kích hoạt** | `import-model --activate` từ chối kích hoạt adapter tệ hơn adapter đang dùng |
| **"Quên" (catastrophic forgetting)** | train riêng trên một ít chunk sai làm model lệch và quên điều đã học |

---

## 3. Luồng hoạt động

| Bước | Ai làm | Công cụ | Đầu vào | Đầu ra |
|---|---|---|---|---|
| 1. Báo lỗi | Bạn | đọc `chNNN_vi_numbered.txt` | file đọc có số đoạn | danh sách số đoạn (`101-57`) |
| 2. Xuất sheet | Tool | `review-export --refs …` | số đoạn | `out/review/review_<giờ>.xlsx` |
| 3. Sửa | Bạn | Excel | sheet | sheet đã sửa, `confirmed = Y` |
| 4. Nhập | Tool | `review-import --file …` | sheet đã sửa | `TargetVI` (gold), nhãn, corrections, `IsReviewed`, `review_import_report.md` |
| 5. Xem tiến độ | Tool | `train-status` | DB | số chunk mới, gợi ý |
| 6. Train lại | Bạn quyết | `export-train` + notebook 01 | DB | adapter mới + `model_info.json` |
| 7. Đổi adapter | Tool | `import-model --activate` | `model_info.json` | kích hoạt nếu không tệ hơn |

**Một vòng điển hình:**

```
# đọc out/reading/ch101_vi_numbered.txt, ghi lại: 101-57  101-60:63  103-12
python -m src.STAGE2_FINE_TUNE_MODEL.legacy_ctx.cli review-export --refs "101-57,101-60:63,103-12" --out out
#   -> mở out/review/review_....xlsx, sửa, gõ Y ở cột confirmed, lưu
python -m src.STAGE2_FINE_TUNE_MODEL.legacy_ctx.cli review-import --file out/review/review_....xlsx
python -m src.STAGE2_FINE_TUNE_MODEL.legacy_ctx.cli train-status
# khi bạn muốn train lại:
python -m src.STAGE2_FINE_TUNE_MODEL.legacy_ctx.cli export-train --out out                 # tập val lấy từ seed/val_chapters.txt
#   -> upload out/drive_bundle, chạy notebook 01, tải model_info.json
python -m src.STAGE2_FINE_TUNE_MODEL.legacy_ctx.cli import-model --file model_info.json --activate
```

---

## 4. Cấu trúc file

```
seed/
└─ val_chapters.txt           tập val CỐ ĐỊNH, ví dụ "10-12" (dòng bắt đầu bằng # là ghi chú)
out/
├─ reading/chNNN_vi_numbered.txt        (Stage 3) nơi bạn tra số đoạn
├─ review/review_<giờ>.xlsx             sheet review (mỗi lần xuất một file)
└─ review_import_report.md              báo cáo sau khi nhập sheet
```

Bảng DB liên quan:

| Bảng / cột | Vai trò ở Stage 4 |
|---|---|
| `ChapterParagraphs.TargetVI` | bản gold (ghi khi `review-import`) |
| `ChapterParagraphs.DraftVI` | bản nháp (giữ nguyên làm lịch sử) |
| `ChapterParagraphs` nhãn (`SpeakerId`, `ListenerId`, `SceneState`, `LabelMode`) | nhãn bạn xác nhận |
| `ChapterParagraphs.AlignConf = review` | đoạn gold do bạn review |
| `TranslationCorrections` | mỗi lần bạn sửa một đoạn: nháp, bản sửa, loại lỗi, ghi chú |
| `TranslationChunks.IsReviewed` | chunk đã review đủ |
| `ModelVersions.EvalResult` | số đo trên tập val (kèm danh sách chương val) |

---

## 5. Bước 1 · Báo lỗi bằng số đoạn

Mở `chNNN_vi_numbered.txt`: mỗi đoạn bắt đầu bằng `[chương-đoạn]`, ví dụ `[101-57]`. Khi thấy sai, ghi lại số đó.

Cú pháp danh sách (dùng cho `--refs` hoặc `--refs-file`):

| Viết | Nghĩa |
|---|---|
| `101-57` hoặc `[101-57]` | đoạn 57 của chương 101 (dán thẳng từ file được) |
| `101-60:63` | các đoạn 60 đến 63 của chương 101 |
| ngăn cách | dấu phẩy, khoảng trắng, xuống dòng hoặc dấu chấm phẩy |

Viết sai cú pháp thì lệnh báo rõ chỗ sai và dừng.

`--refs-file` tiện khi bạn ghi dần trong một file TXT trong lúc đọc.

---

## 6. Bước 2 · `review-export`

```
python -m src.STAGE2_FINE_TUNE_MODEL.legacy_ctx.cli review-export --refs "101-57,101-60:63" [--refs-file refs.txt] [--out out]
```

### 6.1 Máy chọn gì

- Với mỗi đoạn bạn báo, tìm **chunk chứa nó** bằng đúng cách chia chunk dùng khi dịch (tối đa 14 đoạn hoặc 1.800 ký tự, cắt ở đầu cảnh). Nhiều đoạn cùng chunk thì chỉ xuất chunk một lần.
- Xuất **cả chunk**, vì dữ liệu train ở mức chunk và nhãn từng đoạn phải đi cùng nhau.

### 6.2 Các cột của sheet `Review`

| Cột | Ai điền | Ý nghĩa |
|---|---|---|
| `chunk`, `chapter`, `para` | tool | vị trí. **Không sửa** |
| `flagged` | tool | `Y` = đoạn bạn báo (tô đỏ) |
| `mode` | tool đoán, bạn sửa | `speech`/`thought`/`narration`/`system`/`sfx` |
| `speaker`, `listener`, `state` | tool đoán, bạn sửa | nhãn (ô vàng là **đoán**) |
| `confirmed` | **bạn** | gõ `Y` cho mọi dòng bạn đã xem |
| `error_type` | bạn (tuỳ chọn) | `pronoun`, `emotion`, `terminology`, `meaning`, `style`, `missing`, `other` |
| `draft_vi` | tool | bản nháp của model. **Không sửa** |
| `target_vi` | bạn sửa | điền sẵn bằng bản nháp (hoặc bản gold nếu đã review trước đó) |
| `source_en` | tool | câu gốc. **Không sửa** |
| `qa_flags` | tool | cờ QA lúc nhập bản nháp (chunk nên xem kỹ chỗ nào) |
| `rule_hint` | tool | gợi ý: rule ứng viên nào bao trùm các đại từ trong bản nháp |
| `note` | bạn | ghi chú tự do (lưu vào lịch sử sửa) |

Hai sheet phụ: `Hướng dẫn` và `Lists` (danh sách cho dropdown).

### 6.3 Nhãn đoán sẵn: độ tin cậy

Nhãn được điền bằng luật đơn giản (ô vàng). Đo trên dữ liệu chương 1–2 của bạn: loại đoạn (`mode`) đúng 100%, người nói ~54%, người nghe ~51%. Vì vậy **hãy kiểm lại nhãn** của mọi đoạn thoại. Cột `rule_hint` giúp đoán nhanh: nếu bản nháp dùng "ngươi", gợi ý sẽ là những cặp có rule dùng "ngươi" (ví dụ `Group→Sensei[hostile]`).

Nếu một đoạn đã có nhãn tay từ trước (chương 1–2 hoặc lần review trước), sheet dùng nhãn đó, không đoán lại.

Muốn trợ giúp thêm (như bạn đã nói "có thể bổ sung nếu cần"): hướng dễ nhất là dùng thêm tín hiệu từ bản dịch để gợi ý người nói chính xác hơn; chưa làm.

---

## 7. Bước 3 · Sửa sheet

Cách làm nhanh nhất:

1. Đọc `draft_vi` cạnh `source_en`; chỉ sửa `target_vi` ở dòng sai.
2. Kiểm `speaker`/`listener`/`state` cho các dòng `speech` và `thought`.
3. Gõ **`Y` ở cột `confirmed` cho MỌI dòng của chunk** (kể cả dòng không sửa). Chỉ dòng `Y` được nhập.
4. (Tuỳ chọn) điền `error_type` và `note` ở dòng bạn sửa.

Quy tắc ảnh hưởng đến cách chunk được dùng làm dữ liệu:

| Tình huống trong chunk | Kết quả |
|---|---|
| Mọi dòng `Y`, mọi đoạn thoại/suy nghĩ có `speaker` | dùng được **cả dạng có nhãn lẫn không nhãn** |
| Mọi dòng `Y`, nhưng có đoạn thoại bỏ trống `speaker` | chỉ dùng **dạng không nhãn** (vẫn có giá trị) |
| Còn dòng chưa `Y` | chunk **chưa đủ**: các dòng `Y` vẫn được lưu nhưng chunk chưa được dùng để train |
| Không sửa dòng nào, chỉ xác nhận | chunk vẫn thành gold (bạn đã xem và thấy đúng) |

Không đổi các cột `chunk`, `chapter`, `para`, `source_en`, `draft_vi`.

---

## 8. Bước 4 · `review-import`

```
python -m src.STAGE2_FINE_TUNE_MODEL.legacy_ctx.cli review-import --file out/review/review_….xlsx [--out out] [--force]
```

### 8.1 Kiểm tra trước khi ghi

Lỗi thì **dừng, chưa ghi gì vào DB** (hoặc bỏ qua các dòng lỗi nếu dùng `--force`):

| Lỗi | Ý nghĩa |
|---|---|
| đoạn không có trong DB | sheet từ DB khác, hoặc chương đã bị xóa |
| `source_en` khác DB | bản gốc đã đổi sau khi xuất sheet (nhãn/bản sửa có thể không còn khớp) |
| `mode` không hợp lệ | gõ sai |
| `target_vi` trống | dòng `Y` nhưng không có bản dịch |

Cảnh báo (vẫn ghi): `state` lạ, `error_type` lạ (bỏ qua loại lỗi).

### 8.2 Ghi gì

| Nơi ghi | Nội dung |
|---|---|
| `ChapterParagraphs` | `TargetVI` = bản bạn sửa; nhãn; `AlignConf = review`; `LabelMode = full` + `IsConfirmed = 1` nếu đủ nhãn (đoạn thoại/suy nghĩ phải có `speaker`), ngược lại `none` |
| `TranslationCorrections` | **một dòng cho mỗi đoạn có bản sửa khác bản nháp**: nháp, bản sửa, loại lỗi, ghi chú, đã duyệt. Nếu bạn không chọn `error_type`: tự đặt `pronoun` khi bộ đại từ khác nhau, ngược lại `other` |
| `TranslationChunks` | khi **mọi đoạn** của chunk đã là gold: `IsReviewed = 1` và `TargetVI` = bản đã sửa |

### 8.3 An toàn

- **Nhập lại cùng sheet không nhân đôi** lịch sử sửa.
- **`import-translated` không ghi đè chunk đã review** (trừ khi dùng `--overwrite-reviewed`).
- Chương thuộc **tập val cố định** được cảnh báo: sửa ở đó làm đổi tập đo.

### 8.4 Báo cáo `review_import_report.md`

Số dòng nhập (có nhãn / chưa đủ nhãn), số bản sửa, phân bố loại lỗi, số chunk đã review đủ (kèm "có nhãn"/"không nhãn"), danh sách chunk chưa đủ dòng `Y`.

---

## 9. Chunk đã review trở thành dữ liệu train như thế nào

`export-train` làm việc **theo từng chunk**, không theo từng chương:

| Điều kiện | Biến thể được tạo |
|---|---|
| Mọi đoạn có bản gold **và** đủ nhãn tay | **có nhãn** + **không nhãn** |
| Mọi đoạn có bản gold, không đủ nhãn | chỉ **không nhãn** |
| Còn đoạn chỉ có bản nháp | **không dùng** |

Các điểm cần biết:

- Chunk review dùng chung quy tắc cắt chunk với lúc dịch nên khớp từng đoạn với chunk bạn đã review. **Đừng chạy `build-context` giữa `review-export` và `export-train`**: nó có thể thêm điểm cắt mới theo nhãn bạn vừa gán và làm lệch ranh giới chunk.
- Đoạn gold do bạn review **không bị lọc** bởi bước kiểm "ghép tự động đáng ngờ" (vì không phải ghép tự động).
- `<prev>` khi train chỉ dùng bản gold của đoạn trước; nếu đoạn trước chỉ có bản nháp thì mẫu không có `<prev>`.
- Chương thuộc tập val **không** vào train; ở val chỉ xuất dạng không nhãn.
- Các chunk của bạn được **cộng thêm** vào kho dữ liệu: chương 1–2 có nhãn, chương nhập tự động có bản dịch gold (nếu bạn đã nạp), và các chunk đã review.

---

## 10. Khi nào train lại

### 10.1 `train-status`

```
python -m src.STAGE2_FINE_TUNE_MODEL.legacy_ctx.cli train-status
```

In ra: tập val cố định hiện tại; adapter đang dùng (số mẫu, ngày tạo); số chunk gold ngoài tập val theo nguồn (gán nhãn tay / nhập tự động / review Stage 4); số chunk **đã review mới kể từ adapter đang dùng**; và gợi ý so với ngưỡng (`RETRAIN_MIN_NEW_CHUNKS` trong `config.py`, mặc định 30).

Ngưỡng chỉ là **gợi ý**: bạn có thể train lại bất cứ lúc nào.

### 10.2 Cách train lại

Chạy đúng như lần đầu: `export-train` → upload `drive_bundle` → notebook 01. Notebook **train lại từ model gốc trên toàn bộ kho dữ liệu**, không chỉ trên chunk sai.

**Vì sao không chỉ train trên chunk sai:** chunk sai là những ca khó nên dữ liệu bị méo; train riêng trên chúng làm model lệch và "quên" những gì đã học. Train lại toàn bộ chậm hơn nhưng an toàn, và với dữ liệu hiện tại thời gian train còn ngắn.

**Chưa làm:** khi kho dữ liệu lớn đến mức train lại toàn bộ quá lâu, phương án thay thế là train tiếp trên adapter cũ với chunk mới trộn ~20–30% dữ liệu cũ. Phương án này chưa được code; sẽ làm khi bạn đo thấy thời gian train thật sự là vấn đề.

---

## 11. Tập val cố định và cổng so adapter

### 11.1 Tập val

`seed/val_chapters.txt` ghi các chương dùng làm val (ví dụ `10-12`). Khi bạn không truyền `--val-chapters`, `export-train` đọc file này. `--val-chapters none` để tắt val; `--val-chapters 10-12` để ghi đè tạm thời.

Nguyên tắc: **các chương này không bao giờ vào train**; val luôn ở dạng **không nhãn** (đúng dạng dùng khi đọc).

### 11.2 So adapter mới với adapter cũ

Notebook 01 ghi vào `model_info.json` các số đo trên val (`val_loss`, `pronoun_set_exact_rate`, `pronoun_set_jaccard`, `para_ok_rate`) cùng **danh sách chương val**. `import-model` lưu chúng vào `ModelVersions.EvalResult`.

Khi chạy `import-model --activate`:

| Kết quả so sánh | Hành vi |
|---|---|
| Chưa có adapter nào đang dùng | kích hoạt |
| **Không tệ hơn** (cùng tập val) | kích hoạt |
| **Tệ hơn** (cùng tập val) | **KHÔNG kích hoạt**, vẫn ghi vào `ModelVersions`, in lý do; dùng `--force` để ép |
| **Không so sánh được** (tập val khác hoặc chưa ghi) | kích hoạt kèm cảnh báo |

**"Tệ hơn" nghĩa là** (một trong ba, dung sai mặc định):

| Chỉ số | Điều kiện coi là tệ hơn |
|---|---|
| `pronoun_set_exact_rate` | giảm hơn 0,02 |
| `para_ok_rate` | giảm hơn 0,05 |
| `val_loss` | tăng hơn 10% |

Các dung sai nằm trong `compare_metrics` (`ctx.py`); chỉnh nếu thấy quá chặt hoặc quá lỏng.

`compare-models [--new ID --old ID]` in bảng so sánh hai adapter bất kỳ (mặc định: adapter mới nhất với adapter đang dùng).

### 11.3 Hạn chế cần biết

- Val chỉ vài chương nên **số đo có nhiễu** (dịch lấy mẫu ngẫu nhiên, ít mẫu). Chênh lệch nhỏ không có ý nghĩa; dung sai ở trên để tránh đổi qua đổi lại vì nhiễu.
- Chỉ so được khi **cùng danh sách chương val**. Đổi tập val thì số cũ không còn so sánh được.
- `pronoun_set_exact_rate` đo độ trùng **bộ đại từ** với bản dịch gốc, không đo chất lượng văn. Nó cần đi kèm việc bạn **đọc vài chunk** của adapter mới.

---

## 12. Đã kiểm chứng

`python selftest_stage4.py <xlsx> <bản_gốc.txt>` (SQLite, model giả, chỉnh sửa sheet mô phỏng):

| Kiểm tra | Kết quả |
|---|---|
| Phân tích số đoạn (`[3-57]`, `3-60:62`, sai cú pháp) | đúng; sai cú pháp bị từ chối |
| Đọc `val_chapters.txt` (ghi chú, khoảng, số lẻ) | `[10, 11, 12, 15]` |
| `review-export` theo đoạn | xuất **cả chunk** (14 dòng), đúng 2 dòng báo lỗi, bản dịch điền sẵn bằng bản nháp, có nhãn đoán |
| `review-import` | `TargetVI` = bản sửa; đủ nhãn thành `full`; 2 bản sửa ghi vào lịch sử (loại `pronoun`); chunk `IsReviewed = 1` |
| Nhập lại cùng sheet | không nhân đôi lịch sử sửa |
| `import-translated` sau review | **không ghi đè** chunk đã review |
| Sheet có nguồn bị đổi | bị từ chối |
| `export-train` sau review | chỉ chunk đã review của chương đó, **cả hai dạng**; không có chữ của bản nháp sai |
| `train-status` | báo đúng tập val, adapter, số chunk |
| Cổng kích hoạt | adapter tệ hơn **không** được kích hoạt; `--force` ép được; adapter tốt hơn kích hoạt; tập val khác thì cảnh báo không so sánh được |

---

## 13. Hỏi nhanh, đáp nhanh

**Tôi phải gán nhãn bao nhiêu?**
Chỉ cho các chunk bạn báo sai, và chỉ đoạn thoại/suy nghĩ (lời dẫn, tiếng động, hệ thống tự đúng). Nhãn đã được đoán sẵn để bạn sửa.

**Nếu tôi không muốn gán nhãn cho một chunk?**
Để trống `speaker`, vẫn `Y`: chunk chỉ dùng làm mẫu không nhãn.

**Có bắt buộc phải điền `error_type` không?**
Không. Nếu để trống, hệ thống tự đặt `pronoun` hoặc `other`.

**Sau khi review, bản dịch trong file đọc có đổi không?**
Chạy lại `merge`: bản đã duyệt (`TargetVI`) được ưu tiên hơn bản nháp.

**Tôi sửa nhầm một chunk, làm sao hoàn tác?**
Xuất lại chunk đó bằng `review-export`, sửa lại và nhập. `TargetVI` được cập nhật; lịch sử sửa cũ vẫn lưu.

**Có tự train lại khi đủ chunk không?**
Không. `train-status` chỉ gợi ý; bạn quyết định.

**Adapter mới tệ hơn thì sao?**
Nó vẫn được ghi vào `ModelVersions` nhưng không được kích hoạt, nên các lần dịch sau vẫn dùng adapter cũ.

---

## 14. Lỗi thường gặp

| Hiện tượng | Nguyên nhân | Cách xử lý |
|---|---|---|
| `Không hiểu '…': dạng đúng là 101-57…` | sai cú pháp danh sách đoạn | sửa theo mục 5 |
| `Không tìm thấy đoạn nào trong DB` | số chương/đoạn không có | kiểm lại số trong file có số đoạn |
| `source_en khác DB` (import) | bản gốc đã đổi sau khi xuất sheet | xuất sheet lại |
| `target_vi trống` | dòng `Y` nhưng chưa có bản dịch | điền bản dịch hoặc bỏ `Y` |
| `chunk CHƯA đủ dòng Y` | bỏ sót dòng chưa xác nhận | gõ `Y` cho mọi dòng của chunk rồi nhập lại |
| `train-status` báo "CHƯA CÓ tập val" | `seed/val_chapters.txt` trống | điền các chương val (ví dụ `10-12`) |
| `KHÔNG kích hoạt adapter mới` | tệ hơn adapter đang dùng | xem số đo; thêm dữ liệu/chỉnh; hoặc `--force` nếu chấp nhận |
| `không so sánh được` | tập val khác hoặc chưa ghi | bình thường khi đổi tập val; kiểm tra bằng cách đọc chunk |
| Cảnh báo chương val khi review | đang sửa chương trong tập val | cân nhắc đổi tập val hoặc bỏ sửa |

---

## 15. Danh sách kiểm tra

**Một đợt review**
- [ ] Đã ghi số đoạn sai từ `chNNN_vi_numbered.txt`.
- [ ] `review-export` xong, mở sheet; sửa `target_vi`, kiểm nhãn.
- [ ] Gõ `Y` ở **mọi** dòng của chunk.
- [ ] `review-import`; đọc `review_import_report.md` (chunk nào chưa đủ).

**Trước khi train lại**
- [ ] `train-status`: đủ chunk mới theo ý bạn.
- [ ] `seed/val_chapters.txt` có tập val (và bạn không sửa chương val).
- [ ] Đã `export-train` và upload nguyên `drive_bundle`.

**Sau khi train**
- [ ] `import-model --activate`; đọc bảng so sánh.
- [ ] Đọc vài chunk dịch thử của adapter mới trước khi dựa vào nó.

---

## 16. Thuật ngữ

| Từ | Nghĩa |
|---|---|
| Review | xem và sửa chunk dịch sai |
| Gold | bản dịch đã duyệt, dùng để train |
| Draft / nháp | bản dịch của model chưa duyệt |
| Correction | lịch sử một lần sửa |
| Val cố định | chương chỉ để đo, không train |
| Cổng kích hoạt | kiểm tra adapter mới không tệ hơn trước khi dùng |
| `AlignConf = review` | đoạn gold do bạn review |

---

## 17. Câu hỏi tự kiểm tra

1. Vì sao `review-export` xuất cả chunk thay vì chỉ đoạn bạn báo?
2. Chuyện gì xảy ra với chunk khi bạn chỉ gõ `Y` ở một nửa số dòng?
3. Một chunk đủ nhãn khác chunk không đủ nhãn ở điểm nào khi thành dữ liệu train?
4. Vì sao bản nháp chưa sửa không bao giờ vào dữ liệu train?
5. Vì sao train lại trên toàn bộ kho thay vì chỉ trên chunk sai?
6. `import-model --activate` từ chối khi nào, và bạn làm gì nếu vẫn muốn đổi?
7. Vì sao chỉ so được hai adapter khi cùng tập val?
8. Vì sao không nên chạy `build-context` giữa `review-export` và `export-train`?

---

## 18. Chưa kiểm chứng và hạn chế

- Các ô GPU của notebook 01 và SQL Server thật chưa được chạy ở môi trường soạn thảo; toàn bộ logic Stage 4 được chạy thử bằng SQLite với model giả và chỉnh sửa sheet mô phỏng.
- Chưa có phương án "train tiếp có phát lại dữ liệu cũ"; hiện mỗi lần train lại là từ model gốc.
- Nhãn đoán sẵn chỉ đúng khoảng một nửa nên bạn vẫn phải kiểm; chưa có gợi ý nhãn mạnh hơn.
- Ngưỡng 30 chunk và các dung sai của cổng kích hoạt là điểm xuất phát chưa được hiệu chỉnh trên dữ liệu thật.
- Chưa đo xem lượng chunk đã review bao nhiêu thì adapter cải thiện rõ rệt; chỉ biết khi có dữ liệu thật.
