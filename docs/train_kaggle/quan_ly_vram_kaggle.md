# Quản lý VRAM khi đánh giá nhiều model trên Kaggle

> Stage 2E chạy mỗi adapter trong tiến trình riêng. Trên cùng val không nhãn, batch 4 đạt 37,8 giây mỗi chunk với Gemma-4-E4B. Khi thiếu VRAM, hạ `EVAL_BATCH_SIZE` xuống 2 cho cả cặp. [Hướng dẫn hiện tại](../../src/STAGE2_FINE_TUNE_MODEL/STAGE2_RUNBOOK.md). Phần dưới ghi lại cách vận hành notebook cũ.

## 1. Mục tiêu

Tài liệu này giải thích vì sao VRAM vẫn có thể được sử dụng sau khi quá
trình fine-tuning kết thúc, cách kiểm tra bộ nhớ GPU trên Kaggle, và quy
trình đánh giá lần lượt Gemma 3 4B và Qwen3 4B trong cùng một notebook.

**Điểm quan trọng:** Không bắt buộc phải giải phóng VRAM chỉ vì đã train
xong. Việc giải phóng cần thiết khi model hoặc các tensor vẫn còn được
giữ trong bộ nhớ và bạn cần thêm VRAM để load model khác.

------------------------------------------------------------------------

## 2. Phân biệt Training kết thúc và VRAM được giải phóng

Hai trạng thái này không giống nhau:

-   **Training kết thúc:** `trainer.train()` đã chạy xong. GPU không còn
    tiếp tục thực hiện các bước training.
-   **VRAM được giải phóng:** Các đối tượng model, tensor và dữ liệu
    không còn được tham chiếu, bộ nhớ có thể được trả lại cho CUDA
    allocator để tái sử dụng.

Ví dụ:

``` python
model, tokenizer = FastLanguageModel.from_pretrained(
    model_name=BASE_MODEL,
    max_seq_length=4096,
    load_in_4bit=True,
    dtype=None,
)

trainer = SFTTrainer(
    model=model,
    # Các tham số khác...
)

trainer.train()
```

Sau khi `trainer.train()` kết thúc, các biến `model`, `tokenizer` và
`trainer` vẫn tồn tại trong notebook. Vì vậy, model có thể vẫn chiếm
VRAM dù không còn training.

Ngoài ra, PyTorch sử dụng cơ chế caching allocator. Một phần bộ nhớ đã
cấp phát có thể được giữ ở trạng thái **reserved** để tái sử dụng nhanh
hơn, thay vì trả ngay về hệ điều hành.

### 2.1. Các loại bộ nhớ cần phân biệt

  -----------------------------------------------------------------------
  Chỉ số                              Ý nghĩa
  ----------------------------------- -----------------------------------
  `memory_allocated()`                Bộ nhớ GPU hiện đang được tensor
                                      của PyTorch sử dụng

  `memory_reserved()`                 Bộ nhớ PyTorch đã giữ lại từ CUDA
                                      allocator, bao gồm phần cache

  `nvidia-smi`                        Mức sử dụng bộ nhớ GPU nhìn từ phía
                                      NVIDIA, có thể bao gồm cả context
                                      và tiến trình khác
  -----------------------------------------------------------------------

`reserved` lớn hơn `allocated` không đồng nghĩa toàn bộ phần chênh lệch
đang được model sử dụng. Đây có thể là bộ nhớ cache mà PyTorch giữ để
tái sử dụng.

------------------------------------------------------------------------

## 3. Kiểm tra VRAM trên Kaggle

Chạy cell sau để xem tình trạng bộ nhớ GPU:

``` python
import torch

if torch.cuda.is_available():
    allocated = torch.cuda.memory_allocated() / 1024**3
    reserved = torch.cuda.memory_reserved() / 1024**3

    print(f"Allocated: {allocated:.2f} GB")
    print(f"Reserved : {reserved:.2f} GB")
else:
    print("CUDA không khả dụng")
```

Kiểm tra thêm bằng lệnh NVIDIA:

``` python
!nvidia-smi
```

### 3.1. Cách đọc kết quả

Ví dụ minh họa:

``` text
Allocated: 4.20 GB
Reserved : 5.10 GB
```

Có thể hiểu:

