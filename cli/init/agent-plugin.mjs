// cli/init/agent-plugin.mjs
// One portable Foundry plugin (skills) for the agents that have a native plugin system but are
// otherwise only wired through MCP: Cursor, Antigravity, Devin and Qoder. The bundle carries one
// manifest per agent next to a shared skills/ directory; no secret is written into it (the MCP
// entry and key stay in each agent's own 0600 config, see ide-mcp-install.mjs).
//
//   <dir>/.cursor-plugin/plugin.json        Cursor
//   <dir>/.antigravity-plugin/plugin.json   Antigravity
//   <dir>/.claude-plugin/plugin.json        Devin and Qoder (both load this layout)
//   <dir>/skills/<name>/SKILL.md            shared
//
// Assets come from the connected instance (like the Kiro template): the skill list is
// web/public/agent-plugin/manifest.txt, each SKILL.md is the one the Claude Code plugin already serves.

import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, join } from "node:path";
import { runCommand } from "./run-command.mjs";
import { parseManifest } from "./file-template.mjs";

const PLUGIN_NAME = "foundry";
const MANIFEST_DIRS = [".cursor-plugin", ".antigravity-plugin", ".claude-plugin"];

function cliVersion() {
  try {
    return JSON.parse(readFileSync(new URL("../package.json", import.meta.url), "utf8")).version ?? "0.0.0";
  } catch {
    return "0.0.0";
  }
}

export function pluginManifest(version = cliVersion()) {
  return {
    name: PLUGIN_NAME,
    displayName: "Foundry",
    description:
      "Foundry AI-DLC skills: idea elaboration, proposals, task development and review for human + agent collaboration.",
    version,
    author: { name: "Foundry" },
  };
}

function assetBase(foundryUrl) {
  const raw = typeof foundryUrl === "string" ? foundryUrl.trim() : "";
  if (!/^https?:\/\//i.test(raw)) throw new Error("no Foundry URL (http/https) — pass --url or set FOUNDRY_URL");
  return raw.replace(/\/+$/, "").replace(/\/api\/mcp$/i, "").replace(/\/+$/, "");
}

/** Where each agent's bundle lives. Cursor loads ~/.cursor/plugins/local/* directly; the others are
 *  installed from a bundle under ~/.foundry/plugins. */
export function agentPluginDir(agentId, env = process.env) {
  const home = env.HOME || env.USERPROFILE || homedir();
  if (agentId === "cursor") return join(env.CURSOR_CONFIG_DIR || join(home, ".cursor"), "plugins", "local", PLUGIN_NAME);
  return join(env.FOUNDRY_HOME || join(home, ".foundry"), "plugins", PLUGIN_NAME);
}

export function agentPluginPresent(agentId, env = process.env) {
  return existsSync(join(agentPluginDir(agentId, env), MANIFEST_DIRS[2], "plugin.json"));
}

/** Download every asset first, then write: a failed download leaves the disk untouched. */
export async function writeAgentPlugin({ foundryUrl, dir, fetchImpl }) {
  const base = assetBase(foundryUrl);
  const doFetch = fetchImpl ?? globalThis.fetch;
  async function get(path) {
    const url = `${base}/${path}`;
    let res;
    try {
      res = await doFetch(url);
    } catch (err) {
      throw new Error(`failed to download ${url}: ${err?.message ?? String(err)}`);
    }
    if (!res?.ok) throw new Error(`failed to download ${url} (HTTP ${res?.status ?? "?"})`);
    return res.text();
  }
  const { skills } = parseManifest(await get("agent-plugin/manifest.txt"));
  if (skills.length === 0) throw new Error(`${base}/agent-plugin/manifest.txt lists no skills`);
  const files = new Map();
  for (const s of skills) files.set(join(dir, "skills", s, "SKILL.md"), await get(`foundry-plugin/skills/${s}/SKILL.md`));
  const manifest = `${JSON.stringify(pluginManifest(), null, 2)}\n`;
  for (const m of MANIFEST_DIRS) files.set(join(dir, m, "plugin.json"), manifest);
  for (const [path, text] of files) {
    mkdirSync(dirname(path), { recursive: true });
    writeFileSync(path, text);
  }
  return { skills: skills.length, dir };
}

// Agent-specific "make the agent load the bundle" step; null = nothing to run.
const REGISTER = {
  cursor: null, // loads ~/.cursor/plugins/local/foundry on its own
  antigravity: (dir) => ({ cmd: "agy", args: ["plugin", "install", dir] }),
  devin: (dir) => ({ cmd: "devin", args: ["plugins", "install", "--local", dir, "--yes"] }),
  qoder: null, // IDE-only: Plugins → import local plugin
};

const MANUAL = {
  cursor: "reload Cursor to load it",
  qoder: (dir) => `in Qoder open Plugins → import a local plugin and choose ${dir}`,
};

/**
 * Install the Foundry plugin for one agent.
 * @returns {Promise<{ ok: boolean, detail: string }>}
 */
export async function installAgentPlugin(agentId, ctx = {}) {
  const env = ctx.env ?? process.env;
  const dir = agentPluginDir(agentId, env);
  const foundryUrl = ctx.flags?.url || env.FOUNDRY_URL || "";
  try {
    const res = await writeAgentPlugin({ foundryUrl, dir, fetchImpl: ctx.fetch });
    const register = REGISTER[agentId]?.(dir);
    if (register) {
      const r = (ctx.run ?? runCommand)(register.cmd, register.args, { env });
      if (r.error && /ENOENT/.test(r.error)) {
        return { ok: true, detail: `wrote the plugin to ${dir}; run \`${register.cmd} ${register.args.join(" ")}\` once ${register.cmd} is installed` };
      }
      if (!r.ok) {
        const why = (r.stderr || r.error || `exit ${r.code}`).trim().split("\n")[0];
        return { ok: false, detail: `wrote the plugin to ${dir}, but \`${register.cmd} ${register.args.join(" ")}\` failed: ${why}` };
      }
      return { ok: true, detail: `installed the Foundry plugin (${res.skills} skills) via ${register.cmd}` };
    }
    const manual = typeof MANUAL[agentId] === "function" ? MANUAL[agentId](dir) : MANUAL[agentId];
    return { ok: true, detail: `wrote the Foundry plugin (${res.skills} skills) to ${dir}${manual ? ` — ${manual}` : ""}` };
  } catch (err) {
    return { ok: false, detail: `plugin download failed: ${err?.message ?? String(err)}` };
  }
}
