// cli/init/ide-mcp-install.mjs
// MCP installer hooks for IDE-based AI agents (Cursor IDE, Devin).
// Both connect to Foundry via Streamable HTTP MCP (`/api/mcp`) with a Bearer token.

import { chmodSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, join } from "node:path";
import { OUTCOME_ACTIONS } from "./contracts.mjs";
import { resolveCredentials } from "../credentials.mjs";
import { agentPluginPresent, installAgentPlugin } from "./agent-plugin.mjs";

const { INSTALLED, REPAIRED, SKIPPED, FAILED } = OUTCOME_ACTIONS;
const out = (stepId, action, detail) => ({ stepId, action, detail });

function readJsonSafe(path) {
  try {
    return JSON.parse(readFileSync(path, "utf8"));
  } catch {
    return null;
  }
}

function normalizeMcpUrl(rawUrl) {
  const trimmed = String(rawUrl ?? "").trim().replace(/\/+$/, "");
  if (!trimmed) return "";
  return trimmed.endsWith("/api/mcp") ? trimmed : `${trimmed}/api/mcp`;
}

function resolveIdeCreds(ctx, env) {
  const flagUrl = typeof ctx?.flags?.url === "string" ? ctx.flags.url.trim() : "";
  const flagKey = typeof ctx?.flags?.apiKey === "string" ? ctx.flags.apiKey.trim() : "";
  const envUrl = typeof env?.FOUNDRY_URL === "string" ? env.FOUNDRY_URL.trim() : "";
  const envKey = typeof env?.FOUNDRY_API_KEY === "string" ? env.FOUNDRY_API_KEY.trim() : "";

  let url = flagUrl || envUrl;
  let apiKey = flagKey || envKey;

  if (!url || !apiKey) {
    try {
      const resolved = resolveCredentials({ env });
      if (!url && resolved?.url) url = resolved.url;
      if (!apiKey && resolved?.apiKey) apiKey = resolved.apiKey;
    } catch {
      // fall through
    }
  }
  return { url: normalizeMcpUrl(url), apiKey };
}

function writeMcpJson(filePath, url, apiKey) {
  const existing = readJsonSafe(filePath);
  const root = existing && typeof existing === "object" && !Array.isArray(existing) ? existing : {};
  const servers =
    root.mcpServers && typeof root.mcpServers === "object" && !Array.isArray(root.mcpServers)
      ? { ...root.mcpServers }
      : {};

  servers.foundry = {
    url,
    headers: {
      Authorization: `Bearer ${apiKey}`,
    },
  };

  mkdirSync(dirname(filePath), { recursive: true });
  writeFileSync(filePath, `${JSON.stringify({ ...root, mcpServers: servers }, null, 2)}\n`, {
    encoding: "utf8",
    mode: 0o600,
  });
  try {
    chmodSync(filePath, 0o600);
  } catch {
    // ignore on platforms without POSIX chmod
  }
}

export function cursorMcpConfigPath({ env = process.env, home = env.HOME || env.USERPROFILE || homedir() } = {}) {
  return join(env.CURSOR_CONFIG_DIR || join(home, ".cursor"), "mcp.json");
}

export function readCursorInstallState({
  env = process.env,
  home = env.HOME || env.USERPROFILE || homedir(),
  readJson = readJsonSafe,
} = {}) {
  const cfg = readJson(cursorMcpConfigPath({ env, home }));
  const entry = cfg?.mcpServers?.foundry;
  const pluginInstalled = !!(entry && typeof entry === "object" && typeof entry.url === "string" && entry.url.trim());
  return { pluginInstalled };
}

function installCursorMcp(ctx = {}) {
  const env = ctx.env ?? process.env;
  const configPath = cursorMcpConfigPath({ env });
  const state = readCursorInstallState({ env });

  if (state.pluginInstalled && !ctx.flags?.updateInstalled) {
    return out("cursor", SKIPPED, `already configured in ${configPath}`);
  }

  const { url, apiKey } = resolveIdeCreds(ctx, env);
  if (!url || !apiKey) {
    return out("cursor", FAILED, "missing FOUNDRY_URL or FOUNDRY_API_KEY — cannot write Cursor MCP config");
  }

  try {
    writeMcpJson(configPath, url, apiKey);
    return out(
      "cursor",
      state.pluginInstalled ? REPAIRED : INSTALLED,
      `${state.pluginInstalled ? "updated" : "configured"} Foundry MCP server in ${configPath} (0600)`,
    );
  } catch (err) {
    return out("cursor", FAILED, `failed to write ${configPath}: ${err?.message ?? String(err)}`);
  }
}

export function devinMcpConfigPath({ env = process.env, home = env.HOME || env.USERPROFILE || homedir() } = {}) {
  return join(env.DEVIN_HOME || join(home, ".devin"), "foundry-mcp.json");
}

export function readDevinInstallState({
  env = process.env,
  home = env.HOME || env.USERPROFILE || homedir(),
  readJson = readJsonSafe,
} = {}) {
  const cfg = readJson(devinMcpConfigPath({ env, home }));
  const entry = cfg?.mcpServers?.foundry;
  const pluginInstalled = !!(entry && typeof entry === "object" && typeof entry.url === "string" && entry.url.trim());
  return { pluginInstalled };
}

