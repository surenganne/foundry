// src/mcp/tools/permission-map.ts
//
// Coverage contract for permission-gated MCP tools.
//
// Tests (src/mcp/__tests__/server.test.ts) use this map to assert that every
// `registerPermissionedTool` call uses the expected Permission. Registration
// keeps that permission inline beside its handler. The central project-access
// wrapper also derives a default project level from this map, with explicit
// overrides below for management, public mutations and company-wide tools.
//
// Public reads keep their registration surface and are capability-checked at
// call time by TOOL_READ_PERMISSIONS. The exception is `foundry_create_report`, which is public-namespaced
// (no `pm_` prefix per add-idea-completion-report Tech Design §"MCP tool
// contract") but IS gated on `document:write` — it appears here because it
// goes through `registerPermissionedTool`. Session tools (session.ts) remain
// ungated. See Tech Design §5.3.

import type { Permission } from "@/lib/authz/types";

export const TOOL_PERMISSIONS = {
  // ===== pm.ts =====
  // Idea mutations
  foundry_claim_idea: "idea:write",
  foundry_release_idea: "idea:write",
  foundry_move_idea: "idea:write",
  foundry_pm_create_idea: "idea:write",
  foundry_edit_idea: "idea:write",
  // Elaboration (idea:write per §5.3)
  foundry_pm_start_elaboration: "idea:write",
  foundry_pm_skip_elaboration: "idea:write",
  // Resolution is admin-gated (idea:admin) per simplify-elaboration-flow Tech
  // Design §MCP & permissions: only admin_agent can resolve; pm_agent's preset
  // (idea:write) cannot, by design. Exposed under the legacy name
  // `foundry_pm_validate_elaboration` (reused, not a new tool).
  foundry_pm_validate_elaboration: "idea:admin",
  // Idea assignment (MCP surface over the human assign-idea action). Gated
  // idea:admin — a directed reassignment/takeover is an admin-level action,
  // aligning with foundry_pm_validate_elaboration; the pm_agent preset (idea:write)
  // cannot see it, only admin_agent (idea:admin) can.
  foundry_pm_assign_idea: "idea:admin",
  // Proposal writes
  foundry_pm_create_proposal: "proposal:write",
  foundry_pm_validate_proposal: "proposal:write",
  foundry_pm_submit_proposal: "proposal:write",
  foundry_pm_add_document_draft: "proposal:write",
  foundry_pm_add_task_draft: "proposal:write",
  foundry_pm_update_document_draft: "proposal:write",
  foundry_pm_update_task_draft: "proposal:write",
  foundry_pm_remove_document_draft: "proposal:write",
  foundry_pm_remove_task_draft: "proposal:write",
  foundry_pm_reject_proposal: "proposal:write",
  foundry_pm_revoke_proposal: "proposal:write",
  // Document writes
  foundry_pm_create_document: "document:write",
  foundry_pm_update_document: "document:write",
  // Idea-completion report (public-namespaced, gated on document:write).
  // See add-idea-completion-report spec delta `mcp-tool-surface`.
  foundry_create_report: "document:write",
  // Reference artifact writes — reuse the `document` resource (no new bit), per
  // the reference-artifacts Tech Design. Targets idea/proposal/task; read path is
  // inline on foundry_get_idea / foundry_get_proposal / foundry_get_task; no read tool.
  foundry_add_reference: "document:write",
  foundry_update_reference: "document:write",
  foundry_remove_reference: "document:write",
  // Task-editing tools historically on the PM surface.
  // Mapped to proposal:write to preserve 0.6.x dev boundaries (AC4): dev has
  // task:write but not proposal:write, so dev keeps exactly its 0.6.x tool set.
  foundry_pm_assign_task: "proposal:write",

  // ===== developer.ts =====
  foundry_claim_task: "task:write",
  foundry_release_task: "task:write",
  foundry_submit_for_verify: "task:write",
  foundry_report_criteria_self_check: "task:write",
  foundry_report_work: "task:write",

  // ===== admin.ts =====
  // Project write (includes Project and ProjectGroup mutations per §2.3)
  foundry_admin_create_project: "project:write",
  foundry_admin_create_project_group: "project:write",
  foundry_admin_update_project_group: "project:write",
  foundry_admin_delete_project_group: "project:write",
  foundry_admin_move_project_to_group: "project:write",
  // Proposal admin (approve + admin-only close)
  foundry_admin_approve_proposal: "proposal:admin",
  // Idea Team: the current orchestrator delegates product work
  foundry_delegate_team_product: "idea:write",
  foundry_admin_close_proposal: "proposal:admin",
  // Task admin (verify, reopen, close)
  foundry_admin_verify_task: "task:admin",
  foundry_admin_reopen_task: "task:admin",
  foundry_admin_close_task: "task:admin",
  // Admin-only task tools in 0.6.x (mark_acceptance_criteria, admin_delete_task).
  // Mapped to task:admin so backward-compat AC4 (dev) holds — dev does not have task:admin.
  foundry_mark_acceptance_criteria: "task:admin",
  foundry_admin_delete_task: "task:admin",
  // Admin-only destructive tools in 0.6.x. Mapped to the *:admin permission so pm
  // doesn't inherit them via idea:write / document:write — keeps admin-only surface
  // for these delete operations.
  foundry_admin_delete_idea: "idea:admin",
  foundry_admin_delete_document: "document:admin",
} as const satisfies Record<string, Permission>;

export type ManagedToolName = keyof typeof TOOL_PERMISSIONS;

