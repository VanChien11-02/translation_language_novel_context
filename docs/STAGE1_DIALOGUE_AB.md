# Stage 1 · Gợi ý vai hội thoại cho Gemma-4-E4B

18/12/2026 · [Notebook](../src/STAGE1_PREPARE_DATA_TRAIN/experiments/gemma4_dialogue_ab.ipynb) · Kết quả cục bộ trong `output/stage1/dialogue-ab-results.zip` và gói đầu vào `output/stage1/dialogue-ab/gemma4-dialogue-ab.zip`.

## Quyết định đã áp dụng

Giữ phương án A cho prompt dịch và bundle `recent`. Gợi ý EN tiếp tục phục vụ gán nhãn và QA. Stage 2D dùng lại 54 chunk chương 106–110 của nhánh A để so hai adapter. [Kết quả và quyết định 2E](STAGE2_FINETUNE.md)

## Phạm vi và kiểm chứng

- A là prompt không nhãn sau khi đồng bộ bốn quy tắc. B điền tên vào ô vai khi có dấu hiệu trực tiếp trong tiếng Anh. Hai nhánh giữ cùng 32 dòng tối đa và ưu tiên 36 đoạn trước khi cắt. Đối chiếu dữ liệu trong từng cặp cho thấy chỉ trường vai thay đổi.
- Xác minh SHA-256 nội dung gói với metadata, đối chiếu mã adapter, khớp 432 bản dịch và 5.940 hàng theo đoạn. Chạy lại bộ chấm val từ đầu ra thô với bản ghi A và cùng nhãn cho cả hai nhánh. Điểm khớp với notebook. Phân tích có xem nhánh và bản tham chiếu, chưa có điểm do người đọc chấm mù.
- Lần chạy dùng Gemma-4-E4B 4-bit, adapter ch1-90-full-v1, Tesla T4, batch 1, không lấy mẫu. ZIP kết quả có SHA-256 `15d9aac71e28f4b47755a25146df6838f3acf0d790598a8262cf3837b16f4fbb`.
- Notebook bỏ qua 98/314 cặp có prompt trùng. Số liệu dưới đây mô tả 216 cặp thay đổi. Các chương minh họa từng được dùng khi phát triển. Các chương 106–110 không có nhãn chấm tự động trong gói này.

| Nhóm | Cặp chạy / tổng | Đoạn mỗi nhánh | Có gợi ý | Đổi bản dịch ở đoạn có gợi ý | Đổi ở đoạn khác |
|---|---:|---:|---:|---:|---:|
| Val | 60/76 | 826 | 109 | 42/109 | 188/717 |
| Chương 106–110 | 23/54 | 303 | 33 | 16/33 | 94/270 |
| Minh họa | 133/184 | 1.841 | 255 | 38/255 | 157/1.586 |
| Tổng | 216/314 | 2.970 | 397 | 96/397 | 439/2.573 |

Có 535 đoạn thay đổi, kể cả khác biệt nhỏ về cách diễn đạt và dấu câu. Chỉ 96 đoạn trong số đó được gợi ý trực tiếp. Có 157/216 cặp khác đầu ra. Các dòng không gợi ý vẫn nằm chung prompt với các dòng có gợi ý nên không phải nhóm đối chứng độc lập.

## Chất lượng và chi phí

| Chỉ số | A | B |
|---|---:|---:|
| Cảnh báo từ ngữ trên 550 đoạn val chấm được | 28 (5,09%) | 26 (4,73%) |
| Nghi đảo vai | 2 | 3 |
| Số đoạn có ít nhất một trong hai cờ | 30 | 29 |
| Độ giống ký tự trung bình theo chunk val | 0,7426 | 0,7447 |
| Token vào | 402.979 | 405.311 |
| Token ra | 89.283 | 89.240 |
| Đúng cấu trúc đoạn | 216/216 | 216/216 |
| Chạm trần sinh | 0 | 0 |

B tăng 2.332 token đầu vào, khoảng 0,58%. Tổng thời gian sinh hai nhánh khoảng 3 giờ 06 phút. B gần bản tham chiếu hơn ở 37/60 chunk val, A hơn ở 21 và 2 hòa. Độ giống ký tự không cho biết người dịch đã chọn đúng đối tượng hành động hay giữ đúng sắc thái.

