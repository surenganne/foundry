# Connect Kiro CLI to Foundry

This guide walks through connecting [Amazon Kiro CLI](https://kiro.dev/docs/cli) to a running Foundry instance. Kiro is the fourth Foundry plugin surface (alongside Claude Code, Codex, and OpenClaw). Unlike a packaged plugin, Kiro reads loose `.kiro/{agents,skills,steering,settings}` files, so the deliverable is a template tree merged into your Kiro config directory by `foundry agents add`.

Once installed, Kiro gains:

- the Foundry remote MCP server (`foundry`),
- eight `foundry-*` workflow skills (`/foundry-idea`, `/foundry-proposal`, `/foundry-develop`, `/foundry-yolo`, `/foundry-review`, `/foundry-quick-dev`, `/foundry-brainstorm`, `/foundry-openspec-aware`),
- a `foundry` main agent that pre-loads those skills + the Foundry steering context, spawns read-only reviewer subagents, and automates session lifecycle (checkin on spawn, heartbeat/checkout on stop, reviewer nudges after workflow MCP calls),
- three read-only reviewer subagents (`foundry-code-reviewer`, `foundry-proposal-reviewer`, `foundry-task-reviewer`).

> **Tip:** The in-app setup wizard at **Settings → Setup Guide → Open setup guide** walks you through API-key creation and the same connection steps interactively. Use this doc if you prefer a reference you can read end-to-end or automate.

## Prerequisites

- Foundry instance running and reachable (e.g. `http://localhost:8637` or a deployed URL)
- Kiro CLI installed — the installer looks for `kiro-cli` (and falls back to `kiro`) in your `PATH`. See <https://kiro.dev/docs/cli>.
- A Foundry **API Key** (create one in the Web UI under **Settings → Agents → Create API Key**). Keys start with `fnd_`.

## Step 1: Export environment variables

```bash
export FOUNDRY_URL="http://localhost:8637"
export FOUNDRY_API_KEY="fnd_your_api_key"
```

> Add these to `~/.bashrc` or `~/.zshrc` so they persist across shells. Kiro CLI interpolates both values at runtime — the generated `mcp.json` references `${FOUNDRY_URL}` and `${env:FOUNDRY_API_KEY}` — so neither is baked into the file and both must stay exported in the shell you launch Kiro from. (This is also what lets a single Foundry daemon serve multiple Kiro agents, each resolving its own URL + key from its own environment.)

## Step 2: Run foundry agents add

```bash
foundry agents add --agents kiro
```

`foundry agents add` reads `FOUNDRY_URL` / `FOUNDRY_API_KEY` from your environment (Step 1). It is idempotent and safe to re-run. It will:

1. Verify a Kiro CLI (`kiro-cli` or `kiro`) is installed.
2. Download the `.kiro/` template from your connected Foundry instance (it needs `FOUNDRY_URL`).
3. Install the Foundry skills, the `foundry` main agent + three reviewer subagents, and the Foundry steering doc into `~/.kiro/`.
4. Copy the session-automation hook scripts into `~/.kiro/`, mark them executable, and resolve the hook command paths to absolute paths so they run regardless of the directory you launch Kiro from.
5. Merge the `foundry` MCP server into `~/.kiro/settings/mcp.json`, **preserving any MCP servers you already had** and backing up the original once.
6. Seed your Foundry credentials once into `~/.foundry/daemon.json`.

If `FOUNDRY_URL` / `FOUNDRY_API_KEY` aren't set, `foundry agents add` prompts for them interactively (provided you have a TTY). Don't have the `foundry` CLI yet? Run it from a Foundry checkout with `node cli/foundry.mjs` (do not `npm install -g foundry`: that npm package is unrelated), then run `foundry agents add --agents kiro`.

### Global (default) vs a project-local install

- **Global (default):** writes to `~/.kiro/`. Kiro's default agent auto-loads global skills, steering, and MCP config, so **one install works in every directory** — you only need `FOUNDRY_URL` / `FOUNDRY_API_KEY` in your shell.
- **Project-local:** set `KIRO_DIR` to a workspace `.kiro/` before running. Kiro's workspace scope wins over global, so this is the isolated, project-local option (e.g. to pin a different API key per project via [direnv](https://direnv.net/)).

```bash
# project-local install
KIRO_DIR="$PWD/.kiro" foundry agents add --agents kiro
```

## Step 3: Activate Foundry in Kiro (your manual verification step)

The installer only places files and merges JSON — it does not launch Kiro. Confirming the connection **live inside Kiro is your manual verification step** (no running Kiro is required to run the installer itself). Open Kiro and:

**Activate a workflow skill** — type a slash command:

```
/foundry-idea
```

(or `/foundry-proposal`, `/foundry-develop`, `/foundry-yolo`, `/foundry-review`, `/foundry-quick-dev`, …). Each `foundry-*` skill is also activated automatically when your prompt matches its description.

**Run the full-automation main agent** — launch with session hooks + reviewer subagents wired in:

```bash
kiro-cli --agent foundry
```

Then, to confirm the MCP server responds, ask it to:

```
check in to foundry
```

The `foundry` agent calls `foundry_checkin()` over MCP and reports back your agent identity, permissions, and recent activity. Its `agentSpawn` hook also runs this checkin automatically on launch.

## Non-interactive install (CI / sandboxed environments)

Pass the connection explicitly and skip prompts with `--yes` — no TTY required:

```bash
# Run the CLI from a checkout of this repo (the npm package "foundry" is unrelated):
alias foundry="node /path/to/foundry/cli/foundry.mjs"foundry agents add --agents kiro \
  --url https://foundry.example.com \
  --api-key fnd_xxx --yes
```

## Troubleshooting

- **`No Kiro CLI found in PATH`** — Install Kiro CLI (<https://kiro.dev/docs/cli>). The installer accepts either `kiro-cli` or `kiro`.
- **`No TTY and FOUNDRY_API_KEY unset`** — Export `FOUNDRY_API_KEY` (create one under Settings → Agents) before running non-interactively.
- **`URL must start with http:// or https://`** — `FOUNDRY_URL` is missing the scheme. Use `http://` or `https://`.
- **`401 Unauthorized`** on check-in — API key wrong, revoked, or not exported in the shell that launched Kiro. Recreate under Settings → Agents, re-export `FOUNDRY_API_KEY`, and relaunch Kiro (re-running `foundry agents add` is only needed if the URL changed).
- **Skills don't appear** — Kiro custom agents only load the skills listed in their `resources`; the `foundry` main agent lists all eight. For the default agent, global skills under `~/.kiro/skills/` load automatically. Confirm the files landed with `ls ~/.kiro/skills/`.
- **Merged the wrong server / want to revert `mcp.json`** — restore `~/.kiro/settings/mcp.json.foundry-bak`.

## Next

- Skill docs (tools reference): the standalone version is served as `/skill/foundry/SKILL.md` on your Foundry instance (from `web/public/skill/foundry/SKILL.md`); the platform overview also ships as `~/.kiro/steering/foundry.md`.
- Workflow overview: run `/foundry-idea` (or launch `kiro-cli --agent foundry`) inside Kiro.
- To connect Codex instead, see [CONNECT_CODEX.md](CONNECT_CODEX.md); Claude Code, see [CONNECT_CLAUDE_CODE.md](CONNECT_CLAUDE_CODE.md).
- For any other MCP-capable agent (Cursor, Continue, custom, etc.), see [CONNECT_OTHER_AGENTS.md](CONNECT_OTHER_AGENTS.md)
