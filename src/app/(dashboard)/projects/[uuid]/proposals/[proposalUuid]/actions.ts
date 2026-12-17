"use server";

import { revalidatePath } from "next/cache";
import { apiCall, type ApiResult } from "@/lib/api-client";
import type { DocumentDraft, TaskDraft } from "@/services/proposal.service";

type Fail = { success: false; error: string };

function fail(res: Extract<ApiResult<unknown>, { ok: false }>): Fail {
  return { success: false, error: res.status === 401 ? "Unauthorized" : res.message };
}

// The caller has no project uuid for most of these, so revalidate by route pattern.
function revalidateProposal() {
  revalidatePath("/projects/[uuid]/proposals/[proposalUuid]", "page");
  revalidatePath("/projects/[uuid]/proposals", "page");
}

async function transition(proposalUuid: string, verb: string, reviewNote?: string) {
  const res = await apiCall(`/proposals/${proposalUuid}/${verb}`, { method: "POST", body: { reviewNote } });
  if (!res.ok) return fail(res);
  revalidateProposal();
  return { success: true as const };
}

export async function approveProposalAction(proposalUuid: string, reviewNote?: string) {
  return transition(proposalUuid, "approve", reviewNote || undefined);
}

export async function submitProposalAction(proposalUuid: string) {
  return transition(proposalUuid, "submit");
}

export async function rejectProposalAction(proposalUuid: string, reviewNote?: string) {
  return transition(proposalUuid, "reject", reviewNote);
}

export async function closeProposalAction(proposalUuid: string, reviewNote: string) {
  return transition(proposalUuid, "close", reviewNote);
}

export async function revokeProposalAction(proposalUuid: string, reviewNote?: string) {
  return transition(proposalUuid, "revoke", reviewNote);
}

export async function deleteProposalAction(proposalUuid: string, projectUuid: string) {
  const res = await apiCall(`/proposals/${proposalUuid}`, { method: "DELETE" });
  if (!res.ok) return fail(res);
  revalidatePath(`/projects/${projectUuid}/proposals`);
  return { success: true };
}

// ===== Realtime Refresh Action =====

/** Lightweight action for component-level refresh — only returns status + drafts */
export async function getProposalDraftsAction(proposalUuid: string) {
  const res = await apiCall<{ status: string; documentDrafts: DocumentDraft[]; taskDrafts: TaskDraft[] }>(
    `/proposals/${proposalUuid}/drafts`
  );
  if (!res.ok) return { status: null, documentDrafts: [] as DocumentDraft[], taskDrafts: [] as TaskDraft[] };
  return res.data;
}

// ===== Draft Management Actions =====

async function draftCall(proposalUuid: string, path: string, method: "POST" | "PATCH" | "DELETE", body?: unknown) {
  const res = await apiCall<Record<string, unknown>>(`/proposals/${proposalUuid}/${path}`, { method, body });
  if (!res.ok) return fail(res);
  revalidatePath("/projects/[uuid]/proposals/[proposalUuid]", "page");
  return { success: true as const, proposal: res.data };
}

export async function addDocumentDraftAction(
  proposalUuid: string,
  draft: { type: string; title: string; content: string }
) {
  return draftCall(proposalUuid, "document-drafts", "POST", draft);
}

export async function addTaskDraftAction(
  proposalUuid: string,
  draft: {
    title: string;
    description?: string;
    storyPoints?: number;
    priority?: string;
    acceptanceCriteriaItems?: Array<{ description: string; required?: boolean }>;
    dependsOnDraftUuids?: string[];
  }
) {
  return draftCall(proposalUuid, "task-drafts", "POST", draft);
}

export async function updateDocumentDraftAction(
  proposalUuid: string,
  draftUuid: string,
  updates: { type?: string; title?: string; content?: string }
) {
  return draftCall(proposalUuid, `document-drafts/${draftUuid}`, "PATCH", updates);
}

export async function updateTaskDraftAction(
  proposalUuid: string,
  draftUuid: string,
  updates: {
    title?: string;
    description?: string;
    storyPoints?: number;
    priority?: string;
    acceptanceCriteriaItems?: Array<{ description: string; required?: boolean }>;
    dependsOnDraftUuids?: string[];
  }
) {
  return draftCall(proposalUuid, `task-drafts/${draftUuid}`, "PATCH", updates);
}

export async function removeDocumentDraftAction(proposalUuid: string, draftUuid: string) {
  return draftCall(proposalUuid, `document-drafts/${draftUuid}`, "DELETE");
}

export async function removeTaskDraftAction(proposalUuid: string, draftUuid: string) {
  return draftCall(proposalUuid, `task-drafts/${draftUuid}`, "DELETE");
}
