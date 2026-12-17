"use server";

import { redirect } from "next/navigation";
import { apiCall, type ApiResult } from "@/lib/api-client";
import type { SessionResponse } from "@/services/session.service";

interface ApiKeyResponse {
  uuid: string;
  keyPrefix: string;
  name: string | null;
  lastUsed: string | null;
  expiresAt: string | null;
  createdAt: string;
  roles: string[];
  permissions: string[];
  effectivePermissions: string[];
  agentUuid: string;
  persona: string | null;
}

// An unauthenticated caller is sent to the login page, as the old getServerAuthContext() check did.
function loginIfUnauthorized(result: ApiResult<unknown>) {
  if (!result.ok && result.status === 401) redirect("/login");
}

export async function getApiKeysAction(): Promise<{
  success: boolean;
  data?: ApiKeyResponse[];
  error?: string;
}> {
  const result = await apiCall<ApiKeyResponse[]>("/me/api-keys");
  loginIfUnauthorized(result);
  return result.ok ? { success: true, data: result.data } : { success: false, error: "Failed to fetch API keys" };
}

interface CreateAgentKeyInput {
  name: string;
  roles: string[];
  persona: string | null;
  permissions?: string[];
}

export async function createAgentAndKeyAction(input: CreateAgentKeyInput): Promise<{
  success: boolean;
  key?: string;
  agentUuid?: string;
  error?: string;
}> {
  const result = await apiCall<{ key: string; agentUuid: string }>("/agents/with-key", {
    method: "POST",
    body: input,
  });
  loginIfUnauthorized(result);
  if (result.ok) return { success: true, key: result.data.key, agentUuid: result.data.agentUuid };
  // An invalid permission is the one failure the form can act on; everything else is generic.
  return {
    success: false,
    error: result.status === 400 && result.message.startsWith("Invalid permission") ? result.message : "Failed to create API key",
  };
}

export async function deleteApiKeyAction(uuid: string): Promise<{
  success: boolean;
  error?: string;
}> {
  const result = await apiCall(`/me/api-keys/${encodeURIComponent(uuid)}`, { method: "DELETE" });
  loginIfUnauthorized(result);
  if (result.ok) return { success: true };
  return { success: false, error: result.status === 404 ? "API key not found" : "Failed to delete API key" };
}

export async function getAgentSessionsAction(agentUuid: string): Promise<{
  success: boolean;
  data?: SessionResponse[];
  error?: string;
}> {
  const result = await apiCall<SessionResponse[]>(`/agents/${encodeURIComponent(agentUuid)}/sessions`);
  loginIfUnauthorized(result);
  return result.ok ? { success: true, data: result.data } : { success: false, error: "Failed to fetch agent sessions" };
}

export async function closeSessionAction(sessionUuid: string): Promise<{
  success: boolean;
  error?: string;
}> {
  const result = await apiCall(`/sessions/${encodeURIComponent(sessionUuid)}`, {
    method: "PATCH",
    body: { status: "closed" },
  });
  loginIfUnauthorized(result);
  return result.ok ? { success: true } : { success: false, error: "Failed to close session" };
}

export async function reopenSessionAction(sessionUuid: string): Promise<{
  success: boolean;
  error?: string;
}> {
  const result = await apiCall(`/sessions/${encodeURIComponent(sessionUuid)}`, {
    method: "PATCH",
    body: { status: "active" },
  });
  loginIfUnauthorized(result);
  return result.ok ? { success: true } : { success: false, error: "Failed to reopen session" };
}

interface UpdateAgentInput {
  agentUuid: string;
  name?: string;
  roles?: string[];
  persona?: string | null;
  permissions?: string[];
}

export async function updateAgentAction(input: UpdateAgentInput): Promise<{
  success: boolean;
  error?: string;
}> {
  const { agentUuid, ...changes } = input;
  const result = await apiCall(`/agents/${encodeURIComponent(agentUuid)}`, { method: "PATCH", body: changes });
  if (!result.ok && result.status === 401) return { success: false, error: "Unauthorized" };
  if (result.ok) return { success: true };
  return {
    success: false,
    error: result.status === 400 && result.message.startsWith("Invalid permission") ? result.message : "Failed to update agent",
  };
}
