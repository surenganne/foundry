"""Demo data API: a Workspace Admin switches synthetic sample content on or off for their own company.

Check order: 401 -> 403 (acting user must be an active Workspace Admin) -> service. Responses are `no-store`.
"""

from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from app.auth.context import AuthContext
from app.auth.dependencies import SessionDep, require_auth
from app.core.response import success
from app.services import demo_data

router = APIRouter(prefix="/demo-data")
AuthDep = Annotated[AuthContext, Depends(require_auth)]


def _private(response: JSONResponse) -> JSONResponse:
    response.headers["Cache-Control"] = "no-store"
    return response


@router.get("")
async def get_demo_data(session: SessionDep, auth: AuthDep) -> JSONResponse:
    return _private(success(await demo_data.get_status(session, auth)))


@router.post("")
async def enable_demo_data(session: SessionDep, auth: AuthDep) -> JSONResponse:
    return _private(success(await demo_data.enable(session, auth)))


@router.delete("")
async def disable_demo_data(session: SessionDep, auth: AuthDep) -> JSONResponse:
    return _private(success(await demo_data.disable(session, auth)))
