#!/usr/bin/env python3
"""Demo feeds for company-brain-lite: three separate sources (CRM, calendar, notes) served from JSON.

Orbital calls these endpoints; the Taxi in taxi/src/sources.taxi describes them. Python standard library only.

    python3 feeds/feeds.py                 # listens on 0.0.0.0:8790
    FEEDS_PORT=8791 python3 feeds/feeds.py

The demo data stores dates as offsets from today ("day": -2), turned into real dates in DEMO_TZ on every
request, so "today" always has meetings in it. Every request is logged on one line, so
`docker compose logs -f feeds` shows Orbital hopping between the three sources while it answers a query.
"""
import json
import os
import sys
import threading
import time
from collections import deque
from datetime import date, datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import wiki  # the fourth source: pages an LLM writes (feeds/wiki.py)

DATA_DIR = Path(os.environ.get("BRAIN_DATA_DIR") or os.environ.get("FEEDS_DATA") or
                Path(__file__).resolve().parent / "data")
PORT = int(os.environ.get("FEEDS_PORT", "8790"))
HOST = os.environ.get("FEEDS_HOST", "0.0.0.0")

CALENDAR_WINDOWS = ("today", "tomorrow", "next-7-days", "last-30-days", "all")
DUE_WINDOWS = ("open", "overdue", "next-7-days", "done", "all")


class CallLog:
    def __init__(self, capacity=500):
        self.calls = deque(maxlen=capacity)
        self.lock = threading.Lock()

    def record(self, source, method, path, rows, ms, status):
        with self.lock:
            self.calls.append({"time": time.time_ns() // 1_000_000, "source": source,
                               "method": method, "path": path, "rows": rows, "ms": ms, "status": status})

    def since(self, timestamp):
        with self.lock:
            return [call for call in self.calls if call["time"] >= timestamp]


CALLS = CallLog()


class BadRequest(Exception):
    pass


class NotFound(Exception):
    pass


def demo_tz():
    name = os.environ.get("DEMO_TZ", "UTC")
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(name)
    except Exception:  # no tz database in the image, or an unknown name
        return timezone.utc


def load(name):
    with open(DATA_DIR / name, encoding="utf-8") as f:
        return json.load(f)


