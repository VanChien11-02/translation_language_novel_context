# Stage 2 · Gemma-4-E4B

Model chính sau khi đánh giá trên tập val và chương mới là `gemma-4-e4b`. Nếu đã có adapter phù hợp, chuyển tới [dịch chương](../STAGE3_TRANSLATE/STAGE3_HUONG_DAN.md).

## Huấn luyện trên Kaggle

1. Xuất `drive_bundle` từ [Stage 1](../STAGE1_PREPARE_DATA_TRAIN/STAGE1_RUNBOOK.md). Giữ nguyên manifest và các file đi kèm. Chạy `python src/shared/sync_shared.py check` từ gốc repo trước khi đóng gói code.
2. Mở [notebook huấn luyện](fine-tune-gemma3-and-qwen3.ipynb). Tên notebook giữ theo lịch sử. Chuẩn bị môi trường GPU, thư mục `trial` từ [set_up_kaggle](set_up_kaggle/) và biến `DATA` trỏ đến bundle. Tìm mục **12.1** có lệnh `--model gemma-4-e4b`. Các cell nạp trực tiếp Qwen hoặc Gemma 3 là thử nghiệm riêng.
3. Chạy thử 8 bước bằng cell sau, kiểm tra mặt nạ loss và nhãn đoạn trên val trước khi dùng cell huấn luyện đầy đủ kế tiếp.

```python
!python /kaggle/working/trial/compare_models.py --model gemma-4-e4b --data-dir "{DATA}" --out-dir /kaggle/working/smoke --styles labeled,unlabeled --train-chapters 1-90 --max-steps 8 --eval-n 2 --rank 8 --max-seq 3072 --greedy
```

4. Lưu adapter, `results.json` và manifest bundle của chính lần huấn luyện đó. Khi nhập bản dịch vào SQL, tra ID tương ứng trong `dbo.ModelVersions`. Xem [công cụ đăng ký](set_up_kaggle/register_model_version.py) nếu cần tạo bản ghi.

## So sánh và tái lập

- [model_adapter.py](set_up_kaggle/model_adapter.py) quản lý preset. [compare_models.py](set_up_kaggle/compare_models.py) yêu cầu chọn rõ model. Giữ nguyên các preset cũ để so kết quả khi cần.
- Khi đối chiếu điểm val, kiểm tra hash của `val.jsonl` và `val_labeled.jsonl`. Xem [paired_compare.py](set_up_kaggle/paired_compare.py) và [rescore_runs.py](set_up_kaggle/rescore_runs.py). Không chấm lại trực tiếp lên bản lưu duy nhất.
- Dùng `python run_tests.py bundle` từ gốc repo để kiểm thử với dữ liệu local. Đây là test mã xử lý, chưa đánh giá chất lượng model trên GPU.
- [ctx.py](ctx.py) còn được gọi bởi các script tự kiểm tra cũ. Luồng dịch hiện tại dùng [Stage 3](../STAGE3_TRANSLATE/README.md).
