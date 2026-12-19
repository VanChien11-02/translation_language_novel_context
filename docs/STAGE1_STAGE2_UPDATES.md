# Từ dữ liệu đã duyệt đến adapter dịch thử

| Mục tiêu | Hướng dẫn |
| --- | --- |
| Dữ liệu và seed | [Chuẩn bị Stage 1](STAGE1_PREPARE_DATA.md) · [Nhập theo đợt](STAGE1_UNLABELED_BATCH_RUNBOOK.md) |
| Chạy lệnh, duyệt Excel, tiếp tục lượt | [Sổ tay Stage 1](../src/STAGE1_PREPARE_DATA_TRAIN/STAGE1_RUNBOOK.md) |
| Quyết định về ngữ cảnh | [Quy tắc xưng hô](STAGE1_PRONOUN_AB.md) · [Vai hội thoại](STAGE1_DIALOGUE_AB.md) |
| Huấn luyện, checkpoint và xuất ZIP | [Sổ tay Stage 2](../src/STAGE2_FINE_TUNE_MODEL/STAGE2_RUNBOOK.md) |
| Chọn adapter | [Kết quả 2D và chốt 2E](STAGE2_FINETUNE.md) · [Phiên bản](../src/STAGE2_FINE_TUNE_MODEL/adapter_registry.json) |

## Dữ liệu đi qua các bước

```mermaid
flowchart TD
    source["EN, VI đã đọc và Excel lịch sử"] --> qa["Stage 1 · Căn đoạn và QA"]
    seed["Nhân vật, glossary, xưng hô và văn phong"] --> qa
    qa --> review["Dashboard và Excel"]
    review --> db["SQL sau khi duyệt"]
    db --> export["Xuất drive_bundle v2"]
    export --> check["Đối chiếu hash, tập mẫu và token"]
    check --> train["Stage 2 · Smoke, train hoặc resume"]
    train --> hub["Adapter, manifest và checkpoint riêng tư"]
    hub --> compare["Đánh giá theo cặp"]
    check --> compare
    compare --> decision["2E · Chọn ứng viên và mốc dự phòng"]
```

## Trách nhiệm của từng thư mục

- [Stage 1](../src/STAGE1_PREPARE_DATA_TRAIN/README.md) quản lý nguồn, seed, nhãn, SQL và lịch sử xuất. Lệnh chính là `stage1.py`. Phần vận hành nằm trong `pipeline/`, thuật toán theo bước nằm trong `steps/`.
- [Mã dùng chung](../src/shared/) định nghĩa prompt, chế độ đoạn và QA. Stage 2 đối chiếu các bản kèm bundle với gói mã trước khi nạp dữ liệu.
- [Stage 2](../src/STAGE2_FINE_TUNE_MODEL/README.md) quản lý kiểm tra đầu vào, huấn luyện, đánh giá và tích hợp Hub. Lệnh chính là `stage2.py`. Chỉ dùng `legacy_ctx/` khi tái hiện lệnh lịch sử.

## Bàn giao sau 2E

Ứng viên `stage2_full_recent_v1` dùng 2.959 mẫu, prompt A, tối đa 32 dòng quy tắc và ví dụ `recent`. Đối chứng `ch1-90-full-v1` giữ vai trò dự phòng. Lượt 2D chạy lại cả hai trên cùng tập val và cùng chương mới. Giữ riêng metadata lúc train và metadata lúc so sánh.

Trên máy đã có bundle, chạy `python run_tests.py stage1`, `python run_tests.py bundle` và `python run_tests.py offline` để kiểm tra. Mở `OPTIMIZATION.md` ở gốc dự án để tra lịch sử thay đổi.
