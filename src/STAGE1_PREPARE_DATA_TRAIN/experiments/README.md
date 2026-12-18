# So sánh ngữ cảnh Gemma-4-E4B trên Kaggle

Dùng [gemma4_context.ipynb](gemma4_context.ipynb) cùng gói `output/stage1/context/20261217T023846Z-49a00904.zip` đã đo tại máy. Gói chứa dữ liệu truyện và nhãn riêng tư. Chỉ dùng dataset và notebook riêng tư. Không đưa token vào mã hoặc upload trọng số từ máy.

1. Import notebook vào Kaggle, chọn GPU, bật Internet.
2. Dùng **Add Input** để gắn dataset tạo từ ZIP. Có thể để Kaggle giải nén. Không cần gắn thêm `novel-bundle`.
3. Thêm secret `HF_TOKEN` có quyền đọc `vchiendev/novel-adapters`. Bật quyền dùng secret cho notebook.
4. Chạy **Run All**. Mặc định chạy đủ 5 phương án. Nếu muốn kiểm tra môi trường trước, đặt `SMOKE_ONLY = True` rồi mở phiên mới với `False` khi chạy thật.
5. Tải `stage1-results.zip` về và giữ riêng từng lượt chạy. Tệp `stage1-progress.zip` chỉ dùng khi cần tiếp tục trong phiên khác. Có thể thêm checkpoint vào Input rồi đặt `RESUME_ZIP` tới tệp ZIP hoặc thư mục chứa `progress.json`.

Notebook kiểm tra SHA-256 của dữ liệu và code trước khi import, tìm đúng trọng số theo SHA-256, kiểm tra cấu hình LoRA và ghi lại commit Hub. Nếu không tìm thấy, hãy kiểm tra quyền đọc, repo và revision. Giữ nguyên các kiểm tra này để kết quả có thể so sánh.

| Tệp trong kết quả | Cách đọc |
|---|---|
| `metadata.json` | Model, adapter, phiên bản phần mềm, GPU và tham số sinh |
| `summary.csv` | 5 phương án × 2 tập, token, độ đủ đoạn và số lần chạm giới hạn sinh |
| `quality.json` | Kết quả tự động trên 76 chunk val mỗi phương án |
| `paired.csv` | 520 cặp. So `near32/40/48` với `chapter32`, so `alias32` với `near32` |
| `translations.jsonl` | 650 lượt, có nội dung nguồn, bản dịch và chi tiết lỗi để đọc lại |

Chương 106–110 chỉ đối chiếu nội dung và cấu trúc. Mẫu số lỗi xưng hô trên val phụ thuộc số đoạn nhận diện được sau khi parse. Khi đánh giá cần xem cả số câu được kiểm tra và số đoạn thiếu.

## Các tệp khác

- [compare_context.py](compare_context.py) dựng một bộ đo mới từ SQL và EN theo [sổ tay](../STAGE1_RUNBOOK.md). Mỗi lần có thư mục riêng. Notebook đã cố định bộ đầu vào nêu trên để tái lập phép thử. Nếu thay dữ liệu cần đối chiếu lại dấu vân tay của bộ mới.
- [evaluate_context.py](evaluate_context.py) là trình chạy dòng lệnh được sao chép vào gói xuất cho môi trường đã có adapter cục bộ. Notebook tự nạp adapter qua Hugging Face.

## Thử cặp xưng hô trên Gemma-4-E4B

Dùng [gemma4_pronoun_ab.ipynb](gemma4_pronoun_ab.ipynb) cùng gói riêng tư `output/stage1/pronoun-ab/gemma4-pronoun-ab.zip` trên Kaggle. Bật GPU, Internet và quyền đọc secret HF_TOKEN. Notebook kiểm tra mã SHA-256 của toàn bộ đầu vào và trọng số adapter. Chạy Run All và tải pronoun-ab-results.zip. Đọc blind.csv trước key.csv.

A dùng SQL hiện hành. B áp các quyết định trong pronoun_rules_B.csv lên bản sao trong bộ nhớ. Hai nhánh dùng cùng bộ chấm B và ngoại lệ QA theo đoạn. Trần 32 dòng và ngữ cảnh 36 đoạn được áp dụng giống nhau. Nhóm case gồm các đoạn minh họa dùng trong quá trình thiết kế. Cần đọc thủ công các đoạn này. Chỉ val có nhãn cho điểm tự động. Với bộ hiện tại, cả 54 chunk ở chương 106–110 có cùng prompt ở hai nhánh, nên dùng làm đối chứng. CHANGED_ONLY mặc định chạy các cặp khác đầu vào.

Từ gốc dự án, kiểm tra riêng một Excel hoặc dựng lại đầu vào với tên tệp mới bằng PowerShell.

