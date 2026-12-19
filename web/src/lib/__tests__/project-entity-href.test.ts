import { describe, expect, it } from "vitest";
import { projectEntityHref } from "../project-entity-href";

describe("projectEntityHref", () => {
  const project = "proj-1";

  it("maps known entity types to project deep links", () => {
    expect(projectEntityHref(project, "idea", "i1")).toBe("/projects/proj-1/dashboard?panel=i1");
    expect(projectEntityHref(project, "proposal", "p1")).toBe("/projects/proj-1/proposals/p1");
    expect(projectEntityHref(project, "task", "t1")).toBe("/projects/proj-1/tasks/t1");
    expect(projectEntityHref(project, "document", "d1")).toBe("/projects/proj-1/documents/d1");
    expect(projectEntityHref(project, "project", "ignored")).toBe("/projects/proj-1/dashboard");
  });

  it("returns null for unknown types", () => {
    expect(projectEntityHref(project, "unknown", "x")).toBeNull();
  });
});
