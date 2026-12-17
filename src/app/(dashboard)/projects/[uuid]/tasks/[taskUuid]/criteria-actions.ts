"use server";

import { revalidatePath } from "next/cache";
import { apiCall } from "@/lib/api-client";

// The actions carry no project uuid, so refresh the task pages by route pattern.
function refreshTaskPages() {
  revalidatePath("/projects/[uuid]/tasks/[taskUuid]", "page");
  revalidatePath("/projects/[uuid]/tasks", "page");
}

function failure(status: number, message: string, generic: string) {
  if (status === 401) return { success: false, error: "Unauthorized" };
  return { success: false, error: status === 403 || status === 404 ? message : generic };
}

export async function markCriteriaAction(
  taskUuid: string,
  criteria: Array<{ uuid: string; status: "passed" | "failed"; evidence?: string }>,
) {
  const result = await apiCall(`/tasks/${encodeURIComponent(taskUuid)}/acceptance-criteria/mark`, {
    method: "POST",
    body: { criteria },
  });
  if (!result.ok) return failure(result.status, result.message, "Failed to mark acceptance criteria");
  refreshTaskPages();
  return { success: true, data: result.data };
}

export async function resetCriterionAction(
  taskUuid: string,
  criterionUuid: string,
) {
  const result = await apiCall(
    `/tasks/${encodeURIComponent(taskUuid)}/acceptance-criteria/${encodeURIComponent(criterionUuid)}/reset`,
    { method: "POST" },
  );
  if (!result.ok) return failure(result.status, result.message, "Failed to reset acceptance criterion");
  refreshTaskPages();
  return { success: true };
}

export async function selfCheckCriteriaAction(
  taskUuid: string,
  criteria: Array<{ uuid: string; devStatus: "passed" | "failed"; devEvidence?: string }>,
) {
  const result = await apiCall(`/tasks/${encodeURIComponent(taskUuid)}/acceptance-criteria/self-check`, {
    method: "POST",
    body: { criteria },
  });
  if (!result.ok) return failure(result.status, result.message, "Failed to self-check acceptance criteria");
  refreshTaskPages();
  return { success: true, data: result.data };
}
