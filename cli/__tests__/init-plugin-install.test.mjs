// cli/__tests__/init-plugin-install.test.mjs
// Covers the plugin-install step + per-agent install methods (spec:
// agent-plugin-install "Plugin-surface install via native remote marketplace" +
// "Idempotent, backed-up plugin installation"). Commands are faked (ctx.run);
// state readers are exercised against temp fixtures.
import { describe, it, expect } from "vitest";
import { mkdtempSync, mkdirSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { pluginInstallStep } from "../init/steps/plugin-install.mjs";
import {
  installClaude,
  installCodex,
  installOpencode,
  installDsh,
  readCodexInstallState,
  readOpencodeInstallState,
  readDshInstallState,
  guided,
  GUIDED_MESSAGES,
} from "../init/install-methods.mjs";
import { OUTCOME_ACTIONS } from "../init/contracts.mjs";

const { INSTALLED, REPAIRED, SKIPPED, FAILED, UNSUPPORTED } = OUTCOME_ACTIONS;

/** A fake command runner recording calls; scripted results by index or matcher. */
function fakeRun(script = () => ({ ok: true, code: 0, stdout: "", stderr: "" })) {
  const calls = [];
  const run = (cmd, args, opts) => {
    calls.push({ cmd, args, opts });
    return script(cmd, args, calls.length - 1);
  };
  run.calls = calls;
  return run;
}

function ctxFor(
  agentId,
  { state = {}, run, backup, env = {}, io, flags, binaryOnPath, writeCodexMcpServer, resolveCredentials } = {},
) {
  return {
    agentId,
    env,
    run,
    backup,
    io,
    flags,
    binaryOnPath,
    // Codex MCP-config deps default to hermetic no-ops so codex tests never touch the real
    // ~/.codex/config.toml or read the real ~/.foundry/daemon.json. Tests that assert on them
    // override these.
    writeCodexMcpServer: writeCodexMcpServer ?? (() => {}),
    resolveCredentials: resolveCredentials ?? (() => ({ url: undefined, apiKey: undefined })),
    adapter: { id: agentId, installPlugin: () => {}, readInstallState: () => state },
  };
}

describe("pluginInstallStep", () => {
  it("delegates to the agent adapter's installPlugin", () => {
    const outcome = { stepId: "plugin-install", agentId: "x", action: INSTALLED, detail: "ok" };
    const res = pluginInstallStep.run({ agentId: "x", adapter: { id: "x", installPlugin: () => outcome } });
    expect(res).toBe(outcome);
    expect(pluginInstallStep.scope).toBe("per-agent");
  });
  it("returns FAILED (not throw) when no adapter is resolved", () => {
    expect(pluginInstallStep.run({ agentId: "x" }).action).toBe(FAILED);
  });
  it("isolates a throwing adapter as a FAILED outcome", () => {
    const res = pluginInstallStep.run({
      agentId: "x",
      adapter: { id: "x", installPlugin: () => { throw new Error("boom"); } },
    });
    expect(res.action).toBe(FAILED);
    expect(res.detail).toContain("boom");
  });
});

describe("installClaude (verified `claude plugin` CLI)", () => {
  it("skips when already installed", () => {
    const run = fakeRun();
    const res = installClaude(ctxFor("claude", { state: { pluginInstalled: true, version: "0.17.0" }, run }));
    expect(res.action).toBe(SKIPPED);
    expect(run.calls).toHaveLength(0);
  });
  it("registers marketplace + installs with -y when fresh", () => {
    const run = fakeRun();
    const res = installClaude(ctxFor("claude", { state: { marketplaceRegistered: false, pluginInstalled: false }, run }));
    expect(res.action).toBe(INSTALLED);
    expect(run.calls[0].args).toEqual(["plugin", "marketplace", "add", "surenganne/foundry"]);
    expect(run.calls[1].args).toEqual(["plugin", "install", "foundry@foundry-plugins", "-y"]);
  });
  it("updates an installed plugin to latest with the live-verified -y signature", () => {
    const run = fakeRun();
    const res = installClaude(ctxFor("claude", {
      state: { pluginInstalled: true, version: "0.17.0" },
      run,
      flags: { updateInstalled: true },
    }));
    expect(res.action).toBe(REPAIRED);
    expect(run.calls.map((c) => c.args)).toEqual([
      ["plugin", "update", "foundry@foundry-plugins", "-y"],
    ]);
  });
  it("repairs (install only) when marketplace already registered", () => {
    const run = fakeRun();
    const res = installClaude(ctxFor("claude", { state: { marketplaceRegistered: true, pluginInstalled: false }, run }));
    expect(res.action).toBe(REPAIRED);
    expect(run.calls).toHaveLength(1);
    expect(run.calls[0].args).toContain("install");
  });
  it("fails when the install command fails", () => {
    const run = fakeRun(() => ({ ok: false, code: 1, stderr: "network down" }));
    const res = installClaude(ctxFor("claude", { state: { marketplaceRegistered: true }, run }));
    expect(res.action).toBe(FAILED);
    expect(res.detail).toContain("network down");
  });
});

describe("installCodex (verified codex-cli 0.146.1)", () => {
  it("backs up config.toml then runs marketplace add + plugin add --json", () => {
    const run = fakeRun();
    const backups = [];
    const res = installCodex(ctxFor("codex", { state: {}, run, backup: (p) => backups.push(p), env: { HOME: "/home/u" } }));
    expect(res.action).toBe(INSTALLED);
    expect(backups[0]).toBe("/home/u/.codex/config.toml");
    expect(run.calls[0].args).toEqual(["plugin", "marketplace", "add", "Foundry"]);
    expect(run.calls[1].args).toEqual(["plugin", "add", "foundry@foundry-plugins", "--json"]);
  });
  it("skips when config.toml already has the plugin", () => {
    const run = fakeRun();
    const res = installCodex(ctxFor("codex", { state: { pluginInstalled: true }, run }));
    expect(res.action).toBe(SKIPPED);
    expect(run.calls).toHaveLength(0);
  });

  it("backs up, upgrades the marketplace, reinstalls with --json, and normalizes MCP on refresh", () => {
    const run = fakeRun();
    const backups = [];
    const mcpCalls = [];
    const res = installCodex(ctxFor("codex", {
      state: { marketplaceRegistered: true, pluginInstalled: true },
      run,
      backup: (p) => backups.push(p),
      env: { HOME: "/home/u", FOUNDRY_URL: "https://c.example" },
      flags: { updateInstalled: true },
      writeCodexMcpServer: (a) => mcpCalls.push(a),
    }));
    expect(res.action).toBe(REPAIRED);
    expect(backups).toEqual(["/home/u/.codex/config.toml"]);
    expect(run.calls.map((c) => c.args)).toEqual([
      ["plugin", "marketplace", "upgrade", "foundry-plugins"],
      ["plugin", "add", "foundry@foundry-plugins", "--json"],
    ]);
    expect(mcpCalls).toHaveLength(1);
  });

  it("reports a marketplace-upgrade failure without attempting plugin add", () => {
    const run = fakeRun((cmd, args) => args.includes("upgrade")
      ? { ok: false, stderr: "snapshot failed" }
      : { ok: true });
    const res = installCodex(ctxFor("codex", {
      state: { marketplaceRegistered: true, pluginInstalled: true },
      run,
      flags: { updateInstalled: true },
    }));
    expect(res.action).toBe(FAILED);
    expect(res.detail).toContain("snapshot failed");
    expect(run.calls).toHaveLength(1);
  });

  it("writes [mcp_servers.foundry] after plugin add when a Foundry URL is available", () => {
    const run = fakeRun();
    const mcpCalls = [];
    const res = installCodex(
      ctxFor("codex", {
        state: {},
        run,
        env: { HOME: "/home/u" },
        flags: { url: "https://c.example" },
        writeCodexMcpServer: (a) => mcpCalls.push(a),
      }),
    );
    expect(res.action).toBe(INSTALLED);
    // Plugin surface first, then the MCP-block write.
    expect(run.calls[1].args).toEqual(["plugin", "add", "foundry@foundry-plugins", "--json"]);
    expect(mcpCalls).toHaveLength(1);
    expect(mcpCalls[0]).toEqual({ configPath: "/home/u/.codex/config.toml", url: "https://c.example" });
    expect(res.detail).toContain("[mcp_servers.foundry]");
    expect(res.detail).toContain('bearer_token_env_var="FOUNDRY_API_KEY"');
    expect(res.codexMcpWritten).toBe(true);
  });

  it("normalizes [mcp_servers.foundry] even on the already-installed path (idempotent repair)", () => {
    const run = fakeRun();
    const mcpCalls = [];
    const res = installCodex(
      ctxFor("codex", {
        state: { pluginInstalled: true },
        run,
        env: { HOME: "/home/u", FOUNDRY_URL: "https://c.example/api/mcp" },
        writeCodexMcpServer: (a) => mcpCalls.push(a),
      }),
    );
    expect(res.action).toBe(SKIPPED);
    expect(run.calls).toHaveLength(0); // no plugin re-install
    expect(mcpCalls).toHaveLength(1); // but the MCP block is still normalized
    expect(mcpCalls[0].url).toBe("https://c.example/api/mcp");
    expect(res.codexMcpWritten).toBe(true);
  });

  it("skips the MCP write (non-fatal) when no Foundry URL resolves", () => {
    const run = fakeRun();
    const mcpCalls = [];
    const res = installCodex(
      ctxFor("codex", { state: {}, run, env: { HOME: "/home/u" }, writeCodexMcpServer: (a) => mcpCalls.push(a) }),
    );
    expect(res.action).toBe(INSTALLED); // plugin still installed
    expect(mcpCalls).toHaveLength(0); // no URL → no MCP write
    expect(res.detail).toMatch(/skipped \[mcp_servers\.foundry\].*no Foundry URL/);
    expect(res.codexMcpWritten).toBe(false);
  });

  it("resolves the MCP-block URL from daemon.json (resolveCredentials) when not in flags/env", () => {
    // Interactive path: the operator typed the URL at a prompt (not --url/FOUNDRY_URL);
    // credential-seed already wrote it into ~/.foundry/daemon.json, and installCodex falls
    // back to the credential resolver to pick it up.
    const run = fakeRun();
    const mcpCalls = [];
    const res = installCodex(
      ctxFor("codex", {
        state: {},
        run,
        env: { HOME: "/home/u" }, // no FOUNDRY_URL, no --url
        writeCodexMcpServer: (a) => mcpCalls.push(a),
        resolveCredentials: () => ({ url: "https://from-daemon.example", apiKey: "fnd_x" }),
      }),
    );
    expect(res.action).toBe(INSTALLED);
    expect(mcpCalls).toHaveLength(1);
    expect(mcpCalls[0].url).toBe("https://from-daemon.example");
  });

  it("MCP-write failure is a non-fatal WARNING and never echoes the key", () => {
    const run = fakeRun();
    const res = installCodex(
      ctxFor("codex", {
        state: {},
        run,
        env: { HOME: "/home/u" },
        flags: { url: "https://c.example", apiKey: "fnd_secret" },
        writeCodexMcpServer: () => {
          throw new Error("EACCES: permission denied fnd_secret");
        },
      }),
    );
    expect(res.action).toBe(INSTALLED); // plugin install still succeeded
    expect(res.detail).toMatch(/WARNING: could not write \[mcp_servers\.foundry\]/);
    expect(res.codexMcpWritten).toBe(false);
    expect(res.detail).not.toContain("fnd_secret");
  });
});

describe("installOpencode (verified opencode 1.14.33)", () => {
  it("backs up opencode.json then runs `opencode plugin opencode-foundry`", () => {
    const run = fakeRun();
    const backups = [];
    const res = installOpencode(ctxFor("opencode", { state: {}, run, backup: (p) => backups.push(p), env: { HOME: "/home/u" } }));
    expect(res.action).toBe(INSTALLED);
    expect(backups[0]).toBe("/home/u/.config/opencode/opencode.json");
    expect(run.calls[0].args).toEqual(["plugin", "opencode-foundry", "-g"]);
  });
  it("skips when opencode.json already lists the plugin", () => {
    const run = fakeRun();
    const res = installOpencode(ctxFor("opencode", { state: { pluginInstalled: true }, run }));
    expect(res.action).toBe(SKIPPED);
  });
  it("backs up and forces global replacement when refresh is accepted", () => {
    const run = fakeRun();
    const backups = [];
    const res = installOpencode(ctxFor("opencode", {
      state: { pluginInstalled: true },
      run,
      backup: (p) => backups.push(p),
      env: { HOME: "/home/u" },
      flags: { updateInstalled: true },
    }));
    expect(res.action).toBe(REPAIRED);
    expect(backups).toEqual(["/home/u/.config/opencode/opencode.json"]);
    expect(run.calls[0].args).toEqual(["plugin", "opencode-foundry", "-g", "--force"]);
  });
});

describe("installDsh (verified docs/CONNECT_DSH.md — dsh 0.1.0-rc.7)", () => {
  const CMD = ["plugin", "--profile", "work", "add", "@foundry/dsh", "-w"];

  it("adds the bundle into the flag-supplied profile with the mandatory -w", async () => {
    const run = fakeRun();
    const res = await installDsh(ctxFor("dsh", {
      state: { pluginInstalled: false },
      run,
      binaryOnPath: () => true,
      flags: { dshProfile: "work" },
    }));
    expect(res.action).toBe(INSTALLED);
    expect(run.calls).toHaveLength(1);
    expect(run.calls[0].cmd).toBe("dsh");
    expect(run.calls[0].args).toEqual(CMD);
  });

  it("resolves the profile from FOUNDRY_DSH_PROFILE when no flag is given", async () => {
    const run = fakeRun();
    const res = await installDsh(ctxFor("dsh", {
      state: {},
      run,
      binaryOnPath: () => true,
      env: { FOUNDRY_DSH_PROFILE: "envprof" },
    }));
    expect(res.action).toBe(INSTALLED);
    expect(run.calls[0].args[2]).toBe("envprof");
  });

  it("prompts for the profile name on a TTY (no store enumeration)", async () => {
    const run = fakeRun();
    const asked = [];
    const io = { isTTY: true, ask: async (q) => { asked.push(q); return "picked"; } };
    const res = await installDsh(ctxFor("dsh", { state: {}, run, binaryOnPath: () => true, io }));
    expect(res.action).toBe(INSTALLED);
    expect(asked).toHaveLength(1);
    expect(run.calls[0].args).toEqual(["plugin", "--profile", "picked", "add", "@foundry/dsh", "-w"]);
  });

  it("fails naming the pnpm prereq and runs NO command when pnpm is missing", async () => {
    // No injected binaryOnPath + empty PATH → the REAL PATH probe returns false.
    const run = fakeRun();
    const res = await installDsh(ctxFor("dsh", { run, env: { PATH: "" }, flags: { dshProfile: "work" } }));
    expect(res.action).toBe(FAILED);
    expect(res.detail).toMatch(/pnpm/);
    expect(run.calls).toHaveLength(0);
  });

  it("skips when the chosen profile already carries the bundle", async () => {
    const run = fakeRun();
    const res = await installDsh(ctxFor("dsh", {
      state: { pluginInstalled: true },
      run,
      binaryOnPath: () => true,
      flags: { dshProfile: "work" },
    }));
    expect(res.action).toBe(SKIPPED);
    expect(run.calls).toHaveLength(0);
  });

  it("backs up the profile package and reruns the live-verified add -w command on refresh", async () => {
    const run = fakeRun();
    const backups = [];
    const res = await installDsh(ctxFor("dsh", {
      state: { pluginInstalled: true, packagePath: "/home/u/.dsh/profiles/work/package.json" },
      run,
      backup: (p) => backups.push(p),
      binaryOnPath: () => true,
      flags: { dshProfile: "work", updateInstalled: true },
    }));
    expect(res.action).toBe(REPAIRED);
    expect(backups).toEqual(["/home/u/.dsh/profiles/work/package.json"]);
    expect(run.calls[0].args).toEqual(CMD);
  });

  it("fails (never guesses) in a non-TTY run with no explicit profile", async () => {
    const run = fakeRun();
    const res = await installDsh(ctxFor("dsh", {
      run,
      binaryOnPath: () => true,
      io: { isTTY: false },
    }));
    expect(res.action).toBe(FAILED);
    expect(res.detail).toMatch(/profile/);
    expect(run.calls).toHaveLength(0);
  });

  it("fails on a TTY that has no ask function and no explicit profile", async () => {
    const run = fakeRun();
    const res = await installDsh(ctxFor("dsh", { run, binaryOnPath: () => true, io: { isTTY: true } }));
    expect(res.action).toBe(FAILED);
    expect(run.calls).toHaveLength(0);
  });

  it("fails when the TTY prompt yields an empty name", async () => {
    const run = fakeRun();
    const res = await installDsh(ctxFor("dsh", {
      run,
      binaryOnPath: () => true,
      io: { isTTY: true, ask: async () => "   " },
    }));
    expect(res.action).toBe(FAILED);
    expect(run.calls).toHaveLength(0);
  });

  it("fails with the CLI error when `dsh plugin add` fails", async () => {
    const run = fakeRun(() => ({ ok: false, code: 1, stderr: "registry unreachable" }));
    const res = await installDsh(ctxFor("dsh", {
      state: {},
      run,
      binaryOnPath: () => true,
      flags: { dshProfile: "work" },
    }));
    expect(res.action).toBe(FAILED);
    expect(res.detail).toContain("registry unreachable");
  });
});

describe("guided fallback mechanism", () => {
  it("returns an UNSUPPORTED outcome with the guidance message", () => {
    // guided() stays as the mechanism for a future not-yet-verified agent.
    const res = guided("someagent", "install it by hand")();
    expect(res.action).toBe(UNSUPPORTED);
    expect(res.detail).toBe("install it by hand");
  });
  it("no agent is guided anymore — every agent has a real installer", () => {
    expect(GUIDED_MESSAGES.dsh).toBeUndefined();
    expect(GUIDED_MESSAGES.kiro).toBeUndefined();
  });
});

describe("state readers (temp fixtures)", () => {
  it("readCodexInstallState detects marketplace + plugin from config.toml", () => {
    const dir = mkdtempSync(join(tmpdir(), "codex-"));
    writeFileSync(
      join(dir, "config.toml"),
      '[marketplaces.foundry-plugins]\nsource = "x"\n\n[plugins."foundry@foundry-plugins"]\nenabled = true\n',
    );
    expect(readCodexInstallState({ env: { CODEX_HOME: dir } })).toEqual({
      marketplaceRegistered: true,
      pluginInstalled: true,
    });
    expect(readCodexInstallState({ env: { CODEX_HOME: join(dir, "nope") } })).toEqual({
      marketplaceRegistered: false,
      pluginInstalled: false,
    });
  });
  it("readOpencodeInstallState detects the plugin in opencode.json", () => {
    const dir = mkdtempSync(join(tmpdir(), "oc-"));
    writeFileSync(join(dir, "opencode.json"), JSON.stringify({ plugin: ["opencode-foundry@1.0.0"] }));
    expect(readOpencodeInstallState({ env: { OPENCODE_CONFIG_DIR: dir } }).pluginInstalled).toBe(true);
    const empty = mkdtempSync(join(tmpdir(), "oc2-"));
    mkdirSync(empty, { recursive: true });
    expect(readOpencodeInstallState({ env: { OPENCODE_CONFIG_DIR: empty } }).pluginInstalled).toBe(false);
  });
  it("readDshInstallState detects the bundle in a profile's package.json (deps + devDeps)", () => {
    const dshHome = mkdtempSync(join(tmpdir(), "dsh-"));
    mkdirSync(join(dshHome, "work"), { recursive: true });
    writeFileSync(
      join(dshHome, "work", "package.json"),
      JSON.stringify({ dependencies: { "@foundry/dsh": "^0.1.0" } }),
    );
    mkdirSync(join(dshHome, "devprof"), { recursive: true });
    writeFileSync(
      join(dshHome, "devprof", "package.json"),
      JSON.stringify({ devDependencies: { "@foundry/dsh": "^0.1.0" } }),
    );
    mkdirSync(join(dshHome, "bare"), { recursive: true });
    writeFileSync(join(dshHome, "bare", "package.json"), JSON.stringify({ dependencies: { lodash: "^4" } }));

    expect(readDshInstallState({ env: { DSH_HOME: dshHome }, profile: "work" }).pluginInstalled).toBe(true);
    expect(readDshInstallState({ env: { DSH_HOME: dshHome }, profile: "devprof" }).pluginInstalled).toBe(true);
    expect(readDshInstallState({ env: { DSH_HOME: dshHome }, profile: "bare" }).pluginInstalled).toBe(false);
    // Missing profile dir → best-effort probe reports not-installed (no throw).
    expect(readDshInstallState({ env: { DSH_HOME: dshHome }, profile: "ghost" }).pluginInstalled).toBe(false);
  });
  it("readDshInstallState recognizes the live dsh profiles/<name> layout", () => {
    const dshHome = mkdtempSync(join(tmpdir(), "dsh-live-"));
    mkdirSync(join(dshHome, "profiles", "work"), { recursive: true });
    const packagePath = join(dshHome, "profiles", "work", "package.json");
    writeFileSync(packagePath, JSON.stringify({ dependencies: { "@foundry/dsh": "^0.17.0" } }));
    expect(readDshInstallState({ env: { DSH_HOME: dshHome }, profile: "work" })).toMatchObject({
      pluginInstalled: true,
      packagePath,
    });
  });
  it("readDshInstallState reports not-installed without a profile and falls back to ~/.dsh", () => {
    // No profile at all → cannot resolve which workspace, so not-installed.
    expect(readDshInstallState({ env: { DSH_HOME: "/nope" } }).pluginInstalled).toBe(false);
    // DSH_HOME + HOME unset → falls back to <home>/.dsh, which won't have the bundle.
    expect(readDshInstallState({ env: {}, profile: "work" }).pluginInstalled).toBe(false);
  });
});
