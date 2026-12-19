# Stage 1 · Chốt quy tắc xưng hô sau thử nghiệm Gemma-4-E4B

Ngày 17/12/2026 · Dữ liệu cục bộ trong `output/stage1/pronoun-ab-results.zip` và `output/stage1/pronoun-ab/pronoun_rules_selected.csv`.

## Quyết định

Giữ A làm nền. Chọn bốn chiều giao tiếp dưới đây từ B. Giữ trần 32 dòng, ưu tiên 36 đoạn gần nhất khi vượt trần. Trong từng quan hệ, ưu tiên vai vế và diễn biến hội thoại, dùng tuổi để phân vai khi phù hợp. Cặp chính áp dụng cho lời thoại thông thường. Vẫn cho phép số nhiều, gọi tên và lược chủ ngữ khi ngữ cảnh yêu cầu.

| Người nói → người nghe | Tự xưng | Gọi | Căn cứ và giới hạn |
|---|---|---|---|
| Koharu → Hanako | em | chị | 29:2 dùng chị. 29:214 đổi “bọn chị” thành “chúng em”, đúng hướng và giữ số nhiều. |
| Hanako → Koharu | chị | em | 28:213 và 29:3 cho cách gọi nhất quán theo chiều ngược. Bản Việt cũ vẫn có “tớ” ở 29:3. Đây là lựa chọn biên tập. |
| Shiroko → Mika | tôi | cô | 48:77 dùng “chúng tôi” phù hợp với phe đối diện. 48:80 bỏ “tao/mày” trong lời mỉa mai. 48:183 vẫn sai ở cả hai bản. |
| Saori → Atsuko | tớ | Công chúa | Sửa “tớ” đặt nhầm ở cột gọi. 58:255 là lời gọi “Công chúa”. 58:257 là lời tự xưng “tớ”. Giữ cách gọi “Sacchan, cậu…” của Atsuko ở 58:254. |

Bản chọn có 353 dòng, gồm 345 dòng đã duyệt và 8 dòng chờ. Sau thử nghiệm, đã sao lưu, cập nhật seed và đồng bộ bốn chiều trên vào SQL. Các số đo dưới đây thuộc lần A/B trước khi kết hợp. [Quy trình seed và xuất bundle](STAGE1_PREPARE_DATA.md)

## Kết quả đo

Đối chiếu mã SHA-256 của gói đầu vào, adapter trong metadata và CSV B. Ghép đủ 294 kết quả theo chương, đoạn đầu, nhánh và mã prompt. Trong từng cặp, dữ liệu đầu vào trùng nhau sau khi bỏ danh sách quy tắc xưng hô. Mô hình dùng adapter gemma-4-e4b/ch1-90-full-v1, giải mã không lấy mẫu, batch 1, Tesla T4.

| Chỉ số | A | B |
|---|---:|---:|
| Cảnh báo trên 311 đoạn val theo bộ chấm B của notebook | 30 (9,65%) | 26 (8,36%) |
| Chấm lại trên cùng 311 đoạn theo quy tắc A | 25 (8,04%) | 23 (7,40%) |
| Bỏ 12 đoạn mà bản Việt tham chiếu cũng bị bộ chấm B cảnh báo | 24/299 | 21/299 |
| Độ giống ký tự trung bình với bản tham chiếu, 34 chunk val | 0,7524 | 0,7499 |
| Token đầu vào, 147 chunk mỗi nhánh | 275.559 | 274.664 |
| Token đầu ra | 59.161 | 59.186 |
| Chunk đúng cấu trúc đoạn, không chạm trần sinh | 147/147 | 147/147 |

Chấm chéo giữ cùng nhãn và ngoại lệ QA theo đoạn. Với chuẩn A, tra self, address và refer của CSV A theo trạng thái, sau đó dùng dòng mặc định nếu thiếu. Đây là phép kiểm tra độ nhạy với bộ chấm. Cảnh báo phản ánh từ ngữ đáng kiểm tra, không phải tỷ lệ dịch sai. Độ giống ký tự cũng không đo trực tiếp độ tự nhiên.

Chỉ chạy các cặp có prompt khác nhau. Trong 34 chunk val có 474 đoạn, 311 đoạn đủ điều kiện chấm, 42 đoạn đổi trực tiếp quy tắc dùng để chấm. 113 chunk minh họa có 1.517 đoạn, từng dùng khi thiết kế quy tắc. Có 8 chunk val và 55 chunk minh họa cho bản dịch giống hệt giữa A và B. Notebook bỏ qua 42 chunk val và toàn bộ 54 chunk chương 106–110 vì prompt trùng nhau. Chưa có bằng chứng cải thiện khi dịch chương mới.

