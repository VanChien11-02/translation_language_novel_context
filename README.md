# ContextTranslate

Dịch tiểu thuyết Anh → Việt theo ngữ cảnh. SQL Server lưu nhân vật, cách xưng hô và thuật ngữ. **Gemma-4-E4B** cùng LoRA adapter dịch từng nhóm đoạn trên GPU. Người đọc sửa và chốt từng chương trên máy local.

**Đã có adapter và muốn dịch chương mới?** Bắt đầu ở [Stage 3](src/STAGE3_TRANSLATE/STAGE3_HUONG_DAN.md). Nếu đã có bản dịch máy và muốn sửa, mở [Stage 4 qua Excel](src/REVIEW_TRANSLATION/STAGE4_EXCEL_QUICKSTART.md). Chỉ quay lại Stage 1–2 khi chuẩn bị dữ liệu hoặc huấn luyện.

## Bản đồ công việc

| Mục đích | Điểm bắt đầu | Đầu ra |
| --- | --- | --- |
| 1 · Chuẩn bị EN–VI | [Hướng dẫn Stage 1](src/STAGE1_PREPARE_DATA_TRAIN/STAGE1_RUNBOOK.md) · Dùng `stage1.py run` cho EN–VI, `replay` cho nhãn cũ. Mặc định xem trước. [Thiết kế](STAGE1_DESIGN.md) | SQL, train/val, `drive_bundle` và manifest |
| 2 · Huấn luyện và đánh giá | [Hướng dẫn Gemma-4-E4B](src/STAGE2_FINE_TUNE_MODEL/README.md) · Chạy trên GPU với bundle đã xuất | Adapter, `results.json` và kết quả val |
| 3 · Dịch chương | [Hướng dẫn Stage 3](src/STAGE3_TRANSLATE/STAGE3_HUONG_DAN.md) · Chương EN, SQL và adapter | Kết quả JSONL, `run_manifest.json`, bản đọc hoặc bản nháp SQL |
| 4 · Hiệu đính | [Excel](src/REVIEW_TRANSLATION/STAGE4_EXCEL_QUICKSTART.md) hoặc [TXT](src/REVIEW_TRANSLATION/STAGE4_REVIEW_RETRAIN.md) · Cần đúng run đã nhập SQL | Tiến độ, bản sửa, chương đã chốt |

```mermaid
flowchart LR
  A["EN + VI"] --> B["1 · Chuẩn bị"]
  B --> DB[(SQL Server)]
  B -->|drive_bundle| C["2 · Huấn luyện"]
  E["Chương EN"] --> F["3 · Nhập và kiểm tra"]
  F --> DB
  DB -->|ngữ cảnh| P["Xuất pending"]
  P --> G["GPU · Dịch"]
  C -->|adapter| G
  G --> R["JSONL + manifest"]
  R --> M["Ghép bản đọc"]
  R --> I["Nhập nháp SQL"]
  R --> Q["So với bản người nếu có"]
  I --> H["4 · Duyệt và chốt"]
  H -->|bản duyệt| DB
```

## Thiết lập và kiểm tra trên Windows

Chạy PowerShell từ gốc repo. Đã kiểm tra với Python 3.13.5. Nếu đã có `.venv`, bỏ qua dòng tạo môi trường.

```powershell
python -m venv .venv
$env:Path = (Resolve-Path .venv/Scripts).Path + ';' + $env:Path
python -m pip install -r requirements.txt
python run_tests.py
```

Lệnh cuối chạy các nhóm offline, không cần SQL Server, GPU hay dữ liệu truyện riêng. Xem [cách chạy từng nhóm, bundle và SQL](tests/README.md). Lệnh `python src/shared/sync_shared.py check` kiểm tra các bản sao mã dùng chung mà không ghi file.

