"use server";

// Server Actions for Project mutations. They call the FastAPI project routes as the signed-in user.

import { revalidatePath } from "next/cache";
import { apiCall } from "@/lib/api-client";
import type { ProjectVisibility } from "@/services/project-access.service";

// Error response type
export interface ActionError {
  success: false;
  error: string;
}

// Success response type
export interface ActionSuccess<T> {
  success: true;
  data: T;
}

const failure = (status: number, message: string): ActionError => ({
  success: false,
  error: status === 401 ? "Unauthorized" : message,
});

// Create project action
export async function createProject(
  name: string,
  description?: string,
  visibility: ProjectVisibility = "public"
): Promise<ActionSuccess<{ uuid: string }> | ActionError> {
  if (visibility !== "public" && visibility !== "private") {
    return { success: false, error: "Invalid visibility" };
  }
  const result = await apiCall<{ uuid: string }>("/projects", {
    method: "POST",
    body: { name, description, visibility },
  });
  if (!result.ok) return failure(result.status, result.message);

  revalidatePath("/projects");
  return { success: true, data: { uuid: result.data.uuid } };
}

// Update project action
export async function updateProject(
  uuid: string,
  data: { name?: string; description?: string }
): Promise<ActionSuccess<{ uuid: string }> | ActionError> {
  const result = await apiCall<{ uuid: string }>(`/projects/${encodeURIComponent(uuid)}`, {
    method: "PATCH",
    body: data,
  });
  if (!result.ok) return failure(result.status, result.status === 404 ? "Project not found" : result.message);

  revalidatePath("/projects");
  revalidatePath(`/projects/${uuid}/dashboard`);
  return { success: true, data: { uuid: result.data.uuid } };
}

// Delete project action
export async function deleteProject(
  uuid: string
): Promise<ActionSuccess<null> | ActionError> {
  const result = await apiCall(`/projects/${encodeURIComponent(uuid)}`, { method: "DELETE" });
  if (!result.ok) return failure(result.status, result.status === 404 ? "Project not found" : result.message);

  revalidatePath("/projects");
  return { success: true, data: null };
}
