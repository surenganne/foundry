// cli/init/install-methods.mjs
// Per-agent plugin-surface install functions (descriptor.install hooks). Each
// takes a StepContext and returns a StepOutcome. Every command shape below was
// verified against the agent's REAL CLI `--help` (not LLM memory) — see the
// per-function VERIFIED notes. Agents whose install cannot be verified ship a
// guided message via `guided()` rather than a guessed command.
//
// All shell-outs go through ctx.run (default cli/init/run-command.mjs) so this
// unit-tests without executing anything. These functions write the plugin surface
// (and, per agent, the MCP-server config that references credentials by env-var —
// e.g. Codex's keyless [mcp_servers.foundry] bearer_token_env_var, Kiro's ${env:...}
// mcp.json) — but NEVER a literal API key/secret (those live in the credential sinks).

import { readFileSync, existsSync, readdirSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import { runCommand } from "./run-command.mjs";
import { binaryOnPath } from "./detect.mjs";
import { installFileTemplate } from "./file-template.mjs";
import { OUTCOME_ACTIONS } from "./contracts.mjs";
import { FOUNDRY_PLUGIN_ID, FOUNDRY_MARKETPLACE_NAME, FOUNDRY_MARKETPLACE_SOURCE } from "./foundry-plugin-consts.mjs";
import { writeCodexMcpServer, resolveFamilyConfigPath } from "./codex-mcp-config.mjs";
import { CODEX_FAMILY } from "../codex-family.mjs";
import { resolveCredentials } from "../credentials.mjs";

const STEP_ID = "plugin-install";
const { INSTALLED, REPAIRED, SKIPPED, FAILED, UNSUPPORTED } = OUTCOME_ACTIONS;

const out = (agentId, action, detail) => ({ stepId: STEP_ID, agentId, action, detail });

/** First non-empty line of a command result's stderr/stdout, trimmed short. */
function errText(r) {
  // Prefer the CLI's own "Error:"/"fatal:" line (and its wrapped continuation) over
  // a leading banner (e.g. a "Warning: ..." line on stdout before the real error).
  const lines = [r?.stderr, r?.stdout].map((s) => String(s ?? "").trim()).filter(Boolean).join("\n").split("\n");
  const at = lines.findIndex((l) => /^\s*(error|fatal)\b/i.test(l));
  const t = at >= 0
    ? lines.slice(at).map((l) => l.trim()).filter(Boolean).join(" ")
    : (r?.stderr || r?.error || r?.stdout || "").trim().split("\n")[0] || "unknown error";
  return t.length > 160 ? `${t.slice(0, 157)}…` : t;
}

/** Read the adapter's install state defensively. `extra` carries per-agent deps
 *  the state reader needs beyond `env` (e.g. dsh's chosen `profile`). */
function safeState(ctx, extra = {}) {
  try {
    return ctx.adapter?.readInstallState?.({ env: ctx.env, ...extra }) ?? {};
  } catch {
    return {};
  }
}

/** A non-empty trimmed string, or undefined. */
function nonEmpty(value) {
  return typeof value === "string" && value.trim() ? value.trim() : undefined;
}

function readTextSafe(path) {
  try {
    return readFileSync(path, "utf8");
  } catch {
    return null;
  }
}

function readJsonSafe(path) {
  try {
    return JSON.parse(readFileSync(path, "utf8"));
  } catch {
    return null;
  }
}

// ---------------------------------------------------------------------------
// Claude Code — VERIFIED LIVE against Claude Code 2.1.250:
//   `claude plugin marketplace add <url|path|repo>`
//   `claude plugin install <plugin@marketplace> -y`  (-y required when non-TTY)
//   `claude plugin update <plugin@marketplace> -y`
// State is read from ~/.claude/plugins/installed_plugins.json (read-only).
// ---------------------------------------------------------------------------
export function installClaude(ctx) {
  const run = ctx.run ?? runCommand;
  const env = ctx.env ?? process.env;
  const source = env.FOUNDRY_MARKETPLACE_SOURCE || FOUNDRY_MARKETPLACE_SOURCE;
  const state = safeState(ctx);
  if (state.pluginInstalled) {
    if (ctx.flags?.updateInstalled) {
      const r = run("claude", ["plugin", "update", FOUNDRY_PLUGIN_ID, "-y"], { env });
      if (!r.ok) return out("claude", FAILED, `claude plugin update failed: ${errText(r)}`);
      return out("claude", REPAIRED, `updated ${FOUNDRY_PLUGIN_ID} to latest via claude plugin update`);
    }
    return out("claude", SKIPPED, `already installed${state.version ? ` (v${state.version})` : ""}`);
  }
  if (!state.marketplaceRegistered) {
    const r = run("claude", ["plugin", "marketplace", "add", source], { env });
    if (!r.ok) return out("claude", FAILED, `claude plugin marketplace add failed: ${errText(r)}`);
  }
  const r2 = run("claude", ["plugin", "install", FOUNDRY_PLUGIN_ID, "-y"], { env });
  if (!r2.ok) return out("claude", FAILED, `claude plugin install failed: ${errText(r2)}`);
  return out("claude", state.marketplaceRegistered ? REPAIRED : INSTALLED, `installed ${FOUNDRY_PLUGIN_ID} via claude plugin CLI`);
}

// ---------------------------------------------------------------------------
// Codex — VERIFIED against codex-cli 0.146.1 / 0.150.1:
//   `codex plugin marketplace add <SOURCE>`   (SOURCE = local path | owner/repo[@ref] | Git URL)
//   `codex plugin marketplace upgrade [MARKETPLACE_NAME]`
//   `codex plugin add <PLUGIN@MARKETPLACE> --json`
// config.toml is backed up before the CLI mutates it.
//
// Codex is the ONE exception to this file's "plugin surface only" rule: `codex plugin add`
// does NOT write the native-MCP block (its marketplace `authentication: ON_INSTALL` is
// metadata only — verified codex-cli 0.150.1), so after the plugin install we write
// `[mcp_servers.foundry]` ourselves with a KEYLESS `bearer_token_env_var = "FOUNDRY_API_KEY"`
// (writeCodexMcpServer). Codex resolves that env var — which ~/.codex/.env populates — into
// the Authorization header at connect time, so the API key stays only in ~/.codex/.env and a
// daemon-woken Codex authenticates too. No secret is written into config.toml.
// ---------------------------------------------------------------------------
//
// TRAE CLI (traecli, a Codex fork) shares this implementation through its CODEX_FAMILY
// profile — VERIFIED against `traecli plugin --help` + live runs on traecli 0.209.1 with an
// isolated TRAE_HOME:
//   `traecli plugin marketplace add <SOURCE>`          (local path | owner/repo | Git URL)
//   `traecli plugin marketplace upgrade [MARKETPLACE]` (exit 1 "is not configured as a Git
//                                                       marketplace" for a local-path source)
//   `traecli plugin install <PLUGIN@MARKETPLACE> --yes` (re-run reinstalls into a fresh
//                                                       `<version>+reinstall…` cache dir)
// State lives in $TRAE_HOME|~/.trae/traecli.toml (`[marketplaces.foundry-plugins]`,
// `[plugins."foundry@foundry-plugins"]`) — the same keys Codex writes into config.toml.
// ---------------------------------------------------------------------------

/** Per-family plugin-install argv (the only command shape that differs between forks). */
const FAMILY_PLUGIN_INSTALL_ARGS = Object.freeze({
  codex: Object.freeze(["plugin", "add", FOUNDRY_PLUGIN_ID, "--json"]),
  trae: Object.freeze(["plugin", "install", FOUNDRY_PLUGIN_ID, "--yes"]),
});

// A local-path marketplace is read live from disk, so there is nothing to upgrade; traecli
// reports that as an error. Treat it as a no-op so a dev/local source still refreshes.
const LOCAL_MARKETPLACE_UPGRADE_RE = /not configured as a Git marketplace/i;

/**
 * Read a Codex-family install state from `$<homeEnv>|~/<homeDir>/<configFile>`.
 * @param {typeof CODEX_FAMILY.codex} profile
 * @param {{ env?: Record<string, string | undefined> }} [deps]
 */
export function readCodexFamilyInstallState(profile, { env = process.env } = {}) {
  const toml = readTextSafe(resolveFamilyConfigPath(env, profile)) || "";
  return {
    marketplaceRegistered: toml.includes(`[marketplaces.${FOUNDRY_MARKETPLACE_NAME}]`),
    pluginInstalled: toml.includes(`[plugins."${FOUNDRY_PLUGIN_ID}"]`),
  };
}

export function readCodexInstallState(deps = {}) {
  return readCodexFamilyInstallState(CODEX_FAMILY.codex, deps);
}

export function readTraeInstallState(deps = {}) {
  return readCodexFamilyInstallState(CODEX_FAMILY.trae, deps);
}

/**
 * Install / refresh the Foundry plugin for a Codex-family CLI, then write the keyless
 * `[mcp_servers.foundry]` block into its config. Returns the adapter outcome shape
 * `{ stepId, agentId, action, detail, codexMcpWritten }` (field name kept for compatibility;
 * it means "family MCP block written").
 * @param {typeof CODEX_FAMILY.codex} profile
 * @param {object} ctx StepContext
 */
export function installCodexFamily(profile, ctx) {
  const run = ctx.run ?? runCommand;
  const env = ctx.env ?? process.env;
  const agentId = profile.agentType;
  const bin = profile.binaries.posix[0];
  const configPath = resolveFamilyConfigPath(env, profile);
  const configName = profile.configFile;
  const installArgs = FAMILY_PLUGIN_INSTALL_ARGS[agentId];
  if (!installArgs) throw new Error(`no plugin install command for ${agentId}`);
  const installCmd = `${bin} ${installArgs.slice(0, 2).join(" ")}`;
  // Both forks accept owner/repo; allow an override, else the canonical repo slug.
  const source = env[profile.marketplaceSourceEnv] || "Foundry";
  const state = safeState(ctx);
  const writeMcp = ctx.writeCodexMcpServer ?? writeCodexMcpServer;
  const resolveCreds = ctx.resolveCredentials ?? resolveCredentials;
  // URL for the [mcp_servers.foundry] block. Prefer the explicit flag/env; otherwise fall
  // back to the credential resolver, which reads the URL from ~/.foundry/daemon.json
  // (agents[0]) — that covers the interactive path where the operator typed the URL at a
  // prompt (credential-seed, order 10, already wrote it there before this step runs).
  let foundryUrl = nonEmpty(ctx.flags?.url) ?? nonEmpty(env.FOUNDRY_URL);
  if (!foundryUrl && !ctx.flags?.pluginOnly) {
    try {
      foundryUrl = nonEmpty(resolveCreds(ctx.flags ?? {}, { env }).url);
    } catch {
      foundryUrl = undefined; // no complete credentials resolved — ensureMcp() skips with a note
    }
  }

  // Ensure the native-MCP block is present + normalized to the keyless bearer_token_env_var
  // form. Idempotent; runs on both fresh install and re-run. Never writes a secret. A missing
  // URL is a non-fatal skip (the plugin surface is still installed). Returns a note suffix.
  let codexMcpWritten = false;
  const familyOut = (action, detail) => ({ ...out(agentId, action, detail), codexMcpWritten });
  const ensureMcp = () => {
    if (ctx.flags?.pluginOnly) return ""; // Upgrade preserves existing connection settings.
    if (!foundryUrl) {
      return " (skipped [mcp_servers.foundry]: no Foundry URL — pass --url or set FOUNDRY_URL)";
    }
    try {
      writeMcp({ configPath, url: foundryUrl });
      codexMcpWritten = true;
      return ' and wrote [mcp_servers.foundry] (bearer_token_env_var="FOUNDRY_API_KEY")';
    } catch {
      return ` (WARNING: could not write [mcp_servers.foundry]; check ${configName} permissions and retry)`;
    }
  };
  const addMarketplace = () => {
    const r = run(bin, ["plugin", "marketplace", "add", source], { env });
    return r.ok ? null : out(agentId, FAILED, `${bin} plugin marketplace add failed: ${errText(r)}`);
  };
  const installPlugin = () => {
    const r = run(bin, [...installArgs], { env });
    return r.ok ? null : out(agentId, FAILED, `${installCmd} failed: ${errText(r)}`);
  };

  if (state.pluginInstalled) {
    ctx.backup?.(configPath); // back up before we normalize the MCP block
    if (ctx.flags?.updateInstalled) {
      if (!state.marketplaceRegistered) {
        const fail = addMarketplace();
        if (fail) return fail;
      }
      const ru = run(bin, ["plugin", "marketplace", "upgrade", FOUNDRY_MARKETPLACE_NAME], { env });
      if (!ru.ok && !(agentId === "trae" && LOCAL_MARKETPLACE_UPGRADE_RE.test(`${ru.stderr ?? ""}\n${ru.stdout ?? ""}`))) {
        return out(agentId, FAILED, `${bin} plugin marketplace upgrade failed: ${errText(ru)}`);
      }
      const fail = installPlugin();
      if (fail) return fail;
      return familyOut(
        REPAIRED,
        `refreshed ${FOUNDRY_MARKETPLACE_NAME} and reinstalled ${FOUNDRY_PLUGIN_ID}${ensureMcp()}`,
      );
    }
    return familyOut(SKIPPED, `already installed (${configName})${ensureMcp()}`);
  }

  ctx.backup?.(configPath); // back up before the CLI edits it
  if (!state.marketplaceRegistered) {
    const fail = addMarketplace();
    if (fail) return fail;
  }
  const fail = installPlugin();
  if (fail) return fail;
  return familyOut(
    state.marketplaceRegistered ? REPAIRED : INSTALLED,
    `installed ${FOUNDRY_PLUGIN_ID} via ${bin} plugin CLI${ensureMcp()}`,
  );
}

export function installCodex(ctx) {
  return installCodexFamily(CODEX_FAMILY.codex, ctx);
}

export function installTrae(ctx) {
  return installCodexFamily(CODEX_FAMILY.trae, ctx);
}

// ---------------------------------------------------------------------------
// opencode — VERIFIED LIVE against opencode 1.14.33:
//   `opencode plugin <module>`  ("install plugin and update config")
//   `--global` targets the user config; `--force` replaces an existing version.
// module name "opencode-foundry" from web/public/install-opencode.sh. opencode.json
// is backed up before the CLI mutates it.
// ---------------------------------------------------------------------------
const OPENCODE_PLUGIN_MODULE = "opencode-foundry";

export function readOpencodeInstallState({ env = process.env } = {}) {
  const home = env.HOME || homedir();
  const dir = env.OPENCODE_CONFIG_DIR || join(home, ".config", "opencode");
  const cfg = readJsonSafe(join(dir, "opencode.json"));
  const plugins = Array.isArray(cfg?.plugin) ? cfg.plugin : [];
  return {
    marketplaceRegistered: false, // opencode has no marketplace concept
    pluginInstalled: plugins.some((p) => typeof p === "string" && p.includes(OPENCODE_PLUGIN_MODULE)),
  };
}

export function installOpencode(ctx) {
  const run = ctx.run ?? runCommand;
  const env = ctx.env ?? process.env;
  const home = env.HOME || homedir();
  const dir = env.OPENCODE_CONFIG_DIR || join(home, ".config", "opencode");
  const state = safeState(ctx);
  if (state.pluginInstalled && !ctx.flags?.updateInstalled) {
    return out("opencode", SKIPPED, "already in opencode.json plugin list");
  }

  ctx.backup?.(join(dir, "opencode.json")); // back up before the CLI edits it
  // `-g` writes the GLOBAL ~/.config/opencode/opencode.json (the same file
  // readOpencodeInstallState checks); without it opencode installs project-local
  // (cwd), which would defeat idempotency for a machine-wide `foundry agents add`.
  const args = ["plugin", OPENCODE_PLUGIN_MODULE, "-g"];
  if (state.pluginInstalled) args.push("--force");
  const r = run("opencode", args, { env });
  if (!r.ok) return out("opencode", FAILED, `opencode plugin install failed: ${errText(r)}`);
  return state.pluginInstalled
    ? out("opencode", REPAIRED, `updated ${OPENCODE_PLUGIN_MODULE} to latest via opencode plugin -g --force`)
    : out("opencode", INSTALLED, `installed ${OPENCODE_PLUGIN_MODULE} via opencode plugin -g`);
}

// ---------------------------------------------------------------------------
// dsh (DeepSeek Harness) — VERIFIED against docs/CONNECT_DSH.md (dsh 0.1.0-rc.7):
//   `dsh plugin --profile <name> add @foundry/dsh -w`   (-w MANDATORY:
//   a dsh profile is a pnpm workspace root; pnpm refuses to add a dependency to a
//   workspace root without it).
// Prereq: `pnpm` on PATH — dsh delegates package management to pnpm. This configures
// only the INTERACTIVE dsh profile; it NEVER touches the daemon-managed composition
// (cli/dsh-spawner.mjs). The `--profile <name>` is resolved from an explicit flag/env
// or a TTY prompt — NEVER guessed. dsh's profile-store enumeration is NOT verifiable
// on this build host (no dsh CLI present), so we DEGRADE to prompt-for-name rather
// than hardcode a guessed `dsh profile list` subcommand; wire the real enumeration
// once a dsh CLI is available. Credentials are handled elsewhere ($DSH_HOME/.env via
// the credential flow) — this installer writes no secret.
// ---------------------------------------------------------------------------
const DSH_BUNDLE = "@foundry/dsh";

export function readDshInstallState({ env = process.env, profile } = {}) {
  // Best-effort, per-profile idempotency probe. A dsh profile is a pnpm workspace
  // root under $DSH_HOME (docs/CONNECT_DSH.md); a profile that has added the bundle
  // records it in that root's package.json. Before an interactive profile has
  // been chosen, inspect the live profiles/<name> store so runInit can include
  // dsh in its one invocation-wide installed-plugin refresh decision.
  const home = env.HOME || homedir();
  const dshHome = env.DSH_HOME || join(home, ".dsh");
  let candidates;
  if (profile) {
    candidates = [
      join(dshHome, "profiles", profile, "package.json"),
      join(dshHome, profile, "package.json"),
    ];
  } else {
    try {
      candidates = readdirSync(join(dshHome, "profiles"), { withFileTypes: true })
        .filter((entry) => entry.isDirectory())
        .map((entry) => join(dshHome, "profiles", entry.name, "package.json"));
    } catch {
      candidates = [];
    }
  }
  const packagePath = candidates.find((path) => {
    const pkg = readJsonSafe(path);
    const deps = { ...(pkg?.dependencies ?? {}), ...(pkg?.devDependencies ?? {}) };
    return Object.prototype.hasOwnProperty.call(deps, DSH_BUNDLE);
  });
  return {
    marketplaceRegistered: false, // dsh has no marketplace concept
    pluginInstalled: !!packagePath,
    packagePath: packagePath ?? (profile ? candidates[0] : undefined),
  };
}

/** Resolve the dsh profile: explicit flag/env pre-fill, else a TTY name prompt.
 *  Returns the profile name, or null when none can be resolved without guessing. */
async function resolveDshProfile(ctx) {
  const env = ctx.env ?? process.env;
  const flags = ctx.flags ?? {};
  const io = ctx.io ?? {};
  // 1. Explicit: --dsh-profile flag or FOUNDRY_DSH_PROFILE env pre-fill.
  const explicit = nonEmpty(flags.dshProfile) ?? nonEmpty(env.FOUNDRY_DSH_PROFILE);
  if (explicit) return explicit;
  // 2. Interactive: prompt for the profile NAME on a TTY (no enumeration — see header).
  if (io.isTTY && typeof io.ask === "function") {
    return nonEmpty(await io.ask("dsh profile to add the Foundry bundle to (name): ")) ?? null;
  }
  // 3. No explicit profile and no TTY to ask → caller fails (never guess a profile).
  return null;
}

export async function installDsh(ctx) {
  const run = ctx.run ?? runCommand;
  const env = ctx.env ?? process.env;

  // Precheck: pnpm on PATH. Probe via PATH (NOT `run`) so a missing pnpm returns
  // FAILED with ZERO commands executed. Injectable for unit tests.
  const hasBinary = ctx.binaryOnPath ?? binaryOnPath;
  if (!hasBinary(["pnpm"], { env })) {
    return out("dsh", FAILED, "pnpm not found on PATH — dsh delegates package management to pnpm; install pnpm and re-run");
  }

  // Profile resolution — NEVER guess (a wrong profile mutates the wrong workspace).
  const profile = await resolveDshProfile(ctx);
  if (!profile) {
    return out("dsh", FAILED, "no dsh profile resolved — pass --dsh-profile <name> or set FOUNDRY_DSH_PROFILE (a TTY prompts); never a guessed profile");
  }

  // Idempotency: skip when the chosen profile already carries the bundle.
  const state = safeState(ctx, { profile });
  if (state.pluginInstalled && !ctx.flags?.updateInstalled) {
    return out("dsh", SKIPPED, `already installed in dsh profile '${profile}'`);
  }
  if (state.pluginInstalled) ctx.backup?.(state.packagePath);

  const r = run("dsh", ["plugin", "--profile", profile, "add", DSH_BUNDLE, "-w"], { env });
  if (!r.ok) return out("dsh", FAILED, `dsh plugin add failed: ${errText(r)}`);
  return state.pluginInstalled
    ? out("dsh", REPAIRED, `updated ${DSH_BUNDLE} to latest in dsh profile '${profile}'`)
    : out("dsh", INSTALLED, `installed ${DSH_BUNDLE} into dsh profile '${profile}'`);
}

// ---------------------------------------------------------------------------
// Kiro — NATIVE FILE-TEMPLATE install (Kiro has NO plugin CLI). Its "plugin" is a
// set of loose files under .kiro/ (what web/public/install-kiro.sh drops). We
// re-implement that drop cross-platform in pure JS (no bash/curl), downloading
// the assets from the connected Foundry instance via file-template.mjs.
//
// The .kiro/ layout is mirrored verbatim from install-kiro.sh (the VERIFIED
// reference): KIRO_DIR = ~/.kiro (global) unless env.KIRO_DIR overrides it;
// skills/agents/steering/hooks + __FOUNDRY_BIN__ substitution + a `foundry` server
// merged (non-destructively) into settings/mcp.json with the key kept as a
// ${env:...} reference. "Installed" = skills + agents/foundry.json + the foundry
// mcp server all present; a re-run repairs only the missing delta.
// ---------------------------------------------------------------------------
/** True when <skillsDir> holds at least one <name>/SKILL.md (manifest-agnostic so
 *  it stays correct in the stripped npm package where the manifest isn't bundled). */
function kiroSkillsPopulated(skillsDir) {
  try {
    return readdirSync(skillsDir).some((name) => existsSync(join(skillsDir, name, "SKILL.md")));
  } catch {
    return false;
  }
}

export function readKiroInstallState({ env = process.env } = {}) {
  const home = env.HOME || homedir();
  const kiroDir = env.KIRO_DIR || join(home, ".kiro");
  const agentPresent = existsSync(join(kiroDir, "agents", "foundry.json"));
  const mcp = readJsonSafe(join(kiroDir, "settings", "mcp.json"));
  const mcpServerPresent = !!(mcp && typeof mcp === "object" && mcp.mcpServers && mcp.mcpServers.foundry);
  const skillsPresent = kiroSkillsPopulated(join(kiroDir, "skills"));
  return {
    marketplaceRegistered: false, // kiro has no marketplace concept — it's a file drop
    pluginInstalled: skillsPresent && agentPresent && mcpServerPresent,
    skillsPresent,
    agentPresent,
    mcpServerPresent,
  };
}

export async function installKiro(ctx) {
  const env = ctx.env ?? process.env;
  const home = env.HOME || homedir();
  const kiroDir = env.KIRO_DIR || join(home, ".kiro");
  // foundry agents add already holds the connection URL (flag/env); the .kiro/ template
  // is downloaded from that instance, so a missing URL is a hard failure.
  const foundryUrl = nonEmpty(ctx.flags?.url) ?? nonEmpty(env.FOUNDRY_URL);

  const state = safeState(ctx);
  if (state.pluginInstalled && !ctx.flags?.updateInstalled) {
    return out("kiro", SKIPPED, `already installed (${kiroDir})`);
  }

  if (!foundryUrl) {
    return out("kiro", FAILED, "no Foundry URL — pass --url or set FOUNDRY_URL so the .kiro/ template can be downloaded from the connected instance");
  }

  // Any foundry-* asset already present ⇒ this is a delta repair, not a fresh drop.
  const repairing = !!(state.pluginInstalled || state.skillsPresent || state.agentPresent || state.mcpServerPresent);
  try {
    const res = await installFileTemplate({
      foundryUrl,
      kiroDir,
      fetchImpl: ctx.fetch,
      backup: ctx.backup,
      platform: ctx.platform,
      log: ctx.io?.log,
      preserveExistingFoundry: ctx.flags?.pluginOnly === true,
    });
    return out(
      "kiro",
      repairing ? REPAIRED : INSTALLED,
      `${repairing ? "repaired" : "installed"} the .kiro/ template (${res.skills} skills, ${res.reviewerAgents} reviewer agents, ${res.hookScripts} hooks) → ${kiroDir}; merged the foundry server into settings/mcp.json`,
    );
  } catch (err) {
    return out("kiro", FAILED, err?.message ?? String(err));
  }
}

// ---------------------------------------------------------------------------
// Guided (not automated) — the fallback mechanism for an agent that has no
// verified native install path: surface a precise next step instead of running
// an unverified command (the "no guessed command" rule). NO agent currently
// ships as guided — claude / codex / opencode / kiro / dsh all
// have real installers. `guided()` is kept as the mechanism for a future agent added
// before its install command is verified.
// ---------------------------------------------------------------------------
export function guided(agentId, detail) {
  // Tag the returned function so adapters.mjs can tell a GUIDED (unsupported)
  // install apart from a real automated one — both are `typeof === "function"`,
  // but only a real installer sets `supported: true`. Without this marker every
  // guided agent would report supported:true (the pre-existing latent bug).
  const fn = () => out(agentId, UNSUPPORTED, detail);
  fn.guided = true;
  return fn;
}

// No agents are currently guided; kept as the stable export the adapter registry
// and tests reference. A future not-yet-verified agent adds its message here.
export const GUIDED_MESSAGES = {};
