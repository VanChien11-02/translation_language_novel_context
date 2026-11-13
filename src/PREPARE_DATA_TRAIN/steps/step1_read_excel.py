"""Bước 1: đọc file Excel đã gán nhãn và kiểm tra lỗi. CHƯA đụng tới database."""
import sys
from collections import Counter
from openpyxl import load_workbook

MODES = ["speech", "thought", "narration", "system", "sfx"]
STATES = ["normal", "worried", "hostile", "sarcastic", "panic", "regret", "pleading",
          "joking", "serious", "sad", "tired", "happy", "suffer", "chill",
          "confused", "angry", "uncomfortable", "recall", "imagine", "write"]
NEED_COLS = ["chapter", "para", "mode", "speaker", "listener", "state",
             "confirmed", "scene_break", "source_en", "target_vi"]


def canon_char_label(v):
    """Chuẩn hóa tên nhân vật/nhóm: nếu có dấu phẩy ('Wakamo, Saori') thì sắp xếp bảng chữ cái -> 'Saori, Wakamo'."""
    if v is None:
        return None
    s = str(v).strip()
    if not s or "," not in s:
        return s
    parts = sorted({p.strip() for p in s.split(",") if p.strip()}, key=lambda x: x.lower())
    return ", ".join(parts)


def read_rows(path, sheet="Annotate"):
    """Trả về list[dict], mỗi dict là một dòng (đoạn văn) trong Excel."""
    wb = load_workbook(path, data_only=True)
    ws = wb[sheet] if sheet in wb.sheetnames else wb.worksheets[0]
    header = [str(c.value).strip() if c.value is not None else "" for c in ws[1]]
    missing = [c for c in NEED_COLS if c not in header]
    if missing:
        raise SystemExit(f"Excel thiếu cột: {missing}")
    rows = []
    for excel_row, values in enumerate(ws.iter_rows(min_row=2, values_only=True), start=2):
        d = dict(zip(header, values))
        if all(v in (None, "") for v in d.values()):
            continue                      # bỏ dòng trống
        for col in ("speaker", "listener", "llm_speaker", "llm_listener"):
            if col in d and d[col] is not None:
                d[col] = canon_char_label(d[col])
        d["_row"] = excel_row             # nhớ số dòng để báo lỗi cho dễ tìm
        rows.append(d)
    return rows


def validate(rows):
    """Trả về list lỗi (chuỗi). Rỗng = sạch."""
    errors, seen = [], set()
    for r in rows:
        where = f"dòng {r['_row']}"
        try:
            key = (int(r["chapter"]), int(r["para"]))
        except (TypeError, ValueError):
            errors.append(f"{where}: chapter/para không phải số")
            continue
        if key in seen:
            errors.append(f"{where}: trùng (chapter {key[0]}, para {key[1]})")
        seen.add(key)
        mode = str(r["mode"] or "").strip()
        if mode not in MODES:
            errors.append(f"{where}: mode '{mode}' không hợp lệ")
        if mode in ("speech", "thought") and not r["speaker"]:
            errors.append(f"{where}: {mode} mà thiếu speaker")
        state = str(r["state"] or "").strip()
        if state and state not in STATES:
            errors.append(f"{where}: state '{state}' không hợp lệ")
        if str(r["confirmed"] or "").strip().upper() != "Y":
            errors.append(f"{where}: chưa confirmed = Y")
        if not r["source_en"]:
            errors.append(f"{where}: thiếu source_en")
    return errors


if __name__ == "__main__":
    rows = read_rows(sys.argv[1])
    print(f"Đọc được {len(rows)} đoạn")
    print("Theo chương:", dict(Counter(int(r['chapter']) for r in rows)))
    print("Theo mode  :", dict(Counter(r['mode'] for r in rows)))
    errs = validate(rows)
    print("Lỗi:", len(errs))
    for e in errs[:30]:
        print("  -", e)