// Call-time gates also apply to public reads: an owner's effective access can
// never supply an agent capability that the API key does not have.
export const TOOL_READ_PERMISSIONS: Record<string, Permission> = {
  foundry_get_project: "project:read",
  foundry_get_project_team: "project:read",
  foundry_get_idea_team_context: "idea:read",
  foundry_recommend_team_agent: "idea:read",
  foundry_list_projects: "project:read",
  foundry_get_project_groups: "project:read",
  foundry_get_project_group: "project:read",
  foundry_get_group_dashboard: "project:read",
  foundry_get_activity: "project:read",
  foundry_get_idea: "idea:read",
  foundry_get_ideas: "idea:read",
  foundry_get_available_ideas: "idea:read",
  foundry_get_elaboration: "idea:read",
  foundry_get_task: "task:read",
  foundry_list_tasks: "task:read",
  foundry_get_available_tasks: "task:read",
  foundry_get_unblocked_tasks: "task:read",
  foundry_get_proposal: "proposal:read",
  foundry_get_proposals: "proposal:read",
  foundry_get_document: "document:read",
  foundry_get_documents: "document:read",
};

export type ToolProjectAccessPolicy =
  | { scope: "resource"; required: "viewer" | "editor" | "manage_project" }
  | { scope: "group" }
  | { scope: "company" | "filtered" };

// Exceptions are explicit: company tools do not touch project content, while
// filtered tools delegate the accessible-project intersection to their service.
// Public tool names alone do not tell us whether a call reads or writes.
export const TOOL_PROJECT_ACCESS_OVERRIDES = {
  foundry_get_project: { scope: "resource", required: "viewer" },
  foundry_get_project_team: { scope: "resource", required: "viewer" },
  foundry_get_idea_team_context: { scope: "resource", required: "viewer" },
  foundry_recommend_team_agent: { scope: "resource", required: "viewer" },
  foundry_get_ideas: { scope: "resource", required: "viewer" },
  foundry_get_documents: { scope: "resource", required: "viewer" },
  foundry_get_document: { scope: "resource", required: "viewer" },
  foundry_get_activity: { scope: "resource", required: "viewer" },
  foundry_get_task: { scope: "resource", required: "viewer" },
  foundry_list_tasks: { scope: "resource", required: "viewer" },
  foundry_get_proposals: { scope: "resource", required: "viewer" },
  foundry_get_available_ideas: { scope: "resource", required: "viewer" },
  foundry_get_available_tasks: { scope: "resource", required: "viewer" },
  foundry_get_idea: { scope: "resource", required: "viewer" },
  foundry_get_proposal: { scope: "resource", required: "viewer" },
  foundry_get_unblocked_tasks: { scope: "resource", required: "viewer" },
  foundry_get_comments: { scope: "resource", required: "viewer" },
  foundry_get_elaboration: { scope: "resource", required: "viewer" },
  foundry_search_mentionables: { scope: "resource", required: "viewer" },
  foundry_add_comment: { scope: "resource", required: "editor" },
  foundry_request_review: { scope: "resource", required: "editor" },
  foundry_answer_elaboration: { scope: "resource", required: "editor" },
  foundry_create_tasks: { scope: "resource", required: "editor" },
  foundry_update_task: { scope: "resource", required: "editor" },
  foundry_get_session: { scope: "resource", required: "viewer" },
  foundry_close_session: { scope: "resource", required: "editor" },
  foundry_reopen_session: { scope: "resource", required: "editor" },
  foundry_session_heartbeat: { scope: "resource", required: "editor" },
  foundry_session_checkin_task: { scope: "resource", required: "editor" },
  foundry_session_checkout_task: { scope: "resource", required: "editor" },
  foundry_admin_move_project_to_group: { scope: "resource", required: "manage_project" },
  foundry_admin_delete_project_group: { scope: "resource", required: "manage_project" },

  foundry_list_projects: { scope: "filtered" },
  foundry_search: { scope: "filtered" },
  foundry_get_my_assignments: { scope: "filtered" },
  foundry_checkin: { scope: "filtered" },
  foundry_get_project_groups: { scope: "filtered" },
  foundry_get_project_group: { scope: "filtered" },
  foundry_get_group_dashboard: { scope: "filtered" },

  foundry_get_notifications: { scope: "company" },
  foundry_mark_notification_read: { scope: "company" },
  foundry_list_sessions: { scope: "company" },
  foundry_create_session: { scope: "company" },
  foundry_admin_create_project: { scope: "company" },
  foundry_admin_create_project_group: { scope: "company" },
  foundry_admin_update_project_group: { scope: "group" },
} as const satisfies Record<string, ToolProjectAccessPolicy>;

/** Fail registration when a new tool has no reviewed access policy. */
export function getToolProjectAccessPolicy(name: string): ToolProjectAccessPolicy {
  if (Object.hasOwn(TOOL_PROJECT_ACCESS_OVERRIDES, name)) {
    return TOOL_PROJECT_ACCESS_OVERRIDES[name as keyof typeof TOOL_PROJECT_ACCESS_OVERRIDES];
  }
  if (Object.hasOwn(TOOL_PERMISSIONS, name)) {
    const [resource, action] = TOOL_PERMISSIONS[name as ManagedToolName].split(":");
    return {
      scope: "resource",
      required: action === "read" ? "viewer" : resource === "project" ? "manage_project" : "editor",
    };
  }
  throw new Error(`MCP tool missing explicit project access classification: ${name}`);
}
