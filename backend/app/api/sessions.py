"""Agent session routes. Port of src/app/api/agents/[uuid]/sessions, tasks/[uuid]/sessions and sessions/[uuid] routes.
Caller: app/main.py router registration. Users list an agent's fresh sessions and read/close/reopen one; users and
agents with task:read list the sessions checked in to a task (viewer access on the task).
"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select

from app.auth.context import AgentAuthContext, AuthContext, UserAuthContext
from app.auth.dependencies import SessionDep, require_auth
from app.core.request import parse_json_body
from app.core.response import errors, success
from app.models.schema import Agent, Task
from app.services import agent_sessions
from app.services.project_access import AccessScope, require_entity_access, require_project_access
from app.services.project_group_mutation import group_auth

router = APIRouter()
AuthDep = Annotated[AuthContext, Depends(require_auth)]


@router.get("/agents/{uuid}/sessions")
async def agent_sessions_list(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    if not isinstance(auth, UserAuthContext):
        return errors.forbidden("Only users can view agent sessions")
    found = await session.execute(select(Agent.uuid).where(Agent.uuid == uuid, Agent.companyUuid == auth.company_uuid))
    if found.first() is None:
        return errors.not_found("Agent")
    return success(await agent_sessions.list_agent_sessions_for_ui(session, auth.company_uuid, uuid))


@router.get("/tasks/{uuid}/sessions")
async def task_sessions(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    if isinstance(auth, AgentAuthContext):
        if "task:read" not in auth.permissions:
            return errors.forbidden("Missing permission: task:read")
    elif not isinstance(auth, UserAuthContext):
        return errors.forbidden("Only users or permitted agents can view task sessions")
    await require_entity_access(AccessScope(session, group_auth(auth.company_uuid, auth)), "task", uuid, "viewer")
    return success(await agent_sessions.get_sessions_for_task(session, auth.company_uuid, uuid))


@router.get("/projects/{uuid}/active-sessions")
async def project_active_sessions(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    """Workers shown on the project's PixelCanvas (UI read; users only, like the legacy server action)."""
    if not isinstance(auth, UserAuthContext):
        return errors.forbidden("Only users can view active sessions")
    await require_project_access(AccessScope(session, group_auth(auth.company_uuid, auth)), uuid, "viewer")
    return success(await agent_sessions.get_active_sessions_for_project(session, auth.company_uuid, uuid))


@router.get("/projects/{uuid}/worker-counts")
async def project_worker_counts(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    """`?taskUuids=a,b` -> `{taskUuid: workers}`; tasks outside this project are dropped (badge counts only)."""
    if not isinstance(auth, UserAuthContext):
        return errors.forbidden("Only users can view worker counts")
    await require_project_access(AccessScope(session, group_auth(auth.company_uuid, auth)), uuid, "viewer")
    wanted = [u for u in (request.query_params.get("taskUuids") or "").split(",") if u][:500]
    in_project = select(Task.uuid).where(
        Task.uuid.in_(wanted), Task.projectUuid == uuid, Task.companyUuid == auth.company_uuid
    )
    allowed = list((await session.execute(in_project)).scalars())
    return success(await agent_sessions.batch_worker_counts(session, auth.company_uuid, allowed))


@router.get("/sessions/{uuid}")
async def get_session(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    if not isinstance(auth, UserAuthContext):
        return errors.forbidden("Only users can view session details")
    found = await agent_sessions.get_session(session, auth.company_uuid, uuid)
    return errors.not_found("Session") if found is None else success(found)


@router.patch("/sessions/{uuid}")
async def update_session(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    if not isinstance(auth, UserAuthContext):
        return errors.forbidden("Only users can update sessions")
    raw = await parse_json_body(request)
    body: dict[str, Any] = raw if isinstance(raw, dict) else {}
    if body.get("status") == "closed":
        return success(await agent_sessions.close_session(session, auth.company_uuid, uuid))
    if body.get("status") == "active":
        return success(await agent_sessions.reopen_session(session, auth.company_uuid, uuid))
    return errors.bad_request("Only status 'closed' or 'active' is supported")
