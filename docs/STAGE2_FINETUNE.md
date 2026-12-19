# Stage 2 · Huấn luyện và đánh giá Gemma-4-E4B

**Quyết định 2E.** Dùng `stage2_full_recent_v1` làm ứng viên dịch thử có duyệt. Giữ `ch1-90-full-v1` làm mốc đối chiếu và dự phòng. Quyết định chuyển sang dịch chính thức phụ thuộc vào chất lượng hội thoại khi đọc chương mới.

[Notebook Kaggle](../src/STAGE2_FINE_TUNE_MODEL/notebooks/train-gemma4-e4b.ipynb) · [Sổ tay chạy](../src/STAGE2_FINE_TUNE_MODEL/STAGE2_RUNBOOK.md) · [Phiên bản adapter](../src/STAGE2_FINE_TUNE_MODEL/adapter_registry.json)

## Đầu vào và quy trình

1. Công bố [bundle v2](STAGE1_PREPARE_DATA.md) đã duyệt. Giữ nguyên `manifest.json`, train, hai tập val và bốn module Python của bundle. Chạy `python run_tests.py bundle` từ gốc dự án.
2. Tạo gói mã bằng `stage2.py pack`. Gắn dataset mã và dataset `novel-bundle` vào Kaggle. Nếu Kaggle giải nén ZIP, thư mục chứa cả `shared/` và `STAGE2_FINE_TUNE_MODEL/` là gốc mã.
3. Dùng `preflight` để kiểm tra phiên bản template, các module dùng chung, mã băm, tập mẫu và giao giữa train với val. Đặt `TOKENIZER_DIR` nếu muốn đo độ dài trên CPU.
4. Chạy `smoke` để kiểm tra nạp model, tạo LoRA, mặt nạ loss, tám bước optimizer và hai mẫu mỗi tập val. Kiểm tra phần trả lời và token kết thúc ở mẫu dài nhất và từng kiểu mẫu.
5. Với `train`, chọn `RUN_TAG` mới, đặt secret `HF_TOKEN_WRITE` và repo riêng tư. `resume` dùng lại đúng repo, tên lượt, bundle và cấu hình đã chạy. Lưu checkpoint mỗi 25 bước optimizer, giữ hai bản gần nhất. Kiểm tra dòng xác nhận upload trong log.
6. Dùng `compare` để đánh giá các adapter đã lưu. Mỗi adapter chạy trong tiến trình riêng. Trình so sánh đọc điểm theo từng cặp chunk và xuất ZIP kết quả nhỏ.

## Cấu hình ứng viên

| Thành phần | Giá trị |
| --- | --- |
| Base model | `unsloth/gemma-4-E4B-it-unsloth-bnb-4bit` |
| Dữ liệu | 2.959 mẫu của 100 chương, cả hai kiểu nhãn, ví dụ `recent` |
| Tinh chỉnh | QLoRA 4-bit, rank 8, alpha 8, một epoch, seed 13 |
| Tối ưu | AdamW 8-bit, LR 0,0002, batch train 1, tích lũy gradient 8 bước |
| Độ dài | Tối đa 3.072 token, dài nhất thực đo 3.062 |
| Dịch val | Greedy, repetition penalty 1,05, batch đánh giá 4, nhóm theo độ dài nguồn |

Dùng [stage2_config.json](../src/STAGE2_FINE_TUNE_MODEL/stage2_config.json) cùng mặc định của [trainer](../src/STAGE2_FINE_TUNE_MODEL/training/trainer.py). `--batch` dùng cho train. `--batch-size` và `EVAL_BATCH_SIZE` dùng cho đánh giá. Khi gặp giới hạn VRAM, giảm batch đánh giá cho cả hai adapter trong phép so sánh.

Lượt train gốc hoàn tất 370 bước, loss 0,6002, thời gian train 4 giờ 15 phút 19 giây. Phần đánh giá gốc dùng batch 1 trên cả hai tập, mất 5 giờ 28 phút 11 giây. Riêng val không nhãn giảm từ 129,96 còn 37,8 giây mỗi chunk khi chạy lại ứng viên với batch 4.

