"""GET /entities/{type}/{uuid}/root-idea. Port of src/app/api/entities/[type]/[uuid]/root-idea/route.ts.
Caller: app/main.py router registration. Viewer access on the entity; a hidden or missing entity
answers 200 with resolvedVia "not_found" (legacy behaviour, so existence is not leaked);
idea nodes the caller cannot see are redacted.
"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from app.auth.context import AgentAuthContext, AuthContext, UserAuthContext
from app.auth.dependencies import SessionDep, require_auth
from app.core.response import errors, success
from app.services.lineage import ENTITY_TYPES, redact_lineage_by_access, resolve_root_idea
from app.services.project_access import AccessScope, ProjectNotFoundError, require_entity_access
from app.services.project_group_mutation import group_auth

router = APIRouter()
AuthDep = Annotated[AuthContext, Depends(require_auth)]

_NOT_FOUND: dict[str, Any] = {"rootIdeaUuid": None, "directIdeaUuid": None, "lineage": [], "resolvedVia": "not_found"}


@router.get("/entities/{type}/{uuid}/root-idea")
async def root_idea(type: str, uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    if type not in ENTITY_TYPES:
        return errors.bad_request(f'Invalid entity type "{type}". Expected one of: {", ".join(ENTITY_TYPES)}.')
    if not isinstance(auth, UserAuthContext | AgentAuthContext):
        return errors.forbidden("Authenticated company actor is required")
    scope = AccessScope(session, group_auth(auth.company_uuid, auth))
    try:
        await require_entity_access(scope, type, uuid, "viewer")
    except ProjectNotFoundError:
        return success(dict(_NOT_FOUND))
    return success(
        await redact_lineage_by_access(scope, await resolve_root_idea(session, auth.company_uuid, type, uuid))
    )
