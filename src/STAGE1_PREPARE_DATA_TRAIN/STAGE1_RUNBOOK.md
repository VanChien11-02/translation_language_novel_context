# Stage 1 · Chuẩn bị dữ liệu huấn luyện

Chạy từ gốc repo với môi trường Python của dự án. CLI mặc định xem trước. Chỉ `--apply` cho phép ghi SQL hoặc công bố bundle. Các script trong `steps/` và công cụ AI cũ có quy ước riêng.

## Kiểm tra và nhập chương mới

```powershell
.\.venv\Scripts\Activate.ps1
$S1 = 'src/STAGE1_PREPARE_DATA_TRAIN/stage1.py'
$pair = @('--en', 'data/source_en/chapter_106_110_en.txt',
          '--vi', 'data/target_vi/chuong_106_110_vi.txt', '--chapters', '106-110')

# Chọn chạy tự động
python $S1 run @pair --no-db
Start-Process .\output\stage1\dashboard.html

# Hoặc kiểm tra từng bước
python $S1 check @pair --no-db
python $S1 align @pair --no-db
python $S1 qa @pair --no-db
python $S1 ingest @pair
```

- `check` kiểm tra tiêu đề, cặp file, seed và phạm vi. `align` căn đoạn và phát hiện mục cần xem. `qa` kiểm tra chất lượng. `ingest` lập kế hoạch nhập. `run` gộp các bước và chờ nhập thành công mới xuất. Mỗi lệnh độc lập tính lại từ nguồn, dùng `resume` cùng mã `run` hoặc `ingest` để giữ quyết định Excel.
- Nếu chỉ có EN, chuyển sang Stage 3 dịch và Stage 4 duyệt trước. Chương đã có trong SQL được bỏ qua khi nhập không nhãn. Mặc định `run` dùng kiểu train `unlabeled`. Dùng `--styles both` nếu muốn cả mẫu có nhãn như khi chạy lại.
- `--no-db` chỉ kiểm tra file. Bỏ cờ này để kiểm tra SQL khi tới bước nhập. JSON trong `--config` bổ sung cho [cấu hình](stage1_config.json) theo gốc repo. Đường dẫn truyền trực tiếp trên CLI tính từ nơi gọi. Đổi file nguồn khi kiểm tra dải chương khác.
- Ví dụ 106–110 dùng dữ liệu thật tại thời điểm triển khai. Chương 108 có một đoạn VI chưa ghép. Đối chiếu nguồn trước khi nhập. Không bỏ qua cảnh báo bằng cách ép ghi.

## Đọc kết quả và tiếp tục

| Trạng thái | Việc cần làm |
| --- | --- |
| `ERROR` | Kiểm tra lỗi đầu trang. Sửa nguồn thì tạo lần chạy mới. Nếu chỉ nộp nhầm Excel, nộp lại đúng phiên bản. |
| `REVIEW` | Mở Excel từ dashboard. Sửa các ô vàng rồi lưu và đóng Excel. Chọn **Sửa** và điền VI khi thiếu dịch. **Chấp nhận** giữ bản VI hiện tại. **Chờ duyệt** giữ bản nháp. |
| `READY` | Đọc kỹ bước SQL và cảnh báo. Lượt ngoại tuyến chưa xác nhận DB. |
| `PASS` hoặc `APPLIED` | Xem bước đã chạy và đích thực tế. Kiểm tra riêng tình trạng SQL và bundle. |

```powershell
$id = 'thay-bang-ma-tren-dashboard'
python $S1 resume --run $id --review "output/stage1/runs/$id/review.xlsx"
# Sau khi đã xem kế hoạch và kiểm tra đích CTX_CONN
python $S1 resume --run $id --apply
```

Nếu sửa bản tải về, truyền đúng file đã sửa. Mở phiên bản mới nhất khi còn vấn đề. Seed hoặc nguồn đổi thì tạo lần chạy mới. Không có cờ ghi nào tự bật lại. `ERROR` trả mã khác 0, các trạng thái còn lại trả 0. Khi tự động hóa, đọc `status` trong `runs/<id>/result.json` trước bước kế tiếp.

