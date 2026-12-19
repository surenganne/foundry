import { describe, expect, it } from "vitest";
import { legacySettingsPath } from "../settings-tabs";

describe("legacySettingsPath", () => {
  it.each([
    ["general", "/projects/p1/settings"],
    ["agent-cwds", "/projects/p1/settings"],
    ["access", "/projects/p1/settings/access"],
    ["team", "/projects/p1/settings/team"],
    ["integrations", "/projects/p1/settings/integrations"],
    ["bogus", "/projects/p1/settings"],
    ["", "/projects/p1/settings"],
    [undefined, "/projects/p1/settings"],
  ])("maps ?settings=%s", (value, path) => {
    expect(legacySettingsPath("p1", value)).toBe(path);
  });
});
