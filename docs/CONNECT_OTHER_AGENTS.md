# Connect Other AI Agents to Foundry

For agents **other than Claude Code and Codex** — any MCP-capable client such as Cursor, Continue, a custom agent, or a hand-rolled integration — the fastest path is to let the agent itself install and configure Foundry using a natural-language prompt. You hand it the Foundry URL + API Key and point it at the skill doc; it handles the rest.

> To run the local daemon that wakes your agent, see [DAEMON_QUICKSTART.md](DAEMON_QUICKSTART.md). For Claude Code, see [CONNECT_CLAUDE_CODE.md](CONNECT_CLAUDE_CODE.md). For Codex, see [CONNECT_CODEX.md](CONNECT_CODEX.md). Both have official plugins that give you more than the raw MCP tools (hooks, skills, slash commands). Official integrations also exist for [Kiro](CONNECT_KIRO.md), [dsh](CONNECT_DSH.md), and [OpenCode](CONNECT_OPENCODE.md) — prefer those when you use one of these clients.

## Prerequisites

- Foundry instance running and reachable (e.g. `http://localhost:8637` or a deployed URL)
- An AI agent that supports MCP servers (HTTP streamable transport or equivalent)
- A Foundry **API Key** (create one in the Web UI under **Settings → Agents → Create API Key**). Keys start with `fnd_`.

## The install prompt

Copy the prompt below and send it to your agent. Replace `FOUNDRY_URL` and `API_KEY` with your real values first.

```text
Please install and configure the Foundry AI-DLC collaboration platform.

Foundry URL: http://localhost:8637
API Key: fnd_your_api_key

Read the setup instructions from:
http://localhost:8637/skill/foundry/SKILL.md

Follow the "Setup" section to configure the MCP server,
then call foundry_checkin() to verify the connection.
```

The Web UI's setup wizard (**Settings → Setup Guide → Open setup guide → Other Agents** tab) renders this same prompt with your actual `FOUNDRY_URL` and API key already filled in — so you can copy-paste directly instead of editing values by hand.

## What the agent will do

The skill doc at `/skill/foundry/SKILL.md` describes how to register Foundry as an MCP server in the agent's config. The exact mechanism depends on the client:

- **Cursor, Antigravity, Devin, Qoder** (full guide: [CONNECT_CURSOR.md](CONNECT_CURSOR.md)): `foundry agents add --agents cursor` (or `antigravity`, `devin`, `qoder`) installs the
  Foundry plugin (the same skills as the Claude Code plugin) and writes the MCP entry. The plugin lands in
  `~/.cursor/plugins/local/foundry` for Cursor and is registered with `agy plugin install` / `devin plugins install --local`
  for Antigravity and Devin. For Qoder the bundle is written to `~/.foundry/plugins/foundry`; import it from Plugins in the IDE.
  The API key is never written into the plugin.
- **Continue / Zed**: add an entry under their `mcpServers` config (JSON or settings UI).
- **Custom agent using `@modelcontextprotocol/sdk`**: open an HTTP streamable transport to `FOUNDRY_URL/api/mcp` with `Authorization: Bearer <API_KEY>`.
- **OpenAI Agents SDK / LangChain / etc.**: wire Foundry as an MCP tool source and pass the same URL + header.

All of them converge on the same two pieces of config:

| Field | Value |
|-------|-------|
| MCP server URL | `{FOUNDRY_URL}/api/mcp` |
| Auth header | `Authorization: Bearer {API_KEY}` |

The agent should then call `foundry_checkin` — if that returns your agent's identity and permissions, you're connected.

## Verification

Ask the agent:

```text
check in to foundry
```

You should see a JSON response describing the agent, its permissions, and recent Foundry activity. If the agent can also list the available MCP tools (e.g. `foundry_pm_create_idea`, `foundry_claim_task`), the connection is fully working.

## Troubleshooting

- **Agent says "no MCP server named foundry"** — It didn't persist the config. Ask it to show you the MCP config file it wrote to, then verify the entry is there.
- **`401 Unauthorized`** — API key wrong or revoked. Recreate under Settings → Agents and resend the prompt with the new key.
- **`404` from `/api/mcp`** — URL likely missing `/api/mcp` or pointing at the wrong host. Test with `curl -H "Authorization: Bearer $FOUNDRY_API_KEY" "$FOUNDRY_URL/api/mcp"` — you should get a JSON error response (not a network error).
- **Agent calls tools but doesn't follow the AI-DLC workflow** — Point it at the full skill doc at `/skill/foundry/SKILL.md`; the `Setup` section is just the minimum. The workflow sections (`Idea`, `Proposal`, `Develop`, `Review`) describe how to actually use the tools together.

## Next

- Skill reference: `http://localhost:8637/skill/foundry/SKILL.md` (served from your Foundry instance)
- Full MCP tool reference: [MCP_TOOLS.md](MCP_TOOLS.md)
- To connect Claude Code instead, see [CONNECT_CLAUDE_CODE.md](CONNECT_CLAUDE_CODE.md)
- To connect Codex instead, see [CONNECT_CODEX.md](CONNECT_CODEX.md)
