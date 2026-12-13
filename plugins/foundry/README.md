# Foundry Plugin for Codex CLI

Foundry AI-DLC collaboration platform plugin for OpenAI Codex CLI, ported from the Claude Code plugin (`public/foundry-plugin/`). See `docs/codex-plugin-plan.md` at the repo root for the full research and design notes.

- **Version**: 0.7.5
- **License**: AGPL-3.0
- **Upstream**: 

## What this plugin provides

- **7 skills** — `$foundry`, `$idea`, `$proposal`, `$develop`, `$review`, `$quick-dev`, `$yolo` — driving every stage of the AI-DLC lifecycle
- **2 read-only reviewer subagents** — `foundry-proposal-reviewer`, `foundry-task-reviewer`
- **4 session-aware hooks** — session start checkin, per-turn reminders, and PostToolUse reviewer nudges after proposal/task submission

> The Foundry **MCP server** is configured separately — see *Installation* below. Codex doesn't expand `${VAR}` inside `http_headers`, so instead of a literal key `foundry agents add` writes a `[mcp_servers.foundry]` section to `~/.codex/config.toml` with `url` + `bearer_token_env_var = "FOUNDRY_API_KEY"` (a keyless reference) and puts the key itself in `~/.codex/.env` (which Codex loads into its process env at startup). The key lives in exactly one place and never appears in `config.toml`.

## Installation

### One-command setup (recommended)

```bash
npm install -g foundry@0.21.0
foundry agents add --agents codex
```

`foundry agents add`:

1. Verifies `codex` is installed
2. Registers the **foundry-plugins** marketplace (or upgrades it if already registered)
3. Installs the Foundry plugin through Codex's own plugin CLI, which writes `[plugins."foundry@foundry-plugins"]` into `~/.codex/config.toml` (backed up once) and enables lifecycle hooks
4. Seeds your Foundry credentials once into `~/.foundry/daemon.json`
5. Writes `FOUNDRY_URL` / `FOUNDRY_API_KEY` / `FOUNDRY_AGENT_PROFILE` into `~/.codex/.env` (Codex loads it into its process env → plugin hooks and the model's shell-tool `foundry` calls are export-free), and writes a keyless `[mcp_servers.foundry]` (`url` + `bearer_token_env_var = "FOUNDRY_API_KEY"`) into `~/.codex/config.toml` for native MCP

See [CONNECT_CODEX.md](../../docs/CONNECT_CODEX.md) for the full walkthrough. (The legacy `install-codex.sh` one-shot installer is retired to a stub that redirects here.)

Foundry lifecycle hooks are bundled in the Codex plugin manifest and loaded automatically after the plugin is installed and enabled. Use `/hooks` in Codex to review and trust newly installed or changed hook definitions.

> The same `hooks/*.sh` scripts serve Codex and TRAE CLI. `hooks.json` runs them directly (`${PLUGIN_ROOT}/hooks/<name>.sh`); the shared helper `hooks/hook-runtime.sh` detects the runtime inside each script and picks the matching wording (banner, `spawn_agent` on Codex vs `Agent` on TRAE). Skill routing uses `${PLUGIN_ROOT}/skills/<name>/SKILL.md`, which is valid for both installs.

Then finish with `/plugins` inside the Codex TUI.

Re-run at any time to rotate the API key — `~/.codex/.env` and the `[mcp_servers.foundry]` block are refreshed idempotently (the key lives only in `~/.codex/.env`).

### Finish inside Codex

```
codex
> /plugins
→ foundry (INSTALLED_BY_DEFAULT; one-click Install if auto-install does not fire)
```

That copies the plugin (skills + agents + hooks) into `~/.codex/plugins/cache/foundry-plugins/foundry/<version>/` and flips `[plugins."foundry@foundry-plugins"] enabled = true` in your config.

### Verify

```bash
codex mcp list    # look for 'foundry' row with Auth = 'Bearer token'
```

Inside Codex, type `$foundry` (or any of `$idea` / `$proposal` / `$develop` / `$review` / `$quick-dev` / `$yolo`) to activate a skill. Skills are namespaced; the fully qualified names are `foundry:<skill>` (e.g. `foundry:develop`).

### Non-interactive install (CI / scripted)

```bash
npm install -g foundry@0.21.0
foundry agents add --agents codex \
  --url "https://foundry.example.com" \
  --api-key "fnd_..." \
  --yes
```

### Manual (if you'd rather not run the installer)

Add to `~/.codex/config.toml` (keyless — the key is read from an env var, not stored here):

```toml
[mcp_servers.foundry]
url = "https://foundry.example.com/api/mcp"
bearer_token_env_var = "FOUNDRY_API_KEY"
```

and put the key itself in `~/.codex/.env` (Codex loads it into its process env at startup, so the plugin hooks and shell-tool `foundry` calls are covered too):

```dotenv
FOUNDRY_URL=https://foundry.example.com
FOUNDRY_API_KEY=fnd_your_key_here
FOUNDRY_AGENT_PROFILE=<your-agent-uuid>
```

Then register the marketplace and install:

```bash
codex plugin marketplace add 
codex   # plugin auto-installs on first launch; use /plugins to confirm
```

## TRAE CLI

[TRAE CLI](../../docs/CONNECT_TRAE.md) (`traecli`, a Codex fork; minimum tested 0.209.1) installs this **same** package. Run `foundry agents add --agents trae`. It installs the plugin with `traecli plugin install foundry@foundry-plugins --yes`, writes the keyless `[mcp_servers.foundry]` into `$TRAE_HOME/traecli.toml` and writes the credentials into `$TRAE_HOME/.env` (default `~/.trae`). Trust the Foundry hooks in traecli before they will run. The hooks are the same scripts Codex runs; they detect TRAE when the plugin lives under `$TRAE_HOME/plugins/` (`FOUNDRY_HOOK_RUNTIME=trae|codex` forces it) and switch their sub-agent wording to TRAE's `Agent` tool. In the skills, TRAE's sub-agent tool is `Agent` (not `spawn_agent`). For the daemon (`foundry daemon --agent trae`), give each TRAE agent its own `TRAE_HOME`, because `.env` overrides the daemon-exported credentials.

## What's different from the Claude Code version

The Codex port uses its native plugin hooks and skill-mounted sub-agents rather
than mirroring Claude Code's Agent Teams implementation.

Consequences:

- Workers track progress through task status, work reports, acceptance-criteria
  self-checks, and verification.
- Reviewer and worker skills are mounted explicitly through `spawn_agent({items:[...]})`.
- There are no direct Codex equivalents for Claude Code's `TeammateIdle` and
  `TaskCompleted` events.

For single-agent use the UX is identical to the Claude version. Parallel work
is coordinated through `spawn_agent` and the task dependency DAG documented in
the `$develop` skill.

Full design rationale and binary-level schema research: `docs/codex-plugin-plan.md` at the repo root.

## Skills cheat sheet

| Skill | Purpose |
|---|---|
| `$foundry` | Platform overview, setup, common tools, routing to other skills |
| `$idea` | Claim ideas, run elaboration rounds |
| `$proposal` | Draft PRD + task DAG, submit for approval |
| `$develop` | Claim tasks, implement, report work, submit for verification (includes multi-worker patterns) |
| `$review` | Admin: approve/reject proposals, verify tasks (includes reviewer-agent spawning) |
| `$quick-dev` | Skip Idea→Proposal flow for small tasks |
| `$yolo` | Full-auto AI-DLC pipeline from natural-language prompt to done |

## Subagents

- `foundry-proposal-reviewer` — read-only review of submitted proposals
- `foundry-task-reviewer` — read-only review of completed tasks (can run tests/builds in read-only shell)

Both are invoked by the main agent via `spawn_agent({items:[{type:"skill", ...}, {type:"text", ...}]})`. The text item carries the proposal/task UUID and expected VERDICT. Wait only when the next gate depends on the result, use `send_input` to correct an active child, close finished threads promptly, and use `resume_agent` only for previously closed threads. Routine entity-backed children use fresh context; opt into `fork_context: true` only when material parent-conversation state is required.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `foundry` not in `codex mcp list` | Did you run `foundry agents add --agents codex`? It writes `[mcp_servers.foundry]` into `~/.codex/config.toml`. |
| `foundry` is listed but tools don't work | URL or token wrong. Re-run `foundry agents add --agents codex` to update; it overwrites idempotently. |
| Plugin (`/plugins` menu) is empty | The `marketplace add` step didn't run. Re-run `foundry agents add --agents codex`, or manually `codex plugin marketplace add `. |
| Skills don't show in `$<name>` autocomplete | Restart the Codex session. Skills are loaded at session start from `~/.codex/plugins/cache/foundry-plugins/foundry/*/skills/`. |
| Hooks don't fire | Check `grep '^hooks = true' ~/.codex/config.toml`, confirm the plugin is installed/enabled in `/plugins`, then open `/hooks` to review/trust Foundry plugin hooks. Re-run `foundry agents add --agents codex` to refresh MCP/plugin config. |
| Need to rotate API key | Just re-run `foundry agents add --agents codex` and enter the new key when prompted. |