-   Khoảng 4.20 GB đang được tensor PyTorch sử dụng.
-   PyTorch đang giữ tổng cộng khoảng 5.10 GB trong allocator.
-   Phần chênh lệch có thể được tái sử dụng cho những lần cấp phát tiếp
    theo.

Nếu `allocated` vẫn cao sau training, hãy kiểm tra xem còn biến nào giữ
model hoặc tensor hay không.

Nếu `allocated` thấp nhưng `reserved` cao, chưa chắc cần phải xử lý.
PyTorch có thể đang giữ cache để tái sử dụng.

------------------------------------------------------------------------

## 4. Vì sao cần giải phóng trước khi load model tiếp theo?

Trong dự án này, cần đánh giá hai model:

-   Gemma 3 4B + adapter Gemma.
-   Qwen3 4B + adapter Qwen.

Mỗi adapter phải được gắn vào đúng base model tương ứng. Không được lấy
adapter Qwen gắn vào base Gemma hoặc ngược lại.

Hai adapter không tự động xung đột chỉ vì được sử dụng trong cùng một
notebook. Vấn đề chính là **dung lượng VRAM khi hai model cùng được giữ
trong bộ nhớ**.

Nếu model Gemma vẫn còn được tham chiếu, sau đó load Qwen, notebook có
thể phải giữ cả hai model trên GPU. Trên GPU T4, điều này có thể gây lỗi
`CUDA out of memory`.

Vì vậy, cách an toàn là:

1.  Load Gemma và adapter Gemma.
2.  Đánh giá Gemma.
3.  Lưu kết quả Gemma ra ổ đĩa.
4.  Xóa các biến đang giữ Gemma và giải phóng bộ nhớ cache khi phù hợp.
5.  Load Qwen và adapter Qwen.
6.  Đánh giá Qwen.
7.  Lưu kết quả Qwen.
8.  Chạy script tổng hợp so sánh sau khi cả hai lượt đánh giá hoàn tất.

**Không cần load hai model cùng lúc để so sánh kết quả.**

------------------------------------------------------------------------

## 5. Quy trình thực hiện trên Kaggle

### Bước 1. Đánh giá Gemma

Load base model Gemma và adapter Gemma theo đúng cấu hình đã dùng khi
huấn luyện.

Ví dụ khung code:

``` python
import torch
import gc
import unsloth

from unsloth import FastModel
from peft import PeftModel

BASE_MODEL = "google/gemma-3-4b-it"
ADAPTER_PATH = "/kaggle/working/runs/gemma-3-4b/adapter"

model, tokenizer = FastModel.from_pretrained(
    model_name=BASE_MODEL,
    max_seq_length=4096,
    load_in_4bit=True,
    dtype=None,
)

model = PeftModel.from_pretrained(
    model,
    ADAPTER_PATH,
    is_trainable=False,
)

FastModel.for_inference(model)
```

> Lưu ý: `BASE_MODEL`, `ADAPTER_PATH`, `max_seq_length` và cách load
> phải khớp với môi trường/model thực tế của lần training. Hãy kiểm tra
> `adapter_config.json` nếu chưa chắc base model chính xác.

### Bước 2. Chạy đánh giá và lưu kết quả Gemma

Chạy pipeline đánh giá hiện có của dự án. Sau khi hoàn tất, cần có hai
file:

``` text
runs/
└── gemma-3-4b/
    ├── results.json
    └── samples.jsonl
```

-   `results.json`: các chỉ số tổng hợp của lần đánh giá.
-   `samples.jsonl`: kết quả từng mẫu, gồm đầu vào, bản dịch tham chiếu
    và bản dịch model theo cấu trúc mà pipeline đang sử dụng.

Hãy lưu kết quả xuống `/kaggle/working` trước khi xóa model. Không chỉ
giữ kết quả trong biến Python vì các biến có thể mất khi notebook bị
restart.

### Bước 3. Kiểm tra VRAM sau khi đánh giá Gemma

``` python
import torch

print(
    "Allocated:",
    round(torch.cuda.memory_allocated() / 1024**3, 2),
    "GB"
)

print(
    "Reserved:",
    round(torch.cuda.memory_reserved() / 1024**3, 2),
    "GB"
)

!nvidia-smi
```

### Bước 4. Giải phóng Gemma

