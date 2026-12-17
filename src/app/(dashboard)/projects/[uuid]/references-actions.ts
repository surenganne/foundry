"use server";

// Server Actions for Reference Artifacts (external evidence linked to a proposal/task). They call the FastAPI
// reference routes as the signed-in user; access is resolved there from the reference's target entity.
// Agents have dedicated MCP tools for the same operations.

import { apiCall } from "@/lib/api-client";
import type { ReferenceArtifactResponse } from "@/services/reference-artifact.service";

const validTargetTypes = ["proposal", "task"] as const;

type ListResult =
  | { success: true; references: ReferenceArtifactResponse[] }
  | { success: false; error: string };

type MutationResult =
  | { success: true; reference: ReferenceArtifactResponse }
  | { success: false; error: string };

type DeleteResult = { success: true } | { success: false; error: string };

const isValidTarget = (type: string) => (validTargetTypes as readonly string[]).includes(type);

// List references for a proposal/task target (oldest-first, company-scoped).
export async function listReferencesAction(
  targetType: string,
  targetUuid: string,
): Promise<ListResult> {
  if (!isValidTarget(targetType)) {
    return { success: false, error: `Invalid target type: ${targetType}` };
  }
  const result = await apiCall<{ references: ReferenceArtifactResponse[] }>("/references", {
    query: { targetType, targetUuid },
  });
  if (result.ok) return { success: true, references: result.data.references };
  if (result.status === 401) return { success: false, error: "unauthorized" };
  return { success: false, error: result.status === 404 ? result.message : "Failed to load references" };
}

// Create a reference artifact attached to a proposal/task.
export async function createReferenceAction(input: {
  targetType: string;
  targetUuid: string;
  type: string;
  url: string;
  title: string;
  notes?: string | null;
}): Promise<MutationResult> {
  if (!isValidTarget(input.targetType)) {
    return { success: false, error: `Invalid target type: ${input.targetType}` };
  }
  const result = await apiCall<ReferenceArtifactResponse>("/references", {
    method: "POST",
    body: { ...input, notes: input.notes ?? null },
  });
  if (result.ok) return { success: true, reference: result.data };
  return { success: false, error: result.status === 401 ? "unauthorized" : result.message };
}

// Update a reference artifact (partial: type/url/title/notes).
export async function updateReferenceAction(input: {
  uuid: string;
  type?: string;
  url?: string;
  title?: string;
  notes?: string | null;
}): Promise<MutationResult> {
  const { uuid, ...changes } = input;
  const result = await apiCall<ReferenceArtifactResponse>(`/references/${encodeURIComponent(uuid)}`, {
    method: "PATCH",
    body: changes,
  });
  if (result.ok) return { success: true, reference: result.data };
  return { success: false, error: result.status === 401 ? "unauthorized" : result.message };
}

// Delete a reference artifact by UUID (company-scoped).
export async function deleteReferenceAction(uuid: string): Promise<DeleteResult> {
  const result = await apiCall(`/references/${encodeURIComponent(uuid)}`, { method: "DELETE" });
  if (result.ok) return { success: true };
  return { success: false, error: result.status === 401 ? "unauthorized" : result.message };
}
