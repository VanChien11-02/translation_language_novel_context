# Tài Liệu Thiết Kế & Chi Tiết Các Bảng Trong Cơ Sở Dữ Liệu `ContextTranslate`

Tài liệu này cung cấp mô tả toàn diện về cấu trúc, trách nhiệm, các trường dữ liệu, mối quan hệ và vai trò trong pipeline của toàn bộ **18 bảng nghiệp vụ + 1 bảng siêu dữ liệu, 3 view chẩn đoán và trigger** trong cơ sở dữ liệu `ContextTranslate` (Schema phiên bản `v3-full`).

---

## 1. Tổng Quan Kiến Trúc Cơ Sở Dữ Liệu

Hệ thống cơ sở dữ liệu `ContextTranslate` được thiết kế chuyên biệt cho bài toán **dịch thuật tiểu thuyết văn học có nhận thức ngữ cảnh sâu (Context-Aware Machine Translation)** từ tiếng Anh sang tiếng Việt.

### Các nguyên tắc thiết kế then chốt:
1. **Collation `Vietnamese_CI_AS`**: Không phân biệt hoa/thường nhưng **phân biệt dấu thanh tiếng Việt** (ví dụ: *"em"* khác *"êm"*, *"ma"* khác *"má"*).
2. **Cô lập theo sách (Multi-tenancy by BookId)**: Hầu hết các bảng con sử dụng **khóa ngoại kép** `(EntityId, BookId)` để ngăn chặn tuyệt đối việc liên kết nhầm nhân vật, sự kiện, chương của cuốn sách này sang cuốn sách khác.
3. **Hệ tọa độ tuyến tính không gian - thời gian (`Pos`)**:
   $$\text{Pos} = \text{ChapterNumber} \times 100000 + \text{ParaIndex}$$
   Giúp so sánh thứ tự trước/sau giữa các đoạn văn và xác định khoảng hiệu lực của quy tắc xưng hô, sự kiện, sự thật (`[StartPos, EndPos)`) bằng các phép toán số học cực nhanh.
4. **Quy ước khoảng hiệu lực**: Điểm kết thúc (`EndChapter`, `EndPara`, `EndPos`) là **khoảng mở bên phải (không bao gồm)**.
5. **Tính Idempotent**: Toàn bộ thao tác nạp dữ liệu từ Excel/CSV vào DB đều so khớp khoá tự nhiên, kiểm tra mã băm SHA-256 (`SourceHash`, `ContextHash`) để chỉ cập nhật khi có thay đổi thực sự.

---

## 2. Sơ Đồ Mối Quan Hệ Giữa Các Bảng (ERD)

```mermaid
erDiagram
    Books ||--o{ Chapters : "chứa"
    Books ||--o{ Characters : "sở hữu"
    Books ||--o{ GlossaryTerms : "định nghĩa"
    Books ||--o{ TranslationContextSnapshots : "lưu trữ"
    
    Chapters ||--o{ ChapterScenes : "phân cảnh"
    Chapters ||--o{ ChapterParagraphs : "gồm các đoạn"
    Chapters ||--o{ StoryEvents : "diễn ra tại"
    Chapters ||--o{ TranslationJobs : "giao việc dịch"
    
    Characters ||--o{ CharacterAliases : "có các biệt hiệu"
    Characters ||--o{ CharacterRelationships : "quan hệ A-B"
    Characters ||--o{ PronounRules : "nói / nghe"
    Characters ||--o{ StoryEventCharacters : "chịu tác động"
    Characters ||--o{ ContextFacts : "liên quan đến"
    
    StoryEvents ||--o{ StoryEventCharacters : "tác động nhân vật"
    StoryEvents ||--o{ PronounRules : "kích hoạt đổi luật"
    
    ChapterParagraphs ||--o{ TranslationCorrections : "lịch sử sửa đoạn"
    
    TranslationJobs ||--o{ TranslationChunks : "sinh ra"
    ModelVersions ||--o{ TranslationJobs : "thực thi bởi"
    TranslationContextSnapshots ||--o{ TranslationChunks : "gắn snapshot"
    TranslationChunks ||--o{ TranslationCorrections : "lịch sử sửa chunk"
    TranslationChunks ||--o{ TranslationExamples : "trích xuất mẫu"
```

