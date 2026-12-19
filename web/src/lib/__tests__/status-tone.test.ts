// @vitest-environment jsdom
import { describe, expect, it } from "vitest";
import {
  PROPOSAL_STATUS_TONE,
  TASK_STATUS_TONE,
  TONE_BADGE,
  TONE_BORDER,
  TONE_SOLID,
  TONE_TEXT,
  toneColor,
  toneForTask,
  type StatusTone, resolveTokenColor, resolveToneColor } from "../status-tone";

const TONES = Object.keys(TONE_BADGE) as StatusTone[];

describe("status-tone", () => {
  it("every tone is defined in every class map", () => {
    for (const map of [TONE_BADGE, TONE_SOLID, TONE_TEXT, TONE_BORDER]) {
      expect(Object.keys(map).sort()).toEqual([...TONES].sort());
    }
  });

  it("lifecycle maps only reference known tones and never hardcode hex", () => {
    for (const tone of [...Object.values(TASK_STATUS_TONE), ...Object.values(PROPOSAL_STATUS_TONE)]) {
      expect(TONES).toContain(tone);
    }
    for (const cls of Object.values(TONE_BADGE)) expect(cls).not.toMatch(/#[0-9a-f]{3,6}/i);
  });

  it("falls back to neutral and builds theme-aware css colors", () => {
    expect(toneForTask("nope")).toBe("neutral");
    expect(toneColor("success")).toBe("hsl(var(--success))");
    expect(toneColor("info", 0.5)).toBe("hsl(var(--info) / 0.5)");
  });
});

describe("resolveTokenColor / resolveToneColor", () => {
  it("reads the live CSS token and honors alpha", () => {
    document.documentElement.style.setProperty("--success", "142 71% 29%");
    expect(resolveToneColor("success")).toBe("hsl(142 71% 29%)");
    expect(resolveToneColor("success", 0.14)).toBe("hsl(142 71% 29% / 0.14)");
    document.documentElement.style.setProperty("--card", "0 0% 100%");
    expect(resolveTokenColor("--card")).toBe("hsl(0 0% 100%)");
  });

  it("falls back to a grey when the token is missing", () => {
    expect(resolveTokenColor("--does-not-exist")).toBe("hsl(215 16% 42%)");
  });
});
