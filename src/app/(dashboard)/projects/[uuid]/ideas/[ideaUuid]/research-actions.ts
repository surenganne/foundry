"use server";

import { apiCall } from "@/lib/api-client";
import type { SessionView } from "@/services/daemon-session.service";
import type { getResearchEligibility } from "@/services/research-eligibility.service";
import type { ResearchErrorCode } from "@/services/research.service";

type Eligibility = Awaited<ReturnType<typeof getResearchEligibility>>;

export async function researchEligibilityAction(ideaUuid: string) {
  // The backend answers every refusal (not a user, hidden idea, viewer) with a 200 `{eligible:false, reason}`.
  const result = await apiCall<Eligibility>(`/ideas/${encodeURIComponent(ideaUuid)}/research-eligibility`);
  if (result.ok) return result.data;
  return {
    eligible: false as const,
    reason: (result.status === 404 ? "idea_not_found" : "unauthorized") as "idea_not_found" | "unauthorized",
  };
}

export async function researchIdeaAction(
  ideaUuid: string,
  temporary?: { agentUuid: string; validationRequestUuid: string },
  selection?: { agentUuid: string; instanceUuid?: string },
): Promise<
  { success: true; session: SessionView; sessionUuid: string; turnUuid: string; agentUuid: string } |
  { success: false; errorCode: ResearchErrorCode }
> {
  const result = await apiCall<{ session: SessionView; sessionUuid: string; turnUuid: string; agentUuid: string }>(
    `/ideas/${encodeURIComponent(ideaUuid)}/research`,
    { method: "POST", body: temporary || selection ? { temporary, selection } : undefined },
  );
  if (result.ok) return { success: true, ...result.data };
  if (result.status === 401) return { success: false, errorCode: "unauthorized" };
  const code = (result.details as { errorCode?: ResearchErrorCode } | undefined)?.errorCode;
  return { success: false, errorCode: code ?? "unknown" };
}