`output/stage1/dashboard.html` là trang tổng hợp. Mỗi lần chạy giữ trang riêng, `result.json`, `execution.log` và từng phiên bản trong `revisions/`. Có thể lưu lịch sử ở nơi khác bằng `--reports`, dùng cùng đường dẫn khi tiếp tục. Báo cáo chứa trích đoạn truyện, nên lưu cục bộ và sao lưu riêng.

## Nhãn cũ và seed

```powershell
python $S1 replay --no-db
python $S1 replay --chapters 1-100 --no-db
python $S1 suggest @pair
python $S1 suggest --kind rules --chapters 1-2
```

`replay` đọc cả năm workbook. `--chapters` chọn thêm chương từ cặp EN–VI, ưu tiên nhãn khi trùng. `prepare --chapters` chỉ lọc nhãn Excel. `all` là tên cũ cho `replay`. Khi đã chốt seed, chuẩn bị schema và sách trong DB riêng, đặt `CTX_CONN` đúng đích rồi thêm `--replay-db ContextTranslate_Replay` khi xem trước và kiểm tra lại trước `--apply`. Tên phải khớp DB đang kết nối và có đuôi `_Replay` hoặc `_Test`. Không dùng script tạo DB chính để đặt lại dữ liệu. Đích xuất lại mặc định là `output/stage1/replay_export/`.

`suggest` chỉ gợi ý, mặc định ngoại tuyến. Chỉ thêm `--gemini` khi muốn gửi trích đoạn đến Gemini. Đề xuất được duyệt qua Excel, lưu trong lịch sử và không tự cập nhật CSV. Người dùng tự xử lý seed. CLI không nạp `*.bak` hay `*_review.csv`. Khi thay seed, cần dựng lại các dữ liệu phụ thuộc, kể cả pending ở Stage 3.

## Xuất riêng và kiểm tra

```powershell
python $S1 export
python $S1 export --include-reviewed
# Khi đã kiểm tra kế hoạch, dùng mã lần xuất tương ứng
python $S1 resume --run $id --apply
python run_tests.py bundle
```

`export` dùng dữ liệu SQL và mặc định `styles=both`. `--include-reviewed` cần [schema Stage 4](../../sql/stage4_review.sql). `--review-limit N` giới hạn chunk duyệt. Thiếu bảng thì dừng. Không lấy bản máy thay cho chương đang duyệt. Cấu hình val mặc định gồm 10, 32, 48, 58, 85. Bundle tham chiếu local có thêm 33. Khi so sánh cần khớp cấu hình và đầu vào. Nếu chưa cấu hình `--tokenizer` cho Gemma-4-E4B thì số token hiện **chưa đo**.

`data/export/drive_bundle/` chỉ được thay sau kiểm tra. Các bản xuất nằm tại `versions/<phiên-bản>/` cạnh bundle, bản trước nằm trong `previous/` nếu có. Muốn khôi phục, kiểm tra manifest bản trước và giữ riêng bản hiện tại trước khi đổi lại. Nhập SQL và công bố bundle là hai bước riêng. Khi SQL đã lưu nhưng xuất lỗi, chạy lại riêng `export` với cùng cấu hình.

## Phụ lục · Công cụ gán nhãn cũ

Chỉ dùng các bước sau khi cần tái tạo nhãn thủ công. Một số script bên dưới có thể ghi file trực tiếp hoặc gọi API. Để thử nghiệm, dùng bản sao riêng của seed và workbook.

## Bước 0: Mở Terminal & kích hoạt môi trường (Làm 1 lần đầu phiên)

```powershell
# Bắt đầu từ thư mục gốc của repo
$Repo = $PWD.Path
.\.venv\Scripts\Activate.ps1
Set-Location src\STAGE1_PREPARE_DATA_TRAIN
```

- Đảm bảo trong file `.env` ở gốc repo đã có `GEMINI_API_KEY=...`.

---

## Bước 1: Kiểm tra định dạng 2 file `.txt` (`check_chapter_files.py`)

Kiểm tra tiêu đề chương (`Chapter N: ...` / `Chương N: ...`), mã hóa UTF-8, độ lệch số đoạn EN–VI, số dấu ngắt cảnh `* * *` và các dòng rác Wattpad trước khi ghép:

```powershell
python check_chapter_files.py `
  --en $Repo\data\source_en\chapter_5_10_en.txt `
  --vi $Repo\data\target_vi\chuong_5_10_vi.txt
```

