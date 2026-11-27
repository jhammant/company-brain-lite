#!/usr/bin/env python3
"""A small MCP server that lets Claude query the company brain through Orbital, in TaxiQL.

Why it exists: Orbital ships its own MCP server (/api/<org>/<workspace>/mcp) with one tool, execute_request,
which turns a plain-English question into TaxiQL with Orbital's copilot (Luna). The copilot is a separate
service that this open demo does not include. Claude can write TaxiQL itself, so this bridge gives it two tools:

    company_brain_model   the Taxi model (types, records, sources) and example queries
    company_brain_query   run one TaxiQL query on Orbital and return the rows as JSON

Python standard library only. Two transports:

    python3 mcp/taxiql_mcp.py               # Streamable HTTP on 0.0.0.0:9024, endpoint /mcp
    python3 mcp/taxiql_mcp.py --stdio       # stdio, for Claude Desktop's local MCP config

Environment:
    ORBITAL_URL      where Orbital answers /api/taxiql (default http://localhost:9022)
    TAXI_DIR         the Taxi package, for company_brain_model (default ../taxi next to this file)
    MCP_PORT         HTTP port (default 9024)
    MCP_PATH_TOKEN   if set, every route moves under /<token>/ (/<token>/mcp). A shared secret in a URL:
                     enough to keep a tunnel URL from being guessed, not real access control. See GUIDE.md.
    MCP_ALLOWED_ORIGINS  extra browser origins allowed to call the server, comma separated

It also serves POST /taxiql (TaxiQL in the body, JSON out) for the example apps' local "direct" mode.
Read-only by design: the Taxi model has no write operations, so there is nothing for a query to change.
"""
import http.client
import json
import os
import sys
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

ORBITAL_URL = os.environ.get("ORBITAL_URL", "http://localhost:9022").rstrip("/")
TAXI_DIR = Path(os.environ.get("TAXI_DIR", Path(__file__).resolve().parent.parent / "taxi"))
PORT = int(os.environ.get("MCP_PORT", "9024"))
HOST = os.environ.get("MCP_HOST", "0.0.0.0")
TOKEN = os.environ.get("MCP_PATH_TOKEN", "").strip().strip("/")
BASE = f"/{TOKEN}" if TOKEN else ""
EXTRA_ORIGINS = {o.strip() for o in os.environ.get("MCP_ALLOWED_ORIGINS", "").split(",") if o.strip()}

SERVER_INFO = {"name": "company-brain", "title": "Company brain (Orbital)", "version": "0.1.0"}
PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
MAX_RESULT_CHARS = 60_000
MAX_ORBITAL_BYTES = 2 * 1024 * 1024

INSTRUCTIONS = (
    "This server answers questions about a company's people, companies, meetings, commitments and notes. "
    "The data comes from three separate sources (CRM, calendar, notes) joined by Orbital. "
    "Call company_brain_model once to read the Taxi model and example queries, then write TaxiQL and run it "
    "with company_brain_query. Answer from the rows; do not guess. If a query fails, read the error, fix the "
    "query and try again."
)

CHEAT_SHEET = """\
HOW TO QUERY (TaxiQL, namespace `brain`)

Root lists need a filter in `given` (no row carries it, so Orbital can't staple a whole list onto every row):
  brain.NameQuery      people by part of a name or email ('' = everyone)          -> brain.Person[]
  brain.CompanyQuery   companies by part of a name or domain ('' = all)           -> brain.Company[]
  brain.CalendarWindow today | tomorrow | next-7-days | last-30-days | all       -> brain.Meeting[], brain.MeetingAttendee[]
  brain.DueWindow      open | overdue | next-7-days | done | all                 -> brain.Commitment[]
  brain.NoteQuery      words in a note ('' = all)                                 -> brain.Note[]

Then project what you want. Orbital joins on shared types: EmailAddress (CRM <-> calendar <-> notes),
CompanyId (person <-> company), MeetingId (commitment/note <-> meeting). Inside a row, use the hop models:
MyPromise[] (what I owe them), TheirPromise[] (what they owe me), PersonMeeting[], PersonNote[], CompanyContact[].

Examples:

// What do I owe the people I'm meeting in the next seven days, and where do they work?
given { brain.CalendarWindow = 'next-7-days' }
find { brain.MeetingAttendee[] } as {
   meeting : brain.MeetingTitle
   start   : brain.MeetingStart
   email   : brain.EmailAddress
   name    : brain.PersonName
   company : brain.CompanyName
   iOwe    : brain.MyPromise[]
}[]

// Who is Priya?
given { brain.NameQuery = 'priya' }
find { brain.Person[] } as {
   name : brain.PersonName
   title : brain.JobTitle
   email : brain.EmailAddress
   company : brain.CompanyName
   stage : brain.RelationshipStage
   meetings : brain.PersonMeeting[]
   iOwe : brain.MyPromise[]
   theyOwe : brain.TheirPromise[]
   notes : brain.PersonNote[]
}[]

// Everything overdue, with who and which company
given { brain.DueWindow = 'overdue' }
find { brain.Commitment[] } as {
   text : brain.CommitmentText
   direction : brain.CommitmentDirection
   due : brain.DueDate
   who : brain.PersonName
   company : brain.CompanyName
   madeIn : brain.MeetingTitle
}[]

Rules: string literals use single quotes; strip quotes from user input before putting it in a query.
Field names are yours to choose; the types after the colon are what Orbital looks up.
"""

