"""Bước 2: kết nối SQL Server và kiểm tra các bảng cần thiết. CHƯA ghi dữ liệu."""
import os
import pyodbc

# Sửa SERVER cho đúng máy bạn. SQL Server Express thường là localhost\SQLEXPRESS
CONN_STR = os.environ.get(
    "CTX_CONN",
    "DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;DATABASE=ContextTranslate;"
    "Trusted_Connection=yes;TrustServerCertificate=yes",
)

# Bảng và cột mà Stage 1 sẽ dùng (lấy từ ContextTranslate_full.sql)
REQUIRED = {
    "Books": ["BookId", "BookKey", "Title", "StyleGuide"],
    "Chapters": ["ChapterId", "BookId", "ChapterNumber", "ChapterStatus", "TranslatedAt", "UpdatedAt"],
    "Characters": ["CharacterId", "BookId", "Name", "Gender", "CharacterKind"],
    "ChapterParagraphs": ["ParagraphId", "BookId", "ChapterId", "ChapterNumber", "ParaIndex",
                          "SourceEN", "TargetVI", "SourceHash", "Mode", "SpeakerId",
                          "ListenerId", "SceneState", "SceneBreak", "IsConfirmed", "AlignConf", "Flags"],
    "PronounRules": [],
    "GlossaryTerms": [],
    "ChapterScenes": [],
    "CharacterAliases": ["CharacterId", "AliasName", "AliasType", "IsConfirmed"],
}


def get_conn():
    return pyodbc.connect(CONN_STR)


def main():
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("SELECT DB_NAME()")
    print("Đang kết nối DB:", cur.fetchone()[0])

    all_ok = True
    for table, cols in REQUIRED.items():
        cur.execute("SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS "
                    "WHERE TABLE_SCHEMA='dbo' AND TABLE_NAME=?", table)
        have = {r[0] for r in cur.fetchall()}
        if not have:
            print(f"  [THIẾU BẢNG] {table}")
            all_ok = False
            continue
        miss = [c for c in cols if c not in have]
        cur.execute(f"SELECT COUNT(*) FROM dbo.{table}")
        n = cur.fetchone()[0]
        status = "OK" if not miss else f"THIẾU CỘT {miss}"
        if miss:
            all_ok = False
        print(f"  [{status}] {table}: {n} dòng")
    print("=> DB sẵn sàng" if all_ok else "=> DB chưa đủ, xem dòng THIẾU ở trên")
    conn.close()


if __name__ == "__main__":
    main()