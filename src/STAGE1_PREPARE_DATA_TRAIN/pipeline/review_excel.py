"""Xuất các mục REVIEW và đối chiếu bản nộp với kết quả của cùng phiên bản."""
from io import BytesIO
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill, Protection
from openpyxl.utils import get_column_letter
from openpyxl.utils.exceptions import IllegalCharacterError
from openpyxl.worksheet.datavalidation import DataValidation


SHEETS = {"alignment": "Căn đoạn", "character": "Nhân vật",
          "glossary": "Thuật ngữ", "pronoun": "Xưng hô"}
HEADERS = ("Mã vấn đề", "Chương", "Đoạn", "Nguồn EN", "Bản VI", "Lý do",
           "Quyết định", "Giá trị sửa", "Ghi chú", "Việc cần làm",
           "Mã lần chạy", "Phiên bản", "Mã băm nguồn")
CHOICES = {"Chấp nhận": "accept", "Sửa": "edit", "Chờ duyệt": "pending"}
DECISIONS = {label.casefold(): key for label, key in CHOICES.items()}
DECISIONS.update({key: key for key in CHOICES.values()})
DECISIONS.update({"": "pending", "skip": "pending"})


def _groups(result):
    groups = {}
    seen = set()
    for issue in result["issues"]:
        if issue["level"] != "REVIEW":
            continue
        key = issue["id"]
        if not key.strip() or key in seen or issue["kind"] not in SHEETS:
            raise ValueError("Mã vấn đề thiếu, trùng hoặc loại vấn đề không hợp lệ.")
        seen.add(key)
        groups.setdefault(SHEETS[issue["kind"]], {})[key] = issue
    return groups


def _reference(issue, result):
    return (issue["id"], issue["chapter"], issue["para"], issue["source"],
            issue["target"], issue["message"], issue["action"],
            result["run_id"], result["revision"], result["source_hash"])


def _put(cell, value, background, *, heading=False, editable=False):
    if isinstance(value, str) and len(value) > 32767:
        raise ValueError(f"Ô {cell.coordinate} vượt giới hạn 32.767 ký tự của Excel.")
    try:
        cell.value = value
    except IllegalCharacterError as exc:
        raise ValueError(f"Ô {cell.coordinate} chứa ký tự Excel không hỗ trợ.") from exc
    if isinstance(value, str):
        # Even text starting with '=' or matching an Excel error is literal.
        cell.data_type = "s"
        cell.number_format = "@"
    cell.fill = PatternFill("solid", fgColor=background)
    cell.font = Font(name="Calibri", size=11, bold=heading,
                     color="FFFFFF" if heading else "163047")
    cell.alignment = Alignment(vertical="center", wrap_text=True, indent=1)
    if editable:
        cell.protection = Protection(locked=False)


def _write_sheet(sheet, issues, result):
    sheet.sheet_view.showGridLines = False
    sheet.freeze_panes = "D4"
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.sheet_properties.tabColor = "10736E"
    for col, width in enumerate((19, 12, 10, 40, 40, 29, 20, 40, 27, 30, 24, 14, 68), 1):
        sheet.column_dimensions[get_column_letter(col)].width = width
    sheet.column_dimensions.group("K", "M", hidden=True)
    sheet.merge_cells("A1:C1")
    sheet.merge_cells("D1:I1")
    sheet.merge_cells("A2:C2")
    sheet.merge_cells("D2:I2")
    _put(sheet["A1"], f"STAGE 1  /  {sheet.title}", "163047", heading=True)
    _put(sheet["D1"], f'{result["run_id"]}   ·   Phiên bản {result["revision"]}   ·   '
                     f'{len(issues)} mục cần duyệt', "163047", heading=True)
    _put(sheet["A2"], "Chỉ sửa các ô màu vàng", "FFF1C2")
    _put(sheet["D2"], "Chấp nhận giữ nguyên nội dung. Chọn Sửa và điền giá trị mới khi cần. "
         "Để trống quyết định hoặc chọn Chờ duyệt để tạm dừng. Lưu và đóng Excel trước khi tiếp tục.",
         "E4F2F1")
    audit = result.get("command") == "audit-seed"
    if audit:
        _put(sheet["A2"], "Báo cáo chỉ đọc", "FFF1C2")
        _put(sheet["D2"], "Đối chiếu rồi sửa bản làm việc riêng. Chạy lại audit-seed để kiểm tra.", "E4F2F1")
        for col in "GHI":
            sheet.column_dimensions[col].hidden = True
    for row, height in enumerate((30, 34, 30), 1):
        sheet.row_dimensions[row].height = height
    headers = (*HEADERS[:3], "Seed", "SQL / Đối chiếu", *HEADERS[5:]) if audit else HEADERS
    for col, label in enumerate(headers, 1):
        _put(sheet.cell(3, col), label, "87550C" if 7 <= col <= 9 else "10736E", heading=True)
    for row, issue in enumerate(issues.values(), 4):
        ref = _reference(issue, result)
        draft = result.get("answers", {}).get(issue["id"], {})
        values = (*ref[:6], "", draft.get("value", ""), draft.get("note", ""), *ref[6:])
        sheet.row_dimensions[row].height = 90
        for col, value in enumerate(values, 1):
            editable = not audit and 7 <= col <= 9
            color = ("FFF1C2", "FFF7DC") if editable else ("EAF1F6", "F7FAFC")
            _put(sheet.cell(row, col), value, color[row % 2], editable=editable)
    choices = DataValidation(type="list", formula1='"' + ",".join(CHOICES) + '"',
                             allow_blank=True, showErrorMessage=True,
                             error="Chọn một quyết định trong danh sách.")
    if not audit:
        sheet.add_data_validation(choices)
        choices.add(f"G4:G{sheet.max_row}")
    sheet.auto_filter.ref = f"A3:M{sheet.max_row}"
    sheet.protection.sheet = True
    sheet.protection.autoFilter = False
    sheet.protection.formatRows = False


