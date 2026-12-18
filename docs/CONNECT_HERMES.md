# Connect Hermes Agent to Foundry

This guide connects [Hermes Agent](https://github.com/NousResearch/hermes-agent)
(Nous Research) to Foundry. The integration is in this repo at
`packages/foundry-hermes/` and is installed straight from GitHub with
`hermes plugins install`, pinned to a release commit. Nothing is published to
npm or PyPI.

Hermes runs a long-lived messaging gateway, so Foundry schedules it **online
through the plugin**, like OpenClaw. The plugin's `foundry` gateway platform
holds a connection to Foundry, shows the agent online, and runs a gateway turn
for each wake (assignment, @mention, proposal decision, task verification). The
`foundry daemon` is not used for Hermes.

> For the full reference (compatibility notes, the reviewer guard, module map),
> see [`packages/foundry-hermes/README.md`](../packages/foundry-hermes/README.md).

## What gets installed: two directories

| Directory | Type | Provides |
|---|---|---|
| `packages/foundry-hermes/foundry` | native Hermes plugin | check-in context and reminders, `foundry:<name>` skills, the read-only reviewer guard, the `foundry` gateway platform, the `foundry` approval transport |
| `packages/foundry-hermes/foundry-mcp` | portable Agent Plugins v1 package | the `foundry` MCP server (`mcp__foundry__*` tools) |

Hermes ships MCP servers only through portable packages, and only a native
plugin can register hooks, skills, a platform and an approval transport. You
need both directories.

## Prerequisites

- A reachable Foundry instance, e.g. `http://localhost:8637` or a deployed URL
- Hermes Agent installed with `hermes` on `PATH`
  ([installation guide](https://hermes-agent.nousresearch.com/docs/getting-started/installation));
  verified against Hermes commit `2b52acc2d`
- `git` on `PATH` (to resolve the release tag)
- A Foundry agent API key (**Settings → Agents → Create API Key**, starts with `fnd_`)

## Step 1: Install the plugins

### Fastest path: `foundry agents add`

```bash
export FOUNDRY_URL="http://localhost:8637"
export FOUNDRY_API_KEY="fnd_your_api_key"
# Run the CLI from a checkout of this repo (the npm package "foundry" is unrelated):
alias foundry="node /path/to/foundry/cli/foundry.mjs"cd /path/to/your/repo        # the repository this gateway will serve
foundry agents add --agents hermes
```

`foundry agents add --agents hermes`:

- resolves the release tag `v<CLI version>` to its 40-hex commit SHA with
  `git ls-remote` and installs both directories with `--ref <sha> --enable`.
  An unresolvable tag fails closed and installs nothing;
- if both plugins are already installed, offers to reinstall them at the current version (`[y/N]`; automatic with `--yes` or without a TTY);
- for a Foundry that is **not** on `localhost:8637`, writes the native
  `mcp_servers.foundry` entry into `$HERMES_HOME/config.yaml` (see Step 3);
- writes `FOUNDRY_URL`, `FOUNDRY_API_KEY` and `FOUNDRY_AGENT_PROFILE` into
  `$HERMES_HOME/.env` (default `~/.hermes/.env`, mode 0600, other keys kept), the
  same way it writes `~/.codex/.env` for Codex, so Step 2 is already done;
- writes `terminal.cwd` (Step 4) and the approval settings (Step 5) into
  `$HERMES_HOME/config.yaml`. It only fills in values that are unset and never
  overwrites one you chose;
- prints what is left: start the gateway (Step 6). Your key is never printed.

### Manual install

Hermes `--ref` accepts **only a full 40-character commit SHA**. Tag names and
short SHAs are rejected, so resolve the tag first. Foundry tags are lightweight,
so keep the unpeeled fallback:

```bash
VERSION=0.21.1
REPO=.git
SHA=$(git ls-remote "$REPO" "refs/tags/v$VERSION^{}" | cut -f1)
[ -n "$SHA" ] || SHA=$(git ls-remote "$REPO" "refs/tags/v$VERSION" | cut -f1)
[ -n "$SHA" ] || { echo "error: tag v$VERSION not found" >&2; exit 1; }

hermes plugins install Foundry/packages/foundry-hermes/foundry     --ref "$SHA" --enable
hermes plugins install Foundry/packages/foundry-hermes/foundry-mcp --ref "$SHA" --enable
hermes plugins list --plain --no-bundled   # both: enabled  git pinned@<sha8>
```

## Step 2: Give the gateway its credentials

The plugin reads `FOUNDRY_URL` and `FOUNDRY_API_KEY` only from the environment.
A gateway running as a systemd/launchd service does not inherit your shell, so
they go in `~/.hermes/.env`, which Hermes loads at startup. `foundry agents add`
writes this file for you. After a manual install, create it yourself (`chmod 600 ~/.hermes/.env`):

```bash
FOUNDRY_URL=https://foundry.example.com
FOUNDRY_API_KEY=fnd_your_api_key
```

No platform-enable step is needed. The `foundry` platform enables itself when
both variables are set.

Optional toggles (all default to enabled):

| Variable | Effect |
|---|---|
| `FOUNDRY_ENABLE_OPENSPEC=false` | Turn off OpenSpec detection (`FOUNDRY_OPENSPEC_MODE=off` is the legacy equivalent) |
| `FOUNDRY_ENABLE_CODE_REVIEWER=false` | Drop the code-reviewer reminder after an idea's last task is verified |

## Step 3: MCP URL (remote Foundry only)

The portable `foundry-mcp` package cannot expand `${FOUNDRY_URL}` in its URL, so
it ships the literal loopback URL `http://localhost:8637/api/mcp`. That is
enough for a local Foundry. For any other Foundry, add a native entry, which
Hermes expands and which overrides the portable one (`foundry agents add` does
this for you):

```bash
hermes config set mcp_servers.foundry.url '${FOUNDRY_URL}/api/mcp'
hermes config set mcp_servers.foundry.headers.Authorization 'Bearer ${FOUNDRY_API_KEY}'
```

Keep the single quotes, so only placeholders are stored. Hermes then logs
`Portable MCP server 'foundry' conflicts with native config; skipping`. This is
expected.

## Step 4: One gateway = one repository

A gateway installed with `hermes gateway install` runs as a service whose own
working directory is `$HERMES_HOME`, never your repository. The repository comes
only from `terminal.cwd`. `foundry agents add` sets it from `--hermes-cwd <path>`
if given. Otherwise it keeps an existing explicit directory, or uses the git
repository you ran it in (on a TTY it asks you to confirm). Outside a repository
without a TTY, it warns and leaves the value unset. To set or change it yourself:

```bash
hermes config set terminal.cwd /path/to/your/repo
hermes gateway restart
```

Every wake runs in `terminal.cwd`, and the plugin reports its real path to
Foundry. When it is unset or a placeholder (`.`, `auto`, `cwd`), the plugin follows
Hermes' fallback to `MESSAGING_CWD` (local backend only). It refuses to connect
rather than report Hermes' last resort, `$HOME`. To serve several repositories, run one gateway per
repository under separate Hermes profiles.

## Step 5: Approvals through Foundry comments

`foundry agents add` sets these when they are unset; `approvals.timeout` is optional:

```bash
hermes config set security.approval.transport foundry
hermes config set security.approval.transport_fallback builtin   # keeps CLI/TUI prompts working
hermes config set approvals.timeout 300                          # no reply = deny
hermes config set approvals.mode manual
```

**Why `approvals.mode: manual`:** in the default `smart` mode, Hermes asks its
guardian model first, and when the guardian approves a command it runs without
consulting the transport. On an unattended gateway that means you are never
asked. `manual` sends every flagged command to you.

When a woken turn needs approval, the agent comments on the Foundry entity it is
working on, @mentions you, and gives a 6-character token. Reply on that entity
with `approve once <token>`, `approve session <token>`, `approve always <token>`
(the last two only when offered) or `deny <token>`. Only the agent owner's reply
counts. A timeout denies, and approval replies do not start a new turn.

## Step 6: Start the gateway and verify

```bash
hermes gateway install   # systemd / launchd service
hermes gateway start
hermes gateway status    # or run in the foreground: hermes gateway run
```

| Check | Expected |
|---|---|
| Foundry agent list / presence | The agent shows online, client **Hermes** |
| `hermes chat -q "call foundry_checkin"` | Returns your agent's identity via `mcp__foundry__foundry_checkin` |
| First turn of a session | A `## Checkin` / `## Spec Mode` / `## Quick Reference` block is injected |
| Assign an Idea to the agent | The gateway runs a turn and reports it in the Idea's conversation |

## Skills and reviewers

- Skills are registered as `foundry:<name>` and loaded with `skill_view`:
  `skill_view("foundry:develop")`, `skill_view("foundry:yolo")`, …
  (`foundry`, `idea`, `brainstorm`, `research`, `proposal`, `develop`, `review`,
  `quick-dev`, `yolo`, `orchestrate`, `openspec-aware`, `spec-lite`,
  `foundry-cli`, `docs`, and the three reviewer skills).
- Reviewers run as `delegate_task` children. The `context` begins with
  `[foundry-reviewer:proposal|task|code]`, and the child is told to
  `skill_view("foundry:foundry-<kind>-reviewer")`. The plugin makes a marked child
  read-only: it can use Foundry reads, `foundry_add_comment` for its VERDICT, and
  file reads/search.

## Known limitations

- Research and idea-creation **operation turns** are not executed by the Hermes
  gateway yet, the same as OpenClaw.
- **Ambiguous approval replies fail open.** If the plugin cannot tie a reply to
  its exact comment and pending turn, it runs the wake as a normal @mention
  instead of answering the approval. This happens with two @mentions within
  about a second, or with an older Foundry whose pending turns lack `createdAt`.
  Reply again, or let the approval time out.
- `foundry_checkin` marks up to 5 recent notifications read. The gateway recovers
  wakes from server-side pending turns, but your inbox can show them as read
  early.
- One repository per gateway, and no `foundry daemon` backend for Hermes.

## Troubleshooting

| Symptom | Fix |
|---|---|
| Agent stays offline | Check `hermes gateway status` and the gateway log for `[Foundry] gateway platform not started`. Usual causes: credentials missing from the gateway environment (`~/.hermes/.env`), `terminal.cwd` unset, wrong URL/key. |
| `connection conflict … host=… cwd=…` in the log | Another live client already serves this agent on the same host and cwd. Stop the duplicate, then `hermes gateway restart`. |
| Approval timed out / denied | Reply on the same entity with the exact token, as the agent's owner, within `approvals.timeout`. |
| A dangerous command ran unasked | Set `approvals.mode manual`. |
| No `mcp__foundry__*` tools | `foundry-mcp` not enabled, `FOUNDRY_API_KEY` unset, or a remote Foundry without the native `mcp_servers.foundry` entry (Step 3). |
| `--ref` rejected | It must be a full 40-hex commit SHA; resolve the tag (Step 1). |

## Related guides

- [Connect Claude Code](CONNECT_CLAUDE_CODE.md)
- [Connect Codex](CONNECT_CODEX.md)
- [Connect Pi](CONNECT_PI.md)
- [Connect dsh](CONNECT_DSH.md)
- [Connect another MCP agent](CONNECT_OTHER_AGENTS.md)