- **Tiêu chí qua bước:** Mục `LỖI` phải trống (0 lỗi). Nếu có dòng rác/ghi chú tác giả ở đầu/cuối chương làm lệch nhiều đoạn, sửa trực tiếp trong file `.txt` rồi chạy lại lệnh trên.

---

## Bước 2: Trích xuất nhân vật & thuật ngữ mới vào `seed\` (`extract_seed.py`)

Phát hiện nhân vật/nhóm/thuật ngữ/tiếng động mới chưa có trong `characters.csv` và `glossary.csv`:

```powershell
# 2.1. Chạy xem trước (chưa ghi vào CSV)
python extract_seed.py `
  --en $Repo\data\source_en\chapter_1_100_en.txt `
  --vi $Repo\data\target_vi\chuong_1_100_vi.txt `
  --seed-dir $Repo\data\transfer_and_annotation\seed `
  --chapters 51-70 `
  --with-glossary --model gemini-3.1-flash-lite

# 2.2. Ghi nối các mục hợp lệ vào characters.csv & glossary.csv (tự dùng lại cache từ bước 2.1, không gọi lại API)
python extract_seed.py `
  --en $Repo\data\source_en\chapter_1_100_en.txt `
  --vi $Repo\data\target_vi\chuong_1_100_vi.txt `
  --seed-dir $Repo\data\transfer_and_annotation\seed `
  --chapters 51-70 `
  --with-glossary --model gemini-3.1-flash-lite --apply
```

- **Việc cần làm sau khi chạy `--apply`:**
  1. Mở `seed\characters.csv`: kiểm tra các dòng mới ở cuối, chỉnh lại `description` (1–2 câu về ngoại hình, phe phái, câu cửa miệng) để bước sau LLM nhận diện nhân vật chuẩn xác.
  2. Mở `seed\glossary.csv`: kiểm tra các thuật ngữ mới ở cuối (xóa bớt chữ ở cột `note` nếu Gemini sinh ghi chú tiếng Anh dài dòng).
  3. Nếu script báo có tách mục sang `characters_review.csv` / `glossary_review.csv` (ví dụ nhân vật ẩn danh chưa có tên riêng), mở xem và copy dòng nào thực sự cần sang file chính.

---

## Bước 3: Ghép đoạn EN–VI & tạo file Excel gán nhãn (`align_clean.py`)

```powershell
python align_clean.py `
  --source $Repo\data\source_en\chapter_5_10_en.txt `
  --target $Repo\data\target_vi\chuong_5_10_vi.txt `
  --chars-csv $Repo\data\transfer_and_annotation\seed\characters.csv `
  --out $Repo\data\chapters_5_10\out
```

- **Việc cần làm:**
  - Mở đọc file `data\chapters_5_10\out\align_report.md`:
    - Nếu có đoạn ghép lệch (`low`) hoặc đoạn bị `(gộp với đoạn trên)`, mở `annotation_sheet.xlsx` chỉnh lại cột `target_vi` (tách đoạn bị gộp ra cho khớp 1–1 với `source_en`).
  - **Lưu ý quan trọng:** Từ bước này trở đi, mọi chỉnh sửa câu chữ hay chính tả đều sửa trực tiếp trên cột `source_en` / `target_vi` của `annotation_sheet.xlsx` (không chạy lại `align_clean.py` đè lên file Excel đã làm).

---

## Bước 4: Rà soát lỗi thô bản dịch trước khi gán nhãn (`step6c_qa_pronouns.py --unlabeled`)

Kiểm tra nhanh tên nhân vật viết sai chính tả (như `Sensi`), từ xưng hô lạ (`ông`, `bạn`, `hai người`) trong bản dịch:

```powershell
python steps\step6c_qa_pronouns.py --unlabeled `
  --xlsx $Repo\data\chapters_5_10\out\annotation_sheet.xlsx `
  --seed $Repo\data\transfer_and_annotation\seed `
  --out $Repo\data\chapters_5_10\out\qa_unlabeled_ch5_10.md
