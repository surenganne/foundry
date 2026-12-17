import { beforeEach, describe, expect, it, vi } from "vitest";

const apiCall = vi.fn();
vi.mock("@/lib/api-client", () => ({ apiCall: (...args: unknown[]) => apiCall(...args) }));
const revalidatePath = vi.fn();
vi.mock("next/cache", () => ({ revalidatePath: (...args: unknown[]) => revalidatePath(...args) }));

import { createDocumentAction, deleteDocumentAction } from "../actions";

const ok = (data: unknown) => ({ ok: true, status: 200, data });
const fail = (status: number) => ({ ok: false, status, code: "X", message: "boom" });

beforeEach(() => {
  apiCall.mockReset();
  revalidatePath.mockReset();
});

describe("createDocumentAction", () => {
  it("posts the document and refreshes the list", async () => {
    apiCall.mockResolvedValue(ok({ uuid: "d1" }));
    const result = await createDocumentAction({ projectUuid: "p1", title: "T", type: "prd", content: "c" });
    expect(result).toEqual({ success: true, documentUuid: "d1" });
    expect(apiCall).toHaveBeenCalledWith("/projects/p1/documents", {
      method: "POST",
      body: { type: "prd", title: "T", content: "c" },
    });
    expect(revalidatePath).toHaveBeenCalledWith("/projects/p1/documents");
  });

  it("reports failures without revalidating", async () => {
    apiCall.mockResolvedValue(fail(500));
    expect(await createDocumentAction({ projectUuid: "p1", title: "T", type: "prd", content: "" })).toEqual({
      success: false,
      error: "Failed to create document",
    });
    expect(revalidatePath).not.toHaveBeenCalled();
  });
});

describe("deleteDocumentAction", () => {
  it("looks the document up for its project, deletes it and refreshes that project's list", async () => {
    apiCall.mockResolvedValueOnce(ok({ uuid: "d1", project: { uuid: "p1" } })).mockResolvedValueOnce(ok({ deleted: true }));
    expect(await deleteDocumentAction("d1")).toEqual({ success: true, projectUuid: "p1" });
    expect(apiCall).toHaveBeenLastCalledWith("/documents/d1", { method: "DELETE" });
    expect(revalidatePath).toHaveBeenCalledWith("/projects/p1/documents");
  });

  it.each([
    [401, "unauthorized"],
    [403, "forbidden"],
    [404, "not_found"],
  ])("maps a %i on lookup to %s and does not delete", async (status, error) => {
    apiCall.mockResolvedValue(fail(status));
    expect(await deleteDocumentAction("d1")).toEqual({ success: false, error });
    expect(apiCall).toHaveBeenCalledTimes(1);
  });

  it("maps a failed delete", async () => {
    apiCall.mockResolvedValueOnce(ok({ uuid: "d1", project: { uuid: "p1" } })).mockResolvedValueOnce(fail(404));
    expect(await deleteDocumentAction("d1")).toEqual({ success: false, error: "not_found" });
    expect(revalidatePath).not.toHaveBeenCalled();
  });
});
