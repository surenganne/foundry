import { beforeEach, describe, expect, it, vi } from "vitest";

const apiCall = vi.fn();
vi.mock("@/lib/api-client", () => ({ apiCall: (...args: unknown[]) => apiCall(...args) }));

import { createCommentAction, deleteCommentAction, getCommentsAction } from "../comment-actions";

beforeEach(() => apiCall.mockReset());

describe("getCommentsAction", () => {
  it("defaults to cursor mode (limit 10) and maps the page", async () => {
    apiCall.mockResolvedValue({ ok: true, status: 200, data: { comments: [{ uuid: "c1" }], total: 1, nextCursor: null, hasMore: false } });
    const result = await getCommentsAction("task", "t1");
    expect(apiCall).toHaveBeenCalledWith("/comments", {
      query: { targetType: "task", targetUuid: "t1", cursor: undefined, limit: 10 },
    });
    expect(result).toEqual({ success: true, comments: [{ uuid: "c1" }], total: 1, nextCursor: null, hasMore: false });
  });

  it("passes cursor and limit through", async () => {
    apiCall.mockResolvedValue({ ok: true, status: 200, data: { comments: [], total: 5, nextCursor: "c9", hasMore: true } });
    await getCommentsAction("idea", "i1", { cursor: "c5", limit: 3 });
    expect(apiCall.mock.calls[0][1].query).toMatchObject({ cursor: "c5", limit: 3 });
  });

  it("rejects an invalid target type without calling the API, and maps API failures", async () => {
    // @ts-expect-error deliberately invalid
    expect(await getCommentsAction("project", "p1")).toEqual({ success: false, error: "Invalid target type: project" });
    expect(apiCall).not.toHaveBeenCalled();
    apiCall.mockResolvedValue({ ok: false, status: 401, code: "UNAUTHORIZED", message: "x" });
    expect(await getCommentsAction("task", "t1")).toEqual({ success: false, error: "Unauthorized" });
    apiCall.mockResolvedValue({ ok: false, status: 404, code: "NOT_FOUND", message: "x" });
    expect(await getCommentsAction("task", "t1")).toEqual({ success: false, error: "Failed to load comments" });
  });
});

describe("createCommentAction", () => {
  it("trims the content and posts it", async () => {
    apiCall.mockResolvedValue({ ok: true, status: 200, data: { uuid: "c1" } });
    expect(await createCommentAction("task", "t1", "  hi  ")).toEqual({ success: true, comment: { uuid: "c1" } });
    expect(apiCall).toHaveBeenCalledWith("/comments", {
      method: "POST",
      body: { targetType: "task", targetUuid: "t1", content: "hi" },
    });
  });

  it("refuses blank content locally", async () => {
    expect(await createCommentAction("task", "t1", "   ")).toEqual({ success: false, error: "Comment content is required" });
    expect(apiCall).not.toHaveBeenCalled();
  });
});

describe("deleteCommentAction", () => {
  it("maps success and failure", async () => {
    apiCall.mockResolvedValue({ ok: true, status: 200, data: { deleted: true } });
    expect(await deleteCommentAction("c1")).toEqual({ success: true });
    expect(apiCall).toHaveBeenCalledWith("/comments/c1", { method: "DELETE" });
    apiCall.mockResolvedValue({ ok: false, status: 400, code: "BAD_REQUEST", message: "Comment cannot be deleted" });
    expect(await deleteCommentAction("c1")).toEqual({ success: false, error: "Failed to delete comment" });
  });
});
