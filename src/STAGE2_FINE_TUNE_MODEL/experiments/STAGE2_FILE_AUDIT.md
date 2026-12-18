# Kiểm kê Stage 2A trước khi sắp xếp lại

Phạm vi gồm thư mục `src/FINE_TUNE_MODEL`, mã dùng chung được đóng gói cho Kaggle và các đường gọi từ Stage 1, Stage 3, Stage 4. Bảng dưới đây là kế hoạch cho 2B. Tên tệp trong cột đầu tính từ thư mục này.

| Tệp | Quyết định đề xuất | Điều kiện trước khi chuyển |
| --- | --- | --- |
| `README.md` | Giữ hướng dẫn hiện hành, nối đến notebook Gemma mới khi 2B sẵn sàng. | Kiểm tra liên kết từ README gốc, Stage 1 và Stage 3. |
| `fine-tune-gemma3-and-qwen3.ipynb` | Giữ lịch sử, chuyển vào `experiments/` ở 2B. Mục 12.1 vẫn là luồng Gemma hiện hành trong 2A. | Mở được notebook lịch sử và tái chạy lệnh đối chiếu adapter theo hướng dẫn. |
| `ctx.py` | Giữ tại đường dẫn hiện tại. Đưa từng lệnh cũ vào danh mục chuyển đổi bên dưới. | Chuyển caller và xác minh selftest SQLite, selftest Stage 4. |
| `set_up_kaggle/compare_models.py` | Giữ CLI làm điểm vào tương thích, tách mã train và eval theo từng đợt. | Cùng cấu hình chọn cùng mẫu, prompt, đích và mặt nạ loss. Stage 4 vẫn gọi được các tùy chọn train tiếp. |
| `set_up_kaggle/stage2_inputs.py`, `data_select.py` | Giữ trong nhóm đầu vào huấn luyện. | Preflight từ ngoài repo, kiểm tra full bundle và chọn chương/replay với kết quả ổn định. |
| `set_up_kaggle/model_adapter.py` | Giữ cả Gemma-4-E4B, Gemma 3 và Qwen. Đề xuất chuyển vào nhóm model/huấn luyện. | Cập nhật import Stage 1, Stage 3 và cách đóng gói chạy Kaggle cùng lúc. |
| `set_up_kaggle/quality_checks.py` | Giữ, gom về nhóm đánh giá. | Stage 3 vẫn import được; báo cáo so sánh và chấm lại đọc được kết quả cũ. |
| `set_up_kaggle/paired_compare.py`, `rescore_runs.py`, `compare_results.py` | Giữ, chuyển sang nhóm đánh giá. | Notebook cũ và CLI vẫn chạy. Chỉ bỏ phần trùng khi báo cáo theo cặp, bảng tổng hợp và chấm lại có kết quả tương đương. |
| `set_up_kaggle/resume_utils.py`, `hub_sync.py` | Giữ, đưa về nhóm checkpoint và lưu trữ theo thiết kế 2B. | Thử resume từ checkpoint local và Hub, giữ khả năng đọc checkpoint cũ. |
| `set_up_kaggle/register_model_version.py` | Giữ ở nhóm tích hợp SQL, tách khỏi tác vụ dùng GPU. | Kiểm thử dry-run và ánh xạ adapter sang metadata của Stage 3. |
| `set_up_kaggle/para_mode.py`, `prompt_template.py`, `pronoun_qa.py`, `train_utils.py` | Duy trì các bản Kaggle trong 2A. Có thể thay bằng bản sinh lúc đóng gói ở 2B. Nguồn chuẩn nằm ở `src/shared/`. | Tái tạo đủ bốn tệp, kiểm tra hash và import từ ngoài repo. Giữ đường fallback của Stage 1 cho tới khi gói mới đã chạy. |
| `set_up_kaggle/test_data_select.py`, `test_stage2_inputs.py`, `test_model_adapter.py`, `test_resume_utils.py`, `test_hub_sync.py`, `test_quality_checks.py`, `test_paired_compare.py`, `test_rescore_runs.py`, `test_register_model_version.py` | Chuyển sang `tests/stage2/` ở 2B. | Cập nhật `run_tests.py`; chuyển cell kiểm thử Kaggle sang bài smoke hoặc mang fixture tương ứng theo gói. |
| `__pycache__/`, `*.pyc` | Có thể dọn như cache sinh lại. | Giữ notebook, adapter, checkpoint và kết quả lịch sử. |

### Đường gọi cần xử lý khi đổi tên thư mục

- Stage 1 import `model_adapter` ở `steps/step12_export.py`. Các script `compare_context.py`, `compare_dialogue.py` và `compare_pronouns.py` dùng cả đường dẫn vật lý khi đóng gói thử nghiệm. `tests/stage1/test_step12_export.py` cũng có đường dẫn cũ.
- Stage 3 thêm `src/FINE_TUNE_MODEL/set_up_kaggle` vào đường dẫn import trong `s3_common.py`. Máy GPU của Stage 3 cần cả `model_adapter.py` và `quality_checks.py`.
- Stage 4 ghi lệnh gọi `compare_models.py` khi train tiếp trong `STAGE4_REVIEW_RETRAIN.md`. Notebook Kaggle gốc còn chạy script theo tên file sau khi sao chép vào thư mục làm việc.
- `run_tests.py` chạy test Stage 2 tại `set_up_kaggle`. Các bài test dùng bundle thật nhận vị trí qua biến `BUNDLE`.

### Đối chiếu các lệnh của ctx.py

| Lệnh cũ | Nơi xem luồng hiện hành |
| --- | --- |
| `init-db`, `check-db` | Hướng dẫn cài SQL trong `sql/README.md` và lệnh kiểm tra Stage 1. SQLite vẫn là đường thử của `ctx.py`. |
| `import-annotations`, `sync-seeds`, `build-context`, `qa-rules`, `export-train`, `all` | Stage 1 `prepare`, `audit-seed`, `export`, `replay` và các bước QA trong runbook. `build-context` cũ sinh StoryEvents, cần rà bài test trước khi bỏ. |
| `ingest`, `export-pending`, `merge`, `import-translated` | Stage 3 `s3_ingest`, `s3_export_pending`, `s3_merge`, `s3_import`. |
| `import-model`, `compare-models` | Stage 2 `register_model_version.py`, `compare_models.py --eval-only` và `paired_compare.py`. |
| `review-export`, `review-import`, `train-status` | Luồng review và retrain trong `src/REVIEW_TRANSLATION/STAGE4_REVIEW_RETRAIN.md` cùng các tiện ích Excel Stage 3/4. Kiểm thử dữ liệu cũ trước khi đổi đường gọi. |
