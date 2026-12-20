---
name: plugin-maintenance
description: Guide for modifying the Foundry plugin (Claude Code, Codex/TRAE CLI, Kiro, and dsh ports), updating skill documentation, and releasing new plugin versions.
metadata:
  author: foundry
  version: "0.0.1"
  category: development
---

# Foundry Plugin & Skill Maintenance

How to modify the Foundry plugin, update skill documentation, and release new versions. **Four plugin packages** are maintained in parallel — Claude Code, Codex, Kiro, and dsh (DeepSeek Harness) — plus the standalone skill surface. That is **five skill surfaces total**; when you change skill content, sweep all five (see [Skill Content Changes — Five Surfaces](#skill-content-changes--five-surfaces)).

**TRAE CLI is not a fifth package.** TRAE CLI (`traecli`, a Codex fork) installs the **Codex package** `plugins/foundry/` unchanged: it reads `.agents/plugins/marketplace.json` and `.codex-plugin/plugin.json`. TRAE has no separate skill copy, version sequence, or installer. The one package serves **two runtimes**, so every Codex-package change must keep working under both. See [Codex/TRAE plugin hooks](#codex-plugin-hooks-pluginsfoundryhooks).

## File Structure

```
.claude-plugin/
  marketplace.json              ← Claude Code marketplace registry (version here)

web/public/foundry-plugin/           ← Claude Code plugin package
  .claude-plugin/
    plugin.json                 ← Plugin metadata (version here)
  hooks.json                    ← Hook definitions (SubagentStart, etc.)
  bin/                          ← Hook scripts (bash) — stateful via API state-get/set
  skills/
    foundry/SKILL.md             ← Core skill
    develop/ idea/ proposal/ quick-dev/ review/ yolo/SKILL.md
  agents/                       ← Reviewer agents as .md (Claude Code style)
    proposal-reviewer.md
    task-reviewer.md

plugins/foundry/                 ← Codex plugin package (separate from Claude Code); also installed by TRAE CLI
  .codex-plugin/
    plugin.json                 ← Plugin metadata (version here; shared by Codex + TRAE)
  hooks.json                    ← NEVER change the command strings (forces users to re-trust hooks)
  hooks/                        ← Hook scripts (bash) — intentionally stateless, shared by both runtimes
    on-session-start.sh
    on-post-submit-proposal.sh
    on-post-submit-for-verify.sh
    on-post-verify-task.sh
    hook-runtime.sh             ← Codex-vs-TRAE runtime detection + tool_response UUID parsing
    foundry-mcp-call.sh          ← MCP helper (has hardcoded clientInfo version)
    hook-output.sh
  skills/
    foundry/SKILL.md             ← Codex port — mentions $skill syntax, ~/.codex/config.toml
    develop/ idea/ proposal/ quick-dev/ review/ yolo/SKILL.md
    foundry-proposal-reviewer/SKILL.md  ← Reviewers as skills in Codex (no agents/)
    foundry-task-reviewer/SKILL.md

web/public/kiro-plugin/             ← Kiro CLI plugin (loose .kiro/ template tree + install script)
  .kiro/
    settings/mcp.json           ← Foundry remote MCP server (${env:FOUNDRY_API_KEY} bearer, disabled:false)
    skills/foundry-*/SKILL.md    ← the foundry-PREFIXED skills (no bare names — global-install distinctiveness)
    agents/foundry.json          ← main agent (.json — Kiro CLI, NOT .md); hosts all hooks via __FOUNDRY_BIN__ placeholder
    agents/foundry.md            ← main-agent system-prompt sidecar (file://./foundry.md)
    agents/foundry-*-reviewer.json  ← 3 read-only reviewer subagents (tools:["read","@foundry"])
    steering/foundry.md          ← platform overview + AI-DLC context (folds in the `foundry` overview skill)
  bin/                          ← Hook scripts (bash, 3.2-safe) + foundry-api.sh + test-syntax.sh
                                  installer copies these into <KIRO_DIR>/foundry-bin/ and resolves __FOUNDRY_BIN__
(web/public/install-kiro.sh)        ← deprecation stub → redirects to `foundry agents add`; the .kiro/ tree is installed by cli/init/file-template.mjs (asset list: web/public/kiro-plugin/manifest.txt)

packages/foundry-dsh/            ← DeepSeek Harness (dsh) plugin — published npm bundle @foundry/dsh
  package.json                  ← npm package + dsh bundle patch (version here; tracks the APP version, e.g. 0.16.3)
  src/index.ts                  ← Cordis plugin apply(): injects skills/persona/MCP wrapper; daemon-backend gate
  cordis.patch.yml              ← dsh composition patch shipped in the bundle
  bin/foundry-mcp-call.mjs       ← Node MCP-over-HTTP helper (clientInfo.version auto-read from package.json — no manual bump)
  skills/
    foundry/SKILL.md             ← Core overview (dsh HAS a foundry/ overview, unlike Kiro)
    <stage>-foundry/SKILL.md     ← 13 stage/reviewer skills, `-foundry` SUFFIX (brainstorm/develop/idea/
                                  proposal/quick-dev/review/yolo/docs/orchestrate/openspec-aware/
                                  code-reviewer/proposal-reviewer/task-reviewer)

web/public/skill/                   ← Standalone skill (any MCP-compatible agent)
  foundry/SKILL.md               ← Same structure, softer language, IDE-agnostic
  proposal-foundry/SKILL.md
  quick-dev-foundry/SKILL.md
```

### Plugin key differences

| Aspect | Claude Code | Codex | Kiro CLI |
|--------|-------------|-------|----------|
| Skill invocation | `/foundry:develop` | `$develop` | `/foundry-develop` |
| Tool names | `foundry_<tool>` | `foundry_<tool>` | `foundry_<tool>` / `@foundry` matcher |
| MCP config | `.mcp.json` | `~/.codex/config.toml` | `~/.kiro/settings/mcp.json` |
| Session lifecycle | SubagentStart/Stop hooks | Manual/stateless | `agentSpawn`/`stop` hooks |
| Reviewers | `agents/*.md` via Task | Skills mounted in `spawn_agent` | Native JSON subagents |
| User interaction | `AskUserQuestion` | Plain text | Plain text |
| OpenSpec detection | SessionStart hook | SessionStart hook | `agentSpawn` hook |
| Runtime/hooks | Stateful bash hooks | Stateless bash hooks | Bash 3.2 hooks in `foundry.json` |
| Task execution | Agent Teams waves | `spawn_agent` | Kiro subagents |
| Install | Marketplace | `install-codex.sh` | `install-kiro.sh` |

**TRAE CLI runtime of the Codex package.** Same column as Codex, except for these differences:
- MCP config lives in `~/.trae/traecli.toml` (or `$TRAE_HOME`).
- Sub-agents/reviewers are spawned with the `Agent` tool, not `spawn_agent`.
- Skill routing uses `${PLUGIN_ROOT}/skills/<name>/SKILL.md`.
- Plugin hooks run only after the user trusts them in traecli.
- Hook processes do **not** receive `TRAE_HOME`. The only runtime marker is `PLUGIN_ROOT` resolving under `${TRAE_HOME:-$HOME/.trae}/plugins/`; `FOUNDRY_HOOK_RUNTIME=trae|codex` overrides it.
- `tool_response` may arrive as a JSON-encoded string.
- Install is `foundry agents add --agents trae`, which runs `traecli plugin marketplace add` + `traecli plugin install foundry@foundry-plugins --yes`. traecli has no npm plugin source.

When porting a change between plugins, preserve these intentional differences. Don't add state files to the Codex plugin, don't use `$`-prefix outside Codex, and preserve Kiro's `foundry-` skill prefix, `@foundry/<tool>` matchers, and `__FOUNDRY_BIN__` placeholder.

**dsh (DeepSeek Harness)** is a published npm bundle (`@foundry/dsh`) added to a dsh profile via `dsh plugin --profile <name> add -w`. It is Cordis-based: `src/index.ts`'s `apply()` injects the `-foundry`-suffixed skills, persona, and a Node MCP wrapper. Skills use the `-foundry` **suffix** (like standalone) but it keeps a `foundry/SKILL.md` overview. Its version tracks the **app version** (0.16.3+), NOT the 0.9.x skill sequence. The dsh **daemon backend** (`cli/dsh-spawner.mjs` / `dsh-managed-config.mjs`) is currently **de-listed / offline** — kept dormant, not advertised; do NOT re-add it to the daemon install menu, CLI `--agent` help, or `DAEMON.md` / `MCP_TOOLS.md` without bringing the backend back online.

## When to Update What

"All four plugin skills" = Claude Code + Codex + Kiro + dsh. "All five surfaces" additionally includes standalone `web/public/skill/`. Note the Kiro surface has **no `foundry/SKILL.md`** — its overview lives in `steering/foundry.md`, and its stage skills are `foundry-`prefixed; dsh keeps a `foundry/SKILL.md` overview and uses `-foundry`-**suffixed** stage skills.

| Change | Files to update |
|--------|----------------|
| New MCP tool added | `src/mcp/tools/*.ts` + `docs/MCP_TOOLS.md` + all four plugin overviews (Kiro: `steering/foundry.md`) + standalone overview |
| MCP tool description changed | `src/mcp/tools/*.ts` only (skill docs reference tool names, not descriptions) |
| Skill content / wording (e.g. AC now required) | The matching stage skill in **all five surfaces** |
| New workflow step | All four plugin stage skills + standalone equivalent |
| New Idea/Task status | All four plugin overviews + standalone overview + locale messages |
| New execution rule | All four plugin overviews + standalone overview (softer wording) |
| Permission model change | All four plugin overviews + affected stage skills + runtime checks where applicable |
| Hook script change (Claude Code) | `web/public/foundry-plugin/bin/*.sh` + `hooks.json` if new hook. **Never copy hook changes blindly into `plugins/foundry/hooks/`** — Codex hooks are intentionally stateless and lack subagent events.  |
| Hook script change (Codex / TRAE) | `plugins/foundry/hooks/*.sh` — four hooks (session-start, post-submit-proposal, post-submit-for-verify, post-verify-task), **shared by Codex and TRAE**. Put runtime-specific wording behind `hook-runtime.sh`, never in a forked copy. Keep `hooks.json` command strings unchanged. Run `plugins/foundry/hooks/tests/test-shared-hooks.sh` (both runtimes) and `web/public/foundry-plugin/bin/tests/test-on-post-verify-task.sh`. If bumping plugin version, also update the hardcoded `clientInfo.version` in `foundry-mcp-call.sh`. |
| Any plugin change | Bump version in every file for that package (see Version Bump Checklist) |

## Version Bump Checklist

Every time **any** plugin package changes, bump the version in **all** of that package's locations. There are two version sequences in play:

- **Skill-frontmatter sequence** — shared by corresponding `SKILL.md` files across the four plugin ports. When the same skill content ships to multiple plugins, bump them together.
- **Per-package plugin sequences** — Claude Code + Codex share one (`marketplace.json` / both `plugin.json`, currently `0.9.x`). These are independent files — edit each.

### Claude Code plugin — bump together
1. `.claude-plugin/marketplace.json` — `"version": "X.Y.Z"`
2. `web/public/foundry-plugin/.claude-plugin/plugin.json` — `"version": "X.Y.Z"`
3. Every skill under `web/public/foundry-plugin/skills/*/SKILL.md` — `metadata.version: "X.Y.Z"` (all skills, including `quick-dev/`, now use the standard nested `metadata:` block)

### Codex plugin — bump together
4. `plugins/foundry/.codex-plugin/plugin.json` — `"version": "X.Y.Z"`
5. Every skill under `plugins/foundry/skills/*/SKILL.md` — `metadata.version: "X.Y.Z"` (all skills, including `quick-dev/`, now use the standard nested `metadata:` block). **Don't forget the two reviewer skills**: `foundry-proposal-reviewer/SKILL.md` and `foundry-task-reviewer/SKILL.md`.
6. `plugins/foundry/hooks/foundry-mcp-call.sh` — hardcoded `clientInfo.version` string in the JSON-RPC `initialize` payload

### Kiro plugin — bump together
Kiro has **no plugin.json / marketplace registry** (it reads loose `.kiro/` files), so the only versioned files are the skill frontmatters.
10. Every skill under `web/public/kiro-plugin/.kiro/skills/foundry-*/SKILL.md` — `metadata.version: "X.Y.Z"` on the shared skill sequence (all `foundry-*` skills). The `agents/*.json` and `steering/foundry.md` carry **no** version field — nothing to edit there.
11. `web/public/kiro-plugin/bin/foundry-api.sh` — hardcoded `clientInfo.version` string in the JSON-RPC `initialize` payload (same as the Codex `foundry-mcp-call.sh` helper).

### dsh (DeepSeek Harness) plugin — bump together
dsh tracks the **app version** (currently `0.16.3`), NOT the 0.9.x skill sequence.
16. `packages/foundry-dsh/package.json` — `"version": "X.Y.Z"` (the published `@foundry/dsh` bundle).
17. Every skill under `packages/foundry-dsh/skills/*/SKILL.md` — `metadata.version: "X.Y.Z"` (the `foundry/` overview + all `-foundry`-suffixed stage/reviewer skills).
   - **Do NOT** hardcode a version in `bin/foundry-mcp-call.mjs` — its `clientInfo.version` is auto-read from `package.json`, so it never drifts.

### Coordinated npm release identity

When cutting an application release, the public npm packages (CLI and dsh) are one
lockstep release unit. Set the same `X.Y.Z` in:

1. `cli/package.json` (`foundry`);
2. `packages/foundry-dsh/package.json`
   (`@foundry/dsh`).

Publishing GitHub Release `vX.Y.Z` triggers
`.github/workflows/publish-npm.yml`. The workflow completes both package
build/pack contracts before any upload, then publishes CLI → dsh. The older interactive package publish scripts are maintenance tools,
not the CI release entry point.

For both npm package settings, Trusted Publisher must use the exact
workflow filename `publish-npm.yml` in the matching GitHub repository. Leave
the npm Environment field blank while the workflow job has no `environment`;
if an Environment is introduced, configure the exact same case-sensitive name
on npm and on the workflow job. Keep `id-token: write`, do not add
`NPM_TOKEN`, `NODE_AUTH_TOKEN`, or a setup-node token placeholder, and do not
disable npm's automatic provenance. A zero exit status from `npm publish`
completes the upload and is recorded as `accepted-by-npm`. Registry visibility
and provenance metadata can lag behind acceptance; the workflow does not poll
them or use them to gate subsequent packages.

For partial publication, repair the external problem and choose **Re-run jobs**
on the same failed Actions run. Do not create a replacement Release/version.
The rerun skips exact versions already confirmed in npm and resumes in fixed
order. A failed registry lookup is not a skip and must stop the run; the job
summary identifies `failed` and `not-attempted` packages for diagnosis.

### Standalone skills — independent versioning
15. `web/public/skill/*/SKILL.md` — bump only the standalone skills that changed, using their own version sequence.

Quick way to check all versions:
```bash
grep -rn '"version"\|^  version:\|^version:\|clientInfo' \
  .claude-plugin/marketplace.json \
  web/public/foundry-plugin/.claude-plugin/plugin.json \
  web/public/foundry-plugin/skills/*/SKILL.md \
  plugins/foundry/.codex-plugin/plugin.json \
  plugins/foundry/skills/*/SKILL.md \
  plugins/foundry/hooks/foundry-mcp-call.sh \
  web/public/kiro-plugin/.kiro/skills/*/SKILL.md \
  web/public/kiro-plugin/bin/foundry-api.sh \
  packages/foundry-dsh/package.json \
  packages/foundry-dsh/skills/*/SKILL.md \
  web/public/skill/*/SKILL.md
```

Users update via:
```bash
/plugin update foundry@foundry-plugins           # Claude Code
codex plugin update foundry@foundry-plugins      # Codex
traecli plugin marketplace upgrade foundry-plugins && traecli plugin install foundry@foundry-plugins --yes   # TRAE CLI (or: foundry upgrade --plugins)
# Kiro: re-run `foundry agents add --agents kiro` (idempotent; installs the .kiro/ tree via the file-template installer)
```

## Skill Content Changes — Five Surfaces

Foundry skill content lives in **five parallel surfaces**. A content change must sweep all five:

1. `web/public/foundry-plugin/skills/<skill>/SKILL.md` — Claude Code
2. `plugins/foundry/skills/<skill>/SKILL.md` — Codex
3. `web/public/kiro-plugin/.kiro/skills/foundry-<skill>/SKILL.md` — Kiro (note the `foundry-` **prefix**; the overview lives in `steering/foundry.md`, not a `foundry/SKILL.md`)
4. `packages/foundry-dsh/skills/<skill>-foundry/SKILL.md` — dsh (note the `-foundry` **suffix**; keeps a `foundry/SKILL.md` overview)
5. `web/public/skill/<skill>-foundry/SKILL.md` — standalone (note the `-foundry` suffix and flatter set)

**Sweep command** — find every occurrence before editing so nothing is missed:
```bash
grep -rniE "<your-search-term>" \
  web/public/foundry-plugin/skills/ plugins/foundry/skills/ \
  web/public/kiro-plugin/.kiro/skills/ packages/foundry-dsh/skills/ \
  web/public/skill/
```

Then bump the relevant version sequences (shared skill frontmatter across plugin surfaces 1–3, independent standalone version for #5, and per-package versions as needed).

## Porting Changes Between Plugins

Whenever you change content in one plugin, mirror it into the other plugin surfaces unless the difference is intentional. Typical workflow:

1. Make the change in `web/public/foundry-plugin/skills/<skill>/SKILL.md`
2. Diff-check the counterparts:
   - `diff web/public/foundry-plugin/skills/<skill>/SKILL.md plugins/foundry/skills/<skill>/SKILL.md`
3. Apply the same semantic change to every port, but **preserve** intentional phrasing:
   - **Codex**: `.mcp.json` → `~/.codex/config.toml`, `Task tool` → `spawn_agent`, `/foundry:X` → `$X`, "sessions auto-managed" → "sessions are optional / stateless port". These skills are also read by TRAE CLI. Where an instruction names the sub-agent tool, add a short TRAE note (`Agent` tool) rather than forking the skill.
   - **Kiro**: `foundry-` skill prefix, native JSON subagents, `@foundry` tools, and hook-driven context
4. Bump all affected plugins' versions (all files in the Version Bump Checklist)
5. For the Codex plugin, also verify `foundry-mcp-call.sh` `clientInfo.version` matches

## Plugin vs Standalone Skill: Tone Differences

The plugin skill targets Claude Code specifically. The standalone skill targets any MCP-compatible agent (Cursor, Kiro, etc.).

| Aspect | Plugin (`web/public/foundry-plugin/skills/`) | Standalone (`web/public/skill/`) |
|--------|----------------------------------------|------------------------------|
| AskUserQuestion | "ALWAYS use... NEVER display as text" | "prefer your IDE's interactive prompt if available" |
| Session management | "Do NOT create sessions — plugin handles it" | "Create or reopen a session before starting work" |
| Skip elaboration | "you MUST ask the user for permission first" | "confirm with the user first" |
| Hook references | References specific hooks (SubagentStart, etc.) | No hook references |

**Rule of thumb**: Plugin version uses MUST/NEVER/ALWAYS. Standalone version uses "prefer", "confirm", "consider".

## Adding a New MCP Tool — Full Checklist

1. Implement in `src/mcp/tools/*.ts` (pm.ts, public.ts, etc.)
2. Add to `docs/MCP_TOOLS.md`
3. Update permission tables and tool lists in all five overview surfaces:
   - `web/public/foundry-plugin/skills/foundry/SKILL.md`
   - `plugins/foundry/skills/foundry/SKILL.md`
   - `web/public/kiro-plugin/.kiro/steering/foundry.md` (Kiro has no `foundry/SKILL.md` — the overview is the steering doc)
   - `packages/foundry-dsh/skills/foundry/SKILL.md`
   - `web/public/skill/foundry/SKILL.md`
4. If it changes a stage workflow, update the matching stage skill in all five locations.
5. Bump every affected plugin's versions (see Version Bump Checklist)
6. Run `npx tsc --noEmit` to verify

## Modifying Hook Scripts

### Claude Code plugin hooks (`web/public/foundry-plugin/bin/`)
- `on-session-start.sh` — SessionStart hook (caches `agent_permissions` via `"$API" state-set`)
- `on-user-prompt.sh` — UserPromptSubmit hook
- `on-subagent-start.sh` — SubagentStart hook
- `on-subagent-stop.sh` — SubagentStop hook (reads `agent_permissions` via `state-get`)
- `on-teammate-idle.sh` — TeammateIdle hook
- `on-pre-enter-plan.sh`, `on-pre-exit-plan.sh` — Plan mode hooks
- `on-task-completed.sh` — TaskCompleted hook
- `on-post-submit-proposal.sh`, `on-post-submit-for-verify.sh` — PostToolUse reviewer reminders

### Codex plugin hooks (`plugins/foundry/hooks/`)
These scripts are shared by the Codex and TRAE CLI runtimes. There are no per-runtime copies or dispatcher.
- `on-session-start.sh` — SessionStart hook (stateless; no caching)
- `on-post-submit-proposal.sh` — PostToolUse for `foundry_pm_submit_proposal`
- `on-post-submit-for-verify.sh` — PostToolUse for `foundry_submit_for_verify`
- `on-post-verify-task.sh` — PostToolUse for `foundry_admin_verify_task` (archive / completion-report / code-review reminders)
- `hook-runtime.sh` — sourced helper. It detects the runtime (Codex default; TRAE when `PLUGIN_ROOT` is under the TRAE plugins dir) and extracts UUIDs from object or string `tool_response`. Use it for any wording that must differ (banner, `spawn_agent` vs `Agent`).
- `foundry-mcp-call.sh` — shared MCP-over-HTTP helper (bump `clientInfo.version` on release)
- `hook-output.sh` — stdout-formatting helper

Rules for these hooks:
- Never change `hooks.json` command strings: every user would have to re-trust the hooks.
- MCP list calls must use `pageSize` ≤ 100 (the server maximum). A larger value fails, and the hook exits silently.
- Codex `spawn_agent` skill items need a `name`.
- Escape backticks inside unquoted heredocs.

**Codex has no SubagentStart/Stop events** — do not try to port lifecycle hooks from the Claude Code plugin. Instead, session management is documented as a main-agent responsibility in `plugins/foundry/skills/develop/SKILL.md` and `$yolo`.

### Kiro plugin hooks (`web/public/kiro-plugin/bin/`)

Kiro hooks are bash (Bash-3.2 rules apply) but declared **inside `agents/foundry.json`** (Kiro has no standalone `hooks.json`), and each hook's STDOUT is added to the agent context as **plain text** (there is no `additionalContext` JSON envelope like Claude Code). Scripts:

- `on-agent-spawn.sh` — `agentSpawn` hook: `foundry_checkin` → startup context (owner/permissions/idea-tracker). "Not configured" if Foundry env is unset; never aborts the spawn.
- `on-stop.sh` — `stop` hook: best-effort session heartbeat/checkout; never blocks the turn.
- `on-post-submit-proposal.sh` / `on-post-submit-for-verify.sh` / `on-post-verify-task.sh` — `postToolUse` hooks matched to `@foundry/foundry_pm_submit_proposal` / `@foundry/foundry_submit_for_verify` / `@foundry/foundry_admin_verify_task`; emit a nudge to spawn the matching reviewer subagent. Exit 0 with no output if no parseable UUID.
- `foundry-api.sh` — the reused MCP-over-HTTP wrapper (bump the hardcoded `clientInfo.version` on release, like Codex's `foundry-mcp-call.sh`). Hook scripts reference it via a path relative to their own location, never a hard-coded repo path.
- `test-syntax.sh` — Bash-3.2 parse + mock-event smoke test harness.

Hook `command` strings in the repo `foundry.json` use the `__FOUNDRY_BIN__` placeholder; `web/public/install-kiro.sh` copies `bin/*.sh` into `<KIRO_DIR>/foundry-bin/`, `chmod +x`, and substitutes `__FOUNDRY_BIN__` with that absolute path. **Never commit a concrete machine path in the repo copy** — only the installed copy is concretized.

**CRITICAL: All hook scripts MUST be compatible with Bash 3.2.** macOS ships with `/bin/bash` 3.2 (due to GPL licensing) and Claude Code + Codex + Kiro all use it to execute hooks. Do NOT use Bash 4+ features:

| Bash 4+ (FORBIDDEN) | Bash 3.2 alternative |
|---------------------|---------------------|
| `${VAR,,}` (lowercase) | `$(printf '%s' "$VAR" \| tr '[:upper:]' '[:lower:]')` |
| `${VAR^^}` (uppercase) | `$(printf '%s' "$VAR" \| tr '[:lower:]' '[:upper:]')` |
| `declare -A` (associative arrays) | Use separate variables or `jq` |
| `readarray` / `mapfile` | `while IFS= read -r line` loop |
| `\|&` (pipe stderr) | `2>&1 \|` |
| `&>>` (append both) | `>> file 2>&1` |

After modifying:
1. Run `/bin/bash web/public/foundry-plugin/bin/test-syntax.sh` (Claude Code + Codex hooks) and `/bin/bash web/public/kiro-plugin/bin/test-syntax.sh` (Kiro hooks) on macOS to verify Bash 3.2 compatibility
2. Test locally: `claude --plugin-dir web/public/foundry-plugin` (Claude Code), install via `codex plugin install` and reload (Codex), for TRAE use an isolated `TRAE_HOME` under `~/.cache` (not `/tmp`; traecli refuses helper binaries there) with `traecli plugin marketplace add "$PWD"` + `traecli plugin install foundry@foundry-plugins --yes`, re-installing after each edit (TRAE CLI), or re-run `install-kiro.sh` (Kiro)
3. Bump plugin version for whichever packages changed (all affected packages)
4. Users must restart the affected agent after updating (Kiro: re-run the installer)

## Testing Plugin Changes

```bash
# Claude Code — load plugin locally (no install needed)
claude --plugin-dir web/public/foundry-plugin
# Or update installed plugin
/plugin update foundry@foundry-plugins
# Verify plugin loaded
/plugin list

# Kiro — dry-run the installer into a throwaway HOME, then assert the tree
HOME=$(mktemp -d) FOUNDRY_URL=https://example.com FOUNDRY_API_KEY=cho_test \
  bash web/public/install-kiro.sh < /dev/null
# verify hook scripts parse under Bash 3.2
bash web/public/kiro-plugin/bin/test-syntax.sh

# dsh — typecheck + lint + unit tests + published-bundle validation
cd packages/foundry-dsh && pnpm run typecheck && pnpm run lint && pnpm test && pnpm run check:package

```
