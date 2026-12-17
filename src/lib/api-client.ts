// Server-side client for the FastAPI backend (Phase 7e). Used by Server Components and Server Actions in place of
// direct service/Prisma calls. Forwards the caller's HTTP-only auth cookies, so FastAPI resolves the same user the
// Next.js middleware did, and sends `X-Foundry-Client: dashboard` so the backend applies the dashboard-only side
// effects (activity rows, key-name sync) that the old server actions performed.
// The browser never calls this: it holds cookies server-side only, and the API base URL is a server env var.

import { cookies } from "next/headers";

const AUTH_COOKIES = ["oidc_access_token", "user_session"] as const;

export type ApiResult<T> =
  | { ok: true; status: number; data: T; meta?: Record<string, unknown> }
  | { ok: false; status: number; code: string; message: string; details?: unknown };

export function apiBaseUrl(): string {
  return (process.env.FOUNDRY_API_URL || "http://127.0.0.1:8000").replace(/\/+$/, "");
}

interface ApiOptions {
  method?: "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
  body?: unknown;
  query?: Record<string, string | number | boolean | null | undefined | string[]>;
}

function buildUrl(path: string, query?: ApiOptions["query"]): string {
  const url = new URL(`${apiBaseUrl()}/api${path.startsWith("/") ? path : `/${path}`}`);
  for (const [key, value] of Object.entries(query ?? {})) {
    if (value === undefined || value === null) continue;
    url.searchParams.set(key, Array.isArray(value) ? value.join(",") : String(value));
  }
  return url.toString();
}

async function authCookieHeader(): Promise<string> {
  const store = await cookies();
  return AUTH_COOKIES.flatMap((name) => {
    const value = store.get(name)?.value;
    return value ? [`${name}=${value}`] : [];
  }).join("; ");
}

/**
 * Call `/api{path}` as the signed-in user. Never throws on an HTTP error: the backend's
 * `{success:false,error:{code,message,details?}}` envelope becomes `{ok:false,...}`. A network failure is reported as
 * status 0 / code "UNREACHABLE" so callers can show one generic message.
 */
export async function apiCall<T = unknown>(path: string, options: ApiOptions = {}): Promise<ApiResult<T>> {
  const headers: Record<string, string> = { "X-Foundry-Client": "dashboard" };
  const cookie = await authCookieHeader();
  if (cookie) headers.Cookie = cookie;
  if (options.body !== undefined) headers["Content-Type"] = "application/json";

  let response: Response;
  try {
    response = await fetch(buildUrl(path, options.query), {
      method: options.method ?? "GET",
      headers,
      body: options.body === undefined ? undefined : JSON.stringify(options.body),
      cache: "no-store",
    });
  } catch {
    return { ok: false, status: 0, code: "UNREACHABLE", message: "API unreachable" };
  }

  let payload: unknown = null;
  try {
    payload = await response.json();
  } catch {
    // empty or non-JSON body: fall through to the status-based result
  }
  const envelope = (payload ?? {}) as {
    success?: boolean;
    data?: T;
    meta?: Record<string, unknown>;
    error?: string | { code?: string; message?: string; details?: unknown };
  };
  if (response.ok && envelope.success !== false) {
    return { ok: true, status: response.status, data: envelope.data as T, meta: envelope.meta };
  }
  // Some legacy-pinned errors (e.g. 409 dependency block) carry a bare string `error` plus extra top-level fields.
  const error = envelope.error;
  const message = typeof error === "string" ? error : (error?.message ?? `Request failed (${response.status})`);
  const code = typeof error === "object" && error?.code ? error.code : `HTTP_${response.status}`;
  const details = typeof error === "object" ? error?.details : (payload ?? undefined);
  return { ok: false, status: response.status, code, message, details };
}
