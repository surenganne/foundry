import { beforeEach, describe, expect, it, vi } from "vitest";

// Authorization, validation and side effects live in the FastAPI backend (pytest). These pin only the request each
// action sends and how it maps the reply.
const mocks = vi.hoisted(() => ({ apiCall: vi.fn() }));
vi.mock("@/lib/api-client", () => ({ apiCall: mocks.apiCall }));
vi.mock("next/cache", () => ({ revalidatePath: vi.fn() }));

import { moveIdeaAction, getTasksForIdeaAction } from "../dashboard/panels/actions";
import { reassignIdeaInstanceNoWakeAction, claimIdeaAction } from "../ideas/[ideaUuid]/actions";
import { reassignTaskInstanceNoWakeAction } from "../tasks/[taskUuid]/actions";
import { submitProposalAction, rejectProposalAction } from "../proposals/[proposalUuid]/actions";

const ok = (data: unknown = {}) => ({ ok: true, status: 200, data });
const fail = (status: number, message: string, details?: unknown) => ({ ok: false, status, code: "X", message, details });

describe("server action requests", () => {
  beforeEach(() => vi.clearAllMocks());

  it("pins an idea/task instance without waking (reassign-instance route, no activity route)", async () => {
    mocks.apiCall.mockResolvedValue(ok());
    await reassignIdeaInstanceNoWakeAction("i1", "a1", "inst1");
    await reassignTaskInstanceNoWakeAction("t1", "a1", "inst1");
    expect(mocks.apiCall).toHaveBeenNthCalledWith(1, "/ideas/i1/reassign-instance", {
      method: "POST",
      body: { agentUuid: "a1", instanceUuid: "inst1" },
    });
    expect(mocks.apiCall).toHaveBeenNthCalledWith(2, "/tasks/t1/reassign-instance", {
      method: "POST",
      body: { agentUuid: "a1", instanceUuid: "inst1" },
    });
  });

  it("self-claims by resolving the caller via /auth/me", async () => {
    mocks.apiCall.mockResolvedValueOnce(ok({ user: { uuid: "u1" } })).mockResolvedValueOnce(ok());
    expect(await claimIdeaAction("i1")).toEqual({ success: true });
    expect(mocks.apiCall).toHaveBeenLastCalledWith("/ideas/i1/assign-user", { method: "POST", body: { userUuid: "u1" } });
  });

  it("surfaces backend errors and maps 401 to Unauthorized", async () => {
    mocks.apiCall.mockResolvedValueOnce(fail(400, "Proposal is not in draft status"));
    expect(await submitProposalAction("p1")).toEqual({ success: false, error: "Proposal is not in draft status" });
    mocks.apiCall.mockResolvedValueOnce(fail(401, "nope"));
    expect(await rejectProposalAction("p1", "why")).toEqual({ success: false, error: "Unauthorized" });
  });

  it("returns blocked assignees from a refused idea move", async () => {
    const blocked = [{ name: "A" }];
    mocks.apiCall.mockResolvedValue(fail(403, "blocked", { blockedAssignees: blocked }));
    expect(await moveIdeaAction("i1", "p2")).toEqual({ success: false, error: "blocked", blockedAssignees: blocked });
  });

  it("lists quick tasks linked to an idea through the project task list filter", async () => {
    mocks.apiCall.mockResolvedValue(ok([{ uuid: "t1" }]));
    const res = await getTasksForIdeaAction("p1", "i1");
    expect(mocks.apiCall).toHaveBeenCalledWith("/projects/p1/tasks", { query: { ideaUuid: "i1", pageSize: 100 } });
    expect(res).toEqual({ success: true, data: [{ uuid: "t1" }] });
  });
});