---

## 3. Phân Nhóm & Chi Tiết Trách Nhiệm Từng Bảng

Toàn bộ 19 bảng được chia thành **5 nhóm chức năng logic**:

---

### NHÓM 1: QUẢN LÝ TÁC PHẨM & CẤU TRÚC CHƯƠNG

#### 1. `dbo.SchemaInfo`
* **Trách nhiệm**: Lưu trữ thông tin phiên bản cấu trúc database (`SchemaVersion`) và thời điểm áp dụng script, phục vụ việc kiểm tra tính tương thích của pipeline.
* **Các cột chính**:
  * `SchemaVersion` (VARCHAR(20), PK): Định danh phiên bản schema (ví dụ: `'v3-full'`).
  * `AppliedAt` (DATETIME2(0)): Thời điểm chạy script khởi tạo.
  * `Notes` (NVARCHAR(200)): Ghi chú phiên bản.

---

#### 2. `dbo.Books`
* **Trách nhiệm**: Bảng gốc quản lý thông tin của các cuốn tiểu thuyết. Mỗi cuốn sách là một không gian tri thức độc lập.
* **Các cột chính**:
  * `BookId` (INT, PK, IDENTITY): Khóa chính nội bộ.
  * `BookKey` (NVARCHAR(120), UNIQUE): Mã định danh duy nhất của sách (ví dụ: `'blue-archive'`).
  * `Title` (NVARCHAR(250)): Tựa đề tác phẩm.
  * `StyleGuide` (NVARCHAR(MAX)): Quy chuẩn văn phong chung (ngắn gọn $\le 600$ ký tự vì sẽ nằm trong mọi prompt gửi cho LLM).
  * `OriginalLanguage` / `TargetLanguage` (VARCHAR(10)): Ngôn ngữ nguồn (mặc định `'en'`) và ngôn ngữ đích (mặc định `'vi'`).
  * `BookStatus` (VARCHAR(20)): Trạng thái (`'new'`, `'reading'`, `'completed'`, `'paused'`).
* **Vai trò trong Pipeline**: `core/session.py` dùng `BookKey` để lấy `BookId`; `importers/seeds.py` đồng bộ nội dung `style_guide.txt` vào cột `StyleGuide`.

---

#### 3. `dbo.Chapters`
* **Trách nhiệm**: Quản lý từng chương của cuốn sách, theo dõi tiến độ dịch và tóm tắt diễn biến từng chương.
* **Các cột chính**:
  * `ChapterId` (INT, PK, IDENTITY): Khóa chính nội bộ.
  * `BookId` (INT, FK): Thuộc cuốn sách nào.
  * `ChapterNumber` (INT): Số thứ tự chương (Prologue có thể là `0`).
  * `Title` (NVARCHAR(250)): Tiêu đề chương.
  * `SummaryVI` (NVARCHAR(MAX)): Tóm tắt nội dung chương bằng tiếng Việt (chỉ viết theo những gì đã xảy ra để tránh spoiler cho AI).
  * `ChapterStatus` (VARCHAR(20)): Trạng thái chương (`'new'`, `'annotated'`, `'translating'`, `'translated'`, `'reviewed'`, `'completed'`).
* **Ràng buộc**: `UNIQUE (BookId, ChapterNumber)`, `UNIQUE (ChapterId, BookId)`.

---

### NHÓM 2: THỰC THỂ NHÂN VẬT & MỐI QUAN HỆ

