"""GitHub pull-request links: task endpoints (task permissions + project access) and the unauthenticated webhook.

Webhook: the per-connection HMAC (`X-Hub-Signature-256`) is the only gate; the body is size-capped while streaming.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from app.auth.context import AgentAuthContext, AuthContext, UserAuthContext
from app.auth.dependencies import SessionDep, check_agent_permission, require_auth
from app.config import Settings
from app.core.errors import ApiError
from app.core.request import parse_json_body
from app.core.response import ErrorCode, success
from app.models.schema import Task
from app.services import integrations as svc
from app.services import pull_requests as prs
from app.services import tasks
from app.services.project_access import AccessScope, require_entity_access
from app.services.project_group_mutation import group_auth

router = APIRouter()
AuthDep = Annotated[AuthContext, Depends(require_auth)]


async def _task(
    session: SessionDep, auth: AuthContext, uuid: str, permission: str, level: str
) -> tuple[Task, tuple[str, str]]:
    check_agent_permission(auth, permission)
    if not isinstance(auth, UserAuthContext | AgentAuthContext):
        raise ApiError(ErrorCode.FORBIDDEN, "Authenticated company actor is required", 403)
    await require_entity_access(AccessScope(session, group_auth(auth.company_uuid, auth)), "task", uuid, level)  # type: ignore[arg-type]
    task = await tasks.get_task_row(session, auth.company_uuid, uuid)
    if task is None:
        raise ApiError(ErrorCode.NOT_FOUND, "Task not found", 404)
    return task, (auth.type, auth.actor_uuid)


@router.get("/tasks/{uuid}/pull-requests")
async def list_pull_requests(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    task, _ = await _task(session, auth, uuid, "task:read", "viewer")
    return success([prs.serialize(r) for r in await prs.list_for_task(session, task.companyUuid, task.uuid)])


@router.post("/tasks/{uuid}/pull-requests")
async def link_pull_request(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    task, actor = await _task(session, auth, uuid, "task:write", "editor")
    settings: Settings = request.app.state.settings
    svc.require_crypto(settings)
    body = await parse_json_body(request)
    row = await prs.link_by_url(session, settings, task, body.get("url") if isinstance(body, dict) else None, actor)
    return success(prs.serialize(row), status_code=201)


@router.post("/tasks/{uuid}/pull-requests/refresh")
async def refresh_pull_requests(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    task, actor = await _task(session, auth, uuid, "task:write", "editor")
    settings: Settings = request.app.state.settings
    svc.require_crypto(settings)
    rows, failed = await prs.refresh(session, settings, task, actor)
    return success({"items": [prs.serialize(r) for r in rows], "failed": failed})


@router.delete("/tasks/{uuid}/pull-requests/{pr_uuid}")
async def unlink_pull_request(uuid: str, pr_uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    task, _ = await _task(session, auth, uuid, "task:write", "editor")
    await prs.unlink(session, task.companyUuid, task.uuid, pr_uuid)
    return success({"deleted": True})


@router.post("/integrations/github/webhooks/{connection_uuid}")
async def github_webhook(connection_uuid: str, request: Request, session: SessionDep) -> JSONResponse:
    body = bytearray()
    declared = request.headers.get("content-length", "")
    too_big = JSONResponse(
        {"success": False, "error": {"code": "BAD_REQUEST", "message": "Payload too large"}}, status_code=413
    )
    if declared.isdigit() and int(declared) > prs.MAX_WEBHOOK_BYTES:
        return too_big
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > prs.MAX_WEBHOOK_BYTES:
            return too_big
    settings: Settings = request.app.state.settings
    result = await prs.handle_webhook(session, settings, connection_uuid, dict(request.headers), bytes(body))
    response = JSONResponse(result.body, status_code=result.status, headers=result.headers)
    response.headers["Cache-Control"] = "no-store"
    return response