TOOLS = [
    {
        "name": "company_brain_model",
        "title": "Read the company brain's model",
        "description": "Returns the Taxi model of the company brain (people, companies, meetings, commitments, "
                       "notes, and the three sources that serve them) and example TaxiQL queries. Read this "
                       "before writing a query.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
    {
        "name": "company_brain_query",
        "title": "Query the company brain (TaxiQL)",
        "description": "Runs one TaxiQL query on Orbital, which joins the CRM, calendar and notes sources, and "
                       "returns the result as JSON. Read-only. Example: given { brain.CalendarWindow = 'today' } "
                       "find { brain.MeetingAttendee[] } as { meeting : brain.MeetingTitle  name : "
                       "brain.PersonName  company : brain.CompanyName  iOwe : brain.MyPromise[] }[]",
        "inputSchema": {
            "type": "object",
            "properties": {"taxiql": {"type": "string", "description": "One TaxiQL query (given/find/as)."}},
            "required": ["taxiql"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
]


class QueryError(Exception):
    pass


class InvalidQuery(QueryError):
    """A query error the caller can correct."""


def run_taxiql(query, *, allow_empty=True):
    """POST a TaxiQL query to Orbital; return the parsed JSON result or raise QueryError with Orbital's text."""
    query = (query or "").strip()
    if not query:
        raise InvalidQuery("empty query")
    req = urllib.request.Request(
        f"{ORBITAL_URL}/api/taxiql?resultMode=RAW", data=query.encode(), method="POST",
        headers={"Content-Type": "application/taxiql", "Accept": "application/json"})
    try:
        try:
            response = urllib.request.urlopen(req, timeout=120)
        except urllib.error.HTTPError as e:
            response = e
        with response:
            status = response.getcode()
            data = response.read(MAX_ORBITAL_BYTES + 1)
    except (OSError, http.client.HTTPException) as e:
        reason = getattr(e, "reason", e)
        raise QueryError(f"Orbital is not reachable at {ORBITAL_URL}: {reason}") from e
    if len(data) > MAX_ORBITAL_BYTES:
        raise QueryError(f"Orbital's response exceeds the {MAX_ORBITAL_BYTES}-byte size limit")
    if status >= 300:
        body = data.decode(errors="replace")
        try:
            message = json.loads(body).get("message")
            if isinstance(message, str) and message:
                body = message
        except (ValueError, AttributeError, RecursionError):
            pass
        error = InvalidQuery if 400 <= status < 500 else QueryError
        raise error(f"Orbital answered {status}: {body[:4000]}")
    try:
        text = data.decode()
    except UnicodeDecodeError as e:
        raise QueryError("Orbital returned something that is not UTF-8 JSON") from e
    try:
        if allow_empty and not text.strip():
            return []  # The MCP tool treats an empty reply as an empty result.
        return json.loads(text)
    except (ValueError, RecursionError):
        raise QueryError(f"Orbital returned something that is not JSON: {text[:500]}")


def model_text():
    parts = [CHEAT_SHEET]
    for f in sorted((TAXI_DIR / "src").glob("*.taxi")):
        parts.append(f"\n===== {f.name} =====\n{f.read_text(encoding='utf-8')}")
    return "\n".join(parts)


def call_tool(name, args):
    if name == "company_brain_model":
        return {"content": [{"type": "text", "text": model_text()}]}
    if name == "company_brain_query":
        try:
            rows = run_taxiql((args or {}).get("taxiql", ""))
        except QueryError as e:
            return {"content": [{"type": "text", "text": str(e)}], "isError": True}
        text = json.dumps(rows, indent=1)
        if len(text) > MAX_RESULT_CHARS:
            text = text[:MAX_RESULT_CHARS] + "\n... (cut: narrow the query or project fewer fields)"
        return {"content": [{"type": "text", "text": text}]}
    raise LookupError(f"unknown tool: {name}")


def handle_rpc(msg):
    """Handle one JSON-RPC message. Returns a response dict, or None for a notification."""
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "invalid request"}}
    mid, method, params = msg.get("id"), msg.get("method"), msg.get("params") or {}
    if mid is None:  # a notification (notifications/initialized, cancelled ...): nothing to answer
        return None

    def ok(result):
        return {"jsonrpc": "2.0", "id": mid, "result": result}

    def err(code, message):
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}

    if method == "initialize":
        asked = params.get("protocolVersion")
        return ok({
            "protocolVersion": asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0],
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": SERVER_INFO,
            "instructions": INSTRUCTIONS,
        })
    if method == "ping":
        return ok({})
    if method == "tools/list":
        return ok({"tools": TOOLS})
    if method == "tools/call":
        try:
            return ok(call_tool(params.get("name"), params.get("arguments")))
        except LookupError as e:
            return err(-32602, str(e))
    if method in ("resources/list", "prompts/list"):
        return ok({method.split("/")[0]: []})
    return err(-32601, f"method not found: {method}")