class Brain:
    """The three demo stores, with dates resolved against `today`."""

    def __init__(self, today=None, tz=None):
        self.tz = tz or demo_tz()
        self.today = today or datetime.now(self.tz).date()
        crm, cal, notes = load("crm.json"), load("calendar.json"), load("notes.json")
        self.companies = crm["companies"]
        self.people = crm["people"]
        self.owner = cal["owner"].lower()
        self.meetings = [self._meeting(m) for m in cal["meetings"]]
        self.commitments = [self._commitment(c) for c in notes["commitments"]]
        self.notes = [self._note(n) for n in notes["notes"]]

    # -- resolving offsets ------------------------------------------------------------------------------------
    def _day(self, value):
        if isinstance(value, int) or value.lstrip("+-").isdigit():
            return self.today + timedelta(days=int(value))
        return date.fromisoformat(value)

    def _meeting(self, m):
        day = self._day(m["date"] if "date" in m else m["day"])
        hh, mm = (int(x) for x in m["time"].split(":"))
        start = datetime(day.year, day.month, day.day, hh, mm, tzinfo=self.tz)
        duration = timedelta(minutes=int(m["minutes"]))
        end = ((start.astimezone(timezone.utc) + duration).astimezone(self.tz)
               if "date" in m else start + duration)
        attendees = [a.lower() for a in m["attendees"] if a.lower() != self.owner]
        return {
            "meeting_id": m["meeting_id"],
            "title": m["title"],
            "start": start.isoformat(),
            "end": end.isoformat(),
            "location": m["location"],
            "agenda": m.get("agenda", ""),
            "attendee_count": len(attendees),
            "_day": (day - self.today).days,
            "_organiser": m["organiser"].lower(),
            "_attendees": attendees,
        }

    def _commitment(self, c):
        due = self._day(c["due"]) if c["due"] != "" else None
        return {
            "commitment_id": c["commitment_id"],
            "text": c["text"],
            "direction": "owed_to_me" if c["direction"] == "they_owe" else c["direction"],
            "counterparty": c["counterparty"].lower(),
            "due": due.isoformat() if due else "",
            "overdue": c["status"] == "open" and due is not None and due < self.today,
            "status": c["status"],
            "meeting_id": c["meeting_id"],
            "_due_offset": (due - self.today).days if due else None,
        }

    def _note(self, n):
        day = self._day(n["date"] if "date" in n else n["day"])
        return {
            "note_id": n["note_id"],
            "about": n["about"].lower(),
            "date": day.isoformat(),
            "title": n["title"],
            "text": n["text"],
            "meeting_id": n["meeting_id"],
            "_day": (day - self.today).days,
        }

    # -- CRM --------------------------------------------------------------------------------------------------
    def find_people(self, q):
        q = (q or "").strip().lower()
        return [p for p in self.people if not q or q in p["name"].lower() or q in p["email"].lower()]

    def person_by_email(self, email):
        email = (email or "").strip().lower()
        for p in self.people:
            if p["email"] == email:
                return p
        raise NotFound(f"no person with email {email}")

    def find_companies(self, q):
        q = (q or "").strip().lower()
        return [c for c in self.companies if not q or q in c["name"].lower() or q in c["domain"].lower()]

    def company_by_id(self, cid):
        for c in self.companies:
            if c["company_id"] == cid:
                return c
        raise NotFound(f"no company with id {cid}")

    def contacts_at(self, cid):
        self.company_by_id(cid)
        return [{k: p[k] for k in ("person_id", "name", "email", "title")}
                for p in self.people if p["company_id"] == cid and not p["is_me"]]

    # -- calendar ---------------------------------------------------------------------------------------------
    def _in_window(self, day, window):
        if window not in CALENDAR_WINDOWS:
            raise BadRequest(f"window must be one of {', '.join(CALENDAR_WINDOWS)}")
        return {"today": day == 0, "tomorrow": day == 1, "next-7-days": 0 <= day <= 6,
                "last-30-days": -30 <= day <= -1, "all": True}[window]

    @staticmethod
    def _public(row):
        return {k: v for k, v in row.items() if not k.startswith("_")}

    def meetings_in(self, window):
        rows = [m for m in self.meetings if self._in_window(m["_day"], window)]
        return [self._public(m) for m in sorted(rows, key=lambda m: m["start"])]

    def attendees_in(self, window):
        out = []
        for m in sorted(self.meetings, key=lambda m: m["start"]):
            if not self._in_window(m["_day"], window):
                continue
            for email in m["_attendees"]:
                out.append({
                    "meeting_id": m["meeting_id"], "title": m["title"], "start": m["start"], "end": m["end"],
                    "location": m["location"], "email": email,
                    "role": "organiser" if email == m["_organiser"] else "attendee",
                })
        return out

    def meeting_by_id(self, mid):
        for m in self.meetings:
            if m["meeting_id"] == mid:
                return self._public(m)
        raise NotFound(f"no meeting with id {mid}")

    def meetings_with(self, email):
        email = (email or "").strip().lower()
        rows = [m for m in self.meetings if email in m["_attendees"]]
        rows.sort(key=lambda m: m["start"], reverse=True)
        return [{"meeting_id": m["meeting_id"], "title": m["title"], "start": m["start"], "location": m["location"],
                 "tense": "past" if m["_day"] < 0 else "today" if m["_day"] == 0 else "upcoming"} for m in rows]

    # -- notes ------------------------------------------------------------------------------------------------
    def commitments_due(self, window):
        if window not in DUE_WINDOWS:
            raise BadRequest(f"window must be one of {', '.join(DUE_WINDOWS)}")
        keep = {
            "open": lambda c: c["status"] == "open",
            "overdue": lambda c: c["overdue"],
            "next-7-days": lambda c: c["status"] == "open" and c["_due_offset"] is not None and c["_due_offset"] <= 6,
            "done": lambda c: c["status"] == "done",
            "all": lambda c: True,
        }[window]
        return [self._public(c) for c in sorted(self.commitments, key=lambda c: c["due"]) if keep(c)]

    def _open_with(self, email, direction):
        email = (email or "").strip().lower()
        rows = [c for c in self.commitments
                if c["counterparty"] == email and c["direction"] == direction and c["status"] == "open"]
        return [{k: c[k] for k in ("commitment_id", "text", "due", "overdue", "meeting_id")}
                for c in sorted(rows, key=lambda c: c["due"])]

    def what_i_owe(self, email):
        return self._open_with(email, "i_owe")

    def what_they_owe_me(self, email):
        return self._open_with(email, "owed_to_me")

    def find_notes(self, q):
        q = (q or "").strip().lower()
        rows = [n for n in self.notes if not q or q in n["title"].lower() or q in n["text"].lower()]
        return [self._public(n) for n in sorted(rows, key=lambda n: n["date"], reverse=True)]

    def notes_about(self, email):
        email = (email or "").strip().lower()
        rows = sorted((n for n in self.notes if n["about"] == email), key=lambda n: n["date"], reverse=True)
        return [{k: n[k] for k in ("note_id", "date", "title", "text")} for n in rows]


