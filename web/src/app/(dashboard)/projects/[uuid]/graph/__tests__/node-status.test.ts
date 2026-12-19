// src/app/(dashboard)/projects/[uuid]/graph/__tests__/node-status.test.ts
//
// Unit tests for the shared resource-graph status presentation module. The
// canvas resolves `tone` at paint time and the DOM badge uses `colorClass`;
// the invariant is that both derive from the SAME tone, and that no hex
// literal leaks back in.

import { describe, it, expect } from "vitest";
import {
  KNOWN_STATUS_VALUES,
  PROPOSAL_STATUS_COLOR,
  STATUS_UNKNOWN_SENTINEL,
  TASK_STATUS_COLOR,
  UNKNOWN_FALLBACK,
  resolveNodeStatusVisual,
} from "../node-status";
import { TONE_BADGE } from "@/lib/status-tone";
import type { ResourceGraphNodeType } from "@/types/api";

const TYPES: ResourceGraphNodeType[] = ["idea", "proposal", "task", "document"];

describe("resolveNodeStatusVisual — tone parity", () => {
  it("every known status resolves to { labelKey, tone } with the tone's badge class and no hex", () => {
    for (const type of TYPES) {
      for (const value of KNOWN_STATUS_VALUES[type]) {
        const visual = resolveNodeStatusVisual(type, value);
        expect(visual.labelKey, `${type}/${value}: labelKey`).toBeTruthy();
        expect(visual.colorClass, `${type}/${value}: colorClass`).toBe(TONE_BADGE[visual.tone]);
        expect(visual.colorClass, `${type}/${value}: no hex`).not.toMatch(/#[0-9A-Fa-f]{3,8}/);
      }
    }
  });

  it("uses the decided lifecycle tones", () => {
    expect(resolveNodeStatusVisual("task", "open").tone).toBe("warning");
    expect(resolveNodeStatusVisual("task", "in_progress").tone).toBe("success");
    expect(resolveNodeStatusVisual("task", "to_verify").tone).toBe("review");
    expect(resolveNodeStatusVisual("task", "done").tone).toBe("accent");
    expect(resolveNodeStatusVisual("proposal", "rejected").tone).toBe("danger");
  });
});

describe("resolveNodeStatusVisual — label namespaces (no new i18n key roots)", () => {
  it("idea hints resolve under `ideaTracker.badge.*`", () => {
    for (const value of KNOWN_STATUS_VALUES.idea) {
      expect(resolveNodeStatusVisual("idea", value).labelKey).toMatch(
        /^ideaTracker\.badge\./,
      );
    }
  });

  it("proposal / task lifecycle resolves under `status.*`", () => {
    for (const value of KNOWN_STATUS_VALUES.proposal) {
      expect(resolveNodeStatusVisual("proposal", value).labelKey).toMatch(/^status\./);
    }
    for (const value of KNOWN_STATUS_VALUES.task) {
      expect(resolveNodeStatusVisual("task", value).labelKey).toMatch(/^status\./);
    }
  });

  it("document type resolves under `documents.type*`", () => {
    for (const value of KNOWN_STATUS_VALUES.document) {
      expect(resolveNodeStatusVisual("document", value).labelKey).toMatch(
        /^documents\.type/,
      );
    }
  });
});

describe("resolveNodeStatusVisual — fallback / sentinel", () => {
  it("the sentinel value resolves to the defined fallback (no crash, no undefined labelKey)", () => {
    const visual = resolveNodeStatusVisual("idea", STATUS_UNKNOWN_SENTINEL);
    expect(visual).toEqual(UNKNOWN_FALLBACK);
  });

  it("an empty status string resolves to the fallback", () => {
    const visual = resolveNodeStatusVisual("task", "");
    expect(visual).toEqual(UNKNOWN_FALLBACK);
  });

  it("an unmapped status value (per type) resolves to the fallback for every node type", () => {
    for (const type of TYPES) {
      const visual = resolveNodeStatusVisual(type, "definitely_not_a_real_value_xyz");
      expect(visual).toEqual(UNKNOWN_FALLBACK);
    }
  });

  it("the fallback is the neutral tone", () => {
    expect(UNKNOWN_FALLBACK.tone).toBe("neutral");
    expect(UNKNOWN_FALLBACK.colorClass).toBe(TONE_BADGE.neutral);
  });
});

describe("resolveNodeStatusVisual — exported maps match resolver output", () => {
  // The lifted PROPOSAL_STATUS_COLOR / TASK_STATUS_COLOR maps are re-exported
  // so node-tooltip.tsx (T1's shim) can keep using them verbatim. The
  // resolver MUST return the same colorClass strings.
  it("proposal: resolver.colorClass equals PROPOSAL_STATUS_COLOR[value]", () => {
    for (const [value, colorClass] of Object.entries(PROPOSAL_STATUS_COLOR)) {
      expect(resolveNodeStatusVisual("proposal", value).colorClass).toBe(colorClass);
    }
  });

  it("task: resolver.colorClass equals TASK_STATUS_COLOR[value]", () => {
    for (const [value, colorClass] of Object.entries(TASK_STATUS_COLOR)) {
      expect(resolveNodeStatusVisual("task", value).colorClass).toBe(colorClass);
    }
  });
});
