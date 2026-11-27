#!/usr/bin/env python3
"""Open both apps in a headless browser against the running demo and check they draw the joined answer.

    python3 scripts/check_apps.py

Optional, for development. Needs Playwright for Python (`pip install playwright && playwright install
chromium`); the demo itself does not. Uses each app's direct mode (?direct=http://localhost:9024), and also
checks the in-Claude path with a stand-in for window.claude.complete that runs the query the same way and
answers like Claude would (JSON wrapped in a sentence), so the reply parsing is exercised too.
"""
import json
import os
import sys
import urllib.request
from pathlib import Path

APPS = Path(__file__).resolve().parent.parent / "apps"
MCP = f"http://localhost:{os.environ.get('MCP_PORT', '9024')}"


def run_taxiql(query):
    req = urllib.request.Request(f"{MCP}/taxiql", data=query.encode(), method="POST")
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read())


def mcp_call(tool, args):
    """One tools/call on the MCP server, as Claude makes it; returns the tool's result (content, isError)."""
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                       "params": {"name": tool, "arguments": args}}).encode()
    req = urllib.request.Request(f"{MCP}{os.environ.get('MCP_BASE', '')}/mcp", data=body, method="POST",
                                 headers={"Content-Type": "application/json", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=180) as r:
        return json.loads(r.read())["result"]


def check(page, url, expect, wait_for):
    page.goto(url)
    page.wait_for_selector(wait_for, timeout=120_000)
    text = page.inner_text("main")
    # inner_text follows CSS text-transform (headings show as "LAST MEETING"), so compare without case
    missing = [e for e in expect if e.lower() not in text.lower()]
    return missing, text


def main():
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        raise SystemExit("This check needs Playwright for Python and its Chromium browser.") from None

    failures = []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()

        # 1. direct mode
        missing, _ = check(page, (APPS / "today.html").as_uri() + f"?direct={MCP}",
                           ["Halden Freight: expansion to the Antwerp hub", "Priya Natarajan",
                            "Send the Antwerp hub sizing estimate", "overdue", "Northgate Mutual"], ".meeting")
        print(f"today (direct): {'ok' if not missing else 'MISSING ' + str(missing)}")
        failures += missing
        page.screenshot(path="/tmp/company-brain-today.png", full_page=True)

        missing, _ = check(page, (APPS / "who-is-this.html").as_uri() + f"?direct={MCP}&q=priya",
                           ["Priya Natarajan", "Head of Operations, Halden Freight", "customer",
                            "Last meeting", "Halden Freight quarterly review",
                            "Send the Antwerp hub sizing estimate", "Confirm the Antwerp go-live date",
                            "Quarterly review"], ".card")
        print(f"who-is-this (direct): {'ok' if not missing else 'MISSING ' + str(missing)}")
        failures += missing
        page.screenshot(path="/tmp/company-brain-who.png", full_page=True)

        # 2. the in-Claude path, with a stand-in for window.claude.complete
        page.expose_function("standInClaude", lambda prompt: "Here is the result:\n```json\n" + json.dumps(
            run_taxiql(prompt.split("unchanged:\n\n", 1)[1].split("\n\nReply with only", 1)[0])) + "\n```")
        page.add_init_script("window.claude = { complete: (p) => window.standInClaude(p) };")
        missing, _ = check(page, (APPS / "who-is-this.html").as_uri() + "?q=daniel.cho@",
                           ["Daniel Cho", "Procurement Manager, Northgate Mutual",
                            "Return the completed security questionnaire"], ".card")
        print(f"who-is-this (stand-in Claude): {'ok' if not missing else 'MISSING ' + str(missing)}")
        failures += missing
        missing, _ = check(page, (APPS / "today.html").as_uri(), ["Priya Natarajan", "Elena Marsh"], ".meeting")
        print(f"today (stand-in Claude): {'ok' if not missing else 'MISSING ' + str(missing)}")
        failures += missing

        # 3. a published Claude app: claude.use("mcp").callTool(...), with a stand-in runtime that sends each
        #    call to the real MCP server over JSON-RPC and derives `payload` as the runtime does (the first text
        #    block, parsed as JSON). "company-brain" is not connected, so the app must fall through to
        #    "host:company-brain", the name a connector running on this Mac has in the Claude desktop app.
        app_page = browser.new_page()
        calls = []

        def stand_in_mcp(server, tool, args):
            calls.append(server)
            if server != "host:company-brain":
                return {"error": {"code": "server_not_connected", "message": f"{server} is not connected"}}
            return mcp_call(tool, args)

        app_page.expose_function("standInMcp", stand_in_mcp)
        app_page.add_init_script("""
          window.claude = { use: async (name) => name !== "mcp" ? null : Object.freeze({
            callTool: async (server, tool, input) => {
              const r = await window.standInMcp(server, tool, input);
              if (r.error) throw r.error;
              if (r.isError) throw { code: "tool_error", message: r.content[0].text, result: r };
              const text = r.content[0].text;
              let payload; try { payload = JSON.parse(text); } catch (_) { payload = text; }
              return { content: r.content, payload };
            } }) };""")
        missing, _ = check(app_page, (APPS / "today.html").as_uri(), ["Priya Natarajan", "Elena Marsh"], ".meeting")
        missing += [] if calls[:2] == ["company-brain", "host:company-brain"] else [f"connector order {calls[:2]}"]
        print(f"today (published app, host connector): {'ok' if not missing else 'MISSING ' + str(missing)}")
        failures += missing
        missing, _ = check(app_page, (APPS / "who-is-this.html").as_uri() + "?q=priya",
                           ["Priya Natarajan", "Head of Operations, Halden Freight"], ".card")
        print(f"who-is-this (published app, host connector): {'ok' if not missing else 'MISSING ' + str(missing)}")
        failures += missing
        browser.close()
    print("screenshots: /tmp/company-brain-today.png, /tmp/company-brain-who.png")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
