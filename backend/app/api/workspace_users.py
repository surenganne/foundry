"""Workspace Admin account management. Port of src/app/api/workspace/users/**/route.ts.

Legacy-pinned order: 401 (any authentication) -> invalid JSON 400 -> input validation 400 -> 403 (acting user must be an
active local Workspace Admin) -> 404/409. Responses carry `Cache-Control: no-store`; those that can include a
credential link also carry `Referrer-Policy: no-referrer`.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from app.auth.context import AuthContext
from app.auth.dependencies import SessionDep, require_auth
from app.core.request import js_number, parse_json_body
from app.core.response import paginated, success
from app.services import local_users

router = APIRouter(prefix="/workspace/users")
AuthDep = Annotated[AuthContext, Depends(require_auth)]


def _private(response: JSONResponse, *, link: bool = True) -> JSONResponse:
    response.headers["Cache-Control"] = "no-store"
    if link:
        response.headers["Referrer-Policy"] = "no-referrer"
    return response


def _query_number(request: Request, name: str, default: float) -> float:
    values = request.query_params.getlist(name)  # URLSearchParams.get() returns the FIRST value
    return js_number(values[0]) if values else default


@router.get("")
async def list_users(request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    page = _query_number(request, "page", 1)
    page_size = _query_number(request, "pageSize", 20)
    users, total, p, ps = await local_users.list_local_users(session, auth, page, page_size)
    return _private(paginated(users, p, ps, total), link=False)


@router.post("")
async def create_user(request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    result = await local_users.create_local_user(session, auth, await parse_json_body(request))
    return _private(success(result))


@router.patch("/{uuid}")
async def update_user(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    result = await local_users.update_local_user(session, auth, uuid, await parse_json_body(request))
    return _private(success(result))


@router.delete("/{uuid}")
async def remove_user(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    return _private(success(await local_users.remove_local_user(session, auth, uuid)), link=False)


@router.post("/{uuid}/credentials")
async def issue_credential(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    result = await local_users.issue_local_user_credential(session, auth, uuid, await parse_json_body(request))
    return _private(success(result))
