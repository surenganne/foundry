"""Super Admin local-workspace routes. Port of src/app/api/admin/companies/local/route.ts and
src/app/api/admin/companies/[uuid]/initial-admin/route.ts.

401 (Super Admin) -> invalid JSON 400 -> validation 400 -> 403/409 from the service. Every response is
`Cache-Control: no-store` + `Referrer-Policy: no-referrer` because it can carry a one-time credential link.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from app.auth.context import SuperAdminAuthContext
from app.auth.dependencies import SessionDep, require_super_admin
from app.core.request import parse_json_body
from app.core.response import success
from app.services import local_users

router = APIRouter(prefix="/admin/companies")
AdminDep = Annotated[SuperAdminAuthContext, Depends(require_super_admin)]


def _private(response: JSONResponse) -> JSONResponse:
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@router.post("/local")
async def bootstrap_local_company(request: Request, session: SessionDep, admin: AdminDep) -> JSONResponse:
    result = await local_users.bootstrap_local_company(session, admin, await parse_json_body(request))
    return _private(success(result))


@router.get("/{uuid}/initial-admin")
async def get_initial_admin(uuid: str, session: SessionDep, admin: AdminDep) -> JSONResponse:
    return _private(success(await local_users.get_initial_admin(session, uuid)))


@router.post("/{uuid}/initial-admin")
async def manage_initial_admin(uuid: str, request: Request, session: SessionDep, admin: AdminDep) -> JSONResponse:
    result = await local_users.manage_initial_admin(session, admin, uuid, await parse_json_body(request))
    return _private(success(result))
