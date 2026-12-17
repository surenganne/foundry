"""Search API. Port of src/app/api/search/route.ts.

Callers: app/main.py. Any authenticated user or agent (no permission bit). Validation order and messages are legacy's:
q required -> scope -> scopeUuid for group/project -> types -> limit (parseInt semantics, max 100, default 20).
"""

import re
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from app.auth.context import AgentAuthContext, AuthContext, UserAuthContext
from app.auth.dependencies import SessionDep, require_auth
from app.core.request import js_trim
from app.core.response import errors, success
from app.services import search as svc

router = APIRouter()
AuthDep = Annotated[AuthContext, Depends(require_auth)]
_SCOPES = ("global", "group", "project")
_INT_PREFIX = re.compile(r"^\s*([+-]?\d+)")


@router.get("/search")
async def search(request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    if not isinstance(auth, UserAuthContext | AgentAuthContext):
        return errors.forbidden("Authenticated company actor is required")
    params = request.query_params
    q = params.get("q")
    scope = params.get("scope") or "global"
    scope_uuid = params.get("scopeUuid") or None
    types_param = params.get("types")
    limit_param = params.get("limit")

    if not q or js_trim(q) == "":
        return errors.bad_request("Query parameter 'q' is required and cannot be empty")
    if scope not in _SCOPES:
        return errors.bad_request(f"Invalid scope. Must be one of: {', '.join(_SCOPES)}")
    if scope in ("group", "project") and not scope_uuid:
        return errors.bad_request(f"Parameter 'scopeUuid' is required when scope is '{scope}'")
    entity_types: list[str] | None = None
    if types_param:
        entity_types = [t for t in (js_trim(t) for t in types_param.split(",")) if t]
        invalid = [t for t in entity_types if t not in svc.ALL_TYPES]
        if invalid:
            return errors.bad_request(
                f"Invalid entity types: {', '.join(invalid)}. Valid types are: {', '.join(svc.ALL_TYPES)}"
            )
    limit = 20
    if limit_param:
        m = _INT_PREFIX.match(limit_param)
        if m is None or int(m.group(1)) < 1:
            return errors.bad_request("Parameter 'limit' must be a positive integer")
        limit = min(int(m.group(1)), 100)
    return success(await svc.search(session, auth, js_trim(q), scope, scope_uuid, entity_types, limit))
