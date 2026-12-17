"use server";

import { revalidatePath } from "next/cache";
import { apiCall } from "@/lib/api-client";
import type { DocumentDraftInput, TaskDraftInput, listProposals } from "@/services/proposal.service";

type ProposalList = Awaited<ReturnType<typeof listProposals>>["proposals"];

// Create Proposal
export async function createProposalAction(
  projectUuid: string,
  data: {
    title: string;
    description?: string;
    inputType: "idea" | "document";
    inputUuids: string[];
    documentDrafts?: DocumentDraftInput[];
    taskDrafts?: TaskDraftInput[];
  }
) {
  const res = await apiCall<Record<string, unknown>>(`/projects/${projectUuid}/proposals`, {
    method: "POST",
    body: data,
  });
  if (!res.ok) return { success: false, error: res.status === 401 ? "Unauthorized" : res.message };
  revalidatePath(`/projects/${projectUuid}/proposals`);
  return { success: true, proposal: res.data };
}

/** Proposals for client-side refetch (SSE-driven updates). */
export async function fetchProposalsAction(projectUuid: string) {
  const res = await apiCall<ProposalList>(`/projects/${projectUuid}/proposals/overview`);
  if (!res.ok) return { success: false as const, error: res.status === 401 ? "Unauthorized" : res.message };
  return { success: true as const, data: res.data };
}
