# STAGE3_TRANSLATE (đợt 1)

Package dịch chương mới, dựng trên code Stage 1/2 hiện tại (Qwen3 và Gemma 3 dùng chung). Đặt cạnh `src/shared` và `src/PREPARE_DATA_TRAIN`:
`src/STAGE3_TRANSLATE/`. Thư mục `src/TRANSLATION_CHAPTER` chỉ còn để tham khảo.

## Đợt 1 gồm gì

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
| `tests_s3/test_s3_*.py` + `tests_s3/_paths.py` | bộ test chạy bằng `python -m unittest discover -s tests_s3`, không cần GPU hoặc SQL Server |

## Cách dùng

```
# 1. máy local (cần SQL Server): xuất gói chờ dịch
python s3_export_pending.py --chapter 101 --bundle-manifest <drive_bundle>/manifest.json --out out   # hoặc 92-100, 91,93,95-97
# 0. chương MỚI chỉ có tiếng Anh: nhập vào DB (chạy thử, rồi thêm --apply)
python s3_ingest.py --en chap101_en.txt --as-chapter 101 --csv out/ingest_101_dropped.csv
# 1b. báo cáo độ phủ (chỉ cảnh báo): cần thêm nhân vật / rule / thuật ngữ nào?
python s3_report.py --chapter 92-100 --out out/report
# 2b. sau khi dịch: nhập vào DB và ghép file đọc
python s3_import.py --pending out --translated runs/new          # chạy thử; thêm --apply để lưu
python s3_merge.py --translated runs/new --pending out --out out/doc
# 1c. sau khi dịch xong các chương đã có bản dịch người (vd 91-100): so với bản người, có thể so nhiều lần chạy
python s3_compare.py --chapter 91-100 --runs baseline=<thư mục kết quả cũ> --runs voi_rule=<thư mục kết quả mới> --out out/compare
# 2. Colab / Kaggle (GPU): dịch; chạy lại cùng lệnh nếu bị ngắt
python s3_translate.py --pending pending_chunks_ch101.jsonl --out translated_chunks_ch101.jsonl \
    --adapter-dir <adapter> --model gemma-4-e4b|gemma-3-4b|qwen3-4b --bundle-manifest <drive_bundle>/manifest.json \
    --adapter-results <adapter>/results.json --train-jsonl <drive_bundle>/train.jsonl --sync-dir <thư mục Drive>
```

## Quyết định thiết kế

- Không dùng `<prev>` (bản đầu); `<examples>` vẫn dùng, lấy từ các đoạn đã duyệt ở chương trước (`--no-examples` để tắt).
- Prompt dựng bằng đúng `render_full(labeled=False, scope='chapter')` và `pronoun_config` của manifest bundle, nên giống lúc train.
- Từ chối chạy (`CompatError`) nếu `prompt_template.py` / `para_mode.py` khác bản trong bundle, hoặc adapter train bằng template khác.
- `status` của chunk: `ok` (không cờ cứng), `needs_review` (cấu trúc đúng, còn cờ cứng nội dung), `failed` (cấu trúc hỏng). Chạy tiếp mặc định chỉ dịch lại `failed`.
- Một chunk có thể có nhiều dòng trong một file kết quả. **Dòng cuối trong run đã chọn quyết định**.

## Quy ước lưu trong DB (cần bạn xác nhận)

- `TranslationChunks.SourceEN` = các đoạn gốc nối bằng `\n`, `SourceHash` = băm của chuỗi đó (khớp lúc xuất).
- `TranslationChunks.TargetVI` = mỗi dòng `[P<số đoạn THẬT>] bản dịch` (khác nhãn P1..Pn trong prompt).
- `QaFlags` ≤ 200 ký tự, thêm `needs_review`; `ModelName` = `<model>:<adapter>`; `ParaEnd` của snapshot là cận trên MỞ.
- `ChapterStatus` chỉ nâng lên `translating` / `translated`, không bao giờ hạ.
- Import mặc định lập kế hoạch và chỉ ghi khi có `--apply`. Kiểm tra schema trước khi ghi.

## Định danh lần chạy và xác thực kết quả (Đợt A của STAGE3_COMPLETION_PLAN)

- `chunk_id` chỉ dựa vào nguồn, KHÔNG đổi khi bạn sửa rule / glossary / adapter. Vì vậy mỗi THƯ MỤC KẾT QUẢ có `run_manifest.json`; chạy lại vào thư mục
  đó với adapter / cấu hình / template khác bị DỪNG (liệt kê điểm khác): hãy dịch ra thư mục mới.
- Mỗi dòng kết quả mang `run_id`, `run_fingerprint`, `source_sha`, `context_hash` và thời điểm ghi `written_at`. Khi cần chọn giữa nhiều run, dùng `--run <id>` và thêm `--run-fingerprint <fp>` nếu ID trùng.
- Strict yêu cầu manifest pending và metadata tương thích của adapter. Hash trọng số khai báo trong `results.json` là tùy chọn. Dùng `--compat-override REASON` để dịch thử khi thiếu metadata tương thích. Kết quả thử dùng cho compare và merge `--preview`, ghi file `.preview` có lý do. Merge chính thức và import chỉ nhận run strict.
- Merge chính thức cần cả `--run <id>` và `--run-fingerprint <fp>` khi thư mục kết quả thiếu manifest.
- Merge và import kiểm tra lại bằng cấu hình QA trong manifest. Nếu run thiếu cấu hình QA, lệnh dùng mặc định và in `qa_config_source: default`.
- Import luôn đối chiếu `ModelVersionId`, template và base model với DB. Khi thiếu manifest, truyền `--run <id> --run-fingerprint <fp> --model-version-id <id>`. Với manifest, cần truyền model ID nếu kết quả chưa khai báo. Job ghi nguồn định danh khi áp dụng. Hash adapter được so khi có giá trị cùng loại ở cả hai phía.
- Merge chính thức và import dừng nếu các file của cùng run có bản ghi cuối khác nhau cho cùng chunk. Khi đó chỉ truyền một nguồn kết quả. `--sync-dir` chép manifest trước JSONL.
- Job phân biệt các gói pending theo digest. `--replace` giữ nguyên `ChunkId` và kiểm tra bố cục, trạng thái duyệt, correction và example trước khi cập nhật.

## Chưa làm / chưa kiểm chứng

- Chưa chạy trên GPU: `load_model`, `make_generate`, `LoopStop` bám theo `compare_models.py` nhưng cần chạy thử trên Colab.
- Mọi ngưỡng trong `CheckConfig` và `tail_repeats` là đề xuất, cần hiệu chỉnh trên val.
- `model_adapter.py` và `quality_checks.py` phải nằm trong `src/shared` hoặc `src/FINE_TUNE_MODEL/set_up_kaggle` (hoặc cùng thư mục với package).
- Các test tích hợp `s3_import` chạy trên SQL Server với DB riêng `ContextTranslate_s3_test`. Khi vận hành, chạy dry-run và xác nhận backup trước lần `--apply` đầu tiên trên DB thật. `s3_merge` đã thử trên file chương 91 thật.
- Đợt A (định danh lần chạy, validator dùng chung) mới test bằng dữ liệu giả; chưa chạy trên Colab.
- Chưa có Stage 4 (bảng sửa lỗi theo tham chiếu `[N-đoạn]`, nhập sửa vào `TranslationCorrections`) và huấn luyện lại.
