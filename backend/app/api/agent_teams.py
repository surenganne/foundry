"""Agent teams API. Port of src/app/api/agent-teams/{route,[uuid]/route,candidates/route,presets/route}.ts.

Callers: app/main.py. Users only (403 for agents). Quirk kept from legacy: an unparseable JSON body is a 422
VALIDATION_ERROR "Invalid JSON body" here (not the usual 400), and PATCH looks the team up (404) before reading
the body.
"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from app.auth.context import AuthContext, UserAuthContext
from app.auth.dependencies import SessionDep, require_auth
from app.core.errors import ApiError
from app.core.request import parse_json_body
from app.core.response import ErrorCode, errors, success
from app.services import agent_teams

router = APIRouter()
AuthDep = Annotated[AuthContext, Depends(require_auth)]


async def _body(request: Request) -> Any:
    try:
        return await parse_json_body(request)
    except ApiError as exc:
        raise ApiError(ErrorCode.VALIDATION_ERROR, "Invalid JSON body", 422) from exc


def _scope(auth: AuthContext) -> tuple[str, str] | None:
    return (auth.company_uuid, auth.actor_uuid) if isinstance(auth, UserAuthContext) else None


_FORBIDDEN = "Only users can manage agent teams"


@router.get("/agent-teams")
async def list_teams(session: SessionDep, auth: AuthDep) -> JSONResponse:
    if (scope := _scope(auth)) is None:
        return errors.forbidden(_FORBIDDEN)
    return success(await agent_teams.list_teams(session, scope))


@router.post("/agent-teams")
async def create_team(request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    if (scope := _scope(auth)) is None:
        return errors.forbidden(_FORBIDDEN)
    return success(await agent_teams.create_team(session, scope, await _body(request)))


@router.get("/agent-teams/candidates")
async def list_candidates(session: SessionDep, auth: AuthDep) -> JSONResponse:
    if (scope := _scope(auth)) is None:
        return errors.forbidden(_FORBIDDEN)
    return success(await agent_teams.list_candidates(session, scope))


@router.post("/agent-teams/presets")
async def create_from_preset(request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    if (scope := _scope(auth)) is None:
        return errors.forbidden(_FORBIDDEN)
    return success(await agent_teams.create_from_preset(session, scope, await _body(request)))


@router.get("/agent-teams/{uuid}")
async def get_team(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    if (scope := _scope(auth)) is None:
        return errors.forbidden(_FORBIDDEN)
    return success(await agent_teams.get_team(session, scope, uuid))


@router.patch("/agent-teams/{uuid}")
async def update_team(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    if (scope := _scope(auth)) is None:
        return errors.forbidden(_FORBIDDEN)
    await agent_teams.get_team(session, scope, uuid)  # 404 before the body is read
    return success(await agent_teams.update_team(session, scope, uuid, await _body(request)))


@router.delete("/agent-teams/{uuid}")
async def delete_team(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    if (scope := _scope(auth)) is None:
        return errors.forbidden(_FORBIDDEN)
    return success(await agent_teams.delete_team(session, scope, uuid))
