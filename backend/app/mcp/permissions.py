"""MCP tool registration gate. Port of TOOL_PERMISSIONS in src/mcp/tools/permission-map.ts.

A tool in this map (TOOL_PERMISSIONS plus three team read tools from TOOL_READ_PERMISSIONS) is listed, and callable,
only when the agent's effective permissions contain its bit; every other tool is always registered (read tools are
checked per call against the project instead). `tests/test_mcp.py` checks the result against all 20 permission
profiles of contract/mcp-tools.legacy.json.
"""

TOOL_PERMISSIONS: dict[str, str] = {
    "foundry_claim_idea": "idea:write",
    "foundry_release_idea": "idea:write",
    "foundry_move_idea": "idea:write",
    "foundry_pm_create_idea": "idea:write",
    "foundry_edit_idea": "idea:write",
    "foundry_pm_start_elaboration": "idea:write",
    "foundry_pm_skip_elaboration": "idea:write",
    "foundry_pm_validate_elaboration": "idea:admin",
    "foundry_pm_assign_idea": "idea:admin",
    "foundry_pm_create_proposal": "proposal:write",
    "foundry_pm_validate_proposal": "proposal:write",
    "foundry_pm_submit_proposal": "proposal:write",
    "foundry_pm_add_document_draft": "proposal:write",
    "foundry_pm_add_task_draft": "proposal:write",
    "foundry_pm_update_document_draft": "proposal:write",
    "foundry_pm_update_task_draft": "proposal:write",
    "foundry_pm_remove_document_draft": "proposal:write",
    "foundry_pm_remove_task_draft": "proposal:write",
    "foundry_pm_reject_proposal": "proposal:write",
    "foundry_pm_revoke_proposal": "proposal:write",
    "foundry_pm_create_document": "document:write",
    "foundry_pm_update_document": "document:write",
    "foundry_create_report": "document:write",
    "foundry_add_reference": "document:write",
    "foundry_update_reference": "document:write",
    "foundry_remove_reference": "document:write",
    "foundry_pm_assign_task": "proposal:write",
    "foundry_claim_task": "task:write",
    "foundry_release_task": "task:write",
    "foundry_submit_for_verify": "task:write",
    "foundry_report_criteria_self_check": "task:write",
    "foundry_report_work": "task:write",
    "foundry_admin_create_project": "project:write",
    "foundry_admin_create_project_group": "project:write",
    "foundry_admin_update_project_group": "project:write",
    "foundry_admin_delete_project_group": "project:write",
    "foundry_admin_move_project_to_group": "project:write",
    "foundry_admin_approve_proposal": "proposal:admin",
    "foundry_delegate_team_product": "idea:write",
    "foundry_admin_close_proposal": "proposal:admin",
    "foundry_admin_verify_task": "task:admin",
    "foundry_admin_reopen_task": "task:admin",
    "foundry_admin_close_task": "task:admin",
    "foundry_mark_acceptance_criteria": "task:admin",
    "foundry_admin_delete_task": "task:admin",
    "foundry_admin_delete_idea": "idea:admin",
    "foundry_admin_delete_document": "document:admin",
    # read tools that are registered only with their read bit (the other read tools are always listed)
    "foundry_get_project_team": "project:read",
    "foundry_get_idea_team_context": "idea:read",
    "foundry_recommend_team_agent": "idea:read",
}


def is_registered(name: str, permissions: list[str]) -> bool:
    required = TOOL_PERMISSIONS.get(name)
    return required is None or required in permissions
