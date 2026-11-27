#!/usr/bin/env python3
"""Record a running demo into a folder that can be served by a static host."""
import argparse
import json
import tempfile
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
APP_FILES = ("today.html", "who-is-this.html")


def get_json(url, body=None):
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=65) as response:
        return json.load(response)


def paced(items):
    # Both routes share the demo's 20-query sliding minute. Space requests across both phases.
    for item in items:
        time.sleep(3.1)
        yield item


def record_questions(base):
    questions = get_json(base + "/api/questions")
    if not isinstance(questions, list) or not questions:
        raise ValueError("The live demo returned no questions.")
    recorded = []
    for question in paced(questions):
        title, subtitle, taxiql = (question[key] for key in ("title", "subtitle", "taxiql"))
        if not all(isinstance(s, str) for s in (title, subtitle, taxiql)) or not title or not taxiql.strip():
            raise ValueError("The live demo returned an incomplete question.")
        print(f"Recording question {len(recorded) + 1} of {len(questions)}: {title}", flush=True)
        answer = get_json(base + "/api/ask", {"taxiql": taxiql})
        if not isinstance(answer, dict) or answer.get("taxiql") != taxiql:
            raise ValueError(f"The answer did not match the query for {title}")
        result, calls = answer.get("result"), answer.get("calls")
        if not result or (isinstance(result, dict) and "error" in result):
            raise ValueError(f"Missing answer for {title}")
        if not isinstance(calls, list) or not calls or not isinstance(answer.get("ms"), int):
            raise ValueError(f"Incomplete answer or trace for {title}")
        for call in calls:
            if (not isinstance(call, dict) or
                    not all(isinstance(call.get(k), str) for k in ("source", "method", "path")) or
                    not all(isinstance(call.get(k), int) for k in ("rows", "ms", "status"))):
                raise ValueError(f"Incomplete source call for {title}")
        recorded.append({"title": title, "subtitle": subtitle, "taxiql": taxiql,
                         "result": result, "calls": calls, "ms": answer["ms"]})
    sources = {call["source"] for call in recorded[0]["calls"]}
    if not {"calendar", "crm", "notes"}.issubset(sources):
        raise ValueError("The first question is missing its calendar, CRM or notes trace.")
    return recorded


def search_terms(crm):
    terms = ["priya"]
    for person in crm["people"]:
        name = person["name"].lower()
        parts = name.split()
        terms.extend((parts[0], parts[-1], name))
    terms.extend(company["name"].lower() for company in crm["companies"])
    return list(dict.fromkeys(terms))


def capture_answer(answers, response, displayed_query, label):
    if not response.ok:
        raise ValueError(f"{label} returned HTTP {response.status}.")
    query = response.request.post_data
    if not query or query != displayed_query or query in answers:
        raise ValueError(f"Missing, mismatched or repeated query for {label}.")
    rows = response.json()
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ValueError(f"{label} did not return a list of rows.")
    answers[query] = rows
    return rows


def record_apps(base, terms):
    try:
        from playwright.sync_api import Error, sync_playwright
    except ImportError:
        raise ValueError("Recording the apps needs Playwright for Python and its Chromium browser.") from None

    answers = {}
    with sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch()
            page = browser.new_page()
            page.set_default_timeout(65_000)
            for term in paced([None, *terms]):
                label = f"Who is this? ({term})" if term else "Today"
                print(f"Recording {label}", flush=True)
                with page.expect_response(lambda r: urlsplit(r.url).path == "/api/taxiql" and
                                          r.request.method == "POST") as reply:
                    if term is None:
                        page.goto(base + "/today")
                    elif term == "priya":
                        page.goto(base + "/who")
                    else:
                        page.locator("#q").fill(term)
                        page.get_by_role("button", name="Look up").click()
                rows = capture_answer(answers, reply.value, page.locator("#query").text_content(), label)
                if term == "priya" and not any(row.get("name") == "Priya Natarajan" for row in rows):
                    raise ValueError("The default search did not return Priya Natarajan.")
                if term is None:
                    if not rows:
                        raise ValueError("Today returned no meetings for the recording.")
                    page.locator(".meeting").first.wait_for()
                    # MeetingStart carries the feed's local UTC offset, even on a remote demo.
                    meeting = datetime.fromisoformat(rows[0]["start"].replace("Z", "+00:00"))
                elif rows:
                    page.locator(".card").first.wait_for()
                else:
                    page.get_by_text(f'Nobody matching “{term}”.', exact=True).wait_for()
            browser.close()
        except Error as exc:
            raise ValueError(f"Could not record the apps in Chromium: {exc}") from exc
    return answers, meeting


