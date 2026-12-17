"use server";

import { revalidatePath } from "next/cache";
import { apiCall, type ApiResult } from "@/lib/api-client";
import type { getAssignableAgents, getCompanyUsers } from "@/services/agent.service";
import type { ResolvedProjectAgentCwdTarget } from "@/services/project-agent-cwd.service";
import type { AcceptanceCriteriaItemInput } from "@/lib/acceptance-criteria";
import type { InstanceCandidate } from "@/components/agent-presence/instance-picker";

type Result = { success: boolean; error?: string };

function fail(res: Extract<ApiResult<unknown>, { ok: false }>): Result {
  return { success: false, error: res.status === 401 ? "Unauthorized" : res.message };
}

// No project uuid is passed to most actions, so revalidate by route pattern.
function revalidateTask() {
  revalidatePath("/projects/[uuid]/tasks/[taskUuid]", "page");
  revalidatePath("/projects/[uuid]/tasks", "page");
}

async function post(taskUuid: string, verb: string, body?: unknown): Promise<Result> {
  const res = await apiCall(`/tasks/${taskUuid}/${verb}`, { method: "POST", body });
  if (!res.ok) return fail(res);
  revalidateTask();
  return { success: true };
}

// Claim for oneself. The backend records the "assigned" activity.
export async function claimTaskAction(taskUuid: string): Promise<Result> {
  const me = await apiCall<{ user: { uuid: string } }>("/auth/me");
  if (!me.ok) return fail(me);
  return post(taskUuid, "assign-user", { userUuid: me.data.user.uuid });
}

// Claim task to a specific agent, optionally pinning a DURABLE AgentInstance; omitting it assigns the plain agent
// (which also reverts an earlier pin). A project-fixed cwd target overrides the instance (resolved by the backend).
export async function claimTaskToAgentAction(
  taskUuid: string,
  agentUuid: string,
  instanceUuid?: string | null
): Promise<Result> {
  return post(taskUuid, "assign-agent", { agentUuid, instanceUuid: instanceUuid ?? undefined });
}

// Pin a task to a durable AgentInstance WITHOUT waking the agent (no "assigned" activity; the wake is a separate step).
export async function reassignTaskInstanceNoWakeAction(
  taskUuid: string,
  agentUuid: string,
  instanceUuid: string
): Promise<Result> {
  return post(taskUuid, "reassign-instance", { agentUuid, instanceUuid });
}

export async function releaseTaskAction(taskUuid: string): Promise<Result> {
  return post(taskUuid, "release");
}

export async function updateTaskStatusAction(taskUuid: string, newStatus: string): Promise<Result> {
  return post(taskUuid, "status", { status: newStatus });
}

export async function verifyTaskAction(taskUuid: string): Promise<Result> {
  return post(taskUuid, "verify");
}

// Assign task to another user
export async function claimTaskToUserAction(taskUuid: string, userUuid: string): Promise<Result> {
  return post(taskUuid, "assign-user", { userUuid });
}

// Create a new task
interface CreateTaskInput {
  projectUuid: string;
  title: string;
  description?: string;
  priority?: string;
  storyPoints?: number | null;
  acceptanceCriteria?: string | null;
  ideaUuid?: string | null; // Direct Idea link (Quick Tasks)
}

// The Idea Select sends "" for "no idea"; treat it (and whitespace) as no link.
function normalizeIdeaUuid(ideaUuid: string | null | undefined): string | null | undefined {
  if (ideaUuid === undefined || ideaUuid === null) return ideaUuid;
  const trimmed = ideaUuid.trim();
  return trimmed.length > 0 ? trimmed : null;
}

export async function createTaskAction(input: CreateTaskInput): Promise<Result & { taskUuid?: string }> {
  const res = await apiCall<{ uuid: string }>(`/projects/${input.projectUuid}/tasks`, {
    method: "POST",
    body: {
      title: input.title,
      description: input.description || undefined,
      priority: input.priority || "medium",
      storyPoints: input.storyPoints,
      acceptanceCriteria: input.acceptanceCriteria,
      ideaUuid: normalizeIdeaUuid(input.ideaUuid) ?? null,
    },
  });
  if (!res.ok) return fail(res);
  revalidatePath(`/projects/${input.projectUuid}/tasks`);
  return { success: true, taskUuid: res.data.uuid };
}

