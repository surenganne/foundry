"""Review queue API: GET /review-queue. Any authenticated user or agent; results follow project visibility."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from app.auth.context import AgentAuthContext, AuthContext, UserAuthContext
from app.auth.dependencies import SessionDep, require_auth
from app.core.response import errors, success
from app.services import review_queue as svc

router = APIRouter()
AuthDep = Annotated[AuthContext, Depends(require_auth)]


@router.get("/review-queue")
async def review_queue(request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    if not isinstance(auth, UserAuthContext | AgentAuthContext):
        return errors.forbidden("Authenticated company actor is required")
    raw = request.query_params.get("limit", "")
    limit = min(100, int(raw)) if raw.isdigit() and int(raw) > 0 else 50
    return success(await svc.review_queue(session, auth, limit))
