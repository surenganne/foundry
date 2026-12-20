import { afterEach, describe, expect, it, vi } from "vitest";
import * as fs from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { planPluginTargets, upgradePlugins, INSTALLERS, readHostInstallState } from "../upgrade-plugins.mjs";
import { FOUNDRY_PLUGIN_ID } from "../init/foundry-plugin-consts.mjs";
import { CODEX_FAMILY } from "../codex-family.mjs";

const roots = [];
afterEach(() => { for (const root of roots.splice(0)) fs.rmSync(root, { recursive: true, force: true }); });
function fixture(config, version = "1.0.2") {
  // realpath the fixture home: on macOS tmpdir() sits under the /var -> /private/var
  // symlink, and upgradePlugins resolves its targets, so unresolved expectations
  // would never match.
  const home = fs.realpathSync(fs.mkdtempSync(join(tmpdir(), "foundry-plugin-test-")));
  roots.push(home);
  const write = (path, value) => {
    fs.mkdirSync(join(path, ".."), { recursive: true });
    fs.writeFileSync(path, typeof value === "string" ? value : JSON.stringify(value));
  };
  const configPath = join(home, ".foundry", "daemon.json");
  if (config !== undefined) write(configPath, config);
  const run = vi.fn((cmd, args) => ({
    ok: true,
    stdout: args.includes("--version") ? version : args.includes("--help") ? "--extension <source> --no-approve" : "",
  }));
  return { home, env: { HOME: home, PATH: "" }, configPath, run, write, resolveBinary: () => "/fake/host" };
}
describe("configured plugin synchronization", () => {
  it.each([undefined, {}, { agents: [] }])("missing/empty config is a successful no-op: %j", async (config) => {
    const f = fixture(config);
    expect((await upgradePlugins(f)).every((r) => r.complete)).toBe(true);
    expect(f.run).not.toHaveBeenCalled();
  });
  it.each(["{invalid JSON", "null", "[]", { agents: {} }, { agents: [{}], env: { HOME: "/wrong" } }])("malformed config fails without commands: %j", async (config) => {
    const f = fixture(config);
    expect((await upgradePlugins(f))[0].complete).toBe(false);
    expect(f.run).not.toHaveBeenCalled();
  });
  it("unreadable config is not treated as absent", async () => {
    const f = fixture();
    const result = await upgradePlugins({ ...f, fs: { readFileSync: () => { throw Object.assign(new Error(), { code: "EACCES" }); } } });
    expect(result[0].complete).toBe(false);
  });
  it("reports offline, unknown, missing and malformed rows without leaking names or keys", async () => {
    const f = fixture({ agents: [
      { agentType: "offline", name: "fnd_SECRET", apiKey: "fnd_KEY" },
      { agentType: "unknown" }, {}, null, { agentType: "__proto__" },
    ] });
    const r = await upgradePlugins(f);
    expect(r).toHaveLength(5);
    expect(r.every((x) => !x.complete)).toBe(true);
    expect(JSON.stringify(r)).not.toMatch(/fnd_SECRET|fnd_KEY/);
    expect(f.run).not.toHaveBeenCalled();
  });
  it("resolves distinct homes, shared homes and config overrides before state reads/commands", async () => {
    const f = fixture();
    const first = join(f.home, "a"), second = join(f.home, "b"), custom = join(f.home, "custom");
    f.write(f.configPath, { agents: [
      { agentType: "claude-code", env: { HOME: first }, daemonWake: false },
      { agentType: "claude", env: { HOME: first } },
      { agentType: "claude-code", env: { HOME: second } },
      { agentType: "claude-code", env: { CLAUDE_CONFIG_DIR: custom } },
    ] });
    f.write(join(first, ".claude", "plugins", "installed_plugins.json"), { plugins: { [FOUNDRY_PLUGIN_ID]: [{ version: "1.0" }] } });
    const results = await upgradePlugins(f);
    expect(results).toHaveLength(3);
    expect(results.every((r) => r.complete)).toBe(true);
    expect(results[0].target).toContain("agents[0], agents[1]");
    const updates = f.run.mock.calls.filter(([, a]) => a[1] === "update");
    expect(updates).toHaveLength(1);
    expect(updates[0][2].env.HOME).toBe(first);
    expect(f.run.mock.calls.filter(([, a]) => a[1] === "install").map(([, , o]) => o.env.CLAUDE_CONFIG_DIR)).toEqual([join(second, ".claude"), custom]);
    for (const [, , opts] of f.run.mock.calls) {
      expect(opts.cwd).not.toBe(process.cwd());
      expect(fs.existsSync(opts.cwd)).toBe(false); // scratch is removed
      expect(opts.timeoutMs).toBe(120_000);
    }
  });
  it("deduplicates symlinked homes even when the destination does not yet exist", () => {
    const f = fixture(), other = join(f.home, "alias");
    fs.symlinkSync(f.home, other, "dir");
    const plan = planPluginTargets({ agents: [
      { agentType: "claude-code", env: { HOME: f.home } },
      { agentType: "claude-code", env: { HOME: other } },
    ] }, f);
    expect(plan.targets).toHaveLength(1);
  });
  it("uses legacy flat environment and explicit top-level type defaults", async () => {
    const f = fixture();
    const codexDir = join(f.home, "legacy codex");
    f.write(f.configPath, { agent: "codex", env: { CODEX_HOME: codexDir, PATH: "/configured/bin" }, args: ["--model", "irrelevant"] });
    expect((await upgradePlugins(f))[0].complete).toBe(true);
    for (const [, args, opts] of f.run.mock.calls) {
      expect(opts.env.CODEX_HOME).toBe(codexDir);
      expect(opts.env.PATH).toBe("/configured/bin");
      expect(args).not.toContain("--model");
    }
    expect(planPluginTargets({ agent: "codex", agents: [{}] }, f).targets[0].type).toBe("codex");
  });
  it("finds a host available only in the configured PATH; missing hosts never mutate", async () => {
    const f = fixture(), bin = join(f.home, "bin");
    f.write(join(bin, "codex"), "# fixture executable\n");
    f.write(f.configPath, { agents: [
      { agentType: "codex", env: { PATH: bin } },
      { agentType: "kiro", env: { PATH: join(f.home, "absent") } },
    ] });
    delete f.resolveBinary; // exercise real path lookup, fake command execution
    const r = await upgradePlugins(f);
    expect(r.find((x) => x.target.startsWith("codex")).complete).toBe(true);
    expect(r.filter((x) => !x.complete)).toHaveLength(1); // the kiro record: host missing from its PATH
    expect(f.run.mock.calls.every(([cmd]) => cmd === "codex")).toBe(true);
  });
  it("validates per-record environment before binary lookup and continues later records", async () => {
    const f = fixture({ agents: [
      { agentType: "claude-code", env: { HOME: 9 } },
      { agentType: "claude-code", env: { FOUNDRY_API_KEY: "fnd_SECRET" } },
      { agentType: "claude-code" },
    ] });
    const r = await upgradePlugins(f);
    expect(r.map((x) => x.complete)).toEqual([false, false, true]);
    expect(JSON.stringify(r)).not.toContain("fnd_SECRET");
  });
  it("normalizes Windows USERPROFILE/config-dir/PATH case and deduplicates destinations", () => {
    const f = fixture();
    const io = { realpathSync: (p) => p };
    const plan = planPluginTargets({ agents: [
      { agentType: "codex", env: { userprofile: "C:\\New Home", Path: "C:\\Tools", codex_home: "C:\\Shared" } },
      { agentType: "codex", env: { CODEX_HOME: "c:\\shared" } },
    ] }, { fs: io, platform: "win32", env: { HOME: "C:\\Old", USERPROFILE: "C:\\Old", PATH: "C:\\Old Tools" } });
    expect(plan.targets).toHaveLength(1);
    expect(plan.targets[0].env).toMatchObject({ HOME: "C:\\New Home", USERPROFILE: "C:\\New Home", CODEX_HOME: "C:\\Shared", PATH: "C:\\Tools" });
    expect(plan.targets[0].env).not.toHaveProperty("codex_home");
  });
  it("reports Kiro source conflicts before any update", async () => {
    const f = fixture({ agents: [
      { agentType: "kiro", url: "https://first.example/api/mcp" },
      { agentType: "kiro", url: "https://second.example" },
    ] });
    const r = await upgradePlugins(f);
    expect(r).toHaveLength(1);
    expect(r[0]).toMatchObject({ complete: false, detail: expect.stringContaining("Conflicting") });
    expect(f.run).not.toHaveBeenCalled();
  });
  it("continues after a failed plugin without exposing raw diagnostics", async () => {
    const f = fixture({ agents: [{ agentType: "claude" }, { agentType: "codex" }] });
    const ok = f.run.getMockImplementation();
    f.run.mockImplementation((cmd, args) => cmd === "claude" ? { ok: false, stderr: "fnd_SECRET" } : ok(cmd, args));
    const r = await upgradePlugins(f);
    expect(r.map((x) => x.complete)).toEqual([false, true]);
    expect(JSON.stringify(r)).not.toContain("fnd_SECRET");
  });
  it("reports installer context, stderr and exit status with credential redaction", async () => {
    const f = fixture({ agents: [{ agentType: "claude" }, { agentType: "codex" }] });
    const ok = f.run.getMockImplementation();
    f.run.mockImplementation((cmd, args) => cmd === "claude"
      ? { ok: false, code: 17, stderr: "EACCES registry unavailable; token=private-secret" }
      : ok(cmd, args));
    const results = await upgradePlugins(f);
    expect(results[0].detail).toContain("claude plugin marketplace add failed");
    expect(results[0].detail).toContain("exit 17");
    expect(results[0].detail).toContain("EACCES");
    expect(JSON.stringify(results)).not.toContain("private-secret");
    expect(results[1].complete).toBe(true);
  });
  it("preserves Codex connection and unrelated config while refreshing only Foundry", async () => {
    const f = fixture({ agents: [{ agentType: "codex", url: "https://different.example" }] });
    const cfg = join(f.home, ".codex", "config.toml");
    const original = `[marketplaces.foundry-plugins]\n[plugins."${FOUNDRY_PLUGIN_ID}"]\n[mcp_servers.foundry]\nurl="https://original.example"\n[mcp_servers.other]\ntoken="secret"\n`;
    f.write(cfg, original);
    expect((await upgradePlugins(f))[0].complete).toBe(true);
    expect(fs.readFileSync(cfg, "utf8")).toBe(original);
    expect(f.run.mock.calls.map(([, a]) => a)).toEqual([
      ["plugin", "marketplace", "upgrade", "foundry-plugins"],
      ["plugin", "add", FOUNDRY_PLUGIN_ID, "--json"],
    ]);
    expect((await upgradePlugins(f))[0].complete).toBe(true);
    expect(fs.readdirSync(join(f.home, ".codex")).filter((path) => path.endsWith(".bak")))
      .toEqual(["config.toml.foundry-upgrade.bak"]);
    expect(fs.readFileSync(`${cfg}.foundry-upgrade.bak`, "utf8")).toBe(original);
  });
  it("refreshes an installed TRAE plugin via traecli (marketplace upgrade + reinstall), preserving traecli.toml", async () => {
    const f = fixture({ agents: [{ agentType: "trae", url: "https://different.example" }] });
    const cfg = join(f.home, ".trae", "traecli.toml");
    const original = `[marketplaces.foundry-plugins]\n[plugins."${FOUNDRY_PLUGIN_ID}"]\nenabled = true\n[mcp_servers.foundry]\nurl="https://original.example"\nbearer_token_env_var="FOUNDRY_API_KEY"\n`;
    f.write(cfg, original);
    const result = (await upgradePlugins(f))[0];
    expect(result).toMatchObject({ target: "trae (agents[0])", complete: true, changed: true });
    expect(fs.readFileSync(cfg, "utf8")).toBe(original);
    expect(f.run.mock.calls.map(([cmd, a, o]) => [cmd, ...a, o.env.TRAE_HOME])).toEqual([
      ["traecli", "plugin", "marketplace", "upgrade", "foundry-plugins", join(f.home, ".trae")],
      ["traecli", "plugin", "install", FOUNDRY_PLUGIN_ID, "--yes", join(f.home, ".trae")],
    ]);
    expect(fs.readFileSync(`${cfg}.foundry-upgrade.bak`, "utf8")).toBe(original);
  });
  it("honors a per-record TRAE_HOME override for the TRAE target", async () => {
    const f = fixture();
    const custom = join(f.home, "trae-custom");
    f.write(f.configPath, { agents: [{ agentType: "trae", env: { TRAE_HOME: custom } }] });
    f.write(join(custom, "traecli.toml"), `[marketplaces.foundry-plugins]\n[plugins."${FOUNDRY_PLUGIN_ID}"]\n`);
    expect((await upgradePlugins(f))[0].complete).toBe(true);
    expect(f.run.mock.calls.map(([, , o]) => o.env.TRAE_HOME)).toEqual([custom, custom]);
  });
  it("skips a TRAE record when traecli is not installed (no commands)", async () => {
    const f = fixture({ agents: [{ agentType: "trae" }] });
    const result = (await upgradePlugins({ ...f, resolveBinary: (bin) => (bin === "traecli" ? null : "/fake/host") }))[0];
    expect(result).toMatchObject({ complete: false, detail: "Skipped: host executable missing from this record's PATH." });
    expect(f.run).not.toHaveBeenCalled();
  });
  it("reports a failed TRAE refresh as incomplete", async () => {
    const f = fixture({ agents: [{ agentType: "trae" }] });
    f.write(join(f.home, ".trae", "traecli.toml"), `[marketplaces.foundry-plugins]\n[plugins."${FOUNDRY_PLUGIN_ID}"]\n`);
    f.run.mockImplementation(() => ({ ok: false, code: 2, stderr: "network down" }));
    const result = (await upgradePlugins(f))[0];
    expect(result.complete).toBe(false);
    expect(result.detail).toContain("traecli plugin marketplace upgrade failed");
  });
  it("routes trae to the Codex-family installer/state reader with the TRAE profile", () => {
    const home = fs.realpathSync(fs.mkdtempSync(join(tmpdir(), "foundry-plugin-test-")));
    roots.push(home);
    fs.mkdirSync(join(home, ".trae"));
    fs.writeFileSync(join(home, ".trae", "traecli.toml"), `[plugins."${FOUNDRY_PLUGIN_ID}"]\n`);
    expect(readHostInstallState("trae", { HOME: home }, fs)).toEqual({ marketplaceRegistered: false, pluginInstalled: true });
    // ~/.codex state is never consulted for trae.
    expect(readHostInstallState("codex", { HOME: home }, fs)).toEqual({ marketplaceRegistered: false, pluginInstalled: false });
    const calls = [];
    const outcome = INSTALLERS.trae({ env: { HOME: home }, run: (cmd, args) => { calls.push([cmd, ...args]); return { ok: true }; },
      flags: { updateInstalled: true, pluginOnly: true }, adapter: { readInstallState: () => ({ pluginInstalled: true, marketplaceRegistered: true }) } });
    expect(outcome).toMatchObject({ agentId: "trae", action: "repaired" });
    expect(calls[0][0]).toBe(CODEX_FAMILY.trae.binaries.posix[0]);
  });
  it("HOSTS.trae literals match CODEX_FAMILY.trae", () => {
    const { targets } = planPluginTargets({ agents: [{ agentType: "trae" }] }, { env: { HOME: "/h" }, platform: "linux", fs: { realpathSync: (p) => p } });
    expect(targets[0].host).toEqual({ binary: CODEX_FAMILY.trae.binaries.posix[0], variable: CODEX_FAMILY.trae.homeEnv, dir: [CODEX_FAMILY.trae.homeDir] });
    expect(targets[0].destination).toBe("/h/.trae");
  });
  it("refreshes Kiro assets from its instance preserving existing MCP credentials/settings", async () => {
    const f = fixture({ agents: [{ agentType: "kiro", url: "https://instance.example/api/mcp" }] });
    const mcp = join(f.home, ".kiro", "settings", "mcp.json");
    const original = { custom: true, mcpServers: { foundry: { url: "https://old", headers: { Authorization: "secret" } }, other: { token: "other-secret" } } };
    f.write(mcp, original);
    const fetch = vi.fn(async (url, opts) => {
      expect(opts.signal).toBeInstanceOf(AbortSignal);
      const body = url.endsWith("manifest.txt") ? "skill foundry\n"
        : url.endsWith("settings/mcp.json") ? JSON.stringify({ mcpServers: { foundry: { url: "placeholder" } } })
          : url.endsWith("foundry.json") ? '{"command":"__FOUNDRY_BIN__"}' : "# asset\n";
      return { ok: true, text: async () => body };
    });
    const r = await upgradePlugins({ ...f, fetch });
    expect(r[0]).toMatchObject({ complete: true, detail: expect.stringContaining("https://instance.example") });
    expect(JSON.parse(fs.readFileSync(mcp, "utf8"))).toEqual(original);
    expect(fs.existsSync(join(f.home, ".kiro", "skills", "foundry", "SKILL.md"))).toBe(true);
    expect(f.run).not.toHaveBeenCalled();
    expect(fetch.mock.calls.every(([url]) => url.startsWith("https://instance.example/kiro-plugin/"))).toBe(true);
  });
});
