#!/usr/bin/env python3
"""Smoke test: ask the company brain one joined question through MCP and print the answer.

    python3 scripts/smoke.py                       # through the MCP bridge on 127.0.0.1:9024
    python3 scripts/smoke.py --mine                # an empty week or partial CRM match is a valid answer
    python3 scripts/smoke.py --orbital-mcp         # also try Orbital's own MCP tool (needs Orbital's copilot)

The question needs all three sources: the calendar (who I'm meeting in the next seven days), the CRM (who they
are and where they work) and the notes (what I promised them). Waits up to WAIT seconds (default 240) for
Orbital to finish starting. Python standard library only. Exits non-zero if no joined answer comes back.
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request

MCP_URL = os.environ.get("MCP_URL", f"http://127.0.0.1:{os.environ.get('MCP_PORT', '9024')}/mcp")
ORBITAL_URL = os.environ.get("ORBITAL_URL", f"http://127.0.0.1:{os.environ.get('ORBITAL_PORT', '9022')}")
WAIT = int(os.environ.get("WAIT", "240"))

QUESTION = "What do I owe the people I'm meeting in the next seven days, and at which companies do they work?"
TAXIQL = """\
given { brain.CalendarWindow = 'next-7-days' }
find { brain.MeetingAttendee[] } as {
   meeting : brain.MeetingTitle
   start   : brain.MeetingStart
   email   : brain.EmailAddress
   name    : brain.PersonName
   company : brain.CompanyName
   iOwe    : brain.MyPromise[]
}[]"""


class Mcp:
    """A minimal Streamable HTTP MCP client (JSON responses)."""

    def __init__(self, url):
        self.url, self.session, self.next_id = url, None, 0

    def _post(self, payload):
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        if self.session:
            headers["Mcp-Session-Id"] = self.session
        req = urllib.request.Request(self.url, data=json.dumps(payload).encode(), headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=180) as r:
            self.session = r.headers.get("Mcp-Session-Id") or self.session
            body = r.read().decode()
            if r.headers.get("Content-Type", "").startswith("text/event-stream"):
                datas = [line[5:].strip() for line in body.splitlines() if line.startswith("data:")]
                body = datas[-1] if datas else ""
            return json.loads(body) if body.strip() else None

    def request(self, method, params=None):
        self.next_id += 1
        reply = self._post({"jsonrpc": "2.0", "id": self.next_id, "method": method, "params": params or {}})
        if "error" in reply:
            raise RuntimeError(f"{method}: {reply['error'].get('message')}")
        return reply["result"]

    def start(self):
        info = self.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                           "clientInfo": {"name": "company-brain-smoke", "version": "0.1"}})
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})
        return info

    def call(self, tool, args):
        result = self.request("tools/call", {"name": tool, "arguments": args})
        text = "".join(c.get("text", "") for c in result.get("content", []) if c.get("type") == "text")
        return result.get("isError", False), text, result.get("structuredContent")


def wait_for_answer(mcp):
    deadline = time.time() + WAIT
    last = ""
    while True:
        try:
            failed, text, _ = mcp.call("company_brain_query", {"taxiql": TAXIQL})
            if not failed:
                return json.loads(text)
            last = text
        except (OSError, RuntimeError) as e:  # URLError, timeouts and refused connections are all OSError
            last = str(e)
        if time.time() > deadline:
            sys.exit(f"FAILED: no answer after {WAIT}s. Last error: {last[:600]}")
        time.sleep(5)


def print_answer(rows):
    people = {}
    for row in rows:
        name = row.get("name") or row["email"]
        label = f"{name} ({row['company']})" if row.get("company") else name
        p = people.setdefault(row["email"], {"label": label, "meetings": [], "owe": {}})
        p["meetings"].append(f"{row['start'][:10]} {row['start'][11:16]} {row['meeting']}")
        for k in row.get("iOwe") or []:
            p["owe"][k["id"]] = k
    owed = {e: p for e, p in people.items() if p["owe"]}
    print(f"{len(rows)} attendee rows, {len(people)} people; I owe something to {len(owed)} of them.\n")
    for p in sorted(owed.values(), key=lambda p: min(k["due"] for k in p["owe"].values())):
        print(p["label"])
        print(f"  meeting: {p['meetings'][0]}" + (f" (+{len(p['meetings']) - 1} more)" if len(p["meetings"]) > 1 else ""))
        for k in sorted(p["owe"].values(), key=lambda k: k["due"]):
            flag = "  OVERDUE" if k["overdue"] else ""
            due = f", due {k['due']}" if k["due"] else ""
            print(f"  - {k['text']}{due}{flag}")
    clear = sorted(p["label"] for p in people.values() if not p["owe"])
    if clear:
        print(f"\nNothing owed to: {', '.join(clear)}")
    sources = {"calendar": all(r.get("meeting") for r in rows), "crm": all(r.get("company") for r in rows),
               "notes": bool(owed)}
    return all(sources.values()), sources


def try_orbital_mcp():
    print("\n--- Orbital's own MCP tool (execute_request) ---")
    mcp = Mcp(f"{ORBITAL_URL}/api/default/default/mcp")
    try:
        info = mcp.start()
        tools = [t["name"] for t in mcp.request("tools/list")["tools"]]
        print(f"server {info.get('serverInfo', {}).get('name')}, tools: {', '.join(tools)}")
        failed, text, structured = mcp.call("execute_request", {"question": QUESTION, "execute": True})
        out = structured or text
        print(("ERROR: " if failed else "") + (json.dumps(out)[:1200] if not isinstance(out, str) else out[:1200]))
    except Exception as e:  # report and carry on: this path needs Orbital's copilot, which the demo leaves out
        print(f"not answered: {e}")


def main():
    print(f"Q: {QUESTION}\n")
    print(f"MCP: {MCP_URL}")
    mcp = Mcp(MCP_URL)
    deadline = time.time() + WAIT
    while True:
        try:
            info = mcp.start()
            break
        except OSError as e:
            if time.time() > deadline:
                sys.exit(f"FAILED: MCP bridge not reachable at {MCP_URL}: {e}")
            time.sleep(3)
    tools = [t["name"] for t in mcp.request("tools/list")["tools"]]
    print(f"server {info['serverInfo']['name']} {info['serverInfo']['version']}, tools: {', '.join(tools)}")
    print("TaxiQL sent through company_brain_query:\n" + "\n".join("  " + line for line in TAXIQL.splitlines()) + "\n")
    rows = wait_for_answer(mcp)
    if not isinstance(rows, list):
        sys.exit("FAILED: expected a list of attendee rows")
    if not rows and "--mine" in sys.argv[1:]:
        print("OK: Orbital answered. There are no attendees in the next seven days.")
        return
    joined, sources = print_answer(rows)
    print(f"\nsources used: {', '.join(k for k, v in sources.items() if v)}")
    if "--orbital-mcp" in sys.argv[1:]:
        try_orbital_mcp()
    if not joined and "--mine" in sys.argv[1:]:
        print("\nOK: Orbital answered the question on your imported data.")
        return
    if not joined:
        sys.exit("FAILED: the answer did not join all three sources")
    print("\nOK: one answer joined the calendar, the CRM and the notes.")


if __name__ == "__main__":
    main()
