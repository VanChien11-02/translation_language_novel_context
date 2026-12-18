# Stage 1 · Chuẩn bị dữ liệu

Bắt đầu với [sổ tay vận hành](STAGE1_RUNBOOK.md). Lệnh mặc định chỉ xem trước. Đọc `output/stage1/dashboard.html` trước khi quyết định ghi SQL hoặc xuất bundle.

| Việc cần làm | Bắt đầu ở đâu |
| --- | --- |
| Chạy quy trình, xem cấu hình | [stage1.py](stage1.py) · [stage1_config.json](stage1_config.json) |
| So sánh 5 phương án bằng Gemma-4-E4B | [Notebook Kaggle](experiments/gemma4_context.ipynb) · [Hướng dẫn](experiments/README.md) |
| Theo dõi từng bước, SQL, seed, Excel, dashboard | [pipeline/workflow.py](pipeline/workflow.py) |
| Kiểm tra thuật toán chia chunk, chọn quy tắc và xuất dữ liệu | [steps/](steps/) |
| Tra cứu công cụ gán nhãn cũ | [Hướng dẫn AI](docs/AI_SEED_AND_LABEL_GUIDE.md) · [Tài liệu lịch sử](docs/HISTORICAL_GUIDE.md) |
| Tra cứu mã trước khi tổ chức lại | [legacy/](legacy/) |

Các lệnh sau chạy từ gốc repo.

```powershell
$S1 = 'src/STAGE1_PREPARE_DATA_TRAIN/stage1.py'
python $S1 --help
python $S1 audit-seed
python $S1 replay --no-db
python run_tests.py stage1
```

Các công cụ độc lập `check_chapter_files.py`, `slice_chapters.py`, `align_clean.py`, `auto_label.py`, `extract_seed.py` và `suggest_pronoun_rules.py` vẫn ở gốc Stage 1 để giữ lệnh cũ. `seed_layout.py` dùng chung với Stage 3. Dữ liệu truyện, bản sao và kết quả cục bộ nằm ngoài thư mục mã nguồn.

## Duyệt nhân vật trước khi nhập

Giữ khóa `name` của người nói, người nghe và nhóm trong Excel và quy tắc. Dùng hồ sơ game để đối chiếu trường, câu lạc bộ và họ tên. Ưu tiên lời thoại và hành động trong truyện khi phân biệt hai nhân vật cùng tên. Đưa tên chỉ xuất hiện trong phép so sánh vào `seed_aux/review/` kèm chương và lý do.

Chạy `python src/STAGE1_PREPARE_DATA_TRAIN/stage1.py audit-seed` từ gốc dự án để xem tên thiếu và khác biệt SQL. Bước 4 chỉ thêm hoặc cập nhật. Đưa một tên hay bí danh ra khỏi CSV không vô hiệu hóa bản ghi SQL cũ. Kiểm tra các liên kết trước khi đồng bộ.

Bước 8 đã nghỉ. Stage 1 dùng trực tiếp `SceneBreak` để chia chunk có nhãn và `SceneState` để chọn quy tắc. Không cần cung cấp tệp mô tả cảnh. Khối `<scene>` rỗng trong mẫu v2 giữ tương thích với adapter đã huấn luyện.

## Kiểm tra người nói và người nghe

Chạy từ gốc dự án. Lệnh đầu đối chiếu 5 Excel với SQL. Lệnh thứ hai kiểm tra bản dịch theo cặp EN và VI. Cả hai đều chỉ đọc dữ liệu nguồn.

~~~powershell
$stage = 'src/STAGE1_PREPARE_DATA_TRAIN'
python "$stage/stage1.py" audit-seed
python "$stage/stage1.py" qa --chapters 106-107,109-110 --en data/source_en/chapter_106_110_en.txt --vi data/target_vi/chuong_106_110_vi.txt --no-db
~~~

- Xem số gợi ý trong dashboard. Mở trang Xưng hô trong Excel của audit-seed để đọc các đoạn mơ hồ, khác nhãn và đổi đại từ. Đối chiếu với các lượt trước khi sửa thủ công. Workbook audit dùng để đọc, không nhập thay đổi qua resume.
- Trong auto_label, hai lượt gán nhãn nhận cùng gợi ý từ câu EN. Dấu ? là vai chưa rõ. Mâu thuẫn giữa gợi ý và dự đoán được đánh dấu để duyệt. Cột nhãn đã xác nhận vẫn được giữ riêng.
- Bước 6c nhận --xlsx hoặc --en và --vi. Với Excel có nhãn, có thể dùng --qa-pairs data/transfer_and_annotation/seed_aux/review/pronoun_qa_pairs.csv để đối chiếu các ngoại lệ riêng theo đoạn. Chỉ áp dụng tệp này cho bản dịch tương ứng.
- Stage 3 dùng dialogue_qa.py trong src/shared. Khi chuyển lên máy khác, cập nhật cả src/shared và src/STAGE3_TRANSLATE. Cờ dialogue_review lưu lý do trong details và không buộc dịch lại. Phiên bản QA là 3. Prompt dịch không thêm nhãn suy đoán.
- Bộ kiểm tra chỉ theo dõi các lượt có đủ bằng chứng trong tối đa 5 đoạn. So sánh trong từng chương ở Stage 1 và trong từng chunk ở Stage 3. Khi thay cảnh, thiếu đoạn, đổi trạng thái hoặc gặp nhiều người nghe, kiểm tra chéo giữa lượt bị giới hạn. Một số đoạn không có tên, chủ ngữ bị lược hoặc bị ngắt giữa hai chunk vẫn cần đọc tay.
