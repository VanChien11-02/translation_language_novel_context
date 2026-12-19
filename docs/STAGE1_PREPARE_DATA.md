# Stage 1 · Từ bản dịch đã duyệt đến bundle v2

Stage 1 ghép các đoạn EN–VI, kiểm tra nhân vật và xưng hô, lưu quyết định duyệt rồi tạo dữ liệu cho Gemma-4-E4B. Chạy các lệnh từ thư mục gốc dự án. [Sổ tay thao tác](../src/STAGE1_PREPARE_DATA_TRAIN/STAGE1_RUNBOOK.md) · [Cấu hình](../src/STAGE1_PREPARE_DATA_TRAIN/stage1_config.json)

## Chọn đúng đầu vào

| Dữ liệu đang có | Lệnh hoặc bước tiếp theo |
| --- | --- |
| Chương EN và bản VI đã đọc, chưa gán nhãn | Dùng `run` hoặc `check`, `align`, `qa`, `ingest`. Xem [hướng dẫn theo đợt](STAGE1_UNLABELED_BATCH_RUNBOOK.md). |
| Workbook đã gán người nói và người nghe | Dùng `prepare` để xử lý nhãn. Dùng `replay --no-db` để kiểm tra lại năm workbook và thêm chương từ nguồn khi cần. |
| Bốn tệp seed | Chạy `audit-seed`, mở dashboard và đối chiếu tên thiếu, quy tắc trống, khác biệt SQL và các chương liên quan. |
| SQL đã có dữ liệu đã duyệt | Chạy `export` để dựng lại bundle, đo token và kiểm tra các tập. |
| Chỉ có EN | Dịch thử bằng Stage 3, duyệt ở Stage 4 rồi mới dùng bản đã chốt cho huấn luyện. |

## Điểm cần duyệt

Dùng `output/stage1/dashboard.html` để chọn lượt chạy. Trang từng lượt giữ kế hoạch SQL, cảnh báo và liên kết tới Excel. Mã lượt chạy giúp `resume` tìm đúng nguồn, seed và phiên bản Excel. Khi nguồn thay đổi, tạo lượt mới. Tệp `data/transfer_and_annotation/stage1_reviewed_paragraphs.json` lưu các chỉnh sửa đã đối chiếu nguồn.

| Tệp trong `data/transfer_and_annotation/seed/` | Dùng để quyết định |
| --- | --- |
| `characters.csv` | Tên chuẩn, bí danh, cách gọi khi kể chuyện. Đối chiếu khóa nhân vật với nhãn cũ trước khi đổi tên. |
| `glossary.csv` | Thuật ngữ theo truyện, trường học và câu lạc bộ. Đọc cả ngữ cảnh trước khi sửa một cụm đa nghĩa. |
| `pronoun_rules.csv` | Tự xưng và gọi theo chiều giao tiếp, chế độ, trạng thái và phạm vi hiệu lực. |
| `style_guide.txt` | Ngôi kể, hình thức lời thoại, suy nghĩ và thông báo. |

Để đề xuất, bản sao và cache tại `seed_aux/`. Giữ bản chốt riêng trước khi đổi seed. Sau khi duyệt, dùng mã băm trong báo cáo mới với `--seed-sha256` nếu cần cố định đầu vào. Quy tắc có `confirmed=N` còn chờ duyệt. Nhân vật lịch sử cần được đối chiếu với SQL và Excel. Dữ liệu chia cảnh lấy từ `SceneBreak` và `SceneState`. Khối `<scene>` rỗng phục vụ tương thích template v2.

## Cách dựng ngữ cảnh

- Khi số quy tắc vượt 32 dòng, ưu tiên 36 đoạn gần nhất rồi bổ sung từ toàn chương nếu còn chỗ. Giữ thứ tự ban đầu khi đủ chỗ. Dò bí danh xác nhận đang tắt ở mốc này.
- Dùng một cặp xưng hô ưu tiên khi quan hệ rõ. Xem bốn chiều giao tiếp đã cập nhật trong [thử nghiệm quy tắc](STAGE1_PRONOUN_AB.md).
- Prompt không nhãn dùng phương án A. Dấu hiệu trong EN phục vụ gán nhãn và QA. Dùng tập có nhãn để kiểm tra sai vai. [Thử nghiệm hội thoại](STAGE1_DIALOGUE_AB.md)
- `recent` chọn ví dụ gần. `diverse` là tùy chọn thử trên mẫu train không nhãn. Khi so kết quả, ghi rõ cách chọn trong manifest.

## Xuất bundle đã kiểm tra

```powershell
.\.venv\Scripts\Activate.ps1
$S1 = 'src/STAGE1_PREPARE_DATA_TRAIN/stage1.py'
python $S1 audit-seed
$tok = (Resolve-Path 'output/stage1-tools/gemma4-e4b-6f10b2aa').Path
python $S1 export --tokenizer $tok --max-seq 3072 --example-selection recent
```

Đặt `$tok` theo thư mục tokenizer trên máy. Đọc số lượng mẫu, chương val, mức dài nhất và các ví dụ đã rút trên dashboard. Chọn mã của lượt xuất đã duyệt, trạng thái `READY`.

```powershell
$id = Read-Host 'Mã lượt export cần công bố'
python $S1 resume --run $id --apply
python run_tests.py bundle
python src/STAGE2_FINE_TUNE_MODEL/stage2.py --data-dir data/export/drive_bundle --preflight-only
```

Stage 1 giữ lịch sử trong `data/export/versions/` và bản trước trong `previous/` khi có. Khi SQL đã nhập thành công và bước xuất gặp lỗi, chạy lại riêng `export`.

## Mốc đã dùng cho Stage 2E

| Tệp | Vai trò | Số mẫu |
| --- | --- | ---: |
| `train.jsonl` | 708 có nhãn và 2.251 không nhãn, thuộc 100 chương | 2.959 |
| `val.jsonl` | Đánh giá chính trên chương 10, 32, 48, 58, 85 | 76 |
| `val_labeled.jsonl` | Cùng 1.029 đoạn, biên chunk có thể khác | 80 |

Mẫu train dài nhất 3.062 token với trần 3.072. Đây là số đo của phiên bản đã chốt. Khi thêm chương, đối chiếu với manifest của lần xuất mới. Chuyển nguyên thư mục `data/export/drive_bundle/`, gồm manifest và các module dùng chung, sang [Stage 2](STAGE2_FINETUNE.md).