#### 4. `dbo.Characters`
* **Trách nhiệm**: Quản lý toàn bộ thực thể tham gia vào tác phẩm, bao gồm con người cá nhân, nhóm nhân vật, người dẫn truyện, và thông báo hệ thống.
* **Các cột chính**:
  * `CharacterId` (INT, PK, IDENTITY): Khóa chính nội bộ.
  * `BookId` (INT, FK): Sách sở hữu nhân vật.
  * `Name` (NVARCHAR(120)): Tên nhân vật (ví dụ: `'Sensei'`, `'Arona'`, `'Arona, Plana'`, `'Narrator'`).
  * `CharacterKind` (VARCHAR(12)): Phân loại thực thể:
    * `'person'`: Cá nhân người thật.
    * `'narrator'`: Người dẫn chuyện (dùng cho lời dẫn).
    * `'group'`: Nhóm nhân vật cùng hành động/nói chuyện.
    * `'system'`: Tin nhắn hệ thống / giao diện AI.
  * `Gender` (VARCHAR(10)): Giới tính (`'male'`, `'female'`, `'other'`, `'unknown'`).
  * `DisplayNameVI` (NVARCHAR(120)): Tên hiển thị chuẩn trong bản dịch tiếng Việt.
  * `ThirdPersonPronoun` (NVARCHAR(40)): Đại từ ngôi thứ 3 mà người dẫn truyện dùng để gọi nhân vật này (ví dụ: *"anh"*, *"cô"*, *"hắn"*).
  * `SpeechStyle` (NVARCHAR(500)): Đặc điểm giọng điệu/phong cách nói của nhân vật (ví dụ: *"ngây thơ, hay thêm tiền tố Sensei"*).
  * `ReviewStatus` (VARCHAR(20)): Trạng thái kiểm duyệt (`'suggested'`, `'confirmed'`, `'rejected'`).
* **Vai trò trong Pipeline**: `importers/seeds.py` nạp từ `characters.csv`. `core/world.py` nạp vào RAM để ráp vào khối `<characters>` trong prompt.

---

#### 5. `dbo.CharacterAliases`
* **Trách nhiệm**: Lưu trữ các biệt danh, danh hiệu, hoặc biến thể tên gọi của nhân vật xuất hiện trong văn bản gốc.
* **Các cột chính**:
  * `AliasId` (INT, PK, IDENTITY).
  * `CharacterId` (INT, FK): Thuộc nhân vật nào.
  * `AliasName` (NVARCHAR(150)): Tên biến thể (ví dụ: *"Doodle Sensei"*, *"Pharaoh"*).
  * `AliasType` (VARCHAR(25)): Loại (`'nickname'`, `'title'`, `'name_variant'`).
  * `IsConfirmed` (BIT): Đã được người kiểm duyệt xác nhận hay chưa.

---

#### 6. `dbo.CharacterRelationships`
* **Trách nhiệm**: Lưu trữ mối quan hệ có hướng từ nhân vật A sang nhân vật B theo từng giai đoạn câu chuyện.
* **Các cột chính**:
  * `RelationshipId` (INT, PK, IDENTITY).
  * `BookId` (INT, FK).
  * `CharacterAId` (INT, FK): Nhân vật chủ thể.
  * `CharacterBId` (INT, FK): Nhân vật đối tượng.
  * `RelationshipType` (NVARCHAR(70)): Bản chất quan hệ (`'teacher_student'`, `'siblings'`, `'enemy'`, `'ally'`).
  * `StartChapter`, `StartPara`, `EndChapter`, `EndPara`: Khoảng thời gian/vị trí quan hệ này tồn tại.

---

### NHÓM 3: TRI THỨC NGỮ CẢNH & QUY TẮC XƯNG HÔ

#### 7. `dbo.StoryEvents`
* **Trách nhiệm**: Ghi nhận các sự kiện quan trọng trong cốt truyện làm biến đổi cảm xúc hoặc biến đổi quy tắc xưng hô giữa các nhân vật.
* **Các cột chính**:
  * `EventId` (BIGINT, PK, IDENTITY).
  * `BookId`, `ChapterId` (INT, FK).
  * `ChapterNumber`, `ParaIndex` (INT): Tọa độ đoạn văn chính xác diễn ra sự kiện.
  * `EventType` (VARCHAR(50)): Loại sự kiện (chủ yếu là `'pronoun_shift'`, ngoài ra có `'betrayal'`, `'curse_removed'`,...).
  * `EventTitle` (NVARCHAR(250)): Tiêu đề sự kiện (ví dụ: *"Arona → Sensei: normal → worried"*).
  * `AffectsPronouns` (BIT): Đánh dấu sự kiện này **có làm thay đổi cách xưng hô hay không**. Nếu `= 1`, vị trí này trở thành **điểm cắt cứng (hard cut)** khi chia chunk.
  * `DetectionMethod` (VARCHAR(25)): Phương pháp phát hiện (`'manual'`, `'ai'`, `'label_diff'`).