Sau khi đã lưu kết quả và không cần sử dụng Gemma nữa:

``` python
import gc
import torch

# Xóa các biến tham chiếu đến model
del model
del tokenizer

# Nếu có các biến sau và không còn sử dụng, hãy xóa chúng:
# del trainer
# del model_base
# del model_eval

gc.collect()
torch.cuda.empty_cache()

print("Đã yêu cầu giải phóng bộ nhớ CUDA.")
```

**Lưu ý quan trọng:**

-   Chỉ xóa biến thực sự tồn tại trong notebook.
-   Nếu `trainer` vẫn giữ tham chiếu đến model thì xóa `model` đơn lẻ có
    thể chưa giải phóng được model.
-   Các biến khác như `outputs`, `inputs`, `model_eval` hoặc danh sách
    tensor cũng có thể giữ bộ nhớ.
-   `torch.cuda.empty_cache()` giải phóng phần cache không còn được sử
    dụng; nó không thể giải phóng tensor vẫn đang được tham chiếu.
-   Sau khi chạy, kiểm tra lại `memory_allocated()`, `memory_reserved()`
    và `nvidia-smi`.

### Bước 5. Load và đánh giá Qwen

Sau khi đã xử lý model Gemma, load Qwen bằng base model và adapter tương
ứng:

``` python
import torch
import gc
import unsloth

from unsloth import FastLanguageModel
from peft import PeftModel

BASE_MODEL = "Qwen/Qwen3-4B"
ADAPTER_PATH = "/kaggle/working/runs/qwen3-4b/adapter"

model, tokenizer = FastLanguageModel.from_pretrained(
    model_name=BASE_MODEL,
    max_seq_length=4096,
    load_in_4bit=True,
    dtype=None,
)

model = PeftModel.from_pretrained(
    model,
    ADAPTER_PATH,
    is_trainable=False,
)

FastLanguageModel.for_inference(model)

print("Đã load Qwen3-4B adapter.")
```

> Hãy thay `BASE_MODEL` bằng đúng model gốc đã dùng khi fine-tune Qwen.
> Không tự ý đổi sang một phiên bản base model khác.

Chạy cùng pipeline đánh giá, cùng tập validation và lưu:

``` text
runs/
└── qwen3-4b/
    ├── results.json
    └── samples.jsonl
```

Khi đã lưu kết quả Qwen, có thể giải phóng model theo cách tương tự nếu
không cần dùng tiếp.

------------------------------------------------------------------------

## 6. Chạy `compare_results.py`

Sau khi đã có kết quả của cả Gemma và Qwen, không cần load bất kỳ model
nào nữa.

Cấu trúc thư mục dự kiến:

``` text
/kaggle/working/
├── compare_results.py
├── quality_checks.py
└── runs/
    ├── gemma-3-4b/
    │   ├── results.json
    │   └── samples.jsonl
    ├── qwen3-4b/
    │   ├── results.json
    │   └── samples.jsonl
    ├── compare.md
    ├── samples_compare.md
    └── issues.md
```

Chạy:

``` python
%cd /kaggle/working
!python compare_results.py runs
```

Muốn xuất toàn bộ nội dung bản dịch, không cắt mỗi bản ở 900 ký tự:

``` python
!python compare_results.py runs 0
```

Theo cấu trúc của script:

  -----------------------------------------------------------------------
  File đầu ra                         Nội dung
  ----------------------------------- -----------------------------------
  `compare.md`                        Bảng tổng hợp chỉ số của các model

  `samples_compare.md`                Đặt bản dịch của các model cạnh
                                      nhau cùng bản gold

  `issues.md`                         Các trường hợp cần kiểm tra thủ
                                      công như lệch số, lặp câu, thiếu
                                      tên/thuật ngữ
  -----------------------------------------------------------------------

`compare_results.py` chỉ đọc `results.json` và `samples.jsonl`, sau đó
dùng `quality_checks.py` để tổng hợp. Nó không cần model hoặc adapter
trong VRAM.

------------------------------------------------------------------------

## 7. Có thể không giải phóng VRAM giữa hai model không?

Có thể, nhưng chỉ khi model cũ không còn chiếm quá nhiều bộ nhớ và GPU
còn đủ dung lượng để load model mới.

