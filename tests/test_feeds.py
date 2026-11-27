"""Tests for the demo feeds and the MCP bridge. Standard library only, no Docker:

    python3 -m unittest discover -s tests
"""
import http.client
import io
import json
import sys
import threading
import unittest
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "feeds"))
sys.path.insert(0, str(ROOT / "mcp"))

import feeds  # noqa: E402
import taxiql_mcp  # noqa: E402

TODAY = date(2026, 3, 4)


def brain():
    return feeds.Brain(today=TODAY, tz=timezone.utc)


class DemoDataTest(unittest.TestCase):
    def test_sizes_match_the_readme(self):
        b = brain()
        self.assertEqual((len(b.people), len(b.companies), len(b.meetings), len(b.commitments)), (15, 8, 20, 25))

    def test_every_reference_resolves(self):
        b = brain()
        emails = {p["email"] for p in b.people}
        company_ids = {c["company_id"] for c in b.companies}
        meeting_ids = {m["meeting_id"] for m in b.meetings}
        for p in b.people:
            self.assertIn(p["company_id"], company_ids)
        for m in b.meetings:
            for a in m["_attendees"]:
                self.assertIn(a, emails, m["meeting_id"])
        for c in b.commitments:
            self.assertIn(c["counterparty"], emails, c["commitment_id"])
            self.assertIn(c["meeting_id"], meeting_ids)
        for n in b.notes:
            self.assertIn(n["about"], emails)
            self.assertIn(n["meeting_id"], meeting_ids)


class CalendarTest(unittest.TestCase):
    def test_today_has_meetings_and_leaves_me_out(self):
        rows = brain().attendees_in("today")
        self.assertTrue(rows)
        self.assertTrue(all(r["start"].startswith("2026-03-04") for r in rows))
        self.assertNotIn("sam@fernwood.example", {r["email"] for r in rows})

    def test_unknown_window_is_rejected(self):
        with self.assertRaises(feeds.BadRequest):
            brain().meetings_in("someday")

    def test_meetings_with_a_person_are_newest_first_with_tense(self):
        rows = brain().meetings_with("GRACE@brightwater.example")
        self.assertEqual([r["start"] for r in rows], sorted((r["start"] for r in rows), reverse=True))
        self.assertEqual({r["tense"] for r in rows}, {"past", "upcoming"})


class NotesTest(unittest.TestCase):
    def test_what_i_owe_is_open_only_and_flags_overdue(self):
        rows = brain().what_i_owe("priya@haldenfreight.example")
        self.assertEqual([r["commitment_id"] for r in rows], ["k-01", "k-22"])
        self.assertTrue(rows[0]["overdue"])
        self.assertFalse(rows[1]["overdue"])

    def test_done_commitments_never_count_as_overdue(self):
        self.assertFalse(any(c["overdue"] for c in brain().commitments_due("done")))

    def test_hop_rows_do_not_carry_the_hop_key(self):
        row = brain().what_i_owe("priya@haldenfreight.example")[0]
        self.assertNotIn("counterparty", row)


class CrmTest(unittest.TestCase):
    def test_find_people_by_name_or_email(self):
        b = brain()
        self.assertEqual([p["person_id"] for p in b.find_people("priya")], ["p-04"])
        self.assertEqual([p["person_id"] for p in b.find_people("daniel.cho@")], ["p-07"])
        self.assertEqual(len(b.find_people("")), 15)

    def test_unknown_email_is_not_found(self):
        with self.assertRaises(feeds.NotFound):
            brain().person_by_email("nobody@example.com")


class FeedsHttpTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), feeds.Handler)
        cls.server.RequestHandlerClass.log_message = lambda *a: None
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def get(self, path):
        try:
            with urllib.request.urlopen(self.base + path, timeout=5) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.loads(e.read())

    def test_every_route_in_the_taxi_is_served(self):
        taxi = (ROOT / "taxi" / "src" / "sources.taxi").read_text()
        for path in feeds.ROUTES:
            source, rest = path.split("/", 2)[1:]
            self.assertIn(f'baseUrl = "http://feeds:8790/{source}"', taxi)
            self.assertIn(f'url = "/{rest}?', taxi, path)

    def test_lookups(self):
        self.assertEqual(self.get("/crm/people/by-email?email=priya%40haldenfreight.example")[1]["person_id"], "p-04")
        self.assertEqual(self.get("/calendar/meetings?window=bad")[0], 400)
        self.assertEqual(self.get("/crm/companies/by-id?id=c-99")[0], 404)
        self.assertEqual(self.get("/nope")[0], 404)

    def test_calls_capture_source_fields_and_exclude_housekeeping(self):
        paths = ["/calendar/meetings?window=today", "/crm/people?q=absent",
                 "/wiki/pages/by-id?id=person/priya-natarajan", "/notes/commitments?window=invalid"]
        with patch.object(feeds, "CALLS", feeds.CallLog()):
            self.get("/health")
            responses = [self.get(path) for path in paths]
            self.assertEqual(self.get("/_calls?since=invalid")[0], 400)
            status, calls = self.get("/_calls?since=0")
            self.assertEqual(self.get("/_calls")[1], calls)
            cutoff = calls[-1]["time"]
            self.assertEqual(self.get(f"/_calls?since={cutoff}")[1], [c for c in calls if c["time"] >= cutoff])
            self.assertEqual(self.get(f"/_calls?since={cutoff + 1}")[1], [])

        self.assertEqual(status, 200)
        self.assertEqual([c["path"] for c in calls], paths)
        self.assertEqual([c["source"] for c in calls], ["calendar", "crm", "wiki", "notes"])
        self.assertEqual([c["status"] for c in calls], [200, 200, 200, 400])
        self.assertEqual([c["rows"] for c in calls], [len(responses[0][1]), 0, 1, 0])
        self.assertTrue(all(c["method"] == "GET" and c["ms"] >= 0 for c in calls))
        self.assertEqual([c["time"] for c in calls], sorted(c["time"] for c in calls))


class CallLogTest(unittest.TestCase):
    def test_default_buffer_drops_oldest_and_keeps_500_calls(self):
        log = feeds.CallLog()
        for n in range(505):
            log.record("wiki", "GET", f"/wiki/pages?id={n}", 1, 2, 200)

        records = log.since(0)

        self.assertEqual(len(records), 500)
        self.assertEqual(records[0]["path"], "/wiki/pages?id=5")
        self.assertEqual(records[-1]["path"], "/wiki/pages?id=504")

    def test_concurrent_snapshots_are_ordered_and_bounded(self):
        log = feeds.CallLog(20)

        def record_and_read(n):
            log.record("notes", "GET", f"/notes/notes?q={n}", 1, 1, 200)
            return [call["time"] for call in log.since(0)]

        with ThreadPoolExecutor(max_workers=8) as pool:
            snapshots = list(pool.map(record_and_read, range(80)))

        self.assertTrue(all(0 < len(s) <= 20 and s == sorted(s) for s in snapshots))
        self.assertEqual(len({c["path"] for c in log.since(0)}), 20)