* **Vai trò trong Pipeline**: `context/build_pipeline.py` tự động so sánh sự thay đổi cảm xúc của từng cặp nhân vật qua các đoạn văn để sinh tự động các sự kiện này.

---

#### 8. `dbo.StoryEventCharacters`
* **Trách nhiệm**: Bảng nối N-N chi tiết hóa sự kiện `StoryEvents` tác động lên những nhân vật nào và đưa họ vào trạng thái cảm xúc gì.
* **Các cột chính**:
  * `EventId` (BIGINT, FK), `CharacterId` (INT, FK): Khóa chính phức hợp.
  * `EffectState` (NVARCHAR(70)): Trạng thái cảm xúc mới của nhân vật sau sự kiện (`'worried'`, `'hostile'`, `'normal'`,...).

---

#### 9. `dbo.PronounRules` (Bảng trọng tâm điều khiển xưng hô)
* **Trách nhiệm**: Lưu trữ các quy tắc xưng hô cụ thể giữa người nói và người nghe theo thể loại phát ngôn, trạng thái tâm lý và khoảng thời gian.
* **Bộ khoá tự nhiên**: `(SpeakerId, ListenerId, SpeechMode, SceneState, StartPos)`
* **Các cột chính**:
  * `RuleId` (INT, PK, IDENTITY).
  * `SpeakerId` (INT, FK): Người nói.
  * `ListenerId` (INT, NULLable, FK): Người nghe (NULL = độc thoại hoặc không rõ người nghe).
  * `SpeechMode` (VARCHAR(10)): `'speech'` (lời nói), `'thought'` (suy nghĩ thầm), `'narration'` (lời dẫn).
  * `SceneState` (NVARCHAR(40)): Trạng thái cảm xúc/tình huống (`'*'` là mặc định cho mọi tình huống; các giá trị cụ thể như `'hostile'`, `'worried'` là ngoại lệ ghi đè).
  * `SelfPronoun` (NVARCHAR(60)): Đại từ tự xưng (ví dụ: *"em"*, *"tôi"*, *"ta"*).
  * `AddressPronoun` (NVARCHAR(60)): Đại từ gọi đối phương (ví dụ: *"thầy"*, *"anh"*, *"ngươi"*).
  * `ReferPronoun` (NVARCHAR(60)): Đại từ ngôi 3 khi nhắc tới đối phương.
  * `StartPos` / `EndPos` (Computed Columns): Tọa độ bắt đầu và kết thúc hiệu lực của quy tắc.
  * `Priority` (SMALLINT): Độ ưu tiên (mặc định `0` cho wildcard `*`, `10` cho trạng thái cụ thể).
  * `IsConfirmed` (BIT): Đã duyệt bởi con người (`1`) hay chưa (`0`).
* **Trigger bảo vệ**: `TR_PronounRules_NoOverlap` tự động chặn mọi thao tác INSERT/UPDATE nếu phát hiện hai quy tắc đã duyệt cùng bộ khoá bị đè/chồng lấn khoảng hiệu lực `[StartPos, EndPos)`.

---

#### 10. `dbo.ContextFacts`
* **Trách nhiệm**: Lưu trữ các dữ kiện / sự thật cốt truyện có tính thời điểm (ví dụ: bí mật thân phận, trạng thái bị thôi miên, vị trí địa lý đặc biệt) cần đưa vào prompt để AI dịch không bị mâu thuẫn tri thức.
* **Các cột chính**:
  * `FactId` (BIGINT, PK, IDENTITY).
  * `CharacterId` (INT, NULLable, FK): NULL nếu dữ kiện áp dụng cho toàn bộ thế giới truyện.
  * `FactType` (VARCHAR(50)): Loại dữ kiện (`'identity'`, `'mind_state'`, `'loyalty'`).
  * `FactText` (NVARCHAR(MAX)): Nội dung sự thật bằng tiếng Việt.
  * `StartPos`, `EndPos`: Khoảng thời gian dữ kiện này đúng.

