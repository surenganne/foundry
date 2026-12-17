"use server";

import { apiCall } from "@/lib/api-client";
import type { getTaskDependencies } from "@/services/task.service";

type Dependencies = Awaited<ReturnType<typeof getTaskDependencies>>;

export async function getTaskDependenciesAction(taskUuid: string) {
  const result = await apiCall<Dependencies>(`/tasks/${encodeURIComponent(taskUuid)}/dependencies`);
  return result.ok ? result.data : { dependsOn: [], dependedBy: [] };
}

export async function addTaskDependencyAction(taskUuid: string, dependsOnUuid: string) {
  const result = await apiCall(`/tasks/${encodeURIComponent(taskUuid)}/dependencies`, {
    method: "POST",
    body: { dependsOnUuid },
  });
  return result.ok ? { success: true } : { success: false, error: result.status === 401 ? "Unauthorized" : result.message };
}

export async function removeTaskDependencyAction(taskUuid: string, dependsOnUuid: string) {
  const result = await apiCall(
    `/tasks/${encodeURIComponent(taskUuid)}/dependencies/${encodeURIComponent(dependsOnUuid)}`,
    { method: "DELETE" }
  );
  return result.ok ? { success: true } : { success: false, error: result.status === 401 ? "Unauthorized" : result.message };
}

export async function getProjectTasksForDependencyAction(projectUuid: string) {
  const result = await apiCall<{ uuid: string; title: string; status: string }[]>(
    `/projects/${encodeURIComponent(projectUuid)}/task-options`
  );
  return { tasks: result.ok ? result.data : [] };
}
