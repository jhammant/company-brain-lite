"""Exercise the public demo over HTTP with separate, ephemeral MCP and feeds servers."""
import http.client
import io
import json
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from html.parser import HTMLParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import call, patch
from urllib.parse import parse_qs, urlsplit

from demo import server
from scripts import wait_demo

ROOT = Path(__file__).resolve().parent.parent
TITLES = [
    "What do I owe the people I'm meeting in the next seven days, and where do they work?",
    "Who is Priya?",
    "Everything overdue, both ways",
    "Every company, its stage and owner, and the people we know there",
    "Search the wiki, then follow each hit to the CRM: who is it, and where do they work?",
    "The people I'm meeting in the next seven days, with what the wiki says about each and what I owe them.",
    "Every customer and prospect with its wiki page and the people we know there.",
    "One page in full, for when the lede is not enough.",
]


def request(port, method, path, body=None, headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        try:
            conn.request(method, path, body=body, headers=headers or {})
        except BrokenPipeError:
            # An origin or size check can send its final response before the client writes the body.
            pass
        response = conn.getresponse()
        return response.status, dict(response.getheaders()), response.read()
    finally:
        conn.close()


class FakeHandler(BaseHTTPRequestHandler):
    def reply(self, status, data):
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


class FakeMcp(FakeHandler):
    def do_POST(self):
        if self.path != "/taxiql":
            return self.reply(404, b"")
        query = self.rfile.read(int(self.headers["Content-Length"]))
        self.server.queries.append(query)
        self.server.entered.set()
        self.server.resume.wait(3)
        if query == b"typo":
            return self.reply(400, b'{"error":"Orbital answered 400: Unknown type brain.Persno"}')
        if self.server.calls_sources and query != server.PROBE:
            for path in ("/calendar/attendees?window=today", "/crm/people?q=priya"):
                request(self.server.feeds_port, "GET", path)
        self.reply(self.server.query_status, self.server.answer)

    def do_GET(self):
        self.reply(self.server.health if self.path == "/health" else 404, b'{"ok":true}')


class FakeFeeds(FakeHandler):
    def do_GET(self):
        url = urlsplit(self.path)
        if url.path == "/_calls":
            since = int(parse_qs(url.query)["since"][0])
            self.server.since.append(since)
            # Return extra calls on both sides to ensure the demo enforces the whole window itself.
            calls = [{"time": since - 1}, *self.server.calls, {"time": server.epoch_ms() + 1000}]
            self.reply(self.server.trace_status, json.dumps(calls).encode())
        else:
            self.server.calls.append({"time": server.epoch_ms(), "source": url.path.split("/")[1],
                                      "method": "GET", "path": self.path, "rows": 1, "ms": 0, "status": 200})
            self.reply(200, b"[]")


class HTMLResources(HTMLParser):
    def __init__(self, data):
        super().__init__()
        self.resources = []
        self.scripts_in_head = []
        self.in_head = False
        self.feed(data.decode())

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "head":
            self.in_head = True
        if tag != "a":
            self.resources.extend(attrs[key] for key in ("href", "src") if key in attrs)
        if tag == "script" and self.in_head and "src" in attrs:
            self.scripts_in_head.append(attrs)

    def handle_endtag(self, tag):
        if tag == "head":
            self.in_head = False


class PublicDemoTest(unittest.TestCase):
    @classmethod
    def start(cls, handler, server_class=ThreadingHTTPServer):
        httpd = server_class(("127.0.0.1", 0), handler)
        cls.addClassCleanup(httpd.server_close)
        cls.addClassCleanup(httpd.shutdown)
        threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        return httpd

    @classmethod
    def setUpClass(cls):
        cls.feeds = cls.start(FakeFeeds)
        cls.mcp = cls.start(FakeMcp)
        cls.mcp.feeds_port = cls.feeds.server_port

        class QuietDemo(server.Handler):
            def log_message(self, *args):
                pass

        with patch.dict("os.environ", {}, clear=True):
            cls.httpd = cls.start(QuietDemo, server.DemoServer)

    def setUp(self):
        self.feeds.calls = []
        self.feeds.since = []
        self.feeds.trace_status = 200
        self.mcp.answer = b'[{ "name": "Priya", "promises": ["Send the estimate"] }]'
        self.mcp.health = self.mcp.query_status = 200
        self.mcp.queries = []
        self.mcp.entered = threading.Event()
        self.mcp.resume = threading.Event()
        self.mcp.resume.set()
        self.mcp.calls_sources = True
        env = {"MCP_URL": f"http://127.0.0.1:{self.mcp.server_port}",
               "FEEDS_URL": f"http://127.0.0.1:{self.feeds.server_port}"}
        self.environment = patch.dict("os.environ", env, clear=True)
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.httpd.demo = server.Demo()

    def get(self, path):
        return request(self.httpd.server_port, "GET", path)

    def post(self, path, body, headers=None):
        return request(self.httpd.server_port, "POST", path, body, headers)

    def test_questions_from_both_real_files(self):
        status, _, data = self.get("/api/questions")
        questions = json.loads(data)

        self.assertEqual(status, 200)
        self.assertEqual([q["title"] for q in questions], TITLES)
        self.assertEqual(len(questions), 8)
        self.assertEqual(questions[0]["subtitle"], "calendar (attendees) -> CRM (person, company) -> notes (my promises)")
        self.assertTrue(questions[1]["subtitle"].startswith("CRM (person, company)"))
        self.assertTrue(questions[2]["subtitle"].startswith("notes -> CRM"))
        self.assertEqual(questions[3]["subtitle"], "")
        self.assertIn("-> wiki", questions[5]["subtitle"])
        self.assertTrue(all(q["taxiql"].startswith("given {") and "\nfind {" in q["taxiql"] for q in questions))
        self.assertTrue(all("//" not in q["taxiql"] for q in questions))

    def test_ask_returns_joined_answer_and_only_calls_inside_window(self):
        query = "given { brain.CalendarWindow = 'today' } find { brain.MeetingAttendee[] }"
        status, _, data = self.post("/api/ask", json.dumps({"taxiql": query}))
        answer = json.loads(data)

        self.assertEqual(status, 200)
        self.assertEqual(set(answer), {"taxiql", "result", "calls", "ms"})
        self.assertEqual(answer["taxiql"], query)
        self.assertEqual(answer["result"], json.loads(self.mcp.answer))
        self.assertEqual(answer["calls"], self.feeds.calls)
        self.assertEqual([call["source"] for call in answer["calls"]], ["calendar", "crm"])
        self.assertEqual(self.mcp.queries, [query.encode()])
        self.assertGreaterEqual(answer["ms"], 0)
        self.assertLessEqual(self.feeds.since[0], answer["calls"][0]["time"])

    def test_direct_query_preserves_mcp_response_and_does_not_fetch_trace(self):
        self.mcp.answer = b'{ "data": [1, 2], "nested": null }'
        status, _, body = self.post("/api/taxiql", b"find { x }")

        self.assertEqual((status, body), (200, self.mcp.answer))
        self.assertEqual(self.feeds.since, [])

    def test_orbital_error_is_visible_on_both_routes(self):
        for path, body in (("/api/ask", '{"taxiql":"typo"}'), ("/api/taxiql", "typo")):
            with self.subTest(path=path):
                status, _, data = self.post(path, body)
                self.assertEqual(status, 400)
                self.assertEqual(json.loads(data)["error"], "Orbital answered 400: Unknown type brain.Persno")
        self.assertFalse(self.feeds.since)

    def test_bridge_502_has_same_public_message_on_both_routes(self):
        self.mcp.query_status = 502
        self.mcp.answer = b'{"error":"could not reach private.example"}'

        for path, body in (("/api/ask", '{"taxiql":"q"}'), ("/api/taxiql", "q")):
            with self.subTest(path=path):
                status, _, data = self.post(path, body)

                self.assertEqual(status, 502)
                self.assertEqual(json.loads(data)["error"], "Orbital is not answering right now. Try again shortly.")
        self.assertFalse(self.feeds.since)

    def test_foreign_or_malformed_origin_is_rejected_before_limit_or_lock(self):
        host = "demo.example"
        invalid = ["http://other.example", "https://demo.example", "http://demo.example:8080",
                   "null", "", "http://demo.example/path", "http://user@demo.example", "http://demo.example:99999"]
        with self.httpd.demo.lock, patch.object(server, "LOCK_TIMEOUT", 0):
            for path in server.QUERY_PATHS:
                for origin in invalid:
                    with self.subTest(path=path, origin=origin):
                        status, _, data = self.post(path, "q", {"Host": host, "Origin": origin})

                        self.assertEqual(status, 403)
                        self.assertIn("error", json.loads(data))
        self.assertFalse(self.httpd.demo.limiter.clients)
        self.assertFalse(self.mcp.queries)

    def test_same_origin_and_requests_without_origin_can_run_queries(self):
        for path, body in (("/api/ask", '{"taxiql":"q"}'), ("/api/taxiql", "q")):
            for headers in ({"Host": "demo.example"}, {"Host": "Demo.Example:80", "Origin": "http://demo.example"},
                            {"Host": "[::1]:9030", "Origin": "http://[::1]:9030"}):
                with self.subTest(path=path, headers=headers):
                    status, _, _ = self.post(path, body, headers)

                    self.assertEqual(status, 200)

    def test_forwarded_scheme_and_host_require_a_trusted_proxy(self):
        headers = {"Host": "demo.example:9030", "Origin": "https://public.example:443",
                   "X-Forwarded-Host": "extra.example, public.example", "X-Forwarded-Proto": "http, https"}
        for hops, expected in (("0", 403), ("1", 200), ("2", 200)):
            with self.subTest(hops=hops), patch.dict("os.environ", TRUST_PROXY=hops):
                self.httpd.demo = server.Demo()

                status, _, _ = self.post("/api/taxiql", "q", headers)

                self.assertEqual(status, expected)

    def test_forwarded_origin_requires_match_on_scheme_host_and_port(self):
        headers = {"Host": "demo.example:9030", "X-Forwarded-Host": "public.example:9443", "X-Forwarded-Proto": "https"}
        with patch.dict("os.environ", TRUST_PROXY="1"):
            self.httpd.demo = server.Demo()
        for origin, expected in (("https://public.example:9443", 200), ("https://public.example", 403),
                                 ("http://public.example:9443", 403), ("https://demo.example:9443", 403)):
            with self.subTest(origin=origin):
                status, _, _ = self.post("/api/taxiql", "q", dict(headers, Origin=origin))

                self.assertEqual(status, expected)

    def test_invalid_bodies_do_not_reach_mcp(self):
        for body in (b"", b"{", b"null", b"[]", b"{}", b'{"taxiql":0}', b'{"taxiql":" "}', b'\xff',
                     br'{"taxiql":"\ud800"}'):
            with self.subTest(body=body):
                self.assertEqual(self.post("/api/ask", body)[0], 400)
        for headers in ({"Content-Length": "-1"}, {"Content-Length": "bad"}, {"Transfer-Encoding": "chunked"}):
            self.assertEqual(self.post("/api/taxiql", b"", headers)[0], 400)
        self.assertFalse(self.mcp.queries)

    def test_8kb_boundary_on_both_query_routes(self):
        for path in server.QUERY_PATHS:
            # Reject the advertised length before waiting for any of the oversized upload.
            self.assertEqual(self.post(path, b"", {"Content-Length": "8193"})[0], 413)
        self.assertEqual(self.post("/api/taxiql", b"x" * 8192)[0], 200)
        self.assertEqual(len(self.mcp.queries), 1)

    def test_get_and_other_methods_cannot_run_queries(self):
        for path in server.QUERY_PATHS:
            for method in ("GET", "DELETE", "HEAD", "OPTIONS", "TRACE"):
                status, headers, _ = request(self.httpd.server_port, method, path)
                self.assertEqual((status, headers["Allow"]), (405, "POST"))
        self.assertFalse(self.mcp.queries)

    def test_rate_limit_is_shared_across_routes_and_ignores_untrusted_proxy(self):
        self.mcp.calls_sources = False
        for i in range(20):
            self.assertEqual(self.post("/api/taxiql", "q", {"X-Forwarded-For": f"192.0.2.{i}"})[0], 200)

        status, headers, data = self.post("/api/ask", '{"taxiql":"q"}')
        self.assertEqual(status, 429)
        self.assertIn("minute", json.loads(data)["error"])
        self.assertEqual(headers["Retry-After"], "60")
        self.assertEqual(len(self.mcp.queries), 20)

    def test_trusted_proxy_uses_only_rightmost_ip_and_limit_expires(self):
        with patch.dict("os.environ", TRUST_PROXY="1"):
            self.httpd.demo = server.Demo()
        self.mcp.calls_sources = False
        for i in range(20):
            self.assertEqual(self.post("/api/taxiql", "q", {"X-Forwarded-For": f"192.0.2.{i}, 192.0.2.25"})[0], 200)

        client = {"X-Forwarded-For": "192.0.2.99, 192.0.2.25"}
        self.assertEqual(self.post("/api/taxiql", "q", client)[0], 429)
        self.assertEqual(self.post("/api/taxiql", "q", {"X-Forwarded-For": "192.0.2.26"})[0], 200)
        with patch.object(time, "monotonic", return_value=time.monotonic() + 61):
            self.assertEqual(self.post("/api/taxiql", "q", client)[0], 200)

    def test_proxy_hop_count_combines_repeated_forwarded_for_fields(self):
        with patch.dict("os.environ", TRUST_PROXY="2"):
            self.httpd.demo = server.Demo()
        headers = {"X-Forwarded-For": "192.0.2.9, 2001:db8::1", "x-forwarded-for": "192.0.2.10"}

        status, _, _ = self.post("/api/taxiql", "q", headers)

        self.assertEqual(status, 200)
        self.assertEqual(list(self.httpd.demo.limiter.clients), ["2001:db8::1"])

    def test_short_or_invalid_proxy_chain_uses_socket_address(self):
        with patch.dict("os.environ", TRUST_PROXY="2"):
            self.httpd.demo = server.Demo()
        for chain in ("192.0.2.9", "bad, 192.0.2.9, 192.0.2.10", "192.0.2.9, bad", "192.0.2.9,",
                      "fe80::1%eth0, 192.0.2.10"):
            with self.subTest(chain=chain):
                status, _, _ = self.post("/api/taxiql", "q", {"X-Forwarded-For": chain})

                self.assertEqual(status, 200)
                self.assertEqual(list(self.httpd.demo.limiter.clients), ["127.0.0.1"])

    def test_apps_and_probe_cannot_overlap_an_ask(self):
        self.mcp.resume.clear()
        with ThreadPoolExecutor(max_workers=1) as pool:
            asking = pool.submit(self.post, "/api/ask", '{"taxiql":"q"}')
            try:
                self.assertTrue(self.mcp.entered.wait(2))
                with patch.object(server, "LOCK_TIMEOUT", 0):
                    status, _, body = self.post("/api/taxiql", "second")
                    self.assertEqual(status, 503)
                    self.assertIn("busy", json.loads(body)["error"])
                    self.assertEqual(self.get("/api/status")[0], 503)
            finally:
                self.mcp.resume.set()
            self.assertEqual(asking.result()[0], 200)
        self.assertEqual(self.mcp.queries, [b"q"])

    def test_status_probes_mcp_and_caches_both_up_and_down(self):
        status, _, body = self.get("/api/status")
        up = json.loads(body)
        self.assertEqual((status, up["orbital"]), (200, "up"))
        self.assertEqual(set(up), {"orbital", "checked_at", "ms"})

        self.mcp.query_status = 502
        self.assertEqual(self.get("/api/status")[2], body)
        with patch.object(time, "monotonic", return_value=time.monotonic() + 31):
            down = self.get("/api/status")
            self.mcp.query_status = 200
            cached = self.get("/api/status")
            self.assertEqual(json.loads(down[2])["orbital"], "down")
            self.assertEqual(down[2], cached[2])
        self.assertEqual(self.mcp.queries, [server.PROBE] * 2)

    def test_health_depends_on_mcp_health_only(self):
        self.mcp.query_status = 502
        self.assertEqual(self.get("/health")[0], 200)
        self.mcp.health = 503
        self.assertEqual(self.get("/health")[0], 503)
        self.assertFalse(self.mcp.queries)

    def test_startup_wait_runs_the_demo_status_probe(self):
        base = f"http://127.0.0.1:{self.httpd.server_port}"
        output = io.StringIO()

        with redirect_stdout(output):
            wait_demo.wait_for_orbital(base)

        self.assertEqual(self.mcp.queries, [server.PROBE])
        self.assertIn("Company brain demo: " + base, output.getvalue())

    def test_trace_failure_is_not_reported_as_an_empty_trace(self):
        self.feeds.trace_status = 500
        status, _, body = self.post("/api/ask", '{"taxiql":"q"}')
        self.assertEqual(status, 502)
        self.assertIn("error", json.loads(body))

    def test_upstream_response_size_cap(self):
        self.mcp.answer = b'"' + b"x" * server.MAX_RESPONSE + b'"'
        status, _, body = self.post("/api/taxiql", "q")
        self.assertEqual(status, 502)
        self.assertIn("large", json.loads(body)["error"])

    def test_malformed_upstream_answer_becomes_json_error(self):
        self.mcp.answer = b"not JSON"
        for path, query in (("/api/taxiql", "find { x }"), ("/api/ask", '{"taxiql":"find { x }"}')):
            status, _, body = self.post(path, query)
            self.assertEqual(status, 502)
            self.assertIn("unreadable", json.loads(body)["error"])

    def test_timeout_leaves_space_for_bridge_to_finish(self):
        with patch.object(server, "upstream", side_effect=server.Problem(504, "The query timed out.")):
            status, _, body = self.post("/api/taxiql", "first")
        self.assertEqual(status, 504)
        self.assertIn("timed out", json.loads(body)["error"])
        self.assertEqual(self.post("/api/taxiql", "second")[0], 503)
        self.assertFalse(self.mcp.queries)

    def test_app_routes_and_allowlist(self):
        for short, filename, suffix in (("/today", "today.html", ""), ("/who", "who-is-this.html", "&q=priya")):
            status, headers, _ = self.get(short)
            self.assertEqual(status, 302)
            self.assertEqual(headers["Location"], "/apps/" + filename + "?direct=/api" + suffix)

            status, _, body = self.get(headers["Location"])
            self.assertEqual(status, 200)
            self.assertEqual(body, (ROOT / "apps" / filename).read_bytes())

    def test_screenshots_are_served_as_png_and_nothing_else(self):
        # Arrange
        image = next((ROOT / "demo/site/screenshots").glob("*.png"))

        # Act
        status, headers, body = self.get("/screenshots/" + image.name)

        # Assert
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "image/png")
        self.assertEqual(body, image.read_bytes())
        for path in ("/screenshots/", "/screenshots/missing.png", "/screenshots/../index.html",
                     "/screenshots/%2e%2e/index.html", "/screenshots/Today.PNG", "/screenshots/a/b.png"):
            self.assertEqual(self.get(path)[0], 404, path)

    def test_unknown_paths_are_plain_404s(self):
        for path in ("/missing", "/apps/other.html", "/apps/", "/apps/../README.md", "/apps/%2e%2e/site/index.html",
                     "/mcp", "/api/taxiql/else", "/_calls", "/apps/today.html/extra"):
            status, headers, body = self.get(path)
            self.assertEqual(status, 404, path)
            self.assertTrue(headers["Content-Type"].startswith("text/plain"))
            self.assertEqual(body.strip(), b"Not found")
        self.assertEqual(self.post("/something", "x")[0], 404)

    def test_analytics_off_by_default_on_all_pages(self):
        for path in ("/", "/apps/today.html", "/apps/who-is-this.html"):
            status, headers, body = self.get(path)
            resources = HTMLResources(body)
            self.assertEqual(status, 200)
            self.assertFalse(resources.scripts_in_head)
            self.assertFalse(any(urlsplit(url).netloc for url in resources.resources))
            self.assertNotIn("://", headers["Content-Security-Policy"])
        self.assertIn(b'href="https://orbitalhq.com"', self.get("/")[2])

    def test_analytics_script_and_csp_on_all_pages(self):
        script = "https://metrics.example/demo.js?a=1&b=2"
        with patch.dict("os.environ", ANALYTICS_SCRIPT=script,
                        ANALYTICS_HOSTS="https://metrics.example, https://events.example"):
            self.httpd.demo = server.Demo()
        for path in ("/", "/apps/today.html", "/apps/who-is-this.html"):
            _, headers, body = self.get(path)
            self.assertEqual(HTMLResources(body).scripts_in_head, [{"defer": None, "src": script}])
            directives = dict(part.strip().split(" ", 1) for part in headers["Content-Security-Policy"].split(";"))
            for directive in ("script-src", "connect-src"):
                self.assertIn("https://metrics.example https://events.example", directives[directive])
            self.assertEqual(directives["default-src"], "'self'")

    def test_analytics_hosts_alone_do_not_change_pages_or_policy(self):
        with patch.dict("os.environ", ANALYTICS_HOSTS="https://metrics.example,https://events.example"):
            self.httpd.demo = server.Demo()
        for path in ("/", "/apps/today.html", "/apps/who-is-this.html"):
            _, headers, body = self.get(path)

            self.assertFalse(HTMLResources(body).scripts_in_head)
            self.assertNotIn("://", headers["Content-Security-Policy"])
            self.assertNotIn(b"metrics.example", body)

    def test_setup_section_leads_with_claude_onboarding(self):
        # Arrange / Act
        _, _, body = self.get("/")

        # Assert
        setup = body.decode().split('<section id="setup">', 1)[1].split("</section>", 1)[0]
        self.assertRegex(setup, r"git clone https://github.com/jhammant/company-brain-lite\s+cd company-brain-lite\s+claude")
        self.assertIn("set up my company brain", setup)
        self.assertIn("CONNECT-CLAUDE.md", setup)
        self.assertIn("make demo</code>", setup)
        self.assertIn("make demo-site</code>", setup)

    def test_security_headers_on_success_redirect_and_errors(self):
        for status, headers, _ in (self.get("/"), self.get("/who"), self.get("/nope"), self.get("/api/taxiql"),
                                   self.post("/api/ask", "bad"), self.post("/api/taxiql", "typo")):
            with self.subTest(status=status):
                self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
                self.assertEqual(headers["Referrer-Policy"], "strict-origin-when-cross-origin")
                self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
                self.assertNotIn("Access-Control-Allow-Origin", headers)


