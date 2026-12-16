# Stage 1 · Thiết kế chuẩn bị dữ liệu huấn luyện

**Đã duyệt · 16/12/2026 · Đang triển khai theo đợt**

Mốc đối chiếu [`2de1283`](https://github.com/VanChien11-02/translation_language_novel_context/commit/2de1283) · [Nhật ký tối ưu](OPTIMIZATION.md) · [Hướng dẫn đang dùng](src/STAGE1_PREPARE_DATA_TRAIN/STAGE1_RUNBOOK.md)

## 1. Quyết định chính

**Với chương mới, dùng phương án B.** Nhận cặp EN–VI có sẵn mà không yêu cầu gán nhãn thủ công, hoặc nhận bản dịch đã chốt từ Stage 4. Giữ toàn bộ nhãn và công cụ cũ để chạy lại từ đầu sau khi tối ưu. Một chương chỉ có EN cần đi qua Stage 3 và 4 trước khi có bản dịch đủ điều kiện huấn luyện.

| Đã thống nhất | Cách thể hiện trong thiết kế |
| --- | --- |
| Đổi tên thư mục | `src/PREPARE_DATA_TRAIN/` → `src/STAGE1_PREPARE_DATA_TRAIN/` (đã đổi). |
| Vận hành từng bước hoặc tự động | Cùng một bộ xử lý, cùng điều kiện kiểm tra. Chế độ tự động dừng ở việc cần con người quyết định. |
| HTML local và Excel | Một trang tổng quan để đọc. Chỉ mở Excel khi có nội dung cần sửa hoặc duyệt. |
| Giữ toàn bộ lịch sử | Mỗi lần chạy có mã riêng. Giữ cả lần thất bại, lần chạy thử và các phiên bản Excel đã nộp. |
| Seed do người dùng làm sạch | Giữ nguyên `data/transfer_and_annotation/seed/`. Công cụ chỉ đọc dữ liệu gốc và xuất đề xuất ra nơi khác. |
| Gemini và model dịch | Dùng Gemini khi chủ động yêu cầu gợi ý nhân vật, thuật ngữ hoặc quy tắc. Gemma-4-E4B là model chính. Giữ tương thích với Gemma-3-4B và Qwen3-4B. |
| Tổ chức mã | Đổi tên dần theo nhiệm vụ, gom test vào `tests/`, giữ khả năng gọi lại công cụ cũ trong quá trình chuyển đổi. |

**Các chi tiết còn ở mức đề xuất** gồm tên lệnh, cách đặt thư mục kết quả, ngưỡng cảnh báo và cách chọn tập train theo từng chế độ bên dưới. Xem cú pháp đang dùng trong [sổ tay](src/STAGE1_PREPARE_DATA_TRAIN/STAGE1_RUNBOOK.md).

## 2. Hai tình huống vận hành

### A. Chạy lại toàn dự án sau tối ưu

Mục tiêu là tái tạo dữ liệu từ nguồn và nhãn đã có, sau đó phân biệt ảnh hưởng của thay đổi mã với ảnh hưởng của việc làm sạch seed.

1. Kiểm kê workbook, nguồn EN–VI, seed, danh sách chương val, phiên bản prompt và bộ `drive_bundle` tham chiếu. Nếu thiếu đầu vào thì báo chính xác file còn thiếu trước khi ghi DB.
2. Đề xuất lưu một bản sao riêng của seed cũ **trước lần chỉnh sửa đầu tiên** và một bản seed sạch sau khi người dùng chốt. Cả hai có danh sách file và mã băm SHA-256. Đã sao lưu seed ban đầu trong đợt 1A. Nếu không còn seed cũ, ghi rõ giới hạn khi so sánh.
3. Dùng DB chạy lại độc lập, kiểm tra đúng tên DB và schema. Không xóa hay đặt lại DB chính. Chú ý [script tạo DB](sql/ContextTranslate_full.sql) hiện tự chọn `ContextTranslate`, cần chuẩn bị đúng đích trước khi chạy lại.
4. Nạp nhãn cũ trước. Sau đó nhập EN–VI chưa gán nhãn ở các chương còn lại. Nếu hai nguồn cùng chứa một chương có nhãn, bảo vệ nhãn và báo phần trùng. Không dùng giá trị dự đoán thay cho nhãn cũ.
5. Nếu cần phục dựng kết quả Stage 4, kiểm tra liên kết với bản dịch, run, phiên bản model và ID đoạn. Nhãn cũ trong Excel không thay thế lịch sử duyệt. Không gắn bản sửa vào ID mới chỉ vì trùng số chương.
6. Xuất ra thư mục riêng. Đầu tiên so mã cũ và mới với **cùng đầu vào**. Sau đó giữ nguyên mã mới, chỉ thay bộ seed để xem những thay đổi có chủ đích. Không dùng chênh lệch do seed sạch để kết luận mã bị lỗi.

### B. Bổ sung chương mới hằng ngày

```mermaid
flowchart TD
    A["EN và VI có sẵn"] --> B["Kiểm tra nguồn và căn đoạn"]
    B --> C{"Có mục cần duyệt?"}
    C -->|Có| D["Excel của lần chạy"]
    D --> E["Đọc lại và kiểm tra bản sửa"]
    E --> C
    C -->|Không| F["Xem trước kế hoạch nhập"]
    F -->|Cho phép ghi| G["SQL Server"]
    H["Chỉ có EN"] --> I["Stage 3 dịch"]
    I --> J["Stage 4 duyệt và chốt"]
    J --> G
    G --> K["Chọn dữ liệu đủ điều kiện và tách val"]
    K --> L["Chia chunk, dựng ngữ cảnh và kiểm tra rò rỉ"]
    L --> M["Xuất bundle cho Stage 2"]
    B -.-> N["Dashboard của lần chạy"]
    F -.-> N
    L -.-> N
```

**Không nhãn** nghĩa là không phải điền thủ công người nói, người nghe hoặc trạng thái cho mọi đoạn. Vẫn cần bản dịch đích, căn đoạn hợp lệ và kiểm tra chất lượng. Việc thiếu người nói ở đoạn không nhãn tự nó không chặn nhập.

## 3. Dữ liệu phải giữ để chạy lại

Đã kiểm tra chỉ đọc 5 workbook trong [cấu hình hiện tại](src/STAGE1_PREPARE_DATA_TRAIN/stage1_config.json). Bảng dưới đếm các dòng có cặp `chapter` và `para`, chưa xác nhận tính đúng đắn của từng nhãn.

| Đường dẫn từ gốc repo | Chương | Số đoạn | Git hiện tại |
| --- | --- | ---: | --- |
| `data/transfer_and_annotation/annotation_sheet_annotated.xlsx` | 1, 2 | 277 | Có theo dõi |
| `data/chapters_3_4/out/annotation_sheet.xlsx` | 3, 4 | 471 | Chỉ ở máy local |
| `data/chapters_5_10/out/annotation_sheet.xlsx` | 5–10 | 1.413 | Chỉ ở máy local |
| `data/chapters_32_and_48/out/annotation_sheet.xlsx` | 32, 48 | 429 | Chỉ ở máy local |
| `data/chapters_58_and_85/out/annotation_sheet.xlsx` | 58, 85 | 412 | Chỉ ở máy local |
| **Tổng** | **14 chương** | **3.002** | **0 cặp khóa trùng** |

- Cố định val ban đầu ở các chương **10, 32, 48, 58, 85**. Năm chương này có 1.029 đoạn trong workbook. 1.973 đoạn có nhãn còn lại nằm ngoài val. Đây là số đoạn nguồn, số mẫu train sẽ phụ thuộc vào cách chia chunk và bộ lọc.
- Một bản clone không đủ để dựng lại bộ dữ liệu. Đề xuất sao lưu riêng cả năm workbook, nguồn EN–VI, seed và bundle tham chiếu. Không tự đưa dữ liệu truyện lên Git. Không đổi chỗ các workbook khi đổi tên thư mục mã nguồn.
- Chế độ **chạy lại** giữ `styles=both`, `scope=chapter` và cấu hình tham chiếu khi so sánh. Chế độ **bổ sung** tạo mẫu mới theo kiểu `unlabeled`. Dữ liệu đã gán nhãn vẫn được lưu và có thể tham gia huấn luyện lại theo cấu hình. Không âm thầm thay đổi tỷ lệ mẫu lịch sử.
- Cả hai chế độ giữ `val.jsonl` và `val_labeled.jsonl`. Loại chương val khỏi train, ví dụ truy hồi dùng trong train và dữ liệu hiệu đính đưa vào train. Kiểm tra theo sách, chương và đoạn trước khi công bố bundle.

### Seed đang được làm sạch

| Nhóm | Xử lý đề xuất |
| --- | --- |
| `characters.csv`, `glossary.csv`, `pronoun_rules.csv`, `style_guide.txt` | Đầu vào chính. Kiểm tra định dạng, khóa trùng, tham chiếu nhân vật và xung đột quy tắc. Ghi mã băm vào thông tin lần chạy. |
| `*_review.csv` | Đề xuất cũ còn chờ xử lý. Giữ lại, không tự ghép vào bộ chính. |
| `*.bak` | Bản sao cũ. Giữ nguyên, không quét như đầu vào. |
| Đề xuất mới từ Gemini | Chỉ sinh khi được chọn. Đưa vào workbook của lần chạy. Người dùng quyết định thay đổi bộ seed gốc. |

Nếu seed đổi trong lúc đang duyệt, đánh dấu kết quả phụ thuộc đã cũ và yêu cầu kiểm tra lại trước khi ghi. Khi đổi tên nhân vật, đối chiếu cả tên trong nhãn cũ và quy tắc xưng hô. Báo tên chưa ánh xạ thay vì tự tạo nhân vật trùng. Người dùng có thể làm sạch seed độc lập với việc duyệt tài liệu này.

## 4. Trải nghiệm báo cáo

**Mỗi lượt chạy chỉ cần xem terminal, mở một dashboard khi có vấn đề và sửa một workbook nếu cần.** Không buộc người dùng lần tìm các báo cáo theo từng script.

### Màn hình chính đề xuất

```text
Stage 1  /  Blue Archive  /  Chương 106–115           CHỜ DUYỆT
Chạy thử  ·  Chưa ghi SQL  ·  Chưa xuất bundle        [Lịch sử]

Cần xử lý  2      Cảnh báo  1       Đã kiểm tra  10 chương
Nguồn ✓    Căn đoạn !    Kiểm tra lại —    Nhập DB —    Xuất —

Chương   Đoạn   Vấn đề                   Việc tiếp theo
108      45     Có EN nhưng thiếu VI      Kiểm tra bản gốc trong Excel
110      72     Hai cách ghép khả dĩ      Chọn cặp đoạn trong Excel

[Đường dẫn kết quả]    [Tải Excel cần duyệt]   [Xem chi tiết]
```

*Số liệu minh họa.* Trang mặc định hiển thị các mục cần hành động trước, sau đó mới đến thống kê. Có bộ lọc theo chương, bước, mức độ và trạng thái. Mỗi vấn đề hiển thị lý do, đoạn liên quan và cách xử lý. Phân biệt mục đã xử lý, đang chờ và chưa chạy.

| Mức | Ví dụ | Quyết định |
| --- | --- | --- |
| `ERROR` | Thiếu chương nguồn, trùng khóa khác nội dung, rò dữ liệu val | Chặn thao tác bị ảnh hưởng. Nêu cách sửa và lệnh kiểm tra lại. |
| `REVIEW` | Căn đoạn không chắc chắn, đề xuất sửa cần con người | Dừng trước khi ghi phần liên quan. Đưa vào Excel. |
| `WARNING` | Thuật ngữ chưa có trong glossary | Hiển thị tóm tắt. Cho phép tiếp tục nếu không vi phạm điều kiện bắt buộc. |
| `INFO` | Thiếu speaker ở dữ liệu không nhãn | Chỉ thống kê, không tạo hàng nghìn dòng phải duyệt. |
| `PASS` | Bước đã đạt | Thu gọn mặc định. |

Ngưỡng rủi ro căn đoạn ban đầu kế thừa bộ lọc hiện hành. Chỉ đổi ngưỡng sau khi đo trên dữ liệu cũ. Nếu không đo được số token Gemma-4, hiển thị **chưa đo**, không báo đạt giả.

### Excel và cách tiếp tục sau khi sửa

- Chỉ sinh `review.xlsx` khi có mục cần thao tác. Dùng các sheet cần thiết trong số `Căn đoạn`, `Nhân vật`, `Thuật ngữ` và `Xưng hô`. Không tạo lại workbook gán nhãn đầy đủ cho mỗi chương mới.
- Mỗi dòng có mã vấn đề, chương, đoạn, trích đoạn EN–VI, lý do, quyết định, giá trị sửa và ghi chú. Khóa nhận dạng gồm mã lần chạy, ID vấn đề và mã băm nguồn. Phân biệt rõ ô được sửa với ô tham chiếu.
- HTML local đọc được qua `file://`, không cần server hay CDN. Trang tĩnh hiển thị kết quả và đường dẫn tới Excel. Nếu trình duyệt tải xuống một bản sao, lệnh tiếp tục nhận chính xác đường dẫn bản đã sửa. HTML không tự ghi file hoặc SQL.
- Trước khi nhập lại, kiểm tra đúng lần chạy, đúng nguồn và không trùng ID. Giữ bản đã nộp, hiển thị chênh lệch và chạy lại kiểm tra. Nếu còn vấn đề thì tạo phiên bản kế tiếp, không ghi đè bản đang sửa.
- Không đưa khóa API, chuỗi kết nối hay toàn bộ nội dung truyện vào log. Hiển thị nội dung nguồn dưới dạng văn bản, không thực thi HTML hoặc công thức Excel từ dữ liệu truyện.

## 5. Lệnh và lịch sử chạy

**Cú pháp minh họa sau khi triển khai**, chạy từ gốc repo. Chế độ tự động gọi cùng các bước với chế độ từng lệnh. Ví dụ bên dưới dùng mã minh họa `R001` cho lần chạy và đường dẫn cấu hình mẫu `data/stage1/replay.json`.

```powershell
$S1 = 'src/STAGE1_PREPARE_DATA_TRAIN/stage1.py'

# Chạy từng bước với cặp EN–VI theo cấu hình
python $S1 check --chapters 106-115
python $S1 align --chapters 106-115
python $S1 qa --chapters 106-115
python $S1 ingest --chapters 106-115

# Hoặc tự chạy đến điểm cần quyết định
python $S1 run --chapters 106-115
python $S1 resume --run R001 --review output/stage1/runs/R001/review.xlsx
python $S1 resume --run R001 --apply

# Chạy lại lịch sử hoặc xuất dữ liệu đã chốt
python $S1 replay --config 'data/stage1/replay.json'
python $S1 export --include-reviewed
```

- **Mặc định xem trước.** Được ghi báo cáo cục bộ. Không thay seed, workbook nguồn, dữ liệu SQL hoặc bundle đang dùng. `--apply` ghi đúng kế hoạch đã kiểm tra khi đầu vào còn khớp. Không tự bật cờ ghi sau khi tiếp tục. Chạy lại cùng dữ liệu không nhân đôi bản ghi.
- **Chạy tự động.** Dừng khi cần người duyệt, khi thiếu dữ liệu bắt buộc hoặc trước khi ghi nếu chưa chọn `--apply`. Nếu vừa đề xuất nhập dữ liệu chưa ghi, báo rõ export đang chờ nhập. Không báo đã kiểm tra bundle mới dựa trên DB cũ.
- **Lệnh cũ.** Trước đợt 1D, `stage1.py prepare` ghi thật khi thiếu `--dry-run`, trong khi `step13_ingest.py` cần `--apply`. Từ đợt 1D, CLI chính yêu cầu `--apply` và cảnh báo khi gọi lệnh cũ.

```text
output/stage1/
├── dashboard.html                 Trang mở đầu và danh sách lịch sử
└── runs/<run_id>/
    ├── dashboard.html             Kết quả của lần chạy
    ├── result.json                Nguồn, mã băm, bước, thống kê, vấn đề và trạng thái
    ├── execution.log              Chi tiết kỹ thuật
    ├── review.xlsx                Chỉ khi cần duyệt
    ├── revisions/                 Các lần nộp, tiếp tục và báo cáo trước đó
    └── details/                   Báo cáo chuyên sâu khi cần
```

Giữ mọi lượt chạy, kể cả lần lỗi. Mỗi lần tiếp tục tạo một phiên bản và giữ trạng thái cũ. Nếu tạo báo cáo thất bại, không thay trang gần nhất bằng kết quả dở dang. Không tự dọn lịch sử. `output/` bị Git bỏ qua, nên lưu lịch sử trên máy không thay thế sao lưu.

Bundle đã xác minh vẫn có điểm nhận quen thuộc `data/export/drive_bundle/` cho Stage 2. Tạo bản theo phiên bản trước khi công bố, giữ bản trước đó để khôi phục. Không đưa báo cáo HTML, Excel hoặc nhật ký vào gói huấn luyện.

## 6. Quy tắc phối hợp Stage 2–4

- **Stage 2.** Giữ cấu trúc bundle gồm `train.jsonl`, `val.jsonl`, `val_labeled.jsonl`, `manifest.json` và bốn module `prompt_template.py`, `para_mode.py`, `pronoun_qa.py`, `train_utils.py`. So khớp hash template. Đo token theo cách dựng prompt của đúng họ model. Không lấy số đo Qwen làm giới hạn Gemma-4-E4B.
- **Stage 3.** Giữ tương thích chunking, ngữ cảnh, quy tắc xưng hô và định danh run. Đổi seed ảnh hưởng đến ngữ cảnh thì xuất pending mới. Không dùng lại pending cũ như thể nó đã nhận seed sạch.
- **Stage 4.** [Mã xuất hiện tại](src/STAGE1_PREPARE_DATA_TRAIN/steps/step12_export.py) có `--include-reviewed` và `--review-limit`. Đưa chức năng này lên CLI chính. Với chương thuộc quy trình duyệt, chỉ nhận bản đã chốt, đúng run, có đủ đoạn hợp lệ. Chưa chốt thì loại khỏi train, không quay về bản máy. Không ghép đồng thời bản gốc và bản sửa của cùng chunk vào train.
- **Phụ thuộc SQL.** Ở lần kiểm kê DB gần nhất, DB chính chưa có `ChapterReviewProgress` và `ChapterReviewParagraphs`. Khi yêu cầu lấy bản duyệt, thiếu bảng thì dừng và chỉ tới [migration Stage 4](sql/stage4_review.sql). Vẫn cho kiểm tra dữ liệu EN–VI độc lập. Thiết kế không tự chạy migration.

## 7. File giữ, thay đổi và chuyển dần

| Nhóm hiện tại | Quyết định khi triển khai |
| --- | --- |
| `stage1.py`, `stage1_config.json` | Giữ một CLI chính. Thay đường dẫn tuyệt đối bằng đường dẫn tính từ repo. Tham số lệnh ưu tiên hơn cấu hình. Tách cấu hình chạy lại khỏi mặc định hằng ngày. |
| `check_chapter_files.py`, `slice_chapters.py`, `align_clean.py` | Giữ xử lý nguồn và căn chỉnh. Tách phần sinh báo cáo khỏi xử lý dữ liệu. |
| `auto_label.py`, `step1_read_excel.py`, `step3_import_db.py` | Giữ để đọc, kiểm tra, tái nhập nhãn cũ. Không gọi gán nhãn AI trong luồng B mặc định. Tách bộ gọi Gemini mà Stage 3 còn dùng. |
| `extract_seed.py`, `suggest_pronoun_rules.py`, `step4_seed_lookup.py`, `step5_pronoun_rules.py` | Giữ. Phân biệt đề xuất, kiểm duyệt và nạp seed đã chốt. |
| `step2_check_db.py`, `step6_resolve_rules.py`, `step7_chunking.py`, `step8_scenes.py`, `step9_context.py`, `step10_unlabeled.py`, `step11_prev_examples.py` | Giữ nghiệp vụ. Kiểm tra schema theo thao tác. Chuyển dần logic thật sự dùng chung sang `src/database/` hoặc `src/shared/` sau khi kiểm tra nơi gọi. |
| `step6b_show_missing.py`, `step6c_qa_pronouns.py`, `step10b_rule_coverage.py`, `step10c_rule_variants.py` | Tách chẩn đoán thường ngày khỏi thí nghiệm. Đưa kết quả cần hành động lên dashboard. Giữ cách chạy phân tích sâu. |
| `step12_export.py`, `step13_ingest.py` | Hai phần chính của luồng mới. Giữ API đang dùng, lần lượt tách xuất bundle và nhập dữ liệu không nhãn. |
| `legacy/`, tài liệu, workbook, dữ liệu cũ | Không xóa. `legacy/` hiện chỉ có ở local. Kiểm kê trước khi đổi thư mục cha và xác minh lại sau khi chuyển. |
| Các test theo stage | Chuyển dần sang `tests/stage1/`, giữ khả năng gọi `python run_tests.py stage1`. Đối chiếu danh sách bài test trước và sau. |

**Đổi tên thư mục là một đợt riêng.** Cập nhật import, đường dẫn tương đối, CLI, cấu hình IDE, test runner, tài liệu và nơi đóng gói notebook. Graphify xác nhận `s3_ingest.py` trực tiếp dùng `step13_ingest.py` và `s3_export_pending.py` dùng `step9_context.py`. Kiểm tra cả đường dẫn gọi bằng chuỗi và các file local. Không đổi đồng thời tên module, logic căn đoạn và định dạng bundle.

## 8. Thứ tự triển khai và nghiệm thu

| Đợt | Thay đổi | Bằng chứng cần có trước khi đi tiếp |
| --- | --- | --- |
| 1A | Chốt dữ liệu đối chiếu, kiểm kê đầu vào và nơi gọi | 5 workbook, 3.002 khóa, 0 trùng. Ghi nhận bộ seed nào đã sẵn sàng và đầu vào còn thiếu. |
| 1B | Đổi thư mục và cấu hình đường dẫn | Chạy được từ thư mục khác. Không mất file local. Các stage phụ thuộc và test runner vẫn hoạt động. |
| 1C | Chuẩn hóa kết quả từng bước, HTML, Excel và lịch sử | Có thử nghiệm với lượt sạch, lượt lỗi và lượt cần sửa. Mở HTML khi không có mạng. Từ chối workbook sai run, không mất bản sửa. |
| 1D | Nối CLI từng bước với tự động và chạy lại | Cùng đầu vào cho cùng kế hoạch. Xem trước không ghi dữ liệu chính. Lặp lại không nhân đôi. Kiểm tra dừng và tiếp tục khi seed đổi. |
| 1E | Tích hợp bản duyệt và đo token Gemma-4 | Không lẫn val, không dùng bản nháp, không bỏ qua migration thiếu. So bộ xuất cùng đầu vào, xác nhận Stage 2 đọc được và Stage 3 dựng được pending. |
| 1F | Đổi tên module, gom test và tài liệu | So danh sách test, chạy lại các nhóm bị ảnh hưởng và kiểm thử tích hợp trên DB riêng. Đánh giá từng file trước khi đưa ra đề xuất loại bỏ. |

Mỗi đợt cập nhật [OPTIMIZATION.md](OPTIMIZATION.md) với phạm vi, kết quả trước/sau, phần chưa kiểm chứng và cách hoàn tác. Theo dõi kết quả kiểm chứng và giới hạn trong nhật ký.
