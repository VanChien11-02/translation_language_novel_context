"""s3_db.py - tiện ích DB dùng chung cho s3_ingest / s3_import: kiểm tra schema TRƯỚC khi ghi, và transaction chạy thử / lưu thật.

Vì DATABASE_SCHEMA_GUIDE.md không nêu hết ràng buộc (cột NOT NULL không có mặc định, CHECK...), mọi lệnh ghi đều:
  1. đọc INFORMATION_SCHEMA để chắc các cột sắp ghi tồn tại và không có cột bắt buộc nào bị bỏ sót (SchemaError nếu có);
  2. mặc định CHẠY THỬ: làm đủ mọi INSERT / UPDATE trong một transaction rồi HỦY (các lỗi CHECK / UNIQUE / kiểu dữ liệu lộ ra ở đây);
     thêm --apply mới lưu thật.
"""
import s3_common as C  # noqa: F401  (đưa các thư mục code vào sys.path)


class SchemaError(RuntimeError):
    """Schema thực tế khác với mã đang giả định: dừng trước khi ghi."""


COLUMNS_SQL = (
    "SELECT c.COLUMN_NAME, c.IS_NULLABLE, c.COLUMN_DEFAULT, "
    "COLUMNPROPERTY(OBJECT_ID(c.TABLE_SCHEMA + '.' + c.TABLE_NAME), c.COLUMN_NAME, 'IsIdentity'), "
    "COLUMNPROPERTY(OBJECT_ID(c.TABLE_SCHEMA + '.' + c.TABLE_NAME), c.COLUMN_NAME, 'IsComputed') "
    "FROM INFORMATION_SCHEMA.COLUMNS c WHERE c.TABLE_SCHEMA = ? AND c.TABLE_NAME = ? ORDER BY c.ORDINAL_POSITION")


def columns_of(cur, table, schema="dbo"):
    """[{'name', 'nullable', 'has_default', 'identity', 'computed'}] của một bảng. Bảng không tồn tại -> SchemaError."""
    cur.execute(COLUMNS_SQL, (schema, table))
    rows = cur.fetchall()
    if not rows:
        raise SchemaError(f"không thấy bảng {schema}.{table} (hoặc không có quyền đọc INFORMATION_SCHEMA)")
    return [dict(name=r[0], nullable=(str(r[1]).upper() == "YES"), has_default=r[2] is not None,
                 identity=bool(r[3]), computed=bool(r[4])) for r in rows]


def check_insert(cols, table, provided):
    """Kiểm tra danh sách cột `provided` sắp INSERT vào `table`. cols: kết quả columns_of.
    SchemaError nếu: (a) có cột không tồn tại; (b) cột tính toán / identity bị ghi; (c) có cột NOT NULL, không mặc định, không identity,
    không tính toán mà mã không cung cấp. Trả về dict các cột có sẵn theo tên (để nơi gọi tra nullable...)."""
    by = {c["name"].lower(): c for c in cols}
    errs = []
    for p in provided:
        c = by.get(p.lower())
        if c is None:
            errs.append(f"{table}: không có cột {p}")
        elif c["identity"] or c["computed"]:
            errs.append(f"{table}.{p} là cột {'identity' if c['identity'] else 'tính toán'}, không được ghi")
    want = {p.lower() for p in provided}
    for c in cols:
        if c["name"].lower() not in want and not c["nullable"] and not c["has_default"] and not c["identity"] and not c["computed"]:
            errs.append(f"{table}.{c['name']} là NOT NULL, không có mặc định, mã chưa cung cấp")
    if errs:
        raise SchemaError("; ".join(errs))
    return by


def run_transaction(work, apply):
    """Mở kết nối (step2_check_db.get_conn), chạy work(cur) trong MỘT transaction; commit nếu apply, ngược lại rollback.
    Lỗi bất kỳ -> rollback rồi ném lại. Trả về kết quả của work."""
    from step2_check_db import get_conn                                   # import muộn: cần pyodbc
    conn = get_conn()
    try:
        cur = conn.cursor()
        out = work(cur)
        if apply:
            conn.commit()
        else:
            conn.rollback()
        return out
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
