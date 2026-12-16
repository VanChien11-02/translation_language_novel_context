# Kiểm thử từ thư mục gốc

Dùng Python của `.venv` theo [hướng dẫn thiết lập](../README.md). [run_tests.py](../run_tests.py) chạy từng nhóm bằng `unittest` trong tiến trình riêng. Không cần cài pytest hoặc đặt `PYTHONPATH` bằng tay.

| Lệnh | Phạm vi |
| --- | --- |
| `python run_tests.py` | Cả 6 nhóm offline bên dưới. Các biến kết nối SQL test và `BUNDLE` bị vô hiệu hóa cho lần chạy này. |
| `python run_tests.py core` | Tiện ích trong `src/database`. Ba test cũ trong `test_core.py` bỏ qua nếu thiếu `translate.py`. |
| `python run_tests.py shared` | Prompt, QA và đồng bộ mã. Đặt `PT_V1` trong phiên shell để đối chiếu template v1 nếu có. |
| `python run_tests.py stage1` | Chuẩn bị, nhập và xuất. Runner chạy `tests/stage1/`, thêm thư mục Stage 1 và `steps/` vào đường dẫn import. Test dùng dữ liệu tạm, SQL giả lập và tokenizer giả lập. `python run_tests.py bundle` kiểm tra riêng bundle trên đĩa. |
| `python run_tests.py stage2` | Kiểm thử công cụ Kaggle. Các ca cần dữ liệu val riêng báo bỏ qua. |
| `python run_tests.py stage3` | Xuất, dịch giả lập, kiểm tra run, merge, import, so sánh và sheet. |
| `python run_tests.py stage4` | Mở, đọc, lưu và đồng bộ Excel bằng dữ liệu thử. |

`OK (skipped=N)` nghĩa là còn ca hoặc lớp test chưa chạy. Mã thoát 0 khi các nhóm được chọn thành công, 1 nếu có nhóm lỗi, 2 nếu sai lệnh hoặc thiếu cấu hình bắt buộc. Khi cần xem tên và lý do bỏ qua, dùng `python -m unittest discover -v -s src/shared` cho nhóm shared.

## Test với dữ liệu val

```powershell
python run_tests.py bundle
```

Chạy lại Stage 2 với `data/export/drive_bundle`. Để dùng gói khác, đặt `$env:BUNDLE` thành đường dẫn tới gói v2 trước khi chạy. Cần `manifest.json`, `val.jsonl`, `val_labeled.jsonl` và các module đi cùng gói. Chỉ dùng bundle tin cậy vì bộ test nạp mã Python từ đây.

## Tích hợp SQL Server

Chỉ dùng DB thử nghiệm đã cài schema. Hai nhóm có thể ghi dữ liệu. Cấu hình biến kết nối ODBC trong phiên PowerShell tương ứng, không đưa thông tin đăng nhập vào Git.

| Lệnh | Biến môi trường | Điều kiện |
| --- | --- | --- |
| `python run_tests.py sql3` | `S3_TEST_DB_CONN` | Tên DB kết thúc bằng `_test`, đúng chữ thường. |
| `python run_tests.py sql4` | `STAGE4_TEST_CONN` | Tên DB chính xác `ContextTranslate_Stage4_Test`. Test chạy và commit migration Stage 4. |

Các script `selftest_sqlite.py` và `src/REVIEW_TRANSLATION/selftest_stage4.py` thuộc luồng `ctx.py` cũ. Giữ chúng để chuyển đổi sau. Lệnh offline chỉ khám phá `test_*.py`.