Tuy nhiên, với GPU T4 và hai model 4B, nên ưu tiên load tuần tự để giảm
nguy cơ `CUDA out of memory`.

Không nên kết luận VRAM đã trống chỉ dựa vào việc training đã kết thúc.
Hãy kiểm tra bằng:

``` python
torch.cuda.memory_allocated()
torch.cuda.memory_reserved()
```

và:

``` python
!nvidia-smi
```

### Một số tình huống thường gặp

  -----------------------------------------------------------------------
  Tình huống                          Cách xử lý
  ----------------------------------- -----------------------------------
  `allocated` vẫn cao                 Kiểm tra và xóa biến còn giữ
                                      model/tensor

  `allocated` thấp nhưng `reserved`   Có thể chỉ là CUDA cache; chưa nhất
  cao                                 thiết phải làm gì

  `nvidia-smi` vẫn báo VRAM cao       Kiểm tra tiến trình GPU và các đối
                                      tượng còn tồn tại

  Load model mới bị                   Xóa tham chiếu model cũ, chạy
  `CUDA out of memory`                `gc.collect()` và
                                      `torch.cuda.empty_cache()`; nếu vẫn
                                      lỗi, cân nhắc restart session

  Đã xóa model nhưng bộ nhớ không     Tìm các biến/tiến trình khác còn
  giảm như mong đợi                   giữ bộ nhớ; cân nhắc restart
                                      session nếu cần
  -----------------------------------------------------------------------

------------------------------------------------------------------------

## 8. Lưu ý để so sánh Gemma và Qwen công bằng

Việc load tuần tự không làm thay đổi tính công bằng của phép so sánh.
Điều quan trọng là hai model phải được đánh giá theo cùng điều kiện:

1.  Cùng tập validation.
2.  Cùng nội dung đầu vào và context.
3.  Cùng cách xử lý metadata, speaker, listener và các thông tin nhân
    vật.
4.  Cùng cấu hình sampling nếu muốn so sánh chất lượng trong cùng điều
    kiện giải mã.
5.  Cùng giới hạn sinh token và cách xử lý output.
6.  Dùng tokenizer và chat template đúng của từng model.

Không nên so sánh trực tiếp `train_loss` giữa Gemma và Qwen để kết luận
model nào dịch tốt hơn, vì kiến trúc và tokenizer khác nhau.

Nên kết hợp các chỉ số tự động trong `compare.md` với việc đọc thủ công
`samples_compare.md` và `issues.md`.

------------------------------------------------------------------------

## 9. Checklist thực hành

-   [ ] Đã đánh giá Gemma trên tập validation.
-   [ ] Đã lưu `runs/gemma-3-4b/results.json`.
-   [ ] Đã lưu `runs/gemma-3-4b/samples.jsonl`.
-   [ ] Đã kiểm tra VRAM sau khi đánh giá Gemma.
-   [ ] Đã xóa các biến còn giữ Gemma khi cần load Qwen.
-   [ ] Đã chạy `gc.collect()` và `torch.cuda.empty_cache()`.
-   [ ] Đã load đúng base model và adapter Qwen.
-   [ ] Đã đánh giá Qwen trên cùng tập validation.
-   [ ] Đã lưu `runs/qwen3-4b/results.json`.
-   [ ] Đã lưu `runs/qwen3-4b/samples.jsonl`.
-   [ ] Đã chạy `compare_results.py`.
-   [ ] Đã đọc cả ba báo cáo và kiểm tra thủ công các mẫu dịch quan
    trọng.

## 10. Kết luận

-   Training kết thúc không đồng nghĩa model đã được giải phóng khỏi
    VRAM.
-   Hai adapter Gemma và Qwen không tự động xung đột chỉ vì cùng tồn tại
    trong một notebook.
-   Nguy cơ chính là giữ hai base model cùng lúc trên GPU có dung lượng
    hạn chế.
-   Đánh giá tuần tự, lưu kết quả ra ổ đĩa rồi giải phóng model cũ là
    cách làm an toàn.
-   `compare_results.py` chỉ cần các file kết quả trên ổ đĩa, không cần
    model đang nằm trong VRAM.

**Quy trình khuyến nghị:** Gemma → đánh giá → lưu kết quả → giải phóng →
Qwen → đánh giá → lưu kết quả → chạy script so sánh.