---

#### 11. `dbo.GlossaryTerms`
* **Trách nhiệm**: Quản lý kho từ điển thuật ngữ cố định của tác phẩm (địa danh, tổ chức, chức vụ, tên chiêu thức, vật phẩm) và các hiệu ứng âm thanh (`sfx`).
* **Các cột chính**:
  * `TermId` (INT, PK, IDENTITY).
  * `SourceTerm` (NVARCHAR(250)): Thuật ngữ gốc tiếng Anh (ví dụ: *"Schale"*, *"Halo"*).
  * `TargetTerm` (NVARCHAR(250)): Bản dịch tiếng Việt chuẩn (ví dụ: *"Schale"*, *"Vòng sáng"*).
  * `TermType` (VARCHAR(40)): Phân loại (`'organization'`, `'place'`, `'sfx'`, `'item'`, `'skill'`).
  * `Variants` (NVARCHAR(500)): Các dạng viết khác của từ gốc ngăn cách bởi `|` hoặc `;` (ví dụ: *"Shcale; SCHALE"*).
  * `DoNotTranslate` (BIT): Cờ đánh dấu **tuyệt đối không dịch, giữ nguyên gốc tiếng Anh**.
  * `IsApproved`, `IsActive` (BIT): Cờ kích hoạt sử dụng trong prompt.
* **Vai trò trong Pipeline**: `core/world.py` biên dịch trước thành regex có ranh giới từ để quét nhanh trong văn bản nguồn của từng chunk.

---

### NHÓM 4: DỮ LIỆU ĐOẠN VĂN & PHÂN CẢNH (STAGE 1.5)

#### 12. `dbo.ChapterScenes`
* **Trách nhiệm**: Quản lý các phân cảnh nhỏ trong từng chương, xác định ranh giới không gian và thời gian.
* **Các cột chính**:
  * `SceneId` (INT, PK, IDENTITY).
  * `ChapterId` (INT, FK), `SceneIndex` (INT): Số thứ tự cảnh trong chương.
  * `StartPara` (INT), `EndPara` (INT, NULLable): Đoạn văn bắt đầu và kết thúc cảnh.
  * `Location` (NVARCHAR(200)): Địa điểm xảy ra cảnh (ví dụ: *"Văn phòng Schale"*).
  * `TimeOfDay` (NVARCHAR(100)): Thời gian (ví dụ: *"Buổi tối"*, *"Hoàng hôn"*).
  * `Mood` (NVARCHAR(200)): Cảm xúc/bầu không khí chủ đạo (ví dụ: *"Căng thẳng, hồi hộp"*).
  * `SummaryVI` (NVARCHAR(1000)): Tóm tắt diễn biến chính trong cảnh.
* **Vai trò trong Pipeline**: Cung cấp thông tin điền vào khối `<scene>` trong prompt; đồng thời ranh giới giữa các cảnh là **vết cắt bắt buộc** khi phân chia chunk.

---

