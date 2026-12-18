"""Check the static Stage 1 report without a database, web server or real inputs."""

import sys
import unittest
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
try:
    from src.STAGE1_PREPARE_DATA_TRAIN.pipeline import dashboard
finally:
    sys.path.pop(0)


class Page(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.elements = []
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attrs):
        self.elements.append((tag, dict(attrs)))

    def tags(self, name):
        return [attrs for tag, attrs in self.elements if tag == name]

    def links(self):
        return [a["href"] for a in self.tags("a")]


def result(**overrides):
    return dict({
        "run_id": "R_01", "revision": 2, "command": "run", "chapters": "1-3",
        "created_at": "2026-12-16T10:00:00+07:00", "status": "READY",
        "applied": False, "workbook": None, "issues": [],
        "steps": [{"name": "Nguồn", "status": "PASS", "detail": "Đủ tệp"}],
        "metrics": {"Số đoạn": 500}, "next_action": "Kiểm tra rồi nhập.",
    }, **overrides)


class DashboardTest(unittest.TestCase):
    def test_info_is_counted_without_rendering_story_rows(self):
        run = result(status="PASS", issues=[dict(level="INFO", message="private text")] * 1000)
        html = dashboard.render(run, [])
        self.assertIn("1000", html)
        self.assertNotIn("private text", html)
        self.assertFalse(Page(html).tags("select"))

    def test_ready_preview_and_applied(self):
        html = dashboard.render(result(), [])
        self.assertIn('lang="vi"', html)
        for text in ("Sẵn sàng", "Chưa ghi SQL", "Số đoạn", "500", "Đủ tệp", "Kiểm tra rồi nhập."):
            self.assertIn(text, html)
        self.assertFalse(any(link.endswith(".xlsx") for link in Page(html).links()))
        self.assertNotIn("open", Page(html).tags("details")[0])
        html = dashboard.render(result(applied=True, status="APPLIED"), [])
        self.assertIn("Đã ghi SQL", html)
        html = dashboard.render(result(command="export", applied=True, status="APPLIED",
                                       bundle="data/bundle"), [])
        self.assertIn("data/bundle", html)
        self.assertNotIn("Đã ghi SQL", html)

    def test_links_resolve_from_both_offline_locations(self):
        run = result(status="REVIEW", workbook="review-r2.xlsx")
        history = [run, result(run_id="R-00", status="ERROR")]
        base = "file:///tmp/stage1/"
        for latest in (False, True):
            with self.subTest(latest=latest):
                page = Page(dashboard.render(run, history, latest=latest))
                here = base + ("" if latest else "runs/R_01/") + "dashboard.html"
                paths = [urljoin(here, link) for link in page.links()]
                for filename in ("review-r2.xlsx", "result.json", "execution.log"):
                    self.assertIn(base + "runs/R_01/" + filename, paths)
                self.assertIn(base + "runs/R-00/dashboard.html", paths)
                self.assertTrue(all(path.startswith(base) for path in paths))
                self.assertFalse(any("src" in attrs for _, attrs in page.elements))

    def test_action_first_filter_data_and_info_summary(self):
        issues = [
            dict(level="WARNING", chapter=10, kind="glossary", message="Từ mới"),
            dict(level="INFO", message="Không cần hiện từng mục"),
            dict(level="REVIEW", chapter=2, para=9, message="Thiếu VI", action="Xem Excel",
                 step="Căn đoạn", status="REVIEW", source="Hello", target="Xin chào"),
            dict(level="ERROR", message="Lỗi tệp"),
        ]
        html = dashboard.render(result(issues=issues, status="ERROR"), [])
        self.assertLess(html.index("Lỗi tệp"), html.index("Thiếu VI"))
        self.assertLess(html.index("Thiếu VI"), html.index("Từ mới"))
        self.assertLess(html.index("Từ mới"), html.index("Số đoạn"))
        self.assertNotIn("Không cần hiện từng mục", html)
        for text in ("Xem Excel", "Hello", "Xin chào"):
            self.assertIn(text, html)
        page = Page(html)
        fields = {select["name"] for select in page.tags("select")}
        self.assertEqual(fields, {"chapter", "step", "level", "status"})
        rows = [attrs for _, attrs in page.elements if "data-level" in attrs]
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[1]["data-chapter"], "2")
        self.assertEqual(rows[1]["data-step"], "Căn đoạn")
        self.assertEqual(rows[1]["data-level"], "REVIEW")

    def test_text_cannot_inject_html_links_or_unrelated_result_fields(self):
        payload = '</script><img src=x onerror="alert(1)">'
        issue = dict(level="REVIEW", message=payload, source=payload, action=payload,
                     step=payload, chapter=payload, status=payload)
        for unsafe in ("../other.xlsx", r"..\other.xlsx", "javascript:bad.xlsx", "//host/a.xlsx"):
            with self.assertRaises(ValueError):
                dashboard.render(result(run_id=unsafe), [], latest=True)
            run = result(issues=[issue], workbook=unsafe, next_action=payload,
                         metrics={payload: payload}, api_key="DO_NOT_PRINT")
            html = dashboard.render(run, [result(run_id=unsafe)], latest=True)
            page = Page(html)
            self.assertIn("&lt;img", html)
            self.assertNotIn("DO_NOT_PRINT", html)
            self.assertFalse(page.tags("img"))
            self.assertEqual(len(page.tags("script")), 1)
            self.assertFalse(any(link.endswith(".xlsx") or unsafe in link for link in page.links()))
