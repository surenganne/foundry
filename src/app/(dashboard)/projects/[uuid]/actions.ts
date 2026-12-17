"use server";

import { redirect } from "next/navigation";
import { revalidatePath } from "next/cache";
import { apiCall } from "@/lib/api-client";
import type { TaskSessionInfo } from "@/services/session.service";

export async function deleteProjectAction(projectUuid: string) {
  const result = await apiCall(`/projects/${encodeURIComponent(projectUuid)}`, { method: "DELETE" });
  if (!result.ok) {
    if (result.status === 401) return { success: false, error: "Unauthorized" };
    return {
      success: false,
      error: result.status === 404 || result.status === 403 ? result.message : "Failed to delete project",
    };
  }
  redirect("/projects");
}

interface ProjectAgentCwdMutations {
  upserts: { agentUuid: string; validationRequestUuid: string }[];
  clears: string[];
}

type UpdatedProject = {
  uuid: string;
  name: string;
  description: string | null;
  groupUuid: string | null;
  visibility: string;
  createdAt: string;
  updatedAt: string;
};

export async function updateProjectAction(
  projectUuid: string,
  data: {
    name?: string;
    description?: string | null;
    agentCwds: ProjectAgentCwdMutations;
  },
): Promise<
  | { success: true; data: UpdatedProject }
  | { success: false; error: { code: string; message: string; agentUuid?: string } }
> {
  const result = await apiCall<UpdatedProject>(`/projects/${encodeURIComponent(projectUuid)}/settings`, {
    method: "PUT",
    body: data,
  });
  if (result.ok) {
    revalidatePath(`/projects/${projectUuid}/dashboard`);
    return { success: true, data: result.data };
  }
  const agentUuid = (result.details as { agentUuid?: string } | undefined)?.agentUuid;
  if (result.status === 401) return { success: false, error: { code: "UNAUTHORIZED", message: "Unauthorized" } };
  if (result.status === 404) return { success: false, error: { code: "NOT_FOUND", message: result.message } };
  if (result.status === 403) return { success: false, error: { code: "FORBIDDEN", message: result.message } };
  if (result.status === 409 || result.status === 422) {
    return { success: false, error: { code: result.code, message: result.message, ...(agentUuid ? { agentUuid } : {}) } };
  }
  return { success: false, error: { code: "INTERNAL_ERROR", message: "Failed to update project" } };
}

export async function getProjectActiveSessionsAction(projectUuid: string): Promise<{
  success: boolean;
  data?: TaskSessionInfo[];
  error?: string;
}> {
  const result = await apiCall<TaskSessionInfo[]>(`/projects/${encodeURIComponent(projectUuid)}/active-sessions`);
  if (result.ok) return { success: true, data: result.data };
  return { success: false, error: result.status === 401 ? "Unauthorized" : "Failed to fetch active sessions" };
}
