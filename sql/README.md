# SQL Server · ContextTranslate

Stage 1, 3 và 4 dùng kết nối từ [step2_check_db.py](../src/STAGE1_PREPARE_DATA_TRAIN/steps/step2_check_db.py). Biến môi trường `CTX_CONN` có ưu tiên cao hơn chuỗi mặc định. Các biến `SQL_*` của [dao.py](../src/database/dao.py) thuộc đường kết nối khác.

## Tạo mới và kiểm tra

1. Với DB mới, kết nối SSMS đến `master`, kiểm tra server và đọc [ContextTranslate_full.sql](ContextTranslate_full.sql) trước khi chạy. Script tạo và chọn `ContextTranslate`. Script không tự nâng cấp bảng cũ.
2. Để dùng Stage 4, chọn đúng database vừa tạo rồi chạy [stage4_review.sql](stage4_review.sql). Kiểm tra hai bảng `ChapterReviewProgress` và `ChapterReviewParagraphs`.
3. Từ gốc repo với môi trường Python đã kích hoạt, kiểm tra tên DB và các bảng cần cho Stage 1. Ví dụ sau dùng Windows Authentication trên máy local.

```powershell
$env:CTX_CONN = 'DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;DATABASE=ContextTranslate;Trusted_Connection=yes;TrustServerCertificate=yes'
python src/STAGE1_PREPARE_DATA_TRAIN/steps/step2_check_db.py
```

Đọc thông báo thiếu bảng hoặc cột trong kết quả. Với máy chủ khác, chỉnh kết nối và dùng chứng chỉ tin cậy. Xem [test SQL](../tests/README.md) để chạy tích hợp trên DB riêng.

## Chọn schema

- Mặc định cài đầy đủ 21 bảng. Hai bảng review đã có trong script đầy đủ. Migration riêng dành cho DB cũ.
- Với DB mới chỉ chạy workflow hiện tại, đặt biến dưới đây trong cùng phiên SSMS trước khi chạy script đầy đủ. Chế độ gọn không tạo CharacterRelationships và ContextFacts. Các bảng có sẵn giữ nguyên. Xóa giá trị phiên bằng lệnh thứ hai sau khi cài.

```sql
EXEC sys.sp_set_session_context @key=N'ContextTranslate_Compact', @value=1;
-- Chạy ContextTranslate_full.sql trong cùng phiên tại đây.
EXEC sys.sp_set_session_context @key=N'ContextTranslate_Compact', @value=NULL;
```

Muốn bổ sung hai bảng, dùng chế độ đầy đủ ở phiên mới. Kiểm tra bằng [audit_usage.sql](audit_usage.sql). Báo cáo đầu đọc metadata, phần sau quét các cột nullable để đếm giá trị khác NULL. Chạy lúc tải thấp với DB lớn.

**DB v3 đang hoạt động** · Muốn cập nhật riêng phần chẩn đoán, chọn đúng DB rồi chạy riêng batch `CREATE OR ALTER VIEW dbo.vw_ParagraphIssues` trong script đầy đủ. Không chạy toàn bộ script trên một DB có tên khác vì nó chọn `ContextTranslate`.

## Dữ liệu đi qua đâu

| Tác vụ | Nguồn | Nơi lưu |
| --- | --- | --- |
| `stage1.py prepare` | Excel và seed đã kiểm tra | Đoạn, nhân vật, quan hệ, cách xưng hô, cảnh và thuật ngữ |
| `step13_ingest.py` | Cặp EN–VI chưa gán nhãn | Chương và đoạn song ngữ |
| `s3_ingest.py` | EN chương mới | `Chapters` và `ChapterParagraphs` |
| `s3_import.py` | Pending và run đã dịch | Job, chunk và ngữ cảnh đã dùng |
| `stage4.py open/save` | Đúng run đã nhập cùng bản hiệu đính | Tiến độ, sửa đổi và trạng thái duyệt |

[Chi tiết schema](DATABASE_SCHEMA_GUIDE.md) · [Truy vấn mẫu](query.sql) · [Kiểm tra Stage 1](test_stage_1.sql). Hai báo cáo chạy trong DB đã chọn và từ chối schema cũ thiếu đối tượng cần thiết.

**Cảnh báo mất dữ liệu** · [drop_all.sql](drop_all.sql) xóa bảng và view. Không chạy trong quy trình thiết lập thông thường.
