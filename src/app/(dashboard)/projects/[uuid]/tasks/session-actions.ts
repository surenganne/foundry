"use server";

import { redirect } from "next/navigation";
import { apiCall } from "@/lib/api-client";
import type { TaskSessionInfo } from "@/services/session.service";

export async function getTaskSessionsAction(taskUuid: string): Promise<{
  success: boolean;
  data?: TaskSessionInfo[];
  error?: string;
}> {
  const result = await apiCall<TaskSessionInfo[]>(`/tasks/${encodeURIComponent(taskUuid)}/sessions`);
  if (!result.ok && result.status === 401) redirect("/login");
  return result.ok ? { success: true, data: result.data } : { success: false, error: "Failed to fetch task sessions" };
}

// The batch route is project-scoped (it drops tasks outside the project), so the caller passes the project uuid.
export async function getBatchWorkerCountsAction(
  projectUuid: string,
  taskUuids: string[],
): Promise<{
  success: boolean;
  data?: Record<string, number>;
  error?: string;
}> {
  const result = await apiCall<Record<string, number>>(
    `/projects/${encodeURIComponent(projectUuid)}/worker-counts`,
    { query: { taskUuids } },
  );
  if (!result.ok && result.status === 401) redirect("/login");
  return result.ok ? { success: true, data: result.data } : { success: false, error: "Failed to fetch batch worker counts" };
}