### Đọc theo vai

| Loại đoạn val | Số chấm được | Cờ từ ngữ A → B | Nghi đảo vai A → B |
|---|---:|---:|---:|
| Chỉ người nghe | 84 | 3 → 3 | 0 → 1 |
| Chỉ người nói | 20 | 0 → 1 | 0 → 0 |
| Đủ hai vai | 5 | 0 → 0 | 0 → 0 |
| Không được gợi ý trực tiếp | 441 | 25 → 22 | 2 → 2 |

Trong nhóm được gợi ý, tổng số đoạn bị một trong hai cờ tăng từ 3 lên 5. Trên toàn val, 5 đoạn hết cờ và 4 đoạn phát sinh cờ. Sau khi loại 12 đoạn mà chính bản tham chiếu cũng bị cảnh báo, số đoạn có cờ còn 27 so với 26. Chênh lệch nhỏ, chưa đủ để thay đổi mặc định.

107/109 gợi ý val khớp tất cả vai đã điền theo nhãn. Hai trường hợp khác nhãn ở 10:64 và 48:112 đều có đầu ra giống nhau giữa hai nhánh. Việc điền đúng người nghe vẫn có thể đi kèm lỗi ở vai người nói. Có thể có nhiều loại gợi ý trong một chunk nên bảng trên không tách được tác động nhân quả của từng loại.

### Đọc theo chương

| Chương | Đoạn chấm được | Cờ từ ngữ A → B | Nghi đảo vai A → B | Thiếu đúng dòng quy tắc |
|---|---:|---:|---:|---:|
| 10 | 111 | 2 → 3 | 0 → 0 | 6 |
| 32 | 90 | 1 → 1 | 0 → 1 | 9 |
| 48 | 133 | 18 → 14 | 0 → 0 | 19 |
| 58 | 158 | 7 → 8 | 1 → 1 | 39 |
| 85 | 58 | 0 → 0 | 1 → 1 | 25 |

Chương 48 chi phối kết quả. Bỏ riêng chương này để kiểm tra độ nhạy, số cờ từ ngữ tăng từ 10 lên 12 trên 417 đoạn. Trong 60 chunk val, chỉ 4 chunk giảm số cờ từ ngữ, 3 tăng và 53 không đổi.

### Quy tắc có thực sự vào prompt?

So dòng chấm theo vai, mode và trạng thái với các dòng thực tế trong prompt. Có 452/550 đoạn đủ quy tắc, hai nhánh cùng 23 cảnh báo từ ngữ. Còn 98 đoạn thiếu dòng cần dùng, trong đó 12 đoạn nhận gợi ý. Ở nhóm thiếu, A có 5 cờ và B có 3. Hai chỗ hết cờ là 32:39 và 48:97. Đây là phân nhóm quan sát được, không chứng minh thiếu quy tắc làm B tốt hơn.

Cả 98 đoạn thiếu đều nằm trong prompt đủ 32 dòng. Nếu tính thêm Sensei và nhóm chung theo chính sách hiện tại, có 46 đoạn đủ tên hai phía trong danh sách nhân vật mở rộng, 52 đoạn thiếu ít nhất một phía. Cần dựng lại danh sách trước khi cắt để phân biệt nguyên nhân. Các cặp đáng kiểm tra gồm Kanna → Agent (9 đoạn), Agent → Kanna (7), Ayane → Alice (8). Không tự động tăng trần.

## Đối chiếu những trường hợp có tác động đến nghĩa

