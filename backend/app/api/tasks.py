"""Tasks API, parts 1-2 (reads, create / update / delete). Port of src/app/api/projects/[uuid]/tasks/route.ts,
projects/[uuid]/tasks/dependencies/route.ts and tasks/[uuid]/route.ts.

Legacy-pinned order: 401 -> permission (403) -> project/entity access (404/403) -> body (400) -> validation (422).
Wrong-typed body fields are a 422 here where legacy threw a 500 (B-29).
"""

import json
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select

from app.auth.context import AgentAuthContext, AuthContext, UserAuthContext
from app.auth.dependencies import SessionDep, check_agent_permission, require_auth
from app.auth.permissions import compute_effective_permissions
from app.core.request import from_dashboard, js_trim, parse_json_body, parse_pagination
from app.core.response import errors, paginated, success
from app.models.schema import Agent
from app.services import tasks
from app.services.activity import ActivityParams, _js_truthy, create_activity
from app.services.actor_identity import is_assignment_owned_by_actor
from app.services.project_access import (
    AccessScope,
    ProjectNotFoundError,
    require_entity_access,
    require_project_access,
)
from app.services.project_group_mutation import group_auth

router = APIRouter()
AuthDep = Annotated[AuthContext, Depends(require_auth)]


@router.get("/projects/{uuid}/tasks")
async def list_tasks(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    check_agent_permission(auth, "task:read")
    if not isinstance(auth, UserAuthContext | AgentAuthContext):
        return errors.forbidden("Authenticated company actor is required")
    page, page_size = parse_pagination(request)
    q = request.query_params
    proposal_uuids = [p for p in (q.get("proposalUuids") or "").split(",") if p] if q.get("proposalUuids") else None
    await require_project_access(AccessScope(session, group_auth(auth.company_uuid, auth)), uuid, "viewer")
    data, total = await tasks.list_tasks(
        session,
        auth.company_uuid,
        uuid,
        skip=(page - 1) * page_size,
        take=page_size,
        status=q.get("status") or None,
        priority=q.get("priority") or None,
        proposal_uuids=proposal_uuids,
        idea_uuid=q.get("ideaUuid") or None,
    )
    return paginated(data, page, page_size, total)


@router.get("/projects/{uuid}/tasks/dependencies")
async def project_task_dependencies(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    check_agent_permission(auth, "task:read")
    if not isinstance(auth, UserAuthContext | AgentAuthContext):
        return errors.forbidden("Authenticated company actor is required")
    await require_project_access(AccessScope(session, group_auth(auth.company_uuid, auth)), uuid, "viewer")
    return success(await tasks.get_project_task_dependencies(session, auth.company_uuid, uuid))


@router.get("/tasks/{uuid}")
async def get_task(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    check_agent_permission(auth, "task:read")
    if not isinstance(auth, UserAuthContext | AgentAuthContext):
        return errors.forbidden("Authenticated company actor is required")
    await require_entity_access(AccessScope(session, group_auth(auth.company_uuid, auth)), "task", uuid, "viewer")
    task = await tasks.get_task(session, auth.company_uuid, uuid)
    return success(task) if task else errors.not_found("Task")


_PRIORITIES = ("low", "medium", "high")
_POINTS_MESSAGE = "Story points must be between 0 and 1000 agent hours"
_PRIORITY_MESSAGE = "Priority must be low, medium, or high"


async def _body(request: Request) -> dict[str, Any]:
    body = await parse_json_body(request)
    return body if isinstance(body, dict) else {}


def _bad_points(value: Any) -> bool:
    """`storyPoints < 0 || > 1000`; a non-number would be a legacy 500, so it is rejected the same way (B-29)."""
    return isinstance(value, bool) or not isinstance(value, int | float) or value < 0 or value > 1000


@router.post("/projects/{uuid}/tasks")
async def create_task(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    if isinstance(auth, AgentAuthContext):
        if "task:write" not in auth.permissions:
            return errors.forbidden("Missing permission: task:write")
    elif not isinstance(auth, UserAuthContext):
        return errors.forbidden("Only users or permitted agents can create tasks")
    await require_project_access(AccessScope(session, group_auth(auth.company_uuid, auth)), uuid, "editor")
    body = await _body(request)
    title, description = body.get("title"), body.get("description")
    if not _js_truthy(title) or (isinstance(title, str) and js_trim(title) == ""):
        return errors.validation_error({"title": "Title is required"})
    if not isinstance(title, str):
        return errors.validation_error({"title": "Title must be a string"})
    priority = body.get("priority") or "medium"
    if priority not in _PRIORITIES:
        return errors.validation_error({"priority": _PRIORITY_MESSAGE})
    points = body.get("storyPoints")
    if "storyPoints" in body and points is not None and _bad_points(points):
        return errors.validation_error({"storyPoints": _POINTS_MESSAGE})
    idea_uuid = body.get("ideaUuid")
    if idea_uuid is not None and not isinstance(idea_uuid, str):
        return errors.bad_request("ideaUuid must be a string or null")
    if description is not None and not isinstance(description, str):
        return errors.validation_error({"description": "Description must be a string"})
    criteria = body.get("acceptanceCriteria")
    if criteria is not None and not isinstance(criteria, str):
        return errors.validation_error({"acceptanceCriteria": "acceptanceCriteria must be a string or null"})
    created = await tasks.create_task(
        session,
        company_uuid=auth.company_uuid,
        project_uuid=uuid,
        title=js_trim(title),
        description=(js_trim(description) or None) if description is not None else None,
        priority=priority,
        story_points=points or None,
        idea_uuid=idea_uuid or None,
        created_by_uuid=auth.actor_uuid,
        acceptance_criteria=criteria or None,
    )
    if isinstance(auth, UserAuthContext) and from_dashboard(request):  # createTaskAction also recorded this
        await create_activity(
            session,
            ActivityParams(
                company_uuid=auth.company_uuid,
                project_uuid=uuid,
                target_type="task",
                target_uuid=created["uuid"],
                actor_type="user",
                actor_uuid=auth.actor_uuid,
                action="task_created",
                value={"ideaUuid": idea_uuid} if idea_uuid else None,
            ),
        )
    return success(created)


def _validate_update(body: dict[str, Any]) -> tuple[dict[str, Any], JSONResponse | None]:
    changes: dict[str, Any] = {}
    if "title" in body:
        title = body["title"]
        if not isinstance(title, str):
            return changes, errors.validation_error({"title": "Title must be a string"})
        if js_trim(title) == "":
            return changes, errors.validation_error({"title": "Title cannot be empty"})
        changes["title"] = js_trim(title)
    if "description" in body:
        if not isinstance(body["description"], str):
            return changes, errors.validation_error({"description": "Description must be a string"})
        changes["description"] = js_trim(body["description"]) or None
    if "priority" in body:
        if body["priority"] not in _PRIORITIES:
            return changes, errors.validation_error({"priority": _PRIORITY_MESSAGE})
        changes["priority"] = body["priority"]
    if "storyPoints" in body:
        points = body["storyPoints"]
        if points is not None and _bad_points(points):
            return changes, errors.validation_error({"storyPoints": _POINTS_MESSAGE})
        changes["storyPoints"] = points
    if "ideaUuid" in body:
        idea_uuid = body["ideaUuid"]
        if idea_uuid is not None and not isinstance(idea_uuid, str):
            return changes, errors.bad_request("ideaUuid must be a string or null")
        changes["ideaUuid"] = idea_uuid or None
    if "acceptanceCriteria" in body:
        criteria = body["acceptanceCriteria"]
        if criteria is not None and not isinstance(criteria, str):
            return changes, errors.validation_error({"acceptanceCriteria": "acceptanceCriteria must be a string"})
        changes["acceptanceCriteria"] = criteria or None
    return changes, None


@router.patch("/tasks/{uuid}")
async def update_task(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    check_agent_permission(auth, "task:write")
    if not isinstance(auth, UserAuthContext | AgentAuthContext):
        return errors.forbidden("Authenticated company actor is required")
    await require_entity_access(AccessScope(session, group_auth(auth.company_uuid, auth)), "task", uuid, "editor")
    task = await tasks.get_task_row(session, auth.company_uuid, uuid)
    if task is None:
        return errors.not_found("Task")
    body = await _body(request)
    changes, invalid = _validate_update(body)
    if invalid is not None:
        return invalid
    status = body.get("status")
    if "status" in body:
        if not isinstance(status, str):
            return errors.validation_error({"status": "Status must be a string"})
        if not tasks.is_valid_task_status_transition(task.status, status):
            return errors.invalid_status_transition(task.status, status)
        if not isinstance(auth, UserAuthContext) and not await is_assignment_owned_by_actor(
            session, auth, task.assigneeType, task.assigneeUuid
        ):
            return errors.permission_denied("Only assignee can update status")
        if status == "in_progress":
            resolution = await tasks.check_dependencies_resolved(session, task.uuid)
            if not resolution["resolved"]:
                if not (_js_truthy(body.get("force")) and isinstance(auth, UserAuthContext)):
                    return JSONResponse(
                        {
                            "success": False,
                            "error": "Dependencies not resolved",
                            "blocked": True,
                            "blockers": resolution["blockers"],
                        },
                        status_code=409,
                    )
                value = {"from": task.status, "to": status, "blockers": resolution["blockers"]}
                await create_activity(
                    session,
                    ActivityParams(
                        company_uuid=auth.company_uuid,
                        project_uuid=task.projectUuid,
                        target_type="task",
                        target_uuid=task.uuid,
                        actor_type=auth.type,
                        actor_uuid=auth.actor_uuid,
                        action="force_status_change",
                        value=json.dumps(value, separators=(",", ":"), ensure_ascii=False),
                    ),
                )
        changes["status"] = status
    updated = await tasks.update_task(session, task, changes, (auth.type, auth.actor_uuid))
    if "acceptanceCriteriaItems" in body:  # structured criteria replace the whole list (marks are discarded)
        await tasks.replace_acceptance_criteria(session, auth.company_uuid, uuid, body["acceptanceCriteriaItems"])
    return success(updated)


@router.delete("/tasks/{uuid}")
async def delete_task(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    if not isinstance(auth, UserAuthContext):
        return errors.forbidden("Only users can delete tasks")
    await require_entity_access(AccessScope(session, group_auth(auth.company_uuid, auth)), "task", uuid, "editor")
    task = await tasks.get_task_row(session, auth.company_uuid, uuid)
    if task is None:
        return errors.not_found("Task")
    await tasks.delete_task(session, task)
    return success({"deleted": True})


@router.post("/tasks/{uuid}/dependencies")
async def add_dependency(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    check_agent_permission(auth, "task:write")
    if not isinstance(auth, UserAuthContext | AgentAuthContext):
        return errors.forbidden("Authenticated company actor is required")
    scope = AccessScope(session, group_auth(auth.company_uuid, auth))
    await require_entity_access(scope, "task", uuid, "editor")
    if await tasks.get_task_row(session, auth.company_uuid, uuid) is None:
        return errors.not_found("Task")
    target = (await _body(request)).get("dependsOnUuid")
    if not _js_truthy(target):
        return errors.validation_error({"dependsOnUuid": "dependsOnUuid is required"})
    if not isinstance(target, str):
        return errors.validation_error({"dependsOnUuid": "dependsOnUuid must be a string"})
    try:  # a hidden target gets the same 400 as a missing one (no existence leak)
        await require_entity_access(scope, "task", target, "editor")
    except ProjectNotFoundError:
        return errors.bad_request("Dependency task not found")
    return success(await tasks.add_task_dependency(session, auth.company_uuid, uuid, target))


@router.get("/tasks/{uuid}/dependencies")
async def get_dependencies(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    check_agent_permission(auth, "task:read")
    if not isinstance(auth, UserAuthContext | AgentAuthContext):
        return errors.forbidden("Authenticated company actor is required")
    await require_entity_access(AccessScope(session, group_auth(auth.company_uuid, auth)), "task", uuid, "viewer")
    task = await tasks.get_task_row(session, auth.company_uuid, uuid)
    return success(await tasks.get_task_dependencies(session, task)) if task else errors.not_found("Task")


@router.delete("/tasks/{uuid}/dependencies/{depends_on_uuid}")
async def remove_dependency(uuid: str, depends_on_uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    check_agent_permission(auth, "task:write")
    if not isinstance(auth, UserAuthContext | AgentAuthContext):
        return errors.forbidden("Authenticated company actor is required")
    scope = AccessScope(session, group_auth(auth.company_uuid, auth))
    await require_entity_access(scope, "task", uuid, "editor")
    await require_entity_access(scope, "task", depends_on_uuid, "editor")
    task = await tasks.get_task_row(session, auth.company_uuid, uuid)
    if task is None:
        return errors.not_found("Task")
    await tasks.remove_task_dependency(session, task, depends_on_uuid)
    return success({"deleted": True})


@router.post("/tasks/{uuid}/claim")
async def claim_task(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    if not isinstance(auth, UserAuthContext | AgentAuthContext):
        return errors.forbidden("Invalid authentication context")
    await require_entity_access(AccessScope(session, group_auth(auth.company_uuid, auth)), "task", uuid, "editor")
    task = await tasks.get_task_row(session, auth.company_uuid, uuid)
    if task is None:
        return errors.not_found("Task")
    assigned_by: tuple[str, str] | None = None
    instance_uuid: str | None = None
    if isinstance(auth, AgentAuthContext):
        if "task:write" not in auth.permissions:
            return errors.forbidden("Missing permission: task:write")
        assignee = ("agent", auth.actor_uuid)
    else:
        body = await _body(request)
        agent_uuid, instance = body.get("agentUuid"), body.get("instanceUuid")
        if _js_truthy(agent_uuid) and not isinstance(agent_uuid, str):
            return errors.validation_error({"agentUuid": "agentUuid must be a string"})
        if instance is not None and not isinstance(instance, str):
            return errors.validation_error({"instanceUuid": "instanceUuid must be a string or null"})
        assigned_by = ("user", auth.actor_uuid)
        if agent_uuid:
            agent = (
                await session.execute(
                    select(Agent.uuid, Agent.roles, Agent.permissions).where(
                        Agent.uuid == agent_uuid, Agent.companyUuid == auth.company_uuid
                    )
                )
            ).first()
            if agent is None:
                return errors.not_found("Agent")
            if "task:write" not in compute_effective_permissions(agent.roles, agent.permissions):
                return errors.forbidden("Selected agent does not have task:write permission")
            assignee = ("agent", agent.uuid)
            instance_uuid = instance or None
        else:
            assignee = ("user", auth.actor_uuid)
    try:
        return success(
            await tasks.claim_task(
                session,
                task_uuid=task.uuid,
                company_uuid=auth.company_uuid,
                assignee_type=assignee[0],
                assignee_uuid=assignee[1],
                assigned_by_type=assigned_by[0] if assigned_by else None,
                assigned_by_uuid=assigned_by[1] if assigned_by else None,
                instance_uuid=instance_uuid,
            )
        )
    except tasks.TaskAlreadyClaimedError:
        return errors.already_claimed()


@router.post("/tasks/{uuid}/release")
async def release_task(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    check_agent_permission(auth, "task:write")
    if not isinstance(auth, UserAuthContext | AgentAuthContext):
        return errors.forbidden("Authenticated company actor is required")
    await require_entity_access(AccessScope(session, group_auth(auth.company_uuid, auth)), "task", uuid, "editor")
    task = await tasks.get_task_row(session, auth.company_uuid, uuid)
    if task is None:
        return errors.not_found("Task")
    if not isinstance(auth, UserAuthContext) and not await is_assignment_owned_by_actor(
        session, auth, task.assigneeType, task.assigneeUuid
    ):
        return errors.permission_denied("Only assignee can release this task")
    project_uuid = task.projectUuid
    try:
        released = await tasks.release_task(session, task.uuid)
    except tasks.TaskNotClaimedError:
        return errors.bad_request("Can only release tasks with assigned status")
    if isinstance(auth, UserAuthContext) and from_dashboard(request):  # releaseTaskAction also recorded this
        await create_activity(
            session,
            ActivityParams(
                company_uuid=auth.company_uuid,
                project_uuid=project_uuid,
                target_type="task",
                target_uuid=uuid,
                actor_type="user",
                actor_uuid=auth.actor_uuid,
                action="released",
            ),
        )
    return success(released)
