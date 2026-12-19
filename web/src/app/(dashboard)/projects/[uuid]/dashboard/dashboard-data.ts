import { apiCall } from "@/lib/api-client";
import type { ActivityResponse, GetProjectStatsResult, GetTrackerGroupsResult } from "@/types/api";
import { requireProjectPageAccess } from "../access-guard";

/** Shape returned by GET /projects/:uuid/stats (see api/app/api/projects.py). */
type ProjectStatsEnvelope = {
  stats: GetProjectStatsResult;
  recentActivities: ActivityResponse[];
};

async function load<T>(path: string, what: string): Promise<T> {
  const res = await apiCall<T>(path);
  if (!res.ok) throw new Error(`Failed to load ${what} (${res.status}): ${res.message}`);
  return res.data;
}

export async function getDashboardData(projectUuid: string) {
  // Access gate: unauthenticated → /login, no project access → 404
  const { auth, project, accessLevel } = await requireProjectPageAccess(projectUuid);

  const [trackerData, statsEnvelope, feedActivities] = await Promise.all([
    load<GetTrackerGroupsResult>(`/projects/${projectUuid}/ideas/tracker`, "tracker"),
    load<ProjectStatsEnvelope>(`/projects/${projectUuid}/stats`, "stats"),
    load<ActivityResponse[]>(`/projects/${projectUuid}/activity/feed?take=5`, "activity"),
  ]);

  return {
    project,
    accessLevel,
    trackerData,
    // Unwrap the API envelope so callers get GetProjectStatsResult, not { stats, recentActivities }.
    stats: statsEnvelope.stats,
    // Prefer the activities bundled with stats when present; otherwise the feed.
    activities:
      statsEnvelope.recentActivities?.length > 0
        ? statsEnvelope.recentActivities
        : feedActivities,
    currentUserUuid: auth.actorUuid,
  };
}
