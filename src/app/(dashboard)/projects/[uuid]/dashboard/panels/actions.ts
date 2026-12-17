"use server";

import { apiCall, type ApiResult } from "@/lib/api-client";
import type { getIdeaWithDerivedStatus, BlockedAssignee } from "@/services/idea.service";
import type { getProposalsByIdeaUuid } from "@/services/proposal.service";
import type { listDocumentsByProposalUuids } from "@/services/document.service";
import type { getTask, listTasks } from "@/services/task.service";
import type { listProjects } from "@/services/project.service";
import type { listProjectGroups } from "@/services/project-group.service";
import type { ElaborationResponse } from "@/types/elaboration";

type Failure = { success: false; error: string };

function fail(res: Extract<ApiResult<unknown>, { ok: false }>): Failure {
  return { success: false, error: res.status === 401 ? "Unauthorized" : res.message };
}

type Resolved<T> = NonNullable<Awaited<T>>;

export async function getIdeaAction(ideaUuid: string) {
  const res = await apiCall<Resolved<ReturnType<typeof getIdeaWithDerivedStatus>>>(`/ideas/${ideaUuid}/with-status`);
  if (!res.ok) return res.status === 404 ? { success: false as const, error: "Not found" } : fail(res);
  return { success: true as const, data: res.data };
}

export async function getTaskAction(taskUuid: string) {
  const res = await apiCall<Resolved<ReturnType<typeof getTask>>>(`/tasks/${taskUuid}`);
  if (!res.ok) return res.status === 404 ? { success: false as const, error: "Not found" } : fail(res);
  return { success: true as const, data: res.data };
}

type Moved = Awaited<ReturnType<typeof import("@/services/idea.service").moveIdea>>["moved"];

export async function moveIdeaAction(ideaUuid: string, targetProjectUuid: string) {
  const res = await apiCall<{ moved: Moved }>(`/ideas/${ideaUuid}/move`, {
    method: "PATCH",
    body: { targetProjectUuid },
  });
  if (!res.ok) {
    // A live assignee lacking Editor on the target blocks the move; the dialog names who/what to reassign.
    const blocked = (res.details as { blockedAssignees?: BlockedAssignee[] } | undefined)?.blockedAssignees;
    return {
      success: false as const,
      error: res.status === 401 ? "Unauthorized" : res.message,
      ...(blocked?.length ? { blockedAssignees: blocked } : {}),
    };
  }
  // Cascade counts let the dialog render an accurate success toast.
  return { success: true as const, moved: res.data.moved };
}

// Non-mutating count of what a move would migrate (and who would block it).
export async function moveIdeaPreviewAction(ideaUuid: string, targetProjectUuid: string) {
  const res = await apiCall<{ moved: Moved; blockedAssignees: BlockedAssignee[] }>(`/ideas/${ideaUuid}/move/preview`, {
    query: { targetProjectUuid },
  });
  if (!res.ok) return fail(res);
  return { success: true as const, moved: res.data.moved, blockedAssignees: res.data.blockedAssignees };
}

export async function getProposalsForIdeaAction(_projectUuid: string, ideaUuid: string) {
  const res = await apiCall<Awaited<ReturnType<typeof getProposalsByIdeaUuid>>>(`/ideas/${ideaUuid}/proposals`);
  if (!res.ok) return fail(res);
  return { success: true as const, data: res.data };
}

type TaskList = Awaited<ReturnType<typeof listTasks>>["tasks"];

export async function getTasksForProposalAction(projectUuid: string, proposalUuid: string) {
  const res = await apiCall<TaskList>(`/projects/${projectUuid}/tasks`, {
    query: { proposalUuids: proposalUuid, pageSize: 100 },
  });
  if (!res.ok) return fail(res);
  return { success: true as const, data: res.data };
}

// Quick Tasks linked directly to the Idea (Task.ideaUuid), shown alongside the approved proposals' tasks.
export async function getTasksForIdeaAction(projectUuid: string, ideaUuid: string) {
  const res = await apiCall<TaskList>(`/projects/${projectUuid}/tasks`, { query: { ideaUuid, pageSize: 100 } });
  if (!res.ok) return fail(res);
  return { success: true as const, data: res.data };
}

// `report` Documents across an Idea's approved Proposals, newest first (aggregated server-side).
export async function getReportsForIdeaAction(_projectUuid: string, ideaUuid: string) {
  const res = await apiCall<Awaited<ReturnType<typeof listDocumentsByProposalUuids>>>(`/ideas/${ideaUuid}/reports`);
  if (!res.ok) return fail(res);
  const reports = [...res.data].sort((a, b) => new Date(b.createdAt).getTime() - new Date(a.createdAt).getTime());
  return { success: true as const, data: reports };
}

export async function getProjectsAndGroupsAction() {
  const [projects, groups] = await Promise.all([
    apiCall<Awaited<ReturnType<typeof listProjects>>["projects"]>("/projects", { query: { pageSize: 100 } }),
    apiCall<Awaited<ReturnType<typeof listProjectGroups>>>("/project-groups"),
  ]);
  if (!projects.ok) return fail(projects);
  if (!groups.ok) return fail(groups);
  return { success: true as const, data: { projects: projects.data, groups: groups.data.groups } };
}

// ===== Idea Lineage (single-parent forest) =====

// Set or clear an idea's lineage parent (parentUuid:null detaches). Cycle / same-project validation is server-side.
export async function setIdeaParentAction(ideaUuid: string, parentUuid: string | null) {
  const res = await apiCall<Resolved<ReturnType<typeof import("@/services/idea.service").setIdeaParent>>>(
    `/ideas/${ideaUuid}/parent`,
    { method: "PATCH", body: { parentUuid } }
  );
  if (!res.ok) return fail(res);
  return { success: true as const, data: res.data };
}

// Same-project ideas as candidate parents for the set-parent picker (first 200; `hasMore` warns of truncation).
export async function getProjectIdeasForPickerAction(projectUuid: string) {
  const res = await apiCall<{ uuid: string; title: string }[]>(`/projects/${projectUuid}/idea-picker`);
  if (!res.ok) return fail(res);
  return {
    success: true as const,
    data: res.data,
    total: Number(res.meta?.total ?? res.data.length),
    hasMore: Boolean(res.meta?.hasMore),
  };
}

export async function getElaborationAction(
  ideaUuid: string
): Promise<{ success: true; data: ElaborationResponse } | { success: false; error: string }> {
  const res = await apiCall<ElaborationResponse>(`/ideas/${ideaUuid}/elaboration`);
  if (!res.ok) return fail(res);
  return { success: true, data: res.data };
}
