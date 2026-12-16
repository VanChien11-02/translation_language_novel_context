# SQL Server · ContextTranslate

Stage 1, 3 và 4 dùng kết nối từ [step2_check_db.py](../src/PREPARE_DATA_TRAIN/steps/step2_check_db.py). Biến môi trường `CTX_CONN` có ưu tiên cao hơn chuỗi mặc định. Các biến `SQL_*` của [dao.py](../src/database/dao.py) thuộc đường kết nối khác.

## Tạo mới và kiểm tra

1. Với DB mới, kết nối SSMS đến `master`, kiểm tra server và đọc [ContextTranslate_full.sql](ContextTranslate_full.sql) trước khi chạy. Script tạo và chọn `ContextTranslate`. Script không tự nâng cấp bảng cũ.
2. Để dùng Stage 4, chọn đúng database vừa tạo rồi chạy [stage4_review.sql](stage4_review.sql). Kiểm tra hai bảng `ChapterReviewProgress` và `ChapterReviewParagraphs`.
3. Từ gốc repo với môi trường Python đã kích hoạt, kiểm tra tên DB và các bảng cần cho Stage 1. Ví dụ sau dùng Windows Authentication trên máy local.

```powershell
$env:CTX_CONN = 'DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;DATABASE=ContextTranslate;Trusted_Connection=yes;TrustServerCertificate=yes'
python src/PREPARE_DATA_TRAIN/steps/step2_check_db.py
```

Đọc thông báo thiếu bảng hoặc cột trong kết quả. Với máy chủ khác, chỉnh kết nối và dùng chứng chỉ tin cậy. Xem [test SQL](../tests/README.md) để chạy tích hợp trên DB riêng.

## Dữ liệu đi qua đâu

| Tác vụ | Nguồn | Nơi lưu |
| --- | --- | --- |
| `stage1.py prepare` | Excel và seed đã kiểm tra | Đoạn, nhân vật, quan hệ, cách xưng hô, cảnh và thuật ngữ |
| `step13_ingest.py` | Cặp EN–VI chưa gán nhãn | Chương và đoạn song ngữ |
| `s3_ingest.py` | EN chương mới | `Chapters` và `ChapterParagraphs` |
| `s3_import.py` | Pending và run đã dịch | Job, chunk và ngữ cảnh đã dùng |
| `stage4.py open/save` | Đúng run đã nhập cùng bản hiệu đính | Tiến độ, sửa đổi và trạng thái duyệt |

[Chi tiết schema](DATABASE_SCHEMA_GUIDE.md) · [Truy vấn mẫu](query.sql) · [Kiểm tra Stage 1](test_stage_1.sql). Đọc lệnh `USE` trước khi chạy từng script. `query.sql` đang chọn `ContextTranslateDB`, khác tên mặc định `ContextTranslate`.

**Cảnh báo mất dữ liệu** · [drop_all.sql](drop_all.sql) xóa bảng và view. Không chạy trong quy trình thiết lập thông thường.
