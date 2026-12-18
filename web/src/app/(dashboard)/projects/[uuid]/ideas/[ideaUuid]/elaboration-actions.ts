"use server";

import { revalidatePath } from "next/cache";
import { apiCall } from "@/lib/api-client";
import type {
  ElaborationResponse,
  AnswerInput,
  ElaborationRoundResponse,
} from "@/types/elaboration";

// The actions carry no project uuid, so refresh the idea pages by route pattern.
function refreshIdeaPages() {
  revalidatePath("/projects/[uuid]/ideas/[ideaUuid]", "page");
  revalidatePath("/projects/[uuid]/ideas", "page");
}

const fail = (status: number, message: string, generic: string) => ({
  success: false as const,
  error: status === 401 ? "Unauthorized" : status === 403 || status === 404 || status === 400 || status === 409 ? message : generic,
});

export async function getElaborationAction(
  ideaUuid: string
): Promise<{ success: boolean; data?: ElaborationResponse; error?: string }> {
  const result = await apiCall<ElaborationResponse>(`/ideas/${encodeURIComponent(ideaUuid)}/elaboration`);
  return result.ok ? { success: true, data: result.data } : fail(result.status, result.message, "Failed to get elaboration");
}

export async function submitElaborationAnswersAction(
  ideaUuid: string,
  roundUuid: string,
  answers: AnswerInput[]
): Promise<{ success: boolean; data?: ElaborationRoundResponse; error?: string }> {
  const result = await apiCall<ElaborationRoundResponse>(`/ideas/${encodeURIComponent(ideaUuid)}/elaboration/answers`, {
    method: "POST",
    body: { roundUuid, answers },
  });
  if (!result.ok) return fail(result.status, result.message, "Failed to submit answers");
  refreshIdeaPages();
  return { success: true, data: result.data };
}

export async function verifyElaborationAction(
  ideaUuid: string
): Promise<{ success: boolean; data?: ElaborationResponse; error?: string }> {
  // Human-only: the backend refuses agents; agents use the assignee-gated MCP tool instead.
  const result = await apiCall<ElaborationResponse>(`/ideas/${encodeURIComponent(ideaUuid)}/verify-elaboration`, {
    method: "POST",
  });
  if (!result.ok) return fail(result.status, result.message, "Failed to verify elaboration");
  refreshIdeaPages();
  return { success: true, data: result.data };
}

export async function skipElaborationAction(
  ideaUuid: string,
  reason: string
): Promise<{ success: boolean; error?: string }> {
  const result = await apiCall(`/ideas/${encodeURIComponent(ideaUuid)}/elaboration/skip`, {
    method: "POST",
    body: { reason },
  });
  if (!result.ok) return fail(result.status, result.message, "Failed to skip elaboration");
  refreshIdeaPages();
  return { success: true };
}