#### 13. `dbo.ChapterParagraphs` (Bảng trung tâm cốt lõi của dữ liệu gốc)
* **Trách nhiệm**: Lưu trữ toàn bộ các đoạn văn bản gốc tiếng Anh và bản dịch tiếng Việt sau khi đã canh gióng và gán nhãn ở Giai đoạn 1.5. Đây là nguồn sự thật để sinh tập train và tập inference.
* **Các cột chính**:
  * `ParagraphId` (BIGINT, PK, IDENTITY).
  * `ChapterNumber`, `ParaIndex` (INT): Số chương và số thứ tự đoạn (1-based trong bản gốc đã làm sạch).
  * `Pos` (BIGINT, Computed): Tọa độ định vị tuyến tính.
  * `SourceEN` (NVARCHAR(MAX)): Văn bản tiếng Anh gốc của đoạn.
  * `TargetVI` (NVARCHAR(MAX), NULLable): Bản dịch tiếng Việt tương ứng (NULL nếu là chương mới chưa dịch).
  * `SourceHash` (CHAR(64)): Mã SHA-256 của `SourceEN` nhằm phát hiện ngay lập tức nếu bản gốc bị chỉnh sửa.
  * `Mode` (VARCHAR(10)): Loại phát ngôn (`'speech'`, `'thought'`, `'narration'`, `'system'`, `'sfx'`).
  * `SpeakerId`, `ListenerId` (INT, NULLable, FK): Người nói và người nghe của đoạn thoại.
  * `SceneState` (NVARCHAR(40)): Trạng thái cảm xúc cụ thể của đoạn văn.
  * `SceneBreak` (BIT): Cờ đánh dấu đoạn này là **mở đầu một phân cảnh mới**.
  * `IsConfirmed` (BIT): Đã được biên tập viên kiểm tra và xác nhận (`1`) hay chưa.
  * `AlignConf` (VARCHAR(8)): Độ tin cậy canh gióng từ thuật toán DP (`'high'`, `'mid'`, `'low'`).
  * `Flags` (NVARCHAR(400)): Cảnh báo từ script tiền xử lý (ví dụ: `'merge_2src_1tgt'`, `'check:hai người'`).
* **Ràng buộc**: `UNIQUE (BookId, ChapterNumber, ParaIndex)`.

---

### NHÓM 5: HUẤN LUYỆN, CÔNG VIỆC DỊCH & QUẢN LÝ CHẤT LƯỢNG

#### 14. `dbo.ModelVersions`
* **Trách nhiệm**: Quản lý phiên bản các mô hình ngôn ngữ lớn và LoRA adapter được huấn luyện, lưu vết siêu tham số và kết quả đánh giá.
* **Các cột chính**:
  * `ModelVersionId` (INT, PK, IDENTITY).
  * `BaseModel` (NVARCHAR(100)): Mô hình gốc (ví dụ: `'Qwen/Qwen2.5-7B-Instruct'`).
  * `AdapterPath` (NVARCHAR(400)): Đường dẫn lưu adapter trên Google Drive / Cloud.
  * `TemplateVersion` (VARCHAR(20)): Phiên bản prompt template tương thích (phải khớp với `prompt_template.py`).
  * `Hyperparams` (NVARCHAR(MAX)): Cấu hình huấn luyện dạng JSON (r, alpha, lr, epochs, max_seq_len...).
  * `EvalResult` (NVARCHAR(MAX)): Kết quả đánh giá dạng JSON (val_loss, pronoun_acc, term_acc...).
  * `IsActive` (BIT): Đánh dấu phiên bản đang được dùng làm mặc định để dịch.

---

#### 15. `dbo.TranslationJobs`
* **Trách nhiệm**: Quản lý các phiên dịch tự động theo lô (Batch Jobs) cho từng chương.
* **Các cột chính**:
  * `JobId` (INT, PK, IDENTITY).
  * `BookId`, `ChapterId` (INT, FK).
  * `ModelVersionId` (INT, NULLable, FK).
  * `JobStatus` (VARCHAR(20)): Trạng thái công việc (`'exported'`, `'running'`, `'imported'`, `'partial'`, `'failed'`).
  * `PendingFile` / `ResultFile` (NVARCHAR(260)): Tên file JSON đầu vào (`pending_chunks_ch*.json`) và file kết quả dịch trả về.
  * `ChunkCount` / `FailedCount` (INT): Số lượng chunk trong lượt dịch và số chunk bị lỗi.
  * `ExportedAt` / `ImportedAt` (DATETIME2(0)): Thời gian xuất việc và nhập kết quả.

---