def _check_lock(path):
    if path.with_name("~$" + path.name).exists():
        raise ValueError(f"Hãy lưu và đóng {path.name} trong Excel trước khi tiếp tục.")


def write_review(path, result):
    """Create a new workbook only when decisions are needed. Never overwrite a submission."""
    groups = _groups(result)
    if not groups:
        return
    path = Path(path)
    _check_lock(path)
    book = Workbook()
    book.remove(book.active)
    for title, issues in groups.items():
        _write_sheet(book.create_sheet(title), issues, result)
    data = BytesIO()
    book.save(data)
    try:
        with path.open("xb") as out:
            out.write(data.getbuffer())
    except PermissionError as exc:
        raise ValueError(f"Không ghi được {path.name}. Đóng Excel và kiểm tra quyền ghi.") from exc


def _answer(issue, fields, location):
    if not all(isinstance(value, str) for value in fields):
        raise ValueError(f"{location} cần nhập văn bản vào các ô màu vàng.")
    choice, value, note = fields
    decision = DECISIONS.get(choice.strip().casefold())
    if decision is None:
        raise ValueError(f"{location} có quyết định không hợp lệ.")
    if decision == "edit" and not value.strip():
        raise ValueError(f"{location} cần điền giá trị sửa.")
    if decision == "accept":
        if issue["kind"] == "alignment" and not issue["target"].strip():
            raise ValueError(f"{location} thiếu bản VI. Chọn Sửa và điền bản dịch.")
        if value.strip():
            raise ValueError(f"{location} đã có giá trị sửa. Chọn Sửa hoặc xóa giá trị đó.")
    return {"decision": decision, "value": value, "note": note}


def read_review(path, result):
    """Return decisions by ID only after validating every sheet and reference cell."""
    path = Path(path)
    _check_lock(path)
    groups = _groups(result)
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise ValueError(f"Không đọc được {path.name}. Đóng Excel và kiểm tra đường dẫn.") from exc
    try:
        book = load_workbook(BytesIO(raw), data_only=False, keep_links=False)
    except Exception as exc:
        # Malformed OOXML can fail in the ZIP, XML or workbook parser.
        raise ValueError(f"Tệp {path.name} không phải workbook Excel hợp lệ.") from exc
    if set(book.sheetnames) != groups.keys() or len(book.worksheets) != len(groups):
        raise ValueError("Danh sách trang Excel không khớp với các mục cần duyệt.")
    answers = {}
    for sheet in book.worksheets:
        issues = groups[sheet.title]
        if sheet.max_column != len(HEADERS) or sheet.max_row != 3 + len(issues):
            raise ValueError(f"Trang {sheet.title} bị thiếu hoặc thừa dòng, cột.")
        for row, cells in enumerate(sheet.iter_rows(), 1):
            location = f"Trang {sheet.title}, dòng {row}"
            if any(cell.data_type in ("f", "e") for cell in cells):
                raise ValueError(f"{location} chứa công thức hoặc lỗi Excel.")
            values = tuple("" if cell.value is None else cell.value for cell in cells)
            if row == 3 and values != HEADERS:
                raise ValueError(f"{location} sai tiêu đề cột.")
            if row <= 3:
                continue
            key = values[0]
            if key not in issues or key in answers:
                raise ValueError(f"{location} có mã vấn đề thiếu, trùng hoặc sai trang.")
            issue = issues[key]
            if values[:6] + values[9:] != _reference(issue, result) or any(
                isinstance(value, bool) for value in values
            ):
                raise ValueError(f"{location} sai lần chạy, phiên bản, mã băm hoặc nội dung tham chiếu.")
            answers[key] = _answer(issue, values[6:9], location)
    return answers
