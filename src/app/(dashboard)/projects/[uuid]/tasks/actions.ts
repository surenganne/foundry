"use server";

import { revalidatePath } from "next/cache";
import { apiCall } from "@/lib/api-client";
import type { listTasks, getProjectTaskDependencies } from "@/services/task.service";

type TaskList = Awaited<ReturnType<typeof listTasks>>["tasks"];
type Dependencies = Awaited<ReturnType<typeof getProjectTaskDependencies>>;

const message = (status: number, text: string) => (status === 401 ? "Unauthorized" : text);

export async function moveTaskToColumnAction(taskUuid: string, columnId: string, projectUuid: string) {
  const res = await apiCall(`/tasks/${taskUuid}/move`, { method: "POST", body: { columnId } });
  if (!res.ok) {
    // The backend reports a dependency block (409) or an acceptance-criteria gate block (400) in `details`.
    const d = (res.details ?? {}) as {
      blocked?: boolean;
      blockers?: unknown[];
      gateBlocked?: boolean;
      unresolvedCriteria?: unknown[];
    };
    return {
      success: false,
      error: message(res.status, res.message),
      ...(d.blocked ? { blocked: true, blockers: d.blockers ?? [] } : {}),
      ...(d.gateBlocked ? { gateBlocked: true, unresolvedCriteria: d.unresolvedCriteria ?? [] } : {}),
    };
  }
  revalidatePath(`/projects/${projectUuid}/tasks`);
  return { success: true };
}

export async function forceMoveTaskToColumnAction(taskUuid: string, status: string) {
  const res = await apiCall(`/tasks/${taskUuid}/force-move`, { method: "POST", body: { status } });
  if (!res.ok) return { success: false, error: message(res.status, res.message) };
  return { success: true };
}

export async function fetchTasksAction(projectUuid: string) {
  const res = await apiCall<TaskList>(`/projects/${projectUuid}/tasks/overview`);
  if (!res.ok) return { success: false as const, error: message(res.status, res.message) };
  return { success: true as const, data: res.data };
}

export async function getProjectDependenciesAction(projectUuid: string): Promise<Dependencies> {
  const res = await apiCall<Dependencies>(`/projects/${projectUuid}/tasks/dependencies`);
  return res.ok ? res.data : { nodes: [], edges: [] };
}
