#!/usr/bin/env python3
"""Check an exported demo in Chromium using only a local static file server."""
import argparse
import json
import re
import tempfile
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit


def check_urls(page):
    urls = page.locator("[href], [src], [action]").evaluate_all("""elements => elements.flatMap(el =>
        ["href", "src", "action"].filter(key => el.hasAttribute(key)).map(key => el.getAttribute(key)))""")
    for url in urls:
        parts = urlsplit(url)
        assert (not parts.scheme and not parts.netloc and not url.startswith(("/", "\\")) or
                parts.scheme == "https" and parts.netloc), f"Expected a relative or HTTPS URL, found {url!r}"


def check_pages(browser, base, folder, expect):
    snapshot = json.loads((folder / "snapshot.json").read_text(encoding="utf-8"))
    answers = json.loads((folder / "apps/answers.json").read_text(encoding="utf-8"))
    requests = []
    errors = []
    context = browser.new_context(permissions=["clipboard-read", "clipboard-write"])
    context.on("request", lambda request: requests.append(request.url))
    context.route("**/*", lambda route: route.continue_() if route.request.url.startswith(base) else route.abort())
    page = context.new_page()
    page.on("pageerror", lambda error: errors.append(str(error)))

    def open_home():
        page.goto(base)
        expect(page.locator("#status")).to_have_text(re.compile(r"^Recorded from Orbital on .+\d\d:\d\d UTC$"))
        check_urls(page)

    open_home()
    for label in ("Run", "Edit", "Reset"):
        expect(page.get_by_role("button", name=label, exact=True)).to_have_count(0)
    expect(page.get_by_role("link", name="Run it yourself")).to_have_attribute("href", "#setup")
    questions = page.locator(".question")
    assert snapshot["questions"], "The recording has no questions"
    expect(questions).to_have_count(len(snapshot["questions"]))
    for index, recorded in enumerate(snapshot["questions"]):
        questions.nth(index).click()
        expect(page.locator("#title")).to_have_text(recorded["title"])
        expect(page.locator("#query")).to_have_value(recorded["taxiql"])
        expect(page.locator("#answer")).to_be_visible()
        expect(page.locator("#answer")).not_to_be_empty()
        calls = recorded["calls"]
        assert calls, f'No recorded trace for {recorded["title"]}'
        expect(page.locator("#calls li")).to_have_count(len(calls))
        expect(page.locator("#summary")).to_contain_text(f'in {recorded["ms"]} ms')
        trace = page.locator("#calls li").evaluate_all("""items => items.map(li => [
            li.value, li.closest("section").dataset.source, li.querySelector(".path").textContent,
            li.querySelector(".metrics").textContent])""")
        for order, (entry, call) in enumerate(zip(sorted(trace), calls), 1):
            number, source, path, metrics = entry
            assert number == order
            assert source == call["source"] and path == f'{call["method"]} {call["path"]}'
            noun = "row" if call["rows"] == 1 else "rows"
            status = "" if call["status"] == 200 else f' · HTTP {call["status"]}'
            assert metrics == f'{call["rows"]} {noun} · {call["ms"]} ms{status}'
        if index == 0:
            sources = {entry[1] for entry in trace}
            assert {"calendar", "crm", "notes"} <= sources, f"First question called {sources}"
        page.locator("#raw-toggle").click()
        assert json.loads(page.locator("#raw").inner_text()) == recorded["result"]
        page.locator("#raw-toggle").click()
        page.get_by_role("button", name="Copy", exact=True).click()
        expect(page.locator("#message")).to_have_text("TaxiQL copied.")
        assert page.evaluate("navigator.clipboard.readText()") == recorded["taxiql"]
    print(f'OK: answers, traces and Copy for {len(snapshot["questions"])} questions')

    page.locator('a[href="apps/today.html?snapshot=answers.json"]').click()
    expect(page.locator(".meeting").first).to_be_visible()
    expect(page.locator(".meeting .title").first).not_to_be_empty()
    expect(page.locator(".via")).to_contain_text("Recorded from Orbital")
    check_urls(page)
    open_home()
    page.locator('a[href="apps/who-is-this.html?snapshot=answers.json"]').click()
    expect(page.locator(".card .name").first).to_contain_text("Priya Natarajan")
    expect(page.locator(".via")).to_contain_text("Recorded from Orbital")
    check_urls(page)

    def search(term):
        page.locator("#q").fill(term)
        page.get_by_role("button", name="Look up").click()

    search("Whitfield")
    expect(page.locator(".card .name").first).to_contain_text("Ben Whitfield")
    search("Halden Freight")
    company_rows = answers[page.locator("#query").text_content()]
    if company_rows:
        expect(page.locator(".card")).to_have_count(len(company_rows))
    else:
        expect(page.locator("#out")).to_have_text("Nobody matching “Halden Freight”.")
    search("unrecorded example")
    for text in ("This search was not recorded", "Priya Natarajan", "Halden Freight", "make demo-site"):
        expect(page.locator("#out")).to_contain_text(text)
    assert requests.count(base + "apps/answers.json") == 2, "Each app should load the map once"
    api = [url for url in requests if "/api/" in urlsplit(url).path]
    assert not api, f"Static pages called the API: {api}"
    outside = [url for url in requests if not url.startswith(base)]
    assert not outside, f"Assets outside the static folder: {outside}"
    assert not errors, f"Page errors: {errors}"
    context.close()
    print("OK: both recorded apps, missing search and relative asset requests")


class QuietFiles(SimpleHTTPRequestHandler):
    def log_message(self, *_args):
        pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    try:
        from playwright.sync_api import expect, sync_playwright
    except ImportError:
        parser.exit(1, "This check needs Playwright for Python and its Chromium browser.\n")
    folder = args.directory.resolve()
    # Mount below the root so a root-absolute fetch cannot accidentally pass.
    with tempfile.TemporaryDirectory() as root:
        (Path(root) / "preview").symlink_to(folder, target_is_directory=True)
        handler = partial(QuietFiles, directory=root)
        with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with sync_playwright() as playwright:
                    browser = playwright.chromium.launch()
                    check_pages(browser, f"http://127.0.0.1:{server.server_port}/preview/", folder, expect)
                    browser.close()
            finally:
                server.shutdown()
                thread.join()


if __name__ == "__main__":
    main()
