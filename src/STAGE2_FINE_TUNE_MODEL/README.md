# Stage 2 · Gemma-4-E4B

Mở [notebook Gemma-4-E4B](notebooks/train_gemma4_e4b.ipynb) và làm theo [runbook](STAGE2_RUNBOOK.md) để huấn luyện từ bundle Stage 1. Cấu hình mốc nằm trong [stage2_config.json](stage2_config.json).

| Thư mục | Vai trò |
| --- | --- |
| `training/` | Kiểm tra đầu vào, chọn mẫu, đo token, huấn luyện và xác minh checkpoint |
| `evaluation/` | Dịch validation, chấm lại và so sánh adapter |
| `integration/` | Checkpoint Hugging Face và đăng ký adapter vào SQL |
| `experiments/` | Notebook lịch sử và bản kiểm kê trước khi đổi cấu trúc |
| `legacy_ctx/` | Các nhóm lệnh của `ctx.py` được giữ cho lần chạy lịch sử |

Chạy CLI lịch sử từ gốc repo bằng `python -m src.STAGE2_FINE_TUNE_MODEL.legacy_ctx.cli --help`. Dùng `python -m src.STAGE2_FINE_TUNE_MODEL.training.trainer --help` để xem CLI huấn luyện với các mặc định của lệnh cũ. Các lệnh DB của `ctx.py` cần bộ runtime lịch sử có `db.py`, `config.py` và các tệp template/schema tương ứng. Nếu còn bộ đó, đặt `CTX_LEGACY_HOME` trỏ tới thư mục của nó. Luồng hiện hành dùng CLI Stage 1, 2, 3 và 4.
