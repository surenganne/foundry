"""Project agent team routes. Port of src/app/api/projects/[uuid]/team/route.ts.
Caller: app/main.py router registration. Users only; viewer access to the project is checked first (404 otherwise).
POST /team/handoff previews or confirms handing the caller's open ideas to the team lead.
GET answers {team: null} when the caller has no team for the project; PUT saves, DELETE removes the caller's team.
"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from app.auth.context import AuthContext, UserAuthContext
from app.auth.dependencies import SessionDep, require_auth
from app.core.response import ErrorCode, error, errors, success
from app.services import project_agent_team as team
from app.services.project_access import AccessScope, require_project_access
from app.services.project_group_mutation import group_auth
from app.services.project_team_handoff import handoff_project_team

router = APIRouter()
AuthDep = Annotated[AuthContext, Depends(require_auth)]


async def _guard(uuid: str, session: SessionDep, auth: AuthContext) -> UserAuthContext | JSONResponse:
    if not isinstance(auth, UserAuthContext):
        return errors.forbidden("User session required")
    await require_project_access(AccessScope(session, group_auth(auth.company_uuid, auth)), uuid, "viewer")
    return auth


@router.get("/projects/{uuid}/team")
async def get_team(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    user = await _guard(uuid, session, auth)
    if isinstance(user, JSONResponse):
        return user
    return success({"team": await team.get_project_agent_team(session, user, uuid)})


@router.put("/projects/{uuid}/team")
async def put_team(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    user = await _guard(uuid, session, auth)
    if isinstance(user, JSONResponse):
        return user
    try:
        body: Any = await request.json()
    except ValueError:
        body = None
    return success({"team": await team.save_project_agent_team(session, user, uuid, body)})


@router.post("/projects/{uuid}/team/handoff")
async def handoff(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    if not isinstance(auth, UserAuthContext):
        return errors.forbidden("Only users can hand off project ideas")
    await require_project_access(AccessScope(session, group_auth(auth.company_uuid, auth)), uuid, "editor")
    try:
        body: Any = await request.json()
    except ValueError:
        return error(ErrorCode.VALIDATION_ERROR, "Invalid JSON body")
    return success(await handoff_project_team(session, auth, uuid, body))


@router.delete("/projects/{uuid}/team")
async def delete_team(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    user = await _guard(uuid, session, auth)
    if isinstance(user, JSONResponse):
        return user
    return success(await team.delete_project_agent_team(session, user, uuid))
