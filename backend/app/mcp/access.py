"""Per-call project access gate for MCP tools. Port of authorizeToolProjectAccess (src/mcp/tools/project-access.ts) and
the policy half of src/mcp/tools/permission-map.ts; the gate runs before every handler like legacy's presence wrapper.

Callers: app/mcp/server.py (`authorize` before each tool handler). Reads Project / ReferenceArtifact / AgentSession /
SessionTaskCheckin / Proposal rows and project + group access through app.services.project_access. Failures surface as
an error result whose text is the exception message (legacy) - `McpToolError` carries those texts.
"""

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.context import AgentAuthContext
from app.core.errors import ApiError
from app.mcp.permissions import TOOL_PERMISSIONS
from app.models.schema import AgentSession, Project, Proposal, ReferenceArtifact, SessionTaskCheckin
from app.services.project_access import (
    AccessScope,
    GroupOperation,
    ProjectAccessDeniedError,
    get_project_access,
    level_at_least,
    require_group_operation,
    require_project_operation,
    resolve_entity_project_uuid,
)
from app.services.project_group_mutation import group_auth

# tool -> (scope, required). scope: resource | filtered | company | group
OVERRIDES: dict[str, tuple[str, str | None]] = {
    "foundry_get_project": ("resource", "viewer"),
    "foundry_get_project_team": ("resource", "viewer"),
    "foundry_get_idea_team_context": ("resource", "viewer"),
    "foundry_recommend_team_agent": ("resource", "viewer"),
    "foundry_get_ideas": ("resource", "viewer"),
    "foundry_get_documents": ("resource", "viewer"),
    "foundry_get_document": ("resource", "viewer"),
    "foundry_get_activity": ("resource", "viewer"),
    "foundry_get_task": ("resource", "viewer"),
    "foundry_list_tasks": ("resource", "viewer"),
    "foundry_get_proposals": ("resource", "viewer"),
    "foundry_get_available_ideas": ("resource", "viewer"),
    "foundry_get_available_tasks": ("resource", "viewer"),
    "foundry_get_idea": ("resource", "viewer"),
    "foundry_get_proposal": ("resource", "viewer"),
    "foundry_get_unblocked_tasks": ("resource", "viewer"),
    "foundry_get_comments": ("resource", "viewer"),
    "foundry_get_elaboration": ("resource", "viewer"),
    "foundry_search_mentionables": ("resource", "viewer"),
    "foundry_add_comment": ("resource", "editor"),
    "foundry_request_review": ("resource", "editor"),
    "foundry_answer_elaboration": ("resource", "editor"),
    "foundry_create_tasks": ("resource", "editor"),
    "foundry_update_task": ("resource", "editor"),
    "foundry_get_session": ("resource", "viewer"),
    "foundry_close_session": ("resource", "editor"),
    "foundry_reopen_session": ("resource", "editor"),
    "foundry_session_heartbeat": ("resource", "editor"),
    "foundry_session_checkin_task": ("resource", "editor"),
    "foundry_session_checkout_task": ("resource", "editor"),
    "foundry_admin_move_project_to_group": ("resource", "manage_project"),
    "foundry_admin_delete_project_group": ("resource", "manage_project"),
    "foundry_list_projects": ("filtered", None),
    "foundry_search": ("filtered", None),
    "foundry_get_my_assignments": ("filtered", None),
    "foundry_checkin": ("filtered", None),
    "foundry_get_project_groups": ("filtered", None),
    "foundry_get_project_group": ("filtered", None),
    "foundry_get_group_dashboard": ("filtered", None),
    "foundry_get_notifications": ("company", None),
    "foundry_mark_notification_read": ("company", None),
    "foundry_list_sessions": ("company", None),
    "foundry_create_session": ("company", None),
    "foundry_admin_create_project": ("company", None),
    "foundry_admin_create_project_group": ("company", None),
    "foundry_admin_update_project_group": ("group", None),
}
READ_PERMISSIONS: dict[str, str] = {
    "foundry_get_project": "project:read",
    "foundry_get_project_team": "project:read",
    "foundry_get_idea_team_context": "idea:read",
    "foundry_recommend_team_agent": "idea:read",
    "foundry_list_projects": "project:read",
    "foundry_get_project_groups": "project:read",
    "foundry_get_project_group": "project:read",
    "foundry_get_group_dashboard": "project:read",
    "foundry_get_activity": "project:read",
    "foundry_get_idea": "idea:read",
    "foundry_get_ideas": "idea:read",
    "foundry_get_available_ideas": "idea:read",
    "foundry_get_elaboration": "idea:read",
    "foundry_get_task": "task:read",
    "foundry_list_tasks": "task:read",
    "foundry_get_available_tasks": "task:read",
    "foundry_get_unblocked_tasks": "task:read",
    "foundry_get_proposal": "proposal:read",
    "foundry_get_proposals": "proposal:read",
    "foundry_get_document": "document:read",
    "foundry_get_documents": "document:read",
}
ENTITY_FIELDS = {
    "ideaUuid": "idea",
    "taskUuid": "task",
    "proposalUuid": "proposal",
    "documentUuid": "document",
    "commentUuid": "comment",
}
COMMENT_TOOLS = ("foundry_get_comments", "foundry_add_comment", "foundry_request_review", "foundry_search_mentionables")
PROPOSAL_INPUT_TOOLS = ("foundry_pm_validate_proposal", "foundry_pm_submit_proposal")
ENTITY_TYPES = ("project", "idea", "task", "proposal", "document", "comment")


