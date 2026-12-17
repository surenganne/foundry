"use server";

import { revalidatePath } from "next/cache";
import { apiCall } from "@/lib/api-client";

export async function updateDocumentAction(
  documentUuid: string,
  projectUuid: string,
  content: string
) {
  const result = await apiCall(`/documents/${encodeURIComponent(documentUuid)}`, {
    method: "PATCH",
    body: { content },
  });
  if (!result.ok) {
    if (result.status === 401) return { success: false, error: "Unauthorized" };
    return { success: false, error: result.status === 404 ? "Document not found" : "Failed to update document" };
  }

  revalidatePath(`/projects/${projectUuid}/documents/${documentUuid}`);
  revalidatePath(`/projects/${projectUuid}/documents`);

  return { success: true };
}