~~~powershell
$s1 = 'src/STAGE1_PREPARE_DATA_TRAIN'
$data = 'data/transfer_and_annotation'
$review = "$data/seed_aux/review"
python "$s1/steps/step6c_qa_pronouns.py" --seed "$data/seed" --xlsx data/chapters_32_and_48/out/annotation_sheet.xlsx --rules "$review/pronoun_rules_B.csv" --qa-pairs "$review/pronoun_qa_pairs.csv"
python "$s1/experiments/compare_pronouns.py" --tokenizer output/stage1-tools/gemma4-e4b-6f10b2aa --adapter E:/kaggle_model/save/gemma-4-e4b/adapter --candidate "$review/pronoun_rules_B.csv" --qa-pairs "$review/pronoun_qa_pairs.csv" --en data/source_en/chapter_106_110_en.txt --vi data/target_vi/chuong_106_110_vi.txt --output output/stage1/pronoun-ab/rebuild.zip
~~~

Khi tự dựng lại với dữ liệu mới, đối chiếu PACK_HASH được in với notebook, cập nhật hằng này trên bản notebook dùng cho lần thử mới. Không nhập bản B vào SQL trước khi đọc kết quả so sánh.

## Thử nghiệm A/B · Gợi ý vai hội thoại

Dùng [gemma4_dialogue_ab.ipynb](gemma4_dialogue_ab.ipynb) và [gemma4-dialogue-ab.zip](../../../output/stage1/dialogue-ab/gemma4-dialogue-ab.zip). Hai tệp đi cùng nhau. Dataset chứa văn bản truyện và nhãn val, cần giữ riêng tư. Adapter lấy từ `vchiendev/novel-adapters` tại revision `b5da832cdbb2262bde07ef194f261e8d292c09c8`. Không cần bundle Stage 2.

1. Import notebook, gắn dataset Private tạo từ ZIP. Bật GPU, Internet và quyền đọc Kaggle Secret `HF_TOKEN`.
2. Mặc định chạy Run All để dịch 216 cặp khác prompt, gồm 60 val, 23 chương 106–110 và 133 minh họa. Dùng `SMOKE_ONLY=True` để kiểm tra môi trường với 3 cặp. Tắt chế độ thử để chạy chính thức.
3. Nếu bị ngắt, gắn lại `dialogue-ab-progress.zip` và đặt `RESUME_ZIP` tới tệp hoặc thư mục có progress.json. Giữ nguyên GPU, phiên bản phần mềm và tùy chọn chạy. Notebook kiểm tra metadata trước khi khôi phục.
4. Tải `dialogue-ab-results.zip` để phân tích. Khi cần chạy cả 98 cặp đối chứng, đặt `CHANGED_ONLY=False`. Hai nhánh giống hệt nhau chỉ được dịch một lần. Tệp kết quả khi đó là `dialogue-ab-full-results.zip`.

### Cách diễn giải

A dùng prompt không nhãn hiện tại với SQL đã đồng bộ. B thêm vai vào ô có sẵn trong mẫu v2 cho dòng speech. Ví dụ `Koharu>Hanako` là đủ hai vai, `Koharu` chỉ người nói, `?>Hanako` chỉ người nghe. Chỉ dùng dấu hiệu trực tiếp trong EN của chương như tên được gọi và lời dẫn. Loại gợi ý mâu thuẫn, đáp lời suy diễn và nối qua im lặng. Mức tin cậy là tiêu chí lọc theo dấu hiệu văn bản, chưa phải xác suất được hiệu chỉnh. Hai gợi ý 10:64 và 48:112 khác nhãn Excel được giữ để kiểm tra rủi ro. Không dùng đáp án để lọc gợi ý.

Cả hai giữ trần 32 dòng, ưu tiên 36 đoạn khi vượt trần, dùng cùng ví dụ, cùng cấu hình sinh. Val giữ lịch sử theo quy trình đánh giá. Nhóm new và case không có bản dịch trước trong prompt. Hai nhánh luôn được chấm bằng bản ghi không nhãn A và cùng nhãn tham chiếu val. Không dùng tên do B suy ra làm đáp án. Nhóm case từng được dùng khi thiết kế, tách riêng với val và new.

Đọc `blind.csv` trước `key.csv`. Đánh giá cả các dòng không được gợi ý trong cùng chunk. `by_role.csv` tách hai vai, chỉ người nói, chỉ người nghe và đoạn còn lại. `paragraphs.csv` chứa bằng chứng, đầu ra và các cảnh báo. So sánh theo cặp, kiểm tra số đoạn thực sự chấm được, lỗi cấu trúc, ngưỡng sinh và chi phí trong `paired.csv`, `summary.csv`. Cờ QA cần được đối chiếu bằng cách đọc bản dịch. Kết quả thử nghiệm chưa thay đổi prompt chính hoặc bundle huấn luyện.

### Dựng lại gói

Từ gốc dự án trên máy có SQL và tokenizer local, chọn đường dẫn ZIP mới. Cập nhật PACK_HASH ở bản sao notebook bằng giá trị script in ra nếu dữ liệu thay đổi.

~~~powershell
.venv/Scripts/python.exe -B src/STAGE1_PREPARE_DATA_TRAIN/experiments/compare_dialogue.py --tokenizer output/stage1-tools/gemma4-e4b-6f10b2aa --adapter E:/kaggle_model/save/gemma-4-e4b/adapter --qa-pairs data/transfer_and_annotation/seed_aux/review/pronoun_qa_pairs.csv --en data/source_en/chapter_106_110_en.txt --vi data/target_vi/chuong_106_110_vi.txt --output output/stage1/dialogue-ab/rebuild.zip
~~~
