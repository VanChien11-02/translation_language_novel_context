# Kế hoạch và nhật ký tối ưu ContextTranslate

Mốc trước tối ưu là [5117dee](https://github.com/VanChien11-02/translation_language_novel_context/commit/5117deea5f2e7ac5f671f47a16fc9c9c2ad8a2a7) trên `main`. Ngày 16/12/2026 đã triển khai Stage 0. Các kết quả ở phần khảo sát mô tả mốc trước thay đổi. Xem nhật ký bên dưới để biết kết quả mới.

## Bắt đầu từ việc cần làm

| Việc cần làm | Đọc hoặc chạy từ đâu | Kết quả cần giữ |
| --- | --- | --- |
| Chuẩn bị cặp EN–VI có nhãn | [Hướng dẫn Stage 1](src/STAGE1_PREPARE_DATA_TRAIN/STAGE1_RUNBOOK.md) và [stage1.py](src/STAGE1_PREPARE_DATA_TRAIN/stage1.py) với `prepare`, `export` | Dữ liệu SQL, tập train/val và `drive_bundle` |
| Nhập cặp EN–VI chưa gán nhãn | [step13_ingest.py](src/STAGE1_PREPARE_DATA_TRAIN/steps/step13_ingest.py) | Chương và đoạn song ngữ cho nhánh chưa gán nhãn |
| Huấn luyện và đánh giá | [Notebook Gemma](src/STAGE2_FINE_TUNE_MODEL/notebooks/train-gemma4-e4b.ipynb) và [hướng dẫn Stage 2](src/STAGE2_FINE_TUNE_MODEL/STAGE2_RUNBOOK.md) | Adapter, cấu hình, kết quả đánh giá |
| Dịch chương EN với adapter sẵn có | [Hướng dẫn Stage 3](src/STAGE3_TRANSLATE/STAGE3_HUONG_DAN.md) và [sơ đồ](images/workflow_stage_3.png) | Pending kèm ngữ cảnh, kết quả JSONL và manifest của lần chạy |
| Đọc, sửa và chốt chương | [Hướng dẫn Excel](src/REVIEW_TRANSLATION/STAGE4_EXCEL_QUICKSTART.md) và [stage4.py](src/REVIEW_TRANSLATION/stage4.py) | Tiến độ và bản duyệt gắn với đúng chương và lần dịch |

### Đường đi ngắn khi đã có adapter
Máy local chạy `s3_ingest` → `s3_report` → bổ sung quy tắc nếu cần → `s3_export_pending`. GPU chạy `s3_translate`. Từ cùng một kết quả, chọn `s3_merge` để đọc, `s3_import` để lưu nháp vào SQL hoặc `s3_compare` khi có bản dịch người. Khi sửa ngữ cảnh, xuất lại pending và dịch lại.

### Điểm giao Stage 3 và 4
Để duyệt bằng Excel, nhập đúng run vào SQL, mở chương bằng `stage4.py open`, tạo bảng bằng `s3_review_sheet.py` ở Stage 3 rồi xem trước bằng `s3_review_sync.py` ở Stage 4. Chỉ lưu sau khi đối chiếu thay đổi. Duyệt chương và huấn luyện lại là hai quyết định riêng.

## Thứ tự triển khai

| Đợt | Phạm vi và lý do | Điều kiện hoàn thành |
| --- | --- | --- |
| 0 · Hướng dẫn và test (đã triển khai) | Sửa [README gốc](README.md) và [hướng dẫn SQL](sql/README.md). Cả 8 tên file trong mục Local Repo đều thiếu ở mốc gốc. Hướng dẫn SQL còn trỏ đến `src/PREPARE_DATA_TRAIN/ctx.py`. Phân biệt test offline, test cần dữ liệu và test SQL. | Các đường dẫn chính tồn tại. Từ thư mục gốc chạy được một lệnh kiểm tra offline, báo rõ phần cần cấu hình. Xử lý riêng lỗi khóa Excel và import cũ trước khi di chuyển file. |
| 1 · Chuẩn bị | Tách rõ hướng dẫn cho dữ liệu có nhãn và chưa gán nhãn. Giữ `stage1.py` làm điểm vào cho prepare/export. Chuẩn hóa import trong `steps/`. | Cùng dữ liệu mẫu cho cùng số đoạn, phân chia train/val và nội dung gói xuất. Test chạy được mà không phải tự thêm `steps` vào đường dẫn. |
| 2 · Huấn luyện | [Đề xuất Stage 2](#stage-2--đề-xuất-tối-ưu-gemma-4-e4b). Phân định notebook, công cụ đánh giá và mã dùng chung. Kiểm kê lệnh cũ của [mã ctx lịch sử](src/STAGE2_FINE_TUNE_MODEL/legacy_ctx/cli.py). | Chạy lại test adapter với cùng bundle. Kiểm tra gói Kaggle độc lập và hash template trước khi bỏ bản sao. |
| 3 · Dịch | Tách phần hướng dẫn vận hành local, GPU và xử lý kết quả. Rà các đường dẫn Stage 1 và 2 được thêm trong [s3_common.py](src/STAGE3_TRANSLATE/s3_common.py). | Phát lại một chương mẫu cho cùng thứ tự đoạn, hash ngữ cảnh, định danh run và kết quả merge. Kiểm tra resume và import lặp. |
| 4 · Duyệt | Gom hướng dẫn Excel, TXT và SQL. Làm rõ nơi tạo sheet, nơi đọc sheet, nơi lưu tiến độ. | Mở lại đúng run sau khi lưu dở, chốt được chương, từ chối dữ liệu sai run. Kiểm tra SQL trên DB thử nghiệm. |
| 5 · Toàn repo | Rà `sql/`, `tests/`, `images/`, tài liệu, notebook, cấu hình, dữ liệu mẫu và file sinh ra. Đối chiếu [sơ đồ tổng thể](images/kien_truc_project.png) với lệnh đã kiểm chứng. | Có danh sách giữ, chuyển, sinh lại hoặc bỏ kèm căn cứ. Kiểm tra từ bản checkout sạch trước khi bỏ đường dẫn cũ. |

Mỗi đợt chỉ thay một nhóm hành vi hoặc đường dẫn. Ghi nhật ký cùng commit. Khi đổi mã, chạy test liên quan và `graphify update .`. Nếu cần tối ưu tốc độ, đo trên cùng chương, adapter và thiết bị, tách thời gian SQL, dựng ngữ cảnh và sinh bản dịch.

### Các file chưa nên xóa

- [mã ctx lịch sử](src/STAGE2_FINE_TUNE_MODEL/legacy_ctx/cli.py) có 2.047 dòng. Bốn lệnh dịch cũ đã có bản thay thế, nhưng [selftest_sqlite.py](tests/selftest_sqlite.py) và [selftest_stage4.py](src/REVIEW_TRANSLATION/selftest_stage4.py) vẫn gọi `ctx.py`. Cần chuyển từng bài kiểm tra trước khi bỏ lệnh.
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

### 2026-12-16 · Stage 0.1 — Lưu kết quả đối chiếu model

- Chọn Gemma-4-E4B theo đánh giá của người dùng trên tập val và chương mới. Giữ nguyên hai run Gemma 4, pending, bundle và mã hỗ trợ cả ba preset.
- Chuyển 68 file cục bộ vào `output/archive/` theo model, gồm 36 file kết quả, 31 file ghép và `data/report2.md` trong nhóm comparison. Đối chiếu SHA-256 trước và sau. Chương 101 có 11 chunk Gemma 3 và 141 đoạn khớp bản ghép nhưng thiếu định danh run. Giữ `data/report.md` tại chỗ vì chỉ ghi tên họ model.
- `output/archive/index.csv` lưu đường dẫn cũ, đường dẫn tương đối trong kho và SHA-256. Để hoàn tác, đối chiếu hash rồi chuyển về cột Original khi đích trống. Git không lưu các file này.

### 2026-12-16 · Stage 0.2 — Khóa Excel trên Windows

- Tái hiện WinError 32 ở `test_sync_chapter_end_to_end`. Thêm test đổi tên workbook ngay sau khi từ chối sheet thiếu cột để kiểm tra cả nhánh lỗi.

- Trong `s3_review_sync.read_excel`, đóng cả file và workbook khi đọc xong hoặc khi kiểm tra tiêu đề thất bại. Giữ nguyên cách xử lý từng dòng. Hoàn tác riêng thay đổi ở `s3_review_sync.py` và `test_s3_review_sync.py` nếu cần.

- Sau sửa, cả 10 test trong test_s3_review_sync.py đạt trên Windows, kể cả đổi tên file sau lỗi.

### 2026-12-16 · Stage 0.3 — Một lệnh kiểm thử

- Thêm run_tests.py và khai báo openpyxl trong requirements.txt. Tách từng nhóm trong tiến trình riêng, thêm steps cho Stage 1. Test tiện ích dùng src.database.utils. Giữ lại ba test của translate.py và báo bỏ qua rõ ràng khi module cũ vắng mặt.
- Khi chạy offline, test adapter thiếu dữ liệu và lớp test SQL Stage 4 báo bỏ qua. Khi yêu cầu bundle, sql3 hoặc sql4, thiếu cấu hình sẽ trả mã lỗi. Giữ nguyên kiểm tra tên database của bộ test SQL. Để hoàn tác, khôi phục các file test, requirements và lệnh chạy theo mốc trước đợt 0.3.

- Lần chạy offline đầu đã qua 6 nhóm, kể cả khi môi trường cha đặt biến SQL và bundle giả. Bật bộ đệm unittest để ẩn các thông báo lỗi dự kiến trong test âm tính và vẫn hiện đầu ra khi thất bại.

- Chạy thử trên bản sao không có .env, bundle hay output cho thấy test so template v1 thay đổi theo .env và có cảnh báo chuỗi đường dẫn. Chỉ nhận PT_V1 khi được đặt trong phiên chạy lệnh, sửa chuỗi mô tả trong s3_attach_gold.py để giữ nguyên dấu gạch chéo. Đã kiểm tra 90 test với bundle và mã lỗi 2 khi thiếu bundle hoặc cấu hình SQL.

### 2026-12-16 · Stage 0.4 — README và cách vận hành

- Viết lại README gốc theo công việc, thêm sơ đồ, ví dụ ghép, chỉ mục dữ liệu và tests/README.md. Bản sao không có dữ liệu riêng chạy qua 6 nhóm. Hai run Gemma 4 và hai run lưu trữ ghép lại được 14 bản chương trong thư mục tạm, khớp run_id và fingerprint, không bỏ chương. Chưa chạy SQL hoặc GPU. Có thể khôi phục riêng các tài liệu từ mốc trước Stage 0.

### 2026-12-16 · Stage 0.5 — SQL và Stage 1–2

- Sửa hướng dẫn kết nối CTX_CONN, chỉ ra sai khác tên DB trong query.sql, thêm hướng dẫn Gemma-4-E4B theo cell thử 8 bước. Chuẩn hóa liên kết trong tài liệu Stage 1 và bổ sung cách nhập EN–VI khi thiếu tài liệu local. Không sửa SQL, notebook, tokenizer hay bundle. Muốn hoàn tác chỉ cần khôi phục tài liệu của đợt này.

### 2026-12-16 · Stage 0.6 — Luồng dịch và duyệt

- Đồng bộ README và hướng dẫn Stage 3 với Gemma-4-E4B. Dùng chung pending và run cho ghép, nhập và so sánh. Bỏ ví dụ gán sẵn ID model, sửa lệnh compare và chỉ tới thư mục lưu trữ khi cần đọc chương 101. Đánh dấu quy trình pilot cũ và giữ hướng dẫn TXT, Excel. Có thể khôi phục riêng nhóm Markdown Stage 3–4 mà không thay kết quả dịch.

### 2026-12-16 · Stage 0.7 — Kiểm tra hướng dẫn trên bản checkout mới

- Dùng biến đường dẫn repo trong PowerShell Stage 1. Ví dụ cấu hình JSON vẫn minh họa đường dẫn tuyệt đối cần thay theo máy. Sửa phần so sánh và ví dụ xuất R2 để không cần thư mục adapter riêng trên ổ E. Giữ nguyên logic chọn model, tham số train và dữ liệu val.
- Graphify đã cập nhật graph.json với run_tests.py và hàm đọc Excel mới. Không có bộ phân tích SQL trong môi trường Graphify. Kiểm tra SQL từ các script trong repo.

### 2026-12-16 · Stage 0.8 — Kết quả nghiệm thu

| Kiểm tra | Kết quả |
| --- | --- |
| Phạm vi repo | 157 file trong bản sao kiểm tra, gồm 119 file Python đọc được bằng AST. Đã kiểm tra 86 liên kết Markdown nội bộ và đối chiếu các cờ CLI trong hướng dẫn chính với mã nguồn. |
| `python run_tests.py` | 6/6 nhóm đạt trên Windows và bản sao chỉ chứa các file Git theo dõi cùng file mới của Stage 0. Bản sao dùng cùng Python 3.13.5 trong .venv, không có .env, output hoặc bundle riêng. |
| Bỏ qua khi chạy offline | 3 test translate.py cũ, 3 test đối chiếu PT_V1, 24 test cần val, 4 test SQL Stage 3 và lớp ReviewStoreTest của Stage 4. |
| `python run_tests.py bundle` | 90/90 test Stage 2 đạt với drive_bundle tại máy. Đây là lượt chạy lại Stage 2, không cộng dồn vào số test offline. |
| `python src/shared/sync_shared.py check` | Các bản sao khớp bản chuẩn. |
| Dữ liệu | SHA-256 của 68/68 file lưu trữ trùng với trước khi chuyển. Hai run đang hoạt động đều dùng preset gemma-4-e4b. Không xóa file project. |
| Graphify | graph.json chứa 3.048 node. Windows chặn thay thế graph.html cũ, nên đã xuất graphify-out/graph-stage0.html và xác nhận có run_tests.py trong đó. |
| Chưa kiểm tra | SQL Server thật, API, Drive, GPU, cài mới môi trường từ đầu và chất lượng bản dịch. Không thay đổi cơ chế train hay dữ liệu trong DB. |

**Phạm vi giữ lại sau khảo sát** · Giữ các test và script tương thích cũ, 4 file data và 2 file input còn được Git theo dõi, cấu hình IDE, bộ dữ liệu, notebook thí nghiệm, tài liệu cục bộ và script tạm. Chưa có đủ căn cứ để xóa. Stage 1 sẽ cần tách đường dẫn máy trong stage1_config.json và xem lại phép đo token với tokenizer của Gemma 4 trước khi tái xuất dữ liệu.

### 2026-12-16 · DB.1 — Kiểm kê trước Stage 1

- Stage 0 đã push ở `384f776`. Truy vấn chỉ đọc phân biệt `ContextTranslate` (105 chương, 19 bảng, 228 cột) với `ContextTranslateDB` (2 chương, 6 bảng). Không sửa DB thứ hai. Thêm kiểm thử hợp đồng SQL trước khi sửa script.
- Trong 6 bảng rỗng, `CharacterRelationships` chưa có nơi gọi trong mã Python và `ContextFacts` chỉ được đọc có điều kiện ở ctx.py. Hai bảng này không có khóa ngoại trỏ đến. Không xóa dữ liệu hoặc cấu trúc hiện hữu.

### 2026-12-16 · DB.2 — Truy vấn và schema

- `query.sql` và `test_stage_1.sql` kiểm tra schema trong DB được chọn, lọc theo sách, tổng hợp theo chương và trạng thái xác nhận. `audit_usage.sql` kiểm kê metadata và độ phủ cột nullable, chỉ trả số đếm.
- `vw_ParagraphIssues` gộp bốn phép kiểm tra cấp đoạn bằng CROSS APPLY. Giữ riêng kiểm tra khoảng trống chỉ số. Có thể lấy lại khối CREATE OR ALTER VIEW tại `384f776`.
- Thêm lựa chọn cài gọn bằng SESSION_CONTEXT cho DB mới, mặc định vẫn cài đầy đủ. Chạy lại chế độ đầy đủ để bổ sung hai bảng tùy chọn. Sửa migration khi bảng duyệt cũ thiếu hẳn PromptSettings. Không xóa cột hoặc bảng đang tồn tại.

### 2026-12-16 · DB.3 — Đối chiếu và áp dụng

- Trên `ContextTranslate` chỉ thay `dbo.vw_ParagraphIssues` trong giao dịch ngày 16/12. Kiểm tra trước commit cho kết quả giống nhau cả 10.385 dòng, kể cả số lần lặp, tên cột, kiểu, độ dài, nullability và collation. STATISTICS IO trên cùng dữ liệu cho thấy `ChapterParagraphs` giảm từ 5 xuống 2 lần quét, 5.469 xuống 1.419 lượt đọc trang logic. Đây là đo truy vấn view, chưa đo tốc độ dịch.
- Trên schema tạm của DB test, cài gọn 19 bảng, nâng lên 21 bảng, chạy lại và kiểm tra migration khi thiếu PromptSettings. Rollback toàn bộ schema tạm. Chạy trực tiếp ba báo cáo chỉ đọc. Test sql3 đạt 5/5, sql4 đạt 9/9.
- Cập nhật hướng dẫn schema, dấu vết 14 cột NULL, hai cách cài và cách khôi phục view. DB chính đang có 19 bảng kiểu cũ, thiếu hai bảng Stage 4. Chưa áp migration review trên DB chính. Không sửa dữ liệu người dùng.

- Soát lại từ điển dữ liệu, phân biệt khóa chính ExampleId và khóa duy nhất (BookId, ExampleKey). Các bài kiểm tra offline schema và truy vấn trên SQL Server đều đạt.

### 2026-12-16 · Stage 1 — Thiết kế chờ duyệt

- Tổng hợp [thiết kế Stage 1](STAGE1_DESIGN.md) theo phương án B. Chương mới dùng EN–VI không nhãn và bản dịch Stage 4 đã chốt. Giữ nhãn cũ, dashboard HTML local, Excel theo nhu cầu, hai chế độ vận hành và toàn bộ lịch sử.
- Kiểm tra chỉ đọc 5 workbook trong cấu hình, có 3.002 cặp chương–đoạn duy nhất thuộc 14 chương, trong đó 1.029 đoạn thuộc tập val. Bốn workbook chỉ có trên máy local. Chưa sao lưu, nhập lại hay đánh giá chất lượng từng nhãn.
- Người dùng sẽ làm sạch `data/transfer_and_annotation/seed/`. Chưa đụng đến seed, workbook, DB, mã nguồn hoặc tên thư mục. Các lệnh, đường dẫn mới và mốc triển khai trong bản thiết kế đang chờ duyệt. Có thể hoàn tác riêng hai thay đổi Markdown.

### 2026-12-16 · Stage 1A — Sao lưu trước triển khai

- Đã duyệt STAGE1_DESIGN.md. Trước khi sửa mã, lưu 561 file trong data và mã Stage 1 (bao gồm legacy, bỏ cache Python và thư mục backups) vào `data/backups/stage1_20261216_171013/original.zip`. Kiểm tra từng SHA-256 ở cả nguồn lẫn ZIP theo manifest.json. Mã ZIP `3aea16f33ca8e8109e107f5be0107f35f68660d0099d8c8a897a17a38a98760a`.
- Đã đọc lại 5 workbook từ ZIP, 3.002 cặp chương–đoạn duy nhất. Đủ 225 file seed kể cả cache, bản dự phòng và đề xuất chờ duyệt. Giữ nguyên seed gốc để người dùng làm sạch. Sao lưu cục bộ cùng ổ đĩa, không bao gồm SQL Server. Để phục hồi, giải nén sang thư mục khác và kiểm tra manifest trước khi chọn file cần phục hồi.

### 2026-12-16 · Stage 1B — Đổi tên

- Đổi tên src/PREPARE_DATA_TRAIN thành src/STAGE1_PREPARE_DATA_TRAIN và cập nhật tham chiếu đang dùng trong mã, test, cấu hình, tài liệu và quy tắc ignore. Giữ nguyên các đường dẫn lịch sử trong nhật ký và bản sao lưu. Xác minh từng file legacy sau khi chuyển. Để hoàn tác, đổi lại thư mục cùng tham chiếu trong cùng đợt.

- Thêm kiểm thử CLI bằng dữ liệu giả cho chuyển thư mục làm việc, thiếu chương, seed đổi, lịch sử và mã lần chạy sai. Các lệnh mới chưa có ở lần kiểm tra ban đầu.

- Cấu hình đường dẫn JSON theo gốc repo, tham số CLI theo thư mục gọi. Bổ sung cấu hình Gemma-4-E4B, để tokenizer trống khi chưa có bộ đo thích hợp. Thay kiểm tra StoryEvents bằng kiểm tra CharacterAliases và các trường thực dùng ở Stage 1. Chuyển 6 file test cũ vào tests/stage1, cập nhật runner và đường dẫn fixture.

### 2026-12-16 · Stage 1C — Báo cáo và lịch sử

- Thêm dashboard.py với HTML tĩnh, bộ lọc, lịch sử và liên kết tương đối. 5 test đạt. Kiểm tra Edge bằng dữ liệu giả ở 320 và 1.280 px có JavaScript, 375 px khi tắt JavaScript, không cần mạng.
- Thêm review_excel.py cho bốn loại sheet. Kiểm tra khóa, nội dung tham chiếu, ô công thức, bản sửa, file đang mở và quyết định. 10 test đạt trước tích hợp. Giữ bản nháp khi tạo lại workbook.
- Thêm run_history.py cho mã chạy, SHA-256, trạng thái tiếp tục và phiên bản từng lần nộp. Lưu báo cáo theo lần chạy rồi thay trang chính bằng file tạm đã hoàn chỉnh. Hoàn tác bằng cách ngừng dùng CLI mới, giữ nguyên thư mục báo cáo.

### 2026-12-16 · Stage 1D — Đầu vào

- Tách training_inputs.py để dùng chung kiểm tra nhãn, khóa liên workbook, bốn file seed và EN–VI. Bảo vệ chương có nhãn. Từ chối tiêu đề trùng, chương thiếu và VI không có nguồn. Giữ thuật toán cũ, yêu cầu duyệt từng đoạn thiếu VI, độ tin cậy thấp hoặc chưa cân dấu ngoặc. Quyết định căn đoạn không xác nhận nhãn nhân vật. Có thể quay về công cụ cũ trên bản sao dữ liệu.

- Tách import_plan.py. Xem trước chỉ đọc SQL, giữ chương đã có, từ chối đích chạy lại không khớp, so kế hoạch khi tiếp tục và kiểm tra lại hash trước khi commit. Chạy lại giữ kiểm tra độ phủ quy tắc và khung cảnh. Nếu phát hiện thay đổi nhãn, rollback toàn giao dịch.

- Nối workflow.py với các lệnh check, align, qa, ingest, run, replay, export và resume. Mặc định xem trước, không kế thừa --apply từ lần trước. Sao lại file nộp trước kiểm tra. Nếu xuất lỗi sau commit, báo SQL đã ghi. Tách mặc định thư mục xuất khi chạy lại khỏi bundle Stage 2.

- Tối ưu chi phí căn đoạn. Tính đặc trưng của đoạn đơn và cặp liền kề một lần cho mỗi chương. Không lưu cache xuyên lần chạy hoặc qua thay đổi seed. Giữ cách tính điểm, thứ tự xét và truy vết. Thêm test so điểm và cách ly danh sách nhân vật. Sửa hàm need sau khi tách cấu hình.

### 2026-12-16 · Stage 1E — Xuất dữ liệu

- Thêm bundle_export.py, cập nhật step12_export.py. Kiểm tra schema duyệt theo thao tác, lọc chương Stage 4 đang quản lý, kiểm tra val, số đoạn, template và hash. Đo token theo model hoặc báo chưa đo. Lưu versions, kiểm tra lại trước khi đổi thư mục, giữ previous để phục hồi. 54 test xuất cũ và 10 test tích hợp bộ xuất đạt với dữ liệu giả.
- Kiểm tra tùy chọn xuất trước khi ghi SQL. So đích SQL và hash toàn bộ mẫu khi tiếp tục xuất, chặn kế hoạch đã cũ. Thêm test trạng thái DB, rollback và thay đổi seed. Giữ bản cũ tại data/export/drive_bundle với val có thêm chương 33. Cấu hình được duyệt vẫn dùng 10,32,48,58,85.

- Giữ đích SQL qua lần tiếp tục ngoại tuyến. Tách kiểm tra prepare theo chương khỏi EN–VI, chặn xuất replay vào drive_bundle chính ngay cả khi chỉ định đường dẫn thủ công. Kiểm tra lại dấu ngoặc trong bản VI đã sửa. Tăng kiểm thử nộp sai, giữ nháp sau khi nộp và nộp lại đúng bản.
- Kiểm chứng căn chỉnh trước và sau tối ưu trên 686 đoạn chương 106–110. Hash đầu vào, chỉ số, bước và danh sách vấn đề trùng nhau. Có 12 mục cần duyệt và 1 đoạn VI chưa ghép ở chương 108. Lượt riêng 106–107,109–110 tạo workbook 9 mục, không tự quyết định thay người duyệt. Kiểm kê nhãn báo 5 tên hoặc nhóm chưa ánh xạ. Không thay seed.

- Tách seed_proposals.py và thêm lệnh suggest ngoại tuyến. Chỉ gọi Gemini khi truyền --gemini. Cache mới nằm trong lần chạy, giữ đề xuất và quyết định tại đó, không ghép vào seed. Tái sử dụng hàm trích xuất và gợi ý cũ, không gọi lại API khi tiếp tục. Chưa gửi dữ liệu thật tới Gemini.

### 2026-12-16 · Stage 1F — Vận hành và tương thích

- Cập nhật README gốc, README Stage 1, STAGE1_RUNBOOK, STAGE1_DESIGN và hướng dẫn test. Phân biệt luồng hằng ngày với quy trình gán nhãn cũ. Ghi rõ cú pháp mới, cách đọc dashboard, nhập lại Excel, DB riêng, các tùy chọn có thể ghi dữ liệu, phục hồi bản xuất và các giới hạn kiểm chứng. Giữ module step cũ ở vị trí tương thích với Stage 3. Hoàn tác cả nhóm tài liệu cùng CLI, không khôi phục đè dữ liệu.

- Lượt xem trước xuất trên SQL cục bộ mất nhiều phút. Giảm tính lặp trong step9_context, step10_unlabeled và step11_prev_examples. Giới hạn cache regex, chỉ giữ tối đa tám văn bản nhận diện nhân vật trong một lần xuất, thay phép tìm trong danh sách bằng kiểm tra người nghe trong tập có mặt. Không lưu cache qua lần xuất. Bổ sung kiểm tra thứ tự nhân vật và tính độc lập của kết quả.

### 2026-12-16 · Kết quả kiểm tra Stage 1

- Đối chiếu lại SHA-256 của ZIP và 510 file data với manifest trước triển khai. Tất cả khớp. Giữ 15 file legacy và hai thay đổi có sẵn ở input/chapter_3.txt và input/chapter_8.txt ngoài phạm vi commit. Không đưa báo cáo, workbook, bản sao hoặc seed lên Git.
- python run_tests.py chạy 827 ca, 792 đạt và 35 bỏ qua theo môi trường. Stage 1 đạt 228/228, gồm 186 bài cũ và 42 bài mới. python run_tests.py bundle đạt 90/90 trên bundle cũ. python src/shared/sync_shared.py check báo các bản sao khớp. git diff --cached --check không báo lỗi.
- Lượt 20261216T103147Z-a900a37a kiểm kê nhãn chỉ đọc. Lượt 20261216T102408Z-9594e745 dừng ở đoạn VI số 26 chương 108. Lượt 20261216T103151Z-855a2f04 phát hiện 9 mục trong 574 đoạn của bốn chương khác và tạo Excel. Thử nộp rồi tiếp tục bằng dữ liệu giả. Không duyệt thay người dùng.
- SQL chỉ đọc xác nhận thiếu ChapterReviewProgress khi yêu cầu --include-reviewed. Không thực thi migration. Sandbox và tài khoản chạy SQL có quyền ghi khác nhau, nên dùng output/stage1-sql-checks cho lần đo xuất riêng. Không thay bundle thật, không thử ghi vào DB chính. Giao dịch nhập được kiểm tra bằng mô phỏng. Chưa thử ghi trên DB riêng, gọi Gemini thật hay đo tokenizer Gemma-4-E4B thật.
- graphify update . gặp quyền Windows ở file chỉ dẫn thư mục. Giữ bản .graphify_root.before-stage1, khôi phục nội dung dấu chấm, cập nhật thành công và truy vấn được các module mới. Chỉ mục AST bỏ qua 6 file SQL do thiếu tree_sitter_sql. Không đổi quyền hệ thống.

- Đo cProfile lúc kiểm tra 39 chunk từ chương 1, 3, 30. Trước lọc, regex dùng 6,429 trên 7,099 giây. Bổ sung bước loại nhanh tên và thuật ngữ ASCII chắc chắn vắng mặt trước khi chạy regex. Giữ regex gốc để xác nhận biên từ, thứ tự, SFX phân biệt hoa thường, ký tự ngoài ASCII và dữ liệu cũ. Dùng chung hàm glossary ở luồng có nhãn và không nhãn. Thêm kiểm thử đối chiếu Unicode và biến thể với regex gốc.

- Kiểm thử phát hiện thiếu đoạn dựng scene khi tách glossary. Khôi phục nguyên logic scene_for và kiểm tra lại ngữ cảnh có nhãn. Không dùng kết quả đo đầu tiên để xác nhận phần có nhãn.

- Sau khôi phục scene, chạy lại toàn bộ 828 ca offline. 793 đạt, 35 bỏ qua theo điều kiện môi trường. Stage 1 đạt 229/229. So ngữ cảnh có nhãn và không nhãn trên cùng 39 chunk của chương 1, 3 và 30, kết quả giống nhau. Thời gian CPU riêng phần dựng ngữ cảnh là 0,531 giây khi lọc và 5,5 giây khi buộc dò regex toàn bộ. Không suy ra tốc độ toàn quy trình từ mẫu này.
- Dừng lượt xem trước đời đầu 20261216T102417Z-00f905c1 sau khi xác minh đúng tiến trình do mình khởi chạy. Lưu lý do trong lịch sử. Hai lần xuất kiểm chứng tiếp theo dùng thư mục báo cáo SQL riêng. Chạy graphify update . thành công sau lần sửa cuối. Không thay đổi quyền thư mục.

- Đối chiếu xuất chỉ đọc trên 105 chương trong ContextTranslate giữa bản bcbec1b trước lọc nhanh và bản sau tối ưu. Hai kết quả trong output/stage1-sql-checks/runs/20261216T103306Z-41f6ff2c và 20261216T104210Z-83425fa4 đều READY, khớp cấu hình, thống kê và SHA-256 của toàn bộ mẫu trước khi ghi. Mã băm 188a4da9b9126e12872c703ebccaae838b8fb485e2505492d55240966929797c. Cùng 2.955 mẫu train, 76 val, 80 val_labeled. Đây là so sánh hai phiên bản mã trên cùng DB và cấu hình, không phải so với bộ bundle tham chiếu khác tập val.
- 1.454/1.611 chunk kiểm tra vượt 32 dòng quy tắc xưng hô. Có 20 tên từ nhãn chưa được nhận diện qua văn bản. Chưa đổi giới hạn. Nên đo độ phủ quy tắc cần thiết và số token Gemma-4-E4B sau khi người dùng chốt seed trước khi thay đổi cách chọn. Kiểm tra lại 510 file dữ liệu gốc và liên kết báo cáo sau cùng, không thay đổi dữ liệu.

### 2026-12-16 · Stage 1 — Minh họa trước khi chốt phương án

- Thêm [STAGE1_OVERVIEW.html](STAGE1_OVERVIEW.html) ở gốc dự án. Trang tự chứa sơ đồ 3 luồng, kết quả xuất thử, so sánh 11 cấu hình gồm mốc hiện tại, độ phủ theo chương, ví dụ đổi thứ tự quy tắc, 5 tên thiếu trong seed và 7 mục soạn phản hồi. Lựa chọn chỉ tồn tại trong trang, không gửi thông tin.
- Số liệu là ảnh chụp tại 8134f0b. Phân biệt 1.611 chunk kiểm tra với 76 mẫu val (681 lượt có nhãn đối chiếu). Mức 464 → 565 lượt khớp là kết quả mô phỏng khi ưu tiên 36 đoạn trước, chưa đo chất lượng dịch. Chưa áp dụng phương án nào. Không sửa CLI, seed, workbook, SQL hoặc bundle. Khi cần hoàn tác chỉ gỡ trang minh họa và mục nhật ký này.

### 2026-12-17 · Stage 1G và 1H — Chuẩn bị thử nghiệm

- Xác minh SHA-256 bản sao 16/12 và từng file trong 225 file seed cùng 5 workbook trước khi làm. Rà nơi đọc và ghi cache, CSV đề xuất, backup ở Stage 1 và Stage 3. Giữ nguyên nội dung các file chính để người dùng tự làm sạch.
- Tải riêng cấu hình, chat template và tokenizer Gemma-4-E4B Unsloth tại 6f10b2aa522ba471321d8246fd71a3dfa8c5b9a2 về output/stage1-tools. SHA-256 tokenizer.json cc8d3a0ce36466ccc1278bf987df5f71db1719b9ca6b4118264f45cb627bfe0f. Không tải trọng số hoặc gửi truyện ra ngoài.

### Stage 1 • Thử nghiệm ưu tiên ngữ cảnh và bí danh (17/12/2026)

- Thêm `--recent-paragraphs`, `--max-pron-lines`, `--confirmed-aliases` cho luồng export. Mặc định vẫn là cách cũ. Chỉ xếp lại dòng xưng hô trong phạm vi chương, giữ nguyên điều kiện hiệu lực và trần chung.
- Tra bí danh SQL đã xác nhận theo nguyên từ, loại trường hợp trùng tên, nhiều chủ hoặc trùng thuật ngữ. Phân biệt cache khi bật/tắt. Ghi cấu hình trong manifest và đọc manifest cũ ở Stage 3, review và replay với hai tuỳ chọn mới tắt.

- Thêm `compare_context.py` đo cùng chunk bằng tokenizer và chat template Gemma-4-E4B, lưu prompt theo SHA-256 ngoài bundle thật. Đo độ phủ theo nhãn ở val. Với chương mới chỉ đếm quy tắc có cả hai tên gần chunk, không suy diễn chất lượng.
- `evaluate_context.py` chuẩn bị chạy riêng trên GPU với đúng SHA-256 adapter. Dùng greedy và tái sử dụng prompt giống hệt, chấm val bằng hàm Stage 2, giữ bản dịch chương mới để đọc tay. Không tải lên dịch vụ ngoài.

- Rà soát đường dẫn ở `extract_seed`, `suggest_pronoun_rules` và `s3_suggest_rules`. Với seed dự án, đề xuất (kể cả độ tin cậy cao) đi vào thư mục ngang cấp `seed_aux/review`, sao lưu vào `backups`, cache vào `cache`. Giữ chế độ đường dẫn cũ cho thư mục tùy chỉnh chưa tách. Chưa di chuyển dữ liệu trong bước sửa mã này.

- Thêm `stage1.py audit-seed` và `--no-db`. Đọc Excel cũ, so nhân vật, bí danh, thuật ngữ, quy tắc đã xác nhận, văn phong. Nhóm các đoạn liên quan theo chương và tách trường hợp chưa xác định. Thêm cột đối chiếu trên dashboard và Excel chỉ đọc, không tiếp nhận quyết định ghi đè qua resume.

- Đối chiếu nội dung và nhãn Excel với bản SQL cùng khóa trước khi replay. Dừng nếu khác, không tự sửa nhãn. Thêm mã SHA-256 riêng cho 4 file chuẩn, hỗ trợ cố định bản người dùng chốt qua `--seed-sha256`. Thêm kiểm thử thứ tự, phạm vi, bí danh, đường dẫn, SQL và manifest cũ/mới.

- Sau khi kiểm thử, chuyển 3 CSV đề xuất vào `seed_aux/review`, 4 bản sao vào `seed_aux/backups` và 214 tệp cache vào `seed_aux/cache`. SHA-256 của cả 225 tệp và 5 Excel khớp manifest và ZIP trước khi làm sạch. Giữ nguyên nội dung 4 nguồn và toàn bộ nhãn.

- Dùng cùng tuỳ chọn tokenizer Gemma văn bản cho lệnh export và so sánh. Ghi thêm số mẫu vượt cả giới hạn 3.072 của Stage 1 và 4.096 của lần huấn luyện. Khóa SHA-256 của adapter và prompt khi chạy trên GPU. Bổ sung kiểm tra báo cáo Excel, mã băm và tình huống đường dẫn cũ.

- Cập nhật `STAGE1_RUNBOOK.md` và `AI_SEED_AND_LABEL_GUIDE.md` về vị trí bản nháp, luồng audit, cách cố định seed, cách đo và chạy lại cùng adapter. Thêm bảng HTML so sánh tổng và theo từng chương trong thư mục thí nghiệm.

- Tạo `comparison.html` và gói ZIP cục bộ cho GPU, không kèm trọng số. Kiểm thử mã băm và số token cho 650 lượt dựng prompt (487 prompt khác nhau), kiểm tra bộ chấm với đáp án tham chiếu, không dùng kết quả tự kiểm tra này làm điểm dịch.

#### Đo và kiểm tra ngày 17/12/2026

- SQL chỉ đọc. `audit-seed` khớp 3.002/3.002 đoạn từ 5 workbook. Có 5 tên thiếu từ nhãn, 6 bí danh mơ hồ, 2 quy tắc trống và 33 khác biệt danh mục (22 chỉ ở seed, 8 chỉ ở SQL, 3 khác giá trị). Trang tổng hợp cũ gặp lỗi quyền thay tệp, đã tạo riêng thành công `output/stage1/seed-audit/runs/20261217T024532Z-132867b0` với dashboard và Excel. Không duyệt thay người phụ trách.
- `output/stage1/context/20261217T023846Z-49a00904` so sánh cùng các chương val 10, 32, 48, 58, 85. Chương mới 106–110 có 54 chunk chỉ dùng EN, không có nhãn đối chiếu. Tổng token dưới đây chỉ tính đầu vào. Cột vượt trần tính chuỗi val gồm cả đích. Mọi mẫu val đều nằm trong 4.096 token của adapter.

| Phương án | Khớp trên 681 | Token val | Vượt 3.072 trên 76 | Token chương mới | Giữ cặp gần |
| --- | ---: | ---: | ---: | ---: | ---: |
| Cả chương 32 | 464 | 150.476 | 0 | 91.747 | 314/369 |
| 36 đoạn 32 | 565 | 152.344 | 0 | 91.992 | 357/369 |
| 36 đoạn 40 | 575 | 166.737 | 4 | 96.662 | 369/369 |
| 36 đoạn 48 | 590 | 180.549 | 11 | 101.424 | 369/369 |
| 36 đoạn 32 kèm bí danh | 566 | 152.292 | 0 | 94.497 | 381/393 |

- 36/32 thêm 102, mất 1 ở chương 58 đoạn 84. 49 câu thiếu ngay từ danh sách ứng viên, nên tăng trần không giải quyết được. Export thử với 36/32 kiểm tra 1.611 chunk, 1.454 bị cắt, 2.955 train và 156 val hai kiểu, tối đa 3.055 token. Chưa công bố bundle.
- Adapter cục bộ `a0738c530b18d6e379006a8552abb65050819c0de9788534ee7207bc29062e41`. 39/76 bản ghi mốc có context khác bundle của lượt cũ (38 phần thuật ngữ và 1 phần xưng hô). Máy chỉ có đồ họa Intel, không có sẵn trọng số gốc 4-bit. Chưa sinh bản dịch mới, chưa kết luận chất lượng hoặc đổi mặc định.
- `run_tests.py` 835 bài gồm 800 đạt, 35 bỏ qua. `run_tests.py bundle` 90 đạt. Đã kiểm tra ZIP, bảng HTML, Excel và `git diff --check`. `graphify update .` hoàn tất, giữ nguyên cảnh báo môi trường thiếu `tree_sitter_sql` cho 6 tệp SQL.

### Stage 1 · Notebook so sánh và sắp xếp thư mục

- Chuyển 9 module nội bộ sang `pipeline/`, dùng import tương đối, sửa đường dẫn seed và cập nhật test. Gom mã thử nghiệm vào `experiments/`, hướng dẫn cũ vào `docs/`. Giữ lệnh `stage1.py`, công cụ độc lập, đường dẫn sổ tay và lệnh `compare_context.py` cũ. Không di chuyển dữ liệu hay sửa notebook huấn luyện.

Tạo `experiments/gemma4_context.ipynb` cho Kaggle dùng dataset ZIP cũ. Xác thực gói đầu vào, tự chọn adapter trên Hub theo SHA-256, ghim base model, kiểm tra đủ 5 phương án, cache 487 prompt, lưu tiến độ, chấm val và đóng gói ZIP gồm 650 bản dịch và 520 cặp đối chiếu. Token chỉ đọc qua Kaggle Secrets. Không tải lên Hub.

- Thêm hướng dẫn Kaggle, liên kết từ sổ tay và ngoại lệ .gitignore chỉ cho tài liệu Stage 1. Kiểm thử cấu trúc notebook, gián đoạn khi sinh, tiếp tục không chạy trùng, từ chối checkpoint khác cấu hình.

- Tách phần khai báo trong bài kiểm thử bằng AST để không phụ thuộc xuống dòng hoặc chạy nhầm lệnh cài gói, nạp model và gọi Hub.

- Xác minh sau khi chuyển thư mục. Toàn bộ test offline trước khi thêm hai bài notebook đạt 800, bỏ qua 35. Chạy lại Stage 1 sau khi thêm test đạt 238/238, bundle đạt 90/90. Lệnh audit ngoại tuyến tạo HTML và Excel. Kiểm tra ZIP và thư mục giải nén với tokenizer thật, 487 prompt khớp. Mô phỏng phần Hub, GPU và chấm điểm cho chế độ đầy đủ và chạy thử. Kiểm tra tiếp tục sau gián đoạn, không chạy lại prompt đã lưu. Chưa chạy GPU Kaggle hay tải adapter qua repo riêng tư (truy vấn không xác thực trả 401). Graphify đã cập nhật mã Python, không lập chỉ mục ipynb và cảnh báo thiếu tree_sitter_sql. Không ghi SQL hay sửa dữ liệu gốc.

### Stage 1 · Phân tích kết quả Kaggle Gemma-4-E4B

- Tạo báo cáo riêng tư `output/stage1/analysis/gemma4-63de7296d1.html` đối chiếu 1.715 đoạn, có bộ lọc và 16 ví dụ. Đã xác minh ZIP, SHA-256 bộ đầu vào, mã adapter trong metadata, 650 bản ghi, 487 prompt và chấm lại 380 lượt val. Đã thử bộ lọc, chọn chương, đoạn và phân trang.
- near32 giảm từ 38 xuống 33 cảnh báo trên 681 câu. Có 8 câu hết cờ và 3 câu thêm cờ. Cần rà lỗi đảo vai và các ngoại lệ vì 25 câu tham chiếu cũng bị đánh dấu. Trong 20 chunk mới chỉ đổi thứ tự, 19 chunk thay đổi bản dịch. Đã mô phỏng giữ thứ tự cũ khi không vượt 32 dòng, dùng near32 khi vượt trần. Chưa thay đổi mặc định, SQL, seed hay mã chạy.

### Stage 1 · Kết hợp 32 dòng và QA xưng hô

- Đặt mặc định trong cấu hình Stage 1 ở phạm vi cả chương, 32 dòng và tắt bí danh. Giữ thứ tự cả chương khi vừa trần. Khi vượt trần, ưu tiên chunk và tối đa 36 đoạn trước rồi bổ sung từ cả chương. Ghi chính sách trong manifest. Manifest cũ và bản review cũ đọc theo hành vi trước đây. Bổ sung cờ CLI để chạy lại phương án cũ hoặc near32 đầy đủ.
- Dùng một hàm kiểm tra chung cho báo cáo Excel có nhãn, chấm thử nghiệm và QA theo chunk. Đọc phần lời thoại đã trích, bỏ lượt có nhiều phát ngôn có thể thuộc nhiều người, bỏ cụm chỉ người thứ ba nhận diện được. Giữ riêng cảnh báo theo từ và nghi vấn đảo vai dựa vào câu EN–VI. Cờ nghi đảo vai là cờ mềm, có vai, đại từ và dấu hiệu để người đọc đánh giá.
- Thêm trường cảnh báo bản tham chiếu độc lập, không trừ tự động khỏi cảnh báo bản dịch. Giữ schema `pron_bad` cho các công cụ đang đọc và thêm `pron_review`, `reference_pron_review`. Đồng bộ mã dùng chung với bản Kaggle, giữ nguyên snapshot thử nghiệm cũ.
- Thêm `experiments/rescore_pronouns.py` và hướng dẫn. Kiểm tra SHA-256 của đầu vào và từng bản ghi trước khi chấm lại 380 lượt val trong ZIP Kaggle. Kết quả cục bộ ở `output/stage1/analysis/pronoun-qa-kaggle-v2.json`. So với mốc, gần 36 đoạn giảm cảnh báo theo từ từ 37 xuống 32 và nghi vấn đảo vai từ 5 xuống 4 trên 681 câu. Có 22 câu tham chiếu cần xem lại. Nghi vấn bao gồm chương 32 đoạn 112, Sensei tự xưng “em”. Đây là các dấu hiệu để duyệt tay.
- Ghép kết quả có sẵn để kiểm tra phương án kết hợp. Cả 76 chunk val vượt trần nên lấy kết quả near32. Trên 54 chunk mới có 25 chunk dùng near32 và 29 giữ prompt mốc, trong đó 22 chunk đổi bản dịch. Tổng token đầu vào trên chương mới là 91.992. Thêm kiểm thử ranh giới, cấu hình manifest cũ, cụm lời dẫn, ngôi ba, cờ mềm và bộ chấm tham chiếu. Seed và nhãn giữ nguyên để cùng rà soát riêng.
- Export xem trước trên SQL thành công trong thư mục báo cáo mới. Kiểm tra 1.611 chunk, 1.454 phải cắt, mẫu dài nhất 3.055 token. Bộ kiểm thử offline có 807 đạt và 35 bỏ qua. Bộ kiểm thử bundle đạt 90. Graphify cập nhật mã, vẫn báo môi trường thiếu bộ phân tích SQL.

## 2026-12-17 — Rà nhân vật và ngừng dùng bảng mô tả cảnh

- Trước khi sửa, lưu 4 tệp seed, 5 Excel gốc, bộ tham khảo 116 hồ sơ học sinh, CSV cảnh và script bước 8 vào `data/backups/seed_characters_20261217/before.zip`. Đối chiếu từng tệp trong ZIP với `sha256.json`. Mốc ban đầu có 94 khóa nhân vật, 353 quy tắc. SQL có 285 khung cảnh với cả 4 trường nội dung đều NULL.

- Sao lưu `ChapterScenes.json` và `restore_ChapterScenes.sql` cùng thư mục dự phòng. Thử khôi phục trên bảng tạm, khớp từng giá trị của 285 dòng, ghi lại IDENTITY 405. Có 4 dòng confirmed và 281 suggested.
- Gỡ tạo khung khi nhập nhãn, yêu cầu bảng khi kiểm tra DB, truy vấn và ghép cảnh trong bước 9, đồng bộ CSV cảnh và tạo khung trong `ctx.py`. Bỏ bảng khỏi schema cài mới và cập nhật số bảng trong hướng dẫn cài. Giữ SceneBreak, SceneState, sự kiện đổi xưng hô và khối rỗng của template v2 để giữ tương thích adapter.

- Chuyển script bước 8 và `scenes_to_fill.csv` đã kiểm tra SHA-256 sang thư mục sao lưu. Xóa riêng `dbo.ChapterScenes` trong DB `ContextTranslate` theo xác nhận. Kiểm tra tên server, DB, khóa ngoại, dữ liệu và cấu trúc cột so với bản sao trước khi xóa. Thử dựng ngữ cảnh trong giao dịch rồi mới commit. Sau giao dịch còn 18 bảng, 216 cột, 105 chương, 20.175 đoạn và 184 dấu ngắt như cũ. Cập nhật sơ đồ, tài liệu SQL và luồng bước 7 sang 9.

- Đối chiếu 116 hồ sơ trong `temp/students_clean.json` với nguồn Anh 1–110, 5 Excel, 353 quy tắc và các khóa ngoại SQL. Trong `characters.csv` đưa 14 tham chiếu văn hóa và cách gọi Young Judge của Koharu ra `seed_aux/review/characters_references_20261217.csv`. Giữ nguyên 8 trường gốc và ghi lý do theo chương. Không ghi đè tệp đề xuất cũ.
- Khôi phục 5 khóa lịch sử Agent, Guard, Soul Arisu, Saori + Shiroko và Sensei + Shiroko. Giữ hai nhóm theo đúng tên có dấu phẩy của Excel. Có đủ khóa cho 31 đoạn và 9 quy tắc từng thiếu tên. Giữ Alice/Aris và Soul Arisu riêng. Thêm Miyako, Saki, Miyu, Moe từ RABBIT sau đối chiếu chương 107–109. Tách Anubis khỏi Shiroko theo chương 71, 91 và 92. Tổng 94 − 15 + 10 = 89 khóa.
- Sửa CLB và tên hiển thị Koyuki, thêm họ tên, biến thể Kazusa, Rio, Shiba Seki. Bỏ tên lặp People, phần tên bị ngắt Rikuha, cách gọi quá rộng The man, Traveler, Aunty, Horus và các danh xưng dễ trùng với SQL hoặc glossary khỏi bí danh. Giữ Misono Mika để duyệt tên đầy đủ. Chưa đồng bộ thay đổi nhân vật vào SQL, giữ nguyên glossary, quy tắc và nhãn.

- Dùng chung `character_rx` ở bước 9, 10 và công cụ so phương án 10c. Guard, Agent, Mine, Key cần viết đúng hoa thường khi dò tên tự do để tránh các cụm như “let her guard down” và “the key is mine”. Vẫn nhận speaker/listener đã gán nhãn. Giữ cách dò thuật ngữ và các tên còn lại. Thêm ba kiểm thử cho nhận diện, nhãn ưu tiên và đọc ngữ cảnh không cần bảng cảnh.

- Kiểm thử schema cũ còn đếm 21 bảng. Cập nhật thành 20 và kiểm tra riêng rằng không còn tạo bảng cảnh nhưng giữ hai trường ngắt cảnh và trạng thái.

- Đánh số lại mục SQL sau khi rút bảng cảnh. Bổ sung tiêu chí duyệt nhân vật, giới hạn upsert và cách giữ tương thích template vào README của Stage 1.

- Tạo `output/stage1/characters-audit/characters.html` để tra cứu từng khóa, đối chiếu hồ sơ game và duyệt từng thay đổi trước khi ghi SQL. Tách rõ các tên chỉ có trong SQL và quyết định chờ duyệt. Báo cáo audit chuẩn xác nhận 3.002 đoạn khớp SQL, 0 tên Excel thiếu.

- Kiểm tra cuối đợt nhân vật. Tệp CSV nháp có 89 khóa, 107 bí danh. Hồ sơ game khớp 60 khóa. Khi chỉ xét seed, còn Misono Mika trùng glossary. Tính cả SQL hiện có thì có 6 bí danh cần xem. Audit ở trạng thái REVIEW, chưa nhập danh mục nhân vật. Kiểm tra SHA-256 của toàn bộ tệp sao lưu, bản gốc Excel, glossary, quy tắc, hướng dẫn văn phong và JSON tham khảo.
- Thử thay danh mục nhân vật trong bộ nhớ, giữ quy tắc SQL có khóa tương ứng. Trên 105 chương đã nhập, dựng 240 chunk có nhãn và 1.517 chunk bỏ dấu ngắt cảnh, offset 0. Có 1.374 chunk phải cắt quy tắc, mọi kết quả đều ≤32 dòng. Đây là phép thử dựng ngữ cảnh, chưa chạy lại dịch hay đo chất lượng. Không so trực tiếp với lượt export có cấu hình chia khác.
- Kiểm tra DB đạt 7 bảng bắt buộc, offline 810 đạt và 35 bỏ qua, bundle 90 đạt. `git diff --check` đạt. Đã chạy `graphify update .`, môi trường còn thiếu tree_sitter_sql nên kiểm tra SQL qua script, test schema và DB thực tế.

## 2026-12-17 — Bổ sung danh mục game, đồng bộ nhân vật và làm sạch glossary

- Sao lưu seed, JSON game, 5 Excel, ghi chú duyệt nhân vật vào `data/backups/seed_game_glossary_20261217/before.zip`. Xuất danh mục, bí danh, quy tắc, thuật ngữ và khóa nhãn hiện tại của SQL vào `before_sql.json`. Kiểm tra bản sao theo `sha256.json` trước khi chỉnh.

- Đổi khóa và tên hiển thị Natsume Iroha thành Iroha, giữ Natsume Iroha làm bí danh. Thêm đủ 56 hồ sơ còn thiếu từ dataset, kể cả các hồ sơ khách mời. Mô tả hồ sơ mới ghi trường và câu lạc bộ khi có dữ liệu. Bổ sung 52 bí danh họ tên đầy đủ, giữ các cách viết đã có. Tổng danh mục có 145 khóa. Họ tên Sunaookami Shiroko thuộc khóa Shiroko để tránh trùng với Anubis.

- Dùng chung nhận diện tên cho ngữ cảnh có nhãn, không nhãn và công cụ kiểm tra. Tên ngắn nằm trong họ tên của nhân vật khác không kích hoạt thêm khóa, có kiểm thử Shokuhou Misaki và Misaki. Hare và Ui cũng xét đúng hoa thường. Bộ nạp ngữ cảnh bỏ qua nhân vật SQL được đánh dấu rejected để lưu lịch sử ngoài danh mục đang dùng.

- Ghi giao dịch nhân vật vào ContextTranslate bằng bước 4. Thêm 62, cập nhật 7, giữ nguyên 76 khóa seed. Có 146 khóa dùng được gồm 145 khóa seed và Prefect Team Head đang có rule riêng. Đặt 9 tham chiếu văn hóa SQL ở trạng thái rejected sau khi đối chiếu khóa ngoại, tắt xác nhận 15 bí danh cũ. Giữ các dòng lịch sử ở DB. Kiểm tra ID nhân vật hiện hữu, 20.175 khóa nhãn, 344 quy tắc và 307 mục glossary trước khi commit. Chi tiết trong \`characters_sync.json\`.

- Đợt glossary đối chiếu 110 chương Anh và tên trường, CLB trong 116 hồ sơ game. Gộp 7 cặp thành mục chính và biến thể: Abydos Task Force, Rabbit Platoon, Game Development Club, Correctional Bureau, First Aid Medicine Club, Valkyrie's Security Bureau và Supernatural Phenomenon Task Force. Giữ bản gốc kèm lý do trong \`seed_aux/review/glossary_changes_20261217.csv\`.
- Bổ sung 4 tên có bằng chứng từ truyện: Public Peace Bureau, Abydos High School, Gehenna Academy và Arius Branch School. Giữ Public Peace Bureau riêng Public Safety Bureau. Thêm biến thể Foreclosure Task Force, Gourmet Research Club, After-School Sweets Club, Cleaning & Clearing, RedWinter và Sister Hood. Các tên game còn thiếu căn cứ để đưa vào prompt được liệt kê trong báo cáo.
- Chuyển Misono Mika sang danh mục nhân vật qua alias hiện có; lưu riêng Fear và mẫu SFX Pakababam pabam?! với lý do. Bỏ Overheal tự lặp và biến thể Việt của General Student Council, Justice Task Force. Sửa loại AL-1S thành mã định danh và đưa đích SFX Kiiiaaaa!!!! về đúng dạng giữ nguyên của prompt. Có 305 mục, gồm 135 SFX. Mỗi mục có căn cứ trong nguồn Anh. Glossary SQL là mốc đối chiếu đợt này.

- Kiểm tra sau đồng bộ và làm sạch glossary. Audit báo 0 tên Excel thiếu, 3.002/3.002 đoạn khớp SQL, 1 bí danh mơ hồ khi tính cả glossary SQL. Bảng đối chiếu 55 tên trường và đơn vị game trong \`output/stage1/seed-game-review/glossary_game_review.md\` và audit HTML/Excel trong \`output/stage1/seed-game-review/audit\`. Các quyết định còn lại gồm tên tiếng Việt Public Peace Bureau và dòng Yeah → Nn chỉ có trong SQL.
- Kiểm tra offline 811 đạt, 35 bỏ qua. Bundle 90/90. Đã kiểm tra lại SHA-256 của seed gốc, nhãn và SQL backup, chạy \`git diff --check\` và \`graphify update .\`. Graphify vẫn báo chưa có bộ phân tích SQL tùy chọn.

## 2026-12-17 — Áp dụng glossary đã duyệt và rà soát xưng hô theo tuổi

- Sao lưu bốn tệp seed, năm Excel, JSON game và tệp duyệt trước khi sửa vào data/backups/seed_rules_20261217/before.zip. Lưu danh mục, bí danh, glossary, quy tắc và khóa nhãn từ ContextTranslate vào before_sql.json và ghi SHA-256 để đối chiếu.

- Chuẩn hóa SpeechStyle trong characters.csv cho Shiroko với Nn, Hoshino với Uhehe và Uhe, Wakamo với Darling khi gọi Sensei. Các ghi chú nêu sắc thái trong đúng lời thoại. Giữ bản dịch Darling → Chàng đã duyệt trong glossary.

- Đồng bộ glossary trong một giao dịch SQL. Thêm 9, cập nhật 18, giữ nguyên 278 mục CSV. Đặt IsActive=0 cho 11 mục cũ, gồm Yeah → Nn và 10 mục đã lưu riêng. Kiểm tra 305 mục nạp vào ngữ cảnh, bản dịch Public Peace Bureau là Cục An Ninh Trật Tự, ba SpeechStyle mới, 20.175 khóa nhãn và 344 quy tắc SQL trước khi commit. Danh sách thay đổi trong glossary_sync.json.

- Rà 353 quy tắc bằng CharacterAge của 116 hồ sơ game, trong đó 113 có tuổi cụ thể. Ghép khóa Alice với Aris, Anubis với Shiroko Terror. Có 137 quy tắc xác định được tuổi cả hai vai. Cách gọi mặc định để duyệt là chị → em hoặc em → chị theo tuổi, áp dụng khi giọng và quan hệ trong cảnh phù hợp.
- Đối chiếu 1.893 đoạn đã duyệt có người nói và cần quy tắc. CSV và SQL đều có khóa áp dụng cho từng đoạn này. Có 39 quy tắc khác tuổi cần xét thêm lời thoại trung tính, 26 đã có cặp xưng gọi theo tuổi, 21 có cặp tuổi lệch nhưng chưa có đoạn dùng. Hai quy tắc trống là Hiyori → Wakamo và độc thoại của Saori. Chưa có bằng chứng để điền tự động. CSV và SQL có 13 khóa khác nhau gồm 10 chỉ CSV, 1 chỉ SQL, 2 khác nội dung.
- Tạo trang có tìm kiếm, bộ lọc và điểm dẫn chứng trong output/stage1/pronoun-review/pronoun_review.html. Đây là kết quả rà soát để duyệt. Dữ liệu quy tắc xưng hô vẫn ở bản đã sao lưu.

- Audit sau giao dịch xác nhận glossary khớp SQL, 0 bí danh mơ hồ, 0 tên Excel thiếu và 3.002 đoạn khớp SQL. Kiểm tra SHA-256 bản sao, chỉ characters.csv thay đổi trong seed lần này. Kiểm tra đủ 353 hàng duyệt và liên kết báo cáo HTML.

## 2026-12-17 — Đề xuất duyệt xưng hô trước đồng bộ

- Đối chiếu khóa của 344 quy tắc SQL và 20.175 đoạn với bản sao bằng truy vấn chỉ đọc. Tạo output/stage1/pronoun-review/proposal_39_2_13.html gồm 39 cặp với 197 đoạn song ngữ, 2 khóa trống với 9 đoạn, quyết định đề xuất cho từng chỗ trong 13 chỗ lệch và ví dụ hai chiều Koharu / Hanako từ bản Việt chương 28–29. Kiểm tra số hàng, liên kết, SHA-256 quy tắc CSV và 5 Excel.
- Kiểm tra template và QA theo vai. 199/353 dòng có nhiều lựa chọn ở một trong hai cột, 85 dòng có ở cả hai. Đo bằng tokenizer Gemma-4-E4B cho từng dòng riêng, Koharu → Hanako giảm từ 32 xuống 20 token và chiều ngược từ 25 xuống 20. Khi áp cứng cặp chính trong mô phỏng QA với hai ngoại lệ theo trạng thái, số đoạn bị gắn cờ tăng từ 6 lên 24. Đánh dấu 18 đoạn để duyệt. Đây là thử nghiệm QA trên bản dịch hiện có, chưa chạy A/B dịch. Chỉ tạo bản xem trước, không ghi seed hay SQL.

## 2026-12-17 — Áp dụng quyết định xưng hô và thử nghiệm A/B

- Sao lưu seed, 5 Excel, hồ sơ game và bản duyệt 39/2/13 vào data/backups/seed_pronouns_apply_20261217/before.zip. Lưu SQL gồm nhân vật, thuật ngữ, 344 quy tắc và khóa nhãn vào sql.json. Kiểm tra SHA-256 từng tệp và đối chiếu quy tắc, khóa nhãn với mốc trước.

- Đồng bộ đúng 4 khóa bằng bước 5. Nhập Ako → Hina (tôi → Hội trưởng), Sensei → Hina (thầy → em). Đổi hai khóa Sensei không rõ người nghe ở speech và thought về mình, để trống address. Trong CSV, đặt confirmed=N cho 8 đề xuất chờ đủ chứng cứ gồm Ako ↔ Alice, Ako ↔ Misaki, Ako ↔ Saori, Hina → Sensei hostile, Koharu → Ako. Giữ Prefect Team Head trong SQL. Kiểm tra đủ 345 khóa CSV đã duyệt khớp SQL, 346 khóa SQL kể cả lịch sử và khóa nhãn không đổi.

- Bước 9, 10 và 10c bỏ qua hai khóa trống khi dựng hoặc xếp dòng prompt. Bước 6c và 10b báo thiếu nội dung với các đoạn không có hướng dẫn dùng được, giữ nguyên ID lịch sử và cảnh báo audit. Dòng chỉ có refer vẫn có hiệu lực.

- Lưu phương án thử ở seed_aux/review/pronoun_rules_B.csv. Áp đủ 39 quyết định, chuẩn hóa hai chiều Koharu ↔ Hanako và ba chiều ngược ở Abydos. Thêm hostile riêng cho Mika → Shiroko. Aru → Saori có ngoại lệ 8:224, giữ tôi ở 8:178 dù cùng angry. Lưu các cặp QA theo đúng chương, đoạn và hai vai vào pronoun_qa_pairs.csv. Giữ cờ cho 48:77 và 48:140 để rà bản dịch hoặc người nghe.

- QA dùng chung và bản đóng gói Kaggle kiểm từng cặp thay thế đầy đủ theo chương, đoạn, người nói, người nghe và mode. Thêm xử lý tụi em và cờ mềm cho nghi vấn đảo vai chị/em trong câu chủ ngữ trực tiếp. Bước 6c có --qa-pairs, bộ chấm train_utils đọc qa_pairs từ nhãn khi có để cùng chấm A/B, tách ngoại lệ khỏi văn bản prompt.

- Thêm experiments/compare_pronouns.py dựng hai nhánh từ SQL và bản CSV thử trong bộ nhớ. Cùng trần 32 dòng, ưu tiên 36 đoạn khi cần cắt, giữ nguyên lịch sử và ví dụ cho từng cặp. Dùng cùng một bộ chấm cho cả hai, tách riêng các chương minh họa đã dùng khi đề xuất.

- Thêm kiểm thử hồi quy cho cặp bị ghép chéo, số nhiều tụi em, đảo vai chị/em, khóa trống và dòng chỉ có ngôi ba.

- Tạo notebook experiments/gemma4_pronoun_ab.ipynb ghép theo SHA-256 với output/stage1/pronoun-ab/gemma4-pronoun-ab.zip. Tận dụng cấu hình adapter Hugging Face đã chạy trước, kiểm tra checksum và checkpoint. Notebook xuất báo cáo, bản dịch ghép cặp, blind.csv và key.csv để đọc mù.

- Đo từng prompt trước khi dịch bằng tokenizer Gemma-4-E4B. Mặc định notebook chạy 147 cặp khác đầu vào (34 val, 113 case). 42 cặp val và 54 cặp chương 106–110 trùng hoàn toàn, có thể chạy kèm bằng CHANGED_ONLY=False. Ghi cặp nhân vật thay đổi trong blind.csv để tra cứu. Thêm --rules vào bước 6c để chạy bản thử mà không đổi CSV đang dùng.

- Ghi quy trình dùng gói riêng tư, chạy QA bằng CSV B, dựng lại gói và cách đọc kết quả vào experiments/README.md.

- Kiểm tra lại 3.002 đoạn Excel. Trong 1.893 đoạn đủ điều kiện QA, 1.884 có hướng dẫn và 9 đoạn thuộc hai khóa trống. Bản B có 47 đoạn bị gắn cờ trước khi đối chiếu 24 ngoại lệ, còn 25 sau đối chiếu. Trong 18 đoạn phát sinh ở lần rà trước, còn 48:77 và 48:140 cần đọc thủ công. Chạy riêng bước 6c trên chương 32 và 48, ghi output/stage1/pronoun-ab/qa_ch32_48.md. Đây là kết quả kiểm tra bản dịch tham chiếu.
- Bộ kiểm thử có 814 ca đạt và 35 ca bỏ qua. Chạy lại riêng bundle đạt 90/90. Đối chiếu SHA-256 bản sao lưu, CSV B và nội dung gói Kaggle. Kiểm tra token cho 390 prompt duy nhất, trong đó 294 prompt chạy mặc định. Thử quy trình chấm và xuất ZIP bằng dữ liệu giả lập. Chờ kết quả dịch Gemma-4-E4B trên Kaggle trước khi áp dụng bản B vào SQL.

## 2026-12-17 — Chốt phương án sau khi đọc kết quả Kaggle A/B

- Kiểm tra gói pronoun-ab-results.zip và đối chiếu 294 lượt dịch với đầu vào. Chấm chéo 311 đoạn val theo hai bộ quy tắc, đọc sáu đoạn thay đổi cảnh báo và kiểm tra ảnh hưởng của trần 32 dòng. Ghi phân tích vào [docs/STAGE1_PRONOUN_AB.md](docs/STAGE1_PRONOUN_AB.md).
- Tạo output/stage1/pronoun-ab/pronoun_rules_selected.csv từ bản A. Chọn bốn chiều Koharu ↔ Hanako, Shiroko → Mika và Saori → Atsuko từ B. Kiểm tra đủ 353 khóa, giữ 345 Y và 8 N. Giữ seed chính, SQL, Excel và dữ liệu thử nguyên trạng.
- Mô phỏng thay bốn dòng trong các ngữ cảnh đã đóng gói. 95 đầu vào khớp A, 27 khớp B, còn 25 đầu vào khác cả hai. Chưa chạy model cho phương án kết hợp.

## 2026-12-17 — Đồng bộ phương án kết hợp và kiểm tra hội thoại

- Đối chiếu SHA-256 bản A và bản chọn đã duyệt. Sao lưu 4 tệp seed, 5 Excel, các CSV thử và bảng ngoại lệ vào data/backups/seed_pronouns_hybrid_20261217/before.zip. Lưu 346 quy tắc, 155 nhân vật và 20.175 bộ khóa đoạn/người nói/người nghe từ ContextTranslate vào sql.json. Kiểm tra nội dung ZIP, JSON và ghi sha256.json trước khi sửa.

- Dùng seed_rules của bước 5 trong giao dịch SQL, chỉ cập nhật RuleId 193, 543, 545 và 583. Thay pronoun_rules.csv bằng bản chọn đã kiểm tra. Kết nối lại và đối chiếu 345 dòng Y, giữ 8 dòng N ngoài lần nhập, 346 quy tắc SQL kể cả lịch sử. Các trường đã đổi chỉ gồm SelfPronoun, AddressPronoun và Notes. Nhân vật và 20.175 bộ khóa nhãn không đổi.

- Thêm src/shared/dialogue_qa.py để suy vai từ lời dẫn, lời gọi tên và câu đáp có căn cứ trong EN. Tách gợi ý khỏi nhãn đã duyệt. Kiểm tra đổi đại từ trong một lượt và giữa các lượt cùng chiều, tách theo chương, khoảng trống, ngắt cảnh, quy tắc và trạng thái.
- Đưa gợi ý EN vào hai lượt auto_label, đổi phiên bản cache sang v2. Bước 6c hỗ trợ kiểm tra hội thoại cả có nhãn và không nhãn. Đưa số liệu và cảnh báo vào QA hằng ngày, dashboard và Excel của audit-seed. Không biến gợi ý thành nhãn SQL.
- Nối QA hội thoại với s3_checks khi kết quả đúng cấu trúc. Dùng quy tắc trong ngữ cảnh và tên nhân vật, thêm cờ mềm dialogue_review, không tính vào xếp hạng thử lại. Đổi QA_VERSION sang 3. Giữ nguyên mẫu prompt dịch.

- Sau khi đối chiếu nhãn, giới hạn lời dẫn theo mệnh đề, phân biệt tên gọi và tự giới thiệu, xử lý hậu tố -chan/-san/-sama/-senpai và nhiều người nghe. Chỉ nối lời qua đoạn im lặng khi có bằng chứng cùng người nói ở cả hai phía. Đánh dấu mâu thuẫn trong auto_label, giữ cột nhãn chính. Bổ sung hướng dẫn vào README của Stage 1.
- Thêm 12 kiểm thử ở src/shared/test_dialogue_qa.py, tests/stage1/test_dialogue.py và tests_s3/test_s3_checks.py. Chạy run_tests.py ngoại tuyến, 826 ca đạt và 35 ca bỏ qua trên 861 ca. Kiểm tra bước 6c với Excel 32/48. Chạy QA trên 686 đoạn chương 106–110, gặp lại đoạn VI 26 chương 108 chưa căn được và 12 mục cần duyệt. Chạy riêng 106–107, 109–110 xuất được workbook. Không sửa nguồn hay nhãn.
- Chạy audit-seed với SQL, báo cáo output/stage1/dialogue/audit/dashboard.html. 3.002/3.002 đoạn khớp SQL, 17 mục hội thoại gồm 13 mơ hồ, 3 người nghe khác hoặc trống (5:274, 10:64, 48:112) và một lượt đổi cách xưng (48:78). Trên chính dữ liệu dùng để điều chỉnh, 111/111 gợi ý người nói, 226/229 người nghe và 25/25 cặp đầy đủ trùng Excel. Chưa đo trên tập độc lập. Giữ 2 quy tắc trống, 5 nhân vật chỉ có trong SQL (Hatsune Miku, Misaka Mikoto, Prefect Team Head, Saten Ruiko, Shokuhou Misaki) và 1 quy tắc lịch sử của Prefect Team Head. Bản sao trước giao dịch có các bản ghi này.
- Chạy lại s3_checks trên 294 đầu ra từ pronoun-ab-results.zip và ngữ cảnh đúng mã prompt. Cờ dialogue_review xuất hiện ở B 29:216 (đổi từ em ở 214 sang chị) và B 48:29 (trộn tôi và em). Không chạy lại mô hình, không gọi API gán nhãn. Chưa thể kết luận chất lượng dịch đã tăng.

## 2026-12-17 — A/B gợi ý người nói và người nghe cho Gemma-4-E4B

- Thêm experiments/compare_dialogue.py. Dựng A từ SQL sau khi chốt bốn quy tắc. B chỉ thêm tên có dấu hiệu trực tiếp từ EN trong ô vai sẵn có của prompt v2. Loại trường hợp mơ hồ và hai kiểu suy đoán gián tiếp. Cả hai giữ cấu hình 32 dòng và 36 đoạn. Không thay seed, SQL, mẫu dịch chính hoặc bundle huấn luyện.
- Tạo output/stage1/dialogue-ab/gemma4-dialogue-ab.zip và experiments/gemma4_dialogue_ab.ipynb, khóa phiên bản model và adapter theo lần chạy trước. Kiểm tra SHA-256 gói, adapter và từng prompt. Chỉ dịch mặc định 216/314 cặp, gồm 60 val, 23 new, 133 case. Có 397 gợi ý gồm 29 đủ hai vai, 123 chỉ người nói và 245 chỉ người nghe. Val có hai gợi ý khác nhãn, 10:64 và 48:112. Giữ nguyên để đánh giá rủi ro.
- Chấm cả hai đầu ra bằng bản ghi A và cùng nhãn val, tách QA hội thoại khỏi điểm đối chiếu nhãn. Bổ sung by_role.csv và paragraphs.csv, đọc mù, khôi phục checkpoint và hướng dẫn experiments/README.md. Gói kết quả mặc định là dialogue-ab-results.zip.
- Thêm tests/stage1/test_compare_dialogue.py kiểm tra độc lập nhãn, lọc gợi ý mơ hồ và hiển thị vai khi chỉ có người nghe. Kiểm tra ngoại tuyến các chế độ thử, mặc định và đầy đủ bằng đầu ra giả lập. Đọc được cả ZIP và thư mục giải nén, kiểm tra mã băm, khôi phục và xuất báo cáo. Tokenizer Gemma xác nhận 530 prompt riêng biệt. Mặc định 432 lượt, dài nhất 2.443 token đầu vào, có 550 đoạn val chấm được mỗi nhánh khi cấu trúc đủ. Chưa chạy sinh trên GPU.

- Chạy 249 kiểm thử Stage 1, tất cả đạt. Cập nhật Graphify sau thay đổi mã Python. Sáu tệp SQL không được phân tích vì môi trường thiếu tree_sitter_sql. Không sửa tệp SQL.

## 2026-12-18 — Phân tích A/B gợi ý người nói và người nghe

- Đối chiếu gói đầu vào, metadata và 432 bản dịch với 5.940 hàng theo đoạn. Chấm lại val từ đầu ra thô, đối chiếu quy tắc thực sự có trong prompt và đọc các đoạn đổi nghĩa. Ghi kết quả và đề xuất vào [docs/STAGE1_DIALOGUE_AB.md](docs/STAGE1_DIALOGUE_AB.md).
- Đề xuất giữ A. Trên 550 đoạn val, cờ từ ngữ giảm 28 xuống 26, nghi đảo vai tăng 2 lên 3. Ở 109 đoạn gắn gợi ý, tổng số đoạn có cờ tăng 3 lên 5. Cần rà dữ liệu và đo lại 98 đoạn thiếu quy tắc trước khi thay đổi cách chọn ngữ cảnh. Không thay seed, SQL, nhãn, prompt hoặc tạo bundle mới.

## 2026-12-18 — Giữ prompt A và rà soát dữ liệu trước khi train lại

- Theo quyết định của người dùng, giữ A (không thêm gợi ý vai hội thoại). Đọc SQL ở chế độ chỉ đọc, đối chiếu 5 Excel, seed, cấu hình và hai bản JSONL trong data/export và drive_bundle. Lưu ảnh chụp tạm phục vụ tính toán cục bộ trong output/stage1/train-audit-20261218.
- Dựng thử trong bộ nhớ theo cấu hình A với 36 đoạn gần nhất và trần 32 dòng. Đếm lại token bằng tokenizer Gemma-4-E4B cục bộ, gồm cả bản dịch. Căn thử lại các tệp nguồn EN/VI chương 1–110, đối chiếu với 20.175 đoạn SQL chương 1–105. Chưa ghi vào dữ liệu, sửa pipeline hoặc xuất bundle.

- Tạo [review.xlsx](output/stage1/train-audit-20261218/review.xlsx) để ghi quyết định cho 21 mục, tra 105 chương, 2.232 đoạn có cờ hoặc thuộc nhóm cần xem, 2.955 mẫu train thử và 21 mã kiểm tra đầu vào. Đã rà QA hội thoại, các đoạn gộp và các bản dịch bị mất ý. Chưa áp dụng bất kỳ đề xuất nào.

- Tạo [dashboard.html](output/stage1/train-audit-20261218/dashboard.html) tra 20.175 đoạn, kèm câu liền kề và đề xuất theo mã trong Excel. Đối chiếu lại 98/550 đoạn A/B thiếu cặp đúng vai và chế độ. Thử riêng trên val trong bộ nhớ, trần 40, 48 và 9.999 khôi phục lần lượt 8, 17 và 46 trong 98 đoạn này. Không đổi mặc định hay sinh bản dịch mới.

- Bổ sung cảnh báo tại 85:1 trên cả hai báo cáo vì căn lại trả về VI trống trong khi SQL và Excel có bản dịch đã duyệt. Giữ nguyên val. Đã kiểm tra chức năng tra cứu, lọc và mở ngữ cảnh của HTML ở chiều rộng 390 và 1.280 px.

- Xác minh lại 6 sheet, 21 mục duyệt, số mẫu, liên kết mã đoạn, dữ liệu nhúng HTML và SHA-256 của 21 tệp đầu vào. Dọn 7 tệp tạm do lượt rà soát này tạo. Chỉ giữ hai báo cáo cục bộ và nhật ký. Kết quả dự kiến 17.223 đoạn train riêng biệt và 1.029 đoạn val. Mẫu 1.907 vượt 17 token. Chờ duyệt trước khi sửa dữ liệu hoặc tạo bundle.

## 2026-12-18 — Làm sạch dữ liệu train theo A

- Sao lưu Excel lịch sử, seed, nguồn EN/VI, bản xuất đang dùng, cấu hình và báo cáo duyệt vào data/backups/stage1-train-cleanup-20261218/files-before.zip. Kiểm tra CRC và lưu SHA-256 của từng tệp. Phạm vi duyệt gồm P0.1–P0.10 và P1.1–P1.8, cùng đợt 2 căn chỉnh và đợt 3 văn phong, nhãn.

- Sao lưu và kiểm tra 20.175 đoạn SQL cùng các bảng Chapters, Characters và PronounRules trong data/backups/stage1-train-cleanup-20261218/sql-before.zip.

- Áp dụng 681 cập nhật có điều kiện trên SQL. Sao chép 10 đoạn đã xác nhận liên quan sang ba Excel chính, giữ ID và nhãn xác nhận cũ. Bản trước/sau từng trường và lý do trong data/backups/stage1-train-cleanup-20261218/changes.json. Đưa 66 bản sửa tự động vào data/transfer_and_annotation/stage1_reviewed_paragraphs.json để lần nhập sau chỉ áp dụng khi đúng mã và cả hai băm nguồn khớp.
- P0.1–P0.9. Sửa 9:227, khôi phục nội dung 52:51–52, 76:67, 56:27 và 105:26. Đưa lời dịch về đúng đoạn tại 24:112–113, 72:30–31, 79:85–87 và 84:82–83, giữ định danh. Sửa thêm các lượt lệch tại 31:190–193, 55:215–216 và 15:176–178, giữ phần ghi chú ngoài dữ liệu train.
- P1.1–P1.7. Sửa thành ngữ tại 103:148–149, bổ sung Misaki ở 5:274, đổi cách xưng của Atsuko tại 9:124 và chuẩn hóa tiền tố trích xuất, dấu thoại, khẩu ngữ và lỗi chữ có căn cứ. Giữ sắc thái lời thoại 89:118, giữ các ngoại lệ mật khẩu và ngôi ba. Đánh dấu 73:23 cần thêm căn cứ xác định người nói. Giữ val hiện tại.
- Đợt 2. Ghi mức căn lại cho các đoạn 101–105 có EN/VI trùng từng chữ, và không coi các mức tự động là nhãn đã xác nhận. Chặn đầu cặp 2 EN → 1 VI còn cờ trong đích train tự động và ngữ cảnh trước. Cặp gộp 1 EN → 2 VI có thể dùng nếu cả hai phần thực sự dịch cùng nguồn.

- P0.10. Bước export đo prompt và đích bằng tokenizer khi được cấu hình. Với mẫu train quá dài, thử rút ví dụ cũ trước, sau đó mới rút ngữ cảnh trước, rồi tính lại mã băm ngữ cảnh. Xuất thật dừng nếu bản rút vẫn quá trần. Xem trước báo số token còn vượt. Với Gemma-4-E4B dùng tokenizer cục bộ qua `--tokenizer` và trần `--max-seq 3072`.
- Kiểm tra 66 bản sửa khi chạy lại trên 37 chương. Mỗi bản áp dụng với EN và VI gốc, bỏ qua khi nội dung nguồn không khớp. Đối chiếu năm workbook với bản sao và SQL, xác nhận 11 ô thay đổi trong 10 đoạn; hai workbook chỉ chứa val dùng nguyên tệp. SHA-256 của seed, nguồn EN–VI và bundle cũ khớp bản sao.
- Chạy 249 kiểm thử Stage 1 thành công với `unittest discover`. Chạy `graphify update .` thành công. Môi trường Graphify hiện thiếu tree_sitter_sql cho các tệp SQL.

- P1.8. So sánh cùng mẫu train giữa cách chọn hiện tại và cách luân phiên trong tối đa 24 ứng viên gần nhất cùng mức liên quan cho prompt không nhãn. Tỷ lệ bốn ví dụ phổ biến nhất từ 42.04% xuống 6.81%. Số cặp ví dụ riêng từ 571 lên 637. Giữ chính sách chọn ví dụ A trong bản chính. Phép thử đo phân bố và token, chưa đo lại chất lượng dịch.
- Đối chiếu sau sửa. Train có 2959 mẫu, 17269 đoạn riêng, 30498 lượt đích. Val có 1029 đoạn riêng. Không có rò vị trí hoặc ví dụ từ val. Gemma-4-E4B đo tối đa 3062 token train sau khi rút gợi ý ở 1 mẫu, giữ toàn bộ đích.
- Ghi 1207 quyết định và cờ theo đoạn trong [cleanup-decisions.csv](output/stage1/train-audit-20261218/cleanup-decisions.csv). Còn 128 đoạn low trong mẫu train và 2 đoạn train tự động chưa có mức căn. Các cảnh báo này vẫn cần đọc theo ngữ cảnh. QA xưng hô có 4 cờ train, 19 cờ val. Chưa công bố bundle.

## 2026-12-18 — Đợt 4 và 5 Stage 1

- Sao lưu 20.175 đoạn SQL, seed chỉnh đoạn, cấu hình, runbook và 5 workbook. Kiểm lại đúng 128 đoạn low và 2 đoạn thiếu mức căn có trong train. Đọc EN–VI, xem các đoạn lân cận với các trường hợp có dấu hiệu thiếu ý, đổi vai hoặc lệch ranh giới.
- Sửa 36 đoạn tự động trong SQL, ghi mức mid sau đối chiếu và giữ ID. Hai đoạn 101:6–7 nay có câu độc thoại của Ayane đúng vị trí. Khôi phục các chi tiết bị thiếu hoặc bị thêm ở những đoạn còn lại, gồm 28:154, 29:247, 38:295, 50:33 và 95:153. Giữ nguyên 88 cặp đủ ý chính và đánh dấu 6 trường hợp cần thêm ngữ cảnh. Bảng từng đoạn nằm ở output/stage1/train-audit-20261218/alignment-followup.csv, bản sao và thay đổi từng trường nằm ở data/backups/stage1-export-qa-20261218.
- Đồng bộ các bản sửa vào stage1_reviewed_paragraphs.json. Bản sửa chỉ theo lại khi số đoạn và băm EN–VI gốc khớp, giữ lịch sử nhãn và tập val.
- Thêm lựa chọn export `--example-selection diverse` để luân phiên trong tối đa 24 ứng viên trước chunk cùng mức liên quan. Giữ tối đa hai ví dụ, tìm cặp có hai nhân vật trước. Áp dụng cho prompt train không nhãn. Ghi lựa chọn vào báo cáo và manifest.

- Cập nhật mục [Xuất riêng và kiểm tra](src/STAGE1_PREPARE_DATA_TRAIN/STAGE1_RUNBOOK.md#xuất-riêng-và-kiểm-tra) với hai lệnh xem trước dùng tokenizer Gemma, trần 3.072 và thư mục báo cáo riêng. Người dùng có thể chọn mã READY để tự xuất bằng resume.
- Chạy 251 kiểm thử Stage 1 thành công và cập nhật Graphify. Graphify vẫn báo thiếu tree_sitter_sql cho phần đồ thị SQL. Audit seed tại output/stage1/final-export-qa/runs/20261218T020407Z-e8178e0e xác nhận 3.002 dòng Excel khớp SQL, không thiếu tên và không mơ hồ bí danh. Báo cáo REVIEW còn 2 quy tắc trống, 6 mục chỉ có ở SQL và 16 cờ hội thoại trong nhóm có nhãn.

- Kiểm lại sau khi ghi SQL. Hai đoạn 101:6–7 có mức căn và vẫn nằm trong train. Bản xem trước có 2959 mẫu train, 17269 đoạn train riêng, 1029 đoạn val. Còn 94 đoạn low và 0 đoạn tự động thiếu mức căn trong train. QA preflight qua 1611 chunk, có 1451 prompt chạm chính sách cắt 32 dòng. Cả hai biến thể có cùng đích và val, không phát hiện chồng lấn hay ví dụ lấy từ val.
- So sánh ví dụ sau khi áp trần token. recent có 2864 vị trí ví dụ, 571 cặp riêng, bốn ví dụ phổ biến nhất chiếm 42.04%. diverse có 2863 vị trí, 637 cặp riêng và tỷ lệ 6.81%. Có 1107 mẫu train đổi ví dụ trước bước rút token. Gemma-4-E4B đo tối đa 3062 token với recent và 3013 với diverse. Đo phân bố và độ dài, chưa sinh bản dịch để chấm.
- QA xưng hô kiểm tra 1884 lượt có quy tắc, cờ train/val lần lượt là 4/19. QA hội thoại có 33/6 cờ train/val. Thử nhập lại 36 bản sửa từ file gốc trên 31 chương thành công. SHA-256 của seed và bundle đang dùng khớp bản sao. Kết quả QA lưu tại data/backups/stage1-export-qa-20261218/verification.json. Người dùng tự công bố bundle theo runbook.

## 2026-12-18 — Chốt Stage 1 với bundle đã xuất

- Sửa liên kết hướng dẫn Stage 1 ở đầu nhật ký. Kiểm tra trực tiếp drive_bundle do người dùng xuất theo phương án A, chọn ví dụ recent. Manifest v2 có 2.959 mẫu train, 76 val và 80 val_labeled. Các mã băm JSONL hợp lệ. Bốn tệp Python đi kèm trùng bản chuẩn trong src/shared và bản Kaggle đang dùng.
- Chạy 866 kiểm thử offline, gồm 35 trường hợp bỏ qua theo điều kiện môi trường. Cả 90 kiểm thử Stage 2 với bundle thật đều đạt. Các bản sao lệch do sync_shared.py check báo nằm trong checkout tạm hoặc thư mục kết quả lịch sử.
- Mốc Git gồm mã, kiểm thử và tài liệu Stage 1. Bundle, workbook, seed, bản sửa theo đoạn và bản sao SQL được lưu cục bộ theo quy ước dữ liệu của dự án.

## Stage 2 · Đề xuất tối ưu Gemma-4-E4B

Ngày 18/12/2026 · Đề xuất để duyệt sau [mốc Stage 1](https://github.com/VanChien11-02/translation_language_novel_context/commit/93fd193). Phạm vi đợt khảo sát gồm notebook, lệnh train, cách chọn mẫu, checkpoint và đánh giá. Chưa chạy huấn luyện GPU.

### 2A · Chốt đầu vào trước khi chạy GPU

Bundle người dùng vừa xuất có SHA-256 của manifest là `720738664943befeb9fba48be51e8ecf5afadc3548aa0c71ecc01ad65b0d560c`. Prompt A dùng 36 đoạn gần nhất, trần 32 dòng và ví dụ `recent`. Có 708 mẫu có nhãn và 2.251 mẫu không nhãn. Chạy trực tiếp [bộ chọn dữ liệu](src/STAGE2_FINE_TUNE_MODEL/training/data_select.py) cho kết quả trước khi lọc theo độ dài như sau.

| Cấu hình | Mẫu train | Chương | Đoạn riêng |
| --- | ---: | ---: | ---: |
| Mặc định CLI, chỉ `labeled` | 708 | 9 | 1.973 |
| Notebook cũ mục 12.1, hai kiểu và `--train-chapters 1-90` | 2.779 | 85 | 15.583 |
| Đề xuất cho bundle mới, hai kiểu và toàn bộ train trong manifest | 2.959 | 100 | 17.269 |

Ưu tiên sửa hướng dẫn và notebook Gemma. Truyền rõ `--styles labeled,unlabeled`, bỏ bộ lọc chương khi train toàn bộ. Giữ tùy chọn chọn chương cho thí nghiệm. Hiển thị số mẫu trước và sau từng bộ lọc, số đoạn riêng, các chương val, mẫu vượt trần và nguồn của từng module trước khi nạp trọng số. Đối chiếu SHA-256 JSONL, template và mã dùng chung. Lấy số kỳ vọng từ manifest mỗi lần chạy, dùng bảng trên làm mốc hồi quy cho bản này.

### 2B · Một notebook Kaggle cho luồng chính

Notebook hiện có 68 cell, chứa cả thử nghiệm Qwen, Gemma 3, Gemma 4, chấm lại và tải kết quả lên Hub. Đề xuất notebook Gemma-4-E4B riêng với một ô cấu hình, kiểm tra bundle, chạy thử, huấn luyện, đánh giá và lưu kết quả. Chọn chế độ rõ ràng để chạy toàn bộ notebook chỉ thực hiện đúng tác vụ đã chọn. Đường dẫn dữ liệu, thư mục lần chạy và đích Hugging Face lấy từ cấu hình. Chỉ tải lên Hub khi người vận hành chọn.

| Thành phần | Xử lý đề xuất | Cách xác minh |
| --- | --- | --- |
| [Notebook lịch sử](src/STAGE2_FINE_TUNE_MODEL/experiments/fine-tune-gemma3-and-qwen3.ipynb) và preset cũ | Giữ làm tài liệu đối chiếu. Rà liên kết trước khi chuyển vào thư mục thí nghiệm. | Chạy lại lệnh đánh giá adapter cũ bằng bộ val mới. |
| [CLI train](src/STAGE2_FINE_TUNE_MODEL/training/trainer.py) | Giữ CLI, tách chuẩn bị dữ liệu, train và đánh giá thành các hàm có thể kiểm thử riêng. | Cùng tham số tạo cùng tập mẫu, thứ tự, prompt, đích và cách che loss. |
| [src/shared](src/shared/) và [gói Kaggle](src/STAGE2_FINE_TUNE_MODEL/STAGE2_RUNBOOK.md) | Dùng bản chuẩn để đóng gói. Kiểm tra bốn tệp Python đi kèm bundle trước khi sao chép. Giới hạn kiểm tra đồng bộ vào các bản đang chạy. | Import được khi đứng ngoài repo. Giữ tương thích đường dẫn của Stage 3 và run_tests.py. |
| [mã ctx lịch sử](src/STAGE2_FINE_TUNE_MODEL/legacy_ctx/cli.py) | Giữ đường gọi cũ, lập bảng thay thế từng lệnh trước khi di chuyển. | Chuyển và kiểm tra [selftest SQLite](tests/selftest_sqlite.py) lẫn [selftest Stage 4](src/REVIEW_TRANSLATION/selftest_stage4.py) trước khi bỏ lệnh cũ. |

### 2C · Đo hiệu năng và thử khôi phục

1. Đo thời gian dựng text, token hóa, train, dịch val và lưu checkpoint riêng. Hiện `token_stats` và bước lọc mẫu gọi tokenizer hai lượt. Dùng chung kết quả độ dài cho hai bước. Kiểm tra danh sách mẫu, token, thứ tự và phần đích trước và sau thay đổi.
2. Đề xuất mốc QLoRA Gemma-4-E4B từ base model với rank 8, một epoch, giới hạn 3.072 token, seed 13 và greedy khi đánh giá. Chạy thử 8 bước và 2 mẫu mỗi tập val. Kiểm tra phần tính loss ở cả hai kiểu mẫu, mẫu dài nhất và ký hiệu kết thúc. Ghi token/giây, VRAM đỉnh và số mẫu bị loại.
3. Dùng lại [resume_utils.py](src/STAGE2_FINE_TUNE_MODEL/training/resume_utils.py). Thử dừng và tiếp tục cùng cấu hình, kiểm tra số bước và từ chối checkpoint của dữ liệu khác. Gắn từng lần chạy với hash manifest, phiên bản model/tokenizer, tham số và thư mục riêng. Xác minh kết quả eval-only luôn tham chiếu đúng adapter, kể cả khi có tag.

### 2D · Đánh giá trước khi chốt adapter

Lấy 76 mẫu val không nhãn làm phép đo chính. Dùng 80 mẫu có nhãn để tìm nguyên nhân sai vai. Hai tập bao phủ cùng 1.029 đoạn của chương 10, 32, 48, 58, 85. Chấm lại adapter cũ trên cùng val và cùng tham số sinh rồi dùng [paired_compare.py](src/STAGE2_FINE_TUNE_MODEL/evaluation/paired_compare.py). Đối chiếu thêm chương 106–110 đã dùng trong thí nghiệm trước và nằm ngoài train.

Theo dõi thiếu hoặc thừa đoạn, đổi vai, xưng hô, thuật ngữ, lặp, độ sát nghĩa và tốc độ. Lưu adapter, manifest gốc, cấu hình, results.json và samples.jsonl theo từng lần chạy. Thử `diverse` sau khi có mốc `recent` và giữ nguyên các điều kiện khác. Tỷ lệ lặp ví dụ chỉ đo phân bố dữ liệu. Quyết định chọn adapter dựa trên bản dịch.

## 2026-12-18 · Stage 2A — Đầu vào Gemma và checkpoint trên Hub

- Kiểm kê từng tệp đang dùng và phân loại giữ, chuyển hoặc dọn ở [STAGE2_FILE_AUDIT.md](src/STAGE2_FINE_TUNE_MODEL/experiments/STAGE2_FILE_AUDIT.md). Ghi đường gọi chéo từ Stage 1, Stage 3, Stage 4, Kaggle và `run_tests.py`. Lập bảng đối chiếu các nhóm lệnh `ctx.py`. Để việc chuyển thư mục và thay bản sao Kaggle sang 2B sau khi xác minh các đường gọi.
- Thêm `stage2_inputs.py` để kiểm tra bundle v2, hash template, mã đi kèm, kích thước tập và đoạn trùng train–val. Dùng chung một hàm chọn mẫu cho preflight và train. Báo số mẫu, style và độ phủ trước và sau lọc. `--preflight-only` chạy trước khi import thư viện GPU và hỗ trợ tokenizer cục bộ. `--require-full-bundle` kiểm tra đủ mẫu và dừng khi có mẫu vượt trần. Giữ cách gọi cũ cho các thí nghiệm chọn chương.
- Sửa ô chép mã Kaggle và mục 12.1 của notebook hiện có. Bốn chế độ `preflight`, `smoke`, `train` và `resume` dùng chung cấu hình Gemma-4-E4B, hai kiểu mẫu và cả bundle. Cập nhật README với cách dùng, vị trí Kaggle Secret và cách khôi phục.
- Thiết lập checkpoint mỗi 25 bước optimizer ở luồng train chính, giữ hai bản trên Kaggle và Hub theo thư mục lần chạy. Kiểm tra repo riêng tư trước khi ghi. Lưu metadata resume cùng checkpoint trong một lượt upload. Khôi phục đọc được metadata kiểu cũ, bỏ qua checkpoint thiếu trạng thái trainer. Chế độ toàn bộ bundle đối chiếu cả hash manifest và tên base model khi resume.
- Thêm kiểm thử để bắt bộ lọc âm thầm làm thiếu mẫu, đoạn train trùng val, repo công khai, upload gián đoạn và checkpoint cũ. Chạy preflight CPU trên bundle v2 thật bằng tokenizer Gemma-4-E4B. Kết quả đủ 2.959 mẫu thuộc 100 chương, 17.269 đoạn riêng, với 76 val và 80 val_labeled. Mẫu train dài nhất 3.062 token, không có mẫu vượt 3.072.
- Chạy preflight từ bộ code Kaggle tạm độc lập với cây mã. Chế độ toàn bộ bundle nhận đủ 2.959 mẫu và từ chối hai cấu hình chỉ chọn 2.779 hoặc 708. Mô phỏng lệnh từ cả bốn chế độ notebook. Có 95/95 kiểm thử Stage 2 đạt với bundle thật và 871 kiểm thử offline, trong đó 35 trường hợp bỏ qua theo môi trường. Cập nhật Graphify. Lưu, tải và mất kết nối Hub được kiểm tra bằng API mô phỏng. Chưa chạy GPU hoặc ghi lên Hub thật.

## Stage 2B–2C · Tách mã, chuẩn bị notebook Gemma và đo token

- Gom mã đang dùng vào [Stage 2](src/STAGE2_FINE_TUNE_MODEL/README.md) theo nhóm huấn luyện, đánh giá và tích hợp. Chuyển notebook lịch sử và kiểm kê vào `experiments/`, chuyển test về `tests/stage2/`. Cập nhật runner, đường import và cách đóng gói chương trình thử nghiệm Stage 1, đường import Stage 3 và hướng dẫn Stage 4. Lối gọi local `compare_models.py` cũ chuyển tiếp sang mã mới.
- Tách nội dung `ctx.py` thành tám module trong `legacy_ctx/` theo nhiệm vụ. Lối vào cũ gọi CLI mới và tiếp tục cung cấp hàm phân tích tham chiếu cho selftest. Kiểm tra trợ giúp, cách đọc tập val và cách phân tích vị trí đoạn. Các lệnh DB lịch sử cần bộ runtime gốc, có thể trỏ qua `CTX_LEGACY_HOME`. Checkout hiện tại thiếu `db.py` và `config.py` của luồng này nên chưa chạy lại selftest DB lịch sử.
- Thêm `stage2.py`, cấu hình Gemma mặc định và lệnh đóng gói ZIP tự chứa. ZIP lấy bốn module dùng chung trực tiếp từ `src/shared/`. Thêm notebook riêng với một ô cấu hình và bốn chế độ preflight, smoke, train, resume. [Hướng dẫn Kaggle](src/STAGE2_FINE_TUNE_MODEL/STAGE2_RUNBOOK.md)
- Tách đánh giá validation khỏi trainer. Đếm token theo lô một lượt để vừa thống kê vừa lọc. Ghi thời gian chuẩn bị prompt, đếm token, train, đánh giá và VRAM đỉnh. Bổ sung kiểm tra mặt nạ loss cho mẫu dài nhất và từng kiểu mẫu khi dữ liệu trainer giữ nguyên thứ tự. Khi đánh giá lại, đọc metadata cạnh adapter được chọn.
- Đo riêng bước đếm và lọc token trên CPU cho cùng 2.959 chuỗi đã dựng bằng Gemma-4-E4B. Hai lượt đếm cũ mất 43,96 giây, một lượt đếm theo lô mất 6,95 giây trong lần đo này. Thống kê và danh sách mẫu theo thứ tự khớp hoàn toàn.
- Lưu bản sao manifest cạnh kết quả và adapter. Đối chiếu cả hash manifest, tên base model và hash backend tokenizer khi tiếp tục lượt train toàn bộ bundle. Giữ lịch checkpoint 25 bước và hai bản trên Hub theo cấu hình Gemma.
- Mở ZIP trong thư mục độc lập và chạy preflight CPU với tokenizer thật. Đủ 2.959 mẫu, dài nhất 3.062 token, giữ ngưỡng 3.072 và từ chối bộ lọc chỉ chọn chương 1–90. Kiểm tra bốn chế độ notebook bằng mô phỏng. Có 97/97 kiểm thử Stage 2 đạt với bundle thật và 873 kiểm thử offline, trong đó 35 trường hợp bỏ qua theo môi trường. Đã cập nhật Graphify. Thời gian train, VRAM và khôi phục checkpoint thật sẽ được xác nhận trong phiên Kaggle.

### Dọn đường dẫn Stage 2 cũ

- Xóa `src/FINE_TUNE_MODEL` theo yêu cầu sau khi đối chiếu bốn module còn lại với `src/shared/` bằng SHA-256. Stage 1 lấy các module đi kèm bundle từ bản dùng chung. Các thử nghiệm và notebook lịch sử nằm trong thư mục Stage 2 mới.
- Cập nhật lệnh train tiếp của Stage 4 và hai self-test lịch sử sang điểm vào trong `src/STAGE2_FINE_TUNE_MODEL/`. Khi chạy CLI lịch sử, đặt `CTX_LEGACY_HOME` tới runtime đã dùng trước đây. Giữ tài liệu kiểm kê cũ trong thư mục thí nghiệm để tra lịch sử.
- Đóng gói lại `output/stage2/gemma4-kaggle.zip` từ cây mã hiện tại và đối chiếu từng tệp trong ZIP với nguồn.

### Nhận diện đầu vào Kaggle trong notebook

- Sửa ô khởi tạo đang gọi biến `CODE_ZIP` sau khi ô cấu hình đã đổi tên thành `CODE_INPUT`. Notebook tự nhận dataset Kaggle đã giải nén hoặc ZIP còn nguyên, tự tìm bundle train và val, đồng thời in hai đường dẫn đang dùng. Khi có nhiều phiên bản, có thể chọn đường dẫn trong ô cấu hình. Giữ tên notebook theo bản người dùng đã đổi và cập nhật liên kết.
- Kiểm thử tự tìm thư mục đã giải nén, đọc ZIP và chọn đường dẫn khi nhiều dataset cùng xuất hiện. Chạy preflight từ mã giải nén theo cấu trúc Kaggle với bundle thật, chọn đủ 2.959 mẫu train, 76 val và 80 val có nhãn.

### Sửa lỗi tạo LoRA khi chạy smoke trên Kaggle

- Sửa `train_model()` để gọi `get_peft_model()` trên loader mà CLI đã chọn và truyền vào. Áp dụng cho cả nhánh Gemma lẫn nhánh model ngôn ngữ, giữ nguyên tham số LoRA.
- Thêm kiểm thử mô phỏng cả hai nhánh từ lúc nạp model đến lúc lưu adapter. Bộ kiểm thử Stage 2 đạt 101/101 khi chạy cùng bundle thật. Phiên smoke trên GPU Kaggle cần chạy lại để xác nhận.
- Đóng gói lại `output/stage2/gemma4-kaggle.zip` và đối chiếu 23 tệp với mã nguồn. Dùng bản ZIP mới cho dataset mã Stage 2 trên Kaggle.

## Stage 2D · Đánh giá Gemma-4-E4B và chuẩn bị đối chiếu adapter

### Kết quả thực tế của `stage2_full_recent_v1`

- Đọc ba tệp gốc trong [result_train](output/stage2/result_train/). Manifest và SHA-256 của train, val, val_labeled khớp với bundle trên máy. Đối chiếu từng nguồn và đích, chấm lại đủ 156 chunk. Hai tập bao phủ cùng 1.029 đoạn của năm chương. Mọi nhãn đoạn xuất hiện đủ, đúng thứ tự. Không thấy vòng lặp đạt ngưỡng 6 hoặc chunk có thêm chữ Hán, Nhật, Hàn.
- Train dùng `recent`, một epoch, 2.959 mẫu, 370 bước optimizer, loss 0,6002. Mẫu dài nhất 3.062/3.072 token, giữ đủ dữ liệu. Train hết 4 giờ 15 phút 19 giây, đỉnh bộ nhớ train được ghi là 5,77 GiB. Đánh giá batch 1 hết 5 giờ 28 phút 11 giây, khoảng 3,1 token/giây. Hai bước cộng lại 9 giờ 43 phút 30 giây.

| Tập | Chunk | Giây/chunk | Độ giống bản tham chiếu | Cảnh báo xưng hô | Còn lại sau đối chiếu tham chiếu | Nghi sai vai |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Không nhãn, phép đo chính | 76 | 129,96 | 0,7482 | 53/676 (7,84%) | 46 | 5 |
| Có nhãn, dùng chẩn đoán | 80 | 122,66 | 0,7529 | 21/676 (3,11%) | 19 | 3 |

- Bản tham chiếu có 20 đoạn bị báo. Loại các vị trí trùng cảnh báo theo cách tính của `paired_compare.py` bỏ 7 trường hợp không nhãn và 2 có nhãn. Còn 35 đoạn chỉ bị báo khi thiếu nhãn, 8 chỉ bị báo khi có nhãn và 11 ở cả hai. Biên chunk cũng thay đổi giữa hai tập. Đây là tín hiệu để kiểm tra người nói và người nghe. Chưa thể quy toàn bộ mức chênh cho nhãn hay cho prompt gợi ý tự động.
- Chương 48 và 58 chiếm 36/46 cảnh báo ròng ở bản không nhãn. Ưu tiên đọc 48-22 đến 48-24, 48-71, 48-225 và 58-240. Cả hai bản đảo vai Sensei và Wakamo ở 85-8. 58-144 và 58-146 cần xem cách Aris tự gọi tên. Kiểm tra bằng [trang đối chiếu 2D](output/stage2/stage2d-review.html), mở mặc định 11 đoạn ưu tiên và có thể lọc toàn bộ 1.029 đoạn.
- Ở tập không nhãn, 167/169 lượt có cụm nguồn trong đoạn và cụm đích trong bản tham chiếu cũng xuất hiện đúng cụm đích khi so chữ thường. Đọc lại 10-179 và 48-232. Có 14 đoạn lệch tập từ chỉ số và một chunk bị báo kéo dài ký tự. Ví dụ 32-88 dùng “1 đấu 1” đúng ý nguồn “1:1”. Cảnh báo cần đọc theo nghĩa và ngữ cảnh.

### Thay đổi và kiểm tra

- Chuyển `batch_size` đánh giá sang 4 trong cấu hình, CLI trainer dùng chung với Stage 4 và notebook. Thêm kiểm tra giá trị dương. Batch train vẫn là 1, tích lũy gradient 8. Cập nhật [runbook 2D](src/STAGE2_FINE_TUNE_MODEL/STAGE2_RUNBOOK.md) và [hướng dẫn đánh giá Stage 4](src/REVIEW_TRANSLATION/STAGE4_REVIEW_RETRAIN.md).
- Thêm chế độ `compare` đọc hai adapter từ cùng revision của Hub, chạy `--eval-only` trên từng adapter và tạo một ZIP nhỏ chứa dữ liệu đánh giá, phiên bản Hub và báo cáo theo cặp. Lưu manifest khi đánh giá riêng, thêm chi tiết nghi sai vai và cảnh báo tham chiếu trong mẫu. Ghi kết quả val trước khi dịch chương mới. Kiểm tra cùng cấu hình sinh, batch, mã băm và tập chunk trước khi kết luận.
- Đóng gói lại ZIP mã và tạo `output/stage2/gemma4-kaggle-2d.zip` bằng tùy chọn `--dialogue-archive`. Chỉ lấy dữ liệu phương án A từ thử nghiệm Stage 1 cho chương 106–110, 54 chunk và 686 đoạn. Kiểm tra trùng với train và val. Lưu riêng bản dịch chương mới, cờ cấu trúc, thời gian và mã băm đầu vào.
- Kiểm thử Stage 2 với bundle thật đạt 105/105. Stage 4 đạt 26, bỏ qua 1 theo môi trường. Kiểm tra gói độc lập từ preflight tới ZIP kết quả bằng bundle thật và mô phỏng Hub, GPU. Cập nhật Graphify.

### Điều kiện chốt

Kết quả cũ của `ch1-90-full-v1` có SHA-256 hai tập val khác lượt mới và có thêm chương 33. Giữ `stage2_full_recent_v1` làm ứng viên. Chờ chạy so sánh GPU cùng batch 4 và đọc chương 106–110 trước khi thay adapter. Đo thời gian thực tế và kiểm tra VRAM trong chính lượt này. Thử `diverse` sau khi có mốc đối chiếu công bằng.

## Stage 2E · Chốt ứng viên và đóng gói kết quả

### Quyết định sau đối chiếu 2D

- Dùng `gemma-4-e4b/stage2_full_recent_v1` cho đợt dịch thử có người duyệt khi bắt đầu Stage 3. Giữ `gemma-4-e4b/ch1-90-full-v1` để đối chiếu và dự phòng. Chưa kích hoạt model trong SQL hoặc đổi cấu hình dịch Stage 3.
- Đối chiếu `output/stage2/stage2d-zlymsmps.zip` với cùng batch đánh giá 4. Mỗi adapter giữ đúng cấu trúc 130/130 chunk, gồm 76 chunk val và 54 chunk chương 106–110. Độ giống bản tham chiếu tăng từ 0,7407 lên 0,7481, số đoạn lệch số giảm từ 21 xuống 14. Trên chương mới, số lần khớp thuật ngữ tăng từ 96 lên 110 trên 120, trong đó 11 lần tăng đến từ một thuật ngữ. Xem [chi tiết benchmark](docs/STAGE2_FINETUNE.md).
- Cảnh báo xưng hô ròng tăng từ 36 lên 47, nghi sai vai tăng từ 3 lên 5. Khoảng tin cậy 95% cho chênh lệch xưng hô ròng mỗi chunk chứa 0. Cần người duyệt hội thoại trong đợt thử. Chưa cần chạy thêm một lượt train hay benchmark toàn bộ trước khi bàn Stage 3.

### Thay đổi

- Thêm [danh mục adapter](src/STAGE2_FINE_TUNE_MODEL/adapter_registry.json) vào gói Kaggle. Lưu đường dẫn hai adapter, revision Hub, cấu hình và SHA-256 dữ liệu từng lượt train, thông tin manifest của ứng viên và tập đánh giá chung. Bản cũ chỉ có mã băm dữ liệu từ kết quả train, thiếu manifest gốc.
- Notebook lấy cặp mặc định và revision đã kiểm chứng từ danh mục. Khi tự chọn cặp khác, trình so sánh lấy cùng một revision cho cả hai. Giữ riêng batch train 1 và batch đánh giá 4.
- Dùng chung `evaluation/result_archive.py` cho so sánh và xuất kết quả. Bổ sung `stage2.py export-results` cho lượt cũ, `--review-zip` cho trainer và ZIP riêng cho smoke, train, resume trước khi tải kết quả cuối lên Hub. Kiểm tra mã băm và số mẫu, tránh ghi đè. Chỉ lấy manifest, báo cáo, mẫu val và bản dịch chương mới nếu có. ZIP so sánh thêm `paired.md` và `adapters.json`.
- Sửa import khi chạy riêng `integration/register_model_version.py`, ghi thêm batch đánh giá và cách sắp xếp. Kiểm tra bằng dry-run với template v2 và kết quả train 2.959 mẫu. Không ghi SQL.
- Sao lưu 11 tài liệu vào `output/stage2/docs-before-2e.zip`. Cập nhật 9 tệp trong `docs/` gồm hai hướng dẫn chuẩn bị dữ liệu, hai báo cáo A/B, [sơ đồ Stage 1–2](docs/STAGE1_STAGE2_UPDATES.md), hai hướng dẫn Stage 2 và hai ghi chú lịch sử Kaggle. Giữ số liệu thử nghiệm cũ, phân biệt quy trình hiện hành. Sửa mốc chương val trong runbook Stage 1, cập nhật README và runbook Stage 2. Kiểm tra liên kết và khối lệnh Markdown.

### Kiểm thử

- Bổ sung kiểm thử xuất ZIP, chọn adapter và chạy notebook. Bộ offline đạt 848/884, bỏ qua 36 theo môi trường. Bộ Stage 2 với bundle thật đạt 108/108.
- Đóng gói lại `gemma4-kaggle.zip` (26 tệp) và `gemma4-kaggle-2d.zip` (27 tệp), đối chiếu từng tệp và mã băm đầu vào chương mới. Xuất `output/stage2/stage2_full_recent_v1-review.zip` từ lượt train cũ, 3 tệp khớp bản gốc, khoảng 211 KiB.
- Chạy preflight với bundle thật, mô phỏng Hub và dùng lại đầu ra GPU đã lưu cho notebook compare. Cả 10 tệp ZIP khớp từng byte với kết quả 2D. Không chạy lại GPU hoặc tải dữ liệu lên Hub. Đã cập nhật Graphify.
