"""Assignment, activity-list and picker routes that existed only as server actions (tasks/actions.ts,
ideas/[ideaUuid]/actions.ts, both activity-actions.ts). Phase 7c; no legacy REST route.

assign-agent / assign-user / reassign-instance are human-only editor operations on a task or idea. assign-agent resolves
the project's fixed agent directory (a project_fixed target overrides the picked instance) and records the `assigned`
activity that wakes the daemon; reassign-instance pins an instance WITHOUT that activity (the pin-then-wake flow wakes
separately); an idea assign-user records no activity unless the caller assigns themself (legacy claimIdeaAction).
Unlike /claim these may replace an existing assignee.
"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select

from app.auth.context import AgentAuthContext, AuthContext, UserAuthContext
from app.auth.dependencies import SessionDep, check_agent_permission, require_auth
from app.auth.permissions import compute_effective_permissions
from app.core.request import parse_json_body
from app.core.response import errors, success
from app.models.schema import Agent, User
from app.services import daemon_connection, ideas, tasks
from app.services.activity import ActivityParams, create_activity
from app.services.project_access import AccessScope, require_entity_access, require_project_access
from app.services.project_activity import activities_with_names
from app.services.project_agent_cwd import resolve_project_agent_cwd_target
from app.services.project_group_mutation import group_auth

router = APIRouter()
AuthDep = Annotated[AuthContext, Depends(require_auth)]
ACTIVITY_PAGE = 50


async def _body(request: Request) -> dict[str, Any] | JSONResponse:
    raw = await parse_json_body(request)
    return raw if isinstance(raw, dict) else errors.validation_error({"body": "Body must be an object"})


def _str(body: dict[str, Any], key: str, *, required: bool = True) -> str | JSONResponse | None:
    value = body.get(key)
    if value is None and not required:
        return None
    if not isinstance(value, str) or not value:
        return errors.validation_error({key: f"{key} is required" if required else f"{key} must be a string or null"})
    return value


def _scope(session: SessionDep, actor: UserAuthContext | AgentAuthContext) -> AccessScope:
    return AccessScope(session, group_auth(actor.company_uuid, actor))


# ---- activity lists -----------------------------------------------------------------------------------------------


async def _entity_activities(kind: str, uuid: str, session: SessionDep, auth: AuthContext) -> JSONResponse:
    check_agent_permission(auth, f"{kind}:read")
    if not isinstance(auth, UserAuthContext | AgentAuthContext):
        return errors.forbidden("Authenticated company actor is required")
    await require_entity_access(_scope(session, auth), kind, uuid, "viewer")
    row = (
        await tasks.get_task_row(session, auth.company_uuid, uuid)
        if kind == "task"
        else await ideas.get_idea_row(session, auth.company_uuid, uuid)
    )
    if row is None:
        return errors.not_found(kind.capitalize())
    data, total = await activities_with_names(session, auth.company_uuid, row.projectUuid, ACTIVITY_PAGE, (kind, uuid))
    return success({"activities": data, "total": total})


@router.get("/tasks/{uuid}/activities")
async def task_activities(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    return await _entity_activities("task", uuid, session, auth)


@router.get("/ideas/{uuid}/activities")
async def idea_activities(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    return await _entity_activities("idea", uuid, session, auth)


# ---- pickers ------------------------------------------------------------------------------------------------------


@router.get("/assignable-agents")
async def assignable_agents(session: SessionDep, auth: AuthDep, permission: str = "task:write") -> JSONResponse:
    """The caller's own agents holding `permission`, plus active company users (assign modal)."""
    if not isinstance(auth, UserAuthContext):
        return errors.forbidden("Only users can list assignable agents")
    if permission not in ("task:write", "idea:write"):
        return errors.validation_error({"permission": "permission must be task:write or idea:write"})
    agents = (
        await session.execute(
            select(Agent.uuid, Agent.name, Agent.roles, Agent.permissions, Agent.ownerUuid)
            .where(Agent.companyUuid == auth.company_uuid, Agent.ownerUuid == auth.actor_uuid)
            .order_by(Agent.name)
        )
    ).all()
    users = (
        await session.execute(
            select(User.uuid, User.name, User.email, User.avatarSeed)
            .where(User.companyUuid == auth.company_uuid, User.status == "active", User.deletedAt.is_(None))
            .order_by(User.name)
        )
    ).all()
    return success(
        {
            "agents": [
                {"uuid": a.uuid, "name": a.name, "roles": a.roles, "ownerUuid": a.ownerUuid}
                for a in agents
                if permission in compute_effective_permissions(a.roles, a.permissions)
            ],
            "users": [{"uuid": u.uuid, "name": u.name, "email": u.email, "avatarSeed": u.avatarSeed} for u in users],
            "currentUserUuid": auth.actor_uuid,
        }
    )


