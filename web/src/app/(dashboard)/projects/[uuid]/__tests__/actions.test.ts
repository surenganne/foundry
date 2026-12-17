import { beforeEach, describe, expect, it, vi } from "vitest";

// Authorization and cwd validation are enforced (and tested) by the FastAPI backend; these tests pin only how the
// action maps the backend's response onto its {code,message} contract.
const mocks = vi.hoisted(() => ({ apiCall: vi.fn(), revalidatePath: vi.fn() }));

vi.mock("@/lib/api-client", () => ({ apiCall: mocks.apiCall }));
vi.mock("next/cache", () => ({ revalidatePath: mocks.revalidatePath }));
vi.mock("next/navigation", () => ({ redirect: vi.fn() }));

import { updateProjectAction } from "../actions";

const payload = { name: "Updated", description: null, agentCwds: { upserts: [], clears: [] } };
const fail = (status: number, code: string, message: string, details?: unknown) => ({
  ok: false,
  status,
  code,
  message,
  details,
});

describe("updateProjectAction", () => {
  beforeEach(() => vi.clearAllMocks());

  it("PUTs the settings payload and revalidates the dashboard on success", async () => {
    mocks.apiCall.mockResolvedValue({ ok: true, status: 200, data: { uuid: "project-1" } });
    const result = await updateProjectAction("project-1", payload);
    expect(mocks.apiCall).toHaveBeenCalledWith("/projects/project-1/settings", { method: "PUT", body: payload });
    expect(result).toEqual({ success: true, data: { uuid: "project-1" } });
    expect(mocks.revalidatePath).toHaveBeenCalledWith("/projects/project-1/dashboard");
  });

  it.each([
    [401, "UNAUTHORIZED"],
    [403, "FORBIDDEN"],
    [404, "NOT_FOUND"],
  ])("maps HTTP %i onto %s", async (status, code) => {
    mocks.apiCall.mockResolvedValue(fail(status, "X", "denied"));
    const result = await updateProjectAction("project-1", payload);
    expect(result).toMatchObject({ success: false, error: { code } });
    expect(mocks.revalidatePath).not.toHaveBeenCalled();
  });

  it("returns the stable Agent-scoped cwd error contract", async () => {
    mocks.apiCall.mockResolvedValue(fail(409, "CWD_STALE", "stale", { agentUuid: "agent-1" }));
    expect(await updateProjectAction("project-1", payload)).toEqual({
      success: false,
      error: { code: "CWD_STALE", message: "stale", agentUuid: "agent-1" },
    });
  });

  it("hides unexpected failures behind a generic message", async () => {
    mocks.apiCall.mockResolvedValue(fail(500, "INTERNAL_ERROR", "boom: secret detail"));
    expect(await updateProjectAction("project-1", payload)).toEqual({
      success: false,
      error: { code: "INTERNAL_ERROR", message: "Failed to update project" },
    });
  });
});
