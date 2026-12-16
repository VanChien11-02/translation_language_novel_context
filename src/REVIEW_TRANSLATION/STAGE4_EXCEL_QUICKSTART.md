# Stage 4 qua Excel

Ví dụ này dùng chương **104** của run `r2`. Cặp file Stage 3 trong repo đã được đối chiếu và có đủ **126 đoạn**.

**Luồng thao tác** — Mở chương → tạo Excel → sửa trong sheet `Đọc` → xem trước → lưu vào SQL Server → chốt chương.

Nếu muốn dùng một bảng Excel cho cả nhóm, xem [chạy nhiều chương trong một lượt](#chạy-nhiều-chương-trong-một-lượt).

## 1. Chuẩn bị trong PowerShell

Chạy các khối lệnh trong cùng một cửa sổ PowerShell để giữ các biến đường dẫn. Thêm `.venv` vào `PATH` để lệnh lưu do script đồng bộ gọi cũng dùng Python của repo.

```powershell
Set-Location 'E:\app\translation_language_novel_context'
$env:Path = (Resolve-Path '.\.venv\Scripts').Path + ';' + $env:Path

$Pending = 'data/out/out_ch104_105_r2/pending_chunks_ch104.jsonl'
$Translated = 'output/ch104-105_r2-gemma-4-e4b-ch1-90-full-v1/translated_chunks_ch104.jsonl'
$Workspace = 'data/review/blue-archive'
$Xlsx = 'output/review/doc_104_r2.xlsx'
```

Nếu run `r2` **đã được nhập vào SQL Server**, sang bước 2. Nếu chưa, lấy `ModelVersionId` của đúng adapter `r2` trong `dbo.ModelVersions`. File kết quả của chương 104 chưa khai báo ID này. Nếu SQL Server chưa có bảng review, chạy migration trên cùng database. [Lệnh import](../STAGE3_TRANSLATE/s3_import.py) · [Migration Stage 4](../../sql/stage4_review.sql)

```powershell
$ModelVersionId = Read-Host 'Nhập ModelVersionId của adapter r2'
python src/STAGE3_TRANSLATE/s3_import.py --pending $Pending --translated $Translated --model-version-id $ModelVersionId

# Chạy dòng này sau khi kiểm tra kết quả ở trên
python src/STAGE3_TRANSLATE/s3_import.py --pending $Pending --translated $Translated --model-version-id $ModelVersionId --apply
```

## 2. Mở chương và tạo Excel

```powershell
python src/REVIEW_TRANSLATION/stage4.py open --chapter 104 --pending $Pending --translated $Translated --workspace $Workspace
python src/STAGE3_TRANSLATE/s3_review_sheet.py --chapter 104 --runs "r2=$Translated" --out $Xlsx
Invoke-Item $Xlsx
```

Stage 4 tạo file review TXT và giữ bản máy trong file baseline để đối chiếu. Bảng Excel lấy **cùng file kết quả dịch**. Bạn đọc và sửa trong Excel, rồi để script cập nhật TXT ở bước 4. [Hướng dẫn Stage 4](STAGE4_REVIEW_RETRAIN.md)

## 3. Sửa trong sheet `Đọc`

Giữ nguyên các cột `Mã`, `Bản máy` và `Bản người`. Điền các cột màu xanh bên phải.

| Bạn muốn làm gì | Điền trong Excel |
|---|---|
| Chấp nhận bản máy | Chọn `giữ bản máy`. |
| Dùng bản dịch người | Chọn `giữ bản người` nếu cột `Bản người` có nội dung. |
| Tự sửa lời dịch | Chọn `sửa tay`, rồi điền **cả đoạn đã sửa** vào `Bản final`. |
| Đánh dấu đoạn cần xem lại | Chọn `cần rule/glossary` để gắn cờ. |

Ví dụ với đoạn `104-61`, nếu sai xưng hô, chọn `sửa tay`, điền đoạn đã sửa vào `Bản final` và chọn `pronoun` ở `Loại lỗi`. Với đoạn còn phân vân khi chốt chương, dùng `cần rule/glossary` để giữ cờ. [Cách đọc quyết định trong Excel](s3_review_sync.py)

## 4. Xem trước và lưu tiến độ

Lưu file Excel rồi chạy lệnh xem trước. Terminal sẽ báo số đoạn đổi chữ, số cờ và các xung đột cần kiểm tra.

```powershell
python src/REVIEW_TRANSLATION/s3_review_sync.py --xlsx $Xlsx --chapter 104 --workspace $Workspace
```

Nếu đã đọc đến đoạn **61**, lưu tiến độ bằng lệnh dưới đây. Đổi `61` thành số đoạn bạn đã đọc tới. `--apply` đồng bộ vào TXT và `--run` gọi `stage4.py save` để lưu vào SQL Server.

```powershell
python src/REVIEW_TRANSLATION/s3_review_sync.py --xlsx $Xlsx --chapter 104 --workspace $Workspace --upto 61 --apply --run
```

## 5. Chốt chương

Khi đã đọc hết và lưu các sửa đổi mới nhất trong Excel, chốt ở đoạn cuối **126**. Terminal sẽ hiện `Chương 104 · done · mốc 126` kèm số revision.

```powershell
python src/REVIEW_TRANSLATION/s3_review_sync.py --xlsx $Xlsx --chapter 104 --workspace $Workspace --upto 126 --done --apply --run
```

Việc kiểm tra cho tài liệu này đã xác nhận cặp file đầu vào, 126 đoạn hợp lệ và khả năng đọc run của script Excel. Các lệnh ghi vào SQL Server chưa được chạy.

## Chạy nhiều chương trong một lượt

`s3_review_sheet.py` và `s3_review_sync.py` nhận dải như `--chapter 104-105`. `stage4.py open` và thao tác chốt vẫn làm việc theo từng chương. Hai vòng lặp PowerShell bên dưới gọi các lệnh đó cho cả nhóm.

Ví dụ dùng run `r2` của chương **104–105**. Cả hai chương phải được nhập vào SQL Server từ đúng run này trước khi mở. Nếu cần import, dùng lệnh ở bước 1 với `--pending $PendingDir --translated $RunDir` sau khi đặt các biến dưới đây. Hai thư mục này chứa đúng cặp chương 104–105. Dùng cùng workspace với lần mở trước nếu chương 104 đang được review.

### Mở cả nhóm và tạo một file Excel

```powershell
Set-Location 'E:\app\translation_language_novel_context'
$env:Path = (Resolve-Path '.\.venv\Scripts').Path + ';' + $env:Path

$Chapters = 104..105
$ChapterRange = "$($Chapters[0])-$($Chapters[-1])"
$PendingDir = 'data/out/out_ch104_105_r2'
$RunDir = 'output/ch104-105_r2-gemma-4-e4b-ch1-90-full-v1'
$Workspace = 'output/review/blue-archive'
$Xlsx = "output/review/doc_${ChapterRange}_r2.xlsx"

foreach ($Chapter in $Chapters) {
    $Pending = Join-Path $PendingDir "pending_chunks_ch$Chapter.jsonl"
    $Translated = Join-Path $RunDir "translated_chunks_ch$Chapter.jsonl"
    python src/REVIEW_TRANSLATION/stage4.py open --chapter $Chapter --pending $Pending --translated $Translated --workspace $Workspace
    if ($LASTEXITCODE -ne 0) { throw "Không mở được chương $Chapter" }
}

python src/STAGE3_TRANSLATE/s3_review_sheet.py --chapter $ChapterRange --runs "r2=$RunDir" --out $Xlsx
if ($LASTEXITCODE -ne 0) { throw 'Không tạo được Excel' }
Invoke-Item $Xlsx
```

Trong sheet `Đọc`, dùng bộ lọc cột `Chương` để chuyển chương. Nếu đã có sửa đổi trong file Excel này, mở lại file để tiếp tục. Lệnh tạo Excel ghi lại file tại `$Xlsx`.

### Xem trước và lưu cả nhóm

```powershell
python src/REVIEW_TRANSLATION/s3_review_sync.py --xlsx $Xlsx --chapter $ChapterRange --workspace $Workspace

# Chạy dòng này sau khi kiểm tra kết quả xem trước
python src/REVIEW_TRANSLATION/s3_review_sync.py --xlsx $Xlsx --chapter $ChapterRange --workspace $Workspace --apply --run
```

Đợt đồng bộ này lưu các sửa đổi theo từng chương và giữ mốc đọc đã lưu của từng chương. Nếu muốn cập nhật mốc khi đang đọc dở, dùng `--chapter` với một chương và `--upto` với số đoạn của chương đó.

### Chốt các chương đã đọc xong

Sau lần đồng bộ cuối cùng, đặt `$ChaptersToClose` thành danh sách các chương bạn đã đọc xong. Vòng lặp đọc số đoạn cuối từ baseline của từng chương và chốt chương đó. Với run `r2`, mốc cuối của chương 104 là **126**, còn chương 105 là **131**.

```powershell
$ChaptersToClose = 104,105
foreach ($Chapter in $ChaptersToClose) {
    $Baseline = Join-Path $Workspace "chuong_${Chapter}_baseline.json"
    $Review = Get-Content -LiteralPath $Baseline -Raw -Encoding UTF8 | ConvertFrom-Json
    $LastPara = $Review.paragraphs[-1][0]
    python src/REVIEW_TRANSLATION/stage4.py save --chapter $Chapter --workspace $Workspace --upto $LastPara --done
    if ($LASTEXITCODE -ne 0) { throw "Không chốt được chương $Chapter" }
}
```

Với một run chứa đủ các chương **101–105**, đổi `$Chapters` thành `101..105` và trỏ hai thư mục đến bộ file của run đó. Trong workspace hiện tại, bản dịch chương 101 ở `output/ch101` thiếu định danh run và chưa mở được bằng Stage 4. Muốn đưa chương 101 vào đợt duyệt, cần có bản Stage 3 strict và nhập bản đó vào SQL Server.

Nếu DB đang dùng run Gemma cho cả dải **102–105**, bạn có thể dùng `$Chapters = 102..105`, `$PendingDir = 'data/out/out_ch102_105'` và `$RunDir = 'output/ch102-105-gemma-4-e4b-ch1-90-full-v1'`. Đặt tên `$Xlsx` theo run này và dùng nhãn `gemma` thay cho `r2` trong `--runs`. Chương đã mở review bằng `r2` cần tiếp tục dùng bản dịch của `r2` cho phiên review đó.
