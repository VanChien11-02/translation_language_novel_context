# Chạy Stage 2 trên Kaggle

## Chuẩn bị

Chuẩn bị nguyên thư mục `drive_bundle` đã xuất từ [Stage 1](../STAGE1_PREPARE_DATA_TRAIN/STAGE1_RUNBOOK.md). Đóng gói mã Stage 2 từ gốc repo. Chọn tên ZIP mới mỗi khi cần đóng gói lại.

```powershell
python src/STAGE2_FINE_TUNE_MODEL/stage2.py pack --out output/stage2/gemma4-kaggle.zip
python src/STAGE2_FINE_TUNE_MODEL/stage2.py --data-dir data/export/drive_bundle --preflight-only
```

Gắn dataset mã Stage 2 và dataset bundle làm đầu vào cho [notebook Gemma](notebooks/train-gemma4-e4b.ipynb). Để `CODE_INPUT = None` và `BUNDLE = None` để tự tìm dưới `/kaggle/input`. Notebook đọc trực tiếp thư mục Kaggle đã giải nén, gồm hai thư mục cùng cấp `STAGE2_FINE_TUNE_MODEL/` và `shared/`. Notebook cũng đọc được `gemma4-kaggle.zip` nếu Kaggle giữ nguyên file.

Nếu gắn nhiều phiên bản, đặt `CODE_INPUT` vào thư mục gốc của dataset mã hoặc file ZIP muốn dùng. Đặt `BUNDLE` vào thư mục `drive_bundle` của phiên bản dữ liệu tương ứng. Khi train hoặc tiếp tục, đặt repo model riêng tư tại `HF_REPO` và tạo Kaggle Secret `HF_TOKEN_WRITE` có quyền ghi.

## Kiểm tra, train và tiếp tục

| MODE | Công việc |
| --- | --- |
| `preflight` | Kiểm tra mã băm và đếm mẫu. Có thể đặt `TOKENIZER_DIR` để đo token trên CPU. |
| `smoke` | Train 8 bước tối ưu và dịch 2 mẫu mỗi tập validation. Xem mặt nạ loss, mẫu dài nhất và nhãn đoạn đầu ra. |
| `train` | Train từ Gemma-4-E4B gốc bằng QLoRA 4-bit, một epoch, rank 8, seed 13 và tối đa 3.072 token. Mốc bundle hiện tại có đủ 2.959 mẫu thuộc cả hai kiểu. Chọn `RUN_TAG` mới cho lần train mới. |
| `resume` | Dùng đúng bundle, cấu hình, `RUN_TAG` và repo của lần train cũ. Code tải checkpoint Hugging Face mới nhất đã lưu thành công và kiểm tra danh tính dữ liệu. |
| `compare` | Đánh giá hai adapter đã lưu trên Hub, lần lượt trên cùng val không nhãn. Nếu gói có chương mới, dịch thêm các chương ấy sau val của từng adapter. |

Các chế độ có GPU cần môi trường Kaggle phù hợp và Internet. Mỗi lần lưu định kỳ 25 bước optimizer, chương trình tải checkpoint cùng dữ liệu optimizer và metadata resume lên Hub. Giữ hai thư mục checkpoint gần nhất ở mỗi nơi. Xem dòng `[hub]` để biết checkpoint tải thành công gần nhất. Nếu phiên ngắt giữa hai lần lưu, phần chạy sau checkpoint đó sẽ được tính lại. Adapter cuối và bản sao manifest của bundle được đẩy trước khi chạy đánh giá.

`results.json` ghi thời gian dựng prompt, đếm token, train và đánh giá, cùng VRAM đỉnh và số bước. Bước thống kê và lọc độ dài chia sẻ cùng một lượt đếm token theo lô. SFTTrainer vẫn chuẩn bị input và mặt nạ loss của nó. Ưu tiên đọc `samples.jsonl` của val không nhãn để so bản dịch, dùng val có nhãn để tìm nguồn lỗi xưng hô.

## Stage 2D · Đối chiếu adapter

