// Client helpers and types for the connectors REST API (/api/integrations/*, /api/projects/{uuid}/integrations).
// Nothing here logs request bodies: connect requests carry credentials.

import { authFetch } from "@/lib/auth-client";

export type AuthMode = "token" | "oauth";
export type ConnectionStatus = "active" | "error" | "disconnected";

export interface ProviderInfo {
  key: string;
  name: string;
  authModes: AuthMode[];
  oauthConfigured: boolean;
}

export interface ProvidersPayload {
  enabled: boolean;
  reason: string | null;
  webhooksReachable: boolean;
  providers: ProviderInfo[];
}

export interface Connection {
  uuid: string;
  provider: string;
  displayName: string | null;
  status: ConnectionStatus;
  authType: AuthMode;
  lastSyncAt: string | null;
  lastError: string | null;
  createdAt: string;
}

export interface ProjectLink {
  uuid: string;
  connectionUuid: string;
  projectUuid: string;
  externalContainerId: string;
  externalContainerName: string | null;
  statusMapping: Record<string, string>;
  pushEnabled: boolean;
  pullEnabled: boolean;
  syncComments: boolean;
  importNew: boolean;
  enabled: boolean;
  webhookRegistered: boolean;
  lastPolledAt: string | null;
  createdAt: string;
}

export interface SyncInfo {
  mode: "webhook" | "polling";
  reason: string | null;
}

export interface Container {
  id: string;
  name: string;
}

export interface VendorStatus {
  id: string;
  name: string;
  category?: string | null;
}

export interface ExternalLink {
  connectionUuid: string;
  provider: string;
  connectionName: string | null;
  externalId: string;
  externalKey: string | null;
  externalUrl: string | null;
}

export type CallResult<T> =
  | { ok: true; status: number; data: T }
  | { ok: false; status: number; code?: string; message?: string };

export async function integrationsCall<T>(
  path: string,
  init: { method?: "GET" | "POST" | "PUT" | "DELETE"; body?: unknown } = {},
): Promise<CallResult<T>> {
  try {
    const response = await authFetch(path, {
      method: init.method ?? "GET",
      cache: "no-store",
      ...(init.body === undefined ? {} : { headers: { "Content-Type": "application/json" }, body: JSON.stringify(init.body) }),
    });
    let payload: { success?: boolean; data?: T; error?: { code?: string; message?: string } | string } | null = null;
    try {
      payload = await response.json();
    } catch {
      // empty or non-JSON body
    }
    if (response.ok && payload?.success !== false) return { ok: true, status: response.status, data: payload?.data as T };
    const error = payload?.error;
    return {
      ok: false,
      status: response.status,
      code: typeof error === "object" ? error?.code : undefined,
      message: typeof error === "string" ? error : error?.message,
    };
  } catch {
    return { ok: false, status: 0 };
  }
}

// Returned once, by the create call of a GitHub connection: the webhook URL (null when this server is not publicly
// reachable over HTTPS) and the per-connection signing secret.
export interface NewConnection extends Connection {
  webhook?: { url: string | null; secret: string };
}

export const KNOWN_PROVIDER_KEYS = ["linear", "jira", "asana", "monday"] as const;

export interface CredentialField {
  name: "siteUrl" | "email" | "token";
  type: "url" | "email" | "password";
}

// Jira Cloud token auth is site URL + account email + API token; every other provider takes a single token.
// `siteUrl` travels as one of the "extra user-supplied strings" the API passes to the adapter.
export function credentialFields(providerKey: string): CredentialField[] {
  return providerKey === "jira"
    ? [{ name: "siteUrl", type: "url" }, { name: "email", type: "email" }, { name: "token", type: "password" }]
    : [{ name: "token", type: "password" }];
}

// The four Foundry statuses shown to users. "todo" covers the API's `open` and `assigned`.
export const STATUS_ROWS = [
  { id: "todo", keys: ["open", "assigned"] },
  { id: "in_progress", keys: ["in_progress"] },
  { id: "to_verify", keys: ["to_verify"] },
  { id: "done", keys: ["done"] },
] as const;
export type StatusRowId = (typeof STATUS_ROWS)[number]["id"];

export function readStatusMapping(mapping: Record<string, string> | null | undefined): Partial<Record<StatusRowId, string>> {
  const out: Partial<Record<StatusRowId, string>> = {};
  for (const row of STATUS_ROWS) {
    const value = row.keys.map((k) => mapping?.[k]).find(Boolean);
    if (value) out[row.id] = value;
  }
  return out;
}

export function buildStatusMapping(selection: Partial<Record<StatusRowId, string>>): Record<string, string> {
  const out: Record<string, string> = {};
  for (const row of STATUS_ROWS) {
    const value = selection[row.id];
    if (value) for (const key of row.keys) out[key] = value;
  }
  return out;
}

// Only http(s) URLs from the API become hrefs (a vendor-supplied value must never become a javascript: link).
export function safeHttpUrl(value: string | null | undefined): string | null {
  if (!value) return null;
  try {
    const url = new URL(value);
    return url.protocol === "https:" || url.protocol === "http:" ? url.toString() : null;
  } catch {
    return null;
  }
}