| Chương val | Đoạn được chấm | Cảnh báo A | Cảnh báo B |
|---|---:|---:|---:|
| 10 | 62 | 1 | 1 |
| 32 | 9 | 0 | 0 |
| 48 | 132 | 20 | 17 |
| 58 | 108 | 9 | 8 |

## Đọc sáu đoạn đổi trạng thái cảnh báo

Theo chuẩn B, 25 đoạn bị cả hai nhánh gắn cờ. B hết cảnh báo ở 5 đoạn và phát sinh 1 cảnh báo mới. Cả sáu nằm trong bốn chunk. Phần lớn lợi thế tập trung ở chương 48.

| Đoạn | A → B | Đánh giá |
|---|---|---|
| 48:66 | Sensei gọi Mika “cô” → “em” | B đúng vai thầy trò. |
| 48:68 | Mika nói “tôi/cô” → “em/thầy” | B đúng cả hai vai. |
| 48:77 | Shiroko nói “chúng em” → “chúng tôi” | Nghiêng về B theo ngữ cảnh đối đầu. Bản Việt cũ dịch “our way” thành “cách của em”, cần rà lại. |
| 48:80 | Shiroko nói “tao/mày” → “tôi/cô” | B giữ giọng lạnh, khớp bản Việt. |
| 48:175 | Mika xưng “em” → “tôi” với Sensei | B sai vai. Đề xuất giữ “em” cả khi đang mỉa mai người khác. |
| 58:257 | Saori xưng “tôi” → “tớ” | B khớp lời tâm sự với Atsuko. |

Tại 48:66, 48:68 và 48:175, quy tắc giữa Mika và Sensei giữ nguyên. Việc đổi những dòng khác trong prompt vẫn có thể tác động đến cặp này. Không quy toàn bộ lợi ích cho một dòng riêng lẻ. Mức tiết kiệm đầu vào chỉ khoảng 0,32%.

## Những trường hợp cần giữ A và tăng QA

- **Mika → Shiroko.** Chưa thêm dòng hostile thường trực. 48:83 đã có “tao/mày” ở cả hai bản. 48:10 và 48:184 cả hai vẫn dùng “tôi/cô”. Ở chunk 58 bắt đầu từ đoạn 127, dòng hostile chiếm chỗ của Mika → Nagisa trong trần 32 dòng, làm mất hướng dẫn ở 58:127 và 58:129. Hai đầu ra ở các đoạn này giống nhau. Nên chỉ chọn biến thể khi có tín hiệu về người nói, người nghe và trạng thái.
- **Saori ↔ Wakamo.** 4:201 và 4:204 đổi “cậu” thành “cô” trong khi bản Việt dùng “cậu”. Chưa đủ căn cứ để khóa một cách gọi.
- **Kayoko → Aru.** Giữ vai chỉ huy trong công việc, cho phép lối nói riêng tư. 6:201 có “Sếp” ở cả hai bản. Không dùng tuổi để thay chức vụ.
- **Koharu ↔ Hanako.** Kiểm tra chiều người nói ở 29:10, 29:216 và 29:218. 29:10 B viết “Chị nghiêm túc đấy” trong khi Koharu nói “Em nghiêm túc đấy”. 29:214 đúng rồi 29:216 lại đổi vai. Không thay toàn bộ chị/em theo từ khóa.
- **Mika → Sensei.** 48:29 B trộn “tôi” và “em” trong cùng lượt. Cờ kiểm tra đảo vai tự động bằng 0 ở cả hai nhánh val vẫn bỏ sót tình huống này. Ưu tiên QA theo lượt nói trước khi mở rộng quy tắc.

## Phạm vi kết luận

Bản chọn bốn dòng chưa được chạy riêng. Khi thay đúng bốn dòng trên các danh sách quy tắc đã đóng gói và giữ thứ tự, 95 đầu vào khớp A, 27 khớp B, 25 khác cả hai (18 val, 7 minh họa). Không gán điểm của B cho bản chọn. Nếu giữ nguyên dữ liệu và cấu hình, có thể kiểm tra lại 25 đầu vào này sau khi đối chiếu mã prompt dựng lại. Khi đó cần xem riêng sáu đoạn trên và kiểm tra cặp Mika → Nagisa còn trong ngữ cảnh.

Mã kiểm tra SHA-256

- ZIP kết quả `0e3ade89db5baeacd220a1037f39d26cb0f9ff07d8e920fcb644447548d1c75e`
- Nội dung gói thử `c8031706fde70c9963696c5cb1b6c329277bdb961b2d0b1b6751c6a086fae0f1`
- CSV đã chọn `b8c7306a8c923001b6a17f3d77638b3c6127a0d3935fad11d33c8f3fdbf416d9`
