#!/usr/bin/env python3
"""Check the running click-through demo with Playwright. Set DEMO_URL to change the origin."""
import json
import os
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

BASE = os.environ.get("DEMO_URL", "http://localhost:9030").rstrip("/")


def is_answer(response):
    return urlsplit(response.url).path == "/api/ask" and response.request.method == "POST"


def main():
    try:
        from playwright.sync_api import expect, sync_playwright
    except ImportError:
        raise SystemExit("This check needs Playwright for Python and its Chromium browser.") from None

    screenshots = Path(tempfile.mkdtemp(prefix="company-brain-demo-"))
    print(f"Screenshots: {screenshots}", flush=True)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 1360, "height": 960})
        page.set_default_timeout(65_000)
        page.goto(BASE + "/")
        expect(page.get_by_role("heading", name="Ask the brain")).to_be_visible()
        expect(page.locator("#status")).to_have_text("Orbital: answering", timeout=300_000)
        questions = page.locator(".question")
        expect(questions).to_have_count(8)
        for index, button in enumerate(questions.all()):
            with page.expect_response(is_answer) as reply:
                button.click()
            response = reply.value
            assert response.status == 200, f"Question {index + 1}: HTTP {response.status} {response.text()[:200]}"
            data = response.json()
            assert data["result"] and data["calls"], f"Question {index + 1}: missing answer or trace"
            expect(page.locator("#message")).to_have_text("Answer received.", timeout=10_000)
            expect(page.locator("#answer")).to_be_visible()
            expect(page.locator("#answer")).not_to_be_empty()
            expect(page.locator("#calls li")).to_have_count(len(data["calls"]))
            expect(page.locator("#summary")).to_contain_text(f'in {data["ms"]} ms')
            if index == 0:
                sources = page.locator(".source-group").evaluate_all("(nodes) => nodes.map(n => n.dataset.source)")
                assert {"calendar", "crm", "notes"}.issubset(sources), f"First question called {sources}"
                page.screenshot(path=screenshots / "joined-answer.png", full_page=True)
            page.locator("#raw-toggle").click()
            assert json.loads(page.locator("#raw").inner_text()) == data["result"]
            page.locator("#raw-toggle").click()
            print(f'OK: {page.locator("#title").inner_text()} ({len(data["calls"])} calls)')

        query = page.locator("#query")
        original = query.input_value()
        page.get_by_role("button", name="Edit", exact=True).click()
        assert "brain.WikiPageText" in original
        query.fill(original.replace("brain.WikiPageText", "brain.WikiPageTexTypo"))
        with page.expect_response(is_answer) as reply:
            page.get_by_role("button", name="Run", exact=True).click()
        assert reply.value.status == 400, f"Edited query: HTTP {reply.value.status}"
        error = reply.value.json()["error"]
        assert "orbital" in error.lower(), error
        expect(page.locator("#message")).to_have_text(error)
        page.get_by_role("button", name="Reset", exact=True).click()
        expect(query).to_have_value(original)
        print("OK: edited query shows Orbital's error and resets")

        for app, shot, selector, text in (("today", "today.png", ".meeting", "Halden Freight"),
                                          ("who-is-this", "who.png", ".card", "Priya Natarajan")):
            page.goto(BASE + "/")
            page.locator(f'a[href^="apps/{app}.html?direct=/api"]').click()
            expect(page.locator(selector).first).to_be_visible(timeout=65_000)
            expect(page.locator("main")).to_contain_text(text)
            page.screenshot(path=screenshots / shot, full_page=True)
            print(f"OK: {app}")
        browser.close()


if __name__ == "__main__":
    main()
