"use server";

import { apiCall } from "@/lib/api-client";
import type { ActivityResponse } from "@/services/activity.service";

export async function getIdeaActivitiesAction(
  ideaUuid: string
): Promise<{ activities: ActivityResponse[]; total: number }> {
  // Newest 50 with actor names; a missing or hidden idea is an empty list, as before.
  const result = await apiCall<{ activities: ActivityResponse[]; total: number }>(
    `/ideas/${encodeURIComponent(ideaUuid)}/activities`
  );
  return result.ok ? result.data : { activities: [], total: 0 };
}
