# Connect Claude Code to Foundry

This guide walks through connecting [Claude Code](https://claude.com/claude-code) to a running Foundry instance so Claude can call Foundry MCP tools (ideas, proposals, tasks, verify workflow, etc.).

> **Tip:** The in-app setup wizard at **Settings → Setup Guide → Open setup guide** walks you through the same steps interactively, including API-key creation. Use this doc if you prefer a reference you can read end-to-end or automate.

> **One command (recommended):** `foundry agents add` detects the coding agents installed on your machine, lets you pick which to configure, installs each one's Foundry plugin via that agent's own plugin CLI, and seeds your Foundry credentials once into `~/.foundry/daemon.json`. Non-interactive: `foundry agents add --agents claude,codex --url <url> --api-key <fnd_...> --yes`. Step 2 below is exactly this; a manual in-TUI alternative is folded in after it.

## Prerequisites

- Foundry instance running and reachable (e.g. `http://localhost:8637` or a deployed URL)
- `claude` CLI installed ([install instructions](https://docs.claude.com/en/docs/claude-code/setup))
- A Foundry **API Key** (create one in the Web UI under **Settings → Agents → Create API Key**). Keys start with `fnd_`.

## Step 1: Provide your Foundry credentials

`foundry agents add` (Step 2) needs your Foundry **URL** and **API key**. Give them to it any one way — pass `--url` / `--api-key`, answer its interactive prompt, or export them for the current shell before running it:

```bash
export FOUNDRY_URL="http://localhost:8637"
export FOUNDRY_API_KEY="fnd_your_api_key"
```

> **You do NOT need to persist these in `~/.bashrc` / `~/.zshrc`.** For a Claude Code agent, `foundry agents add` writes `FOUNDRY_URL` / `FOUNDRY_API_KEY` / `FOUNDRY_AGENT_PROFILE` into the **user-global** `~/.claude/settings.json` `env` block. Claude Code injects that env at session start — before the MCP client connects — so **interactive Claude Code authenticates with no manual export** (the same env also reaches the plugin hooks and the `foundry` CLI). It is written only to the user-global file (never a project `.claude/settings.json`), stored `0600`, and the key is never printed.
>
> **Precedence:** `settings.json` `env` **overrides** your shell environment (Claude Code replaces the shell-inherited value at launch). So if you `export` a *different* `FOUNDRY_*` identity, interactive Claude Code still uses the configured one — `foundry agents add` prints a heads-up when it notices a different value already exported.
>
> **Multiple Claude Code identities:** the global `env` holds one identity. If you later add a *second* Claude Code agent, `foundry agents add` asks before repointing your interactive identity (and warns on a non-interactive run). If the write ever fails it prints exactly which keys to set so you can add them by hand.

> **Optional — `FOUNDRY_AGENT_PROFILE` for the CLI/hook path.** `foundry agents add` already sets this in `settings.json` for the identity it wrote, so you rarely need it. Set it manually only to make a shell's `foundry mcp` / hooks act as a *different* configured agent — it resolves that agent's key from `~/.foundry/daemon.json`, so you need not export the key:
>
> ```bash
> export FOUNDRY_AGENT_PROFILE="<agent-uuid>"   # a UUID or agentName that `foundry agents` lists
> ```
>
> Daemon-woken sessions set `FOUNDRY_AGENT_PROFILE` automatically.

## Step 2: Install the Foundry plugin

Install the Foundry CLI, then let `foundry agents add` install the plugin for Claude Code — it runs Claude Code's own `claude plugin` commands for you (registers the marketplace, installs `foundry@foundry-plugins`) and seeds your credentials:

```bash
# From a checkout of this repository. Do NOT `npm install -g foundry`: that npm package is an unrelated program.
# Optional: install from this checkout instead of GitHub (default: surenganne/foundry)
# export FOUNDRY_MARKETPLACE_SOURCE="$PWD"
node cli/foundry.mjs agents add --agents claude
```

`foundry agents add` reads `FOUNDRY_URL` / `FOUNDRY_API_KEY` from Step 1 (or prompts on a TTY); it is idempotent and safe to re-run.

<details><summary>Manual alternatives</summary>

`foundry agents add --agents claude` runs these for you; do it by hand only if you prefer to stay in the TUI:

```bash
claude
/plugin marketplace add foundry
/plugin install foundry@foundry-plugins
```

Or load from a local clone (for development):

```bash
claude --plugin-dir web/public/foundry-plugin
```

</details>

That's it. On next launch, Claude will see Foundry MCP tools (`foundry_checkin`, `foundry_pm_*`, `foundry_claim_task`, …) and the workflow slash commands (`/foundry`, `/foundry:develop`, `/foundry:proposal`, `/foundry:yolo`, etc.).

## Step 3: Verify the connection

Inside Claude Code, type:

```
check in to foundry
```

Claude will call `foundry_checkin()` and report back with your agent identity, permissions, and recent activity.

## Troubleshooting

- **`401 Unauthorized`** — API key wrong or revoked. Recreate under Settings → Agents.
- **`404` or `connection refused`** — `FOUNDRY_URL` points to an unreachable host. Curl it: `curl "$FOUNDRY_URL/api/mcp"` should return a JSON error, not a network error.
- **Tools don't appear** — Restart Claude Code after installing the plugin. Check `/plugin list`.

## Next

- New to Foundry? Follow the step-by-step [end-to-end walkthrough](GETTING_STARTED_E2E.md)
- Skill docs (tools reference): `web/public/foundry-plugin/skills/foundry/SKILL.md` (served as `/skill/foundry/SKILL.md` on your Foundry instance)
- Workflow overview: run `/foundry` inside Claude Code
- To connect Codex instead, see [CONNECT_CODEX.md](CONNECT_CODEX.md)
- For any other MCP-capable agent (Cursor, Continue, custom, etc.), see [CONNECT_OTHER_AGENTS.md](CONNECT_OTHER_AGENTS.md)