```

- Mở xem file `qa_unlabeled_ch5_10.md`, nếu phát hiện lỗi dịch/chính tả trong `target_vi` thì sửa trong `annotation_sheet.xlsx`, lưu và **đóng Excel** trước khi qua Bước 5.

---

## Bước 5: Gán nhãn tự động 2 lượt bằng LLM (`auto_label.py`)

> **Nhắc nhở:** Luôn **đóng file `annotation_sheet.xlsx` trong Excel** trước khi chạy lệnh ghi file. Khuyến nghị chạy từng cụm 1–2 chương (`--chapters 5-6`, `--chapters 7-8`, `--chapters 9-10`).
> - **Mẹo tiết kiệm quota & thời gian duyệt:** có thể lọc `mode = narration` trong Excel trước, rà nhanh và điền `confirmed = Y` cho các dòng lời dẫn đúng (không phải thoại/suy nghĩ), rồi đóng Excel trước khi chạy `auto_label.py` — script tự bỏ qua dòng đã `confirmed = Y`.

```powershell
# 5.1. Xem trước số cảnh và số request API dự kiến (không tốn quota)
python auto_label.py `
  --xlsx $Repo\data\chapters_5_10\out\annotation_sheet.xlsx `
  --seed $Repo\data\transfer_and_annotation\seed `
  --few-shot-xlsx $Repo\data\transfer_and_annotation\annotation_sheet_annotated.xlsx `
  --chapters 5-6 --dry-run

# 5.2. Chạy thật (thêm --delay 4.5 để an toàn dưới giới hạn 15 RPM của gemini-3.1-flash-lite;
# có sẵn timeout 45s/request, có thể thêm --retries 1 để bỏ qua nhanh khi server 503 quá tải)
python auto_label.py `
  --xlsx $Repo\data\chapters_5_10\out\annotation_sheet.xlsx `
  --seed $Repo\data\transfer_and_annotation\seed `
  --few-shot-xlsx $Repo\data\transfer_and_annotation\annotation_sheet_annotated.xlsx `
  --chapters 5-6 --delay 4.5
```

---

## Bước 6: Rà nhãn trên Excel & gộp sang cột chính (`--merge-llm`)

1. **Mở `annotation_sheet.xlsx` trong Excel:**
   - Các cột `llm_mode`, `llm_speaker`, `llm_listener`, `llm_state`, `qa_flag`, `confirmed_llm` nằm ở bên phải.
   - **Ô màu cam (`qa_flag != ok`):** Kiểm tra kỹ và sửa trực tiếp trên các cột `llm_mode`, `llm_speaker`, `llm_listener`, `llm_state` (nhớ thay chữ `"không rõ"` bằng tên nhân vật thật hoặc xóa trống nếu là độc thoại).
   - **Ô màu xanh (`qa_flag = ok`):** Đọc lướt kiểm tra xác suất ~10% số dòng.
   - Khi đã đồng ý với nhãn ở các cột `llm_*`, điền **`Y`** vào cột **`confirmed_llm`**.
   - Lưu file (`Ctrl + S`) và **đóng hẳn Excel**.

2. **Chạy lệnh gộp từ `llm_*` sang `mode`, `speaker`, `listener`, `state` + `confirmed = Y`:**

```powershell
# 6.1. Chạy thử (--dry-run) để kiểm tra xem còn dòng nào sót 'không rõ' hay sai tên nhân vật không
python auto_label.py `
  --xlsx $Repo\data\chapters_5_10\out\annotation_sheet.xlsx `
  --seed $Repo\data\transfer_and_annotation\seed `
  --chapters 5-6 --merge-llm --dry-run

# 6.2. Khi "Bỏ qua do lỗi dữ liệu llm_*: 0 dòng", chạy gộp thật
python auto_label.py `
  --xlsx $Repo\data\chapters_5_10\out\annotation_sheet.xlsx `
  --seed $Repo\data\transfer_and_annotation\seed `
  --chapters 5-6 --merge-llm
