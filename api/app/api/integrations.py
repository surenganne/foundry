"""Connectors API: providers, connections (company admin), OAuth, project links (project admin), webhooks.

Everything except the webhook route needs a signed-in user; agents (API keys) always get 403. Every query is scoped by
companyUuid. Credentials, secrets and ciphertext never appear in any response. The webhook route is unauthenticated on
purpose: the per-connection signature is the only gate.
"""

from __future__ import annotations

from typing import Annotated, Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response

from app.auth.context import AuthContext, UserAuthContext
from app.auth.dependencies import SessionDep, require_auth
from app.config import Settings
from app.core.errors import ApiError
from app.core.request import parse_json_body
from app.core.response import ErrorCode, errors, success
from app.integrations import github as gh
from app.integrations.base import Credentials, OAuthApp
from app.integrations.errors import ProviderError
from app.services import integration_sync as sync
from app.services import integration_worker as worker
from app.services import integrations as svc
from app.services.project_access import AccessScope, require_entity_access, require_project_access
from app.services.project_group_mutation import group_auth

router = APIRouter()
AuthDep = Annotated[AuthContext, Depends(require_auth)]


def _settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def _private(response: Response) -> Response:
    response.headers["Cache-Control"] = "no-store"
    return response


def _user(auth: AuthContext) -> UserAuthContext:
    if not isinstance(auth, UserAuthContext):
        raise ApiError(ErrorCode.FORBIDDEN, "Connectors are not available to agents", 403)
    return auth


async def _admin(session: SessionDep, auth: AuthContext) -> UserAuthContext:
    return await svc.require_company_admin(session, _user(auth))


async def _body(request: Request) -> dict[str, Any]:
    raw = await parse_json_body(request)
    if not isinstance(raw, dict):
        raise ApiError(ErrorCode.VALIDATION_ERROR, "Validation failed", 422, {"body": "Body must be an object"})
    return raw


def _credentials(raw: Any) -> Credentials:
    if not isinstance(raw, dict) or not isinstance(raw.get("token"), str) or not raw["token"].strip():
        raise ApiError(ErrorCode.VALIDATION_ERROR, "Validation failed", 422, {"credentials": "A token is required"})
    extras = {k: v for k, v in raw.items() if k not in ("token", "email")}
    email = raw.get("email")
    if (
        len(raw["token"]) > 4096 or len(extras) > 8
        or not all(isinstance(k, str) and isinstance(v, str) and len(v) <= 2048 for k, v in extras.items())
        or not (email is None or (isinstance(email, str) and len(email) <= 320))
    ):  # fmt: skip
        raise ApiError(
            ErrorCode.VALIDATION_ERROR, "Validation failed", 422, {"credentials": "Invalid credentials shape"}
        )
    return Credentials(access_token=raw["token"].strip(), email=email, extra=extras)


async def _project_admin_scope(session: SessionDep, auth: AuthContext, project_uuid: str) -> UserAuthContext:
    user = _user(auth)
    await require_project_access(AccessScope(session, group_auth(user.company_uuid, user)), project_uuid, "admin")
    return user


