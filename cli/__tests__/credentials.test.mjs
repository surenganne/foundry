// cli/__tests__/credentials.test.mjs
// Covers cli-auth spec "Layered credential and address resolution".
import { resolve } from "node:path";
import { describe, it, expect } from "vitest";
import { resolveCredentials, loginFilePath, claudeSettingsPath } from "../credentials.mjs";

const LOGIN_PATH = "/home/u/.foundry/daemon.json";
const SETTINGS_PATH = "/home/u/.claude/settings.json";

/** Build deps with a fake filesystem keyed by path. */
function deps({ env = {}, files = {} } = {}) {
  return {
    env,
    loginPath: LOGIN_PATH,
    settingsPath: SETTINGS_PATH,
    readJson: (p) => (p in files ? files[p] : null),
  };
}

describe("resolveCredentials precedence", () => {
  it("flags win over all other sources", () => {
    const r = resolveCredentials(
      { url: "https://flag", apiKey: "fnd_flag" },
      deps({
        env: { FOUNDRY_URL: "https://env", FOUNDRY_API_KEY: "fnd_env" },
        files: {
          [LOGIN_PATH]: { url: "https://file", apiKey: "fnd_file" },
          [SETTINGS_PATH]: { env: { FOUNDRY_URL: "https://plug", FOUNDRY_API_KEY: "fnd_plug" } },
        },
      })
    );
    expect(r).toEqual({ url: "https://flag", apiKey: "fnd_flag", source: "flag" });
  });

  it("env used when no flags", () => {
    const r = resolveCredentials(
      {},
      deps({
        env: { FOUNDRY_URL: "https://env", FOUNDRY_API_KEY: "fnd_env" },
        files: { [LOGIN_PATH]: { url: "https://file", apiKey: "fnd_file" } },
      })
    );
    expect(r).toEqual({ url: "https://env", apiKey: "fnd_env", source: "env" });
  });

  it("login file used when no flags or env", () => {
    const r = resolveCredentials(
      {},
      deps({ files: { [LOGIN_PATH]: { url: "https://file", apiKey: "fnd_file" } } })
    );
    expect(r).toEqual({ url: "https://file", apiKey: "fnd_file", source: "login-file" });
  });

  it("login file falls back to agents[0] when the flat top-level pair is absent (deprecated)", () => {
    const r = resolveCredentials(
      {},
      deps({
        files: {
          [LOGIN_PATH]: {
            cwds: ["/repo"],
            agents: [
              { url: "https://a0", apiKey: "fnd_a0", agentType: "claude-code" },
              { url: "https://a1", apiKey: "fnd_a1", agentType: "kiro" },
            ],
          },
        },
      })
    );
    expect(r).toEqual({ url: "https://a0", apiKey: "fnd_a0", source: "login-file" });
  });

  it("flat top-level pair still wins over agents[] when present", () => {
    const r = resolveCredentials(
      {},
      deps({
        files: {
          [LOGIN_PATH]: { url: "https://flat", apiKey: "fnd_flat", agents: [{ url: "https://a0", apiKey: "fnd_a0" }] },
        },
      })
    );
    expect(r).toEqual({ url: "https://flat", apiKey: "fnd_flat", source: "login-file" });
  });

  it("plugin settings env block used as last resort", () => {
    const r = resolveCredentials(
      {},
      deps({
        files: { [SETTINGS_PATH]: { env: { FOUNDRY_URL: "https://plug", FOUNDRY_API_KEY: "fnd_plug" } } },
      })
    );
    expect(r).toEqual({ url: "https://plug", apiKey: "fnd_plug", source: "plugin-fallback" });
  });

  it("partial pair at a higher tier falls through to the next complete source", () => {
    // env has only a URL; login file is complete → login file wins.
    const r = resolveCredentials(
      {},
      deps({
        env: { FOUNDRY_URL: "https://env-only" },
        files: { [LOGIN_PATH]: { url: "https://file", apiKey: "fnd_file" } },
      })
    );
    expect(r.source).toBe("login-file");
  });

  it("blank/whitespace values are treated as absent", () => {
    const r = resolveCredentials(
      { url: "  ", apiKey: "" },
      deps({ env: { FOUNDRY_URL: "https://env", FOUNDRY_API_KEY: "fnd_env" } })
    );
    expect(r.source).toBe("env");
  });

  it("malformed login file does not throw and falls through", () => {
    // login file path returns null (as if JSON.parse failed); settings has the pair.
    const r = resolveCredentials(
      {},
      {
        env: {},
        loginPath: LOGIN_PATH,
        settingsPath: SETTINGS_PATH,
        readJson: (p) =>
          p === SETTINGS_PATH
            ? { env: { FOUNDRY_URL: "https://plug", FOUNDRY_API_KEY: "fnd_plug" } }
            : null,
      }
    );
    expect(r.source).toBe("plugin-fallback");
  });
});

describe("resolveCredentials failure", () => {
  it("throws a single actionable error listing every source tried", () => {
    let err;
    try {
      resolveCredentials({}, deps({ env: {}, files: {} }));
    } catch (e) {
      err = e;
    }
    expect(err).toBeInstanceOf(Error);
    const msg = err.message;
    // Lists all four sources in order
    expect(msg).toContain("--url/--api-key flags");
    expect(msg).toContain("FOUNDRY_URL / FOUNDRY_API_KEY environment variables");
    expect(msg).toContain("login file");
    expect(msg).toContain("Claude Code plugin config");
    // And tells the user how to supply credentials
    expect(msg).toContain("foundry login");
  });
});

describe("path helpers", () => {
  it("loginFilePath ends with .foundry/daemon.json", () => {
    expect(loginFilePath().replace(/\\/g, "/")).toMatch(/\.foundry\/daemon\.json$/);
  });
  it("loginFilePath honors an explicit daemon config path", () => {
    const previous = process.env.FOUNDRY_DAEMON_CONFIG_PATH;
    try {
      process.env.FOUNDRY_DAEMON_CONFIG_PATH = "/tmp/foundry-test/.foundry/daemon.json";
      expect(loginFilePath().replace(/\\/g, "/")).toBe(
        resolve("/tmp/foundry-test/.foundry/daemon.json").replace(/\\/g, "/"),
      );
    } finally {
      if (previous === undefined) delete process.env.FOUNDRY_DAEMON_CONFIG_PATH;
      else process.env.FOUNDRY_DAEMON_CONFIG_PATH = previous;
    }
  });
  it("claudeSettingsPath ends with .claude/settings.json", () => {
    expect(claudeSettingsPath().replace(/\\/g, "/")).toMatch(/\.claude\/settings\.json$/);
  });
  it("claudeSettingsPath honors an explicit settings path", () => {
    const previous = process.env.FOUNDRY_CLAUDE_SETTINGS_PATH;
    try {
      process.env.FOUNDRY_CLAUDE_SETTINGS_PATH =
        "/tmp/foundry-test/.claude/settings.json";
      expect(claudeSettingsPath().replace(/\\/g, "/")).toBe(
        resolve("/tmp/foundry-test/.claude/settings.json").replace(/\\/g, "/"),
      );
    } finally {
      if (previous === undefined) delete process.env.FOUNDRY_CLAUDE_SETTINGS_PATH;
      else process.env.FOUNDRY_CLAUDE_SETTINGS_PATH = previous;
    }
  });
});
