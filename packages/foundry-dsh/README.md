# @foundry/dsh

Native DeepSeek Harness bundle for Foundry MCP access, lifecycle automation, prompt behavior, and the 14 Foundry AI-DLC skills.

## Install

DeepSeek Harness `0.1.2-rc.1` and pnpm are required. The peer ranges are lenient (`>=0.1.2-rc.1`, no upper bound) — foundry-dsh relies only on stable dsh APIs across the 0.1.x line, so it tracks current + future **stable** dsh without a re-pin. Note: because dsh currently ships only prereleases, a bare `>=` range cannot (per semver) match a *higher* prerelease tuple (e.g. `0.1.3-alpha.1`); running against such a prerelease runtime may surface an unmet-peer warning even though the plugin still works. Add the bundle to a profile (`-w` is required — a dsh profile is a pnpm workspace root):

```sh
export FOUNDRY_URL="https://foundry.example.com"
export FOUNDRY_API_KEY="fnd_..."
dsh plugin --profile web add @foundry/dsh -w
```

The profile's dsh base installation supplies the four peer plugins declared by this package. Foundry writes no package/skill/preset/instruction files beneath `$DSH_HOME`; the sole exception is credentials — `foundry agents add` writes `$DSH_HOME/.env` (see below).

Then provision your Foundry credentials with `foundry agents add`:

```sh
foundry agents add --agents dsh --dsh-profile <name>
```

`foundry agents add` validates your key and seeds `FOUNDRY_URL` / `FOUNDRY_API_KEY` into `~/.foundry/daemon.json` (mode 0600). For a `dsh` agent it ALSO writes the same pair into `$DSH_HOME/.env` (default `~/.dsh/.env`, mode 0600, preserving any unrelated lines) — dsh's own credential channel. The OpenSpec document-mirror wrapper prefers the `foundry mcp` CLI (which reads the daemon.json credentials); where the CLI is unavailable (e.g. the `npx` init path, which does not persist `foundry` on `PATH`) it reads `FOUNDRY_URL` / `FOUNDRY_API_KEY` from that `$DSH_HOME/.env` — dsh scrubs credential-shaped variables from tool subprocesses, so the shell is not a reliable source. This `$DSH_HOME/.env` write restores what the now-retired `dsh-credentials.sh` bootstrap used to do (that script is now a stub that redirects to `foundry agents add`). The Foundry daemon injects per-agent credentials separately.

## Configuration

The `foundry-dsh-lifecycle` row accepts optional `url` and `apiKey` values. Non-empty explicit values win independently; omitted values fall back to `FOUNDRY_URL` and `FOUNDRY_API_KEY`. Credentials must not be committed to profile patches.

The bundle contains the lifecycle runtime, `cordis.patch.yml`, and the complete package-local `skills/` tree. It does not install a named agent preset or copy files into dsh-owned directories.