# path -> (query parameter, Brain method)
ROUTES = {
    "/crm/people": ("q", "find_people"),
    "/crm/people/by-email": ("email", "person_by_email"),
    "/crm/companies": ("q", "find_companies"),
    "/crm/companies/by-id": ("id", "company_by_id"),
    "/crm/companies/contacts": ("id", "contacts_at"),
    "/calendar/meetings": ("window", "meetings_in"),
    "/calendar/attendees": ("window", "attendees_in"),
    "/calendar/meetings/by-id": ("id", "meeting_by_id"),
    "/calendar/meetings/with": ("email", "meetings_with"),
    "/notes/commitments": ("window", "commitments_due"),
    "/notes/commitments/i-owe": ("email", "what_i_owe"),
    "/notes/commitments/owed-to-me": ("email", "what_they_owe_me"),
    "/notes/notes": ("q", "find_notes"),
    "/notes/notes/about": ("email", "notes_about"),
}


class Handler(BaseHTTPRequestHandler):
    server_version = "company-brain-feeds/0.1"

    def _send(self, status, body):
        data = json.dumps(body).encode()
        if self.source in ("crm", "calendar", "notes", "wiki"):
            # Record before sending. Orbital can complete as soon as it receives this response.
            rows = 0
            if 200 <= status < 300:
                rows = len(body) if isinstance(body, list) else 1
            CALLS.record(self.source, self.command, self.path, rows,
                         (time.monotonic_ns() - self.started) // 1_000_000, status)
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self.started = time.monotonic_ns()
        url = urlparse(self.path)
        self.source = url.path.strip("/").split("/", 1)[0]
        if url.path == "/health":
            return self._send(200, {"ok": True})
        if url.path == "/_calls":
            try:
                since = int(parse_qs(url.query, keep_blank_values=True).get("since", ["0"])[0])
            except ValueError:
                return self._send(400, {"error": "since must be an epoch time in milliseconds"})
            return self._send(200, CALLS.since(since))
        wiki_route = wiki.ROUTES.get(url.path.rstrip("/"))
        if wiki_route:
            param, method = wiki_route
            value = parse_qs(url.query, keep_blank_values=True).get(param, [""])[0]
            try:
                return self._send(200, getattr(wiki.current(), method)(value))
            except ValueError as e:
                return self._send(400, {"error": str(e)})
            except LookupError as e:
                return self._send(404, {"error": str(e)})
        route = ROUTES.get(url.path.rstrip("/"))
        if not route:
            return self._send(404, {"error": f"no such endpoint: {url.path}"})
        param, method = route
        value = parse_qs(url.query, keep_blank_values=True).get(param, [""])[0]
        try:
            # A fresh Brain per request, so dates roll over at midnight and edits to the JSON show up at once.
            result = getattr(Brain(), method)(value)
        except BadRequest as e:
            return self._send(400, {"error": str(e)})
        except NotFound as e:
            return self._send(404, {"error": str(e)})
        self._send(200, result)

    def log_message(self, fmt, *args):
        source = self.path.split("/")[1] if self.path.count("/") > 1 else "-"
        sys.stdout.write(f"{source:<8} {self.command} {self.path} -> {args[1] if len(args) > 1 else ''}\n")
        sys.stdout.flush()


def main():
    Brain()  # fail fast on a broken data file
    wiki.current()  # and on a broken wiki page
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"company-brain feeds on {HOST}:{PORT} (data {DATA_DIR}, today {Brain().today})", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