## Đối chiếu 2D

Hai adapter ở [cùng revision trên Hub](https://huggingface.co/vchiendev/novel-adapters/tree/91d2903a3cb8799d532c23332b0645e53068cf94/gemma-4-e4b). Lượt train cũ dùng 2.741 mẫu, rank 16 và hai epoch. Lượt mới thay đổi cả dữ liệu và cấu hình. Chênh lệch dưới đây phản ánh toàn bộ adapter.

| Chỉ số | Ứng viên mới | Mốc cũ |
| --- | ---: | ---: |
| Đúng cấu trúc trên 76 chunk val và 54 chunk mới | 130/130 | 130/130 |
| Độ giống tham chiếu trên val | 0,7481 | 0,7407 |
| Cảnh báo xưng hô trên 676 đoạn có quy tắc | 54 | 44 |
| Cảnh báo ròng sau khi loại vị trí tham chiếu cũng bị báo | 47 | 36 |
| Đoạn nghi sai vai | 5 | 3 |
| Đoạn lệch số theo bộ dò | 14 | 21 |
| Khớp cụm glossary trên chương 106–110 | 110/120 | 96/120 |

Dùng 76 chunk không nhãn để so chất lượng chính. Tập 80 chunk có nhãn bao phủ cùng 1.029 đoạn và phục vụ chẩn đoán. Bootstrap theo chunk cho khoảng tin cậy 95% của chênh lệch độ giống từ +0,0008 đến +0,0139, còn cảnh báo ròng mỗi chunk từ −0,039 đến +0,329. Bỏ chương 10 thì lợi thế độ giống còn khoảng 0,0022. Bốn chỗ lệch số là khác cách ghi “3 bữa” và “ba bữa”.

Chương 106–110 có 686 đoạn để đọc tay. Khi cụm nguồn xuất hiện trong đoạn và có trong glossary của prompt, đếm mỗi cặp đoạn và thuật ngữ một lần, tìm cụm đích trong bản dịch sau khi chuyển chữ thường. Riêng General Student Council khớp 14/14 ở bản mới và 3/14 ở bản cũ. Đọc kỹ đoạn 106-66, 106-146, 107-83, 108-81, 109-23 và 110-68 để đối chiếu người nói. Ở val, ưu tiên 48-225, 58-240 và 85-8.

## Quản lý phiên bản và kết quả

- `adapter_registry.json` lưu revision Hub, hai thư mục, cấu hình và mã băm các tập train riêng, cùng tham số và kết quả của benchmark chung. Thư mục trên Hub chứa `adapter/` và `results.json`. Lấy `bundle_manifest.json` gốc của ứng viên ở cùng thư mục.
- Dùng manifest **lúc train** để nhận diện nguồn của adapter. Manifest ở hai thư mục trong ZIP so sánh thuộc về lần đánh giá chung. Với mốc cũ, đối chiếu các hash trong `baseline.train_bundle_sha256` khi khôi phục bundle lịch sử.
- ZIP đánh giá riêng chứa manifest, điểm và bản dịch theo chunk. ZIP so sánh có hai thư mục, `paired.md` và `adapters.json`. Lưu tệp có nội dung truyện trong vùng riêng tư.
- Nếu chỉ cần chấm lại adapter đã lưu, dùng `--eval-only` và thư mục adapter. Khi thay đổi prompt hoặc val, dịch lại cả hai bên. Khi chỉ thay bộ chấm có thể dùng [rescore_runs.py](../src/STAGE2_FINE_TUNE_MODEL/evaluation/rescore_runs.py) trên bản sao kết quả.

Đã đủ căn cứ để kết thúc benchmark diện rộng. Việc triển khai Stage 3 và quyết định kích hoạt mặc định sẽ được xem xét riêng.