@router.get("/agents/{uuid}/instances")
async def agent_instances(
    uuid: str, session: SessionDep, auth: AuthDep, projectUuid: str | None = None
) -> JSONResponse:
    """One agent's daemon instances (online and offline) plus the project's resolved directory target."""
    if not isinstance(auth, UserAuthContext):
        return errors.forbidden("Only users can list agent instances")
    if projectUuid:
        await require_project_access(_scope(session, auth), projectUuid, "viewer")
    connections = await daemon_connection.list_connections_for_agent(session, auth.company_uuid, uuid)
    target = (
        await resolve_project_agent_cwd_target(session, auth.company_uuid, auth.actor_uuid, projectUuid, uuid)
        if projectUuid
        else None
    )
    instances = [
        {
            "connectionUuid": c["uuid"],
            "agentInstanceUuid": c.get("agentInstanceUuid"),
            "host": c["host"],
            "cwd": c["cwd"],
            "effectiveStatus": c["effectiveStatus"],
        }
        for c in connections
    ]
    return success({"instances": instances, "resolvedTarget": target})


# ---- assignment ---------------------------------------------------------------------------------------------------


async def _assignable(
    kind: str, uuid: str, session: SessionDep, auth: AuthContext
) -> tuple[UserAuthContext, Any] | JSONResponse:
    if not isinstance(auth, UserAuthContext):
        return errors.forbidden("Only users can assign")
    await require_entity_access(_scope(session, auth), kind, uuid, "editor")
    row = (
        await tasks.get_task_row(session, auth.company_uuid, uuid)
        if kind == "task"
        else await ideas.get_idea_row(session, auth.company_uuid, uuid)
    )
    if row is None:
        return errors.not_found(kind.capitalize())
    if kind == "task" and row.status not in ("open", "assigned"):
        return errors.bad_request("Task is not available for claiming")
    return auth, row


async def _assign(
    kind: str,
    session: SessionDep,
    actor: UserAuthContext,
    row: Any,
    *,
    assignee: tuple[str, str],
    instance_uuid: str | None,
    cwd: tuple[str | None, str | None, str | None] = (None, None, None),
) -> dict[str, Any]:
    common: dict[str, Any] = {
        "company_uuid": actor.company_uuid,
        "assignee_type": assignee[0],
        "assignee_uuid": assignee[1],
        "assigned_by_type": "user",
        "assigned_by_uuid": actor.actor_uuid,
        "instance_uuid": instance_uuid,
        "cwd_source": cwd[0],
        "cwd_host": cwd[1],
        "runtime_cwd": cwd[2],
    }
    if kind == "task":
        return await tasks.claim_task(session, task_uuid=row.uuid, **common)
    return await ideas.assign_idea(session, idea_uuid=row.uuid, **common)