#### 16. `dbo.TranslationContextSnapshots`
* **Trách nhiệm**: Lưu vết (Audit & Reproducibility) chính xác chuỗi JSON ngữ cảnh đã được render vào prompt tại thời điểm chạy. Đảm bảo nguyên tắc: **Context lúc suy luận (Inference) và Context lúc huấn luyện (Train) phải trùng khớp 100%**.
* **Các cột chính**:
  * `SnapshotId` (BIGINT, PK, IDENTITY).
  * `ChapterNumber`, `ParaStart`, `ParaEnd`: Phạm vi đoạn văn của chunk.
  * `ContextHash` (CHAR(64)): Mã SHA-256 của toàn bộ ngữ cảnh JSON.
  * `ContextJson` (NVARCHAR(MAX)): Toàn bộ cấu trúc JSON chứa `context`, `paras`, `prev`, `examples`.
* **Ràng buộc**: `UNIQUE (BookId, ChapterNumber, ParaStart, ParaEnd, ContextHash)`.

---

#### 17. `dbo.TranslationChunks`
* **Trách nhiệm**: Lưu trữ các khối văn bản **đã được dịch hoàn chỉnh** (`TargetVI NOT NULL`) do mô hình AI sinh ra hoặc do người dịch nhập vào.
* **Các cột chính**:
  * `ChunkId` (INT, PK, IDENTITY).
  * `ChapterId` (INT, FK), `ChunkIndex` (INT): Vị trí chunk trong chương.
  * `SourceEN` / `TargetVI` (NVARCHAR(MAX)): Nội dung gốc và nội dung dịch của toàn bộ chunk.
  * `SourceHash` / `ContextHash` (CHAR(64)): Mã kiểm tra tính toàn vẹn.
  * `ModelName` (NVARCHAR(100)): Mô hình thực hiện dịch.
  * `InputTokens` / `OutputTokens` (INT): Số lượng token tiêu thụ.
  * `QaFlags` (VARCHAR(200)): Các nhãn cảnh báo chất lượng sau dịch (`'para_mismatch'`, `'think_tag'`, `'pronoun_violation'`).
  * `IsReviewed` (BIT): Đã được biên tập viên duyệt hay chưa.

---

#### 18. `dbo.TranslationCorrections`
* **Trách nhiệm**: Ghi nhận toàn bộ lịch sử chỉnh sửa bản dịch của biên tập viên (sửa ở cấp độ cả chunk hoặc cấp độ từng đoạn văn `ParagraphId`), tạo tập dữ liệu DPO/RLHF hoặc phân tích lỗi dịch.
* **Các cột chính**:
  * `CorrectionId` (BIGINT, PK, IDENTITY).
  * `ChunkId` (INT, NULLable, FK), `ParagraphId` (BIGINT, NULLable, FK).
  * `DraftVI` (NVARCHAR(MAX)): Bản dịch nháp của AI trước khi sửa.
  * `CorrectedVI` (NVARCHAR(MAX)): Bản dịch chuẩn xác sau khi con người chỉnh sửa.
  * `ErrorType` (VARCHAR(30)): Phân loại lỗi (`'pronoun'`, `'emotion'`, `'terminology'`, `'meaning'`, `'style'`, `'missing'`, `'other'`).
  * `CommentVI` (NVARCHAR(1000)): Lý do sửa và hướng dẫn cải tiến.

---

#### 19. `dbo.TranslationExamples`
* **Trách nhiệm**: Kho ngữ liệu mẫu (Gold Pairs) chất lượng cao đã qua thẩm định, dùng để nhúng few-shot vào prompt hoặc phục vụ tập huấn luyện chuyên sâu.
* **Các cột chính**:
  * `ExampleId` (INT, PK, IDENTITY).
  * `ExampleKey` (CHAR(64), UNIQUE): Mã băm chống nhập trùng ví dụ.
  * `SpeakerId`, `ListenerId`, `SceneState`: Điều kiện ghép cặp nhân vật và cảm xúc tương ứng.
  * `SourceEN` / `TargetVI` (NVARCHAR(MAX)): Cặp câu chuẩn.
  * `Granularity` (VARCHAR(10)): Độ mịn (`'line'` = từng câu, `'mid'` = đoạn vừa, `'chunk'` = cả phân đoạn).
  * `Split` (VARCHAR(5)): Phân chia tập dữ liệu (`'train'`, `'val'`, `'test'`).

---

## 4. Các View Hỗ Trợ & Chẩn Đoán Lỗi

