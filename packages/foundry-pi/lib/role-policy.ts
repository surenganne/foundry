export type FoundryRole = "reviewer" | "worker";

const REVIEWER_TOOLS = new Set([
  "foundry_list_tasks",
  "foundry_list_projects",
  "foundry_search",
  "foundry_checkin",
  "foundry_add_comment",
]);

const WORKER_TOOLS = new Set([
  "foundry_claim_task",
  "foundry_release_task",
  "foundry_update_task",
  "foundry_report_work",
  "foundry_report_criteria_self_check",
  "foundry_submit_for_verify",
  "foundry_session_checkin_task",
  "foundry_session_checkout_task",
]);

export function isRoleToolAllowed(role: FoundryRole, name: string): boolean {
  if (role !== "reviewer" && role !== "worker") return false;
  return /^foundry_get_[a-z][a-z0-9_]*$/.test(name) || REVIEWER_TOOLS.has(name) ||
    (role === "worker" && WORKER_TOOLS.has(name));
}
