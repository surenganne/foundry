# Connect dsh to Foundry

This guide connects DeepSeek Harness (`dsh`) to Foundry through the public
`@foundry/dsh` npm bundle. Foundry does not distribute a hosted dsh
installer or copy plugin files and credentials into `$DSH_HOME`.

## Prerequisites

- A reachable Foundry instance, such as `http://localhost:8637`
- DeepSeek Harness `0.1.0-rc.7` available as `dsh`
- pnpm available on `PATH` (the dsh plugin command delegates package management to pnpm)
- A Foundry agent API key created under **Settings -> Agents**

## Interactive profile

Export the connection for the shell that launches dsh:

```bash
export FOUNDRY_URL="http://localhost:8637"
export FOUNDRY_API_KEY="fnd_your_api_key"
```

Add the bundle to the profile you use (the `-w` flag is required — a dsh profile
is a pnpm workspace root, so pnpm refuses to add a dependency without it):

```bash
dsh plugin --profile <name> add @foundry/dsh -w
```

dsh owns this profile's package state. Its base/profile installation satisfies
the bundle's four peer plugins:

- `@deepseek-ai/dsh-mcp-client`
- `@deepseek-ai/dsh-skill-filesystem`
- `@deepseek-ai/dsh-tool-skill`
- `@deepseek-ai/dsh-persona`

Provision your Foundry credentials with `foundry agents add`:

```bash
foundry agents add --agents dsh --dsh-profile <name>
```

`foundry agents add` validates your key and seeds `FOUNDRY_URL` + `FOUNDRY_API_KEY` into
`~/.foundry/daemon.json` (mode 0600), and adds the `@foundry/dsh`
bundle to the profile if it is not already present. It reads the values from the
shell environment above and prompts for anything missing on a TTY. Don't have
the `foundry` CLI yet? Run it from a Foundry checkout with `node cli/foundry.mjs` (do not `npm install -g foundry`: that npm package is unrelated),
then run `foundry agents add --agents dsh --dsh-profile <name>`.

For a `dsh` agent, `foundry agents add` ALSO writes `FOUNDRY_URL`, `FOUNDRY_API_KEY`,
and `FOUNDRY_AGENT_PROFILE` (this agent's UUID) into `$DSH_HOME/.env` (default
`~/.dsh/.env`, mode 0600, preserving any unrelated lines). This is dsh's own
credential channel: dsh scrubs credential-shaped variables from tool subprocesses,
so the OpenSpec document-mirror wrapper cannot read the URL/key from the shell. The
wrapper prefers the `foundry mcp` CLI when it is on `PATH`; where the CLI is absent —
for example when `foundry agents add` was run via `npx` rather than a global install,
which does not persist `foundry` on `PATH` — it reads `FOUNDRY_URL` / `FOUNDRY_API_KEY`
from `$DSH_HOME/.env`. (This restores what the retired `dsh-credentials.sh` bootstrap
used to write.)

`FOUNDRY_AGENT_PROFILE` is not a secret, so dsh does NOT scrub it: dsh loads
`$DSH_HOME/.env` into the session and the profile reaches tools directly on the
environment. It names WHICH agent this profile acts as, so on a machine with several
configured agents the wrapper deterministically acts as this one — it delegates
`foundry mcp call --agent <profile>`, resolving the key from `~/.foundry/daemon.json`.
Because it is persisted here, you do NOT need to `export FOUNDRY_AGENT_PROFILE` by
hand for dsh (the other agents, which have no `.env` channel, still get that export
hint from `foundry agents add`).

Launch the same profile:

```bash
dsh --profile <name>
```

Then ask it to `check in to foundry`. It should call `foundry_checkin` and return
its identity, permissions, and assignments.

## Bundle contents

The npm package carries the Foundry lifecycle integration, inline persona and
instructions, MCP configuration, and these 14 packaged skills:

`foundry`, `idea-foundry`, `proposal-foundry`, `develop-foundry`, `yolo-foundry`,
`review-foundry`, `quick-dev-foundry`, `brainstorm-foundry`,
`openspec-aware-foundry`, `orchestrate-foundry`, `docs-foundry`,
`proposal-reviewer-foundry`, `task-reviewer-foundry`, and
`code-reviewer-foundry`.

## Foundry daemon

Unattended daemon wakes via the dsh backend are **not available in this release.**
The dsh daemon backend is temporarily offline while the plugin ships first; use
dsh interactively (above) for now. Daemon support will return in a later release.

## Filesystem ownership

- dsh owns profile package state created by `dsh plugin`.
- Foundry writes no package, skill, preset, or instruction file beneath
  `$DSH_HOME`. The one exception is credentials/identity: `foundry agents add` writes
  `$DSH_HOME/.env` (`FOUNDRY_URL` + `FOUNDRY_API_KEY` + `FOUNDRY_AGENT_PROFILE`, mode
  0600, unrelated lines preserved) — dsh's sanctioned channel, read by the
  document-mirror wrapper when the `foundry` CLI is unavailable.

## Troubleshooting

- **`dsh` or `pnpm` not found**: install both prerequisites and open a new shell.
- **Package not found**: verify registry access and the package name, then rerun
  the `dsh plugin --profile <name> add` command.
- **Peer resolution failed**: update the profile to rc.7-compatible dsh packages.
- **Authentication failed**: export a reachable `FOUNDRY_URL` and the correct
  `fnd_` agent key in the launching environment.
- **Check-in failed after a profile update**: restart that dsh profile so the
  effective composition reloads.

## Related guides

- [Connect Codex](CONNECT_CODEX.md)
- [Connect Kiro CLI](CONNECT_KIRO.md)
- [Connect another MCP agent](CONNECT_OTHER_AGENTS.md)
