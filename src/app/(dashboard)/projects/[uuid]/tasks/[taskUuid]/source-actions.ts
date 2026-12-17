"use server";

import { apiCall } from "@/lib/api-client";

export interface ProposalSource {
  uuid: string;
  title: string;
}

export async function getTaskSourceAction(
  proposalUuid: string
): Promise<ProposalSource | null> {
  const result = await apiCall<ProposalSource>(`/proposals/${encodeURIComponent(proposalUuid)}`);
  return result.ok ? { uuid: result.data.uuid, title: result.data.title } : null;
}

export interface IdeaSource {
  uuid: string;
  title: string;
}

// Source link for a Quick Task directly linked to an Idea (Task.ideaUuid).
// A missing or inaccessible idea resolves to null — the panel hides the link.
export async function getTaskIdeaSourceAction(
  ideaUuid: string
): Promise<IdeaSource | null> {
  const result = await apiCall<IdeaSource>(`/ideas/${encodeURIComponent(ideaUuid)}`);
  return result.ok ? { uuid: result.data.uuid, title: result.data.title } : null;
}
