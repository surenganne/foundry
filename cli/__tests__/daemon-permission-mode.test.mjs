// cli/__tests__/daemon-permission-mode.test.mjs
// Covers daemon-permission-mode spec: default-yolo (no confirmation), non-TTY
// warn, --foundry-only reverse switch. The interactive yolo y/N confirmation +
// ack persistence were removed (daemon always starts yolo and warns instead),
// so there is no longer a `needConfirm` path, ack helpers, or confirm prompt.
import { describe, it, expect } from "vitest";
import { resolvePermissionMode, yoloWarningLine } from "../daemon-permission-mode.mjs";

const TTY = { isTTY: true };
const NONTTY = { isTTY: false };

describe("resolvePermissionMode — default + explicit yolo", () => {
  it("defaults to yolo with no flags/env", () => {
    expect(resolvePermissionMode({}, {}, TTY)).toMatchObject({ mode: "yolo" });
    expect(resolvePermissionMode({}, {}, NONTTY)).toMatchObject({ mode: "yolo" });
  });

  it("--yolo / FOUNDRY_YOLO=1 also select yolo", () => {
    expect(resolvePermissionMode({ yolo: true }, {}, TTY).mode).toBe("yolo");
    expect(resolvePermissionMode({}, { FOUNDRY_YOLO: "1" }, TTY).mode).toBe("yolo");
    expect(resolvePermissionMode({}, { FOUNDRY_YOLO: "true" }, TTY).mode).toBe("yolo");
  });
});

describe("resolvePermissionMode — restricted reverse switch", () => {
  it("--foundry-only forces foundry and never needs confirmation", () => {
    expect(resolvePermissionMode({ foundryOnly: true }, {}, TTY)).toEqual({
      mode: "foundry",
      needConfirm: false,
      warnUnattended: false,
    });
  });

  it("FOUNDRY_FOUNDRY_ONLY=1 forces foundry", () => {
    expect(resolvePermissionMode({}, { FOUNDRY_FOUNDRY_ONLY: "1" }, NONTTY).mode).toBe("foundry");
  });

  it("FOUNDRY_YOLO=0 / false is an explicit yolo opt-out → foundry", () => {
    expect(resolvePermissionMode({}, { FOUNDRY_YOLO: "0" }, TTY).mode).toBe("foundry");
    expect(resolvePermissionMode({}, { FOUNDRY_YOLO: "false" }, NONTTY).mode).toBe("foundry");
  });

  it("foundry-only beats a simultaneous --yolo (explicit restriction wins)", () => {
    expect(resolvePermissionMode({ yolo: true, foundryOnly: true }, {}, TTY).mode).toBe("foundry");
  });
});

describe("resolvePermissionMode — yolo starts with no confirmation", () => {
  it("TTY yolo never needs confirmation (always warns instead)", () => {
    expect(resolvePermissionMode({}, {}, TTY)).toEqual({
      mode: "yolo",
      needConfirm: false,
      warnUnattended: true,
    });
  });

  it("non-TTY yolo starts directly and flags an unattended warning, no confirm", () => {
    expect(resolvePermissionMode({}, {}, NONTTY)).toEqual({
      mode: "yolo",
      needConfirm: false,
      warnUnattended: true,
    });
  });
});

describe("yoloWarningLine", () => {
  it("warning names --foundry-only as the opt-out switch and flags yolo", () => {
    const w = yoloWarningLine();
    expect(w).toContain("--foundry-only");
    expect(w.toUpperCase()).toContain("YOLO");
  });
});
