import { describe, expect, it } from "vitest";
import { buildStatusMapping, credentialFields, readStatusMapping, safeHttpUrl } from "../integrations";

describe("integrations helpers", () => {
  it("maps the four Foundry statuses, To Do covering open and assigned", () => {
    expect(buildStatusMapping({ todo: "a", in_progress: "b", to_verify: "", done: "d" })).toEqual({
      open: "a", assigned: "a", in_progress: "b", done: "d",
    });
    expect(readStatusMapping({ assigned: "a", in_progress: "b" })).toEqual({ todo: "a", in_progress: "b" });
  });
  it("asks Jira for site URL, email and token and others for a token only", () => {
    expect(credentialFields("jira").map((f) => f.name)).toEqual(["siteUrl", "email", "token"]);
    expect(credentialFields("asana").map((f) => f.name)).toEqual(["token"]);
  });
  it("only allows http(s) links", () => {
    expect(safeHttpUrl("https://x.test/a")).toBe("https://x.test/a");
    expect(safeHttpUrl("javascript:alert(1)")).toBeNull();
    expect(safeHttpUrl(null)).toBeNull();
  });
});
