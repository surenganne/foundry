"""Mentionables API. Port of src/app/api/mentionables/route.ts and .../resolve/route.ts.

Callers: app/main.py. Any authenticated user or agent (no permission bit); super admin and anonymous get 401.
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
from app.services import mentions
from app.services.project_access import AccessScope, require_entity_access
from app.services.project_group_mutation import group_auth

router = APIRouter()
AuthDep = Annotated[AuthContext, Depends(require_auth)]
_ENTITY_TYPES = ("idea", "task", "proposal", "document")
_INT_PREFIX = re.compile(r"^\s*([+-]?\d+)")
_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.IGNORECASE)
_INVALID = "Invalid mention resolution request"


@router.get("/mentionables")
async def list_mentionables(request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    if not isinstance(auth, UserAuthContext | AgentAuthContext):
        return errors.unauthorized()
    params = request.query_params
    limit = 10
    m = _INT_PREFIX.match(params.get("limit") or "")
    if m is not None and int(m.group(1)) > 0:
        limit = min(int(m.group(1)), 50)
    entity_type = params.get("entityType")
    entity_uuid = params.get("entityUuid")
    if entity_type not in _ENTITY_TYPES:
        entity_type = None
    if entity_type and entity_uuid:
        await require_entity_access(
            AccessScope(session, group_auth(auth.company_uuid, auth)), entity_type, entity_uuid, "viewer"
        )
    else:
        entity_type = entity_uuid = None
    owner = auth.owner_uuid if isinstance(auth, AgentAuthContext) else auth.actor_uuid
    found = await mentions.search_mentionables(
        session,
        company=auth.company_uuid,
        query=(params.get("q") or "").strip(),
        actor_type="agent" if isinstance(auth, AgentAuthContext) else "user",
        actor_uuid=auth.actor_uuid,
        owner_uuid=owner,
        limit=limit,
        with_instances=params.get("withInstances") in ("1", "true"),
        entity_type=entity_type,
        entity_uuid=entity_uuid,
    )
    return success(found)


def _valid_body(body: Any) -> bool:
    if not isinstance(body, dict) or set(body) != {"userUuids", "entityType", "entityUuid"}:
        return False
    uuids = body["userUuids"]
    return (
        isinstance(uuids, list)
        and len(uuids) <= 100
        and all(isinstance(u, str) and _UUID.match(u) for u in uuids)
        and len({u.lower() for u in uuids}) == len(uuids)
        and body["entityType"] in _ENTITY_TYPES
        and isinstance(body["entityUuid"], str)
        and bool(_UUID.match(body["entityUuid"]))
    )


@router.post("/mentionables/resolve")
async def resolve_mentionables(request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    if not isinstance(auth, UserAuthContext | AgentAuthContext):
        return errors.unauthorized()
    try:
        body = await parse_json_body(request)
    except ApiError:
        return errors.bad_request(_INVALID)
    if not _valid_body(body):
        return errors.bad_request(_INVALID)
    scope = AccessScope(session, group_auth(auth.company_uuid, auth))
    await require_entity_access(scope, body["entityType"], body["entityUuid"], "viewer")
    users = await mentions.resolve_user_mentions(
        session,
        company=auth.company_uuid,
        user_uuids=body["userUuids"],
        entity_type=body["entityType"],
        entity_uuid=body["entityUuid"],
    )
    return success({"users": users})
