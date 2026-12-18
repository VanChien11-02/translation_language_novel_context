# Pilot runbook: chạy thử toàn bộ vòng với vài chục chương

> Tài liệu thử nghiệm cũ dùng ctx.py. Với run hiện tại, xem [Stage 3](../STAGE3_TRANSLATE/README.md) và [Stage 4 qua Excel](STAGE4_EXCEL_QUICKSTART.md).

> Làm theo thứ tự. Mỗi bước có **lệnh**, **cái cần nhìn**, và **khi nào dừng**. Cuối tài liệu là danh sách thứ cần gửi lại để quyết định có nạp cả 100 chương hay không.
> Các phần dùng GPU Colab và SQL Server thật **chưa được chạy thử** ở môi trường soạn thảo; toàn bộ logic đã chạy qua selftest trên SQLite.

---

## 0. Pilot để trả lời ba câu hỏi

| # | Câu hỏi | Cách biết |
|---|---|---|
| 1 | Nhập dữ liệu (bản gốc dán tay + bản dịch 100 chương) có suôn không? | `check-files` và `ingest_report.md` |
| 2 | Model train ở dạng không nhãn có chọn đúng xưng hô không? | `pronoun_set_exact_rate` trên các chương val |
| 3 | Bản dịch để đọc có tốt hơn Google Translate không? | bạn đọc cùng vài đoạn ở cả hai nơi |

Cỡ pilot đề xuất: **chương 1–12**. Chương 1–2 đã có nhãn tay (Excel), chương 3–12 nhập tự động. Train = 1–9, val = 10–12. Có thể ít hơn nếu dán tay nhiều quá; càng ít chương, số đo càng nhiễu.

---

## 1. Chuẩn bị file

```
data/
├─ en/en_ch3_12.txt                  bản gốc chương 3–12 (bạn dán)
├─ vi/vi_100_chuong.txt              bản dịch 100 chương (đã có)
└─ annotation_sheet_annotated.xlsx   chương 1–2 đã gán nhãn
```

**Bản gốc (`en_ch3_12.txt`)**
- Mỗi chương mở đầu bằng **một dòng riêng**: `Chapter 3` hoặc `Chapter 3: Tên chương`.
- Các đoạn cách nhau bằng dòng trống. (Nếu chỉ cách nhau một xuống dòng, công cụ tự phát hiện và xử lý.)
- Dấu phân cảnh `* * *` hoặc `***` trên một dòng riêng nếu bản gốc có.
- UTF-8. Có thể dán nhiều chương vào một file.

**Bản dịch**: mỗi chương mở đầu bằng `Chương N: …`. Chỉ cần có các chương bạn nhập (3–12); phần còn lại bị bỏ qua.

---

## 2. Kiểm tra file (chưa cần DB)

```
python -m src.STAGE2_FINE_TUNE_MODEL.legacy_ctx.cli check-files --source data/en/en_ch3_12.txt --target data/vi/vi_100_chuong.txt --chapters 3-12 --val-chapters 10-12 --out out
```

Đọc phần **Kết luận** ở cuối:

| Dòng | Ý nghĩa | Việc cần làm |
|---|---|---|
| **CHẶN: tiêu đề chương TRÙNG** | cùng số chương xuất hiện hai lần | xóa hoặc sửa bản trùng |
| **CHẶN: bạn chọn chương X nhưng bản gốc không có** | chưa dán chương đó | dán thêm hoặc bỏ khỏi `--chapters` |
| Cảnh báo: thiếu số chương trong khoảng | nhảy cóc số chương | kiểm tra có dán sót không |
| Cảnh báo: đoạn dài / ít đoạn | dán thiếu dòng trống hoặc cụt | kiểm tra chương đó |
| Cảnh báo: có bản gốc nhưng không có bản dịch | bản dịch thiếu chương | chương sẽ nhập như chưa dịch (không dùng để train) |
| Cảnh báo: ghép kém | nhiều cặp độ tin cậy thấp, thiếu dịch, hoặc gộp | xem lại chương đó trong báo cáo |