// Update task editable fields
interface UpdateTaskFieldsInput {
  taskUuid: string;
  projectUuid: string;
  title: string;
  description?: string | null;
  priority?: string;
  storyPoints?: number | null;
  acceptanceCriteria?: string | null;
  acceptanceCriteriaItems?: AcceptanceCriteriaItemInput[];
  ideaUuid?: string | null; // Set / change / clear the direct Idea link; omit to leave unchanged
}

export async function updateTaskFieldsAction(input: UpdateTaskFieldsInput): Promise<Result> {
  const ideaUuid = normalizeIdeaUuid(input.ideaUuid);
  const res = await apiCall(`/tasks/${input.taskUuid}`, {
    method: "PATCH",
    body: {
      title: input.title,
      // The backend only accepts a string description ("" clears it).
      ...(input.description !== undefined ? { description: input.description ?? "" } : {}),
      priority: input.priority,
      storyPoints: input.storyPoints,
      acceptanceCriteria: input.acceptanceCriteria,
      ...(ideaUuid !== undefined ? { ideaUuid } : {}),
      // Only sent when the criteria changed: omitting it keeps the existing marks.
      ...(input.acceptanceCriteriaItems !== undefined
        ? { acceptanceCriteriaItems: input.acceptanceCriteriaItems }
        : {}),
    },
  });
  if (!res.ok) return fail(res);
  revalidatePath(`/projects/${input.projectUuid}/tasks`);
  return { success: true };
}

// Delete a task
export async function deleteTaskAction(taskUuid: string, projectUuid: string): Promise<Result> {
  const res = await apiCall(`/tasks/${taskUuid}`, { method: "DELETE" });
  if (!res.ok) return fail(res);
  revalidatePath(`/projects/${projectUuid}/tasks`);
  return { success: true };
}

// Candidate Ideas for a Quick Task's direct Idea link: same-project, non-container ideas, first 200.
export async function getTaskIdeaOptionsAction(projectUuid: string): Promise<{
  success: boolean;
  data: { uuid: string; title: string }[];
  hasMore: boolean;
  error?: string;
}> {
  const res = await apiCall<{ options: { uuid: string; title: string }[]; hasMore: boolean }>(
    `/projects/${projectUuid}/task-idea-options`
  );
  if (!res.ok) {
    return {
      success: false,
      data: [],
      hasMore: false,
      error: res.status === 401 ? "Unauthorized" : res.status === 403 || res.status === 404 ? "Forbidden" : "Failed to load ideas",
    };
  }
  return { success: true, data: res.data.options, hasMore: res.data.hasMore };
}

// Assignable agents (the caller's own, holding task:write) and company users for the assign modal.
export async function getDeveloperAgentsAction(): Promise<{
  agents: Awaited<ReturnType<typeof getAssignableAgents>>;
  users: Awaited<ReturnType<typeof getCompanyUsers>>;
  currentUserUuid?: string;
}> {
  const res = await apiCall<{
    agents: Awaited<ReturnType<typeof getAssignableAgents>>;
    users: Awaited<ReturnType<typeof getCompanyUsers>>;
    currentUserUuid: string;
  }>("/assignable-agents", { query: { permission: "task:write" } });
  if (!res.ok) return { agents: [], users: [] };
  return res.data;
}

// One agent's daemon instances (online + offline) so the assign modal can pin an ONLINE (host, cwd) place.
export async function getAgentInstancesAction(
  agentUuid: string,
  projectUuid?: string
): Promise<{
  instances: InstanceCandidate[];
  resolvedTarget: ResolvedProjectAgentCwdTarget | null;
}> {
  const res = await apiCall<{ instances: InstanceCandidate[]; resolvedTarget: ResolvedProjectAgentCwdTarget | null }>(
    `/agents/${agentUuid}/instances`,
    { query: { projectUuid } }
  );
  if (!res.ok) return { instances: [], resolvedTarget: null };
  return res.data;
}
