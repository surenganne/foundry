# Foundry for Hermes Agent

Foundry integration for [Hermes Agent](https://github.com/NousResearch/hermes-agent)
(Nous Research). It has two directories, and you install each one separately:

| Directory | Hermes plugin type | What it provides |
|---|---|---|
| `foundry/` | native plugin (`plugin.yaml` + `register(ctx)`) | session check-in and reminders, Foundry skills, the read-only reviewer guard, the `foundry` gateway platform, the `foundry` approval transport |
| `foundry-mcp/` | portable Agent Plugins v1 package (`plugin.json` + `mcp.json`) | the `foundry` MCP server, so the model gets `mcp__foundry__*` tools |

**Why two directories.** Hermes declares MCP servers only in a portable package
(`mcp.json`); a native plugin cannot ship one. The native plugin is needed for
everything that runs outside the model's tool loop: hooks, skills, the gateway
platform and the approval transport. One install therefore cannot do both, and
`hermes plugins validate` keeps `mcp.json` out of `foundry/` (see note 6).

The Hermes gateway runs as a long-lived service, so Foundry schedules it
**online through the plugin**, the same way it schedules OpenClaw. The `foundry` gateway
platform keeps an SSE connection to Foundry open (client type `hermes`), shows
the agent online, and runs a gateway turn for each Foundry wake (assignment,
@mention, proposal decision, task verification, …). The Node `foundry daemon` is
not involved: `foundry agents add` records the agent as `offline` for the daemon.

Compatibility is pinned to Hermes commit `2b52acc2d` (`hermes --version` →
`v0.21.5+… upstream 2b52acc2`).

## Install

You need a Foundry agent API key (`fnd_…`, **Settings → Agents → Create API Key**)
and the `hermes` CLI on `PATH`
([installation guide](https://hermes-agent.nousresearch.com/docs/getting-started/installation)).

### Fastest path: `foundry agents add`

```bash
export FOUNDRY_URL=https://foundry.example.com
export FOUNDRY_API_KEY=fnd_your_agent_key
npm install -g foundry
cd /path/to/your/repo            # the repository this gateway will serve
foundry agents add --agents hermes
hermes gateway install && hermes gateway start
```

For a Hermes agent, `foundry agents add`:

- resolves the release tag `v<foundry CLI version>` to its commit SHA and runs the
  two `hermes plugins install … --ref <sha> --enable` commands shown below. If
  the tag does not resolve, it fails closed and installs nothing;
- if both plugins are already present, offers to reinstall them at the current
  version (`[y/N]`; reinstalls without asking under `--yes` or when there is no
  TTY);
- for any `FOUNDRY_URL` other than `http://localhost:8637`, writes the native `mcp_servers.foundry`
  entry into `$HERMES_HOME/config.yaml` (literal `<FOUNDRY_URL>/api/mcp`, header
  kept as the `Bearer ${FOUNDRY_API_KEY}` placeholder, other config preserved).
  See [MCP URL](#mcp-url-loopback-vs-remote-foundry);
- writes `FOUNDRY_URL`, `FOUNDRY_API_KEY` and `FOUNDRY_AGENT_PROFILE` into
  `$HERMES_HOME/.env` (default `~/.hermes/.env`), the same way it writes
  `~/.codex/.env` for Codex: mode 0600, other keys (model provider keys) kept, the
  key never printed. Hermes loads this file at CLI and gateway startup, so a gateway
  running as a service connects without any shell export. If the file already names
  a different agent, it asks before repointing (it warns instead when there is no TTY);
- writes the gateway settings into `$HERMES_HOME/config.yaml`: `terminal.cwd`
  (see [Gateway working directory](#gateway-working-directory-one-gateway-one-repository)),
  `security.approval.transport: foundry`, `security.approval.transport_fallback: builtin`
  and `approvals.mode: manual`. It only fills in values that are unset and never
  overwrites one you chose (the summary lists what it kept); other config is preserved;
- prints the next steps from [Configure](#configure).

### Manual install (resolve the tag, then install)

Hermes `--ref` accepts only a full 40-character commit SHA. A tag name or a short
SHA is rejected, so resolve the release tag first. Foundry release tags are
**lightweight**, so the peeled `^{}` query returns nothing for them and the
unpeeled ref is the one that answers. Keep both lines.

```bash
VERSION=0.21.1   # the Foundry release you want
REPO=.git
SHA=$(git ls-remote "$REPO" "refs/tags/v$VERSION^{}" | cut -f1)
[ -n "$SHA" ] || SHA=$(git ls-remote "$REPO" "refs/tags/v$VERSION" | cut -f1)
[ -n "$SHA" ] || { echo "error: tag v$VERSION not found on $REPO" >&2; exit 1; }

hermes plugins install Foundry/packages/foundry-hermes/foundry     --ref "$SHA" --enable
hermes plugins install Foundry/packages/foundry-hermes/foundry-mcp --ref "$SHA" --enable
hermes plugins list --plain --no-bundled   # both: enabled  git pinned@<sha8>
```

Never install unpinned. If the tag does not resolve, stop. `--enable` writes
`plugins.enabled`, which every non-bundled plugin needs (note 4).

## Configure

After `foundry agents add` the only step left is `hermes gateway install`, then
`hermes gateway start` (or `hermes gateway restart` if it is already running).
The command has already set everything below. Check its summary for anything it
could not set (for example `terminal.cwd` when it ran outside a git repository).
After a manual install, set these yourself:

1. `FOUNDRY_URL` and `FOUNDRY_API_KEY` in `~/.hermes/.env`.
2. `terminal.cwd` set to the repository this gateway serves.
3. `security.approval.transport foundry` and `security.approval.transport_fallback builtin`.
4. `approvals.mode manual`.

There is no platform-enable step. The `foundry` platform enables itself when
`FOUNDRY_URL` and `FOUNDRY_API_KEY` are set (note 4).

### Environment

The plugin reads credentials only from the process environment. Hermes loads
`$HERMES_HOME/.env` (default `~/.hermes/.env`) into it at startup, and that file
overrides stale shell exports. This is the only channel that reaches a gateway
running as a service. `foundry agents add` writes it for you. After a manual install,
write it yourself (`chmod 600`):

```bash
FOUNDRY_URL=https://foundry.example.com     # no trailing /api/mcp
FOUNDRY_API_KEY=<your fnd_ agent key>
```

| Variable | Effect | Default |
|---|---|---|
| `FOUNDRY_URL` | Foundry base URL | (required) |
| `FOUNDRY_API_KEY` | Agent API key (`fnd_…`) | (required) |
| `FOUNDRY_ENABLE_OPENSPEC` | `false` turns off OpenSpec detection; the session context then reports the fallback spec mode | `true` |
| `FOUNDRY_OPENSPEC_MODE` | `off` is the legacy equivalent of `FOUNDRY_ENABLE_OPENSPEC=false` | (unset) |
| `FOUNDRY_ENABLE_CODE_REVIEWER` | `false` drops the code-reviewer reminder after the last task of an idea-rooted proposal is verified | `true` |
| `FOUNDRY_ALLOWED_USERS` | Optional gateway allowlist override. When set, it replaces the owner uuid the adapter seeds and must contain it | (unset) |

### MCP URL: loopback vs remote Foundry

Portable `mcp.json` URLs are not env-expanded (note 5). `foundry-mcp/mcp.json`
therefore ships the literal loopback URL `http://localhost:8637/api/mcp`, which
matches a local `pnpm dev` Foundry. For any other deployment, add a native entry.
Hermes *does* expand native entries, and a native entry wins over the portable
server of the same name:

```bash
hermes config set mcp_servers.foundry.url '${FOUNDRY_URL}/api/mcp'
hermes config set mcp_servers.foundry.headers.Authorization 'Bearer ${FOUNDRY_API_KEY}'
```

Keep the single quotes, so the config stores the `${VAR}` placeholders and
never the values. (`foundry agents add` writes the same entry with a literal URL.)
With the native entry present, Hermes logs
`Portable MCP server 'foundry' conflicts with native config; skipping`. This is expected.

### Gateway working directory: one gateway, one repository

A gateway installed with `hermes gateway install` runs as a service whose own
working directory is `$HERMES_HOME`, never your repository. The repository it
works in comes only from `terminal.cwd` in `~/.hermes/config.yaml`, so it has to
be decided at install time. `foundry agents add` sets it in this order:

1. `--hermes-cwd <path>`, if given (it always wins);
2. an existing explicit `terminal.cwd` that is a directory, which is kept;
3. the git repository you run `foundry agents add` in. On a TTY it asks you to
   confirm, and you can type another path;
4. otherwise it asks on a TTY. Without a TTY it warns and leaves the value unset.

To change it later:

```bash
hermes config set terminal.cwd /path/to/your/repo
hermes gateway restart
```

The plugin reports `realpath(terminal.cwd)` to Foundry. When `terminal.cwd` is
unset or a placeholder (`.`, `auto`, `cwd`), it follows Hermes' own fallback one
step: with the local terminal backend it uses `MESSAGING_CWD`. Hermes' last
resort is `$HOME`, and the plugin never reports that: it refuses to connect
instead, and also refuses a path that is not a directory. There is no per-wake working directory: every wake
runs in this repository. To serve several repositories, run one gateway per
repository, each under its own Hermes profile / `HERMES_HOME`. Foundry allows one
live connection per agent, host and cwd. A second gateway with the same agent,
host and cwd gets `connection_conflict` (see [Troubleshooting](#troubleshooting)).

### Approvals through Foundry

A Foundry-woken gateway turn runs unattended. To answer its dangerous-command
approvals from Foundry, select the plugin's transport and keep the built-in prompt
for everything else. `foundry agents add` sets these when they are unset; the
`timeout` line is optional:

```bash
hermes config set security.approval.transport foundry
hermes config set security.approval.transport_fallback builtin   # required for CLI/TUI prompts
hermes config set approvals.timeout 300                          # seconds; no reply = deny
hermes config set approvals.mode manual                          # recommended for an unattended gateway
```

Set `approvals.mode: manual` on a gateway that Foundry wakes unattended. In the
default `smart` mode, Hermes first asks its guardian model, and when the guardian
approves a command it runs without the transport, so the owner never sees it.
In a live run the guardian approved `rm -rf <dir>` this way. With `manual`,
every flagged command reaches the owner on Foundry.

When a woken turn needs approval, the agent posts a comment on the Foundry entity
it is working on. The comment @mentions you and shows the redacted command, the
allowed replies and a 6-character token. Reply on that entity with
`approve once <token>`, `approve session <token>` (when offered),
`approve always <token>` (when offered) or `deny <token>`. Only a reply from the
agent's owner counts. Any other reply from the owner that carries the token
denies, and no reply within `approvals.timeout` also denies. Approval replies do
not start a new agent turn.

Sessions that a Foundry wake did not start (interactive CLI/TUI, other gateway
platforms) are declined by the transport. Without `transport_fallback: builtin`,
Hermes denies them instead of prompting.

### Start the gateway

```bash
hermes gateway install   # systemd / launchd service
hermes gateway start
hermes gateway status
# or, in the foreground (WSL, Docker, debugging):
hermes gateway run
```

Once connected, the agent shows as online in Foundry (presence label **Hermes**).
Assign it an Idea or task, or @mention it, to wake it.

## Using it

- **Check-in.** On the first turn of every session (and after a reset or context
  compression), the plugin injects a `## Checkin` / `## Spec Mode` /
  `## Quick Reference` block with `foundry_checkin` output. This happens in
  interactive CLI/TUI sessions and in gateway turns alike.
- **Skills** are registered as `foundry:<name>`. They are not listed in
  `<available_skills>`, so load them explicitly:
  `skill_view("foundry:develop")`, `skill_view("foundry:yolo")`, …
  The set: `foundry`, `idea`, `brainstorm`, `research`, `proposal`, `develop`,
  `review`, `quick-dev`, `yolo`, `orchestrate`, `openspec-aware`, `spec-lite`,
  `foundry-cli`, `docs`, plus the reviewer skills
  `foundry-{proposal,task,code}-reviewer`.
- **Reviewers.** After `foundry_pm_submit_proposal`, `foundry_submit_for_verify` and
  `foundry_admin_verify_task`, the tool result carries a reminder to spawn a
  reviewer with `delegate_task`. The reviewer's `context` begins with the marker
  `[foundry-reviewer:<kind>]` (`proposal`, `task`, `code`) and the child is told
  to `skill_view("foundry:foundry-<kind>-reviewer")`. While a session carries the
  marker, the guard makes it read-only: it allows Foundry `get_`/`list_`/`search`
  reads, `foundry_add_comment` (the VERDICT), `read_file`, `search_files`,
  `skill_view` and tool search, and blocks everything else, including terminal,
  writes, nested delegation, `foundry_checkin` and `foundry_get_notifications`.

## Known limitations

- **Operation turns are not executed yet.** Foundry "research" and "create
  idea" operation requests (`research_requested`, `idea_creation_requested`)
  are skipped by the Hermes gateway, the same as OpenClaw. Run them from a
  Claude Code / Codex daemon agent, or do the work in an interactive Hermes
  session.
- **Ambiguous approval replies fail open.** Foundry does not link a notification or
  a pending turn to its comment, so the plugin matches each approval reply to
  its notification and pending turn by author, text and timestamps. When the
  match is ambiguous, the wake runs normally so that an ordinary @mention is
  never dropped. This happens with two @mentions within about a second, or with
  a Foundry server whose pending-turns API lacks `createdAt`. The reply then
  starts an agent turn, and it does **not** answer the approval. Reply again (or
  let it time out to deny).
- **Check-in marks up to 5 notifications read.** `foundry_checkin` (the gateway's
  connect-time check-in and every session-start check-in) returns and marks
  read up to 5 recent unread notifications. The gateway therefore rebuilds
  wakes from server-side pending turns and also reads already-read notifications,
  so no wake is lost. Your Foundry notification inbox can still show those
  notifications as read before the agent acts on them.
- **One repository per gateway** (see above). There is no `foundry daemon` backend
  for Hermes.

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| Agent stays **offline** in Foundry | The gateway is not running (`hermes gateway status`), or the `foundry` platform did not start. Check the gateway log for `[Foundry] gateway platform not started: …`. Usual causes: `FOUNDRY_URL` / `FOUNDRY_API_KEY` missing from the *gateway's* environment (a service does not inherit your shell; use `~/.hermes/.env`), `terminal.cwd` unset or a placeholder, `foundry_checkin` failing (wrong URL or key), or the agent has no owner. Confirm `plugins.enabled` lists `foundry` (`hermes plugins list --plain --no-bundled`). |
| `[Foundry] connection conflict: another live client already serves host=… cwd=…` | Another live client is already connected for this agent on the same host and cwd, such as a second gateway or a duplicate profile. The plugin stops retrying until restarted. Stop the duplicate, or point it at a different repository / agent, then `hermes gateway restart`. |
| Approval comment posted, then the command was **denied** | No owner reply carrying the token arrived within `approvals.timeout` (300s in the example above), or the reply came from someone other than the agent's owner, or it was typed wrong. Reply exactly `approve once <token>` on the same entity. Raise `approvals.timeout` if needed. |
| A dangerous command ran without asking you | `approvals.mode` is still `smart`, so the guardian approved it. Set `hermes config set approvals.mode manual`. |
| CLI/TUI approvals are denied without a prompt | `security.approval.transport_fallback` is not `builtin`. |
| No `mcp__foundry__*` tools | `foundry-mcp` is not installed or enabled; or Foundry is not on `localhost:8637` and the native `mcp_servers.foundry` entry is missing (see [MCP URL](#mcp-url-loopback-vs-remote-foundry)); or `FOUNDRY_API_KEY` is unset (an unresolved `${VAR}` header fails closed). Run `hermes plugins validate` on the installed package and look for `⚠ mcp:foundry` lines. |
| `hermes plugins install … --ref v0.21.1` fails | `--ref` must be a full 40-hex commit SHA, not a tag or short SHA. Resolve the tag with `git ls-remote` as shown in [Install](#manual-install-resolve-the-tag-then-install). |
| Install `BLOCKED` by the security scan | Git installs are `community` trust, so a `caution` verdict blocks them. The released directories scan `safe`. If you changed them locally, rerun `hermes plugins validate` and fix the findings. |
| Skills "not found" | Use the namespaced name, e.g. `skill_view("foundry:develop")`, not `develop`. |

## Develop

```bash
python -m pytest packages/foundry-hermes/foundry/tests     # needs pytest, httpx, pyyaml (node for prompt parity)
hermes plugins validate packages/foundry-hermes/foundry
hermes plugins validate packages/foundry-hermes/foundry-mcp
hermes plugins doctor foundry && hermes plugins doctor foundry-mcp   # after installing
```

Tests use fakes only (a recording `ctx`, `httpx.MockTransport`) and never import
Hermes. Package checks: the versions in `plugin.yaml` / `plugin.json` and every
skill's `metadata.version` equal the root `package.json` version (the release
skill bumps them); no `fnd_…` key and no commit SHA is committed; and `mcp.json`
exists only in `foundry-mcp/`. `test_prompts_parity.py` renders the shared
fixtures through `cli/prompts.mjs` with `node` and requires byte-identical
output from `foundry_hermes/prompts.py`.

**Installing your working tree into a local Hermes.** `--ref` must be a SHA that
the source repository has, so commit your work, then install from the local
checkout. The `--force` flag overwrites an existing install:

```bash
REPO=file://$PWD                       # the Foundry checkout
SHA=$(git rev-parse HEAD)
hermes plugins install "$REPO#packages/foundry-hermes/foundry"     --ref "$SHA" --enable --force
hermes plugins install "$REPO#packages/foundry-hermes/foundry-mcp" --ref "$SHA" --enable --force
hermes plugins list --plain --no-bundled   # enabled  git pinned@<sha8>
hermes gateway restart                     # pick up the new code
```

To exercise the tag-resolution path itself, create a temporary lightweight tag,
resolve it as in [Install](#manual-install-resolve-the-tag-then-install) with
`REPO=file://$PWD`, and delete the tag afterwards. Never push it. A recorded run
follows the compatibility notes below.

Shared modules in `foundry/foundry_hermes/`:

- `config.py`: `FOUNDRY_URL` / `FOUNDRY_API_KEY` / `FOUNDRY_ALLOWED_USERS` from the
  environment; `terminal_cwd()` from the Hermes config.
- `mcp_client.py`: stateless JSON-RPC `tools/call` to `/api/mcp` over httpx
  (sync and async; JSON or SSE replies). No `initialize` is needed, because Foundry MCP
  is stateless per request.
- `rest.py`: Foundry REST calls that unwrap `{success, data}`.
- `hooks.py` / `reminders.py` / `spec_mode.py`: session check-in context and
  post-tool reminders (Codex hook parity).
- `skills.py`: skill registration and the read-only reviewer guard.
- `sse.py` / `router.py` / `prompts.py` / `adapter.py` / `turns.py`: the gateway
  platform (SSE, wake routing, prompts ported from `cli/prompts.mjs`, turn
  reporting).
- `approval.py`: the `foundry` approval transport.

## Hermes compatibility notes

Verified against Hermes `2b52acc2d` (`~/.hermes/hermes-agent`). Paths are
relative to the Hermes checkout.

### 1. Can a general plugin call `register_platform`? — Yes, one directory suffices

- There is no `kind: general`. Valid kinds are
  `standalone|backend|exclusive|platform|model-provider`
  (`hermes_cli/plugins_manifest.py:27`); an unknown kind is logged and treated as
  `standalone` (`plugins_manifest.py:505-512`). Measured: a plugin with
  `kind: general` logged `unknown kind 'general' (valid: ...); treating as
  'standalone'`. `foundry/plugin.yaml` therefore declares `kind: standalone`.
- `PluginContext.register_platform` has no kind check
  (`hermes_cli/plugins.py:808-837`). `kind: platform` only changes *bundled*
  plugins to lazy loading (`hermes_cli/plugins_discovery.py:295`).
- Measured with a throwaway standalone user plugin calling
  `ctx.register_platform("foundryspike", ...)`: after `hermes plugins enable`,
  `platform_registry.get("foundryspike")` returned
  `('foundryspike', 'plugin', 'foundry-spike')` and `load_gateway_config()` had the
  platform enabled. No `foundry-platform/` split is needed.

### 2. Turn completion and crash override points in `BasePlatformAdapter`

- `on_processing_complete(event, outcome)` (`gateway/platforms/base.py:3535`,
  `ProcessingOutcome` = `SUCCESS|FAILURE|CANCELLED` in
  `gateway/platforms/event.py:37`) is the single completion hook. It is called by
  `_process_message_background` (`base.py:4563`) after the final reply has been
  sent (`base.py:4646`, `SUCCESS`, or `FAILURE` when delivery failed), on
  cancellation (`base.py:4656`: `CANCELLED` for an expected cancel such as `/stop`,
  otherwise `FAILURE`), and when the handler raises (`base.py:4661`, `FAILURE`,
  followed by `_notify_turn_error` at `base.py:4422`, which `send()`s a warning).
- `on_processing_start(event)` (`base.py:3532`) marks turn start.
- `agent_loop_stopped` is a plugin hook (`hermes_cli/plugins.py:140-143`,
  fired from `gateway/run_agent_cache.py:511`) with `session_key, platform,
  reason`; use it to tag interrupt reasons.
- Plan change: override `on_processing_complete` instead of wrapping
  `_process_message_background`; the base class already converts exceptions into
  `FAILURE`. Caveat: provider/model errors that the runner turns into a reply text
  arrive as `SUCCESS`; the adapter should also watch the `api_request_error`
  hook keyed by session if it needs to distinguish them.
- Authorization: with no env allowlist, the gateway accepts senders listed in the
  adapter's `config.extra["allow_from"]` (`gateway/authz_mixin.py:482-507`,
  reached from `authz_mixin.py:667-675`), so the adapter seeds
  `extra["allow_from"] = [<owner uuid>]` at connect. If the operator sets
  `GATEWAY_ALLOWED_USERS` or `FOUNDRY_ALLOWED_USERS` (the entry's
  `allowed_users_env`), that list is used instead and must contain the owner uuid.
  `authorization_is_upstream` (`base.py:2064`, honored at `authz_mixin.py:537-541`)
  is documented as relay-only; we do not use it.

### 3. How the approval transport gets the current session key

- `ApprovalRequest` carries no session key (`hermes_cli/approval_transport.py:41-53`);
  the key is only folded into `digest` (`approval_transport.py:72`).
- `present()` runs on a fresh daemon thread under `asyncio.run`
  (`approval_transport.py:124-139`); `threading.Thread` does not copy
  contextvars, so `tools.approval_context.get_current_session_key()`
  (`tools/approval_context.py:103`) is not reliable inside `present()`.
- The host fires `pre_approval_request` **synchronously, immediately before**
  invoking the transport, with `session_key`, `request_id` and `request_digest`
  (`tools/approval_prompt.py:236-247`). The transport therefore records
  `request_id -> session_key` in a `pre_approval_request` hook and looks it up in
  `present(request)` by `request.request_id`.
- Returning `None` is not a fallback: a non-`ApprovalDecision` result is
  `invalid` and becomes `deny` (`approval_transport.py:177-179`). The built-in
  prompt is reached only when the operator sets
  `security.approval.transport_fallback: builtin`
  (`tools/approval_context.py:321-333`, `approval_prompt.py:_transport_choice`).
  Unmapped requests (e.g. interactive CLI sessions) therefore raise, which yields
  `error` → builtin fallback when enabled, otherwise deny. The README for the
  transport will recommend `transport_fallback: builtin`.

### 4. Is `plugins.enabled` needed in addition to `platforms.foundry.enabled`? — `plugins.enabled` yes, `platforms.foundry.enabled` no

- Every non-bundled plugin must be in `plugins.enabled`
  (`hermes_cli/plugins_discovery.py:297-301`); `hermes plugins install --enable`
  writes it.
- Plugin platforms are auto-enabled when the entry's `is_connected` passes and
  `check_fn` is true (`gateway/config_env.py:396-430`, `441-450`). The adapter
  registers `is_connected` = `FOUNDRY_URL` and `FOUNDRY_API_KEY` set, so no
  `platforms.foundry` block is required. An explicit `platforms.foundry.enabled:
  false` is respected (`config_env.py:404-405`). Measured with the spike plugin:
  enabled in `load_gateway_config()` without any `platforms:` entry.

### 5. Does portable `mcp.json` expand `${VAR}` in `url`? — No (headers: yes)

- `_validate_remote_url` documents "No expansion" and requires an absolute
  `http(s)` URL (`hermes_cli/agent_plugins.py:293-318`); HTTP is allowed only for
  `localhost`/loopback. Measured: `"url": "${FOUNDRY_URL}/api/mcp"` →
  `hermes plugins validate foundry-mcp` printed
  `⚠ mcp:foundry: url scheme must be http or https` and the server was dropped.
- Headers are validated without expansion (`agent_plugins.py:284-290`) and
  interpolated at connect time (`tools/mcp_tool_discovery.py:161`,
  `tools/mcp_tool_config.py:348-363`); an unresolved `${VAR}` fails closed
  (`mcp_tool_config.py:365-379`).
- Native `mcp_servers` in `config.yaml` *are* interpolated, including `url`
  (`mcp_tool_config.py:441-460`), and win over a portable server of the same name
  (`mcp_tool_config.py:426-438`).
- Plan change: `foundry-mcp/mcp.json` ships `http://localhost:8637/api/mcp` with
  `Authorization: Bearer ${FOUNDRY_API_KEY}`; non-loopback deployments add the
  native `mcp_servers.foundry` entry shown above. `foundry agents add --agents hermes`
  writes it into `$HERMES_HOME/config.yaml` when `FOUNDRY_URL` is not the loopback
  default (literal `<FOUNDRY_URL>/api/mcp` URL, header kept as the
  `Bearer ${FOUNDRY_API_KEY}` placeholder, other config preserved, idempotent).
- Measured (live, `FOUNDRY_URL` = a remote Foundry):
  - native entry: `hermes chat -Q -q "Call ... foundry_checkin ..."` →
    `TOOL=mcp__foundry__foundry_checkin AGENT_NAME=Clay AGENT_UUID=00fc5c33-6c04-4516-af2c-0715221d5ad2`.
  - portable package alone (native entry removed, a throwaway loopback proxy on
    `127.0.0.1:8637` forwarding to `FOUNDRY_URL`): same answer; the proxy saw
    `POST /api/mcp 200` with the `Authorization` header present, proving the
    portable header expansion.

### 6. `hermes plugins validate` rules and `owner/repo/subdir` + `--ref`

- `validate` is the catalog-admission CI gate (`hermes_cli/plugin_validate.py:1-11`,
  checks listed at `plugin_validate.py:469-505`). Rules that only matter for
  catalog admission (the runtime loader and `hermes plugins doctor` do not enforce
  them): **declared tools/hooks/middleware** must equal what `register()`
  registers (`plugin_validate.py:375-438`; the `provides_*` lists), and
  **built-in tool collisions** (`plugin_validate.py:444-466`). The later tasks keep
  `provides_hooks` in sync anyway so validate stays green.
- Not catalog-only: the **security scan** also runs at install, and an install from
  any git source is `community` trust (`tools/plugin_guard.py:327-341`), where a
  `caution` verdict is **blocked** without `--force` (measured below). Both
  directories must keep scanning `safe`.
- Portable `mcp.json` problems are only *warnings* in validate
  (`plugin_validate.py:_validate_portable_plugin`): "Validation passed" was
  printed even while the `foundry` server was dropped (note 5). Watch the `⚠` lines.
- Current result: `hermes plugins validate packages/foundry-hermes/foundry` and
  `.../foundry-mcp` both print `Validation passed.` with no warnings;
  `hermes plugins doctor foundry|foundry-mcp` → `OK: runtime discovery, manifest
  parsing, import, and registration passed`.
- `owner/repo/subdir` shorthand combines with `--ref <sha>`: the identifier is
  resolved to `(git_url, subdir)` independently of the revision
  (`hermes_cli/plugins_cmd.py:307-312`) and both are passed to
  `_clone_plugin_repo` (`hermes_cli/plugins_cmd_install.py:339-358`,
  `plugins_cmd_git.py:215`), which does a blobless sparse clone of the subdir at
  that SHA. Measured against GitHub:
  `hermes plugins install Foundry/packages/foundry-cdk --ref <40-hex SHA of v0.21.1, d2136dc3…> --no-enable`
  printed `Cloning .git (subdir:
  packages/foundry-cdk)...`, checked out the pinned subdir, and stopped at the
  security scan (`Decision: BLOCKED — Blocked (community source + caution
  verdict, 5 findings)`; nothing installed). So `foundry agents add` can use the
  shorthand; it does not need the literal URL.
- The install directory name is the manifest `name` (`plugins_cmd_install.py:365`):
  `~/.hermes/plugins/foundry` and `~/.hermes/plugins/foundry-mcp`.
- Also accepted: `<url>#<subdir>` and `<url>.git/<subdir>` (`plugins_cmd.py:297-304`).

### 7. Can a plugin platform put its own keys on `MessageEvent.metadata`? — No (Hermes ≥ 0.22.1)

- Since Hermes commit `298a96d5` (2026-10-11; first tagged in Hermes v0.22.1, so also
  v0.23.0), native admission in `gateway/session_envelope.py::_native_metadata`
  admits non-empty event `metadata` only for the WhatsApp adapter's closed key
  set. Any other non-empty `metadata` makes the gateway refuse the whole event
  before a model turn: `Native admission refused: invalid_params (metadata)`.
  The gateway then sends a short refusal text, so the turn just ends. The agent
  still shows online (#653).
- The adapter therefore builds wake events with **empty** `metadata`. The wake and
  its turn stay in adapter state (`_active`, keyed by `source.chat_id`), and
  `_turn_for_event` resolves the turn from `event.source.chat_id`.
  `raw_message` carries the original Foundry notification.

### Resolve-then-install run (local repo)

`packages/foundry-hermes` is not on GitHub yet, so the SHA flow was exercised
against the local repository with a local WIP commit and a temporary
**lightweight** tag (deleted afterwards, never pushed). Real Foundry tags are
lightweight too: `git cat-file -t v0.21.1` → `commit`, and
`git ls-remote .git 'refs/tags/v0.21.1^{}' 'refs/tags/v0.21.1'`
returns only `d2136dc3…<40 hex> refs/tags/v0.21.1` (no `^{}` line).

```text
$ REPO=file:///home/felix/dev/Foundry TAG=v0.21.1-hermes-wip
$ SHA=$(git ls-remote "$REPO" "refs/tags/$TAG^{}" | cut -f1)        # -> '' (lightweight)
$ [ -n "$SHA" ] || SHA=$(git ls-remote "$REPO" "refs/tags/$TAG" | cut -f1)
SHA=35fd9a11…   # 40 hex chars; full SHA elided, no SHA is committed
$ hermes plugins install "$REPO#packages/foundry-hermes/foundry" --ref "$SHA" --enable --force
Cloning file:///home/felix/dev/Foundry (subdir: packages/foundry-hermes/foundry)...
✓ Installed  file:///home/felix/dev/Foundry#packages/foundry-hermes/foundry
             Location: /home/felix/.hermes/plugins/foundry
$ hermes plugins install "$REPO#packages/foundry-hermes/foundry-mcp" --ref "$SHA" --enable --force
Cloning file:///home/felix/dev/Foundry (subdir: packages/foundry-hermes/foundry-mcp)...
✓ Installed  file:///home/felix/dev/Foundry#packages/foundry-hermes/foundry-mcp
             Location: /home/felix/.hermes/plugins/foundry-mcp
✓ Plugin foundry-mcp enabled.
$ hermes plugins list --plain --no-bundled
enabled      git pinned@35fd9a11 0.21.1   foundry
enabled      git pinned@35fd9a11 0.21.1   foundry-mcp
$ git tag -d v0.21.1-hermes-wip
```

Unknown tag (fail closed, nothing installed):

```text
$ T=v9.9.9-missing; SHA=$(git ls-remote "$REPO" "refs/tags/$T^{}" | cut -f1)
$ [ -n "$SHA" ] || SHA=$(git ls-remote "$REPO" "refs/tags/$T" | cut -f1)
$ [ -n "$SHA" ] || echo "error: tag $T not found on $REPO; nothing installed"
error: tag v9.9.9-missing not found on file:///home/felix/dev/Foundry; nothing installed
```
