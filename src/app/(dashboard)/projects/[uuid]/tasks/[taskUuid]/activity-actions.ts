"use server";

import { apiCall } from "@/lib/api-client";
import type { ActivityResponse } from "@/services/activity.service";

export async function getTaskActivitiesAction(
  taskUuid: string
): Promise<{ activities: ActivityResponse[]; total: number }> {
  // Newest 50 with actor names; a missing or hidden task is an empty list, as before.
  const result = await apiCall<{ activities: ActivityResponse[]; total: number }>(
    `/tasks/${encodeURIComponent(taskUuid)}/activities`
  );
  return result.ok ? result.data : { activities: [], total: 0 };
}
