// src/app/(dashboard)/projects/[uuid]/access-guard.ts
// Server-only access guards for project-scoped dashboard pages, backed by the FastAPI backend.
// A project (or sub-entity) the caller cannot see is indistinguishable from one
// that does not exist: both render Next's 404 via notFound().

import { cache } from "react";
import { notFound, redirect } from "next/navigation";
import { apiCall } from "@/lib/api-client";
import type { UserAuthContext } from "@/types/auth";

export type ProjectMemberRole = "viewer" | "editor" | "admin";
export type AccessEntityType = "project" | "idea" | "proposal" | "task" | "document" | "comment";

export interface ProjectSummary {
  uuid: string;
  name: string;
  description: string | null;
  visibility: string;
  groupUuid: string | null;
  createdAt: string;
  updatedAt: string;
}

export interface ProjectPageAccess {
  auth: UserAuthContext;
  project: ProjectSummary;
  accessLevel: ProjectMemberRole;
}

interface MeResponse {
  user: { uuid: string; email: string; name: string; authType: "local" | "oidc"; workspaceAdmin: boolean };
  company: { uuid: string; localAuthEnabled: boolean };
}

/** The signed-in user, or redirect("/login"). Shared per render. */
export const requireUserAuth = cache(async (): Promise<UserAuthContext> => {
  const me = await apiCall<MeResponse>("/auth/me");
  if (!me.ok) {
    if (me.status === 401) redirect("/login");
    throw new Error(`Failed to resolve the signed-in user (${me.status}): ${me.message}`);
  }
  const { user, company } = me.data;
  return {
    type: "user",
    companyUuid: company.uuid,
    actorUuid: user.uuid,
    email: user.email,
    name: user.name,
    authType: user.authType,
    workspaceAdmin: user.workspaceAdmin,
    localAuthEnabled: company.localAuthEnabled,
  };
});

/**
 * Resolve the signed-in user and their access level for `projectUuid`.
 * - unauthenticated → redirect("/login")
 * - missing / other company / private non-member → notFound()
 *
 * Wrapped in React `cache` so the project layout and the page share a single lookup within one server render.
 */
export const requireProjectPageAccess = cache(async (projectUuid: string): Promise<ProjectPageAccess> => {
  const [auth, project] = await Promise.all([
    requireUserAuth(),
    apiCall<ProjectSummary & { accessLevel: ProjectMemberRole | "none" }>(`/projects/${encodeURIComponent(projectUuid)}`),
  ]);
  if (!project.ok) {
    if (project.status === 401) redirect("/login");
    if (project.status === 403 || project.status === 404 || project.status === 422) notFound();
    throw new Error(`Failed to load project (${project.status}): ${project.message}`);
  }
  const { accessLevel, ...summary } = project.data;
  if (accessLevel === "none") notFound();
  return { auth, project: summary as ProjectSummary, accessLevel };
});

/**
 * Whether a sub-entity is viewable under the given project URL: it must exist in the caller's company, belong to
 * `projectUuid`, and the caller must have at least viewer access to its project.
 */
export async function canViewEntityInProject(
  _auth: UserAuthContext,
  entityType: AccessEntityType,
  entityUuid: string,
  projectUuid: string
): Promise<boolean> {
  const res = await apiCall<{ projectUuid: string }>(
    `/entity-access/${entityType}/${encodeURIComponent(entityUuid)}`
  );
  if (res.ok) return res.data.projectUuid === projectUuid;
  if (res.status === 401) redirect("/login");
  if (res.status === 403 || res.status === 404 || res.status === 422) return false;
  throw new Error(`Failed to check access (${res.status}): ${res.message}`);
}

/** Same as canViewEntityInProject, but calls notFound() when not viewable. */
export async function requireEntityInProject(
  auth: UserAuthContext,
  entityType: AccessEntityType,
  entityUuid: string,
  projectUuid: string
): Promise<void> {
  if (!(await canViewEntityInProject(auth, entityType, entityUuid, projectUuid))) {
    notFound();
  }
}
