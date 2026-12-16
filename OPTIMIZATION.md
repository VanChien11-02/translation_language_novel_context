# Kế hoạch và nhật ký tối ưu ContextTranslate

Mốc trước tối ưu là [5117dee](https://github.com/VanChien11-02/translation_language_novel_context/commit/5117deea5f2e7ac5f671f47a16fc9c9c2ad8a2a7) trên `main`. Ngày 16/12/2026 đã triển khai Stage 0. Các kết quả ở phần khảo sát mô tả mốc trước thay đổi. Xem nhật ký bên dưới để biết kết quả mới.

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

## Thứ tự triển khai

| Đợt | Phạm vi và lý do | Điều kiện hoàn thành |
| --- | --- | --- |
| 0 · Hướng dẫn và test (đã triển khai) | Sửa [README gốc](README.md) và [hướng dẫn SQL](sql/README.md). Cả 8 tên file trong mục Local Repo đều thiếu ở mốc gốc. Hướng dẫn SQL còn trỏ đến `src/PREPARE_DATA_TRAIN/ctx.py`. Phân biệt test offline, test cần dữ liệu và test SQL. | Các đường dẫn chính tồn tại. Từ thư mục gốc chạy được một lệnh kiểm tra offline, báo rõ phần cần cấu hình. Xử lý riêng lỗi khóa Excel và import cũ trước khi di chuyển file. |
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
