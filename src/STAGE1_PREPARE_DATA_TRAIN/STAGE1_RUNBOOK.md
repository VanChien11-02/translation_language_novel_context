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

`audit-seed` chỉ đọc. Mở trang của lần chạy và Excel kèm theo, dùng bộ lọc theo chương. Cột Đoạn là vị trí đầu tiên, cột Việc cần làm liệt kê các đoạn liên quan trong chương. Mốc 0 chỉ trường hợp chưa xác định. Quy tắc được tìm theo cặp, chế độ, trạng thái và khoảng hiệu lực. Tên trong nhãn lấy từ Excel, thuật ngữ và bí danh được dò trên văn bản. Đây là nơi cần kiểm tra, chưa khẳng định bản dịch sai. Báo cáo này không dùng `resume`.

```powershell
python $S1 audit-seed
python $S1 audit-seed --no-db
```

Chỉ người phụ trách sửa và chốt nội dung. Sau khi chốt, dùng lại mã `SHA-256 seed` trên báo cáo mới để cố định bốn tệp qua `--seed-sha256` hoặc `seed_sha256` trong cấu hình. Khi chạy lại, đọc từ `--seed` hoặc thư mục cấu hình. Không dùng các giá trị SQL để tự điền phần còn thiếu. Nếu tên lịch sử thiếu, hãy đối chiếu thủ công trước khi nhập. Nhãn cũ và nhân vật SQL được giữ nguyên. Chỉ chạy replay vào DB riêng, nên dùng DB mới để tránh giữ nhầm các quy tắc cũ.

Bốn tệp nguồn là `characters.csv`, `glossary.csv`, `pronoun_rules.csv` và `style_guide.txt`. Với đường dẫn dự án, các công cụ gợi ý cũ dùng `data/transfer_and_annotation/seed_aux/{review,backups,cache}`. Muốn tách tương tự cho một seed tùy chỉnh, tạo thư mục ngang cấp `<tên_thư_mục>_aux` trước. Khi thiếu thư mục này, công cụ cũ vẫn có thể ghi thẳng vào CSV của seed tùy chỉnh. Dùng `stage1.py suggest` để lưu đề xuất riêng trong lịch sử.


```powershell
python $S1 replay --no-db
python $S1 replay --chapters 1-100 --no-db
python $S1 suggest @pair
python $S1 suggest --kind rules --chapters 1-2
```

`replay` đọc cả năm workbook. `--chapters` chọn thêm chương từ cặp EN–VI, ưu tiên nhãn khi trùng. `prepare --chapters` chỉ lọc nhãn Excel. `all` là tên cũ cho `replay`. Khi đã chốt seed, chuẩn bị schema và sách trong DB riêng, đặt `CTX_CONN` đúng đích rồi thêm `--replay-db ContextTranslate_Replay` khi xem trước và kiểm tra lại trước `--apply`. Tên phải khớp DB đang kết nối và có đuôi `_Replay` hoặc `_Test`. Không dùng script tạo DB chính để đặt lại dữ liệu. Đích xuất lại mặc định là `output/stage1/replay_export/`.

`suggest` chỉ gợi ý, mặc định ngoại tuyến. Chỉ thêm `--gemini` khi muốn gửi trích đoạn đến Gemini. Đề xuất được duyệt qua Excel, lưu trong lịch sử và không tự cập nhật CSV. Người dùng tự xử lý seed. CLI không nạp `*.bak` hay `*_review.csv`. Khi thay seed, cần dựng lại các dữ liệu phụ thuộc, kể cả pending ở Stage 3.

## Thử nghiệm ngữ cảnh Gemma-4-E4B

Dùng [notebook Kaggle](experiments/gemma4_context.ipynb) cho bộ 5 phương án đã đo. [Hướng dẫn và tệp cần tải về](experiments/README.md) mô tả cách gắn bộ dữ liệu riêng tư, đọc adapter trên Hub và tiếp tục khi bị ngắt. Các lệnh bên dưới dành cho việc dựng lại bộ đo hoặc chạy CLI.

Export từ cấu hình dự án mặc định dùng phương án kết hợp, trần 32 dòng và tắt bí danh. Nếu các quy tắc của cả chương vừa trần, thứ tự cũ được giữ nguyên. Nếu vượt trần, ưu tiên chunk và tối đa 36 đoạn đứng trước cùng chương, rồi bổ sung từ cả chương đến trần. Phạm vi chunk chỉ dùng văn bản trong chunk. Manifest ghi cách chọn dòng để các bước sau có thể dựng lại prompt. Manifest cũ vẫn đọc theo cấu hình đã lưu.

