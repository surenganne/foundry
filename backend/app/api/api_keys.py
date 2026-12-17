"""API keys API. Port of src/app/api/api-keys/route.ts and api-keys/[uuid]/route.ts.

Callers: app/main.py. Users only. The plaintext key appears once, in the create response, and is never logged.
`expiresAt` accepts an ISO-8601 timestamp (or epoch milliseconds); other free-form strings JS `new Date()` tolerates
are a 422 here (B-37).
"""

import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from app.auth.context import AuthContext, UserAuthContext
from app.auth.dependencies import SessionDep, require_auth
from app.core.request import js_trim, parse_json_body, parse_pagination
from app.core.response import errors, paginated, success
from app.services import agents

router = APIRouter()
AuthDep = Annotated[AuthContext, Depends(require_auth)]


def _parse_expiry(value: Any) -> datetime.datetime | None:
    """Naive UTC datetime (the column is TIMESTAMP(3) without zone); raises ValueError when unusable."""
    if isinstance(value, bool):
        raise ValueError(value)
    if isinstance(value, int | float):
        parsed = datetime.datetime.fromtimestamp(value / 1000, tz=datetime.UTC)
    elif isinstance(value, str):
        parsed = datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=datetime.UTC)
    else:
        raise ValueError(value)
    return parsed.astimezone(datetime.UTC).replace(tzinfo=None, microsecond=parsed.microsecond // 1000 * 1000)


@router.get("/api-keys")
async def list_api_keys(request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    if not isinstance(auth, UserAuthContext):
        return errors.forbidden("Only users can view API keys")
    page, page_size = parse_pagination(request)
    data, total = await agents.list_api_keys(session, auth.company_uuid, (page - 1) * page_size, page_size)
    return paginated(data, page, page_size, total)


@router.post("/api-keys")
async def create_api_key(request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    if not isinstance(auth, UserAuthContext):
        return errors.forbidden("Only users can create API keys")
    raw = await parse_json_body(request)
    body: dict[str, Any] = raw if isinstance(raw, dict) else {}
    agent_uuid, name, expires = body.get("agentUuid"), body.get("name"), body.get("expiresAt")
    if not agent_uuid:
        return errors.validation_error({"agentUuid": "Agent UUID is required"})
    if not isinstance(agent_uuid, str):
        return errors.validation_error({"agentUuid": "Agent UUID must be a string"})
    if name is not None and not isinstance(name, str):
        return errors.validation_error({"name": "name must be a string"})
    agent = await agents.get_agent_row(session, auth.company_uuid, agent_uuid)
    if agent is None:
        return errors.not_found("Agent")
    expires_at = None
    if expires:
        try:
            expires_at = _parse_expiry(expires)
        except (ValueError, OverflowError, OSError):
            return errors.validation_error({"expiresAt": "Invalid expiration date"})
    return success(
        await agents.create_api_key(
            session, auth.company_uuid, agent, js_trim(name) or None if name else None, expires_at
        )
    )


@router.delete("/api-keys/{uuid}")
async def revoke_api_key(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    if not isinstance(auth, UserAuthContext):
        return errors.forbidden("Only users can revoke API keys")
    row = await agents.get_api_key_row(session, auth.company_uuid, uuid)
    if row is None:
        return errors.not_found("API Key")
    if row.revokedAt:
        return errors.bad_request("API Key is already revoked")
    await agents.revoke_api_key(session, row)
    return success({"revoked": True})


@router.get("/me/api-keys")
async def list_my_api_keys(session: SessionDep, auth: AuthDep) -> JSONResponse:
    """Settings page list (getApiKeysAction): only keys of agents the caller owns, with permissions and persona."""
    if not isinstance(auth, UserAuthContext):
        return errors.forbidden("Only users can view API keys")
    return success(await agents.list_owned_api_keys(session, auth.company_uuid, auth.actor_uuid))


@router.delete("/me/api-keys/{uuid}")
async def delete_my_api_key(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    """Settings page delete (deleteApiKeyAction): deletes the key's whole agent, after an ownership check."""
    if not isinstance(auth, UserAuthContext):
        return errors.forbidden("Only users can delete API keys")
    row = await agents.get_owned_api_key(session, auth.company_uuid, uuid, auth.actor_uuid)
    if row is None:
        return errors.not_found("API key")
    await agents.delete_agent(session, auth.company_uuid, row.agentUuid, auth.actor_uuid)
    return success({"deleted": True})
