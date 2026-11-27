#!/usr/bin/env python3
"""Import timed meetings in an inclusive date window. Window bounds are days from today or YYYY-MM-DD."""
import argparse
import os
import re
import sys
from collections import defaultdict
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from urllib.parse import unquote
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

sys.path.insert(0, str(Path(__file__).resolve().parent))  # works with python3 -I too
from import_common import EMAIL, iso_day, owner_email, record_id, report, write_feed

WEEKDAYS = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")
UTC = timezone.utc
DAY = timedelta(days=1)


def events_from(path):
    # Unfold before decoding. An exporter can fold a line in the middle of a UTF-8 character.
    raw = re.sub(rb"\r?\n[ \t]", b"", path.read_bytes()).decode("utf-8-sig")
    stack, events = [], []
    cancel = False
    for line in raw.splitlines():
        if not line:
            continue
        # Only an unquoted colon separates the params from the property value.
        match = re.match(r'^((?:[^":]|"[^"]*")*):(.*)$', line)
        if not match:
            raise ValueError("invalid iCalendar content line")
        head, value = match.groups()
        parts = re.findall(r'(?:[^;"]|"[^"]*")+', head)
        if not parts:
            raise ValueError("missing iCalendar property name")
        name = parts[0].upper()
        if name == "BEGIN":
            stack.append(value.upper())
            if stack[-1] == "VEVENT":
                events.append(defaultdict(list))
        elif name == "END":
            if not stack or stack.pop() != value.upper():
                raise ValueError("mismatched iCalendar END")
        elif stack == ["VCALENDAR"] and name == "METHOD":
            cancel = value.upper() == "CANCEL"
        elif stack and stack[-1] == "VEVENT":
            params = {}
            for param in parts[1:]:
                k, _, v = param.partition("=")
                params[k.upper()] = v.strip('"')
            events[-1][name].append((params, value))
    if stack or "BEGIN:VCALENDAR" not in raw.upper():
        raise ValueError("expected a complete VCALENDAR")
    return [] if cancel else events


def first(event, name, default=""):
    return event.get(name, [({}, default)])[0][1]


def unescape(value):
    return re.sub(r"\\([nN,;\\])", lambda m: "\n" if m[1].lower() == "n" else m[1], value)


def mailto(value):
    prefix, _, addr = value.partition(":")
    addr = unquote(addr).strip().lower()
    return addr if prefix.lower() == "mailto" and EMAIL.fullmatch(addr) else ""


def timestamp(prop, fallback):
    params, value = prop
    tz = UTC if value.endswith("Z") else ZoneInfo(params["TZID"]) if "TZID" in params else fallback
    fmt = "%Y%m%dT%H%M%S" if len(value.rstrip("Z")) == 15 else "%Y%m%dT%H%M"
    return datetime.strptime(value.rstrip("Z"), fmt).replace(tzinfo=tz)


