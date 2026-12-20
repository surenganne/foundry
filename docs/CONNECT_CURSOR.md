# Connect Cursor (and other IDE agents) to Foundry

Cursor talks to Foundry through the same MCP endpoint as every other agent: `POST <FOUNDRY_URL>/api/mcp`, authenticated
with an agent API key (`fnd_...`). The `foundry` CLI sets it up for you. For a full first-run walkthrough, see
[GETTING_STARTED_E2E.md](GETTING_STARTED_E2E.md).

## Step 1: Create an agent API key

In the Foundry UI: **Settings → Agents → Create API Key**. Copy the key now; it is shown once. Treat it like a password.

## Step 2: Install the Foundry integration

From a checkout of this repository (do not `npm install -g foundry`: that npm package is an unrelated program):

```bash
export FOUNDRY_URL="http://localhost:8637"
export FOUNDRY_API_KEY="YOUR_API_KEY"
node cli/foundry.mjs agents add --agents cursor
```

It does two things, and is safe to re-run:

1. Installs the Foundry plugin (skills) into `~/.cursor/plugins/local/foundry`.
2. Adds a `foundry` entry to `~/.cursor/mcp.json` (file mode `0600`). If `CURSOR_CONFIG_DIR` is set, that directory is used
   instead of `~/.cursor`.

If an entry already exists the command reports "already configured" and changes nothing. To rewrite it, for example after rotating the key, re-run the
command and accept the update prompt (or add `--yes`).

> **Security note:** `~/.cursor/mcp.json` holds the API key in plain text (readable only by your user). Do not commit it,
> do not share it, and revoke the key under Settings → Agents if the machine is lost.

## Step 3: Reload and check

1. Quit Cursor completely and reopen it.
2. Open **Settings → MCP** and confirm `foundry` is listed and enabled.
3. In the chat panel, send `check in to foundry`. Cursor should call the Foundry tools and report its agent identity.

## Manual setup (if the CLI is not an option)

Add this to `~/.cursor/mcp.json` (create the file if needed), then restart Cursor:

```json
{
  "mcpServers": {
    "foundry": {
      "url": "http://localhost:8637/api/mcp",
      "headers": { "Authorization": "Bearer YOUR_API_KEY" }
    }
  }
}
```

## Other IDE agents

Same command, different `--agents` value:

| Tool | Command | Where it lands |
|---|---|---|
| Antigravity | `node cli/foundry.mjs agents add --agents antigravity` | registered with `agy plugin install` |
| Devin | `node cli/foundry.mjs agents add --agents devin` | registered with `devin plugins install --local`; MCP config in `~/.devin/foundry-mcp.json` |
| Qoder | `node cli/foundry.mjs agents add --agents qoder` | bundle written to `~/.foundry/plugins/foundry`; import it from **Plugins** in the IDE |
| Continue, Zed, others | add `mcpServers` by hand as above | see [CONNECT_OTHER_AGENTS.md](CONNECT_OTHER_AGENTS.md) |

## Troubleshooting

| Symptom | Fix |
|---|---|
| `missing FOUNDRY_URL or FOUNDRY_API_KEY` | Export both variables in the same terminal, or pass `--url` and `--api-key`. |
| `401 Unauthorized` in Cursor | Key is wrong or revoked. Create a new one and re-run Step 2 and accept the update prompt (or add `--yes`). |
| `foundry` not listed in MCP settings | Fully quit and reopen Cursor; check `~/.cursor/mcp.json` is valid JSON. |
| Connection refused | The stack is not running. Run `scripts/stack.sh up` and check `scripts/stack.sh status`. |

## Next

- Run the daemon so Foundry can hand work to your agent: [DAEMON.md](DAEMON.md)
- Tool reference: [MCP_TOOLS.md](MCP_TOOLS.md)
