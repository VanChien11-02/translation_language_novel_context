# Stage 3 · Dịch chương bằng Gemma-4-E4B

Bắt đầu ở [hướng dẫn thao tác](STAGE3_HUONG_DAN.md). Từ gốc repo chạy `python run_tests.py stage3` để kiểm tra offline. Khi đã nhập bản dịch vào SQL, chuyển sang [duyệt bằng Excel](../REVIEW_TRANSLATION/STAGE4_EXCEL_QUICKSTART.md).

## Chọn lệnh theo công việc

| Thứ tự | Chạy ở đâu | Dùng file nào |
| --- | --- | --- |
| 1. Nhập và kiểm tra | Local + SQL | `s3_ingest.py` cho chương EN, `s3_report.py` kiểm tra độ phủ, `s3_suggest_rules.py` gợi ý nếu cần |
| 2. Đóng gói | Local + SQL | `s3_export_pending.py` xuất pending và manifest. `s3_rag.py` hỗ trợ chính sách lấy ngữ cảnh. |
| 3. Dịch | GPU | `s3_translate.py --model gemma-4-e4b`. Dùng một thư mục riêng cho mỗi run. |
| 4. Sử dụng kết quả | Local | `s3_merge.py` ghép bản đọc offline. `s3_import.py` lưu nháp vào SQL. `s3_compare.py` đối chiếu bản người trong SQL. |
| 5. Chuẩn bị duyệt | Local | `s3_review_sheet.py` tạo bảng, [s3_review_sync.py](../REVIEW_TRANSLATION/s3_review_sync.py) đồng bộ với Stage 4. |

Các công cụ tùy nhu cầu gồm `s3_attach_gold.py` để gắn bản người, `s3_attest_adapter.py` để xác thực adapter và `s3_sync.py` để chuyển file. Dùng `--help` trước khi chạy. Notebook `rag_ch102_chunk8.ipynb` dành cho thí nghiệm.

## Danh mục kỹ thuật

| File | Việc |
|---|---|
| `s3_common.py` | đường dẫn, băm, `JsonlWriter` (ghi nối tiếp + fsync, tự cắt dòng cuối bị dở), `verify_compat` (template / para_mode / adapter) |
| `s3_export_pending.py` | DB (chỉ đọc) -> `pending_chunks_chN.jsonl` + `manifest_pending_chN.json`; chunk, prompt, ngữ cảnh gọi thẳng code Stage 1 |
| `s3_ingest.py` | nhập chương MỚI (chỉ tiếng Anh) vào DB, làm sạch nguồn (chữ thừa đầu đoạn, khối ghi chú cuối chương), chạy thử mặc định |
| `s3_import.py` | nhập kết quả dịch vào `TranslationChunks` + `TranslationJobs` (+ snapshot ngữ cảnh), qua các cổng kiểm tra, chạy thử mặc định |
| `s3_merge.py` | ghép kết quả thành file đọc `chuong_N_vi.txt`, bản có tham chiếu `[N-đoạn]`, và csv cờ theo chunk (không cần DB) |
| `s3_run.py` | định danh một lần chạy: `run_manifest.json`, `run_fingerprint` (băm adapter, template, cấu hình); chặn trộn kết quả của các run khác nhau |
| `s3_validate.py` | validator DÙNG CHUNG cho resume, import, merge: kết quả có đúng là của CHÍNH bản ghi pending này không (nguồn, ngữ cảnh, lần chạy, thứ tự nhãn) |
| `s3_db.py` | kiểm tra schema bằng INFORMATION_SCHEMA và transaction chạy thử / lưu thật |
| `s3_suggest_rules.py` | đề xuất `pronoun_rules.csv` từ bản gốc EN bằng Gemini (state, confidence, evidence; `confirmed` luôn để trống) |
| `s3_report.py` | báo cáo độ phủ TRƯỚC khi dịch: tên / thuật ngữ mới, nhân vật thiếu rule, cặp thiếu rule, glossary xuất hiện, nguồn bẩn (chữ thừa, ghi chú cuối chương) |
| `s3_compare.py` | so kết quả dịch với bản dịch người trong DB (chrF, tên riêng, xưng hô, thuật ngữ); so nhiều lần chạy cạnh nhau |
| `s3_checks.py` | kiểm tra một chunk sau khi dịch: cờ cấu trúc, cờ cứng nội dung, cờ mềm |
| `s3_engine.py` | chuỗi thử lại, chia đôi chunk, dịch cả file, chạy tiếp sau khi bị ngắt |
| `s3_model.py`, `s3_translate.py` | phần GPU: nạp adapter, `generate`, trần sinh theo độ dài nguồn, dừng sớm khi lặp |
| `tests_s3/test_s3_*.py` + `tests_s3/_paths.py` | bộ test chạy bằng `python run_tests.py stage3`, không cần GPU hoặc SQL Server |

