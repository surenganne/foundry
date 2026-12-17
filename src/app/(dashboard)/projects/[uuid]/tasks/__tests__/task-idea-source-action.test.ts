import { beforeEach, describe, expect, it, vi } from "vitest";

const apiCall = vi.fn();
vi.mock("@/lib/api-client", () => ({ apiCall: (...args: unknown[]) => apiCall(...args) }));

import { getTaskIdeaSourceAction, getTaskSourceAction } from "../[taskUuid]/source-actions";

beforeEach(() => apiCall.mockReset());

describe("task source actions", () => {
  it("returns only the linked idea's uuid and title", async () => {
    apiCall.mockResolvedValue({ ok: true, status: 200, data: { uuid: "idea-1", title: "Login idea", content: "secret" } });
    expect(await getTaskIdeaSourceAction("idea-1")).toEqual({ uuid: "idea-1", title: "Login idea" });
    expect(apiCall).toHaveBeenCalledWith("/ideas/idea-1");
  });

  it("returns only the proposal's uuid and title", async () => {
    apiCall.mockResolvedValue({ ok: true, status: 200, data: { uuid: "p1", title: "Plan", status: "approved" } });
    expect(await getTaskSourceAction("p1")).toEqual({ uuid: "p1", title: "Plan" });
  });

  it("resolves to null when the API refuses or the entity is missing", async () => {
    apiCall.mockResolvedValue({ ok: false, status: 404, code: "NOT_FOUND", message: "x" });
    expect(await getTaskIdeaSourceAction("idea-1")).toBeNull();
    expect(await getTaskSourceAction("p1")).toBeNull();
  });
});
