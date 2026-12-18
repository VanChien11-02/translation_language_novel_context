"""Render a read-only Stage 1 report, including all assets for file:// use."""

import json
import re
from base64 import b64encode
from collections import Counter
from hashlib import sha256
from html import escape
from urllib.parse import quote


_LABELS = {
    "ERROR": "Lỗi", "REVIEW": "Chờ duyệt", "WARNING": "Cảnh báo", "INFO": "Thông tin",
    "READY": "Sẵn sàng", "APPLIED": "Đã áp dụng", "PASS": "Đạt", "PENDING": "Đang chờ",
    "RESOLVED": "Đã xử lý", "SKIPPED": "Đã bỏ qua", "NOT_RUN": "Chưa chạy",
    "alignment": "Căn đoạn", "character": "Nhân vật", "glossary": "Thuật ngữ",
    "pronoun": "Xưng hô", "validation": "Kiểm tra", "check": "Kiểm tra nguồn",
    "align": "Căn đoạn", "qa": "Kiểm tra chất lượng", "ingest": "Nhập dữ liệu",
    "audit-seed": "Đối chiếu seed", "suggest": "Gợi ý seed", "prepare": "Nhãn cũ", "run": "Tự động", "replay": "Chạy lại", "export": "Xuất dữ liệu",
}
_ORDER = {"ERROR": 0, "REVIEW": 1, "WARNING": 2}


def _text(value):
    return escape(str(value)) if value is not None else ""


def _label(value):
    return _text(_LABELS.get(value, value))


def _badge(status):
    return f'<span class="badge" data-code="{_text(status)}">{_label(status)}</span>'


def _stats(items):
    return '<dl>' + "".join(
        f"<div><dt>{_text(label)}</dt><dd>{_text(value)}</dd></div>"
        for label, value in items.items()
    ) + "</dl>"


def _issue(issue):
    level = issue["level"]
    step = issue.get("step") or issue.get("kind") or ""
    status = issue.get("status") or ("PENDING" if level in ("ERROR", "REVIEW") else "WARNING")
    chapter = _text(issue.get("chapter") or "")
    para = _text(issue.get("para") or "")
    location = " · ".join(part for part in (
        "Chương " + chapter if chapter else "", "Đoạn " + para if para else "",
        _label(step), _text(issue.get("id")),
    ) if part)
    excerpts = "".join(
        f'<p lang="{lang}"><b>{lang.upper()}</b> {_text(issue[key])}</p>'
        for lang, key in (("en", "source"), ("vi", "target")) if issue.get(key)
    )
    if issue.get("seed_check"):
        excerpts = "".join(f'<p><b>{label}</b> {_text(issue[key])}</p>'
                           for label, key in (("Seed", "source"), ("SQL / Đối chiếu", "target")) if issue.get(key))
    elif excerpts:
        excerpts = f"<details><summary>Xem trích đoạn</summary>{excerpts}</details>"
    state = _label(status) if status != level else ""
    return f"""<li data-level="{_text(level)}" data-step="{_text(step)}"
      data-status="{_text(status)}" data-chapter="{chapter}">
      <div class="row">{_badge(level)} {state} <span>{location}</span></div>
      <h3>{_text(issue.get("message"))}</h3><p>{_text(issue.get("action"))}</p>{excerpts}</li>"""


def _issues(items):
    rows = sorted((i for i in items if i["level"] in _ORDER), key=lambda i: _ORDER[i["level"]])
    if not rows:
        return ""
    filters = "".join(
        f'<label>{label}<select name="{field}"><option value="">Tất cả</option></select></label>'
        for field, label in (("chapter", "Chương"), ("step", "Bước"),
                             ("level", "Mức độ"), ("status", "Trạng thái"))
    )
    return f"""<section><h2>Vấn đề cần xem</h2>
    <div id="filters" class="row" hidden>{filters}
    <button type="button">Xóa bộ lọc</button><output aria-live="polite"></output></div>
    <ol>{"".join(map(_issue, rows))}</ol></section>"""