Báo cáo đầy đủ ở `out/check_files_report.md`: bảng từng chương (đoạn, ký tự, đoạn dài nhất, số lời nói/lời dẫn), bảng ghép gốc-dịch từng chương, và **ước lượng số chunk** (train/val). Lệnh trả về mã lỗi khác 0 khi có mục CHẶN.

**Dừng ở đây nếu còn mục CHẶN.**

---

## 3. Chuẩn bị DB

**Thử trước, không đụng SQL Server (khuyến nghị lần đầu):** thêm `--sqlite pilot.db` **trước tên lệnh** ở mọi lệnh bên dưới.

**SQL Server thật:** trên một DB mới hoặc bản sao.
```
python -m src.STAGE2_FINE_TUNE_MODEL.legacy_ctx.cli init-db --full
```

Đặt tập val cố định:
```
echo 10-12 > seed/val_chapters.txt
```

---

## 4. Nhập dữ liệu

```
python -m src.STAGE2_FINE_TUNE_MODEL.legacy_ctx.cli import-annotations data/annotation_sheet_annotated.xlsx     # chương 1–2 (nhãn tay)
python -m src.STAGE2_FINE_TUNE_MODEL.legacy_ctx.cli sync-seeds                                                  # rule xưng hô, thuật ngữ, nhân vật
python -m src.STAGE2_FINE_TUNE_MODEL.legacy_ctx.cli ingest --source data/en/en_ch3_12.txt --target data/vi/vi_100_chuong.txt --chapters 3-12 --out out
```

Mở `out/ingest_report.md`:

| Mục | Mong đợi |
|---|---|
| Nhập N chương, M đoạn | khớp `check-files` |
| Độ tin cậy ghép | phần lớn `high`/`mid`; `low` ít |
| Chương cần để mắt | rỗng, hoặc đúng các chương `check-files` đã cảnh báo |
| Tên riêng lạ | chỉ để biết; không bắt buộc xử lý |

Chạy lại lệnh nhập không làm hỏng gì (idempotent).

---

## 5. Xuất dữ liệu train

```
python -m src.STAGE2_FINE_TUNE_MODEL.legacy_ctx.cli export-train --out out
```
(`--val-chapters` bỏ trống thì đọc `seed/val_chapters.txt`.)

Mở `out/export_report.md`:

| Mục | Cần nhìn |
|---|---|
| Mẫu train / val | khớp ước lượng của `check-files` (cộng thêm biến thể có nhãn của chương 1–2) |
| Theo mức | có cả `chunk/có nhãn` (chương 1–2) và `chunk/không nhãn` |
| Bỏ qua | số chunk bị loại; nhiều thì xem lý do |
| Độ dài tối đa | ước lượng token lớn nhất; phải nhỏ hơn `MAX_SEQ_LEN` (3072 mặc định) |

Kết quả: thư mục `out/drive_bundle/`.

---

## 6. Train trên Colab (notebook 01)

1. Upload **nguyên thư mục** `out/drive_bundle` thành `MyDrive/ctx_translate/data/`.
2. Mở `notebooks/01_train_qwen3_qlora.ipynb`, chọn GPU, chạy tuần tự.
3. Chú ý:
   - ô **"PHẦN CÓ LOSS"** phải bắt đầu bằng `[P1]`; nếu không, báo lại ngay;
   - `train_loss` giảm; nếu `val_loss` tăng từ epoch 2 là dấu hiệu overfit;
   - cuối notebook in **tóm tắt đánh giá**: `pronoun_set_exact_rate`, `pronoun_set_jaccard`, `para_ok_rate`, `val_loss`.
4. Tải `model_info.json` từ thư mục adapter.

Thời gian train thật **chưa đo**; lần pilot này cũng là lần đo đầu tiên (ghi lại số phút).

---

## 7. Ghi adapter vào DB

```
python -m src.STAGE2_FINE_TUNE_MODEL.legacy_ctx.cli import-model --file model_info.json --activate
```

