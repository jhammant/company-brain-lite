---
name: setup-company-brain
description: Set up the user's own company brain from this repo, by interviewing them and then doing the work. Starts the demo, asks who it is for, which sources (calendar, contacts and companies, notes, wiki), where those live and where it should run, turns their exports into the brain's data on their own machine, starts Orbital on it, checks it answers, and connects Claude. Use for "set up my company brain", "get started", "set this up for me", "use my own data", "connect my calendar / CRM / notes", "onboard me", or any first message in this repo that is vague about what to do.
---

# Set up your own company brain

You are setting up company-brain-lite for someone new. By the end:

- their own calendar, contacts and notes answer "What do I owe the people I'm meeting this week, and where do they
  work?" through Orbital,
- Claude is connected to it where they want to use it,
- they know how to refresh it and what to try next.

Work through the steps in order. Ask with **AskUserQuestion** (at most four questions per call, the recommended
option first and marked "(Recommended)"). Keep each message short: one line on what you are doing, then do it.

## Rules that never bend

- **Their data stays on their machine.** Real data lives only in `data/mine/` and exports only in `exports/`. Both
  are git-ignored. Never commit them, never paste whole records into chat, never send them to any service. If
  the user asks you to commit, run `git status` first and make sure nothing from those folders is staged.
- **Orbital runs with sign-in off in this setup.** Never publish port 9022 beyond this machine. Remote access goes
  through the MCP server with a path token (GUIDE.md, "Remote connector"), and only after you have read the user
  the warning there and they said yes.
- **Ask before you change anything outside this folder**: installing software, Claude Desktop's config, adding a
  connector, opening a tunnel.
- **Never invent data.** If an export lacks a field, leave it empty and say so.
- If they are setting this up at work, say once that company CRM and email data may be covered by their
  company's data policy, and carry on.

## 0. Check the machine (no questions)

Check quietly, then report in one line:
- `docker compose version` works (Docker Desktop, OrbStack or Docker Engine). If not, tell them which to install
  for their OS and stop until they say it is installed.
- `python3 --version` is 3.9 or newer.
- About 2.5 GB of memory is free.
- Ports 9022 and 9024 are free. If something holds one, say what (`lsof -nP -iTCP:<port> -sTCP:LISTEN`) and use
  `ORBITAL_PORT` / `MCP_PORT` to move ours. Never stop someone else's process. When you move them, write
  `ORBITAL_PORT=<port>` and `MCP_PORT=<port>` to `.env` (git-ignored; the Makefile reads it) so every later
  `make` uses them, and use the new MCP port in step 6.

## 1. Start the demo while you talk

Run `make up` in the background (the first start downloads about 1 GB and takes a few minutes). Tell them: "The
demo is starting with made-up data so you can see it work. While it starts, a few questions."

If they only want to see it work, skip to step 5 with the demo data, show the answer and the two apps, and stop.

## 2. Interview, round one

One AskUserQuestion call:

1. **Who is this brain for?** (header "Who") Just me (Recommended) · My team · The whole company.
2. **Which sources first?** (header "Sources", multiSelect) Calendar · Contacts and companies (your CRM) · Notes
   and meeting notes · A wiki Claude writes from the rest. Recommend calendar plus contacts: that alone answers
   "who am I meeting and where do they work".
3. **Where should it run?** (header "Where") This computer (Recommended) · A server we already run · Not sure.
4. **Where will you ask it questions?** (header "Claude", multiSelect) Claude Code · Claude Desktop · claude.ai in
   the browser · The small apps (Today, Who is this?).

Then their work email address. Offer the one from `git config user.email` as an option ("Use <address>"); the
"Other" answer covers a different one. It marks which meetings and promises are theirs.

## 3. Interview, round two: where the data lives

One AskUserQuestion call with a question for each source they picked:

- **Calendar** (header "Calendar"): Google Calendar · Microsoft 365 / Outlook · Apple Calendar · Other.
- **Contacts and companies** (header "CRM"): HubSpot · Salesforce · Pipedrive or Attio · A spreadsheet.
- **Notes** (header "Notes"): A Markdown folder (Obsidian and similar) · Notion · Google Docs · Other.
- **How to connect** (header "Connect"): Exports (Recommended): no keys, nothing leaves this machine, refresh by
  exporting again · Live connections: Orbital calls the service's API with a token.

For **live connections**, explain that this repo sets up exports fully and live APIs as a guided next step (GUIDE.md,
"Add your own source"), do the exports now, and offer the live connection at the end.

