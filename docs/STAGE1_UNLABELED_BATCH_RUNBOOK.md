# Stage 1 · Nhập một đợt chương EN–VI chưa gán nhãn

Áp dụng khi bản VI đã được đọc và chấp nhận. Mỗi đợt bắt đầu từ một cặp tệp. Ví dụ dùng tên tệp chương 106–110 để minh họa kiểm tra ngoại tuyến. Các chương này được giữ riêng cho benchmark 2D. Nếu đưa chúng vào train sau này, chọn dải chương khác cho lần thử tiếp theo.

## 1. Kiểm tra cặp nguồn

```powershell
.\.venv\Scripts\Activate.ps1
$S1 = 'src/STAGE1_PREPARE_DATA_TRAIN/stage1.py'
$pair = @('--en', 'data/source_en/chapter_106_110_en.txt',
          '--vi', 'data/target_vi/chuong_106_110_vi.txt', '--chapters', '106-110')
python $S1 run @pair --no-db
Start-Process .\output\stage1\dashboard.html
```

Để khoanh vùng lỗi theo bước, chạy từng lệnh dưới đây trên cùng cặp tệp. Mỗi lệnh tính lại từ nguồn.

```powershell
python $S1 check @pair --no-db
python $S1 align @pair --no-db
python $S1 qa @pair --no-db
```

Đối chiếu tiêu đề, căn ghép, dấu trích dẫn, vị trí thiếu VI và chương đã có trong SQL. Ở dữ liệu thử, đoạn VI 26 của chương 108 cần đọc lại trước khi nhập. Khi sửa tệp nguồn, chạy lại bước kiểm tra.

## 2. Duyệt kế hoạch SQL

Đổi `$pair` sang dải chương thực sự muốn nhập. Xác nhận kết nối `CTX_CONN`. Lệnh `ingest` tạo kế hoạch và mã lượt, còn `run` có thể tiếp tục đến bước xuất. Khi muốn cả hai kiểu mẫu ở đầu ra của `run`, thêm `--styles both`.

```powershell
python $S1 ingest @pair
$id = Read-Host 'Mã lượt ingest trên dashboard'
```

| Trạng thái | Cách xử lý |
| --- | --- |
| `ERROR` | Đọc lỗi của bước đầu tiên bị dừng. Kiểm tra đường dẫn, seed, dữ liệu và kết nối. |
| `REVIEW` | Mở phiên bản Excel mới nhất, chọn **Sửa** và điền VI hoặc **Chấp nhận** nếu bản hiện tại đúng. Lưu rồi đóng Excel. |
| `READY` | Kiểm tra đích, chương sẽ thêm, chương đã có và các mục còn chờ duyệt trước khi ghi. |
| `PASS`, `APPLIED` | Xem kết quả thực tế của từng bước SQL và xuất bundle. |

Nếu đã sửa Excel, nộp lại bằng lệnh sau. Giữ cùng giá trị `--reports` nếu đã chọn vị trí riêng.

```powershell
python $S1 resume --run $id --review "output/stage1/runs/$id/review.xlsx"
```

## 3. Ghi và xuất

Sau khi đọc lại kế hoạch đã duyệt, dùng đúng mã lượt đã kiểm tra với SQL.

```powershell
python $S1 resume --run $id --apply
```

Nếu chạy theo bước, tiếp tục phần [xuất bundle](STAGE1_PREPARE_DATA.md). Mặc định `export` dùng cả hai kiểu mẫu. Đối chiếu `result.json` cùng thư mục `revisions/` nếu cần xem lại lịch sử. Khi chạy tự động, dựa vào trường `status` vì `REVIEW` vẫn có thể trả mã thoát 0.

Để tái tạo nhãn lịch sử hoặc dùng lại quyết định từ năm workbook, xem [chế độ replay](../src/STAGE1_PREPARE_DATA_TRAIN/STAGE1_RUNBOOK.md).
