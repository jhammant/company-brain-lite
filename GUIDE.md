# Getting started with company-brain-lite

This guide takes you from nothing to two small apps in Claude that read the same company brain through
[Orbital](https://orbitalhq.com). Allow about ten minutes, plus the first download.

1. [Run the brain](#1-run-the-brain)
2. [Connect Claude](#2-connect-claude)
3. [Try the apps, then install them](#3-try-the-apps-then-install-them)
4. [Add your own source](#4-add-your-own-source)
5. [How the joins work](#5-how-the-joins-work)
6. [Troubleshooting](#6-troubleshooting)

## 1. Run the brain

You need Docker with compose, Python 3, and about 2.5 GB of free memory (Orbital takes about 1.5 GB, its
Postgres about 0.5 GB).

```bash
cd company-brain-lite
docker compose up -d
python3 scripts/smoke.py
```

(`make demo` does both.) Four containers start:

| Service | What it does | Reachable at |
| --- | --- | --- |
| `orbital` | Orbital, with this repo's Taxi package loaded from `taxi/` | <http://localhost:9022> |
| `db` | Postgres for Orbital's own settings | inside the compose network only |
| `feeds` | The three demo sources (CRM, calendar, notes) | inside the compose network only |
| `mcp` | The MCP server Claude talks to | <http://localhost:9024/mcp> |

All of them listen on 127.0.0.1 only. Orbital runs with sign-in turned off, which is fine on your own machine
and not fine anywhere else.

The smoke script waits for Orbital to load the model (a minute or two on the first start), then asks: "What do I
owe the people I'm meeting in the next seven days, and at which companies do they work?" It prints one block
per person, with their company and what you owe them. If it ends with `OK`, everything works.

Look around:

- Open <http://localhost:9022>, go to the query editor and paste a query from `queries/examples.taxiql`.
- Run `docker compose logs -f feeds` in another terminal, run a query, and watch Orbital call the calendar,
  then the CRM, then the notes.

## Bring your own data

Open this repo in Claude Code and say "set up my company brain". The setup skill
runs these local importers for you. To run them yourself, put your files in
`exports/`. Review the suggested CSV columns in `exports/map.json` before importing.

```bash
python3 scripts/import_crm_csv.py --suggest exports/people.csv exports/companies.csv > exports/map.json
python3 scripts/import_crm_csv.py --map exports/map.json --people exports/people.csv --companies exports/companies.csv --out data/mine
python3 scripts/import_ics.py exports/calendar.ics --me me@fernwood.example --out data/mine
python3 scripts/import_notes.py exports/notes --me me@fernwood.example --out data/mine
```

The calendar covers 30 days either side of today. Use `--from` and `--to` to
change the window. If you change the stack's `DEMO_TZ`, export that same value
in your shell before importing. The default is `Europe/London`.

Run `make check-data DIR=data/mine`, then `make mine`. Git ignores both folders.
If you started the browser demo, stop it with `make demo-site-down` first.
Use `make down` to stop the local stack.

## 2. Connect Claude

[CONNECT-CLAUDE.md](CONNECT-CLAUDE.md) has the full steps for Claude Code, Claude Desktop, claude.ai and the
Claude apps, how to check it worked, and what to do when it does not. The short version for Claude Code: start
`claude` in this folder and approve the project's `company-brain` server when asked (the repo ships a
`.mcp.json`), or add it everywhere with

```bash
claude mcp add --transport http --scope user company-brain http://localhost:9024/mcp
```

## 3. Try the apps, then install them

The two apps in `apps/` are single HTML files. Each one holds no data. It sends one TaxiQL query and draws the
answer. The header of each says it reads through the Orbital connector.

- **Today** (`apps/today.html`): today's meetings, and for each person in them, what you owe them and what
  they owe you.
- **Who is this?** (`apps/who-is-this.html`): type a name or an email address; get the person, their company,
  your last and next meeting, open commitments both ways, and recent notes.

### Try them in a browser first

```bash
make apps
```

prints two `file://` links with `?direct=http://localhost:9024`. In direct mode the page posts its query
straight to the MCP server's `/taxiql` route. It is the quickest way to see the apps working against the demo.

### Make them Claude apps

Ask Claude to publish each file as an app that may use the company-brain connector. In Claude Code, for example:

> Publish apps/today.html as an artifact that can call the company-brain connector's `company_brain_query` tool.

The published app declares which connector and which tool it calls, and Claude asks you to allow it the first
time it does. Inside the app the page calls the tool itself (`claude.use("mcp")`, then `callTool`), so no
model sits between the page and Orbital: the TaxiQL in the file is the query that runs.

Which name the app reaches the connector by depends on where you connected it (section 2):

| Connected | The app calls it as | Works |
|---|---|---|
| On claude.ai, through a tunnel | `company-brain` | in a browser and in the desktop app, for anyone you share the app with who has added the same connector |
| In Claude Desktop, on this Mac | `host:company-brain` | only in the Claude desktop app with that server running, and for now only for the app's owner |

Both apps try `company-brain` first, then `host:company-brain`, and say which fix applies if neither answers
(add the connector, reconnect it, allow it, or start the demo). Declare the one you use when you publish.

You can also describe your own app instead: "Make me an app that shows everything overdue, both ways, grouped
by company, from the company-brain connector." Claude reads the model with `company_brain_model` and writes the
query.

If you paste a file into a chat as a plain artifact instead of publishing it, it has no connector access of its
own. It then asks Claude to run its query (`window.claude.complete`), which is slower and relies on Claude
returning the rows unchanged.

### Install as an app

In the Claude desktop app for Mac or Windows (beta), open the published app and choose Share → Install as app.
It gets its own window, notifications and menu-bar item, and it updates when you publish a new version.

Install both. Look up Priya in **Who is this?**, then open **Today**: she is in today's Antwerp meeting, with
the same company and the same overdue estimate. Neither app knows about the other. They agree because they ask
the same Orbital.

Tested: `scripts/check_apps.py` runs both apps against the demo in Chromium, in direct mode, through a stand-in
for the published-app runtime that sends each tool call to the real MCP server (falling through from
`company-brain` to `host:company-brain`), and through a stand-in for `window.claude.complete`. Not tested: a
real published or installed app, and the claude.ai connector.

## 4. Add your own source

Say you want a support-ticket system in the brain, so "Who is this?" can show open tickets.

**1. Serve the data.** Anything that answers HTTP with JSON works: the real system's API, or a thin adapter in
front of it. For the demo, add a route to `feeds/feeds.py` and a file in `feeds/data/`. What matters is that
each row carries a join key Orbital already knows, at the top level of the row, here the customer's email
address:

```json
[{"ticket_id": "t-1", "email": "priya@haldenfreight.example", "subject": "Dashboard slow", "status": "open"}]
```

**2. Describe it in Taxi.** New types for the new fields, the shared `EmailAddress` for the join key, and a
service. Put it in a new file, `taxi/src/support.taxi`:

```taxi
import taxi.http.HttpService
import taxi.http.HttpOperation

namespace brain {
   type TicketId      inherits String
   type TicketSubject inherits String
   type TicketStatus  inherits String

   closed model OpenTicket {
      id      : TicketId      by jsonPath("$.ticket_id")
      subject : TicketSubject by jsonPath("$.subject")
      status  : TicketStatus  by jsonPath("$.status")
   }

   @HttpService(baseUrl = "http://feeds:8790/support")
   service SupportApi {
      @HttpOperation(method = "GET", url = "/tickets/open?email={email}")
      operation openTicketsFor( @PathVariable("email") email : EmailAddress ) : OpenTicket[]
   }
}
```

Orbital watches `taxi/` and reloads in a few seconds. No restart.

**3. Ask for it.** Add one line to any query that has a person in it:

```taxiql
given { brain.NameQuery = 'priya' }
find { brain.Person[] } as {
   name    : brain.PersonName
   company : brain.CompanyName
   tickets : brain.OpenTicket[]
}[]
```

No app had to learn where tickets live. Add `tickets : brain.OpenTicket[]` to the query in
`apps/who-is-this.html` and draw it, and the installed app shows tickets too.

Two rules keep the answers right:

- **The join key sits at the top of the row.** A meeting with `attendees: [ ...emails ]` does not join; one
  row per attendee does. Arrays of plain values do not bind.
- **A list with no key must need a filter.** If an operation with no inputs returned `OpenTicket[]`, Orbital
  could use it to answer "this person's tickets" and attach every ticket to every person. Key list operations
  on a join type (`email : EmailAddress`), or on a filter type that you give in `given` (like `NameQuery`), never
  on nothing.

To point the demo at a real system, change the `baseUrl` of that source's service in `taxi/src/sources.taxi`,
or put an adapter in front of the real API that returns the same JSON shape. The queries and the apps do not
change.

## 5. How the joins work

Take the smoke question. The calendar answers `MeetingAttendee` rows: a meeting title, a start time and an
`EmailAddress`. The query also asks for `PersonName`, `CompanyName` and `MyPromise[]`, which the calendar does
not have. Orbital looks for operations that can produce them from what it has:

```text
EmailAddress  --CrmApi.personByEmail-->   Person (PersonName, CompanyId)
CompanyId     --CrmApi.companyById-->     Company (CompanyName)
EmailAddress  --NotesApi.whatIOwe-->      MyPromise[]
```

Nobody wrote that plan. It comes from the types, so every app that asks for a person's company gets it the
same way.

## 6. Troubleshooting

| You see | Do |
| --- | --- |
| The smoke script waits, then fails with "No data sources were found" or a compile error | Orbital has not finished loading the model, or a `.taxi` file has an error. `docker compose logs orbital` shows the compiler's message with the file and line. |
| `port is already allocated` | Another service has 9022 or 9024. `make demo ORBITAL_PORT=9122 MCP_PORT=9124` (and use those ports in the links). |
| Orbital answers 401 | Sign-in is on. The compose file turns it off with `--orbital.security.open-idp.enabled=false`; check it is still there. |
| Orbital restarts or is killed | Not enough memory. Give Docker at least 3 GB. |
| An app says "Not connected" | Publish it as a Claude app that may use company-brain (section 3). In a plain browser, add `?direct=http://localhost:9024`. |
| An app says the connector isn't connected | Add it on claude.ai, or run it in Claude Desktop and open the app in the desktop app (`host:company-brain`). |
| Dates look a day off | The demo's "today" is in `DEMO_TZ` (default Europe/London). Set it in `.env`. |
