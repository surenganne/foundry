# Connect OpenCode to Foundry

This guide walks through connecting the [OpenCode CLI](https://opencode.ai) to a running Foundry instance via the community-maintained [`opencode-foundry`](https://www.npmjs.com/package/opencode-foundry) plugin. The plugin ships Foundry MCP tools, reviewer hooks, and the Foundry skill library into OpenCode through OpenCode's native plugin mechanism.

> **Tip:** The in-app setup wizard at **Settings → Setup Guide → Open setup guide** walks you through the same steps interactively, including API-key creation. Use this doc if you prefer a reference you can read end-to-end or automate.

## Prerequisites

- Foundry instance running and reachable (e.g. `http://localhost:8637` or a deployed URL)
- `opencode` CLI installed (see [opencode.ai/docs](https://opencode.ai/docs/))
- A Foundry **API Key** (create one in the Web UI under **Settings → Agents → Create API Key**). Keys start with `fnd_`.

## Step 1: Export environment variables

```bash
export FOUNDRY_URL="http://localhost:8637"
export FOUNDRY_API_KEY="fnd_your_api_key"
```

> Add these to `~/.bashrc` or `~/.zshrc` so OpenCode can read them on startup. The `opencode-foundry` plugin reads `process.env.FOUNDRY_URL` (or `FOUNDRY_BASE_URL`) and `process.env.FOUNDRY_API_KEY` during plugin initialization.
>
> **Note on URL format:** `FOUNDRY_URL` should be the **root URL** of your Foundry instance (e.g. `https://foundry.example.com`), without the `/api/mcp` suffix. The plugin appends the MCP path internally.

## Step 2: Enable the Foundry plugin

Run `foundry agents add`:

```bash
foundry agents add --agents opencode
```

`foundry agents add` reads `FOUNDRY_URL` / `FOUNDRY_API_KEY` from your environment (Step 1). It is idempotent and safe to re-run. It will:

1. Verify `opencode` is installed (warns if not, but still writes the config).
2. Idempotently add `"opencode-foundry"` to the `plugin` array in `~/.config/opencode/opencode.json`. Existing plugin entries are preserved.
3. Back up the original config to `opencode.json.foundry-bak` (only on first modification).
4. Seed your Foundry credentials once into `~/.foundry/daemon.json`.

**What `foundry agents add` does NOT do:**

- It does **not** write to `~/.bashrc` / `~/.zshrc`. You are responsible for exporting `FOUNDRY_URL` and `FOUNDRY_API_KEY` yourself before launching `opencode`.
- It does **not** vendor the plugin package into the repo. OpenCode fetches `opencode-foundry` from npm via Bun (cache lives at `~/.cache/opencode/packages/opencode-foundry@latest/`).

> Don't have the `foundry` CLI yet? Run it from a Foundry checkout with `node cli/foundry.mjs` (do not `npm install -g foundry`: that npm package is unrelated), then run `foundry agents add --agents opencode`.

### Manual alternative

If you prefer to edit the config by hand, add this to `~/.config/opencode/opencode.json`:

```json
{
  "$schema": "https://opencode.ai/config.json",
  "plugin": ["opencode-foundry"]
}
```

Merge `"opencode-foundry"` into any existing `plugin` array instead of replacing it.

## Step 3: Verify the connection

Launch OpenCode:

```bash
opencode
```

On first launch Bun will fetch `opencode-foundry` from npm (this adds a few seconds the first time). Then ask the agent:

```
check in to foundry
```

The plugin will call `foundry_checkin()` via its MCP client and the agent will report back with your identity, permissions, and recent activity. The Foundry workflow skills (`foundry`, `foundry-develop`, `foundry-proposal`, `foundry-review`, `foundry-yolo`, etc.) are automatically registered under OpenCode.

## Troubleshooting

- **Plugin not loaded.** Clear the package cache and restart OpenCode:
  ```bash
  rm -rf ~/.cache/opencode/packages/opencode-foundry@latest
  ```
  OpenCode will re-fetch the latest version from npm on next launch.

- **Environment variables not taking effect.** Confirm you launched OpenCode from a shell where `FOUNDRY_URL` and `FOUNDRY_API_KEY` are exported. Run `env | grep FOUNDRY_` in the shell to verify. Re-source your shell rc file if needed (`source ~/.zshrc`).

- **`check in` not responding.** Double-check `FOUNDRY_API_KEY` for typos or trailing whitespace. If the plugin still fails to load on startup, try upgrading OpenCode (`opencode upgrade`). The `opencode-foundry` plugin depends on a recent `@opencode-ai/plugin` SDK version.

- **`401 Unauthorized`.** API key wrong or revoked. Recreate under Settings → Agents, then update `FOUNDRY_API_KEY` in your shell rc and restart OpenCode.

- **Need to roll back?** `foundry agents add` saved your original config to `~/.config/opencode/opencode.json.foundry-bak`. Restore with:
  ```bash
  mv ~/.config/opencode/opencode.json.foundry-bak ~/.config/opencode/opencode.json
  ```

## Advanced: use a config file instead of env

If you prefer not to touch your shell rc, `opencode-foundry` also reads from `~/.config/opencode/foundry.json`:

```json
{
  "foundryUrl": "https://foundry.example.com",
  "apiKey": "fnd_your_api_key"
}
```

Environment variables take precedence over file values when both are set. The file approach is useful for shared dev containers or when you want to keep secrets out of `~/.zshrc`. Make sure to `chmod 600 ~/.config/opencode/foundry.json` since it contains your API key.

## Next

- Workflow overview: tell the OpenCode agent `load the foundry skill`
- Project-level install: write the same `plugin` array into `./opencode.json` at the project root. OpenCode loads per-project configs on top of the global one.
- To connect Claude Code instead, see [CONNECT_CLAUDE_CODE.md](CONNECT_CLAUDE_CODE.md)
- To connect Codex, see [CONNECT_CODEX.md](CONNECT_CODEX.md)
- For any other MCP-capable agent (Cursor, Continue, custom, etc.), see [CONNECT_OTHER_AGENTS.md](CONNECT_OTHER_AGENTS.md)
