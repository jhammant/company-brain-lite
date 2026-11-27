# company-brain-lite

Get started with your own company brain. This is a lite version of the brain I run my own work on, open sourced to
help you get started building yours.

**The quickest start:** paste this into Claude Code and it does the rest (clone, setup, your own data, connect):

```text
Set up my company brain from github.com/jhammant/company-brain-lite (follow START.md)
```

A small company "brain" (people, companies, meetings, commitments, notes) that you can run on your laptop in
about ten minutes, with [Orbital](https://orbitalhq.com) in the middle. Claude, and every little app you make
in Claude, asks the same Orbital. So they all agree on who a person is, which company they work for, and what
you promised them.

It is a cut-down, open version of the brain I run my own work on. The data here is made up: a company called
Fernwood Analytics, 15 people, 8 companies, 20 meetings, 25 commitments and 12 notes.

## What it does

| | |
| --- | --- |
| ![The Today app: today's meetings, each attendee's company and what you owe them](demo/site/screenshots/today.png) | ![The Who is this? app showing one person, their meetings, promises and notes](demo/site/screenshots/who-is-this.png) |
| **Prep for today.** Who you are meeting, where they work and what you owe each of them, overdue first. | **Who is this?** One person: their company, the last and next meeting, promises both ways and your notes. |
| ![A question, its TaxiQL and every call Orbital made to the sources](demo/site/screenshots/how-orbital-answered.png) | ![Orbital's map of the four sources and the shared types they take](demo/site/screenshots/orbital-mesh.png) |
| **Every answer shows its working.** The query, and each call Orbital made to the calendar, the CRM and the notes. | **Sources that never meet.** Orbital joins them on shared types such as an email address or a company. |

It also tracks promises both ways (what is overdue, linked to the meeting it came from), lists every account with
its stage, owner and people, and keeps a wiki written from your records that cites its sources. Ask it in plain
English from Claude Code, Claude Desktop or claude.ai: Claude writes the query and Orbital does the joins.

## Why one Orbital behind many small apps

Claude makes it easy to build a small app in a few minutes: a "today" page, a "who is this?" lookup, a renewal
tracker. The catch is the data. If each app wires up its own sources, each one decides for itself what a
customer is, how a calendar invite maps to a person, and which notes belong to whom. After five apps you have
five answers.

With Orbital in the middle:

- The sources are described once, in [Taxi](https://orbitalhq.com), with shared types. An `EmailAddress` in
  the calendar is the same `EmailAddress` as in the CRM and in the notes.
- Orbital works out the joins from those types. No app writes join code.
- Every app asks the same question the same way, so the answers agree. Fix a mapping once and every app gets it.
- Add a source and every app can use it. No app changes.

## What is in it

| Folder | What |
| --- | --- |
| `taxi/` | The Taxi model: shared types and records (`model.taxi`), and three separate sources (`sources.taxi`): a CRM, a calendar and notes. |
| `feeds/` | A small Python service (standard library only) that serves the three sources from JSON files in `feeds/data/`. |
| `mcp/` | A small MCP server (standard library only) that lets Claude read the model and run TaxiQL on Orbital. |
| `apps/` | Two single-file HTML apps for Claude: **Today** and **Who is this?** |
| `scripts/smoke.py` | Asks one joined question through MCP and prints the answer. |
| `scripts/import_*.py` | Turn your own exports (CRM CSV, calendar .ics, Markdown notes) into the brain's data in `data/mine/`. |
| `.claude/` | The `setup-company-brain` skill: Claude interviews you and sets up your own brain. |
| `CONNECT-CLAUDE.md` | Connecting Claude Code, Claude Desktop, claude.ai and Claude apps. |
| `queries/` | Example TaxiQL queries. |
| `docker-compose.yml` | Orbital, its Postgres, the feeds and the MCP server. |

Each source knows only its own part. The calendar has meetings and attendees' email addresses. The CRM has
people and companies. The notes have commitments and notes, keyed by email address. Asking "what do I owe the
people I'm meeting this week, and where do they work?" needs all three, and Orbital does the joining.

## Quickstart

You need Docker (with compose), Python 3 and about 2.5 GB of free memory. The first start downloads about
1 GB.

```bash
cd company-brain-lite
make demo            # docker compose up -d, then scripts/smoke.py
```

`make demo` starts the stack, waits for Orbital, and asks the joined question through the MCP server. The
answer looks like this (dates move with today's date):

```text
Q: What do I owe the people I'm meeting in the next seven days, and at which companies do they work?

Priya Natarajan (Halden Freight)
  meeting: 2026-11-25 11:00 Halden Freight: expansion to the Antwerp hub
  - Send the Antwerp hub sizing estimate, due 2026-11-24  OVERDUE
  - Book a site visit to Rotterdam, due 2026-12-03
Elena Marsh (Northgate Mutual)
  ...
OK: one answer joined the calendar, the CRM and the notes.
```

Then:

- Orbital's UI is at <http://localhost:9022>. Paste a query from `queries/examples.taxiql` into it.
- `make logs` shows each call Orbital makes to the three sources while it answers.
- `make apps` prints local links to the two apps, running against the demo.
- `docker compose down` stops it all.

Port 9022 or 9024 already in use? `make demo ORBITAL_PORT=9122 MCP_PORT=9124`.

## Click-through demo

Run `make demo-site` and open the local URL it prints. Choose one of eight questions to see its TaxiQL,
the joined answer and the calls Orbital made to each source. You can edit the query or try the Today and
Who is this? apps in the same browser. All the data is made up. Visitors only need a browser.

With the demo running, use `scripts/export_static.py --out DIR` to export a dated, static copy of the answers,
source calls and apps. Both the export and `scripts/check_static.py DIR` need Playwright and Chromium.

The demo runs one query at a time and shows up to 500 feed calls from that time window. Use a single demo
server with its own stack so queries from other MCP clients do not appear in a visitor's trace.

`scripts/check_demo.py` checks the page, questions, traces and apps against the running stack with Playwright.
It uses `http://localhost:9030` by default. Set `DEMO_URL` to change it. Stop the stack with `make demo-site-down`.

Only the demo service should be exposed publicly. Set `TRUST_PROXY` to the number of trusted proxies that append
addresses to `X-Forwarded-For`. The default is zero. With one trusted proxy, the demo also uses its forwarded
scheme and host to check the browser origin. Analytics is off by default. To enable it, set `ANALYTICS_SCRIPT` to
the script URL and `ANALYTICS_HOSTS` to the script and collection origins, separated by spaces or commas.

## Set it up with your own data, with Claude

Open this folder in Claude Code and say **"set up my company brain"**:

```bash
cd company-brain-lite
claude
```

Claude asks who the brain is for, which sources you want (calendar, contacts and companies, notes, a wiki),
where they live and where it should run. It tells you how to export each one, turns the exports into your
brain's data in `data/mine/` (git-ignored, never leaves your machine), starts Orbital on it, shows you the
answer for your week and connects itself. The importers it runs are in `scripts/` if you would rather do it by
hand: `import_crm_csv.py` (HubSpot, Salesforce, Pipedrive, Attio or a spreadsheet), `import_ics.py` (any
calendar's .ics export) and `import_notes.py` (a folder of Markdown notes, such as Obsidian).

## Connect Claude

The repo ships a `.mcp.json`, so starting `claude` in this folder offers to connect the brain: approve it once.
To use it from any project:

```bash
claude mcp add --transport http --scope user company-brain http://localhost:9024/mcp
```

Then ask: "Using company-brain, what do I owe the people I'm meeting this week?" Claude reads the model, writes
the TaxiQL and runs it. [CONNECT-CLAUDE.md](CONNECT-CLAUDE.md) covers Claude Code, Claude Desktop, claude.ai
and the mobile apps (through a tunnel, with the warnings that go with it), Claude apps, and what to do when it
does not connect.

## A fourth source: the wiki

There is also a wiki: 21 pages about the people and companies, of the kind an LLM writes from your records,
each citing what it read. A small service indexes the folder and Orbital joins the pages to the other three
sources on `EmailAddress` and `CompanyId`, so a wiki search hit can be followed straight to the person's
meetings and promises. `python3 scripts/check_wiki.py` asks four joined questions and checks the answers.
[WIKI.md](WIKI.md) has the page format and how to point it at your own pages.

## What has been tested, and what has not

Tested on 25 Nov 2026 on a Mac (Apple silicon, Docker through OrbStack):
- `make test`: the unit tests for the feeds, the wiki and the MCP server, and its HTTP and stdio transports.
- `make demo`: Orbital started with the package loaded, and `scripts/smoke.py` asked its joined question through
  the MCP server. One answer came back from the calendar, the CRM and the notes: 14 attendee rows, 13 people,
  something owed to 11 of them.
- `scripts/check_wiki.py`: four joined questions over the wiki, the CRM, the calendar and the notes.
- `scripts/check_apps.py` in Chromium: both apps against the running demo, in direct mode, through a stand-in
  for a published Claude app's connector calls (each call sent to the real MCP server), and through a stand-in
  for a chat artifact's `window.claude.complete`.

On a busy machine Orbital can take several minutes to start; `smoke.py` waits for it.

Not tested: Claude Desktop, apps installed with "Install as app", and the remote connector through a tunnel.
The steps for them in GUIDE.md follow the published instructions but have not been run end to end.

## A note on Orbital's own MCP server

Orbital has its own MCP endpoint (`/api/default/default/mcp`) with one tool, `execute_request`, that takes a
plain-English question. It turns the question into TaxiQL with Orbital's copilot, which is a separate service
that this demo does not include. Without it that tool cannot answer, so this repo ships `mcp/taxiql_mcp.py`
instead: Claude writes the TaxiQL itself. If you run Orbital with its copilot, you can point Claude at
Orbital's endpoint as well (GUIDE.md).

## Licence

MIT. Copyright (c) 2026 Jon Hammant. Orbital itself is a separate product with its own licence; see
<https://orbitalhq.com>.