class FakeOrbital(BaseHTTPRequestHandler):
    def do_POST(self):
        query = self.rfile.read(int(self.headers["Content-Length"])).decode()
        ok = "find" in query
        body = json.dumps([{"name": "Priya"}] if ok else {"message": "Compilation error: expected find"}).encode()
        status, body = getattr(self.server, "reply", (200 if ok else 400, body))
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class McpBridgeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.orbital = ThreadingHTTPServer(("127.0.0.1", 0), FakeOrbital)
        threading.Thread(target=cls.orbital.serve_forever, daemon=True).start()
        orbital_url = patch.object(taxiql_mcp, "ORBITAL_URL", f"http://127.0.0.1:{cls.orbital.server_port}")
        orbital_url.start()
        cls.addClassCleanup(orbital_url.stop)
        cls.bridge = ThreadingHTTPServer(("127.0.0.1", 0), taxiql_mcp.Handler)
        threading.Thread(target=cls.bridge.serve_forever, daemon=True).start()
        cls.addClassCleanup(cls.bridge.server_close)
        cls.addClassCleanup(cls.bridge.shutdown)

    @classmethod
    def tearDownClass(cls):
        cls.orbital.shutdown()
        cls.orbital.server_close()

    def rpc(self, method, params=None, mid=1):
        return taxiql_mcp.handle_rpc({"jsonrpc": "2.0", "id": mid, "method": method, "params": params or {}})

    def direct_query(self, query):
        conn = http.client.HTTPConnection("127.0.0.1", self.bridge.server_port, timeout=5)
        try:
            conn.request("POST", f"{taxiql_mcp.BASE}/taxiql", query)
            response = conn.getresponse()
            return response.status, json.load(response)
        finally:
            conn.close()

    def test_orbital_reads_are_bounded_before_decoding_even_for_errors(self):
        for status in (200, 422, 503):
            with self.subTest(status=status):
                stream = io.BytesIO(b"\xff" * 1000)
                stream.read = Mock(wraps=stream.read)
                stream.getcode = lambda: status
                error = urllib.error.HTTPError("http://orbital.example", status, "", {}, stream)
                with patch.object(taxiql_mcp, "MAX_ORBITAL_BYTES", 100), patch.object(
                        urllib.request, "urlopen", return_value=stream, side_effect=error if status >= 400 else None):
                    with self.assertRaisesRegex(taxiql_mcp.QueryError, "size limit"):
                        taxiql_mcp.run_taxiql("find { x }")

                stream.read.assert_called_once_with(101)

    def test_direct_route_accepts_exact_cap_and_hides_oversize_errors(self):
        data = b'{"name":"Priya"}'
        with patch.object(taxiql_mcp, "MAX_ORBITAL_BYTES", len(data)):
            with patch.object(self.orbital, "reply", (200, data), create=True):
                accepted = self.direct_query("find { x }")
            with patch.object(self.orbital, "reply", (200, data + b" "), create=True):
                rejected = self.direct_query("find { x }")

        self.assertEqual(accepted, (200, {"name": "Priya"}))
        self.assertEqual(rejected, (502, {"error": "Orbital is not answering right now."}))

    def test_direct_route_preserves_orbital_client_error(self):
        with patch.object(self.orbital, "reply", (422, b'{"message":"Unknown type brain.Persno"}'), create=True):
            status, data = self.direct_query("typo")

        self.assertEqual(status, 400)
        self.assertEqual(data["error"], "Orbital answered 422: Unknown type brain.Persno")

    def test_direct_route_hides_upstream_failures_while_tool_keeps_details(self):
        for reply in ((503, b'{"message":"offline at private.example"}'), (200, b"private.example is down"),
                      (200, b"\xffprivate.example")):
            with self.subTest(reply=reply), patch.object(self.orbital, "reply", reply, create=True):
                direct = self.direct_query("find { x }")
                tool = taxiql_mcp.call_tool("company_brain_query", {"taxiql": "find { x }"})

                self.assertEqual(direct, (502, {"error": "Orbital is not answering right now."}))
                self.assertTrue(tool["isError"])
                if reply[0] == 503:
                    self.assertIn("private.example", tool["content"][0]["text"])

    def test_direct_route_hides_connection_errors(self):
        failure = urllib.error.URLError("cannot connect to private.example")
        with patch.object(urllib.request, "urlopen", side_effect=failure):
            direct = self.direct_query("find { x }")
            tool = taxiql_mcp.call_tool("company_brain_query", {"taxiql": "find { x }"})

        self.assertEqual(direct, (502, {"error": "Orbital is not answering right now."}))
        self.assertIn(taxiql_mcp.ORBITAL_URL, tool["content"][0]["text"])

    def test_empty_reply_preserves_tool_convention_and_fails_public_json_route(self):
        with patch.object(self.orbital, "reply", (200, b"  "), create=True):
            direct = self.direct_query("find { x }")
            tool = taxiql_mcp.call_tool("company_brain_query", {"taxiql": "find { x }"})

        self.assertEqual(direct, (502, {"error": "Orbital is not answering right now."}))
        self.assertEqual(json.loads(tool["content"][0]["text"]), [])

    def test_initialize_and_list_tools(self):
        init = self.rpc("initialize", {"protocolVersion": "2025-06-18"})["result"]
        self.assertEqual(init["protocolVersion"], "2025-06-18")
        names = [t["name"] for t in self.rpc("tools/list")["result"]["tools"]]
        self.assertEqual(names, ["company_brain_model", "company_brain_query"])

    def test_notifications_get_no_answer(self):
        self.assertIsNone(taxiql_mcp.handle_rpc({"jsonrpc": "2.0", "method": "notifications/initialized"}))

    def test_query_passes_rows_and_errors_through(self):
        good = self.rpc("tools/call", {"name": "company_brain_query", "arguments": {"taxiql": "find { x }"}})
        self.assertEqual(json.loads(good["result"]["content"][0]["text"]), [{"name": "Priya"}])
        bad = self.rpc("tools/call", {"name": "company_brain_query", "arguments": {"taxiql": "oops"}})
        self.assertTrue(bad["result"]["isError"])
        self.assertIn("expected find", bad["result"]["content"][0]["text"])

    def test_model_tool_includes_the_taxi(self):
        text = self.rpc("tools/call", {"name": "company_brain_model"})["result"]["content"][0]["text"]
        self.assertIn("closed model MeetingAttendee", text)
        self.assertIn("service NotesApi", text)

    def test_origins(self):
        self.assertTrue(taxiql_mcp.origin_allowed(None))
        self.assertTrue(taxiql_mcp.origin_allowed("http://localhost:8000"))
        self.assertTrue(taxiql_mcp.origin_allowed("null"))
        self.assertFalse(taxiql_mcp.origin_allowed("https://evil.example"))


if __name__ == "__main__":
    unittest.main()