class McpToolError(Exception):
    """A tool failure whose message is returned verbatim as an error result."""


def policy_for(name: str) -> tuple[str, str | None]:
    if name in OVERRIDES:
        return OVERRIDES[name]
    perm = TOOL_PERMISSIONS.get(name)
    if perm is None:
        raise RuntimeError(f"MCP tool missing explicit project access classification: {name}")
    resource, action = perm.split(":")
    return ("resource", "viewer" if action == "read" else "manage_project" if resource == "project" else "editor")


def _not_found(tool: str, entity_type: str, entity_uuid: str) -> McpToolError:
    text = f"{entity_type[:1].upper()}{entity_type[1:]} not found"
    if tool in ("foundry_add_comment", "foundry_request_review"):
        text = f"{entity_type} not found"
    if tool == "foundry_admin_move_project_to_group":
        text = "Project or project group not found"
    if tool == "foundry_admin_delete_project_group":
        text = "Project group not found"
    if tool == "foundry_move_idea" and entity_type == "project":
        text = "Target project not found"
    if tool == "foundry_add_reference":
        text = f"Failed to add reference: Target {entity_type} with UUID {entity_uuid} not found"
    if tool in ("foundry_update_reference", "foundry_remove_reference"):
        action = "update" if tool == "foundry_update_reference" else "remove"
        text = f"Failed to {action} reference: Reference with UUID {entity_uuid} not found"
    return McpToolError(text)


def _strings(value: Any) -> list[str]:
    return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []


