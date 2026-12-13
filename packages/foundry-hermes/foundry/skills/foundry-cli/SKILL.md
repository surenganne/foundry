---
name: foundry-cli
description: How to install, configure, and use the `foundry` CLI — install it, manage agents with `foundry agents` (add/remove/list), the connection environment variables, and MCP operations via `foundry mcp`. A concise shared reference for any Hermes flow that drives Foundry from the shell (via `terminal`).
license: AGPL-3.0
metadata:
  author: foundry
  version: "0.24.1"
  category: project-management
  mcp_server: foundry
---

# foundry-cli — using the `foundry` CLI

`foundry` (published as `foundry`) is the one command that configures this
machine's coding agents for Foundry and talks to the Foundry MCP endpoint from the shell.
This is a concise reference — run `foundry --help` and `foundry <command> --help` for the
full flag surface. On Hermes, run these commands with the `terminal` tool.

## 1. Install

```bash
npm install -g foundry       # unpinned — always installs the latest
foundry --version                          # must be >= 0.17.0 (provides `foundry agents` + `foundry mcp`)
```

## 2. Configure agents — `foundry agents`

Agent configuration lives in `~/.foundry/daemon.json`; `foundry agents` is the CRUD group:

- `foundry agents` (or `foundry agents list`) — list configured agents (name, UUID, backend).
  The API key is never printed; the agent named by `FOUNDRY_AGENT_PROFILE` is marked.
- `foundry agents add [--agents <ids>] [--all] [--url <u>] [--api-key <fnd_…>] [--yes] [--dsh-profile <name>]`
  — detect installed coding agents, install each one's Foundry plugin, and seed credentials
  (this is the former `foundry init`). Idempotent; safe to re-run. `--help` lists every flag.
  For Hermes, `foundry agents add --agents hermes` resolves the release tag to its commit SHA,
  installs both Hermes plugin directories (`foundry` and `foundry-mcp`) pinned to it with
  `hermes plugins install … --ref <sha> --enable`, and — when `FOUNDRY_URL` is not the loopback
  default — writes the native `mcp_servers.foundry` entry into `$HERMES_HOME/config.yaml`
  (literal `<FOUNDRY_URL>/api/mcp` URL, header kept as the `Bearer ${FOUNDRY_API_KEY}` placeholder).
  A Hermes agent is stored as `offline`: its presence and wakes come from the plugin's own
  `hermes gateway` connection, not the Foundry daemon.
- `foundry agents remove <name|uuid>` — remove a configured agent from `~/.foundry/daemon.json`
  (matched by UUID or name; an ambiguous name → use the UUID).

- `foundry agents run --name <name|uuid> [--type <type>] [--idea <uuid>] [--no-sync] [--] [agent args…]` — launch a
  configured agent's binary in the FOREGROUND with its Foundry connection injected into the
  child only (`FOUNDRY_URL` / `FOUNDRY_API_KEY` / `FOUNDRY_AGENT_PROFILE`; nothing is exported to
  the parent shell, and the key is never printed). Agent selection: single agent by default; else `--name`, else `FOUNDRY_AGENT_PROFILE`; ambiguous/none →
  error. Backend defaults to the agent's stored `agentType`, overridable with `--type`.
  Everything after `--` is passed to the agent **verbatim** (never inspected). Type → binary:
  `claude-code`/`claude`→`claude`, `codex`→`codex`, `kiro`→`kiro-cli`, `pi`→`pi`,
  `opencode`→`opencode`, `openclaw`→`openclaw`, `dsh`→`dsh`. Agents added as
  opencode/openclaw/dsh are stored as `offline` → pass `--type` explicitly to launch them.

  **Session sync (default on).** Each run is registered as a Foundry daemon conversation for
  that agent: the user/assistant text (no tool calls or thinking) appears live in Foundry
  (Kiro uploads on exit). While the terminal run is active the conversation shows
  "Running in terminal", and messages sent from Foundry are **queued**, never injected into
  the TUI. When the run exits (or dies — the server lease expires within ~60 s), the local
  `foundry daemon` serving the **same machine + directory** resumes the SAME backend
  conversation and answers the queued messages. No daemon running there → one warning line
  at launch; the session becomes continuable once a daemon starts in that directory.
  - `--idea <uuid>` anchors the conversation to an Idea (default: ad-hoc).
  - `--no-sync` registers nothing (zero Foundry session calls) — the plain foreground launch.
  - Claude Code / Pi get a derived session id injected; passing your own session flag
    after `--` (e.g. `--session-id`, `--resume`, `--continue`) keeps the run visible but not
    continuable. Codex / TRAE / Kiro ids are discovered after launch. opencode / openclaw /
    dsh are visible only (not continuable).
  - Sync never blocks the agent: problems print at most one warning line; details go to
    `~/.foundry/logs/cli-session-sync.log` (the API key is never logged).
  For Hermes, check `foundry agents run --help` for a `hermes` type; otherwise start it directly
  with `hermes` (interactive) or `hermes gateway` (stay online for Foundry wakes), with
  `FOUNDRY_URL` / `FOUNDRY_API_KEY` in the environment or `~/.hermes/.env`.

## 3. Connection environment variables

- `FOUNDRY_URL` — the Foundry instance URL.
- `FOUNDRY_API_KEY` — an agent API key (`fnd_…`).
- `FOUNDRY_AGENT_PROFILE` — optional name or UUID of the agent to act as. When set, `foundry mcp`
  resolves that agent's key from `~/.foundry/daemon.json`, so you need not export
  `FOUNDRY_API_KEY` for the CLI path. Daemon-woken sessions receive it automatically.
  The Foundry Hermes plugin itself does not read it: the plugin and its MCP entry use `FOUNDRY_URL` +
  `FOUNDRY_API_KEY` from the environment or `~/.hermes/.env`.

## 4. MCP operations — `foundry mcp`

Call any Foundry MCP tool from the shell — a byte-exact, token-free path for large content:

- `foundry mcp call <tool> ['<json>'] [--arg-file key=<file>] [--agent <name|uuid>]` — call a tool.
  `--arg-file content=<file>` streams a file's raw bytes into the JSON `content` string (no
  re-typing through the model). Identity resolves from `--agent` → `FOUNDRY_AGENT_PROFILE` →
  `FOUNDRY_URL`+`FOUNDRY_API_KEY` → a single configured agent.
- `foundry mcp whoami` — print this agent's own UUID.
- `foundry mcp list` — list the tools this agent may call.

Requires `foundry >= 0.17.0` (the `foundry mcp` subcommand). See `foundry mcp --help`.

When `foundry` is not on PATH, Hermes has no bundled shell wrapper: call the native MCP tool
directly (e.g. `mcp__foundry__foundry_pm_add_document_draft`) with the content read from the file
via `read_file`.
