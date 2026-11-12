# Cơ Sở Dữ Liệu `ContextTranslate`

Thư mục này chứa các script SQL khởi tạo, chẩn đoán và tài liệu thiết kế cơ sở dữ liệu cho hệ thống dịch thuật tiểu thuyết có nhận thức ngữ cảnh.

---

## 📚 Tài Liệu Chi Tiết

👉 **Xem tài liệu giải thích chi tiết toàn bộ 19 bảng, 3 views và trigger tại**:  
[**`DATABASE_SCHEMA_GUIDE.md`**](DATABASE_SCHEMA_GUIDE.md)

---

## 🗂️ Danh Sách Các File SQL

| Tên File | Chức Năng |
|---|---|
| [**`DATABASE_SCHEMA_GUIDE.md`**](DATABASE_SCHEMA_GUIDE.md) | **Tài liệu toàn diện**: Chi tiết trách nhiệm từng bảng, ý nghĩa các cột, khóa ngoại, views và trigger |
| [**`ContextTranslate_full.sql`**](ContextTranslate_full.sql) | **Script khởi tạo hoàn chỉnh**: Tạo DB `ContextTranslate` (Collation `Vietnamese_CI_AS`), 18 bảng nghiệp vụ + `SchemaInfo`, 3 views, 1 trigger |
| [**`drop_all.sql`**](drop_all.sql) | **Script dọn dẹp (Chỉ dùng khi DEV)**: Xóa sạch toàn bộ bảng, view, trigger để làm lại từ đầu (mất hết dữ liệu) |
| [**`query.sql`**](query.sql) | **Truy vấn mẫu nhanh**: Kiểm tra nhanh các bảng `Books`, `Characters`, `PronounRules`, `TranslationChunks` |

---

## 🚀 Hướng Dẫn Khởi Tạo Database

### Cách 1: Khởi tạo trực tiếp bằng SSMS / Azure Data Studio
1. Mở file [**`ContextTranslate_full.sql`**](ContextTranslate_full.sql).
2. Kết nối vào SQL Server và nhấn **Execute**. Script sẽ tự động tạo cơ sở dữ liệu `ContextTranslate` với Collation `Vietnamese_CI_AS` và nạp toàn bộ schema.

### Cách 2: Khởi tạo qua dòng lệnh CLI
```bash
# Khởi tạo DB SQLite chạy thử cục bộ:
python src/PREPARE_DATA_TRAIN/ctx.py --sqlite test.db init-db

# Kiểm tra tính đầy đủ của schema:
python src/PREPARE_DATA_TRAIN/ctx.py check-db
```

---

## 📋 Nguồn Sự Thật Của Dữ Liệu (Source of Truth)

| Dữ Liệu | Nơi Chỉnh Sửa | Lệnh Nạp Vào DB | Bảng Đích Trong DB |
|---|---|---|---|
| Nhãn từng đoạn (mode, speaker, listener, state, scene_break) + bản dịch | `annotation_sheet.xlsx` | `ctx.py import-annotations` | `ChapterParagraphs` |
| Danh sách nhân vật (giới tính, đại từ ngôi 3, phong cách nói) | `seed/characters.csv` | `ctx.py sync-seeds` | `Characters` |
| Quy tắc xưng hô theo trạng thái & thời gian | `seed/pronoun_rules.csv` | `ctx.py sync-seeds` | `PronounRules` |
| Thuật ngữ, tên chiêu thức, tiếng động | `seed/glossary.csv` | `ctx.py sync-seeds` | `GlossaryTerms` |
| Bối cảnh, thời gian, cảm xúc từng cảnh | `seed/scenes.csv` | `ctx.py sync-seeds` | `ChapterScenes` |
| Quy chuẩn văn phong chung | `seed/style_guide.txt` | `ctx.py sync-seeds` | `Books.StyleGuide` |
| Sự kiện đổi xưng hô (điểm cắt chunk) | Tự động sinh từ nhãn | `ctx.py build-context` | `StoryEvents` & `StoryEventCharacters` |
