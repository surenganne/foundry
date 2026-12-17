"use server";

import { revalidatePath } from "next/cache";
import { apiCall, type ApiResult } from "@/lib/api-client";
import type { InstanceCandidate } from "@/components/agent-presence/instance-picker";
import type { ResolvedProjectAgentCwdTarget } from "@/services/project-agent-cwd.service";
import type { getAssignableAgents, getCompanyUsers } from "@/services/agent.service";

function fail(res: Extract<ApiResult<unknown>, { ok: false }>) {
  return { success: false, error: res.status === 401 ? "Unauthorized" : res.message };
}

// No project uuid is passed in, so revalidate by route pattern.
function revalidateIdea() {
  revalidatePath("/projects/[uuid]/ideas/[ideaUuid]", "page");
  revalidatePath("/projects/[uuid]/ideas", "page");
}

async function post(ideaUuid: string, verb: string, body?: unknown): Promise<{ success: boolean; error?: string }> {
  const res = await apiCall(`/ideas/${ideaUuid}/${verb}`, { method: "POST", body });
  if (!res.ok) return fail(res);
  revalidateIdea();
  return { success: true };
}

// Claim for oneself. The backend records the "assigned" activity when a user assigns themself.
export async function claimIdeaAction(ideaUuid: string) {
  const me = await apiCall<{ user: { uuid: string } }>("/auth/me");
  if (!me.ok) return fail(me);
  return post(ideaUuid, "assign-user", { userUuid: me.data.user.uuid });
}

// Claim idea to a specific agent, optionally pinning a DURABLE AgentInstance (omitting it re-assigns the plain agent,
// which also reverts an earlier instance pin). The backend resolves a project-fixed cwd target.
export async function claimIdeaToAgentAction(ideaUuid: string, agentUuid: string, instanceUuid?: string | null) {
  return post(ideaUuid, "assign-agent", { agentUuid, instanceUuid: instanceUuid ?? undefined });
}

// Pin an idea to a durable AgentInstance WITHOUT waking the agent (no "assigned" activity; the wake is a separate step).
export async function reassignIdeaInstanceNoWakeAction(ideaUuid: string, agentUuid: string, instanceUuid: string) {
  return post(ideaUuid, "reassign-instance", { agentUuid, instanceUuid });
}

// Claim idea to a specific user (all their PM agents can see it)
export async function claimIdeaToUserAction(ideaUuid: string, userUuid: string) {
  return post(ideaUuid, "assign-user", { userUuid });
}

// Release idea (clear assignee; completed lifecycle state is preserved)
export async function releaseIdeaAction(ideaUuid: string) {
  return post(ideaUuid, "release");
}

// Assignable agents (the caller's own, holding idea:write) and company users for the assign-idea modal.
export async function getPmAgentsAction(): Promise<{
  agents: Awaited<ReturnType<typeof getAssignableAgents>>;
  users: Awaited<ReturnType<typeof getCompanyUsers>>;
}> {
  const res = await apiCall<{
    agents: Awaited<ReturnType<typeof getAssignableAgents>>;
    users: Awaited<ReturnType<typeof getCompanyUsers>>;
  }>("/assignable-agents", { query: { permission: "idea:write" } });
  if (!res.ok) return { agents: [], users: [] };
  return { agents: res.data.agents, users: res.data.users };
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
