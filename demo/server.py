#!/usr/bin/env python3
"""Serve the public company brain demo. Only the two query routes talk to the MCP query endpoint."""
import html
import http.client
import ipaddress
import json
import os
import re
import socket
import threading
import time
from collections import OrderedDict, deque
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
MAX_BODY = 8192
MAX_RESPONSE = 1024 * 1024
LOCK_TIMEOUT = 15
UPSTREAM_TIMEOUT = 30
STATUS_TTL = 30
PROBE = b"given { brain.NameQuery = 'priya' } find { brain.Person[] }"
APPS = {"/today": "today.html", "/who": "who-is-this.html"}
QUERY_PATHS = ("/api/taxiql", "/api/ask")
HEADING = re.compile(r"^\s*//\s*W?\d+\.\s+(.+?)\s*$", re.MULTILINE)


def epoch_ms():
    return time.time_ns() // 1_000_000


class Problem(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def questions(directory):
    items = []
    for filename in ("examples.taxiql", "wiki.taxiql"):
        sections = HEADING.split((directory / filename).read_text(encoding="utf-8"))
        for title, body in zip(sections[1::2], sections[2::2]):
            lines = body.strip().splitlines()
            subtitles = []
            # Some examples put the route after the question mark or colon on the title line.
            inline = re.fullmatch(r"(.+?)([?:])\s+((?:crm|calendar|notes|wiki)\b.*->.*)", title, re.I)
            if inline:
                title = inline[1] + ("?" if inline[2] == "?" else "")
                subtitles.append(inline[3])
            while lines and (not lines[0].strip() or lines[0].lstrip().startswith("//")):
                comment = lines.pop(0).strip().removeprefix("//").strip()
                if comment:
                    subtitles.append(comment)
            items.append({"title": title, "subtitle": " ".join(subtitles), "taxiql": "\n".join(lines).strip()})
    return items


def analytics():
    script = os.environ.get("ANALYTICS_SCRIPT", "").strip()
    # CSP accepts more than origins (keywords, wildcards and directives). Accept only literal HTTP(S) origins.
    origin_pattern = r"https?://(?:[a-zA-Z0-9.-]+|\[[0-9a-fA-F:]+\])(?::\d{1,5})?"
    hosts = []
    if script:
        origins = re.split(r"[\s,]+", os.environ.get("ANALYTICS_HOSTS", "").strip())
        for origin in filter(None, origins):
            if not re.fullmatch(origin_pattern, origin):
                raise ValueError("ANALYTICS_HOSTS must contain HTTP(S) origins")
            hosts.append(origin)
        parts = urlsplit(script)
        if not re.fullmatch(origin_pattern, f"{parts.scheme}://{parts.netloc}") or any(c.isspace() for c in script):
            raise ValueError("ANALYTICS_SCRIPT must be an HTTP(S) script URL")
    extra = "".join(" " + host for host in hosts)
    csp = (f"default-src 'self'; script-src 'self' 'unsafe-inline'{extra}; style-src 'self' 'unsafe-inline'; "
           f"connect-src 'self'{extra}; frame-ancestors 'none'; object-src 'none'; base-uri 'none'; form-action 'self'")
    return script, csp


def upstream(url, body=None, timeout=UPSTREAM_TIMEOUT):
    """Read at most MAX_RESPONSE bytes from a configured upstream, without following redirects."""
    parts = urlsplit(url)
    connection_type = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
    connection = connection_type(parts.hostname, parts.port, timeout=timeout)
    try:
        path = parts.path or "/"
        if parts.query:
            path += "?" + parts.query
        headers = {"Accept": "application/json"}
        if body is not None:
            headers["Content-Type"] = "application/taxiql"
        connection.request("GET" if body is None else "POST", path, body=body, headers=headers)
        response = connection.getresponse()
        if body is not None and response.status == 502:
            raise Problem(502, "Orbital is not answering right now. Try again shortly.")
        data = response.read(MAX_RESPONSE + 1)
        if len(data) > MAX_RESPONSE:
            raise Problem(502, "The response was too large. Try a narrower query.")
        if response.status == 400 and body is not None:
            error = decode_json(data)
            message = error.get("error") if isinstance(error, dict) else None
            raise Problem(400, message if isinstance(message, str) else "Orbital could not run this query.")
        if response.status != 200:
            raise Problem(502, "The upstream service could not answer.")
        return data
    except (TimeoutError, socket.timeout):
        raise Problem(504, "The upstream service took too long. Try again shortly.") from None
    except (OSError, http.client.HTTPException):
        raise Problem(502, "The upstream service is unavailable.") from None
    finally:
        connection.close()


def decode_json(data):
    try:
        return json.loads(data)
    except (ValueError, RecursionError):
        raise Problem(502, "The upstream service returned an unreadable answer.") from None


class RateLimit:
    """Sliding minute by client. Old clients expire in order of their last accepted request."""
    def __init__(self):
        self.clients = OrderedDict()
        self.lock = threading.Lock()

    def check(self, client):
        with self.lock:
            cutoff = time.monotonic() - 60
            while self.clients and next(iter(self.clients.values()))[-1] <= cutoff:
                self.clients.popitem(last=False)
            if client not in self.clients and len(self.clients) >= 4096:
                raise Problem(503, "The demo is busy. Try again shortly.")
            recent = self.clients.setdefault(client, deque())
            while recent and recent[0] <= cutoff:
                recent.popleft()
            if len(recent) >= 20:
                raise Problem(429, "You have run 20 queries in a minute. Try again in a minute.")
            recent.append(time.monotonic())
            self.clients.move_to_end(client)


class Demo:
    def __init__(self):
        self.mcp = os.environ.get("MCP_URL", "http://localhost:9024").rstrip("/")
        self.feeds = os.environ.get("FEEDS_URL", "http://localhost:8790").rstrip("/")
        self.trust_proxy = int(os.environ.get("TRUST_PROXY") or "0")
        if self.trust_proxy < 0:
            raise ValueError("TRUST_PROXY must be a non-negative hop count")
        self.site = Path(os.environ.get("SITE_DIR", ROOT / "demo/site"))
        self.apps = Path(os.environ.get("APPS_DIR", ROOT / "apps"))
        self.questions = questions(Path(os.environ.get("QUERIES_DIR", ROOT / "queries")))
        self.script, self.csp = analytics()
        self.limiter = RateLimit()
        self.lock = threading.Lock()
        self.last_end_ms = 0
        self.ready_after = 0
        self.cached_status = (0, None)

    @contextmanager
    def query_slot(self):
        if not self.lock.acquire(timeout=LOCK_TIMEOUT):
            raise Problem(503, "Orbital is busy. Try again shortly.")
        try:
            if time.monotonic() < self.ready_after:
                raise Problem(503, "Orbital is finishing a previous query. Try again shortly.")
            yield
        finally:
            self.lock.release()

    def query(self, body):
        started = time.monotonic()
        try:
            return upstream(self.mcp + "/taxiql", body)
        except Problem as exc:
            if exc.status == 504:
                # The bridge can still be waiting on Orbital after our 30 s timeout.
                # Leave its own 120 s upstream timeout to expire before starting another window.
                self.ready_after = started + 120
            raise
        finally:
            self.last_end_ms = epoch_ms()

    def ask(self, taxiql, trace):
        with self.query_slot():
            # Feed times have ms precision. Do not include the last ms of the previous query.
            if epoch_ms() == self.last_end_ms:
                time.sleep(0.001)
            start = epoch_ms()
            timer = time.monotonic_ns()
            data = self.query(taxiql.encode())
            elapsed = (time.monotonic_ns() - timer) // 1_000_000
            result = decode_json(data)
            if not trace:
                return data
            calls = decode_json(upstream(f"{self.feeds}/_calls?since={start}"))
            if not isinstance(calls, list) or not all(isinstance(c, dict) and isinstance(c.get("time"), int)
                                                      for c in calls):
                raise Problem(502, "The feeds returned an unreadable trace.")
            window = [c for c in calls if start <= c["time"] <= self.last_end_ms]
            answer = {"taxiql": taxiql, "result": result, "calls": window, "ms": elapsed}
            response = json.dumps(answer, separators=(",", ":")).encode()
            if len(response) > MAX_RESPONSE:
                raise Problem(502, "The response was too large. Try a narrower query.")
            return response

    def status(self):
        expires, status = self.cached_status
        if time.monotonic() < expires:
            return status
        with self.query_slot():
            expires, status = self.cached_status
            if time.monotonic() >= expires:
                timer = time.monotonic_ns()
                try:
                    decode_json(self.query(PROBE))
                    orbital = "up"
                except Problem:
                    orbital = "down"
                status = {"orbital": orbital, "checked_at": epoch_ms(), "ms": (time.monotonic_ns() - timer) // 1_000_000}
                self.cached_status = (time.monotonic() + STATUS_TTL, status)
            return status


def http_origin(value):
    """Return the scheme, host and effective port of a single serialised browser origin."""
    if not re.fullmatch(r"https?://(?:[a-z0-9.-]+|\[[a-f0-9:.]+\])(?::[0-9]{1,5})?", value, re.I | re.ASCII):
        return None
    try:
        parts = urlsplit(value)
        host = parts.hostname
        if parts.netloc.startswith("["):
            host = str(ipaddress.IPv6Address(host))
        port = parts.port
    except ValueError:
        return None
    if port is None:
        port = 443 if parts.scheme == "https" else 80
    return parts.scheme, host, port


class Handler(BaseHTTPRequestHandler):
    timeout = 10

    @property
    def demo(self):
        return self.server.demo

    def end_headers(self):
        self.send_header("Content-Security-Policy", self.demo.csp)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "strict-origin-when-cross-origin")
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def send_body(self, status, data, content_type, headers=()):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        for key, value in headers:
            self.send_header(key, value)
        self.end_headers()
        if data and self.command != "HEAD":
            self.wfile.write(data)

    def send_json(self, status, value, headers=()):
        self.send_body(status, json.dumps(value).encode(), "application/json", headers)

    def not_found(self):
        self.send_body(404, b"Not found\n", "text/plain; charset=utf-8")

    def send_error(self, code, message=None, explain=None):
        # BaseHTTPRequestHandler sends HTML for unrecognised verbs.
        if code == 501:
            return self.handle_route()
        super().send_error(code, message, explain)

    def read_query(self, trace):
        lengths = self.headers.get_all("Content-Length") or []
        if "Transfer-Encoding" in self.headers or len(lengths) != 1 or not re.fullmatch(r"[0-9]+", lengths[0]):
            raise Problem(400, "Send a body with one Content-Length.")
        length = lengths[0].lstrip("0") or "0"
        if len(length) > len(str(MAX_BODY)) or int(length) > MAX_BODY:
            raise Problem(413, "The query must fit in 8 KB.")
        try:
            data = self.rfile.read(int(length))
            if len(data) != int(length):
                raise ValueError
            query = data.decode("utf-8")
            if trace:
                value = json.loads(query)
                query = value.get("taxiql") if isinstance(value, dict) else None
            if not isinstance(query, str) or not query.strip():
                raise ValueError
            query.encode("utf-8")  # Reject unpaired surrogates from JSON escape sequences.
            return query
        except (ValueError, RecursionError):
            raise Problem(400, "Send a non-empty TaxiQL string.") from None

    def check_origin(self):
        origins = self.headers.get_all("Origin")
        if origins is None:
            return
        hosts = self.headers.get_all("Host") or []
        if len(origins) == 1 and len(hosts) == 1:
            scheme, host = "http", hosts[0]
            # Behind trusted proxies, the public scheme and host are the last forwarded entries.
            if self.demo.trust_proxy >= 1:
                scheme = self.headers.get_all("X-Forwarded-Proto", [scheme])[-1].rsplit(",", 1)[-1].strip()
                host = self.headers.get_all("X-Forwarded-Host", [host])[-1].rsplit(",", 1)[-1].strip()
            expected = http_origin(f"{scheme}://{host}")
            if expected is not None and expected == http_origin(origins[0]):
                return
        raise Problem(403, "Origin not allowed.")

    def client_ip(self):
        hops = self.demo.trust_proxy
        if hops:
            chain = ",".join(self.headers.get_all("X-Forwarded-For", [])).split(",")
            if len(chain) >= hops and not any("%" in address for address in chain):
                try:
                    addresses = [ipaddress.ip_address(ip.strip()) for ip in chain]
                except ValueError:
                    return self.client_address[0]
                return str(addresses[-hops])
        return self.client_address[0]

    def serve_html(self, path):
        try:
            page = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return self.not_found()
        if self.demo.script:
            tag = '<script defer src="' + html.escape(self.demo.script, quote=True) + '"></script>'
            page = page.replace("</head>", tag + "\n</head>", 1)
        self.send_body(200, page.encode(), "text/html; charset=utf-8")

    def dispatch(self):
        path = self.path.partition("?")[0]
        if path in QUERY_PATHS:
            self.check_origin()
            if self.command != "POST":
                return self.send_json(405, {"error": "Use POST to run a query."}, [("Allow", "POST")])
            trace = path == "/api/ask"
            query = self.read_query(trace)
            self.demo.limiter.check(self.client_ip())
            data = self.demo.ask(query, trace)
            return self.send_body(200, data, "application/json")
        if self.command != "GET":
            return self.not_found()
        if path == "/":
            return self.serve_html(self.demo.site / "index.html")
        if path.startswith("/screenshots/"):
            name = path[len("/screenshots/"):]
            image = self.demo.site / "screenshots" / name
            if re.fullmatch(r"[a-z0-9-]+\.png", name) and image.is_file():
                return self.send_body(200, image.read_bytes(), "image/png")
            return self.not_found()
        if path in APPS:
            location = "/apps/" + APPS[path] + "?direct=/api" + ("&q=priya" if path == "/who" else "")
            return self.send_body(302, b"", "text/plain", [("Location", location)])
        if path in ("/apps/today.html", "/apps/who-is-this.html"):
            return self.serve_html(self.demo.apps / path.split("/")[-1])
        if path == "/api/questions":
            return self.send_json(200, self.demo.questions)
        if path == "/api/status":
            return self.send_json(200, self.demo.status())
        if path == "/health":
            mcp = urlsplit(self.demo.mcp)
            try:
                upstream(f"{mcp.scheme}://{mcp.netloc}/health", timeout=3)
            except Problem:
                raise Problem(503, "The MCP server is unavailable.") from None
            return self.send_json(200, {"ok": True})
        self.not_found()

    def handle_route(self):
        try:
            self.dispatch()
        except Problem as exc:
            headers = [("Retry-After", "60")] if exc.status == 429 else []
            self.send_json(exc.status, {"error": str(exc)}, headers)
        except (TimeoutError, socket.timeout):
            self.send_json(408, {"error": "The request timed out."})

    do_GET = do_POST = do_HEAD = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = handle_route


class DemoServer(ThreadingHTTPServer):
    """Apply backpressure before spawning a thread, including for idle clients and lock waiters."""
    def __init__(self, address, handler=Handler):
        self.demo = Demo()
        self.workers = threading.BoundedSemaphore(32)
        super().__init__(address, handler)

    def process_request(self, request, client_address):
        self.workers.acquire()
        try:
            super().process_request(request, client_address)
        except RuntimeError:  # thread creation failed
            self.workers.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.workers.release()


def main():
    address = (os.environ.get("HOST", "0.0.0.0"), int(os.environ.get("PORT", "9030")))
    with DemoServer(address) as server:
        print(f"Company brain demo on port {server.server_port}", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
