import { mkdtempSync, readFileSync, readdirSync, existsSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import { installAgentPlugin, agentPluginDir } from "../init/agent-plugin.mjs";
import { installCursor, installDevin, installQoder, installAntigravity } from "../init/ide-mcp-install.mjs";
import { parseManifest } from "../init/file-template.mjs";

const pub = (p) => join(dirname(fileURLToPath(import.meta.url)), "..", "..", "web", "public", p);
// Serve the repo's web/public/ directory the way the instance does.
const fetchPublic = async (url) => {
  const path = new URL(url).pathname.slice(1);
  return existsSync(pub(path)) ? { ok: true, text: async () => readFileSync(pub(path), "utf8") } : { ok: false, status: 404 };
};
const sandbox = () => {
  const home = mkdtempSync(join(tmpdir(), "foundry-agent-plugin-"));
  return { home, env: { HOME: home, FOUNDRY_URL: "http://foundry.test", FOUNDRY_API_KEY: "fnd_test_key_placeholder" } };
};

describe("agent plugin manifest", () => {
  it("lists exactly the skills the Claude Code plugin serves", () => {
    const listed = parseManifest(readFileSync(pub("agent-plugin/manifest.txt"), "utf8")).skills.sort();
    expect(listed).toEqual(readdirSync(pub("foundry-plugin/skills")).sort());
  });
});

describe("installAgentPlugin", () => {
  it("writes one shared skills tree with a manifest per agent, and no secret", async () => {
    const { env } = sandbox();
    const res = await installAgentPlugin("qoder", { env, fetch: fetchPublic });
    expect(res.ok).toBe(true);
    const dir = agentPluginDir("qoder", env);
    for (const m of [".cursor-plugin", ".antigravity-plugin", ".claude-plugin"]) {
      expect(JSON.parse(readFileSync(join(dir, m, "plugin.json"), "utf8")).name).toBe("foundry");
    }
    expect(existsSync(join(dir, "skills", "idea", "SKILL.md"))).toBe(true);
    expect(JSON.stringify(readdirSync(dir))).not.toContain("fnd_");
    expect(res.detail).toContain("Plugins → import");
  });

  it("registers with agy and devin through their own CLIs", async () => {
    for (const [agent, bin, expected] of [
      ["antigravity", "agy", ["plugin", "install"]],
      ["devin", "devin", ["plugins", "install", "--local"]],
    ]) {
      const { env } = sandbox();
      const calls = [];
      const res = await installAgentPlugin(agent, { env, fetch: fetchPublic, run: (cmd, args) => (calls.push([cmd, args]), { ok: true }) });
      expect(res.ok).toBe(true);
      expect(calls[0][0]).toBe(bin);
      expect(calls[0][1].slice(0, expected.length)).toEqual(expected);
      expect(calls[0][1]).toContain(agentPluginDir(agent, env));
    }
  });

  it("keeps the files and says how to finish when the CLI is not installed", async () => {
    const { env } = sandbox();
    const res = await installAgentPlugin("devin", { env, fetch: fetchPublic, run: () => ({ ok: false, error: "spawnSync devin ENOENT" }) });
    expect(res.ok).toBe(true);
    expect(res.detail).toContain("once devin is installed");
  });

  it("reports a failing registration and writes nothing when a download fails", async () => {
    const { env } = sandbox();
    const failed = await installAgentPlugin("devin", { env, fetch: fetchPublic, run: () => ({ ok: false, code: 1, stderr: "not signed in\n" }) });
    expect(failed).toMatchObject({ ok: false });
    expect(failed.detail).toContain("not signed in");
    const { env: env2 } = sandbox();
    const down = await installAgentPlugin("cursor", { env: env2, fetch: async () => ({ ok: false, status: 503 }) });
    expect(down.ok).toBe(false);
    expect(existsSync(agentPluginDir("cursor", env2))).toBe(false);
  });
});

describe("IDE installers", () => {
  it("Cursor gets its MCP entry (0600) and the plugin where Cursor loads local plugins", async () => {
    const { home, env } = sandbox();
    const res = await installCursor({ env, fetch: fetchPublic, flags: {} });
    expect(res.action).toBe("installed");
    expect(existsSync(join(home, ".cursor", "mcp.json"))).toBe(true);
    expect(existsSync(join(home, ".cursor", "plugins", "local", "foundry", ".cursor-plugin", "plugin.json"))).toBe(true);
    const again = await installCursor({ env, fetch: fetchPublic, flags: {} });
    expect(again.action).toBe("skipped");
  });

  it("fails when the plugin step fails even though MCP was written", async () => {
    const { env } = sandbox();
    const res = await installQoder({ env, fetch: async () => ({ ok: false, status: 500 }), flags: {} });
    expect(res.action).toBe("failed");
    expect(res.detail).toContain("configured Foundry MCP server");
  });

  it("antigravity and devin installers shell out once", async () => {
    for (const fn of [installAntigravity, installDevin]) {
      const { env } = sandbox();
      const calls = [];
      const res = await fn({ env, fetch: fetchPublic, flags: {}, run: (c, a) => (calls.push(c), { ok: true }) });
      expect(res.action).toBe("installed");
      expect(calls).toHaveLength(1);
    }
  });
});