def check_destination(out):
    if out.is_symlink():
        raise ValueError("Choose an output directory rather than a symbolic link.")
    if not out.exists() or (out.is_dir() and not any(out.iterdir())):
        return
    # Only replace a directory we can identify as a previous export.
    index = out / "index.html"
    if index.is_file() and '<html data-recorded-at="' in index.read_text(encoding="utf-8"):
        apps = out / "apps"
        files = {index, out / "snapshot.json", apps / "answers.json", *(apps / name for name in APP_FILES)}
        shots = out / "screenshots"
        images = {path for path in shots.glob("*.png") if path.is_file()} | ({shots} if shots.is_dir() else set())
        if set(out.rglob("*")) == files | {apps} | images and all(path.is_file() for path in files):
            return
    raise ValueError("Choose an empty output directory or a previous static export.")


def export_site(base, out):
    out = out.absolute()
    check_destination(out)
    started = datetime.now(timezone.utc)
    questions = record_questions(base)
    crm = json.loads((ROOT / "feeds/data/crm.json").read_text(encoding="utf-8"))
    terms = search_terms(crm)
    answers, meeting = record_apps(base, terms)
    if len(answers) != 1 + len(terms):
        raise ValueError("The app recording is incomplete.")
    if (meeting.utcoffset() is None or started.astimezone(meeting.tzinfo).date() != meeting.date() or
            datetime.now(meeting.tzinfo).date() != meeting.date()):
        raise ValueError("The demo date changed during the recording. Run the export again.")
    recorded_at = started.isoformat(timespec="seconds")
    snapshot = {"recorded_at": recorded_at, "questions": questions}

    # Finish all five files before moving an earlier recording out of the way.
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as temp:
        site = Path(temp) / "site"
        (site / "apps").mkdir(parents=True)
        for target, data in (("snapshot.json", snapshot), ("apps/answers.json", answers)):
            (site / target).write_text(json.dumps(data, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
        for source in [ROOT / "demo/site/index.html", *(ROOT / "apps" / name for name in APP_FILES)]:
            page = source.read_text(encoding="utf-8")
            page = page.replace("<html ", f'<html data-recorded-at="{recorded_at}" ', 1)
            if source.name == "index.html":
                page = page.replace("?direct=/api&amp;q=priya", "?snapshot=answers.json")
                page = page.replace("?direct=/api", "?snapshot=answers.json")
                target = site / "index.html"
            else:
                target = site / "apps" / source.name
            target.write_text(page, encoding="utf-8")
        shots = ROOT / "demo/site/screenshots"
        if shots.is_dir():
            (site / "screenshots").mkdir()
            for image in sorted(shots.glob("*.png")):
                (site / "screenshots" / image.name).write_bytes(image.read_bytes())
        check_destination(out)
        previous = Path(temp) / "previous"
        try:
            if out.exists():
                out.rename(previous)
            site.rename(out)
        finally:
            if previous.exists() and not out.exists():
                previous.rename(out)
    print(f"Exported {len(questions)} questions and {len(answers)} app answers to {out}.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="An empty directory or a previous static export")
    parser.add_argument("--demo-url", default="http://localhost:9030", help="Origin of the running demo")
    args = parser.parse_args()
    base = args.demo_url.rstrip("/")
    parts = urlsplit(base)
    if parts.scheme not in ("http", "https") or not parts.netloc or parts.query or parts.fragment:
        parser.error("--demo-url must be an HTTP or HTTPS demo URL")
    try:
        export_site(base, args.out)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.exit(1, f"Export stopped: {exc}\n")


if __name__ == "__main__":
    main()
