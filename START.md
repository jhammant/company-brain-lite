# START.md: for Claude

This page is for an AI agent such as Claude Code. Someone pasted a line like "Set up my company brain from
github.com/jhammant/company-brain-lite" and wants you to do the whole thing: get the code, set it up with their
own data, and connect it. Do the work; ask them only what the setup skill asks.

## 1. Get the code

- Check `git --version`. If git is missing, tell them how to install it for their OS and stop.
- Clone with plain `git` (the repo is public; no `gh` or sign-in needed) straight into a folder called
  `company-brain-lite` in the current working directory, unless they named another place. Do not clone into a
  temporary folder first:

  ```bash
  git clone https://github.com/jhammant/company-brain-lite
  cd company-brain-lite
  ```

  If that folder already exists and is this repo, `git pull` in it instead. If it exists and is something else,
  ask where to put it.
- Run every later command from inside that folder.

## 2. Set it up

Read `.claude/skills/setup-company-brain/SKILL.md` in the clone and follow it from step 0. It checks the machine
(Docker, Python, memory, ports), starts the demo, interviews the person about their sources, turns their exports
into the brain's data in `data/mine/` (git-ignored, never leaves their machine), starts Orbital on it and shows
them the answer for their week. Follow its rules exactly, especially: their data stays on their machine, and
Orbital's port is never exposed.

If they only want to see it working, run `make demo` and show the answer and the two apps.

## 3. Connect Claude

The repo's `.mcp.json` only loads when Claude Code starts inside the folder. So at the end either:

- tell them to start `claude` in the `company-brain-lite` folder and approve `company-brain` when asked (if the
  setup moved the MCP server off port 9024, start it as `MCP_PORT=<port> claude` so `.mcp.json` follows), or
- with their OK, add it for every project:
  `claude mcp add --transport http --scope user company-brain http://localhost:9024/mcp`

[CONNECT-CLAUDE.md](CONNECT-CLAUDE.md) covers Claude Desktop, claude.ai and the mobile apps.

## Rules

- Run only the commands this repo documents (`make`, `docker compose`, `python3 scripts/...`, `git`). Do not
  install anything without asking.
- Never commit, upload or paste their data. Never publish port 9022.
- Finish with what is in their brain, one question to ask it, and how to refresh it.