class DemoStartupTest(unittest.TestCase):
    def setUp(self):
        self.now = 0
        patch_time = patch.object(wait_demo, "time")
        self.clock = patch_time.start()
        self.addCleanup(patch_time.stop)
        self.clock.monotonic.side_effect = lambda: self.now
        self.clock.sleep.side_effect = self.advance

    def advance(self, seconds):
        self.now += seconds

    def test_wait_prints_url_after_first_up_response(self):
        base = "http://demo.example:9030"
        responses = [OSError("starting"), io.BytesIO(b"not JSON"), io.BytesIO(b'{"orbital":"down"}'),
                     io.BytesIO(b'{"orbital":"up"}')]
        output = io.StringIO()
        with patch.object(wait_demo, "urlopen", side_effect=responses) as fetch, redirect_stdout(output):
            wait_demo.wait_for_orbital(base)

        self.assertEqual(fetch.call_args_list, [call(base + "/api/status", timeout=10)] * 4)
        self.assertEqual(self.clock.sleep.call_args_list, [call(10)] * 3)
        self.assertEqual(output.getvalue().splitlines()[-1], "Company brain demo: " + base)

    def test_wait_times_out_at_fifteen_minutes_without_printing_url(self):
        base = "http://demo.example:9030"
        output = io.StringIO()
        with patch.object(wait_demo, "urlopen", side_effect=OSError("offline")) as fetch, redirect_stdout(output):
            with self.assertRaisesRegex(SystemExit, "Timed out after 15 minutes"):
                wait_demo.wait_for_orbital(base)

        self.assertEqual(fetch.call_count, 90)
        self.assertEqual(self.now, 900)
        self.assertNotIn(base, output.getvalue())


if __name__ == "__main__":
    unittest.main()