async def authorize(
    session: AsyncSession, tool: str, params: dict[str, Any], auth: AgentAuthContext
) -> list[dict[str, str]]:
    """Raise McpToolError / ApiError (access) when the call is not allowed; return the resolved resources."""
    scope_name, required = policy_for(tool)
    scope = AccessScope(session, group_auth(auth.company_uuid, auth))
    capability = READ_PERMISSIONS.get(tool) or TOOL_PERMISSIONS.get(tool)
    entity = params.get("targetType") or params.get("entityType")
    if tool in (
        "foundry_get_comments",
        "foundry_add_comment",
        "foundry_request_review",
        "foundry_search_mentionables",
    ) and (entity in ENTITY_TYPES):
        capability = f"{'document' if entity == 'comment' else entity}:read"
    if tool in ("foundry_update_task", "foundry_create_tasks"):
        capability = "task:write"
    if tool == "foundry_answer_elaboration":
        capability = "idea:read"
    if capability and capability not in auth.permissions:
        raise ProjectAccessDeniedError(f"Missing agent capability: {capability}")
    if tool == "foundry_search" and not any(p.endswith(":read") for p in auth.permissions):
        raise ProjectAccessDeniedError("Missing agent read capability")
    if tool == "foundry_admin_create_project" and isinstance(params.get("groupUuid"), str):
        await require_group_operation(scope, params["groupUuid"], "create_project")
    if scope_name == "group":
        if not isinstance(params.get("groupUuid"), str):
            raise _not_found(tool, "project group", "")
        operation: GroupOperation = (
            "manage_members"
            if params.get("memberAction")
            else "change_visibility"
            if params.get("visibility") is not None
            else "manage_group"
        )
        await require_group_operation(scope, params["groupUuid"], operation)
        return []
    if scope_name != "resource":
        return []
    inputs: list[dict[str, Any]] = []
    allow_empty = False
    declared = params["projectUuid"] if isinstance(params.get("projectUuid"), str) else None

    def add(kind: str, uuid: str, match: bool = False, level: str | None = None, **sub: str) -> None:
        inputs.append({"type": kind, "uuid": uuid, "match": match, "level": level, **sub})

    if tool == "foundry_search_mentionables":
        allow_empty = True
        if entity in ENTITY_TYPES and isinstance(params.get("entityUuid"), str):
            add(str(entity), params["entityUuid"])
    if tool == "foundry_admin_delete_project_group" and isinstance(params.get("groupUuid"), str):
        await require_group_operation(scope, params["groupUuid"], "delete_group")
        children = await session.execute(
            select(Project.uuid).where(
                Project.companyUuid == auth.company_uuid, Project.groupUuid == params["groupUuid"]
            )
        )
        for (child,) in children.all():
            add("project", child)
        allow_empty = True
    if declared:
        add("project", declared)
    for field, kind in ENTITY_FIELDS.items():
        if isinstance(params.get(field), str):
            add(kind, params[field], True)
    if params.get("targetType") in ENTITY_TYPES and isinstance(params.get("targetUuid"), str):
        add(params["targetType"], params["targetUuid"], True)
    if isinstance(params.get("targetProjectUuid"), str):
        add("project", params["targetProjectUuid"])
    if isinstance(params.get("parentUuid"), str):
        add("idea", params["parentUuid"], True)
    reference_uuid = params.get("referenceUuid") if isinstance(params.get("referenceUuid"), str) else None
    if reference_uuid is None and tool in ("foundry_update_reference", "foundry_remove_reference"):
        reference_uuid = params["uuid"] if isinstance(params.get("uuid"), str) else None
    if reference_uuid:
        ref = (
            await session.execute(
                select(ReferenceArtifact.targetType, ReferenceArtifact.targetUuid).where(
                    ReferenceArtifact.companyUuid == auth.company_uuid, ReferenceArtifact.uuid == reference_uuid
                )
            )
        ).first()
        if ref is None or ref.targetType not in ENTITY_TYPES:
            raise _not_found(tool, "reference", reference_uuid)
        add(ref.targetType, ref.targetUuid, True, sub_type="reference", sub_uuid=reference_uuid)
    if isinstance(params.get("sessionUuid"), str):
        found = (
            await session.execute(
                select(AgentSession.agentUuid).where(
                    AgentSession.companyUuid == auth.company_uuid, AgentSession.uuid == params["sessionUuid"]
                )
            )
        ).first()
        if found is None:
            raise _not_found(tool, "session", params["sessionUuid"])
        if found.agentUuid != auth.actor_uuid:
            raise ProjectAccessDeniedError("No permission to access this Session")
        if not isinstance(params.get("taskUuid"), str):
            open_tasks = await session.execute(
                select(SessionTaskCheckin.taskUuid).where(
                    SessionTaskCheckin.sessionUuid == params["sessionUuid"], SessionTaskCheckin.checkoutAt.is_(None)
                )
            )
            for (task_uuid,) in open_tasks.all():
                add("task", task_uuid)
    if tool == "foundry_pm_create_proposal" and params.get("inputType") in ("idea", "document"):
        for uuid in _strings(params.get("inputUuids")):
            add(params["inputType"], uuid)
    if tool in ("foundry_pm_validate_proposal", "foundry_pm_submit_proposal") and isinstance(
        params.get("proposalUuid"), str
    ):
        proposal = (
            await session.execute(
                select(Proposal.inputType, Proposal.inputUuids).where(
                    Proposal.companyUuid == auth.company_uuid, Proposal.uuid == params["proposalUuid"]
                )
            )
        ).first()
        if proposal is None:
            raise _not_found(tool, "proposal", params["proposalUuid"])
        if proposal.inputType in ("idea", "document"):
            for uuid in _strings(proposal.inputUuids):
                add(proposal.inputType, uuid, False, "viewer")
    for field in ("addDependsOn", "removeDependsOn", "dependsOnTaskUuids"):
        for uuid in _strings(params.get(field)):
            add("task", uuid)
    if tool == "foundry_create_tasks" and isinstance(params.get("tasks"), list):
        for task in params["tasks"]:
            if isinstance(task, dict) and "dependsOnTaskUuids" in task:
                for uuid in _strings(task["dependsOnTaskUuids"]):
                    add("task", uuid)
    if not inputs and not allow_empty and not isinstance(params.get("sessionUuid"), str):
        raise _not_found(tool, "project", declared or "")
    authorized: list[dict[str, str]] = []
    resolved: dict[str, str] = {}
    for item in inputs:
        key = f"{item['type']}:{item['uuid']}"
        project_uuid = resolved.get(key)
        if project_uuid is None:
            project_uuid = await resolve_entity_project_uuid(session, auth.company_uuid, item["type"], item["uuid"])
            if not project_uuid:
                raise _not_found(tool, item["type"], reference_uuid or item["uuid"])
            resolved[key] = project_uuid
        access = await get_project_access(scope, project_uuid)
        if access.project is None or access.level == "none":
            raise _not_found(tool, item["type"], reference_uuid or item["uuid"])
        if item["match"] and declared and project_uuid != declared:
            raise _not_found(tool, item["type"], reference_uuid or item["uuid"])
        needed = item["level"] or required
        if needed == "manage_project":
            await require_project_operation(scope, project_uuid, "manage_project")
        elif needed and not level_at_least(access.level, needed):
            raise ProjectAccessDeniedError()
        authorized.append({"entityType": item["type"], "entityUuid": item["uuid"], "projectUuid": project_uuid})
    return authorized


ACCESS_ERRORS = (McpToolError, ApiError)