def handle_payload(payload):
    if isinstance(payload, list):
        out = [r for r in (handle_rpc(m) for m in payload) if r is not None]
        return out or None
    return handle_rpc(payload)


# ---- HTTP --------------------------------------------------------------------------------------------------
def origin_allowed(origin):
    if not origin or origin == "null" or origin in EXTRA_ORIGINS:
        return True
    host = urlparse(origin).hostname or ""
    return host in ("localhost", "127.0.0.1", "::1")


class Handler(BaseHTTPRequestHandler):
    server_version = "company-brain-mcp/0.1"

    def _send(self, status, body=None, ctype="application/json"):
        data = b"" if body is None else (body if isinstance(body, bytes) else json.dumps(body).encode())
        self.send_response(status)
        origin = self.headers.get("Origin")
        if origin and origin_allowed(origin):
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
        if data:
            self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if data:
            self.wfile.write(data)

    def _body(self):
        # Content-Length only; chunked uploads are not used by MCP clients or the apps.
        length = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(length) if length else b""

    def do_OPTIONS(self):
        if not origin_allowed(self.headers.get("Origin")):
            return self._send(403, {"error": "origin not allowed"})
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", self.headers.get("Origin") or "*")
        self.send_header("Access-Control-Allow-Methods", "POST, GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers",
                         "Content-Type, Accept, Mcp-Session-Id, Mcp-Protocol-Version")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/health":
            return self._send(200, {"ok": True})
        if path == f"{BASE}/mcp":
            # No server-to-client stream: every answer comes back on the POST.
            return self._send(405, {"error": "use POST"})
        self._send(404, {"error": "not found"})

    def do_DELETE(self):
        self._send(405 if urlparse(self.path).path == f"{BASE}/mcp" else 404)

    def do_POST(self):
        path = urlparse(self.path).path
        if not origin_allowed(self.headers.get("Origin")):
            return self._send(403, {"error": "origin not allowed"})
        if path == f"{BASE}/mcp":
            try:
                payload = json.loads(self._body() or b"null")
            except ValueError:
                return self._send(400, {"jsonrpc": "2.0", "id": None,
                                        "error": {"code": -32700, "message": "parse error"}})
            result = handle_payload(payload)
            return self._send(202) if result is None else self._send(200, result)
        if path == f"{BASE}/taxiql":
            try:
                return self._send(200, run_taxiql(self._body().decode(), allow_empty=False))
            except InvalidQuery as e:
                return self._send(400, {"error": str(e)})
            except QueryError:
                return self._send(502, {"error": "Orbital is not answering right now."})
        self._send(404, {"error": "not found"})

    def log_message(self, fmt, *args):
        path = self.path.replace(TOKEN, "<token>") if TOKEN else self.path
        sys.stderr.write(f"mcp {self.command} {path} -> {args[1] if len(args) > 1 else ''}\n")


def serve_http():
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    shown = f"/<token>/mcp" if TOKEN else "/mcp"
    print(f"company-brain MCP on {HOST}:{PORT}{shown} -> Orbital {ORBITAL_URL}", flush=True)
    server.serve_forever()


# ---- stdio -------------------------------------------------------------------------------------------------
def serve_stdio():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            result = handle_payload(json.loads(line))
        except ValueError:
            result = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}
        if result is not None:
            sys.stdout.write(json.dumps(result) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    serve_stdio() if "--stdio" in sys.argv[1:] else serve_http()
