"use server";

import { revalidatePath } from "next/cache";
import { apiCall } from "@/lib/api-client";

export async function createDocumentAction(input: {
  projectUuid: string;
  title: string;
  type: string;
  content: string;
}) {
  // The dashboard header makes the backend record the `document_created` activity.
  const result = await apiCall<{ uuid: string }>(`/projects/${encodeURIComponent(input.projectUuid)}/documents`, {
    method: "POST",
    body: { type: input.type, title: input.title, content: input.content },
  });
  if (!result.ok) {
    return { success: false, error: result.status === 401 ? "Unauthorized" : "Failed to create document" };
  }
  revalidatePath(`/projects/${input.projectUuid}/documents`);
  return { success: true, documentUuid: result.data.uuid };
}

type DeleteDocumentResult =
  | { success: true; projectUuid: string }
  | { success: false; error: string };

// Delete a Document from the dashboard. Keeps the button's lowercase error codes (not_found → dedicated toast).
export async function deleteDocumentAction(
  documentUuid: string,
): Promise<DeleteDocumentResult> {
  const path = `/documents/${encodeURIComponent(documentUuid)}`;
  const found = await apiCall<{ projectUuid?: string; project?: { uuid: string } }>(path);
  if (!found.ok) {
    if (found.status === 401) return { success: false, error: "unauthorized" };
    return { success: false, error: found.status === 403 ? "forbidden" : "not_found" };
  }
  const projectUuid = found.data.project?.uuid ?? found.data.projectUuid;
  const removed = await apiCall(path, { method: "DELETE" });
  if (!removed.ok) {
    return { success: false, error: removed.status === 404 ? "not_found" : removed.status === 403 ? "forbidden" : removed.message };
  }
  if (!projectUuid) return { success: false, error: "not_found" };
  revalidatePath(`/projects/${projectUuid}/documents`);
  return { success: true, projectUuid };
}