```powershell
$tok = 'output/stage1-tools/gemma4-e4b-6f10b2aa'
python $S1 export --tokenizer $tok
python $S1 export --recent-paragraphs 0 --tokenizer $tok
python $S1 export --no-reorder-only-when-truncated --tokenizer $tok
$adapter = 'E:/kaggle_model/save/gemma-4-e4b/adapter'
python src/STAGE1_PREPARE_DATA_TRAIN/experiments/compare_context.py --adapter $adapter --tokenizer $tok --en data/source_en/chapter_106_110_en.txt --vi data/target_vi/chuong_106_110_vi.txt
```

Dùng tokenizer văn bản của `unsloth/gemma-4-E4B-it-unsloth-bnb-4bit` tại revision `6f10b2aa522ba471321d8246fd71a3dfa8c5b9a2`. Cần `tokenizer.json`, `tokenizer_config.json`, `config.json` và `chat_template.jinja` trong thư mục cục bộ. Phép đo chạy trên SQL hiện tại. Val gồm 10, 32, 48, 58, 85, dùng prev và ví dụ. Chương mới chỉ dùng EN và ví dụ như luồng pending, không dùng bản dịch tham chiếu. File VI dùng để kiểm tra định dạng nguồn. Dòng có cả hai tên gần chunk chỉ là chỉ báo. Xem riêng kết quả chương 108 khi đối chiếu VI vì còn vướng căn đoạn.

Thư mục `output/stage1/context/<id>` chứa dữ liệu truyện và nhãn, cần giữ riêng tư. Trong môi trường GPU có Unsloth và model gốc, chạy lệnh sau tại thư mục kết quả. Đặt đường dẫn adapter tới thư mục chứa `adapter_model.safetensors` và `adapter_config.json`. Đích kết quả phải mới để giữ lịch sử.

```bash
python evaluate_context.py --adapter /path/to/gemma-4-e4b/adapter --out /kaggle/working/context-results
```

Đọc `quality.json` để so tỷ lệ đủ đoạn, tương đồng với bản dịch tham chiếu và lỗi xưng hô trên val. Dùng `translations.jsonl` để so từng cặp cùng chương và đoạn bắt đầu ở chương mới. Chạy greedy, batch 1, trần 1.024 token sinh, dùng lại đúng các prompt trùng nhau. Không so trực tiếp với kết quả lần huấn luyện cũ có cách giải mã và tập val khác.

## QA xưng hô

Với Excel đã gán nhãn, dùng `steps/step6c_qa_pronouns.py --xlsx ... --seed ... --out ...` để kiểm tra bản VI tham chiếu. Báo cáo có vị trí chương và đoạn, quy tắc đang dùng, câu EN, câu VI, cảnh báo theo từ và nghi vấn đảo vai. Trong QA bản dịch theo chunk, nghi vấn đảo vai là cờ mềm cần người đọc xác nhận.

Cách kiểm tra vai dựa trên dấu hiệu EN và VI, chẳng hạn chủ ngữ ở đầu câu hoặc cấu trúc “khiến … thấy”. Trình kiểm tra bỏ phần lời dẫn quanh lời trích và bỏ lượt có nhiều câu trích khi một nhãn chưa đủ để gán người nói. Các câu đổi cấu trúc hoặc gộp lời có thể cần đọc tay. Cảnh báo trên bản tham chiếu đi riêng để đối chiếu nhãn và seed.

Chấm lại bản dịch Kaggle bằng [rescore_pronouns.py](experiments/rescore_pronouns.py). Dùng `--result` trỏ vào ZIP kết quả, `--pack` trỏ vào thư mục bộ thử nghiệm đã giải nén và `--out` trỏ vào tệp JSON mới. Tệp JSON giữ riêng `pron_bad`, `pron_review` và `reference_pron_review` cho từng chunk val.

## Xuất riêng và kiểm tra

Chạy từ thư mục gốc repo. Trỏ `$tok` tới tokenizer Gemma-4-E4B trên máy. Dùng `recent` cho mốc so sánh đã chọn, hoặc `diverse` để thử giảm lặp ở ví dụ của mẫu train không nhãn.

```powershell
$S1 = 'src/STAGE1_PREPARE_DATA_TRAIN/stage1.py'
$tok = (Resolve-Path 'output/stage1-tools/gemma4-e4b-6f10b2aa').Path
$reports = 'output/stage1/export-preview'
python $S1 export --reports $reports --tokenizer $tok --max-seq 3072 --example-selection recent
python $S1 export --reports $reports --tokenizer $tok --max-seq 3072 --example-selection diverse

# Chọn mã của đúng lần xem trước có trạng thái READY
$id = '<mã lần xem trước>'
python $S1 resume --reports $reports --run $id --apply
python run_tests.py bundle
```