### 1. `dbo.vw_ChapterParagraphs`
* **Mục đích**: Thay thế các khóa ngoại số (`SpeakerId`, `ListenerId`) bằng tên nhân vật trực quan (`Speaker`, `Listener`), giúp con người dễ dàng đọc và kiểm tra dữ liệu các đoạn văn trong SSMS.

### 2. `dbo.vw_PronounRulesNamed`
* **Mục đích**: Hiển thị bảng quy tắc xưng hô `PronounRules` kèm tên nhân vật người nói, người nghe và khoảng tọa độ `[StartPos, EndPos)`.

### 3. `dbo.vw_ParagraphIssues` (View kiểm soát chất lượng quan trọng nhất)
* **Mục đích**: Tự động rà soát toàn bộ bảng `ChapterParagraphs` và trả về danh sách các đoạn có dữ liệu bất thường. **Trước khi chạy lệnh `export-train`, view này bắt buộc phải rỗng**.
* **Các lỗi view tự động phát hiện**:
  1. `speech_or_thought_without_speaker`: Đoạn là lời nói hoặc suy nghĩ nhưng thiếu người nói (`SpeakerId IS NULL`).
  2. `chapter_number_mismatch`: Số chương trong bảng đoạn văn lệch với bảng `Chapters`.
  3. `confirmed_without_target`: Đoạn đã đánh dấu `IsConfirmed = 1` nhưng lại để trống bản dịch tiếng Việt.
  4. `merged_target_placeholder`: Bản dịch còn chứa văn bản giữ chỗ chưa gỡ (`'(gộp...'`).
  5. `para_index_gap`: Chỉ số đoạn văn `ParaIndex` trong chương bị đứt đoạn, nhảy cóc (ví dụ: có đoạn 1, 2, 4 mà thiếu đoạn 3).

---

## 5. Triggers Nghiệp Vụ

### `dbo.TR_PronounRules_NoOverlap`
* **Gắn trên bảng**: `dbo.PronounRules` (After Insert, After Update).
* **Nhiệm vụ**: Đảm bảo tính nhất quán của hệ thống quy tắc xưng hô.
* **Cơ chế hoạt động**:
  * Kiểm tra xem có bất kỳ quy tắc nào đã duyệt (`IsConfirmed = 1`) có cùng:
    $$\text{BookId} \land \text{SpeakerId} \land \text{ListenerId} \land \text{SpeechMode} \land \text{SceneState}$$
    mà khoảng hiệu lực `[StartPos, EndPos)` lại giao nhau với một quy tắc khác.
  * Nếu phát hiện chồng lấn, Trigger lập tức thực hiện `ROLLBACK TRANSACTION` và ném mã lỗi `50001` ngăn chặn ghi dữ liệu bẩn vào database.

---

## 6. Bảng Tra Cứu Tương Tác Giữa Pipeline và Database

| Bảng Cơ Sở Dữ Liệu | Đọc bởi (Consumers) | Ghi/Cập nhật bởi (Producers) |
|---|---|---|
| `Books` | `world.py`, `record.py` | `session.py`, `seeds.py` |
| `Chapters` | `world.py`, `training.py` | `session.py` |
| `Characters` | `world.py`, `record.py`, `prompt_template.py` | `session.py`, `seeds.py` |
| `StoryEvents` / `Characters` | `chunking.py`, `world.py` | `build_pipeline.py` |
| `PronounRules` | `world.py`, `record.py`, `pronoun_gap.py` | `seeds.py` |
| `ContextFacts` | `world.py`, `record.py` | `seeds.py` |
| `GlossaryTerms` | `world.py`, `record.py` | `seeds.py` |
| `ChapterScenes` | `world.py`, `record.py`, `chunking.py` | `build_pipeline.py`, `seeds.py` |
| `ChapterParagraphs` | `world.py`, `training.py`, `pending.py`, `build_pipeline.py` | `annotations.py` |
| `TranslationJobs` | Colab Notebooks | `pending.py` |
| `TranslationContextSnapshots` | Training / Inference Audit | `record.py` (`--record-snapshots`) |
