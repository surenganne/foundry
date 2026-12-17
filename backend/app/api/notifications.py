"""Notifications API. Port of src/app/api/notifications (list, unread-count, read-all, read, archive, preferences).

Callers: app/main.py. Any authenticated user or agent; the recipient is always the caller. Differences from legacy
(B-29 family): a non-numeric `limit`/`offset` falls back to the default (legacy passed NaN to the database and 500'd),
and the preferences body must be an object of known boolean fields (legacy forwarded anything to the ORM and 500'd).
"""

import re
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from app.auth.context import AgentAuthContext, AuthContext, UserAuthContext
from app.auth.dependencies import SessionDep, require_auth
from app.core.errors import ApiError
from app.core.request import parse_json_body
from app.core.response import errors, success
from app.services import notifications as svc

router = APIRouter()
AuthDep = Annotated[AuthContext, Depends(require_auth)]
_INT = re.compile(r"^\s*([+-]?\d+)")
_DENIED = "Authenticated company actor is required"


def _int(value: str | None, default: int) -> int:
    m = _INT.match(value) if value else None
    return int(m.group(1)) if m else default


@router.get("/notifications")
async def list_notifications(request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    if not isinstance(auth, UserAuthContext | AgentAuthContext):
        return errors.forbidden(_DENIED)
    q = request.query_params
    limit = min(100, max(1, _int(q.get("limit"), 50)))
    offset = max(0, _int(q.get("offset"), 0))
    return success(
        await svc.list_notifications(
            session, auth, q.get("projectUuid") or None, q.get("unreadOnly") == "true", offset, limit
        )
    )


@router.get("/notifications/unread-count")
async def unread_count(session: SessionDep, auth: AuthDep) -> JSONResponse:
    if not isinstance(auth, UserAuthContext | AgentAuthContext):
        return errors.forbidden(_DENIED)
    return success({"count": await svc.get_unread_count(session, auth)})


@router.post("/notifications/read-all")
async def read_all(request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    if not isinstance(auth, UserAuthContext | AgentAuthContext):
        return errors.forbidden(_DENIED)
    project: str | None = None
    try:  # the body is optional: none or invalid JSON means "all projects"
        body = await parse_json_body(request)
        value = body.get("projectUuid") if isinstance(body, dict) else None
        project = value if isinstance(value, str) and value else None
    except ApiError:
        pass
    return success(await svc.mark_all_read(session, auth, project))


@router.patch("/notifications/{uuid}/read")
async def mark_read(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    if not isinstance(auth, UserAuthContext | AgentAuthContext):
        return errors.forbidden(_DENIED)
    return success(await svc.mark_read(session, auth, uuid))


@router.patch("/notifications/{uuid}/archive")
async def archive(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    if not isinstance(auth, UserAuthContext | AgentAuthContext):
        return errors.forbidden(_DENIED)
    return success(await svc.archive(session, auth, uuid))


@router.get("/notifications/preferences")
async def get_preferences(session: SessionDep, auth: AuthDep) -> JSONResponse:
    if not isinstance(auth, UserAuthContext | AgentAuthContext):
        return errors.forbidden(_DENIED)
    return success(await svc.get_preferences(session, auth))


@router.put("/notifications/preferences")
async def update_preferences(request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    if not isinstance(auth, UserAuthContext | AgentAuthContext):
        return errors.forbidden(_DENIED)
    body: Any = await parse_json_body(request)
    if not isinstance(body, dict):
        return errors.validation_error({"body": "Expected an object of notification preference booleans"})
    bad = {
        k: ("Unknown preference" if k not in svc.PREFERENCE_FIELDS else "Must be a boolean")
        for k, v in body.items()
        if k not in svc.PREFERENCE_FIELDS or not isinstance(v, bool)
    }
    if bad:
        return errors.validation_error(bad)
    return success(await svc.update_preferences(session, auth, body))
