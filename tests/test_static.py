"""Recording and publication of the static demo, without Orbital or a browser."""
import contextlib
import io
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from unittest.mock import Mock, call, patch

from scripts import export_static


class PageLinks(HTMLParser):
    def __init__(self, file):
        super().__init__()
        self.root = {}
        self.urls = []
        self.feed(file.read_text(encoding="utf-8"))

    def handle_starttag(self, tag, attrs):
        if tag == "html":
            self.root = dict(attrs)
        self.urls.extend(value for key, value in attrs if key in ("href", "src", "action"))


class StaticExportTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.out = Path(temp.name) / "site"
        self.base = "https://demo.example"
        self.question = {"title": "Who is this?", "subtitle": "CRM", "taxiql": "find { brain.Person[] }"}
        self.trace = [{"source": source, "method": "GET", "path": "/" + source, "ms": 1, "rows": 1, "status": 200}
                      for source in ("calendar", "crm", "notes")]
        self.answer = {"taxiql": self.question["taxiql"], "result": [{"name": "Priya Natarajan"}],
                       "calls": self.trace, "ms": 3}
        self.query = "given { brain.NameQuery = 'priya' }\nfind { brain.Person[] }  "
        self.company_query = self.query.replace("priya", "halden freight")
        self.map = {"find { brain.MeetingAttendee[] }": [{"meeting": "Quarterly review"}],
                    self.query: self.answer["result"], self.company_query: []}
        self.meeting = datetime.now(timezone.utc)
        patches = contextlib.ExitStack()
        self.addCleanup(patches.close)
        patches.enter_context(contextlib.redirect_stdout(io.StringIO()))
        patches.enter_context(patch.object(export_static.time, "sleep"))
        self.http = patches.enter_context(patch.object(export_static, "get_json"))
        self.apps = patches.enter_context(patch.object(export_static, "record_apps", return_value=(self.map, self.meeting)))
        self.http.side_effect = [[self.question], self.answer]

    def export(self):
        with patch.object(export_static, "search_terms", return_value=["priya", "halden freight"]):
            export_static.export_site(self.base, self.out)

    def test_exact_app_request_and_response_round_trip(self):
        del self.map[self.query], self.map[self.company_query]
        response = Mock(ok=True)
        response.request.post_data = self.query
        response.json.return_value = [{"name": "Priya Natarajan", "promises": [{"text": "Check the estimate"}]}]
        export_static.capture_answer(self.map, response, self.query, "Priya")
        response.request.post_data = self.company_query
        response.json.return_value = []
        export_static.capture_answer(self.map, response, self.company_query, "Halden Freight")

        self.export()

        saved = json.loads((self.out / "apps/answers.json").read_text(encoding="utf-8"))
        self.assertEqual(saved, self.map)
        self.assertEqual(saved[self.query][0]["promises"], [{"text": "Check the estimate"}])
        self.assertEqual(saved[self.company_query], [])
        self.assertNotIn(self.query.strip(), saved)

    def test_every_question_carries_its_live_answer_and_trace(self):
        second = dict(self.question, title="What is due?", taxiql="find { brain.Commitment[] }")
        reply = dict(self.answer, taxiql=second["taxiql"], result=[{"text": "Check the estimate"}])
        self.http.side_effect = [[self.question, second], self.answer, reply]

        self.export()

        snapshot = json.loads((self.out / "snapshot.json").read_text(encoding="utf-8"))
        self.assertEqual(snapshot["questions"], [{**self.question, **self.answer}, {**second, **reply}])
        self.assertIsNotNone(datetime.fromisoformat(snapshot["recorded_at"]).utcoffset())
        self.assertEqual(self.http.call_args_list, [call(self.base + "/api/questions"),
                         call(self.base + "/api/ask", {"taxiql": self.question["taxiql"]}),
                         call(self.base + "/api/ask", {"taxiql": second["taxiql"]})])

    def test_failed_later_question_creates_no_site(self):
        self.http.side_effect = [[self.question, self.question], self.answer, OSError("Query failed")]

        with self.assertRaisesRegex(OSError, "Query failed"):
            self.export()

        self.assertFalse(self.out.exists())
        self.apps.assert_not_called()

    def test_incomplete_or_mismatched_trace_creates_no_site(self):
        for change in ({"result": None}, {"result": {"error": "Query failed"}}, {"calls": []}, {"calls": [{}]},
                       {"calls": self.trace[:1]}, {"ms": None}, {"taxiql": "some other query"}):
            with self.subTest(change=change):
                self.http.side_effect = [[self.question], dict(self.answer, **change)]

                with self.assertRaises(ValueError):
                    self.export()

                self.assertFalse(self.out.exists())

    def test_failed_app_query_keeps_previous_recording(self):
        self.export()
        before = {p: p.read_bytes() for p in self.out.rglob("*") if p.is_file()}
        self.http.side_effect = [[self.question], dict(self.answer, ms=400)]
        self.apps.side_effect = ValueError("Lookup failed")

        with self.assertRaisesRegex(ValueError, "Lookup failed"):
            self.export()

        self.assertEqual({p: p.read_bytes() for p in self.out.rglob("*") if p.is_file()}, before)

    def test_failed_or_mismatched_app_response_is_never_stored(self):
        self.map.clear()
        response = Mock(ok=False, status=502)
        response.request.post_data = self.query
        response.json.return_value = {"error": "Query failed"}

        with self.assertRaisesRegex(ValueError, "HTTP 502"):
            export_static.capture_answer(self.map, response, self.query, "Today")
        response.ok = True
        with self.assertRaisesRegex(ValueError, "list of rows"):
            export_static.capture_answer(self.map, response, self.query, "Today")
        with self.assertRaisesRegex(ValueError, "mismatched"):
            export_static.capture_answer(self.map, response, self.query.strip(), "Today")

        self.assertFalse(self.map)

    def test_missing_app_query_creates_no_site(self):
        del self.map[self.company_query]

        with self.assertRaisesRegex(ValueError, "app recording is incomplete"):
            self.export()

        self.assertFalse(self.out.exists())

    def test_landing_page_and_apps_have_static_flag_and_portable_links(self):
        self.export()

        snapshot = json.loads((self.out / "snapshot.json").read_text(encoding="utf-8"))
        landing = PageLinks(self.out / "index.html")
        for page in [landing, *(PageLinks(p) for p in (self.out / "apps").glob("*.html"))]:
            self.assertEqual(page.root["data-recorded-at"], snapshot["recorded_at"])
            for url in page.urls:
                self.assertFalse(url.startswith(("/", "http:")), url)
        for name in export_static.APP_FILES:
            self.assertIn(f"apps/{name}?snapshot=answers.json", landing.urls)
        self.assertNotIn("data-recorded-at", PageLinks(export_static.ROOT / "demo/site/index.html").root)

    def test_export_replaces_previous_site(self):
        self.export()
        self.http.side_effect = [[self.question], dict(self.answer, ms=123)]

        self.export()

        snapshot = json.loads((self.out / "snapshot.json").read_text(encoding="utf-8"))
        self.assertEqual(snapshot["questions"][0]["ms"], 123)
        self.assertEqual({p.name for p in self.out.parent.iterdir()}, {"site"})

    def test_export_copies_the_screenshots_and_can_replace_them(self):
        # Arrange
        shots = sorted(p.name for p in (export_static.ROOT / "demo/site/screenshots").glob("*.png"))
        self.export()
        self.http.side_effect = [[self.question], self.answer]

        # Act
        self.export()

        # Assert
        self.assertTrue(shots)
        self.assertEqual(sorted(p.name for p in (self.out / "screenshots").iterdir()), shots)

    def test_export_keeps_unrelated_files(self):
        self.out.mkdir()
        keep = self.out / "keep.txt"
        keep.write_text("keep")

        with self.assertRaisesRegex(ValueError, "output directory"):
            self.export()

        self.assertEqual(keep.read_text(), "keep")
        self.http.assert_not_called()

    def test_recording_may_not_span_feed_days(self):
        self.apps.return_value = (self.map, self.meeting - timedelta(days=1))

        with self.assertRaisesRegex(ValueError, "date changed"):
            self.export()

        self.assertFalse(self.out.exists())

    def test_search_terms_cover_names_surnames_full_names_and_companies_once(self):
        crm = {"people": [{"name": "Priya Natarajan"}, {"name": "Ben Whitfield"}],
               "companies": [{"name": "Halden Freight"}]}

        terms = export_static.search_terms(crm)

        self.assertEqual(terms, ["priya", "natarajan", "priya natarajan", "ben", "whitfield",
                                 "ben whitfield", "halden freight"])
