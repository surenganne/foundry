"""Reference artifact routes. Port of src/app/api/references/route.ts and references/[uuid]/route.ts.
Caller: app/main.py router registration. Reads document:read / writes document:write for agents; access is resolved on
the reference's target entity (viewer to read, editor to write); a hidden reference is a plain 404.
"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from app.auth.context import AgentAuthContext, AuthContext, UserAuthContext
from app.auth.dependencies import SessionDep, check_agent_permission, require_auth
from app.core.errors import ApiError
from app.core.request import js_trim, parse_json_body
from app.core.response import ErrorCode, errors, success
from app.services import references
from app.services.project_access import AccessScope, ProjectNotFoundError, require_entity_access
from app.services.project_group_mutation import group_auth

router = APIRouter()
AuthDep = Annotated[AuthContext, Depends(require_auth)]


def _scope(session: SessionDep, auth: UserAuthContext | AgentAuthContext) -> AccessScope:
    return AccessScope(session, group_auth(auth.company_uuid, auth))


async def _body(request: Request) -> dict[str, Any]:
    raw = await parse_json_body(request)
    return raw if isinstance(raw, dict) else {}


async def _guard(
    session: SessionDep, auth: UserAuthContext | AgentAuthContext, uuid: str, minimum: str
) -> JSONResponse | None:
    """404 when the reference is missing or its target is hidden from the caller."""
    ref = await references.get_reference(session, auth.company_uuid, uuid)
    if ref is None:
        return errors.not_found("Reference")
    try:
        await require_entity_access(_scope(session, auth), ref["targetType"], ref["targetUuid"], minimum)  # type: ignore[arg-type]
    except ProjectNotFoundError:
        return errors.not_found("Reference")
    return None


@router.get("/references")
async def list_references(request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    check_agent_permission(auth, "document:read")
    if not isinstance(auth, UserAuthContext | AgentAuthContext):
        return errors.forbidden("Authenticated company actor is required")
    q = request.query_params
    target_type, target_uuid = q.get("targetType"), q.get("targetUuid")
    if not target_type or not target_uuid:
        return errors.validation_error({"targetType": "targetType is required", "targetUuid": "targetUuid is required"})
    if target_type not in references.REFERENCE_TARGET_TYPES:
        return errors.validation_error({"targetType": "Invalid target type"})
    await require_entity_access(_scope(session, auth), target_type, target_uuid, "viewer")
    return success(
        {"references": await references.list_references(session, auth.company_uuid, target_type, target_uuid)}
    )


@router.post("/references")
async def create_reference(request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    check_agent_permission(auth, "document:write")
    if not isinstance(auth, UserAuthContext | AgentAuthContext):
        return errors.forbidden("Authenticated company actor is required")
    body = await _body(request)
    target_type, target_uuid = body.get("targetType"), body.get("targetUuid")
    kind, url, title, notes = body.get("type"), body.get("url"), body.get("title"), body.get("notes")
    if not isinstance(target_type, str) or target_type not in references.REFERENCE_TARGET_TYPES:
        return errors.validation_error({"targetType": "Invalid target type"})
    if not target_uuid or not isinstance(target_uuid, str):
        return errors.validation_error({"targetUuid": "Target UUID is required"})
    if not kind or not isinstance(kind, str):
        return errors.validation_error({"type": "Type is required"})
    if not isinstance(url, str) or js_trim(url) == "":
        return errors.validation_error({"url": "URL is required"})
    if not isinstance(title, str) or js_trim(title) == "":
        return errors.validation_error({"title": "Title is required"})
    if notes is not None and not isinstance(notes, str):
        return errors.validation_error({"notes": "notes must be a string"})
    try:
        await require_entity_access(_scope(session, auth), target_type, target_uuid, "editor")
    except ProjectNotFoundError:
        raise ApiError(ErrorCode.NOT_FOUND, f"Target {target_type} with UUID {target_uuid} not found", 404) from None
    created = await references.create_reference(
        session,
        auth.company_uuid,
        target_type,
        target_uuid,
        kind,
        url,
        title,
        notes,
        "user" if isinstance(auth, UserAuthContext) else "agent",
        auth.actor_uuid,
    )
    return success(created)


@router.get("/references/{uuid}")
async def get_reference(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    check_agent_permission(auth, "document:read")
    if not isinstance(auth, UserAuthContext | AgentAuthContext):
        return errors.forbidden("Authenticated company actor is required")
    if denied := await _guard(session, auth, uuid, "viewer"):
        return denied
    return success(await references.get_reference(session, auth.company_uuid, uuid))


@router.patch("/references/{uuid}")
async def update_reference(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    check_agent_permission(auth, "document:write")
    if not isinstance(auth, UserAuthContext | AgentAuthContext):
        return errors.forbidden("Authenticated company actor is required")
    if denied := await _guard(session, auth, uuid, "editor"):
        return denied
    body = await _body(request)
    changes: dict[str, Any] = {k: body[k] for k in ("type", "url", "title", "notes") if k in body}
    if "title" in changes and not isinstance(changes["title"], str):
        return errors.validation_error({"title": "title must be a string"})
    if changes.get("notes") is not None and not isinstance(changes.get("notes"), str):
        return errors.validation_error({"notes": "notes must be a string"})
    return success(await references.update_reference(session, auth.company_uuid, uuid, changes))


@router.delete("/references/{uuid}")
async def delete_reference(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    check_agent_permission(auth, "document:write")
    if not isinstance(auth, UserAuthContext | AgentAuthContext):
        return errors.forbidden("Authenticated company actor is required")
    if denied := await _guard(session, auth, uuid, "editor"):
        return denied
    await references.delete_reference(session, auth.company_uuid, uuid)
    return success({"deleted": True})
