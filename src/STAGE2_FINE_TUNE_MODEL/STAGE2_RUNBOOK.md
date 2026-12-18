# Chạy Stage 2 trên Kaggle

## Chuẩn bị

Chuẩn bị nguyên thư mục `drive_bundle` đã xuất từ [Stage 1](../STAGE1_PREPARE_DATA_TRAIN/STAGE1_RUNBOOK.md). Đóng gói mã Stage 2 từ gốc repo. Chọn tên ZIP mới mỗi khi cần đóng gói lại.

```powershell
python src/STAGE2_FINE_TUNE_MODEL/stage2.py pack --out output/stage2/gemma4-kaggle.zip
python src/STAGE2_FINE_TUNE_MODEL/stage2.py --data-dir data/export/drive_bundle --preflight-only
```

Gắn gói ZIP và bundle làm đầu vào cho [notebook Gemma](notebooks/train_gemma4_e4b.ipynb). Sửa `CODE_INPUT` thành đường dẫn ZIP hoặc thư mục Kaggle đã giải nén, và `BUNDLE` thành thư mục có `manifest.json`. Đặt repo model riêng tư tại `HF_REPO` và tạo Kaggle Secret `HF_TOKEN_WRITE` có quyền ghi.

## Kiểm tra, train và tiếp tục

| MODE | Công việc |
| --- | --- |
| `preflight` | Kiểm tra mã băm và đếm mẫu. Có thể đặt `TOKENIZER_DIR` để đo token trên CPU. |
| `smoke` | Train 8 bước tối ưu và dịch 2 mẫu mỗi tập validation. Xem mặt nạ loss, mẫu dài nhất và nhãn đoạn đầu ra. |
| `train` | Train từ Gemma-4-E4B gốc bằng QLoRA 4-bit, một epoch, rank 8, seed 13 và tối đa 3.072 token. Mốc bundle hiện tại có đủ 2.959 mẫu thuộc cả hai kiểu. Chọn `RUN_TAG` mới cho lần train mới. |
| `resume` | Dùng đúng bundle, cấu hình, `RUN_TAG` và repo của lần train cũ. Code tải checkpoint Hugging Face mới nhất đã lưu thành công và kiểm tra danh tính dữ liệu. |

Các chế độ có GPU cần môi trường Kaggle phù hợp và Internet. Mỗi lần lưu định kỳ 25 bước optimizer, chương trình tải checkpoint cùng dữ liệu optimizer và metadata resume lên Hub. Giữ hai thư mục checkpoint gần nhất ở mỗi nơi. Xem dòng `[hub]` để biết checkpoint tải thành công gần nhất. Nếu phiên ngắt giữa hai lần lưu, phần chạy sau checkpoint đó sẽ được tính lại. Adapter cuối và bản sao manifest của bundle được đẩy trước khi chạy đánh giá.

`results.json` ghi thời gian dựng prompt, đếm token, train và đánh giá, cùng VRAM đỉnh và số bước. Bước thống kê và lọc độ dài chia sẻ cùng một lượt đếm token theo lô. SFTTrainer vẫn chuẩn bị input và mặt nạ loss của nó. Ưu tiên đọc `samples.jsonl` của val không nhãn để so bản dịch, dùng val có nhãn để tìm nguồn lỗi xưng hô.

## Kiểm tra trên máy

```powershell
python run_tests.py stage2
python run_tests.py bundle
```

Khi đưa adapter sang Stage 3, giữ mã băm bundle, cấu hình, checkpoint và kết quả đi cùng đúng lần train. Xem [hướng dẫn Stage 3](../STAGE3_TRANSLATE/STAGE3_HUONG_DAN.md).
