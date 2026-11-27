# Connect Claude to your company brain

The brain's MCP server gives Claude two read-only tools:

- `company_brain_model` returns the Taxi model (the types and sources) and example queries.
- `company_brain_query` runs one TaxiQL query on Orbital and returns the rows as JSON.

You ask in plain English. Claude reads the model, writes the TaxiQL for your question and runs it, and Orbital
works out which sources to call and how to join them. Nothing can write: the model has no write operations.

Start the brain first (`make demo` for the made-up data, `make mine` for your own). Then pick where you want to
ask:

| Where | How it reaches the brain | What you need |
| --- | --- | --- |
| [Claude Code](#claude-code) | HTTP to `localhost:9024` | the brain running on the same machine |
| [Claude Desktop](#claude-desktop) | starts the MCP server itself, over stdio | Python 3 on the same machine |
| [claude.ai and the Claude mobile apps](#claudeai-and-the-mobile-apps) | a custom connector, called from Anthropic's servers | a public HTTPS address (a tunnel), with the warnings below |
| [Claude apps](#claude-apps) | the app calls `company_brain_query` through one of the above | one of the above |

## Claude Code

### In this folder: nothing to type

This repo ships a `.mcp.json` that points Claude Code at the brain. Start Claude Code here:

```bash
cd company-brain-lite
claude
```

The first time, Claude Code asks you to trust the folder and whether to use the project's `company-brain`
server. Say yes to both. Once the folder is trusted, the repo's `.claude/settings.json` allows the two read-only
tools, so Claude does not ask again on every question.

Check it is connected: type `/mcp` inside Claude Code (company-brain should show as connected), or run
`claude mcp list` in a terminal.

If you moved the MCP server to another port (`make demo MCP_PORT=9124`), start Claude Code with the same
variable: `MCP_PORT=9124 claude`. The `.mcp.json` reads it.

### Everywhere: one command

To ask the brain from any project, not just this folder:

```bash
claude mcp add --transport http --scope user company-brain http://localhost:9024/mcp
```

Leave out `--scope user` to add it to the current project only. Remove it with `claude mcp remove company-brain`.

### Try it

- "Using company-brain, what do I owe the people I'm meeting this week, and where do they work?"
- "Using company-brain, who is Priya Natarajan and what is open between us?"
- "Using company-brain, what is overdue in both directions?"
- "Using company-brain, what does the wiki say about Halden Freight, and who do we know there?"

To set the brain up with your own calendar, contacts and notes, say **"set up my company brain"** in this folder.
Claude asks you a few questions and does the rest (the `setup-company-brain` skill in `.claude/skills/`).

## Claude Desktop

Claude Desktop starts local MCP servers itself, over stdio. The same script runs in stdio mode on your machine
and talks to Orbital on port 9022.

1. Open Settings → Developer → Edit Config. On a Mac the file is
   `~/Library/Application Support/Claude/claude_desktop_config.json`.
2. Add the server, with the real path to this folder:

   ```json
   {
     "mcpServers": {
       "company-brain": {
         "command": "python3",
         "args": ["/path/to/company-brain-lite/mcp/taxiql_mcp.py", "--stdio"],
         "env": { "ORBITAL_URL": "http://localhost:9022" }
       }
     }
   }
   ```

   If the file already has an `mcpServers` block, add `company-brain` inside it rather than a second block.
3. Quit and reopen Claude Desktop. In a new chat, the tools menu lists company-brain.

The stdio mode has been checked from a terminal, not inside Claude Desktop itself.

## claude.ai and the mobile apps

A custom connector on claude.ai is called from Anthropic's servers, so it needs a public HTTPS address. Once it
is added, it also works in the Claude mobile apps on the same account. Custom connectors are available on the
Claude plans that offer them; Settings → Connectors shows whether yours does.

**Read this first.** A tunnel puts your brain on the internet. Anyone who has the URL can query everything the
model exposes. With the demo data that does not matter. With real data it does.

- Never tunnel Orbital itself (port 9022). It has sign-in turned off in this setup and would let anyone run any
  query.
- Tunnel only the MCP server, and give it a path token:

```bash
# 1. a long random token, so the URL cannot be guessed
echo "MCP_PATH_TOKEN=$(openssl rand -hex 24)" >> .env
docker compose up -d mcp            # the endpoint is now /<token>/mcp; plain /mcp answers 404

# 2. a quick tunnel (a temporary *.trycloudflare.com address)
cloudflared tunnel --url http://localhost:9024
```

Your connector URL is `https://<the-tunnel-address>/<token>/mcp`. On claude.ai go to Settings → Connectors → Add
custom connector, call it `company-brain`, and paste that URL. In a chat, turn it on from the tools menu.

Stop the tunnel (Ctrl-C) when you are done. A path token is a shared secret in a URL: it keeps strangers from
finding the endpoint, but it is not access control. Anyone you give the URL to, and any log that records it, can
read the brain. For anything beyond a demo, put the tunnel behind real authentication (for example Cloudflare
Access in front of a named tunnel, or an OAuth-protected MCP gateway), and turn Orbital's sign-in on.

The tunnel and the claude.ai connector follow cloudflared's and Claude's published steps; they have not been run
end to end here.

## Claude apps

The two example apps (`apps/today.html`, `apps/who-is-this.html`) can be published as Claude apps that call the
connector's `company_brain_query` tool themselves, so the TaxiQL in the file is the query that runs. GUIDE.md
section 3 covers publishing them, which name they reach the connector by, and installing them.

## Orbital's own MCP endpoint

Orbital serves its own MCP endpoint at `http://localhost:9022/api/default/default/mcp`, with one tool that takes
a plain-English question and turns it into TaxiQL with Orbital's copilot. The copilot is a separate service this
repo does not include, so here that tool cannot answer, which is why the repo ships its own MCP server instead. If
you run Orbital with its copilot, set `--vyne.toggles.copilotEnabled=true` and `--vyne.copilot.endpoint-url=...` in
the `OPTIONS` of the `orbital` service and add the endpoint the same way as above.

## If something is wrong

| You see | Do |
| --- | --- |
| `/mcp` shows company-brain as failed | Is the brain running? `docker compose ps`, then `curl localhost:9024/health`. |
| Claude says Orbital is not answering | Orbital can take a few minutes to start. `make smoke` waits for it and says when it answers. |
| company-brain is "pending approval" | Start `claude` in this folder and approve it when asked. |
| The answers are the made-up Fernwood data | You started `make demo`. Stop it (`make down`) and run `make mine`. |
| Claude Desktop shows no company-brain tools | Check the path in the config, that `python3` runs from a terminal, and quit Claude Desktop fully before reopening. |
| claude.ai cannot reach the connector | The tunnel must still be running, and the URL must end in `/<token>/mcp`. |
| Claude writes a query and Orbital rejects it | Ask Claude to read the model again (`company_brain_model`) and retry; the error names the type it could not find. |