def _step(step):
    expanded = " open" if step["status"] in _ORDER else ""
    return f"""<details{expanded}><summary>{_badge(step["status"])} {_label(step["name"])}</summary>
    <p>{_text(step.get("detail"))}</p></details>"""


def _history(history, root):
    rows = []
    for run in history:
        run_id = run["run_id"]
        if not re.fullmatch(r"[A-Za-z0-9_-]+", run_id):
            continue
        rows.append(f"""<tr>
        <th scope="row"><a href="{root}runs/{run_id}/dashboard.html">{run_id}</a>
        · v{_text(run["revision"])}</th>
        <td>{_text(run["created_at"])}</td><td>{_label(run["command"])}</td>
        <td>{_text(run["chapters"])}</td><td>{_badge(run["status"])}</td></tr>""")
    if not rows:
        return "<p>Chưa có lịch sử.</p>"
    return f"""<div class="scroll" tabindex="0" role="region" aria-label="Các lần chạy">
    <table><thead><tr><th>Mã lần chạy</th><th>Thời gian</th><th>Lệnh</th>
    <th>Chương</th><th>Trạng thái</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div>"""


def render(result: dict, history: list[dict], *, latest: bool = False) -> str:
    """Return the index or run-local HTML. Only trusted relative paths become links."""
    run_id = result["run_id"]
    if not re.fullmatch(r"[A-Za-z0-9_-]+", run_id):
        raise ValueError("Mã lần chạy không hợp lệ")
    root = "" if latest else "../../"
    folder = f"runs/{run_id}/" if latest else ""
    workbook = result.get("workbook")
    excel = ""
    if workbook and re.fullmatch(r"[\w -][\w .-]*\.xlsx", workbook):
        excel = f'<a class="primary" href="{folder}{quote(workbook)}">Mở Excel cần duyệt</a>'
    sql = "Đã ghi SQL" if result["applied"] and result["command"] != "export" else "Chưa ghi SQL"
    bundle = result.get("bundle")
    export = "Gói dữ liệu · " + _text(bundle) if bundle else "Chưa xuất bundle"
    issues = result["issues"]
    counts = Counter(i["level"] for i in issues)
    stats = _stats({_LABELS[key]: counts[key] for key in (*_ORDER, "INFO")})
    chapters = _text(result["chapters"])
    heading = f"Chương {chapters}" if chapters else "Chuẩn bị dữ liệu"
    if result["command"] == "audit-seed":
        heading = "Đối chiếu seed và nhãn lịch sử"
    digest = b64encode(sha256(_SCRIPT.encode()).digest()).decode()
    return f"""<!doctype html>
<html lang="vi"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; base-uri 'none';
form-action 'none'; style-src 'unsafe-inline'; script-src 'sha256-{digest}'">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Stage 1 · {heading} · {run_id}</title><style>{_CSS}</style></head>
<body><header class="row"><a href="{root}dashboard.html">Stage 1 · Chuẩn bị dữ liệu</a>
<a href="#history">Lịch sử</a></header>
<main><div class="row"><h1>{heading}</h1>{_badge(result["status"])}</div>
<p>{_label(result["command"])} · {run_id} · Phiên bản {_text(result["revision"])} · {_text(result["created_at"])}</p>
<p>{sql} · {export}</p>
<section class="next"><h2>Việc tiếp theo</h2><p>{_text(result["next_action"])}</p>
<div class="row">{excel}<a href="{folder}result.json">Kết quả JSON</a>
<a href="{folder}execution.log">Nhật ký</a><a href="#steps">Các bước</a></div></section>
{stats}{_issues(issues)}
<section id="steps"><h2>Các bước thực hiện</h2>{"".join(map(_step, result["steps"]))}</section>
{_stats(result["metrics"]) if result["metrics"] else ""}
<section id="history"><h2>Lịch sử chạy</h2>{_history(history, root)}</section>
</main><script>{_SCRIPT}</script></body></html>"""


