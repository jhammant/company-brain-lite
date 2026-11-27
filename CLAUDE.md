# company-brain-lite

A small company brain with Orbital in the middle: a Taxi model, separate sources (calendar, CRM, notes, wiki),
an MCP server for Claude and two small apps. The data in `feeds/data/` is made up.

## When someone opens this repo

- If they want to set up their own brain, get started, use their own data, connect their calendar, CRM or notes,
  or their first message is vague: use the **setup-company-brain** skill
  (`.claude/skills/setup-company-brain/SKILL.md`). It interviews them, then does the work.
- If they only want to see it work: `make demo`, then show the answer and `make apps`.

## Rules

- Real data lives only in `data/mine/` and exports in `exports/`. Both are git-ignored. Never commit, paste or
  send them anywhere.
- Orbital runs with sign-in off here. Never publish port 9022 beyond this machine.
- Code rules, commands and layout: [AGENTS.md](AGENTS.md).
