#!/usr/bin/env python3
"""Ask Orbital four questions that join the wiki to the other sources, and check the answers.

    make up && python3 scripts/check_wiki.py        # ORBITAL_PORT=9122 if you moved it

Needs the stack running (docker compose up -d). Waits for Orbital to load the wiki's Taxi, then runs the
queries in queries/wiki.taxiql and prints what came back. Exits 1 if an answer is not what the demo data says.
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request

ORBITAL = os.environ.get("ORBITAL_URL", f"http://127.0.0.1:{os.environ.get('ORBITAL_PORT', '9022')}")


def http(path, body=None, timeout=60):
    req = urllib.request.Request(ORBITAL + path, data=body, method="POST" if body else "GET",
                                 headers={"Content-Type": "application/taxiql", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()
    except (urllib.error.URLError, OSError) as e:
        return 0, str(e)


def ask(taxiql):
    code, text = http("/api/taxiql?resultMode=RAW", taxiql.encode())
    if code != 200:
        raise SystemExit(f"Orbital answered {code}: {text[:400]}\n\nquery:\n{taxiql}")
    return json.loads(text)


def main():
    deadline = time.time() + 240
    while http("/api/types/brain.WikiPage", timeout=5)[0] != 200:
        if time.time() > deadline:
            raise SystemExit(f"Orbital at {ORBITAL} has not loaded brain.WikiPage after 4 minutes")
        time.sleep(4)
    problems = []

    def check(ok, what):
        if not ok:
            problems.append(what)

    print("W1. Search the wiki for 'antwerp hub', and follow each hit to the CRM")
    rows = ask("""given { brain.WikiQuery = 'antwerp hub' }
find { brain.WikiHit[] } as { page : brain.WikiTitle  kind : brain.WikiKind  name : brain.PersonName  company : brain.CompanyName }[]""")
    for r in rows[:4]:
        print(f"   {r['kind']:<8} {r['page']:<18} person {r.get('name') or '-':<18} company {r.get('company') or '-'}")
    people = [r for r in rows if r["kind"] == "person"]
    check(any(r["page"] == "Priya Natarajan" and r.get("name") == "Priya Natarajan" and r.get("company") == "Halden Freight"
              for r in people), "W1: Priya's page did not join to her CRM record and company")
    check(any(r["kind"] == "company" and r.get("company") == r["page"] for r in rows),
          "W1: a company page did not join to the CRM company")

    print("\nW2. The people I'm meeting in the next seven days, with their wiki page and what I owe them")
    rows = ask("""given { brain.CalendarWindow = 'next-7-days' }
find { brain.MeetingAttendee[] } as { meeting : brain.MeetingTitle  name : brain.PersonName  wiki : brain.PersonWiki  iOwe : brain.MyPromise[] }[]""")
    for r in rows[:4]:
        lede = ((r.get("wiki") or {}).get("lede") or "no page")[:70]
        print(f"   {(r.get('name') or '?'):<18} owes {len(r.get('iOwe') or [])}  wiki: {lede}")
    check(rows and all((r.get("wiki") or {}).get("lede") for r in rows), "W2: an attendee came back without a wiki page")
    check(any(r.get("iOwe") for r in rows), "W2: nobody has an open promise, so the notes did not join")

    print("\nW3. Every company with its wiki page and the people we know there")
    rows = ask("""given { brain.CompanyQuery = '' }
find { brain.Company[] } as { company : brain.CompanyName  stage : brain.RelationshipStage  wiki : brain.CompanyWiki  contacts : brain.CompanyContact[] }[]""")
    for r in rows[:4]:
        print(f"   {r['company']:<20} {r['stage']:<9} contacts {len(r.get('contacts') or [])}  "
              f"sources cited {((r.get('wiki') or {}).get('sourceCount'))}")
    outside = [r for r in rows if r["stage"] != "us"]
    check(outside and all((r.get("wiki") or {}).get("lede") for r in outside), "W3: a company came back without its page")
    check(all(not (r.get("wiki") or {}).get("lede") for r in rows if r["stage"] == "us"),
          "W3: our own company has no page, but one came back")

    print("\nW4. One page in full")
    got = ask("given { brain.WikiPageId = 'person/priya-natarajan' }\nfind { brain.WikiPageText }")
    page = got[0] if isinstance(got, list) else got
    print("   " + (page.get("text") or "").split("\n")[0], f"({len(page.get('text') or '')} characters)")
    check((page.get("text") or "").startswith("# Priya Natarajan"), "W4: the page text did not come back")

    if problems:
        print("\nFAILED:\n  " + "\n  ".join(problems))
        return 1
    print("\nOK: the wiki joined to the CRM, the calendar and the notes.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