```

*(Nếu sau khi gộp bạn mở Excel sửa lại cột `llm_*` ở bất kỳ dòng nào, chỉ cần đóng Excel và chạy lại lệnh `--merge-llm` ở trên là cột chính tự động đồng bộ lại).*

---

## Bước 7: Bổ sung rule xưng hô mới & QA ngược chiều (`suggest_pronoun_rules.py` & `step6c_qa_pronouns.py`)

Sau khi gộp nhãn xong, kiểm tra các cặp nhân vật mới chưa có trong `seed\pronoun_rules.csv`:

```powershell
# 7.1. Xem gợi ý các rule xưng hô còn thiếu (bỏ --offline để dùng Gemini 1 request, hoặc thêm --offline nếu muốn chạy 0đ)
python suggest_pronoun_rules.py `
  --xlsx $Repo\data\chapters_5_10\out\annotation_sheet.xlsx `
  --seed $Repo\data\transfer_and_annotation\seed `
  --chapters 5-10

# 7.2. Ghi nối các dòng vừa xem trước vào cuối seed\pronoun_rules.csv (cột confirmed để trống để bạn tự kiểm)
# Lưu ý: không cần truyền lại --xlsx hay gọi lại Gemini API vì script tự đọc từ seed\llm_cache\last_pronoun_suggestions.json
python suggest_pronoun_rules.py `
  --seed $Repo\data\transfer_and_annotation\seed `
  --apply
```

> **Cơ chế dùng lại kết quả xem trước:** Khi chạy bước `7.1` (có hoặc không có `--offline`), toàn bộ đề xuất được lưu ngay vào `seed\llm_cache\last_pronoun_suggestions.json`. Khi chạy lại kèm `--apply` (có thể bỏ gọn `--xlsx`), script nạp thẳng từ file JSON này để ghi vào `pronoun_rules.csv`, tuyệt đối không gọi lại Gemini API lần 2.

- **Mở `seed\pronoun_rules.csv`:**
  - Kiểm tra các dòng mới được thêm ở cuối file (chỉnh lại `self`, `address`, `refer` nếu cần; xóa những dòng mà bạn không muốn tạo rule), rồi gõ **`Y`** vào cột **`confirmed`**.
- **Chạy QA ngược chiều để kiểm tra nhãn và đại từ trong bản dịch so với `pronoun_rules.csv`:**

```powershell
python steps\step6c_qa_pronouns.py `
  --xlsx $Repo\data\chapters_5_10\out\annotation_sheet.xlsx `
  --seed $Repo\data\transfer_and_annotation\seed `
  --chapters 5-10
```

- **Đánh giá kết quả:** lý tưởng là `Vi phạm: 0`, nhưng **`Vi phạm > 0` vẫn chấp nhận được nếu đều là ngoại lệ hợp lệ** — ví dụ:
  - Nhân vật A đang nói với B nhưng nhắc tới người thứ 3 khác giới/khác vai (nên xuất hiện `ông ấy`, `hắn`, `chị ấy`, `cô ta`...);
  - Câu trích dẫn lại lời người khác, hoặc câu thần chú/tự sự đặc biệt (`ta`...);
  - Đổi cách gọi theo cảm xúc nhất thời hoặc câu không thực sự sai vai xưng hô.
  Chỉ cần đảm bảo không còn lỗi gán nhầm `speaker` / `listener` thật sự.

---

## Bước 8 và 9 · Nạp nhãn và xuất

Dùng hướng dẫn **Nhãn cũ và seed** rồi **Xuất riêng và kiểm tra** ở đầu tài liệu. Đối với bản xuất thử nghiệm, trỏ `BUNDLE` đến đúng thư mục cần kiểm tra.

## Bước 10: Nhập cuốn chiếu từng đợt chương KHÔNG gán nhãn tay (`step13_ingest.py`)

Nếu đang ở thư mục Stage 1, trở về gốc bằng `Set-Location $Repo`. Thay hai đường dẫn bằng cặp file có tiêu đề chương phù hợp. Chọn đúng dải chương.

```powershell
python src/STAGE1_PREPARE_DATA_TRAIN/steps/step13_ingest.py --en data/source_en/chapter_1_100_en.txt --vi data/target_vi/chuong_1_100_vi.txt --chapters 11-30 --no-db
```

Bỏ `--no-db` để kiểm tra với SQL trong giao dịch thử. Chỉ thêm `--apply` khi bảng căn đoạn đúng. Xem `docs/STAGE1_UNLABELED_BATCH_RUNBOOK.md` nếu có tài liệu local. Tiếp tục bước xuất dữ liệu ở trên rồi chuyển sang [Stage 2](../FINE_TUNE_MODEL/README.md).
