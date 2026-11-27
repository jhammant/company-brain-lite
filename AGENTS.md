# AGENTS.md

company-brain-lite: a small company brain (demo data) with Orbital in the middle. Taxi model in `taxi/`,
three sources plus a wiki served by `feeds/` (Python, standard library only), an MCP server in `mcp/`
(standard library only), two single-file HTML apps in `apps/`, Docker Compose for the stack.

## Rules

- Python standard library only. No pip installs, no new dependencies. Target Python 3.12 (the containers run
  `python:3.12-slim`); the code must also run on 3.9+.
- HTML apps and pages are single files with inline CSS/JS and no CDN or external fetches.
- Render data with `textContent` / DOM nodes, never `innerHTML` with data.
- All data is made up (Fernwood Analytics, `*.example` addresses). Never add real names, hosts, IPs or paths.
- Plain, short English in docs and UI copy. No em dashes.

## Commands

- Unit tests (no Docker): `python3 -m unittest discover -s tests` (all must pass).
- Full stack: `make demo` (Docker; Orbital needs about 2.5 GB and can take minutes to start).
- Browser checks against a running stack: `scripts/check_apps.py` (needs Playwright; run by a human/CI, not in a sandbox).

## Layout

- `taxi/src/model.taxi`, `sources.taxi`, `wiki.taxi`: the Taxi model and source services.
- `feeds/feeds.py` (CRM, calendar, notes over HTTP on 8790), `feeds/wiki.py` (wiki index), `feeds/data/`.
- `mcp/taxiql_mcp.py`: MCP over Streamable HTTP (`/mcp`) and stdio, plus `POST /taxiql` for the apps' direct mode.
- `queries/*.taxiql`: example queries.
- `tests/`: unittest, AAA style (Arrange, Act, Assert).
