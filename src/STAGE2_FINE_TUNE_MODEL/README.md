# Stage 2 · Gemma-4-E4B

Mở [notebook Gemma-4-E4B](notebooks/train-gemma4-e4b.ipynb) và làm theo [runbook](STAGE2_RUNBOOK.md) để huấn luyện từ bundle Stage 1. Cấu hình mốc nằm trong [stage2_config.json](stage2_config.json).

## Phiên bản 2E

Ứng viên dịch thử là `gemma-4-e4b/stage2_full_recent_v1`. Mốc đối chiếu và dự phòng là `gemma-4-e4b/ch1-90-full-v1`. Khi để hai lựa chọn adapter ở `None`, chế độ `compare` dùng đúng revision đã kiểm tra trong [adapter_registry.json](adapter_registry.json). Xem [phân tích benchmark](../../docs/STAGE2_FINETUNE.md) và [quy trình chuẩn bị dữ liệu](../../docs/STAGE1_PREPARE_DATA.md).

- Dùng `stage2.py pack` để tạo gói mã Kaggle. Thêm `--dialogue-archive` để dựng gói riêng có chương 106–110.
- Dùng `stage2.py export-results` để đóng gói kết quả đã tải. Notebook tự tạo ZIP sau khi đánh giá thành công.
- Dùng `python run_tests.py bundle` để kiểm tra với dữ liệu trên máy.

## Cấu trúc

| Thư mục | Vai trò |
| --- | --- |
| `training/` | Kiểm tra đầu vào, chọn mẫu, đo token, huấn luyện và xác minh checkpoint |
| `evaluation/` | Dịch validation, chấm lại và so sánh adapter |
| `integration/` | Checkpoint Hugging Face và đăng ký adapter vào SQL |
| `experiments/` | Notebook lịch sử và bản kiểm kê trước khi đổi cấu trúc |
| `legacy_ctx/` | Các nhóm lệnh của `ctx.py` được giữ cho lần chạy lịch sử |

Chạy CLI lịch sử từ gốc repo bằng `python -m src.STAGE2_FINE_TUNE_MODEL.legacy_ctx.cli --help`. Dùng `python -m src.STAGE2_FINE_TUNE_MODEL.training.trainer --help` để xem CLI huấn luyện với các tùy chọn trực tiếp, bao gồm batch đánh giá 4. Các lệnh DB của `ctx.py` cần bộ runtime lịch sử có `db.py`, `config.py` và các tệp template/schema tương ứng. Nếu còn bộ đó, đặt `CTX_LEGACY_HOME` trỏ tới thư mục của nó. Luồng hiện hành dùng CLI Stage 1, 2, 3 và 4.