Lần đầu không có adapter nào để so, nên được kích hoạt.

---

## 8. Thử đọc một chương mới

Chọn một chương **chưa có bản dịch trong DB** (ví dụ chương 13, dán thêm bản tiếng Anh).

```
python -m src.STAGE2_FINE_TUNE_MODEL.legacy_ctx.cli ingest --source data/en/en_ch13.txt --out out
python -m src.STAGE2_FINE_TUNE_MODEL.legacy_ctx.cli export-pending --chapter 13 --out out
#   upload out/pending_bundle_ch13 -> Drive/ctx_translate/pending/ch13/ ; chạy notebook 02
#   tải translated_chunks.jsonl về
python -m src.STAGE2_FINE_TUNE_MODEL.legacy_ctx.cli import-translated --file translated_chunks.jsonl --dry-run
python -m src.STAGE2_FINE_TUNE_MODEL.legacy_ctx.cli import-translated --file translated_chunks.jsonl
python -m src.STAGE2_FINE_TUNE_MODEL.legacy_ctx.cli merge --chapters 13
```

**So với Google Translate:** chọn **cùng 3–5 đoạn** (nên có cả lời thoại với xưng hô và một đoạn tả cảnh) trong `out/reading/ch013_vi.txt` và bản Google dịch; chấm từng đoạn theo:

| Tiêu chí | Câu hỏi |
|---|---|
| Tên riêng/thuật ngữ | đúng và nhất quán? |
| Xưng hô | đúng cặp nhân vật và đúng lúc (thù địch/bình thường)? |
| Tự nhiên | đọc có tự nhiên, ít "ngang"? |

---

## 9. Gửi lại cho mình

| Thứ | Từ đâu |
|---|---|
| `check_files_report.md` | bước 2 |
| `ingest_report.md` | bước 4 |
| `export_report.md` | bước 5 |
| Khối **tóm tắt đánh giá** của notebook 01 (JSON) và thời gian train | bước 6 |
| 3–5 chunk dịch thử (EN, bản của model, bản dịch gốc) từ phần đánh giá val | bước 6 |
| `import_translated_report.md` | bước 8 |
| Nhận xét của bạn khi so với Google Translate | bước 8 |

Nếu có lỗi ở bước nào, gửi **nguyên thông báo lỗi** và bước đang làm.

---

## 10. Cổng quyết định (đặt ngưỡng sau khi có con số đầu tiên)

| Kết quả | Hướng đi |
|---|---|
| Xưng hô khớp tốt và bạn thấy hơn Google Translate | nạp cả 100 chương, train chính thức |
| Xưng hô khớp kém ở vài cặp nhân vật | thêm rule cho các cặp đó, xem lại `Group`, thêm chương |
| Khớp kém nhìn chung | tăng dữ liệu (nhiều chương hơn); xem Stage 4 cho ca khó |
| Hỏng định dạng (`para_ok_rate` thấp) | xem ô "PHẦN CÓ LOSS", giảm cỡ chunk, tăng epoch |

Chưa có đường chuẩn nên **chưa đặt ngưỡng cụ thể**; con số đầu tiên sẽ là mốc để so các lần sau.

---

## 11. Sự cố thường gặp

| Hiện tượng | Cách xử lý |
|---|---|
| `Không thấy chương nào trong bản gốc` | tiêu đề chương phải nằm trên dòng riêng dạng `Chapter N` |
| `train.jsonl không khớp manifest` (notebook) | upload nguyên thư mục `drive_bundle` lại |
| Báo "Chưa có adapter được kích hoạt" khi xuất pending | chạy `import-model --activate` |
| `source_hash lệch` khi import bản dịch | bản gốc bị sửa sau khi xuất; export và dịch lại chunk |
| Hết VRAM | giảm `MAX_SEQ_LEN` hoặc `config.CHUNK_MAX_CHARS`, export lại |

Chi tiết từng lệnh: `PROJECT_BLUEPRINT.md` và các tài liệu `STAGE1…STAGE4`.
