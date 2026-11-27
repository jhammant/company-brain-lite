#!/usr/bin/env python3
"""Write the demo wiki (feeds/data/wiki/*.md) from the demo CRM, calendar and notes.

    python3 scripts/make_wiki.py            # rewrites every page; safe to run again

In a real brain an LLM writes these pages from the records and cites what it read. Here a template stands in
for the LLM, so the demo needs no model and no key, and every sentence can be traced to the made-up data. What
matters is the shape: details at the top, text below, a [S1]-style mark after each claim. WIKI.md has the format.
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "feeds" / "data"
OUT = DATA / "wiki"
MODEL = "template (scripts/make_wiki.py), standing in for an LLM"


def slug(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


class Cites:
    """Hands out S1, S2 ... in the order sources are first used, and remembers them for the page's details."""

    def __init__(self):
        self.rows = []

    def mark(self, kind, ref):
        for row in self.rows:
            if row["ref"] == ref:
                return f"[{row['label']}]"
        self.rows.append({"label": f"S{len(self.rows) + 1}", "type": kind, "ref": ref})
        return f"[S{len(self.rows)}]"


def page(details, body, cites):
    lines = ["---"] + [f"{k}: {v}" for k, v in details.items()] + ["sources:"]
    for row in cites.rows:
        lines += [f"  - label: {row['label']}", f"    type: {row['type']}", f"    ref: {row['ref']}"]
    return "\n".join(lines + ["---", ""] + body) + "\n"


def main():
    crm = json.load(open(DATA / "crm.json"))
    cal = json.load(open(DATA / "calendar.json"))
    notes = json.load(open(DATA / "notes.json"))
    companies = {c["company_id"]: c for c in crm["companies"]}
    people = {p["email"].lower(): p for p in crm["people"]}
    me = next(p for p in crm["people"] if p["is_me"])
    me_first = me["name"].split()[0]
    OUT.mkdir(parents=True, exist_ok=True)
    for old in OUT.glob("*.md"):
        old.unlink()
    written = 0

    def meetings_with(emails):
        return sorted((m for m in cal["meetings"] if set(a.lower() for a in m["attendees"]) & emails),
                      key=lambda m: -m["day"])

    for p in crm["people"]:
        if p["is_me"]:
            continue
        email, c, cites = p["email"].lower(), companies[p["company_id"]], Cites()
        first = p["name"].split()[0]
        stage = "a colleague at" if c["stage"] == "us" else f"at {c['name']}, a {c['stage']},"
        body = [f"# {p['name']}", "",
                f"{p['name']} is {p['title']} {stage if c['stage'] != 'us' else 'at ' + c['name']} "
                f"and is based in {p['city']} {cites.mark('crm', 'crm/people/' + p['person_id'])}.".replace("  ", " ")]
        if c["stage"] != "us":
            body += ["", "## Where they sit", "",
                     f"{c['name']} works in {c['sector'].lower()}. {c['owner']} looks after the account "
                     f"{cites.mark('crm', 'crm/companies/' + c['company_id'])}."]
        met = meetings_with({email})[:4]
        if met:
            body += ["", "## Meetings", ""]
            body += [f"- {m['title']}: {m['agenda']} {cites.mark('meeting', 'calendar/meetings/' + m['meeting_id'])}"
                     for m in met]
        said = [n for n in notes["notes"] if n["about"].lower() == email]
        if said:
            body += ["", "## What was said", ""]
            body += [f"- {n['title']}: {n['text']} {cites.mark('note', 'notes/notes/' + n['note_id'])}" for n in said]
        owed = [k for k in notes["commitments"] if k["counterparty"].lower() == email and k["status"] == "open"]
        if owed:
            body += ["", "## Open between us", ""]
            for k in owed:
                who = f"{me_first} owes {first}" if k["direction"] == "i_owe" else f"{first} owes {me_first}"
                body.append(f"- {who}: {k['text']} {cites.mark('commitment', 'notes/commitments/' + k['commitment_id'])}")
        details = {"id": f"person/{slug(p['name'])}", "title": p["name"], "kind": "person", "subject": p["name"],
                   "email": email, "generated_day": -1, "model": MODEL, "version": 1}
        (OUT / f"person-{slug(p['name'])}.md").write_text(page(details, body, cites), encoding="utf-8")
        written += 1

    for c in crm["companies"]:
        if c["stage"] == "us":
            continue
        cites = Cites()
        staff = [p for p in crm["people"] if p["company_id"] == c["company_id"]]
        emails = {p["email"].lower() for p in staff}
        body = [f"# {c['name']}", "",
                f"{c['name']} is a {c['stage']} in {c['sector'].lower()}. {c['owner']} looks after the account "
                f"{cites.mark('crm', 'crm/companies/' + c['company_id'])}."]
        if staff:
            body += ["", "## People", ""]
            body += [f"- {p['name']}, {p['title']}, {p['city']} {cites.mark('crm', 'crm/people/' + p['person_id'])}"
                     for p in staff]
        met = meetings_with(emails)[:5]
        if met:
            body += ["", "## Meetings", ""]
            body += [f"- {m['title']}: {m['agenda']} {cites.mark('meeting', 'calendar/meetings/' + m['meeting_id'])}"
                     for m in met]
        said = [n for n in notes["notes"] if n["about"].lower() in emails]
        if said:
            body += ["", "## What we have learned", ""]
            body += [f"- {n['text']} {cites.mark('note', 'notes/notes/' + n['note_id'])}" for n in said]
        owed = [k for k in notes["commitments"] if k["counterparty"].lower() in emails and k["status"] == "open"]
        if owed:
            body += ["", "## Open between us", ""]
            for k in owed:
                other = people[k["counterparty"].lower()]["name"].split()[0]
                who = f"{me_first} owes {other}" if k["direction"] == "i_owe" else f"{other} owes {me_first}"
                body.append(f"- {who}: {k['text']} {cites.mark('commitment', 'notes/commitments/' + k['commitment_id'])}")
        details = {"id": f"company/{slug(c['name'])}", "title": c["name"], "kind": "company", "subject": c["name"],
                   "company_id": c["company_id"], "generated_day": -1, "model": MODEL, "version": 1}
        (OUT / f"company-{slug(c['name'])}.md").write_text(page(details, body, cites), encoding="utf-8")
        written += 1

    print(f"wrote {written} pages to {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
