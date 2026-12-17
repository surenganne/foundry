"""Project quick-access API. Port of src/app/api/project-visits/{route,pin/route,visit/route}.ts.

Callers: app/main.py. Users only (403 for agents). Mutations that return the aggregate return the fresh
{pinned, recent}; POST /visit returns {ok: true}. A missing/blank projectUuid is a 422; a non-object body or
non-string projectUuid is a 422 here where legacy crashed with a 500 (B-29).
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from app.auth.context import AuthContext, UserAuthContext
from app.auth.dependencies import SessionDep, require_auth
from app.core.request import js_trim, parse_json_body
from app.core.response import errors, success
from app.services import project_visits as svc

router = APIRouter()
AuthDep = Annotated[AuthContext, Depends(require_auth)]
_FORBIDDEN = "This operation requires user authentication"


async def _project_uuid(request: Request) -> str | JSONResponse:
    body = await parse_json_body(request)
    value = body.get("projectUuid") if isinstance(body, dict) else None
    if not isinstance(value, str) or js_trim(value) == "":
        return errors.validation_error({"projectUuid": "projectUuid is required"})
    return value


@router.get("/project-visits")
async def quick_access(session: SessionDep, auth: AuthDep) -> JSONResponse:
    if not isinstance(auth, UserAuthContext):
        return errors.forbidden(_FORBIDDEN)
    return success(await svc.get_sidebar_quick_access(session, auth.company_uuid, auth.actor_uuid))


@router.delete("/project-visits")
async def forget(request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    if not isinstance(auth, UserAuthContext):
        return errors.forbidden(_FORBIDDEN)
    project = await _project_uuid(request)
    if isinstance(project, JSONResponse):
        return project
    await svc.forget_visit(session, auth.company_uuid, auth.actor_uuid, project)
    return success(await svc.get_sidebar_quick_access(session, auth.company_uuid, auth.actor_uuid))


@router.put("/project-visits/pin")
async def pin(request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    if not isinstance(auth, UserAuthContext):
        return errors.forbidden(_FORBIDDEN)
    project = await _project_uuid(request)
    if isinstance(project, JSONResponse):
        return project
    await svc.pin_project(session, auth.company_uuid, auth.actor_uuid, project)
    return success(await svc.get_sidebar_quick_access(session, auth.company_uuid, auth.actor_uuid))


@router.delete("/project-visits/pin")
async def unpin(request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    if not isinstance(auth, UserAuthContext):
        return errors.forbidden(_FORBIDDEN)
    project = await _project_uuid(request)
    if isinstance(project, JSONResponse):
        return project
    await svc.unpin_project(session, auth.company_uuid, auth.actor_uuid, project)
    return success(await svc.get_sidebar_quick_access(session, auth.company_uuid, auth.actor_uuid))


@router.post("/project-visits/visit")
async def visit(request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    if not isinstance(auth, UserAuthContext):
        return errors.forbidden(_FORBIDDEN)
    project = await _project_uuid(request)
    if isinstance(project, JSONResponse):
        return project
    await svc.record_visit(session, auth.company_uuid, auth.actor_uuid, project)
    return success({"ok": True})