# ---- providers + connections --------------------------------------------------------------------------------
@router.get("/integrations/providers")
async def providers(request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    await _admin(session, auth)
    return success(svc.providers_payload(_settings(request)))


def _adapter(key: str) -> Any:
    """GitHub is not a tracker provider (see app/integrations/github.py): it only needs `verify` here."""
    return gh.GITHUB if key == "github" else svc.provider_or_404(key)


@router.post("/integrations/connections")
async def create_connection(request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    user = await _admin(session, auth)
    settings = _settings(request)
    svc.require_crypto(settings)
    body = await _body(request)
    provider = _adapter(str(body.get("provider")))
    name = body.get("displayName")
    if name is not None and (not isinstance(name, str) or not name.strip()):
        raise ApiError(
            ErrorCode.VALIDATION_ERROR, "Validation failed", 422, {"displayName": "Must be a non-empty string"}
        )
    creds = _credentials(body.get("credentials"))
    row = await svc.create_connection(session, settings, user, provider, creds, "token", name.strip() if name else None)
    data = svc.serialize_connection(row)
    if row.provider == "github":  # the webhook secret is shown exactly once, here
        secret = svc.webhook_secrets(svc.require_crypto(settings), row)
        data["webhook"] = {
            "url": svc.webhook_url(settings, row.uuid, "integrations/github/webhooks"),
            "secret": secret[0],
        }
    return _private(success(data, status_code=201))  # type: ignore[return-value]


@router.get("/integrations/connections")
async def list_connections(session: SessionDep, auth: AuthDep) -> JSONResponse:
    user = await _admin(session, auth)
    rows = await svc.list_connections(session, user.company_uuid)
    return success([svc.serialize_connection(r) for r in rows])


@router.delete("/integrations/connections/{uuid}")
async def delete_connection(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    user = await _admin(session, auth)
    conn = await svc.get_connection(session, user.company_uuid, uuid)
    await svc.delete_connection(session, _settings(request), conn)
    return success({"deleted": True})


@router.post("/integrations/connections/{uuid}/retry")
async def retry_connection(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    """Re-verify a connection in `error` state; on success it becomes active and held rows retry at once."""
    user = await _admin(session, auth)
    settings = _settings(request)
    crypto = svc.require_crypto(settings)
    conn = await svc.get_connection(session, user.company_uuid, uuid)
    provider = _adapter(conn.provider)
    try:
        await provider.verify(
            await svc.fresh_credentials(session, settings, crypto, conn, force=conn.authType == "oauth")
        )
    except ProviderError as exc:
        raise svc.provider_error_to_api(exc) from None
    await worker.reset_for_reconnect(session, conn.uuid)
    await session.refresh(conn)
    return success(svc.serialize_connection(conn))


async def _provider_call(request: Request, session: SessionDep, auth: AuthContext, uuid: str) -> Any:
    user = await _admin(session, auth)
    settings = _settings(request)
    crypto = svc.require_crypto(settings)
    conn = await svc.get_connection(session, user.company_uuid, uuid)
    provider = svc.provider_or_404(conn.provider)
    try:
        return provider, await svc.fresh_credentials(session, settings, crypto, conn)
    except ProviderError as exc:
        raise svc.provider_error_to_api(exc) from None


@router.get("/integrations/connections/{uuid}/containers")
async def containers(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    provider, creds = await _provider_call(request, session, auth, uuid)
    try:
        items = await provider.list_containers(creds, {"query": request.query_params.get("q", "")[:100]})
    except ProviderError as exc:
        raise svc.provider_error_to_api(exc) from None
    return success([{"id": c.id, "name": c.name} for c in items])


@router.get("/integrations/connections/{uuid}/containers/{container_id}/statuses")
async def statuses(uuid: str, container_id: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    provider, creds = await _provider_call(request, session, auth, uuid)
    try:
        items = await provider.list_statuses(creds, container_id)
    except ProviderError as exc:
        raise svc.provider_error_to_api(exc) from None
    return success([{"id": s.id, "name": s.name, "category": s.category} for s in items])


# ---- OAuth --------------------------------------------------------------------------------------------------
def _oauth_app(settings: Settings, provider_key: str) -> OAuthApp:
    app = settings.oauth_app(provider_key)
    if app is None:
        raise ApiError(ErrorCode.BAD_REQUEST, "OAuth is not configured for this provider", 400)
    return OAuthApp(*app)


@router.get("/integrations/oauth/{provider}/start")
async def oauth_start(provider: str, request: Request, session: SessionDep, auth: AuthDep) -> Response:
    user = await _admin(session, auth)
    settings = _settings(request)
    svc.require_crypto(settings)
    adapter = svc.provider_or_404(provider)
    if not adapter.supports_oauth:
        raise ApiError(ErrorCode.BAD_REQUEST, "OAuth is not supported by this provider", 400)
    app = _oauth_app(settings, provider)
    url = adapter.authorize_url(
        app, svc.oauth_redirect_uri(settings, provider), svc.make_oauth_state(settings, user, provider)
    )
    return _private(RedirectResponse(url, status_code=302))


@router.get("/integrations/oauth/{provider}/callback")
async def oauth_callback(provider: str, request: Request, session: SessionDep, auth: AuthDep) -> Response:
    user = await _admin(session, auth)
    settings = _settings(request)
    svc.require_crypto(settings)
    adapter = svc.provider_or_404(provider)
    app = _oauth_app(settings, provider)
    q = request.query_params
    await svc.consume_oauth_state(session, settings, user, provider, q.get("state", ""))
    base = settings.public_base_url or ""
    failed = _private(RedirectResponse(f"{base}/settings/integrations?error=oauth_failed", status_code=302))
    code = q.get("code")
    if q.get("error") or not code:
        return failed
    try:
        creds = await adapter.exchange_code(app, code, svc.oauth_redirect_uri(settings, provider))
        row = await svc.create_connection(session, settings, user, adapter, creds, "oauth", None)
    except (ProviderError, ApiError):
        return failed
    return _private(RedirectResponse(f"{base}/settings/integrations?connected={quote(row.uuid)}", status_code=302))


# ---- project links ------------------------------------------------------------------------------------------
@router.get("/projects/{uuid}/integrations")
async def get_links(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    user = await _project_admin_scope(session, auth, uuid)
    links = await svc.project_links(session, user.company_uuid, uuid)
    return success(
        {
            "links": [svc.serialize_link(link) for link in links],
            "webhooksReachable": svc.providers_payload(_settings(request))["webhooksReachable"],
        }
    )


@router.put("/projects/{uuid}/integrations")
async def put_link(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    user = await _project_admin_scope(session, auth, uuid)
    link, info = await svc.upsert_link(
        session, _settings(request), company_uuid=user.company_uuid, project_uuid=uuid, body=await _body(request)
    )
    return success({"link": svc.serialize_link(link), "sync": info})


@router.delete("/projects/{uuid}/integrations/{link_uuid}")
async def delete_link(uuid: str, link_uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    user = await _project_admin_scope(session, auth, uuid)
    link = await svc.get_link(session, user.company_uuid, uuid, link_uuid)
    await svc.delete_link(session, _settings(request), link)
    return success({"deleted": True})


@router.post("/projects/{uuid}/integrations/{link_uuid}/sync")
async def resync(uuid: str, link_uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    user = await _project_admin_scope(session, auth, uuid)
    link = await svc.get_link(session, user.company_uuid, uuid, link_uuid)
    return success(await sync.manual_sync(session, _settings(request), link))


@router.get("/tasks/{uuid}/external-links")
async def task_external_links(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    user = _user(auth)
    await require_entity_access(AccessScope(session, group_auth(user.company_uuid, user)), "task", uuid, "viewer")
    return success(await sync.external_links_for_task(session, user.company_uuid, uuid))


# ---- webhooks (unauthenticated: signature only) -------------------------------------------------------------
@router.post("/integrations/webhooks/{connection_uuid}")
async def webhook(connection_uuid: str, request: Request, session: SessionDep) -> JSONResponse:
    result = await sync.handle_webhook(
        session, _settings(request), connection_uuid, dict(request.headers), await request.body()
    )
    response = JSONResponse(result.body, status_code=result.status, headers=result.headers)
    response.headers["Cache-Control"] = "no-store"
    return response


__all__ = ["errors", "router"]