- **SQL Server** · Làm theo [hướng dẫn tạo và kiểm tra DB](sql/README.md). Luồng chính đọc `CTX_CONN`. Các biến `SQL_*` trong `.env.example` dành cho lớp kết nối riêng trong `src/database`.
- **Dữ liệu và API** · Kiểm tra đường dẫn trong [stage1_config.json](src/STAGE1_PREPARE_DATA_TRAIN/stage1_config.json) trước khi chạy. Chỉ cấu hình khóa API cho bước gọi dịch vụ cần khóa. Giữ bí mật trong môi trường cục bộ.
- **GPU** · Chọn `--model gemma-4-e4b` và đúng adapter của nó. Các ví dụ Qwen3 hoặc Gemma 3 trong notebook phục vụ đối chiếu. Không chạy toàn bộ notebook liên tiếp.

## Dịch một chương khi đã có adapter

1. **Local** · Với chương chỉ có EN, chạy `s3_ingest.py` để xem trước, kiểm tra các đoạn bị loại rồi mới thêm `--apply`. Chạy `s3_report.py` và duyệt các quy tắc cần bổ sung.
2. **Local → GPU** · `s3_export_pending.py` xuất JSONL và manifest. Gửi cả thư mục. Nếu thay đổi nguồn, quy tắc hoặc glossary, xuất lại pending trước khi dịch.
3. **GPU → local** · `s3_translate.py` dịch với adapter và bundle phù hợp. Tải cả thư mục run về `output/`. Dùng thư mục mới khi đổi adapter, cấu hình hay ngữ cảnh.
4. **Chọn đầu ra** · `s3_merge.py` tạo bản đọc offline. `s3_import.py` xem trước thay đổi SQL, thêm `--apply` sau khi kiểm tra. `s3_compare.py` cần bản người trong DB. Ba thao tác dùng cùng kết quả.
5. **Duyệt** · Sau khi nhập nháp, chạy `stage4.py open`, tạo bảng bằng `s3_review_sheet.py`, xem trước bằng `s3_review_sync.py` rồi lưu theo [hướng dẫn Excel](src/REVIEW_TRANSLATION/STAGE4_EXCEL_QUICKSTART.md).

Ví dụ ghép lại run Gemma 4 có sẵn trên máy, không kết nối SQL. Cần hai thư mục dữ liệu tương ứng. Đổi `--out` nếu đã có bản ghép cần giữ.

```powershell
$pending = 'data/out/out_ch102_105'
$run = 'output/ch102-105-gemma-4-e4b-ch1-90-full-v1'
python src/STAGE3_TRANSLATE/s3_merge.py --pending $pending --translated $run --out data/merge/check_gemma4
```

## Tìm file ở đâu

| Thư mục | Vai trò |
| --- | --- |
| `src/` | Bốn stage, [mã dùng chung](src/shared/) và [tiện ích DB](src/database/). Xem [danh mục Stage 3](src/STAGE3_TRANSLATE/README.md) để phân biệt lệnh với thư viện. |
| `sql/`, `tests/` | Schema, migration, hướng dẫn kiểm thử và test cũ. Các test theo stage nằm cạnh mã nguồn. |
| `data/`, `input/` | Nguồn, seed, bộ train, pending, báo cáo và bản ghép. Git chỉ lưu một số file mẫu đã được theo dõi từ trước. |
| `output/` | Run Gemma 4 và file duyệt. `output/archive/` lưu kết quả hai model cũ. Đây là dữ liệu local. |
| `images/`, `docs/` | [Sơ đồ tổng thể](images/kien_truc_project.png) và [sơ đồ dịch](images/workflow_stage_3.png) dùng để tham khảo. Ghi chú và thử nghiệm trong `docs/` chỉ có trên máy local. |
| `temp/`, `graphify-out/` | Công cụ tạm và chỉ mục phân tích cục bộ. Không cần cho luồng dịch. |

## So lại model cũ

Trong `output/archive/`, mỗi thư mục `qwen3-4b/` và `gemma-3-4b/` giữ nguyên thư mục run trong `runs/` và bản đọc trong `merge/`. Báo cáo xưng hô nằm ở `comparison/report2.md`. Tra `index.csv` để tìm đường dẫn gốc và SHA-256. Có thể trỏ `--translated` thẳng tới thư mục run đã lưu. Chương 101 thiếu định danh run nên chỉ dùng bản đọc tham khảo.

Xem [nhật ký tối ưu](OPTIMIZATION.md) để biết phạm vi đã kiểm chứng, các phụ thuộc cũ và quyết định giữ file.
