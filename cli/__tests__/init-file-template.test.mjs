// cli/__tests__/init-file-template.test.mjs
// Covers the kiro native file-template installer (spec: agent-plugin-install
// "kiro plugin installed via a native cross-platform file-template"):
//   - cli/init/file-template.mjs pure helpers + installFileTemplate (temp dir +
//     a FAKED fetch — never hits the network),
//   - installKiro / readKiroInstallState in cli/init/install-methods.mjs,
//   - and that the shared kiro manifest is readable + non-empty. The manifest is
//     now owned SOLELY by file-template.mjs — install-kiro.sh is a deprecation
//     stub with no manifest, so the old bash-side parity assertion is gone.
import { describe, it, expect } from "vitest";
import { mkdtempSync, mkdirSync, writeFileSync, readFileSync, existsSync, readdirSync, statSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import {
  parseManifest,
  readKiroManifestFile,
  normalizeAssetBase,
  substituteFoundryBin,
  mergeFoundryServer,
  installFileTemplate,
  KIRO_MANIFEST_URL,
} from "../init/file-template.mjs";
import { installKiro, readKiroInstallState } from "../init/install-methods.mjs";
import { OUTCOME_ACTIONS } from "../init/contracts.mjs";

const { INSTALLED, REPAIRED, SKIPPED, FAILED } = OUTCOME_ACTIONS;

const tmp = (p) => mkdtempSync(join(tmpdir(), p));

// A small SYNTHETIC manifest so tests control the exact asset set (3 skills / 1
// reviewer / 1 hook). Comment + blank lines exercise the parser's skips.
const SYNTH_MANIFEST = `# Foundry kiro manifest (test)
skill foundry-idea
skill foundry-yolo
skill foundry-orchestrate

reviewer foundry-task-reviewer
hook on-stop.sh
bogus should-be-ignored
`;

const FOUNDRY_JSON_TEMPLATE = JSON.stringify(
  { name: "foundry", hooks: { stop: [{ command: "__FOUNDRY_BIN__/on-stop.sh" }] } },
  null,
  2,
);

const MCP_TEMPLATE = JSON.stringify(
  {
    mcpServers: {
      foundry: {
        type: "http",
        url: "${FOUNDRY_URL}/api/mcp",
        headers: { Authorization: "Bearer ${env:FOUNDRY_API_KEY}" },
        disabled: false,
      },
    },
  },
  null,
  2,
);

/** Build the full route table (rel-suffix -> content) for a valid template. */
function fullRoutes(manifestText = SYNTH_MANIFEST) {
  const { skills, reviewerAgents, hookScripts } = parseManifest(manifestText);
  const routes = {
    "/kiro-plugin/manifest.txt": manifestText,
    "/kiro-plugin/.kiro/settings/mcp.json": MCP_TEMPLATE,
    "/kiro-plugin/.kiro/steering/foundry.md": "# steering",
    "/kiro-plugin/.kiro/agents/foundry.md": "# main agent prompt",
    "/kiro-plugin/.kiro/agents/foundry.json": FOUNDRY_JSON_TEMPLATE,
  };
  for (const a of reviewerAgents) routes[`/kiro-plugin/.kiro/agents/${a}.json`] = `{"name":"${a}"}`;
  for (const s of skills) routes[`/kiro-plugin/.kiro/skills/${s}/SKILL.md`] = `# ${s}`;
  for (const h of hookScripts) routes[`/kiro-plugin/bin/${h}`] = `#!/usr/bin/env bash\n# ${h}\n`;
  return routes;
}

/** A fake `fetch` serving `routes`, optionally 404ing any URL containing `fail`. */
function makeFetch(routes, { fail } = {}) {
  const seen = [];
  const impl = async (url) => {
    seen.push(url);
    if (fail && url.includes(fail)) return { ok: false, status: 404, text: async () => "not found" };
    for (const suffix of Object.keys(routes)) {
      if (url.endsWith(suffix)) return { ok: true, status: 200, text: async () => routes[suffix] };
    }
    return { ok: false, status: 404, text: async () => "no route" };
  };
  impl.seen = seen;
  return impl;
}

describe("parseManifest", () => {
  it("splits kind/name lines, ignoring blanks, comments, and unknown kinds", () => {
    expect(parseManifest(SYNTH_MANIFEST)).toEqual({
      skills: ["foundry-idea", "foundry-yolo", "foundry-orchestrate"],
      reviewerAgents: ["foundry-task-reviewer"],
      hookScripts: ["on-stop.sh"],
    });
  });
  it("returns empty lists for empty / all-comment input", () => {
    expect(parseManifest("")).toEqual({ skills: [], reviewerAgents: [], hookScripts: [] });
    expect(parseManifest("# only\n#comments\n")).toEqual({ skills: [], reviewerAgents: [], hookScripts: [] });
    expect(parseManifest(null)).toEqual({ skills: [], reviewerAgents: [], hookScripts: [] });
  });
  it("skips a kind with no name token", () => {
    expect(parseManifest("skill\nhook \n").hookScripts).toEqual([]);
  });
});

describe("normalizeAssetBase", () => {
  it("strips a trailing /api/mcp and any trailing slash", () => {
    expect(normalizeAssetBase("https://x.dev/api/mcp")).toBe("https://x.dev");
    expect(normalizeAssetBase("https://x.dev/api/mcp/")).toBe("https://x.dev");
    expect(normalizeAssetBase("https://x.dev/")).toBe("https://x.dev");
    expect(normalizeAssetBase("http://localhost:8637")).toBe("http://localhost:8637");
  });
  it("throws (naming the problem) on empty or non-http(s) input", () => {
    expect(() => normalizeAssetBase("")).toThrow(/FOUNDRY_URL is not set/);
    expect(() => normalizeAssetBase("ftp://x")).toThrow(/http/);
  });
});

describe("substituteFoundryBin", () => {
  it("replaces every __FOUNDRY_BIN__ with the absolute path", () => {
    const out = substituteFoundryBin(FOUNDRY_JSON_TEMPLATE, "/home/u/.kiro/foundry-bin");
    expect(out).toContain("/home/u/.kiro/foundry-bin/on-stop.sh");
    expect(out).not.toContain("__FOUNDRY_BIN__");
  });
  it("throws loudly if a placeholder would survive substitution", () => {
    // A replacement value that itself re-introduces the token proves the guard fires.
    expect(() => substituteFoundryBin("x __FOUNDRY_BIN__ y", "/a/__FOUNDRY_BIN__/b")).toThrow(/not fully substituted/);
  });
  it("is a no-op (no throw) when there is no placeholder", () => {
    expect(substituteFoundryBin('{"a":1}', "/bin")).toBe('{"a":1}');
  });
});

describe("mergeFoundryServer", () => {
  const server = { type: "http", url: "${FOUNDRY_URL}/api/mcp" };
  it("creates a fresh document from empty input", () => {
    const merged = JSON.parse(mergeFoundryServer("", server));
    expect(merged.mcpServers.foundry).toEqual(server);
  });
  it("preserves pre-existing servers", () => {
    const existing = JSON.stringify({ mcpServers: { other: { type: "stdio" } }, someUserKey: 1 });
    const merged = JSON.parse(mergeFoundryServer(existing, server));
    expect(merged.mcpServers.other).toEqual({ type: "stdio" });
    expect(merged.mcpServers.foundry).toEqual(server);
    expect(merged.someUserKey).toBe(1);
  });
  it("recovers when mcpServers is a non-object / the doc is an array", () => {
    expect(JSON.parse(mergeFoundryServer(JSON.stringify({ mcpServers: 7 }), server)).mcpServers.foundry).toEqual(server);
    expect(JSON.parse(mergeFoundryServer("[1,2]", server)).mcpServers.foundry).toEqual(server);
  });
  it("throws on invalid existing JSON (never clobbers an unparseable file)", () => {
    expect(() => mergeFoundryServer("{ not json", server)).toThrow(/not valid JSON/);
  });
});

describe("installFileTemplate (temp dir + faked fetch)", () => {
  it("downloads, writes the tree, substitutes __FOUNDRY_BIN__, and merges the foundry server", async () => {
    const kiroDir = join(tmp("kiro-"), ".kiro");
    const fetchImpl = makeFetch(fullRoutes());
    const logs = [];
    const res = await installFileTemplate({ foundryUrl: "https://x.dev/api/mcp", kiroDir, fetchImpl, log: (m) => logs.push(m) });

    expect(res).toMatchObject({ skills: 3, reviewerAgents: 1, hookScripts: 1 });
    expect(logs.join("\n")).toContain(kiroDir); // log hook fired
    // skills + reviewer + main agent + steering
    expect(existsSync(join(kiroDir, "skills", "foundry-idea", "SKILL.md"))).toBe(true);
    expect(existsSync(join(kiroDir, "skills", "foundry-yolo", "SKILL.md"))).toBe(true);
    expect(existsSync(join(kiroDir, "skills", "foundry-orchestrate", "SKILL.md"))).toBe(true);
    expect(existsSync(join(kiroDir, "agents", "foundry-task-reviewer.json"))).toBe(true);
    expect(existsSync(join(kiroDir, "agents", "foundry.md"))).toBe(true);
    expect(existsSync(join(kiroDir, "steering", "foundry.md"))).toBe(true);

    // __FOUNDRY_BIN__ concretized to the absolute foundry-bin path (no survivor)
    const agent = readFileSync(join(kiroDir, "agents", "foundry.json"), "utf8");
    expect(agent).toContain(join(kiroDir, "foundry-bin", "on-stop.sh"));
    expect(agent).not.toContain("__FOUNDRY_BIN__");

    // hook dropped into foundry-bin/ and (on POSIX) executable
    const hook = join(kiroDir, "foundry-bin", "on-stop.sh");
    expect(existsSync(hook)).toBe(true);
    if (process.platform !== "win32") expect(statSync(hook).mode & 0o111).toBeGreaterThan(0);

    // foundry server merged: url is BAKED to the concrete endpoint (kiro can't
    // interpolate a bare ${FOUNDRY_URL} in the url field → "relative URL without a
    // base"), while the API key STAYS the ${env:...} ref kiro does resolve.
    const mcp = JSON.parse(readFileSync(join(kiroDir, "settings", "mcp.json"), "utf8"));
    expect(mcp.mcpServers.foundry.url).toBe("https://x.dev/api/mcp");
    expect(mcp.mcpServers.foundry.url).not.toContain("${"); // no un-interpolable token
    expect(mcp.mcpServers.foundry.url).toMatch(/^https?:\/\//); // absolute (has a scheme)
    expect(mcp.mcpServers.foundry.headers.Authorization).toBe("Bearer ${env:FOUNDRY_API_KEY}");
  });

  it("preserves a pre-existing user server and backs up settings/mcp.json first", async () => {
    const kiroDir = join(tmp("kiro-"), ".kiro");
    mkdirSync(join(kiroDir, "settings"), { recursive: true });
    writeFileSync(
      join(kiroDir, "settings", "mcp.json"),
      JSON.stringify({ mcpServers: { mine: { type: "stdio" } } }),
    );
    const backups = [];
    await installFileTemplate({
      foundryUrl: "https://x.dev",
      kiroDir,
      fetchImpl: makeFetch(fullRoutes()),
      backup: (p) => backups.push(p),
    });
    expect(backups).toEqual([join(kiroDir, "settings", "mcp.json")]);
    const mcp = JSON.parse(readFileSync(join(kiroDir, "settings", "mcp.json"), "utf8"));
    expect(mcp.mcpServers.mine).toEqual({ type: "stdio" });
    expect(mcp.mcpServers.foundry).toBeTruthy();
  });

  it("skips chmod on win32 (still writes the hook)", async () => {
    const kiroDir = join(tmp("kiro-"), ".kiro");
    await installFileTemplate({ foundryUrl: "https://x.dev", kiroDir, fetchImpl: makeFetch(fullRoutes()), platform: "win32" });
    expect(existsSync(join(kiroDir, "foundry-bin", "on-stop.sh"))).toBe(true);
  });

  it("aborts naming the unreachable URL and leaves NO partial drop", async () => {
    const kiroDir = join(tmp("kiro-"), ".kiro");
    const fetchImpl = makeFetch(fullRoutes(), { fail: "skills/foundry-yolo/SKILL.md" });
    await expect(
      installFileTemplate({ foundryUrl: "https://x.dev", kiroDir, fetchImpl }),
    ).rejects.toThrow(/foundry-yolo\/SKILL\.md/);
    // Phase 1 is fetch-into-memory only — a failed fetch must not have written anything.
    expect(existsSync(join(kiroDir, "agents"))).toBe(false);
    expect(existsSync(join(kiroDir, "settings", "mcp.json"))).toBe(false);
  });

  it("fails when the instance serves an empty manifest", async () => {
    const kiroDir = join(tmp("kiro-"), ".kiro");
    const routes = { ...fullRoutes(), "/kiro-plugin/manifest.txt": "# nothing\n" };
    await expect(
      installFileTemplate({ foundryUrl: "https://x.dev", kiroDir, fetchImpl: makeFetch(routes) }),
    ).rejects.toThrow(/resolved no assets/);
  });

  it("fails when the mcp.json template has no mcpServers.foundry entry", async () => {
    const kiroDir = join(tmp("kiro-"), ".kiro");
    const routes = { ...fullRoutes(), "/kiro-plugin/.kiro/settings/mcp.json": JSON.stringify({ mcpServers: {} }) };
    await expect(
      installFileTemplate({ foundryUrl: "https://x.dev", kiroDir, fetchImpl: makeFetch(routes) }),
    ).rejects.toThrow(/no mcpServers\.foundry/);
  });

  it("fails when the mcp.json template is not valid JSON", async () => {
    const kiroDir = join(tmp("kiro-"), ".kiro");
    const routes = { ...fullRoutes(), "/kiro-plugin/.kiro/settings/mcp.json": "{ not json" };
    await expect(
      installFileTemplate({ foundryUrl: "https://x.dev", kiroDir, fetchImpl: makeFetch(routes) }),
    ).rejects.toThrow(/not valid JSON/);
  });

  it("fails on a network-level fetch error (rejected promise) naming the URL", async () => {
    const kiroDir = join(tmp("kiro-"), ".kiro");
    const fetchImpl = async (url) => {
      throw new Error("ECONNREFUSED " + url);
    };
    await expect(
      installFileTemplate({ foundryUrl: "https://x.dev", kiroDir, fetchImpl }),
    ).rejects.toThrow(/manifest\.txt/);
  });

  it("throws when neither an injected fetch nor a global fetch is available", async () => {
    const kiroDir = join(tmp("kiro-"), ".kiro");
    const savedFetch = globalThis.fetch;
    // Force the no-fetch branch: omit fetchImpl AND remove the global fallback.
    globalThis.fetch = undefined;
    try {
      await expect(installFileTemplate({ foundryUrl: "https://x.dev", kiroDir })).rejects.toThrow(
        /no fetch implementation/,
      );
    } finally {
      globalThis.fetch = savedFetch;
    }
  });
});

/** Build a StepContext-like object for installKiro. */
function kiroCtx({ state = {}, env = {}, fetchImpl, backup, flags, platform } = {}) {
  return {
    agentId: "kiro",
    env,
    flags,
    fetch: fetchImpl,
    backup,
    platform,
    adapter: { id: "kiro", installPlugin: () => {}, readInstallState: () => state },
  };
}

describe("installKiro", () => {
  it("SKIPPED (no fetch) when the state reader reports fully installed", async () => {
    const fetchImpl = makeFetch(fullRoutes());
    const res = await installKiro(kiroCtx({ state: { pluginInstalled: true }, env: { FOUNDRY_URL: "https://x.dev" }, fetchImpl }));
    expect(res.action).toBe(SKIPPED);
    expect(fetchImpl.seen).toHaveLength(0);
  });

  it("refreshes a complete installed template, replaces Foundry assets, and merge-preserves MCP config", async () => {
    const kiroDir = join(tmp("kiro-refresh-"), ".kiro");
    mkdirSync(join(kiroDir, "skills", "foundry-idea"), { recursive: true });
    mkdirSync(join(kiroDir, "agents"), { recursive: true });
    mkdirSync(join(kiroDir, "settings"), { recursive: true });
    writeFileSync(join(kiroDir, "skills", "foundry-idea", "SKILL.md"), "# stale");
    writeFileSync(join(kiroDir, "agents", "foundry.json"), '{"stale":true}');
    writeFileSync(
      join(kiroDir, "settings", "mcp.json"),
      JSON.stringify({ mcpServers: { foundry: { stale: true }, mine: { type: "stdio" } } }),
    );
    const backups = [];
    const res = await installKiro(kiroCtx({
      state: { pluginInstalled: true, skillsPresent: true, agentPresent: true, mcpServerPresent: true },
      env: { FOUNDRY_URL: "https://x.dev", KIRO_DIR: kiroDir },
      flags: { updateInstalled: true },
      fetchImpl: makeFetch(fullRoutes()),
      backup: (p) => backups.push(p),
    }));
    expect(res.action).toBe(REPAIRED);
    expect(readFileSync(join(kiroDir, "skills", "foundry-idea", "SKILL.md"), "utf8")).toBe("# foundry-idea");
    expect(readFileSync(join(kiroDir, "skills", "foundry-orchestrate", "SKILL.md"), "utf8")).toBe("# foundry-orchestrate");
    const mcp = JSON.parse(readFileSync(join(kiroDir, "settings", "mcp.json"), "utf8"));
    expect(mcp.mcpServers.mine).toEqual({ type: "stdio" });
    expect(mcp.mcpServers.foundry.url).toBe("https://x.dev/api/mcp");
    expect(mcp.mcpServers.foundry.headers.Authorization).toBe("Bearer ${env:FOUNDRY_API_KEY}");
    expect(backups).toEqual([join(kiroDir, "settings", "mcp.json")]);
  });

  it("FAILED when no Foundry URL is resolvable (nothing to download from)", async () => {
    const res = await installKiro(kiroCtx({ state: { pluginInstalled: false }, env: {} }));
    expect(res.action).toBe(FAILED);
    expect(res.detail).toMatch(/FOUNDRY_URL|Foundry URL/);
  });

  it("INSTALLED end-to-end with an injected fetch + KIRO_DIR override", async () => {
    const kiroDir = join(tmp("kiro-"), "kroot");
    const res = await installKiro(
      kiroCtx({
        state: { pluginInstalled: false },
        env: { FOUNDRY_URL: "https://x.dev/api/mcp", KIRO_DIR: kiroDir },
        fetchImpl: makeFetch(fullRoutes()),
      }),
    );
    expect(res.action).toBe(INSTALLED);
    expect(existsSync(join(kiroDir, "agents", "foundry.json"))).toBe(true);
    expect(existsSync(join(kiroDir, "settings", "mcp.json"))).toBe(true);
  });

  it("REPAIRED when some foundry assets already exist (delta re-run)", async () => {
    const kiroDir = join(tmp("kiro-"), "kroot");
    const res = await installKiro(
      kiroCtx({
        state: { pluginInstalled: false, agentPresent: true, skillsPresent: false, mcpServerPresent: false },
        env: { FOUNDRY_URL: "https://x.dev", KIRO_DIR: kiroDir },
        fetchImpl: makeFetch(fullRoutes()),
      }),
    );
    expect(res.action).toBe(REPAIRED);
  });

  it("resolves the URL from flags.url when FOUNDRY_URL is unset", async () => {
    const kiroDir = join(tmp("kiro-"), "kroot");
    const res = await installKiro(
      kiroCtx({
        state: { pluginInstalled: false },
        env: { KIRO_DIR: kiroDir },
        flags: { url: "https://flag.dev" },
        fetchImpl: makeFetch(fullRoutes()),
      }),
    );
    expect(res.action).toBe(INSTALLED);
  });

  it("FAILED (naming the URL) when the instance is unreachable", async () => {
    const kiroDir = join(tmp("kiro-"), "kroot");
    const res = await installKiro(
      kiroCtx({
        state: { pluginInstalled: false },
        env: { FOUNDRY_URL: "https://x.dev", KIRO_DIR: kiroDir },
        fetchImpl: makeFetch(fullRoutes(), { fail: "manifest.txt" }),
      }),
    );
    expect(res.action).toBe(FAILED);
    expect(res.detail).toMatch(/manifest\.txt/);
  });
});

describe("readKiroInstallState (temp fixtures)", () => {
  function seed(kiroDir, { skill, agent, mcpServer } = {}) {
    if (skill) {
      mkdirSync(join(kiroDir, "skills", "foundry-idea"), { recursive: true });
      writeFileSync(join(kiroDir, "skills", "foundry-idea", "SKILL.md"), "# idea");
    }
    if (agent) {
      mkdirSync(join(kiroDir, "agents"), { recursive: true });
      writeFileSync(join(kiroDir, "agents", "foundry.json"), "{}");
    }
    if (mcpServer) {
      mkdirSync(join(kiroDir, "settings"), { recursive: true });
      writeFileSync(join(kiroDir, "settings", "mcp.json"), JSON.stringify({ mcpServers: { foundry: {} } }));
    }
  }

  it("reports installed only when skills + agent + mcp server are all present", () => {
    const kiroDir = join(tmp("kiro-"), ".kiro");
    seed(kiroDir, { skill: true, agent: true, mcpServer: true });
    expect(readKiroInstallState({ env: { KIRO_DIR: kiroDir } })).toMatchObject({
      pluginInstalled: true,
      skillsPresent: true,
      agentPresent: true,
      mcpServerPresent: true,
    });
  });

  it("reports a partial (agent only) as not-installed but flags the present pieces", () => {
    const kiroDir = join(tmp("kiro-"), ".kiro");
    seed(kiroDir, { agent: true });
    expect(readKiroInstallState({ env: { KIRO_DIR: kiroDir } })).toMatchObject({
      pluginInstalled: false,
      skillsPresent: false,
      agentPresent: true,
      mcpServerPresent: false,
    });
  });

  it("reports all-false for an empty / missing kiro dir", () => {
    const kiroDir = join(tmp("kiro-"), "empty-kiro");
    expect(readKiroInstallState({ env: { KIRO_DIR: kiroDir } })).toEqual({
      marketplaceRegistered: false,
      pluginInstalled: false,
      skillsPresent: false,
      agentPresent: false,
      mcpServerPresent: false,
    });
  });
});

describe("kiro manifest (owned solely by file-template.mjs)", () => {
  it("readKiroManifestFile resolves a non-empty asset set from the shared file", () => {
    // install-kiro.sh is now a deprecation stub with no manifest of its own, so
    // the manifest is single-sourced here. Guard against an empty parse.
    const js = readKiroManifestFile();
    expect(js.skills.length).toBeGreaterThan(0);
    expect(js.reviewerAgents.length).toBeGreaterThan(0);
    expect(js.hookScripts.length).toBeGreaterThan(0);
  });

  it("lists every skill shipped in the Kiro template", () => {
    const manifestSkills = [...readKiroManifestFile().skills].sort();
    const skillsDir = fileURLToPath(new URL(".kiro/skills/", KIRO_MANIFEST_URL));
    const templateSkills = readdirSync(skillsDir, { withFileTypes: true })
      .filter((entry) => entry.isDirectory() && existsSync(join(skillsDir, entry.name, "SKILL.md")))
      .map((entry) => entry.name)
      .sort();
    expect(manifestSkills).toEqual(templateSkills);
  });

  // The skill parity check above had no hook counterpart, which is how
  // bin/resolve-spec-mode.sh shipped in-repo but never reached an installed
  // .kiro/foundry-bin/ — the spawn hook then sourced a file that did not exist.
  // Every executable in bin/ must be listed, so a new helper cannot be added
  // without also being installed.
  it("lists every hook script shipped in the Kiro template", () => {
    const manifestHooks = [...readKiroManifestFile().hookScripts].sort();
    const binDir = fileURLToPath(new URL("bin/", KIRO_MANIFEST_URL));
    const templateHooks = readdirSync(binDir, { withFileTypes: true })
      .filter((entry) => entry.isFile() && entry.name.endsWith(".sh"))
      .map((entry) => entry.name)
      .sort();
    expect(manifestHooks).toEqual(templateHooks);
  });

  // The third and last variable kind. `agents/foundry.json` + `agents/foundry.md`
  // are installed at FIXED paths by installKiroTemplate, so they are deliberately
  // absent from the manifest; every OTHER agent json is fetched only because the
  // manifest names it. Without this, a fourth reviewer would ship in-repo and be
  // referenced by the skills while never landing in an installed tree — the same
  // silent-omission failure the skill and hook checks above exist to prevent.
  it("lists every reviewer agent shipped in the Kiro template", () => {
    const manifestReviewers = [...readKiroManifestFile().reviewerAgents].sort();
    const agentsDir = fileURLToPath(new URL(".kiro/agents/", KIRO_MANIFEST_URL));
    const FIXED_PATH_AGENTS = new Set(["foundry.json"]);
    const templateReviewers = readdirSync(agentsDir, { withFileTypes: true })
      .filter(
        (entry) =>
          entry.isFile() && entry.name.endsWith(".json") && !FIXED_PATH_AGENTS.has(entry.name),
      )
      .map((entry) => entry.name.replace(/\.json$/, ""))
      .sort();
    expect(manifestReviewers).toEqual(templateReviewers);
  });

  it("readKiroManifestFile reads the repo manifest at its canonical path", () => {
    expect(existsSync(fileURLToPath(KIRO_MANIFEST_URL))).toBe(true);
  });
});