def duration(event, start):
    if "DTEND" in event:
        end = timestamp(event["DTEND"][0], start.tzinfo)
        length = end.astimezone(UTC) - start.astimezone(UTC)
    else:
        value = first(event, "DURATION", "PT0M")
        match = re.fullmatch(r"P(?:(\d+)W|(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?)", value)
        if not match:
            raise ValueError("invalid DURATION")
        weeks, days, hours, minutes, seconds = (int(v or 0) for v in match.groups())
        length = timedelta(weeks=weeks, days=days, hours=hours, minutes=minutes, seconds=seconds)
    if length < timedelta():
        raise ValueError("end is before start")
    return int(length.total_seconds() // 60)


def occurrences(event, start, low, high):
    """Count from DTSTART in its own zone, then filter by the requested output window."""
    if not event.get("RRULE"):
        yield start
        return
    rule = dict(piece.split("=", 1) for piece in first(event, "RRULE").upper().split(";"))
    freq = rule.get("FREQ")
    if (len(event["RRULE"]) != 1 or freq not in ("DAILY", "WEEKLY") or
            rule.keys() - {"FREQ", "INTERVAL", "BYDAY", "COUNT", "UNTIL", "WKST"}):
        raise ValueError("unsupported RRULE")
    interval = int(rule.get("INTERVAL", 1))
    count = int(rule["COUNT"]) if "COUNT" in rule else None
    if interval < 1 or (count is not None and count < 1):
        raise ValueError("RRULE INTERVAL and COUNT must be positive")
    week_start = WEEKDAYS.index(rule.get("WKST", "MO"))
    days = {WEEKDAYS.index(d) for d in rule["BYDAY"].split(",")} if "BYDAY" in rule else set()
    if freq == "WEEKLY" and not days:
        days.add(start.weekday())
    until = rule.get("UNTIL")
    if until and len(until) == 8:
        until = datetime.combine(datetime.strptime(until, "%Y%m%d").date(), time.max, start.tzinfo)
    elif until:
        until = timestamp(({}, until), start.tzinfo)

    anchor = start.date()
    day = anchor if count is not None else max(anchor, low.astimezone(start.tzinfo).date())
    week_offset = (anchor.weekday() - week_start) % 7
    last = high.astimezone(start.tzinfo).date()
    seen = 0
    while day <= last:
        current = datetime.combine(day, start.timetz())
        if until and current > until:
            break
        elapsed = (day - anchor).days
        periods = elapsed if freq == "DAILY" else (elapsed + week_offset) // 7
        if day == anchor or (periods % interval == 0 and (not days or day.weekday() in days)):
            # A local wall time in a spring-forward gap is not a recurrence.
            if current.astimezone(UTC).astimezone(start.tzinfo) == current:
                yield current
                seen += 1
                if seen == count:
                    break
        day += DAY


def event_meetings(event, owner, low, high, overrides):
    uid = first(event, "UID") or record_id("uid", event)
    if first(event, "STATUS").upper() == "CANCELLED":
        return []
    if "DTSTART" not in event:
        raise ValueError("missing DTSTART")
    params, value = event["DTSTART"][0]
    if params.get("VALUE", "").upper() == "DATE" or len(value) == 8:
        raise ValueError("all-day event")
    start = timestamp((params, value), low.tzinfo)
    minutes = duration(event, start)
    organiser = mailto(first(event, "ORGANIZER"))
    attendees = dict.fromkeys(mailto(v) for _, v in event.get("ATTENDEE", []))
    attendees[organiser] = None
    people = [addr for addr in attendees if addr and addr != owner]
    if not people:
        return []
    excluded, excluded_days = set(), set()
    for params, values in event.get("EXDATE", []):
        for value in values.split(","):
            if len(value) == 8:
                excluded_days.add(datetime.strptime(value, "%Y%m%d").date())
            else:
                excluded.add(timestamp((params, value), start.tzinfo).astimezone(UTC))
    moved_from = None
    if "RECURRENCE-ID" in event:
        moved_from = timestamp(event["RECURRENCE-ID"][0], start.tzinfo).astimezone(UTC)
    meetings = []
    for instance in occurrences(event, start, low, high):
        instant = instance.astimezone(UTC)
        local = instance.astimezone(low.tzinfo)
        if not low <= local <= high or instant in excluded or instance.date() in excluded_days:
            continue
        if moved_from is None and (uid, instant) in overrides:
            continue
        meetings.append({"meeting_id": record_id("m", uid, (moved_from or instant).isoformat()),
                         "date": local.date().isoformat(), "time": local.strftime("%H:%M"), "minutes": minutes,
                         "title": unescape(first(event, "SUMMARY")), "location": unescape(first(event, "LOCATION")),
                         "agenda": unescape(first(event, "DESCRIPTION")), "organiser": organiser, "attendees": people})
    return meetings


def import_calendar(path, owner, low, high):
    events = events_from(path)
    overrides = set()
    for event in events:
        if "RECURRENCE-ID" in event:
            try:
                original = timestamp(event["RECURRENCE-ID"][0], low.tzinfo)
                overrides.add((first(event, "UID"), original.astimezone(UTC)))
            except (ValueError, ZoneInfoNotFoundError) as error:
                report(f"Warning: invalid RECURRENCE-ID ({error})")
    rows = {}
    for n, event in enumerate(events, 1):
        try:
            for row in event_meetings(event, owner, low, high, overrides):
                rows[row["meeting_id"]] = row
        except (ValueError, OverflowError, ZoneInfoNotFoundError) as error:
            report(f"Warning: skipped event {n} ({error})")
    return {"owner": owner, "meetings": sorted(rows.values(), key=lambda r: (r["date"], r["time"], r["meeting_id"]))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("calendar", type=Path)
    parser.add_argument("--me", required=True, type=owner_email)
    parser.add_argument("--from", dest="start", default="-30")
    parser.add_argument("--to", dest="end", default="30")
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    tz = ZoneInfo(os.environ.get("DEMO_TZ", "Europe/London"))
    today = datetime.now(tz).date()

    def bound(value):
        return today + timedelta(days=int(value)) if re.fullmatch(r"[+-]?\d+", value) else iso_day(value)

    start, end = bound(args.start), bound(args.end)
    if start > end:
        parser.error("--from must be on or before --to")
    data = import_calendar(args.calendar, args.me, datetime.combine(start, time.min, tz),
                           datetime.combine(end, time.max, tz))
    write_feed(args.out, "calendar.json", data)
    print(f"Wrote {len(data['meetings'])} meetings.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, OverflowError, ZoneInfoNotFoundError) as error:
        sys.exit(str(error))