_CSS = """
* {box-sizing:border-box}
body {max-width:1080px; margin:auto; padding:0 4% 3rem; color:#193342; background:#f3f6f7;
  font:1rem/1.55 system-ui,sans-serif; overflow-wrap:anywhere}
header {justify-content:space-between; padding:1.2rem 0; border-bottom:1px solid #ccdadd; margin-bottom:1.5rem}
a,summary {color:#00655c; font-weight:600; text-underline-offset:3px}
.row {display:flex; flex-wrap:wrap; align-items:center; gap:.6rem 1rem}
[hidden] {display:none}
h1,h2,h3,p,ol,dd {margin:0}
h1 {font-size:clamp(1.6rem,4vw,2.3rem)}
h2 {font-size:1.25rem; margin-bottom:.75rem}
h3 {font-size:1.05rem; margin-top:.5rem}
p {white-space:pre-wrap}
main>p,li .row,dt {color:#4a6170; font-size:.93rem}
section,dl {background:white; border:1px solid #d7e1e3; border-radius:14px; padding:1.25rem; margin:1rem 0}
.next {background:#113948; color:white}
.next a {color:#b3f3e8}
.next .row {margin-top:1rem}
.next .primary {padding:.55rem .9rem; border-radius:7px; background:#b3f3e8; color:#10323a; text-decoration:none}
dl {display:grid; gap:.75rem; grid-template-columns:repeat(auto-fit,minmax(min(8rem,100%),1fr))}
dd {font-size:1.3rem; font-weight:650; font-variant-numeric:tabular-nums}
.badge {display:inline-block; padding:.18rem .65rem; border-radius:5rem; font-weight:650;
  color:#324d60; background:#e9eff3; font-size:.9rem}
[data-code=PASS],[data-code=READY],[data-code=APPLIED] {background:#d8f5ea; color:#005942}
[data-code=REVIEW] {background:#e9e5ff; color:#483097}
[data-code=WARNING] {background:#fff0cd; color:#764200}
[data-code=ERROR] {background:#ffe2e1; color:#962237}
#filters {align-items:end; margin-bottom:1rem}
label {max-width:100%; font-size:.9rem; font-weight:600}
select,button {display:block; max-width:100%; font:inherit; padding:.45rem; color:inherit;
  background:white; border:1px solid #788c95; border-radius:6px}
summary,button {cursor:pointer}
ol {padding:0; list-style:none}
li,details,th,td {padding:.85rem 0; border-top:1px solid #dce5e7}
li details {padding:.45rem 0 0; border:none}
details p {margin-top:.4rem}
.scroll {overflow-x:auto}
table {border-collapse:collapse; width:100%; text-align:left; white-space:nowrap}
th,td {padding-right:1rem}
"""


_SCRIPT = """
const filters = document.getElementById('filters');
if (filters) {
  const rows = [...document.querySelectorAll('li[data-level]')];
  const selects = [...filters.querySelectorAll('select')];
  const labels = """ + json.dumps(_LABELS, ensure_ascii=False) + """;
  for (const select of selects) {
    const values = new Set(rows.map(row => row.dataset[select.name]));
    for (const value of values) {
      if (value) select.add(new Option(Object.hasOwn(labels, value) ? labels[value] : value, value));
    }
  }
  function filter() {
    let count = 0;
    for (const row of rows) {
      row.hidden = selects.some(s => s.value && s.value !== row.dataset[s.name]);
      if (!row.hidden) count++;
    }
    filters.querySelector('output').textContent = count + ' / ' + rows.length + ' mục';
  }
  filters.addEventListener('change', filter);
  filters.querySelector('button').addEventListener('click', () => {
    selects.forEach(s => s.value = '');
    filter();
  });
  filter();
  filters.hidden = false;
}
"""