async def _assign_agent(kind: str, uuid: str, request: Request, session: SessionDep, auth: AuthContext) -> JSONResponse:
    found = await _assignable(kind, uuid, session, auth)
    if isinstance(found, JSONResponse):
        return found
    actor, row = found
    body = await _body(request)
    if isinstance(body, JSONResponse):
        return body
    agent_uuid, instance = _str(body, "agentUuid"), _str(body, "instanceUuid", required=False)
    for checked in (agent_uuid, instance):
        if isinstance(checked, JSONResponse):
            return checked
    assert isinstance(agent_uuid, str) and (instance is None or isinstance(instance, str))
    project_uuid = row.projectUuid
    target = await resolve_project_agent_cwd_target(
        session, actor.company_uuid, actor.actor_uuid, project_uuid, agent_uuid
    )
    fixed = target["source"] == "project_fixed"
    resolved_instance = target["agentInstanceUuid"] if fixed else instance
    try:
        result = await _assign(
            kind,
            session,
            actor,
            row,
            assignee=("agent", agent_uuid),
            instance_uuid=resolved_instance,
            cwd=(target["source"], target["host"], target["cwd"]) if fixed else (None, None, None),
        )
    except tasks.TaskAlreadyClaimedError:
        return errors.already_claimed()
    value: dict[str, Any] = {"assigneeType": "agent", "assigneeUuid": agent_uuid}
    if resolved_instance:
        value["instanceUuid"] = resolved_instance
    if fixed:
        value |= {
            "resolvedCwdSource": target["source"],
            "resolvedCwdHost": target["host"],
            "resolvedRuntimeCwd": target["cwd"],
        }
    await create_activity(
        session,
        ActivityParams(
            company_uuid=actor.company_uuid,
            project_uuid=project_uuid,
            target_type=kind,
            target_uuid=uuid,
            actor_type="user",
            actor_uuid=actor.actor_uuid,
            action="assigned",
            value=value,
        ),
    )
    return success(result)


async def _assign_user(kind: str, uuid: str, request: Request, session: SessionDep, auth: AuthContext) -> JSONResponse:
    found = await _assignable(kind, uuid, session, auth)
    if isinstance(found, JSONResponse):
        return found
    actor, row = found
    body = await _body(request)
    if isinstance(body, JSONResponse):
        return body
    user_uuid = _str(body, "userUuid")
    if isinstance(user_uuid, JSONResponse):
        return user_uuid
    assert isinstance(user_uuid, str)
    project_uuid = row.projectUuid
    try:
        result = await _assign(kind, session, actor, row, assignee=("user", user_uuid), instance_uuid=None)
    except tasks.TaskAlreadyClaimedError:
        return errors.already_claimed()
    if kind == "task" or user_uuid == actor.actor_uuid:  # legacy: any task assignment, but an idea only on self-claim
        await create_activity(
            session,
            ActivityParams(
                company_uuid=actor.company_uuid,
                project_uuid=project_uuid,
                target_type=kind,
                target_uuid=uuid,
                actor_type="user",
                actor_uuid=actor.actor_uuid,
                action="assigned",
                value={"assigneeType": "user", "assigneeUuid": user_uuid},
            ),
        )
    return success(result)


async def _reassign_instance(
    kind: str, uuid: str, request: Request, session: SessionDep, auth: AuthContext
) -> JSONResponse:
    found = await _assignable(kind, uuid, session, auth)
    if isinstance(found, JSONResponse):
        return found
    actor, row = found
    body = await _body(request)
    if isinstance(body, JSONResponse):
        return body
    agent_uuid, instance = _str(body, "agentUuid"), _str(body, "instanceUuid")
    for checked in (agent_uuid, instance):
        if isinstance(checked, JSONResponse):
            return checked
    assert isinstance(agent_uuid, str) and isinstance(instance, str)
    try:  # a foreign / missing instance is rejected before any assignee write
        return success(await _assign(kind, session, actor, row, assignee=("agent", agent_uuid), instance_uuid=instance))
    except tasks.TaskAlreadyClaimedError:
        return errors.already_claimed()


@router.post("/tasks/{uuid}/assign-agent")
async def task_assign_agent(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    return await _assign_agent("task", uuid, request, session, auth)


@router.post("/tasks/{uuid}/assign-user")
async def task_assign_user(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    return await _assign_user("task", uuid, request, session, auth)


@router.post("/tasks/{uuid}/reassign-instance")
async def task_reassign_instance(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    return await _reassign_instance("task", uuid, request, session, auth)


@router.post("/ideas/{uuid}/assign-agent")
async def idea_assign_agent(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    return await _assign_agent("idea", uuid, request, session, auth)


@router.post("/ideas/{uuid}/assign-user")
async def idea_assign_user(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    return await _assign_user("idea", uuid, request, session, auth)


@router.post("/ideas/{uuid}/reassign-instance")
async def idea_reassign_instance(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    return await _reassign_instance("idea", uuid, request, session, auth)
