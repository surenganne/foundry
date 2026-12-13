import { describe, it, expect, vi } from "vitest";
import {
  resolveConfig,
  validateConfigWithWarnings,
  CONFIG_FILE_PATH,
  CONFIG_KEY_PATH,
  type FoundryPluginConfig,
} from "../config.js";

describe("resolveConfig", () => {
  it("returns undefined for missing foundryUrl/apiKey", () => {
    const cfg = resolveConfig(undefined);
    expect(cfg.foundryUrl).toBeUndefined();
    expect(cfg.apiKey).toBeUndefined();
  });

  it("passes through provided values", () => {
    const cfg = resolveConfig({
      foundryUrl: "https://foundry.example.com",
      apiKey: "fnd_abc",
    });
    expect(cfg.foundryUrl).toBe("https://foundry.example.com");
    expect(cfg.apiKey).toBe("fnd_abc");
  });

  it("coerces empty-string url/key to undefined", () => {
    const cfg = resolveConfig({ foundryUrl: "", apiKey: "" });
    expect(cfg.foundryUrl).toBeUndefined();
    expect(cfg.apiKey).toBeUndefined();
  });

  it("ignores unknown extra keys in the raw bag", () => {
    const cfg = resolveConfig({ foundryUrl: "https://c.example.com", apiKey: "fnd_x", extra: 1 });
    expect(cfg).toEqual({ foundryUrl: "https://c.example.com", apiKey: "fnd_x" });
  });
});

describe("validateConfigWithWarnings", () => {
  function makeLogger() {
    return { warn: vi.fn() };
  }

  it("returns true and does not warn when both required fields present", () => {
    const logger = makeLogger();
    const cfg: FoundryPluginConfig = {
      foundryUrl: "https://c.example.com",
      apiKey: "fnd_x",
    };
    expect(validateConfigWithWarnings(cfg, logger)).toBe(true);
    expect(logger.warn).not.toHaveBeenCalled();
  });

  it("returns false and warns naming foundryUrl when missing", () => {
    const logger = makeLogger();
    const cfg: FoundryPluginConfig = {
      apiKey: "fnd_x",
    };
    expect(validateConfigWithWarnings(cfg, logger)).toBe(false);
    expect(logger.warn).toHaveBeenCalledOnce();
    expect(logger.warn.mock.calls[0][0]).toContain("foundryUrl");
    expect(logger.warn.mock.calls[0][0]).not.toContain('"apiKey"');
  });

  it("returns false and warns naming apiKey when missing", () => {
    const logger = makeLogger();
    const cfg: FoundryPluginConfig = {
      foundryUrl: "https://c.example.com",
    };
    expect(validateConfigWithWarnings(cfg, logger)).toBe(false);
    expect(logger.warn.mock.calls[0][0]).toContain("apiKey");
  });

  it("names both fields when both missing, referencing the config path", () => {
    const logger = makeLogger();
    const cfg: FoundryPluginConfig = {};
    expect(validateConfigWithWarnings(cfg, logger)).toBe(false);
    const msg = logger.warn.mock.calls[0][0];
    expect(msg).toContain("foundryUrl");
    expect(msg).toContain("apiKey");
    expect(msg).toContain(CONFIG_KEY_PATH);
    expect(msg).toContain(CONFIG_FILE_PATH);
  });
});