## Quyết định thiết kế

- Không dùng `<prev>` (bản đầu); `<examples>` vẫn dùng, lấy từ các đoạn đã duyệt ở chương trước (`--no-examples` để tắt).
- Prompt dựng bằng đúng `render_full(labeled=False, scope='chapter')` và `pronoun_config` của manifest bundle, nên giống lúc train.
- Từ chối chạy (`CompatError`) nếu `prompt_template.py` / `para_mode.py` khác bản trong bundle, hoặc adapter train bằng template khác.
- `status` của chunk: `ok` (không cờ cứng), `needs_review` (cấu trúc đúng, còn cờ cứng nội dung), `failed` (cấu trúc hỏng). Chạy tiếp mặc định chỉ dịch lại `failed`.
- Một chunk có thể có nhiều dòng trong một file kết quả. **Dòng cuối trong run đã chọn quyết định**.

## Quy ước lưu trong DB

- `TranslationChunks.SourceEN` = các đoạn gốc nối bằng `\n`, `SourceHash` = băm của chuỗi đó (khớp lúc xuất).
- `TranslationChunks.TargetVI` = mỗi dòng `[P<số đoạn THẬT>] bản dịch` (khác nhãn P1..Pn trong prompt).
- `QaFlags` ≤ 200 ký tự, thêm `needs_review`; `ModelName` = `<model>:<adapter>`; `ParaEnd` của snapshot là cận trên MỞ.
- `ChapterStatus` chỉ nâng lên `translating` / `translated`, không bao giờ hạ.
- Import mặc định lập kế hoạch và chỉ ghi khi có `--apply`. Kiểm tra schema trước khi ghi.

## Định danh lần chạy và xác thực kết quả

- `chunk_id` chỉ dựa vào nguồn, KHÔNG đổi khi bạn sửa rule / glossary / adapter. Vì vậy mỗi THƯ MỤC KẾT QUẢ có `run_manifest.json`; chạy lại vào thư mục
  đó với adapter / cấu hình / template khác bị DỪNG (liệt kê điểm khác): hãy dịch ra thư mục mới.
- Mỗi dòng kết quả mang `run_id`, `run_fingerprint`, `source_sha`, `context_hash` và thời điểm ghi `written_at`. Khi cần chọn giữa nhiều run, dùng `--run <id>` và thêm `--run-fingerprint <fp>` nếu ID trùng.
- Strict yêu cầu manifest pending và metadata tương thích của adapter. Hash trọng số khai báo trong `results.json` là tùy chọn. Dùng `--compat-override REASON` để dịch thử khi thiếu metadata tương thích. Kết quả thử dùng cho compare và merge `--preview`, ghi file `.preview` có lý do. Merge chính thức và import chỉ nhận run strict.
- Merge chính thức cần cả `--run <id>` và `--run-fingerprint <fp>` khi thư mục kết quả thiếu manifest.
- Merge và import kiểm tra lại bằng cấu hình QA trong manifest. Nếu run thiếu cấu hình QA, lệnh dùng mặc định và in `qa_config_source: default`.
- Import luôn đối chiếu `ModelVersionId`, template và base model với DB. Khi thiếu manifest, truyền `--run <id> --run-fingerprint <fp> --model-version-id <id>`. Với manifest, cần truyền model ID nếu kết quả chưa khai báo. Job ghi nguồn định danh khi áp dụng. Hash adapter được so khi có giá trị cùng loại ở cả hai phía.
- Merge chính thức và import dừng nếu các file của cùng run có bản ghi cuối khác nhau cho cùng chunk. Khi đó chỉ truyền một nguồn kết quả. `--sync-dir` chép manifest trước JSONL.
- Job phân biệt các gói pending theo digest. `--replace` giữ nguyên `ChunkId` và kiểm tra bố cục, trạng thái duyệt, correction và example trước khi cập nhật.
