"use server";

import { revalidatePath } from "next/cache";
import { apiCall, type ApiResult } from "@/lib/api-client";

type TemporaryCwdInput = { agentUuid: string; validationRequestUuid: string };

// Machine-readable failure codes surfaced to the client so each maps to a
// distinct i18n message (the raw error prose is never shown to users).
export type StartDevelopmentErrorCode =
  | "unauthorized"
  | "not_human"
  | "idea_not_found"
  | "assignee_not_agent"
  | "no_approved_proposal"
  | "no_unfinished_tasks"
  | "agent_offline"
  | "instance_offline"
  | "fixed_cwd_host_offline"
  | "unknown";

// Machine-readable failure codes for the Yolo stage-advance. Unlike
// start_development there are NO proposal/task sub-codes — the Yolo precondition
// only checks that the assignee is an agent.
export type YoloRequestedErrorCode =
  | "unauthorized"
  | "not_human"
  | "idea_not_found"
  | "assignee_not_agent"
  | "agent_offline"
  | "instance_offline"
  | "fixed_cwd_host_offline"
  | "unknown";

const START_CODES: readonly StartDevelopmentErrorCode[] = [
  "not_human", "idea_not_found", "assignee_not_agent", "no_approved_proposal", "no_unfinished_tasks",
  "agent_offline", "instance_offline", "fixed_cwd_host_offline",
];
const YOLO_CODES: readonly YoloRequestedErrorCode[] = [
  "not_human", "idea_not_found", "assignee_not_agent", "agent_offline", "instance_offline", "fixed_cwd_host_offline",
];

// The backend puts the machine code in `error.details.errorCode`; anything it does not know is "unknown".
function errorCodeOf<T extends string>(result: ApiResult<unknown>, known: readonly T[]): T | "unauthorized" | "unknown" {
  if (result.ok) return "unknown";
  if (result.status === 401) return "unauthorized";
  const code = (result.details as { errorCode?: string } | undefined)?.errorCode;
  return known.find((c) => c === code) ?? "unknown";
}

function refreshIdeaPages() {
  revalidatePath("/projects/[uuid]/ideas/[ideaUuid]", "page");
  revalidatePath("/projects/[uuid]/ideas", "page");
}

export async function startDevelopmentAction(
  ideaUuid: string,
  temporary?: TemporaryCwdInput,
): Promise<{ success: boolean; errorCode?: StartDevelopmentErrorCode }> {
  // Human-only path: the backend refuses agents; they drive development through their own task flow.
  const result = await apiCall(`/ideas/${encodeURIComponent(ideaUuid)}/start-development`, {
    method: "POST",
    body: temporary ? { temporary } : undefined,
  });
  if (!result.ok) return { success: false, errorCode: errorCodeOf(result, START_CODES) };
  refreshIdeaPages();
  return { success: true };
}

// ===== Yolo (yolo_requested) =====

export async function yoloRequestedAction(
  ideaUuid: string,
  temporary?: TemporaryCwdInput,
): Promise<{ success: boolean; errorCode?: YoloRequestedErrorCode }> {
  const result = await apiCall(`/ideas/${encodeURIComponent(ideaUuid)}/request-yolo`, {
    method: "POST",
    body: temporary ? { temporary } : undefined,
  });
  if (!result.ok) return { success: false, errorCode: errorCodeOf(result, YOLO_CODES) };
  refreshIdeaPages();
  return { success: true };
}
