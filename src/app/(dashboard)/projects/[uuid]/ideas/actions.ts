"use server";

import { revalidatePath } from "next/cache";
import { apiCall } from "@/lib/api-client";

interface Attachment {
  type: string;
  name: string;
  url: string;
  content?: string; // For text-based files like .md
}

interface CreateIdeaInput {
  projectUuid: string;
  title: string;
  content?: string;
  attachments?: Attachment[];
  isContainer?: boolean;
}

export async function createIdeaAction(input: CreateIdeaInput) {
  const res = await apiCall<{ uuid: string }>(`/projects/${input.projectUuid}/ideas`, {
    method: "POST",
    body: {
      title: input.title,
      content: input.content || undefined,
      attachments: input.attachments || undefined,
      isContainer: input.isContainer,
    },
  });
  if (!res.ok) return { success: false, error: res.status === 401 ? "Unauthorized" : res.message };
  revalidatePath(`/projects/${input.projectUuid}/ideas`);
  return { success: true, ideaUuid: res.data.uuid };
}

interface UpdateIdeaInput {
  ideaUuid: string;
  projectUuid: string;
  title: string;
  content: string | null;
  isContainer?: boolean;
}

export async function updateIdeaAction(input: UpdateIdeaInput) {
  const res = await apiCall<Record<string, unknown>>(`/ideas/${input.ideaUuid}`, {
    method: "PATCH",
    body: {
      title: input.title,
      content: input.content ?? "",
      ...(input.isContainer !== undefined ? { isContainer: input.isContainer } : {}),
    },
  });
  if (!res.ok) return { success: false, error: res.status === 401 ? "Unauthorized" : res.message };
  revalidatePath(`/projects/${input.projectUuid}/ideas`);
  return { success: true, idea: res.data };
}

export async function deleteIdeaAction(ideaUuid: string, projectUuid: string) {
  const res = await apiCall(`/ideas/${ideaUuid}`, { method: "DELETE" });
  if (!res.ok) return { success: false, error: res.status === 401 ? "Unauthorized" : res.message };
  revalidatePath(`/projects/${projectUuid}/ideas`);
  return { success: true };
}

/** Enriched ideas for client-side refetch (SSE-driven updates). */
export async function fetchIdeasAction(projectUuid: string) {
  const res = await apiCall<{
    ideas: Array<Record<string, unknown> & { uuid: string; commentCount: number }>;
    usedIdeaUuids: string[];
    ideaProposalMap: Record<string, string>;
  }>(`/projects/${projectUuid}/ideas/overview`);
  if (!res.ok) return { success: false as const, error: res.status === 401 ? "Unauthorized" : res.message };
  return { success: true as const, data: res.data };
}