function installDevinMcp(ctx = {}) {
  const env = ctx.env ?? process.env;
  const configPath = devinMcpConfigPath({ env });
  const state = readDevinInstallState({ env });

  if (state.pluginInstalled && !ctx.flags?.updateInstalled) {
    return out("devin", SKIPPED, `already configured in ${configPath}`);
  }

  const { url, apiKey } = resolveIdeCreds(ctx, env);
  if (!url || !apiKey) {
    return out("devin", FAILED, "missing FOUNDRY_URL or FOUNDRY_API_KEY — cannot write Devin MCP config");
  }

  try {
    writeMcpJson(configPath, url, apiKey);
    return out(
      "devin",
      state.pluginInstalled ? REPAIRED : INSTALLED,
      `${state.pluginInstalled ? "updated" : "wrote"} Foundry MCP config to ${configPath} (0600) — import into Devin Settings → MCP`,
    );
  } catch (err) {
    return out("devin", FAILED, `failed to write ${configPath}: ${err?.message ?? String(err)}`);
  }
}

export function antigravityMcpConfigPath({
  env = process.env,
  home = env.HOME || env.USERPROFILE || homedir(),
} = {}) {
  return join(env.ANTIGRAVITY_CONFIG_DIR || join(home, ".antigravity"), "mcp_config.json");
}

export function readAntigravityInstallState({
  env = process.env,
  home = env.HOME || env.USERPROFILE || homedir(),
  readJson = readJsonSafe,
} = {}) {
  const cfg = readJson(antigravityMcpConfigPath({ env, home }));
  const entry = cfg?.mcpServers?.foundry;
  const pluginInstalled = !!(entry && typeof entry === "object" && typeof entry.url === "string" && entry.url.trim());
  return { pluginInstalled };
}

function installAntigravityMcp(ctx = {}) {
  const env = ctx.env ?? process.env;
  const configPath = antigravityMcpConfigPath({ env });
  const state = readAntigravityInstallState({ env });

  if (state.pluginInstalled && !ctx.flags?.updateInstalled) {
    return out("antigravity", SKIPPED, `already configured in ${configPath}`);
  }

  const { url, apiKey } = resolveIdeCreds(ctx, env);
  if (!url || !apiKey) {
    return out("antigravity", FAILED, "missing FOUNDRY_URL or FOUNDRY_API_KEY — cannot write Antigravity MCP config");
  }

  try {
    writeMcpJson(configPath, url, apiKey);
    return out(
      "antigravity",
      state.pluginInstalled ? REPAIRED : INSTALLED,
      `${state.pluginInstalled ? "updated" : "configured"} Foundry MCP server in ${configPath} (0600)`,
    );
  } catch (err) {
    return out("antigravity", FAILED, `failed to write ${configPath}: ${err?.message ?? String(err)}`);
  }
}

export function qoderMcpConfigPath({ env = process.env, home = env.HOME || env.USERPROFILE || homedir() } = {}) {
  return join(env.QODER_CONFIG_DIR || join(home, ".qoder"), "mcp.json");
}

export function readQoderInstallState({
  env = process.env,
  home = env.HOME || env.USERPROFILE || homedir(),
  readJson = readJsonSafe,
} = {}) {
  const cfg = readJson(qoderMcpConfigPath({ env, home }));
  const entry = cfg?.mcpServers?.foundry;
  const pluginInstalled = !!(entry && typeof entry === "object" && typeof entry.url === "string" && entry.url.trim());
  return { pluginInstalled };
}

function installQoderMcp(ctx = {}) {
  const env = ctx.env ?? process.env;
  const configPath = qoderMcpConfigPath({ env });
  const state = readQoderInstallState({ env });

  if (state.pluginInstalled && !ctx.flags?.updateInstalled) {
    return out("qoder", SKIPPED, `already configured in ${configPath}`);
  }

  const { url, apiKey } = resolveIdeCreds(ctx, env);
  if (!url || !apiKey) {
    return out("qoder", FAILED, "missing FOUNDRY_URL or FOUNDRY_API_KEY — cannot write Qoder MCP config");
  }

  try {
    writeMcpJson(configPath, url, apiKey);
    return out(
      "qoder",
      state.pluginInstalled ? REPAIRED : INSTALLED,
      `${state.pluginInstalled ? "updated" : "configured"} Foundry MCP server in ${configPath} (0600)`,
    );
  } catch (err) {
    return out("qoder", FAILED, `failed to write ${configPath}: ${err?.message ?? String(err)}`);
  }
}

// MCP entry first (unchanged), then the agent's native plugin (skills). A plugin failure is reported
// as FAILED even though the MCP entry was written, so the user knows the skills are missing.
async function withPlugin(agentId, mcp, ctx) {
  if (mcp.action === FAILED) return mcp;
  const env = ctx.env ?? process.env;
  if (mcp.action === SKIPPED && agentPluginPresent(agentId, env) && !ctx.flags?.updateInstalled) return mcp;
  const plugin = await installAgentPlugin(agentId, ctx);
  if (!plugin.ok) return out(agentId, FAILED, `${mcp.detail}; ${plugin.detail}`);
  return out(agentId, mcp.action === SKIPPED ? INSTALLED : mcp.action, `${mcp.detail}; ${plugin.detail}`);
}

export const installCursor = async (ctx = {}) => withPlugin("cursor", installCursorMcp(ctx), ctx);
export const installDevin = async (ctx = {}) => withPlugin("devin", installDevinMcp(ctx), ctx);
export const installAntigravity = async (ctx = {}) => withPlugin("antigravity", installAntigravityMcp(ctx), ctx);
export const installQoder = async (ctx = {}) => withPlugin("qoder", installQoderMcp(ctx), ctx);