`diverse` chọn tối đa hai ví dụ từ các lượt thoại đã xác nhận trước chunk. Thứ tự luân phiên được xác định theo vị trí đoạn trong nhóm tối đa 24 ứng viên gần nhất cùng mức liên quan. Giữ cách chọn hiện tại cho train có nhãn và val. Hai lần xem trước dùng cùng nội dung đích và các thiết lập 36 đoạn gần, 32 dòng quy tắc.

Mở dashboard của lần xem trước và kiểm tra số mẫu, độ dài token tối đa, số mẫu phải rút ví dụ và cách chọn ví dụ. Kiểm tra đối chiếu bundle bằng lệnh cuối sau khi tự công bố. Khi chạy lại từ file nguồn, giữ `data/transfer_and_annotation/stage1_reviewed_paragraphs.json` cùng dữ liệu Stage 1 để dùng lại các chỉnh sửa đã khớp EN–VI.

`export` dùng dữ liệu SQL và mặc định `styles=both`. `--include-reviewed` cần [schema Stage 4](../../sql/stage4_review.sql). `--review-limit N` giới hạn chunk duyệt. Thiếu bảng thì dừng. Không lấy bản máy thay cho chương đang duyệt. Cấu hình val mặc định gồm 10, 32, 48, 58, 85. Bundle 2E dùng đúng năm chương này. Bundle cũ của `ch1-90-full-v1` có thêm 33. Khi so sánh cần khớp cấu hình và đầu vào. Nếu chưa cấu hình `--tokenizer` cho Gemma-4-E4B thì số token hiện **chưa đo**.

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

# 2.2. Ghi nối các mục hợp lệ vào seed_aux/review/characters.csv và seed_aux/review/glossary.csv (tự dùng lại cache từ bước 2.1, không gọi lại API)
python extract_seed.py `
  --en $Repo\data\source_en\chapter_1_100_en.txt `
  --vi $Repo\data\target_vi\chuong_1_100_vi.txt `
  --seed-dir $Repo\data\transfer_and_annotation\seed `
  --chapters 51-70 `
  --with-glossary --model gemini-3.1-flash-lite --apply
```

- **Việc cần làm sau khi chạy `--apply`:**
  1. Mở `seed_aux\review\characters.csv`: kiểm tra các dòng mới ở cuối, chỉnh lại `description` (1–2 câu về ngoại hình, phe phái, câu cửa miệng) để bước sau LLM nhận diện nhân vật chuẩn xác.
  2. Mở `seed_aux\review\glossary.csv`: kiểm tra các thuật ngữ mới ở cuối (xóa bớt chữ ở cột `note` nếu Gemini sinh ghi chú tiếng Anh dài dòng).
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

# 7.2. Ghi nối các dòng vừa xem trước vào cuối seed_aux\review\pronoun_rules.csv (cột confirmed để trống để bạn tự kiểm)
# Lưu ý: không cần truyền lại --xlsx hay gọi lại Gemini API vì script tự đọc từ seed_aux\cache\last_pronoun_suggestions.json
python suggest_pronoun_rules.py `
  --seed $Repo\data\transfer_and_annotation\seed `
  --apply
```

> **Cơ chế dùng lại kết quả xem trước:** Khi chạy bước `7.1` (có hoặc không có `--offline`), toàn bộ đề xuất được lưu ngay vào `seed_aux\cache\last_pronoun_suggestions.json`. Khi chạy lại kèm `--apply` (có thể bỏ gọn `--xlsx`), script nạp thẳng từ file JSON này để ghi vào `seed_aux/review/pronoun_rules.csv`, tuyệt đối không gọi lại Gemini API lần 2.

- **Mở `seed_aux\review\pronoun_rules.csv`:**
  - Kiểm tra các dòng mới được thêm ở cuối file (chỉnh lại `self`, `address`, `refer` nếu cần; xóa những dòng mà bạn không muốn tạo rule), rồi gõ **`Y`** vào cột **`confirmed`**.
- Chỉ đưa các dòng đã chốt sang CSV chính sau khi đối chiếu tên và nhãn cũ.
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

Bỏ `--no-db` để kiểm tra với SQL trong giao dịch thử. Chỉ thêm `--apply` khi bảng căn đoạn đúng. Xem `docs/STAGE1_UNLABELED_BATCH_RUNBOOK.md` nếu có tài liệu local. Tiếp tục bước xuất dữ liệu ở trên rồi chuyển sang [Stage 2](../STAGE2_FINE_TUNE_MODEL/README.md).
