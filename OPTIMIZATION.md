# Kế hoạch và nhật ký tối ưu ContextTranslate

Mốc trước tối ưu là [5117dee](https://github.com/VanChien11-02/translation_language_novel_context/commit/5117deea5f2e7ac5f671f47a16fc9c9c2ad8a2a7) trên `main`. Ngày 16/12/2026 mới hoàn thành khảo sát. Chưa đổi mã chạy, cấu trúc thư mục hay schema.

## Bắt đầu từ việc cần làm

| Việc cần làm | Đọc hoặc chạy từ đâu | Kết quả cần giữ |
| --- | --- | --- |
| Chuẩn bị cặp EN–VI có nhãn | [Hướng dẫn Stage 1](src/PREPARE_DATA_TRAIN/STAGE1_RUNBOOK.md) và [stage1.py](src/PREPARE_DATA_TRAIN/stage1.py) với `prepare`, `export` | Dữ liệu SQL, tập train/val và `drive_bundle` |
| Nhập cặp EN–VI chưa gán nhãn | [step13_ingest.py](src/PREPARE_DATA_TRAIN/steps/step13_ingest.py) | Chương và đoạn song ngữ cho nhánh chưa gán nhãn |
| Huấn luyện và đánh giá | [Notebook](src/FINE_TUNE_MODEL/fine-tune-gemma3-and-qwen3.ipynb) và [công cụ Kaggle](src/FINE_TUNE_MODEL/set_up_kaggle/) | Adapter, cấu hình, kết quả đánh giá |
| Dịch chương EN với adapter sẵn có | [Hướng dẫn Stage 3](src/STAGE3_TRANSLATE/STAGE3_HUONG_DAN.md) và [sơ đồ](images/workflow_stage_3.png) | Pending kèm ngữ cảnh, kết quả JSONL và manifest của lần chạy |
| Đọc, sửa và chốt chương | [Hướng dẫn Excel](src/REVIEW_TRANSLATION/STAGE4_EXCEL_QUICKSTART.md) và [stage4.py](src/REVIEW_TRANSLATION/stage4.py) | Tiến độ và bản duyệt gắn với đúng chương và lần dịch |

### Đường đi ngắn khi đã có adapter
Máy local chạy `s3_ingest` → `s3_report` → bổ sung quy tắc nếu cần → `s3_export_pending`. GPU chạy `s3_translate`. Từ cùng một kết quả, chọn `s3_merge` để đọc, `s3_import` để lưu nháp vào SQL hoặc `s3_compare` khi có bản dịch người. Khi sửa ngữ cảnh, xuất lại pending và dịch lại.

### Điểm giao Stage 3 và 4
Để duyệt bằng Excel, nhập đúng run vào SQL, mở chương bằng `stage4.py open`, tạo bảng bằng `s3_review_sheet.py` ở Stage 3 rồi xem trước bằng `s3_review_sync.py` ở Stage 4. Chỉ lưu sau khi đối chiếu thay đổi. Duyệt chương và huấn luyện lại là hai quyết định riêng.

## Thứ tự đề xuất

| Đợt | Phạm vi và lý do | Điều kiện hoàn thành |
| --- | --- | --- |
| 0 · Hướng dẫn và test | Sửa [README gốc](README.md) và [hướng dẫn SQL](sql/README.md). Cả 8 tên file trong mục Local Repo đều thiếu ở mốc gốc. Hướng dẫn SQL còn trỏ đến `src/PREPARE_DATA_TRAIN/ctx.py`. Phân biệt test offline, test cần dữ liệu và test SQL. | Các đường dẫn chính tồn tại. Từ thư mục gốc chạy được một lệnh kiểm tra offline, báo rõ phần cần cấu hình. Xử lý riêng lỗi khóa Excel và import cũ trước khi di chuyển file. |
| 1 · Chuẩn bị | Tách rõ hướng dẫn cho dữ liệu có nhãn và chưa gán nhãn. Giữ `stage1.py` làm điểm vào cho prepare/export. Chuẩn hóa import trong `steps/`. | Cùng dữ liệu mẫu cho cùng số đoạn, phân chia train/val và nội dung gói xuất. Test chạy được mà không phải tự thêm `steps` vào đường dẫn. |
| 2 · Huấn luyện | Phân định notebook, công cụ đánh giá và mã dùng chung. Lập bảng lệnh cũ của [ctx.py](src/FINE_TUNE_MODEL/ctx.py) với lệnh thay thế và nơi còn gọi. | Chạy lại test adapter với cùng bundle. Kiểm tra gói Kaggle độc lập và hash template trước khi bỏ bản sao. |
| 3 · Dịch | Tách phần hướng dẫn vận hành local, GPU và xử lý kết quả. Rà các đường dẫn Stage 1 và 2 được thêm trong [s3_common.py](src/STAGE3_TRANSLATE/s3_common.py). | Phát lại một chương mẫu cho cùng thứ tự đoạn, hash ngữ cảnh, định danh run và kết quả merge. Kiểm tra resume và import lặp. |
| 4 · Duyệt | Gom hướng dẫn Excel, TXT và SQL. Làm rõ nơi tạo sheet, nơi đọc sheet, nơi lưu tiến độ. | Mở lại đúng run sau khi lưu dở, chốt được chương, từ chối dữ liệu sai run. Kiểm tra SQL trên DB thử nghiệm. |
| 5 · Toàn repo | Rà `sql/`, `tests/`, `images/`, tài liệu, notebook, cấu hình, dữ liệu mẫu và file sinh ra. Đối chiếu [sơ đồ tổng thể](images/kien_truc_project.png) với lệnh đã kiểm chứng. | Có danh sách giữ, chuyển, sinh lại hoặc bỏ kèm căn cứ. Kiểm tra từ bản checkout sạch trước khi bỏ đường dẫn cũ. |

Mỗi đợt chỉ thay một nhóm hành vi hoặc đường dẫn. Ghi nhật ký cùng commit. Khi đổi mã, chạy test liên quan và `graphify update .`. Nếu cần tối ưu tốc độ, đo trên cùng chương, adapter và thiết bị, tách thời gian SQL, dựng ngữ cảnh và sinh bản dịch.

### Các file chưa nên xóa

- [ctx.py](src/FINE_TUNE_MODEL/ctx.py) có 2.047 dòng. Bốn lệnh dịch cũ đã có bản thay thế, nhưng [selftest_sqlite.py](tests/selftest_sqlite.py) và [selftest_stage4.py](src/REVIEW_TRANSLATION/selftest_stage4.py) vẫn gọi `ctx.py`. Cần chuyển từng bài kiểm tra trước khi bỏ lệnh.
- `para_mode.py`, `prompt_template.py`, `pronoun_qa.py` và `train_utils.py` trong gói Kaggle khớp [bản chuẩn](src/shared/). Kiểm tra bằng `python src/shared/sync_shared.py check`. Việc không thấy import từ local chưa đủ chứng minh notebook không dùng file.
- Git vẫn theo dõi 4 file trong `data/` và 2 trong `input/` dù hai thư mục đã được ignore. Xác định file mẫu, dữ liệu làm việc và đầu ra tái tạo được trước khi đổi cách lưu. `docs/` cũng đang bị ignore. Giữ nhật ký này ở gốc để bản clone có thể đọc được.

## Nhật ký

### 2026-12-16 · Lưu mốc và khảo sát

- Đã đối chiếu commit mốc với `origin/main`. Đọc hai sơ đồ và đối chiếu hướng dẫn theo stage với mã đang được Git theo dõi. Tài liệu cục bộ tham khảo gồm `docs/STAGE1_STAGE2_UPDATES.md`, `docs/S3_LOG.md` và `docs/STAGE3_RAG_AUDIT.md`.
- Kết quả dưới đây dùng Python trong `.venv` trên Windows, chạy từng nhóm bằng `python -m unittest discover -s <thư mục> -p "test_*.py"` từ gốc repo. Mỗi nhóm chạy trong tiến trình riêng. Chưa chạy GPU hay tích hợp SQL Server.

| Thư mục | Kết quả và điều kiện |
| --- | --- |
| `src/shared` | 81 đạt, 1 bỏ qua. Kiểm tra đồng bộ bản sao cũng đạt. |
| `src/PREPARE_DATA_TRAIN` | 186 đạt khi đặt `$env:PYTHONPATH = (Resolve-Path src/PREPARE_DATA_TRAIN/steps).Path`. Nếu thiếu, 5 module test lỗi import. |
| `src/FINE_TUNE_MODEL/set_up_kaggle` | 90 đạt với `$env:BUNDLE = (Resolve-Path data/export/drive_bundle).Path`. Cần có `val_labeled.jsonl`. |
| `src/STAGE3_TRANSLATE/tests_s3` | 383 đạt, 4 bỏ qua. |
| `src/REVIEW_TRANSLATION` | Chưa đạt. Thiếu `STAGE4_TEST_CONN` cho nhóm SQL. Chạy riêng `test_s3_review_sync.py` có 8 đạt, 1 lỗi WinError 32 lúc dọn `doc.xlsx`. [read_excel](src/REVIEW_TRANSLATION/s3_review_sync.py#L41) mở workbook chỉ đọc và chưa đóng tường minh. Cần kiểm chứng nguyên nhân bằng test sau sửa. |
| `tests` | `test_core.py` chưa import được `translate`. Chạy riêng `test_utils.py` với `PYTHONPATH` trỏ tới `src/database` có 3 test đạt. |

### Mẫu ghi cho lần thay đổi tiếp theo

| Ngày và stage | Mục đích, file và lệnh bị ảnh hưởng | Kiểm tra trước và sau | Phần chưa kiểm chứng | Cách hoàn tác |
| --- | --- | --- | --- | --- |
