#!/usr/bin/env python3
"""Check the local feed files. Shape errors exit 1. Broken links are warnings."""
import argparse
import json
import re
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # works with python3 -I too
from import_common import EMAIL, iso_day

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "feeds"))
import wiki  # noqa: E402

FILES = {"crm": ("companies", "people"), "calendar": ("meetings",), "notes": ("notes", "commitments")}
IDS = {"companies": "company_id", "people": "person_id", "meetings": "meeting_id",
       "notes": "note_id", "commitments": "commitment_id"}
TEXT = {
    "companies": ("name", "domain", "sector", "stage", "owner"),
    "people": ("name", "title", "city", "company_id"),
    "meetings": ("title", "location", "organiser"),
    "notes": ("title", "text", "meeting_id"),
    "commitments": ("text", "meeting_id"),
}


def email(value):
    return isinstance(value, str) and bool(EMAIL.fullmatch(value))


def whole_number(value):
    return type(value) is int or (isinstance(value, str) and bool(re.fullmatch(r"[+-]?\d+", value)))


def calendar_day(row):
    if "date" in row:
        return iso_day(row["date"])
    if not whole_number(row.get("day")):
        raise ValueError("expected an ISO date or a day offset")
    return date.today() + timedelta(days=int(row["day"]))


def validate_row(kind, row):
    if not isinstance(row, dict):
        raise ValueError("expected a record")
    uid = row.get(IDS[kind])
    if not isinstance(uid, str) or not uid.strip():
        raise ValueError(f"expected a non-empty {IDS[kind]}")
    for field in TEXT[kind]:
        if not isinstance(row.get(field), str):
            raise ValueError(f"{field} must be a string")
    if kind == "people":
        if not email(row.get("email")) or row["email"] != row["email"].lower():
            raise ValueError("email must be a lower-case email address")
        if not isinstance(row.get("is_me"), bool):
            raise ValueError("is_me must be true or false")
    elif kind == "meetings":
        day = calendar_day(row)
        if not isinstance(row.get("time"), str) or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", row["time"]):
            raise ValueError("time must be HH:MM")
        if not whole_number(row.get("minutes")) or int(row["minutes"]) < 0:
            raise ValueError("minutes must be a non-negative integer")
        datetime.combine(day, time.fromisoformat(row["time"])) + timedelta(minutes=int(row["minutes"]))
        if not isinstance(row.get("attendees"), list) or not all(email(a) for a in row["attendees"]):
            raise ValueError("attendees must be a list of email addresses")
        if row["organiser"] and not email(row["organiser"]):
            raise ValueError("organiser must be an email address or empty")
        if not isinstance(row.get("agenda", ""), str):
            raise ValueError("agenda must be a string")
    elif kind == "notes":
        calendar_day(row)
        if not email(row.get("about")):
            raise ValueError("about must be an email address")
    elif kind == "commitments":
        if "due" not in row:
            raise ValueError("missing due")
        due = row["due"]
        if whole_number(due):
            date.today() + timedelta(days=int(due))
        elif due != "":
            iso_day(due)
        if row.get("direction") not in ("i_owe", "they_owe", "owed_to_me"):
            raise ValueError("unknown direction")
        if row.get("status") not in ("open", "done"):
            raise ValueError("status must be open or done")
        if not email(row.get("counterparty")):
            raise ValueError("counterparty must be an email address")


def check(folder):
    errors, warnings = [], []
    counts = {}
    records = {kind: [] for kind in IDS}
    for source, kinds in FILES.items():
        path = folder / (source + ".json")
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("expected an object")
        except (OSError, ValueError) as error:
            errors.append(f"{path.name}: {error}")
            continue
        if source == "calendar" and not email(data.get("owner")):
            errors.append("calendar.json: owner must be an email address")
        for kind in kinds:
            rows = data.get(kind)
            if not isinstance(rows, list):
                errors.append(f"{path.name}: {kind} must be a list")
                continue
            counts[kind] = len(rows)
            seen = set()
            for index, row in enumerate(rows):
                try:
                    validate_row(kind, row)
                    uid = row[IDS[kind]]
                    if uid in seen:
                        raise ValueError(f"duplicate {IDS[kind]} {uid!r}")
                    seen.add(uid)
                    records[kind].append(row)
                except (ValueError, OverflowError) as error:
                    errors.append(f"{path.name}: {kind}[{index}]: {error}")

    company_ids = {c["company_id"] for c in records["companies"]}
    emails = set()
    for row in records["people"]:
        if row["email"] in emails:
            errors.append(f"crm.json: duplicate person email {row['email']}")
        emails.add(row["email"])
        if row["company_id"] and row["company_id"] not in company_ids:
            warnings.append(f"person {row['person_id']}: unknown company {row['company_id']}")
    for row in records["meetings"]:
        for addr in row["attendees"]:
            if addr.lower() not in emails:
                warnings.append(f"meeting {row['meeting_id']}: no CRM person for attendee {addr}")
    for row in records["commitments"]:
        if row["counterparty"].lower() not in emails:
            warnings.append(f"commitment {row['commitment_id']}: no CRM person for {row['counterparty']}")
    for row in records["notes"]:
        if row["about"].lower() not in emails:
            warnings.append(f"note {row['note_id']}: no CRM person for {row['about']}")
    meeting_ids = {m["meeting_id"] for m in records["meetings"]}
    for kind in ("notes", "commitments"):
        for row in records[kind]:
            if row["meeting_id"] and row["meeting_id"] not in meeting_ids:
                warnings.append(f"{row[IDS[kind]]}: unknown meeting {row['meeting_id']}")
    pages = folder / "wiki"
    if pages.exists():
        try:
            if not pages.is_dir():
                raise ValueError("expected a directory")
            index = wiki.Wiki(pages)
            counts["wiki pages"] = len(index.pages)
            index.db.close()
        except (OSError, ValueError, TypeError, OverflowError) as error:
            errors.append(f"wiki: {error}")
    return counts, errors, warnings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dir", type=Path)
    counts, errors, warnings = check(parser.parse_args().dir)
    print(", ".join(f"{count} {kind}" for kind, count in counts.items()))
    for message in warnings:
        print(f"Warning: {message}")
    for message in errors:
        print(f"Error: {message}")
    return int(bool(errors))


if __name__ == "__main__":
    sys.exit(main())