1. Gắn gói riêng tư `output/stage2/gemma4-kaggle-2d.zip` làm dataset mã và dùng lại `novel-bundle` đã train. Gói 2D bao gồm 54 chunk của chương 106–110, lấy từ phương án A của thử nghiệm hội thoại. Gói mã thông thường chỉ đánh giá val. Nếu còn nhiều dataset mã, chọn thư mục chứa `STAGE2_FINE_TUNE_MODEL` và `shared` bằng `CODE_INPUT`.
2. Mở [notebook](notebooks/train-gemma4-e4b.ipynb) đã cập nhật. Đặt `MODE = "compare"`, `EVAL_BATCH_SIZE = 4`, bật GPU, Internet và quyền dùng secret `HF_TOKEN_WRITE` sẵn có. Chế độ này chỉ đọc Hub. Để `BASELINE = CANDIDATE = None` để notebook đọc [phiên bản 2E](adapter_registry.json) trong gói mã mới. Mốc cũ là `gemma-4-e4b/ch1-90-full-v1`, ứng viên là `gemma-4-e4b/stage2_full_recent_v1`, revision `91d2903`. Khi so adapter khác, đặt cả hai đường dẫn thư mục cha của `adapter/` và `HF_REPO`. Notebook lấy revision đầu nhánh tại thời điểm chạy rồi dùng chung cho hai lượt.
3. Chạy tất cả các ô. Hai tiến trình riêng lần lượt nạp adapter tại cùng phiên bản repo, dùng greedy và gom lô theo độ dài nguồn. Chấm 76 chunk val không nhãn mỗi bên. Kết quả val được ghi trước phần chương mới. Tập mới dùng trần 1.024 token sinh, lưu bản dịch để đọc tay vì chưa có bản tham chiếu. Nếu bộ train hoặc val đã chứa những chương này, dùng gói mã thông thường.
4. Tải riêng `/kaggle/working/stage2-runs/stage2d-*.zip`. Mở `paired.md` để xem chênh lệch ứng viên trừ mốc, khoảng tin cậy theo chunk và kết quả từng chương. `adapters.json` ghi phiên bản Hub. Hai thư mục còn lại chứa manifest, điểm, bản dịch val và `new_chapters.jsonl` nếu có. Với cấu hình mới, thời gian val nằm ở `eval_seconds`, thời gian dịch thử ở `new_chapters.timing.seconds`.

Mặc định CLI và notebook dịch 4 chunk mỗi lô. `--batch-size` điều khiển đánh giá, `--batch` điều khiển huấn luyện. Nếu thiếu VRAM, đặt `EVAL_BATCH_SIZE = 2` cho cả hai lượt. Kết quả đã có với batch 1 là mốc chẩn đoán riêng. So sánh ghép cặp yêu cầu cùng batch và cùng cấu hình sinh.

Đóng gói lại từ gốc dự án với một tên ZIP mới khi cần.

```powershell
python src/STAGE2_FINE_TUNE_MODEL/stage2.py pack --dialogue-archive output/stage1/dialogue-ab/gemma4-dialogue-ab.zip --out output/stage2/gemma4-kaggle-2d.zip
```

## Stage 2E · Giữ đúng phiên bản và lấy kết quả

Chọn `RUN_TAG` riêng khi train mới. Tên `stage2_full_recent_v1` đã có checkpoint và adapter trên Hub. Dùng `resume` để khôi phục đúng lượt bị ngắt. Khi chỉ cần chấm lại, dùng `compare` hoặc `--eval-only`. Tra [quyết định 2E và quy ước đo](../../docs/STAGE2_FINETUNE.md).

| Chế độ | Tệp cần lấy từ `/kaggle/working/stage2-runs/` |
| --- | --- |
| `preflight` | Đọc kết quả ngay trong log |
| `smoke` | `smoke/<RUN_TAG>-smoke-<id>.zip` |
| `train`, `resume` | `<RUN_TAG>-<MODE>-<id>.zip` |
| `compare` | `stage2d-<id>.zip` |

Mỗi ZIP đánh giá riêng chứa `bundle_manifest.json`, `results.json` và `samples.jsonl`. Có thêm `new_chapters.jsonl` khi lượt đó đã dịch chương mới. Trọng số nằm ở thư mục adapter và checkpoint riêng. Tệp mẫu chứa văn bản truyện nên lưu cả ZIP ở nơi riêng tư.

Khi đã có kết quả trên máy, dùng lệnh sau với thư mục chứa ba tệp gốc và tên ZIP mới. Với CLI train hoặc đánh giá, có thể thêm `--review-zip <đường-dẫn-mới.zip>` vào lệnh chạy.

```powershell
python src/STAGE2_FINE_TUNE_MODEL/stage2.py export-results --run-dir output/stage2/result_train --out output/stage2/review-copy.zip
```

Trước khi đăng ký một ứng viên, đối chiếu tên repo, revision, manifest lúc train và cấu hình. Lệnh dưới đây xem trước dữ liệu SQL của ứng viên, dùng thư mục kết quả train gốc.

```powershell
python -m src.STAGE2_FINE_TUNE_MODEL.integration.register_model_version --run-dir output/stage2/result_train --adapter-path hf://vchiendev/novel-adapters/gemma-4-e4b/stage2_full_recent_v1/adapter --expect-template v2
```

## Kiểm tra trên máy

```powershell
python run_tests.py stage2
python run_tests.py bundle
```

Khi đưa adapter sang Stage 3, giữ mã băm bundle, cấu hình, checkpoint và kết quả đi cùng đúng lần train. Xem [hướng dẫn Stage 3](../STAGE3_TRANSLATE/STAGE3_HUONG_DAN.md).