Then give the exact export steps for each answer, one short list per source, and where to put the files:
`exports/` in this folder (create it). The usual routes:

- Google Calendar: Settings → Import & export → Export (a .zip of .ics files; unzip into `exports/`).
- Outlook / Microsoft 365: Settings → Calendar → Shared calendars → Publish a calendar → ICS link; download it.
- Apple Calendar: File → Export → Export….
- HubSpot: Contacts → Export (CSV), and Companies → Export (CSV).
- Salesforce: Reports → Contacts & Accounts → Export (CSV, details only).
- Pipedrive / Attio: People and Organisations → Export (CSV).
- Spreadsheet: save as CSV with at least name, email and company columns.
- Notion: Settings → Export content → Markdown & CSV. Google Docs: File → Download → Markdown.

Say "Tell me when the files are in `exports/`" and wait. When they say so, list what arrived and check it
matches what they described.

## 4. Turn the exports into their brain

All output goes to `data/mine/`. Show each step's one-line result.

1. **Contacts and companies.** `python3 scripts/import_crm_csv.py --suggest exports/<files>.csv` proposes a column
   mapping. Show it as a short table (their column → brain field, with any low-confidence guesses marked) and ask
   with AskUserQuestion: "Looks right" · "Change some columns" (then ask which). Save the mapping to
   `data/mine/crm-map.json` and run the import with `--map`.
2. **Calendar.** `python3 scripts/import_ics.py exports/<file>.ics --me <their email> --out data/mine`.
3. **Notes.** `python3 scripts/import_notes.py <their notes folder> --me <their email> --out data/mine`. It reads
   task lines (`- [ ] …`) with a person's email as promises.
4. **Promises in plain notes.** Offer (AskUserQuestion): "I can read your recent notes and draft the promises in
   them, both ways, for you to check" · "Skip for now". If yes, read the notes locally, list each promise you found
   with the note it came from, ask which to keep, and add the kept ones to `data/mine/notes.json` with the note as
   the source. Never add one they did not confirm.
5. **Wiki (if picked).** Write pages following WIKI.md from their records, each citing the records it used, into
   `data/mine/wiki/`. Keep it to the people and companies they meet most.
6. **Check.** `make check-data DIR=data/mine`. Walk them through any warnings in plain words. The common one:
   people in meetings who are not in the CRM. Offer to add them with just a name and email from the calendar.

## 5. Run it on their data and show the answer

`make down` (stop the demo), then `make mine`. When it answers, show their week in a few lines: who they are
meeting, where those people work, what they owe each, overdue first. Ask: "Does this look right?" If not, find
where it went wrong (a column mapping, a missing email, the wrong "me" address), fix it and run again.

## 6. Connect Claude where they want it

For each place they picked in round one:

- **Claude Code**: in this folder, start `claude` and approve `company-brain` (the repo's `.mcp.json`); if you
  moved the MCP port, start it as `MCP_PORT=<port> claude`. For all their projects instead, with their OK:
  `claude mcp add --transport http --scope user company-brain http://localhost:<MCP port>/mcp`. Suggest a first question: "Using
  company-brain, who am I meeting tomorrow and what do I owe them?"
- **Claude Desktop**: show the config from GUIDE.md ("Claude Desktop") with this folder's real path, and edit the
  file only after they say yes. Tell them to restart Claude Desktop.
- **claude.ai**: read them the "Read this first" warning in GUIDE.md ("Remote connector") before anything else.
  Only with their yes: a long random path token, a tunnel to port 9024 only, then the connector URL.
- **The apps**: `make apps` prints the local links; GUIDE.md section 3 shows how to make them Claude apps.

## 7. Where it runs

- **This computer**: done. `make mine` starts it again, `docker compose down` stops it.
- **A server**: same commands on the server. Orbital stays private: reach the MCP server over a private network
  (Tailscale or a VPN) or a tunnel with a path token. For a team, recommend running Orbital with sign-in on
  (Orbital's docs) before more people use it.
- **Not sure**: recommend this computer for now; moving later is the same steps on another machine.

## 8. Leave them a note and finish

Write `data/mine/SETUP.md` (git-ignored): their answers, which files were imported, the exact commands to
refresh each source (export again, rerun the import line, `make mine`), and how to add a source. Then finish with:

- what is in their brain now (counts of people, companies, meetings, promises, notes),
- one question to ask Claude now,
- next steps to pick from: a live connection for a source, another source, the wiki, a small app of their own.
