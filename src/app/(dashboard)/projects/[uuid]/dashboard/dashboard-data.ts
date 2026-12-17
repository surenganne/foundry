import { apiCall } from "@/lib/api-client";
import type { getProjectStats } from "@/services/project.service";
import type { getTrackerGroups } from "@/services/idea.service";
import type { ActivityResponse } from "@/services/activity.service";
import { requireProjectPageAccess } from "../access-guard";

async function load<T>(path: string, what: string): Promise<T> {
  const res = await apiCall<T>(path);
  if (!res.ok) throw new Error(`Failed to load ${what} (${res.status}): ${res.message}`);
  return res.data;
}

export async function getDashboardData(projectUuid: string) {
  // Access gate: unauthenticated → /login, no project access → 404
  const { auth, project, accessLevel } = await requireProjectPageAccess(projectUuid);

  const [trackerData, stats, activities] = await Promise.all([
    load<Awaited<ReturnType<typeof getTrackerGroups>>>(`/projects/${projectUuid}/ideas/tracker`, "tracker"),
    load<Awaited<ReturnType<typeof getProjectStats>>>(`/projects/${projectUuid}/stats`, "stats"),
    load<ActivityResponse[]>(`/projects/${projectUuid}/activity/feed?take=5`, "activity"),
  ]);

  return {
    project,
    accessLevel,
    trackerData,
    stats,
    activities,
    currentUserUuid: auth.actorUuid,
  };
}