| Đoạn | Quan sát và đánh giá |
|---|---|
| 48:66, 48:68 | B cải thiện hai chiều. Sensei gọi Mika là “em” thay vì “cô”. Ở câu đáp không gắn gợi ý, Mika xưng “em” và gọi “thầy” thay cho “tôi/cô”. |
| 32:17 | Người nghe Saori được điền đúng. Sensei từ “Thầy chưa nói gì cả” thành “Em chưa nói gì cả”. B đảo vai. |
| 32:18 | Saori nói hai người kia đã đe dọa một cô gái khác. B đổi “cô ấy” thành “em”, làm người bị đe dọa trùng với người nói. Cả hai cờ đều bỏ sót. |
| 32:22 | Shiroko nói “she calls me wolf”. A là “gọi em là sói”, B thành “gọi thầy là sói”. Hai đại từ đều hợp lệ trong quan hệ nhưng “me” phải chỉ Shiroko. QA bỏ sót. |
| 58:220 | Có đủ vai Alice → Atsuko. B bỏ tiếng gọi “công chúa” dù nguồn có “princess”. Mẫu đủ hai vai còn ít, cần đánh giá cả chức danh. |
| 58:235 | A dùng “Aris”, B dùng “em”. Quy tắc dùng “Aris” nhưng bản tham chiếu trộn cả hai. Cần người đọc duyệt giọng nhân vật trước khi sửa dữ liệu. |
| 29:214–218 | B ghi Koharu ở 214 và 218. Cả hai bản vẫn đổi từ “chúng em” ở 214 sang “chị” ở 216, rồi tiếp tục xưng “chị” ở 218. Cờ hội thoại bắt được 216 ở cả hai. |
| 48:29 | Hai nhánh cùng dùng “tôi” khi Mika nói với Sensei. Không còn trộn hai đại từ trong một lượt, nhưng vẫn sai cách xưng theo quy tắc “em/thầy”. |
| 110:32 | B giữ được hình ảnh lửa đen bốc ra từ ngón tay. A dịch thành khói đen. Đây là ví dụ tốt ở câu không có gợi ý trực tiếp. |
| 110:56–68 | Cả hai dịch “Hello?” thành “Làm ơn?” khi Hifumi nhấc máy. Sau khi điện thoại được chuyển cho Sensei, B dùng “tôi/em” ở 68, A dùng “tớ/cậu”. Theo vai phải là “thầy/em”. Cần nhận ra thời điểm đổi người nghe máy. |

## Các đề xuất tại thời điểm thử nghiệm

1. **Rà dữ liệu và QA trước.** Tập hợp một hàng đợi duyệt bằng dashboard và Excel hiện có. Ưu tiên 32:17–22, 58:29, 58:220, 58:235, 85:8, 29:214–218 và 110:56–68. Kiểm tra đại từ tân ngữ, ngôi thứ ba, tiếng gọi bị lược và đổi lượt. Giữ 10:64 và 48:112 như ca mơ hồ, không tự sửa nhãn. Đối chiếu riêng đoạn VI 26 chương 108 đang chưa ghép nguồn trước khi đưa vào huấn luyện.
2. **Đo ngoại tuyến trên đủ 76 chunk val.** Dùng nhãn để chấm sau khi dựng prompt. Đo dòng quy tắc thiếu do không nhận ra tên, thiếu trong danh sách ứng viên hay mất sau khi xếp hạng. Thử ưu tiên cặp thực sự tham gia lượt thoại trong cùng trần 32. Theo dõi cả số dòng mới lấy được và số dòng đang đúng bị đẩy ra.
3. **Chỉ thử GPU tiếp nếu có giả thuyết rõ.** Giữ A làm mốc. Tách thử nghiệm đủ hai vai với quy tắc khớp khỏi thử nghiệm chỉ thay thứ tự quy tắc. Không gộp nhiều thay đổi trong một nhánh. Bổ sung mẫu có nhãn đủ hai vai và đọc mù theo đoạn hội thoại, đặc biệt ở chương chưa dùng để điều chỉnh. Không suy ra hiệu quả của dạng “?>Tên” hay của từng vai từ thử nghiệm chung này.
4. **Chốt bundle trước Stage 2.** Khi đã duyệt dữ liệu, kiểm tra tách train/val, rò rỉ qua ví dụ và lịch sử, độ dài token và tính đồng nhất giữa prompt train và inference. Nếu chưa có phương án tốt hơn, xuất bundle với A. Chưa cần chờ thêm thử nghiệm GPU để bắt đầu rà dữ liệu.

Sau đợt này, nhóm đã rà dữ liệu, xuất bundle v2 và hoàn tất huấn luyện. Xem [quy trình hiện tại](STAGE1_STAGE2_UPDATES.md).
