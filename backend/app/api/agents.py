"""Agents API. Port of src/app/api/agents/route.ts and agents/[uuid]/route.ts.

Callers: app/main.py. Every handler is users-only (403 otherwise). Wrong-typed body fields are a 422 where legacy
threw a 500 (B-29). Order: 401 -> users only -> (lookup 404) -> body validation.
"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from app.auth.context import AuthContext, UserAuthContext
from app.auth.dependencies import SessionDep, require_auth
from app.auth.permissions import is_valid_permission
from app.core.request import from_dashboard, js_trim, parse_json_body, parse_pagination
from app.core.response import errors, paginated, success
from app.services import agents

router = APIRouter()
AuthDep = Annotated[AuthContext, Depends(require_auth)]
VALID_ROLES = ("pm_agent", "developer_agent", "admin_agent")
_ROLES_MESSAGE = "Roles must be pm_agent, developer_agent, or admin_agent"


async def _body(request: Request) -> dict[str, Any]:
    body = await parse_json_body(request)
    return body if isinstance(body, dict) else {}


def _string_list(value: Any) -> list[str] | None:
    return value if isinstance(value, list) and all(isinstance(v, str) for v in value) else None


def _optional_text(body: dict[str, Any], key: str) -> tuple[str | None, JSONResponse | None]:
    """`body[key]?.trim() || null`; a non-string is rejected."""
    value = body.get(key)
    if value is None:
        return None, None
    if not isinstance(value, str):
        return None, errors.validation_error({key: f"{key} must be a string"})
    return js_trim(value) or None, None


@router.get("/agents")
async def list_agents(request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    if not isinstance(auth, UserAuthContext):
        return errors.forbidden("Only users can view agents")
    page, page_size = parse_pagination(request)
    data, total = await agents.list_agents(session, auth.company_uuid, (page - 1) * page_size, page_size)
    return paginated(data, page, page_size, total)


@router.post("/agents")
async def create_agent(request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    if not isinstance(auth, UserAuthContext):
        return errors.forbidden("Only users can create agents")
    body = await _body(request)
    name = body.get("name")
    if not name or (isinstance(name, str) and js_trim(name) == ""):
        return errors.validation_error({"name": "Name is required"})
    if not isinstance(name, str):
        return errors.validation_error({"name": "Name must be a string"})
    raw_roles = body.get("roles")
    roles = _string_list(raw_roles or ["developer_agent"])
    if roles is None or any(r not in VALID_ROLES for r in roles):
        return errors.validation_error({"roles": _ROLES_MESSAGE})
    raw_permissions = body.get("permissions")
    permissions = _string_list([] if raw_permissions is None else raw_permissions)
    if permissions is None:
        return errors.validation_error({"permissions": "permissions must be an array of strings"})
    for p in permissions:
        if not is_valid_permission(p):
            return errors.bad_request(f"Invalid permission: {p}")
    persona, bad = _optional_text(body, "persona")
    if bad:
        return bad
    prompt, bad = _optional_text(body, "systemPrompt")
    if bad:
        return bad
    return success(
        await agents.create_agent(
            session,
            company_uuid=auth.company_uuid,
            name=js_trim(name),
            roles=roles,
            permissions=permissions,
            persona=persona,
            system_prompt=prompt,
            owner_uuid=auth.actor_uuid,
        )
    )


@router.post("/agents/with-key")
async def create_agent_with_key(request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    """Settings page create (createAgentAndKeyAction): an agent plus its first API key, named after the agent.
    The plaintext key is in the response once. Roles are checked here; legacy accepted any string."""
    if not isinstance(auth, UserAuthContext):
        return errors.forbidden("Only users can create agents")
    body = await _body(request)
    name = body.get("name")
    if not isinstance(name, str) or js_trim(name) == "":
        return errors.validation_error({"name": "Name is required"})
    roles = _string_list(body.get("roles") or ["developer_agent"])
    if roles is None or not roles or any(r not in VALID_ROLES for r in roles):
        return errors.validation_error({"roles": _ROLES_MESSAGE})
    permissions = _string_list([] if body.get("permissions") is None else body["permissions"])
    if permissions is None:
        return errors.validation_error({"permissions": "permissions must be an array of strings"})
    for p in permissions:
        if not is_valid_permission(p):
            return errors.bad_request(f"Invalid permission: {p}")
    persona, bad = _optional_text(body, "persona")
    if bad:
        return bad
    created = await agents.create_agent(
        session,
        company_uuid=auth.company_uuid,
        name=js_trim(name),
        roles=roles,
        permissions=permissions,
        persona=persona,
        system_prompt=None,
        owner_uuid=auth.actor_uuid,
    )
    row = await agents.get_agent_row(session, auth.company_uuid, created["uuid"])
    assert row is not None
    key = await agents.create_api_key(session, auth.company_uuid, row, created["name"], None)
    return success({"key": key["key"], "agentUuid": created["uuid"]})


@router.get("/agents/{uuid}")
async def get_agent(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    if not isinstance(auth, UserAuthContext):
        return errors.forbidden("Only users can view agent details")
    row = await agents.get_agent_row(session, auth.company_uuid, uuid)
    return success(await agents.get_agent_detail(session, row)) if row else errors.not_found("Agent")


@router.patch("/agents/{uuid}")
async def update_agent(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    if not isinstance(auth, UserAuthContext):
        return errors.forbidden("Only users can update agents")
    row = await agents.get_agent_row(session, auth.company_uuid, uuid)
    if row is None:
        return errors.not_found("Agent")
    body = await _body(request)
    changes: dict[str, Any] = {}
    if "name" in body:
        if not isinstance(body["name"], str):
            return errors.validation_error({"name": "Name must be a string"})
        if js_trim(body["name"]) == "":
            return errors.validation_error({"name": "Name cannot be empty"})
        changes["name"] = js_trim(body["name"])
    if "roles" in body:
        roles = _string_list(body["roles"])
        if roles is None or any(r not in VALID_ROLES for r in roles):
            return errors.validation_error({"roles": _ROLES_MESSAGE})
        if not roles:
            return errors.validation_error({"roles": "At least one role is required"})
        changes["roles"] = roles
    if "permissions" in body:
        permissions = _string_list(body["permissions"])
        if permissions is None:
            return errors.validation_error({"permissions": "permissions must be an array of strings"})
        for p in permissions:
            if not is_valid_permission(p):
                return errors.bad_request(f"Invalid permission: {p}")
        changes["permissions"] = permissions
    for key in ("persona", "systemPrompt"):
        if key in body:
            changes[key], bad = _optional_text(body, key)
            if bad:
                return bad
    return success(await agents.update_agent(session, row, changes, sync_key_names=from_dashboard(request)))


@router.delete("/agents/{uuid}")
async def delete_agent(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    if not isinstance(auth, UserAuthContext):
        return errors.forbidden("Only users can delete agents")
    if not await agents.delete_agent(session, auth.company_uuid, uuid, auth.actor_uuid):
        return errors.not_found("Agent")
    return success({"deleted": True})
