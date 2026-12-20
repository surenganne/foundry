"""Connectors, part 1: connections, credentials, project links, OAuth state, webhook registration.

Callers: app/api/integrations.py, the sync engine (integration_sync) and the worker. Everything is scoped by
companyUuid. Credentials exist in plaintext only inside a `Credentials` object in memory: they are stored as an AES-GCM
envelope bound to the connection uuid, never logged, never returned. Errors raised towards the UI carry fixed text.
"""

from __future__ import annotations

import contextlib
import ipaddress
import secrets
import time
import uuid as uuidlib
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

import jwt
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.context import UserAuthContext
from app.config import Settings
from app.core.errors import ApiError
from app.core.logging import redact_text
from app.core.response import ErrorCode, to_iso
from app.integrations import registry
from app.integrations.base import FOUNDRY_STATUSES, Credentials, OAuthApp, Provider
from app.integrations.crypto import Crypto, CryptoError
from app.integrations.errors import ProviderError
from app.models.hooks import utcnow_ms
from app.models.schema import (
    ExternalLink,
    IntegrationConnection,
    IntegrationInbound,
    IntegrationOutbox,
    IntegrationProjectLink,
    Project,
    Task,
)
from app.services.project_access import first_company_user

OAUTH_STATE_TTL_SECONDS = 600
_OAUTH_NONCE_CONNECTION = "oauth-state"  # IntegrationInbound.connectionUuid used to burn single-use state nonces
MAX_ERROR_CHARS = 300
REFRESH_SKEW_SECONDS = 60


def sanitize_error(message: str) -> str:
    """Bounded, single-line, credential-scrubbed text that is safe to store in lastError and show in the UI."""
    cleaned = " ".join(redact_text(str(message)).split())
    return cleaned[:MAX_ERROR_CHARS]


def feature_enabled(settings: Settings) -> bool:
    return Crypto.from_settings(settings) is not None


def require_crypto(settings: Settings) -> Crypto:
    crypto = Crypto.from_settings(settings)
    if crypto is None:
        raise ApiError(
            ErrorCode.BAD_REQUEST, "Connectors are not configured: INTEGRATIONS_ENCRYPTION_KEY is not set", 400
        )
    return crypto


def provider_or_404(key: str) -> Provider:
    provider = registry.get(key)
    if provider is None:
        raise ApiError(ErrorCode.NOT_FOUND, "Provider not found", 404)
    return provider


def provider_error_to_api(exc: ProviderError) -> ApiError:
    status = 502 if exc.kind in ("transient", "rate_limited") else 400
    return ApiError(
        ErrorCode.BAD_REQUEST if status == 400 else ErrorCode.INTERNAL_ERROR, sanitize_error(exc.message), status
    )


# ---- authorization --------------------------------------------------------------------------------------------
async def require_company_admin(session: AsyncSession, auth: object) -> UserAuthContext:
    """Company admin = a local Workspace Admin, or (OIDC workspaces have no admin flag) the company's first user, the
    same principal project access already treats as the implicit admin. Agents and super admins are refused."""
    if not isinstance(auth, UserAuthContext):
        raise ApiError(ErrorCode.FORBIDDEN, "Only workspace admins can manage connectors", 403)
    if auth.workspace_admin:
        return auth
    if auth.auth_type != "local" and await first_company_user(session, auth.company_uuid) == auth.actor_uuid:
        return auth
    raise ApiError(ErrorCode.FORBIDDEN, "Only workspace admins can manage connectors", 403)


# ---- webhook reachability --------------------------------------------------------------------------------------
def webhook_url(settings: Settings, connection_uuid: str, path: str = "integrations/webhooks") -> str | None:
    """The URL vendors should call, or None when PUBLIC_BASE_URL is not set to something the internet can reach."""
    base = settings.public_base_url
    if base is None or not _is_public_https(base):
        return None
    return f"{base}/api/{path}/{connection_uuid}"


def _is_public_https(base: str) -> bool:
    from urllib.parse import urlsplit

    parts = urlsplit(base)
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or not host or host == "localhost" or host.endswith((".local", ".internal", ".test")):
        return False
    try:
        return ipaddress.ip_address(host).is_global
    except ValueError:
        return "." in host


# ---- serialisation (never includes credentials, secrets or ciphertext) ------------------------------------------
def serialize_connection(row: IntegrationConnection) -> dict[str, Any]:
    return {
        "uuid": row.uuid,
        "provider": row.provider,
        "displayName": row.displayName,
        "status": row.status,
        "authType": row.authType,
        "lastSyncAt": to_iso(row.lastSyncAt) if row.lastSyncAt else None,
        "lastError": row.lastError,
        "createdAt": to_iso(row.createdAt),
    }


def serialize_link(row: IntegrationProjectLink) -> dict[str, Any]:
    return {
        "uuid": row.uuid,
        "connectionUuid": row.connectionUuid,
        "projectUuid": row.projectUuid,
        "externalContainerId": row.externalContainerId,
        "externalContainerName": row.externalContainerName,
        "statusMapping": row.statusMapping,
        "pushEnabled": row.pushEnabled,
        "pullEnabled": row.pullEnabled,
        "syncComments": row.syncComments,
        "importNew": row.importNew,
        "enabled": row.enabled,
        "webhookRegistered": row.externalWebhookId is not None,
        "lastPolledAt": to_iso(row.lastPolledAt) if row.lastPolledAt else None,
        "createdAt": to_iso(row.createdAt),
    }


def providers_payload(settings: Settings) -> dict[str, Any]:
    enabled = feature_enabled(settings)
    items = []
    for p in registry.list_providers():
        oauth = p.supports_oauth and settings.oauth_app(p.key) is not None
        items.append(
            {
                "key": p.key,
                "name": p.display_name,
                "authModes": ["token", *(["oauth"] if oauth else [])],
                "oauthConfigured": oauth,
            }
        )
    items.append({"key": "github", "name": "GitHub (pull requests)", "authModes": ["token"], "oauthConfigured": False})
    return {
        "enabled": enabled,
        "reason": None if enabled else "INTEGRATIONS_ENCRYPTION_KEY is not set (or is not 32 bytes of urlsafe base64)",
        "webhooksReachable": settings.public_base_url is not None and _is_public_https(settings.public_base_url),
        "providers": items,
    }


# ---- connections --------------------------------------------------------------------------------------------------
async def get_connection(session: AsyncSession, company_uuid: str, connection_uuid: str) -> IntegrationConnection:
    row = (
        await session.execute(
            select(IntegrationConnection).where(
                IntegrationConnection.uuid == connection_uuid, IntegrationConnection.companyUuid == company_uuid
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise ApiError(ErrorCode.NOT_FOUND, "Connection not found", 404)
    return row


async def list_connections(session: AsyncSession, company_uuid: str) -> list[IntegrationConnection]:
    rows = await session.execute(
        select(IntegrationConnection)
        .where(IntegrationConnection.companyUuid == company_uuid)
        .order_by(IntegrationConnection.createdAt, IntegrationConnection.id)
    )
    return list(rows.scalars())


def load_credentials(crypto: Crypto, conn: IntegrationConnection) -> Credentials:
    try:
        data = crypto.decrypt_json(conn.credentialsEnc, conn.uuid)
        return Credentials.from_json(data, conn.config if isinstance(conn.config, dict) else {})
    except (CryptoError, KeyError, TypeError):
        raise ProviderError("auth", "Stored credentials cannot be decrypted; reconnect the integration") from None


def webhook_secrets(crypto: Crypto, conn: IntegrationConnection) -> list[str]:
    """Candidate secrets (newline separated: vendors that assign a secret per webhook add one each)."""
    if not conn.webhookSecretEnc:
        return []
    try:
        return [s for s in crypto.decrypt(conn.webhookSecretEnc, conn.uuid + ":wh").split("\n") if s][:20]
    except CryptoError:
        return []


def _store_webhook_secrets(crypto: Crypto, conn: IntegrationConnection, secrets_: Sequence[str]) -> None:
    conn.webhookSecretEnc = crypto.encrypt("\n".join(secrets_), conn.uuid + ":wh")


async def create_connection(
    session: AsyncSession,
    settings: Settings,
    auth: UserAuthContext,
    provider: Provider,
    creds: Credentials,
    auth_type: str,
    display_name: str | None,
) -> IntegrationConnection:
    """Verify against the vendor first, store encrypted only on success."""
    crypto = require_crypto(settings)
    try:
        info = await provider.verify(creds)
    except ProviderError as exc:
        raise provider_error_to_api(exc) from None
    conn_uuid = str(uuidlib.uuid4())
    creds.config = dict(info.config)
    row = IntegrationConnection(
        uuid=conn_uuid,
        companyUuid=auth.company_uuid,
        provider=provider.key,
        displayName=(display_name or info.display_name or provider.display_name)[:120],
        status="active",
        authType=auth_type,
        credentialsEnc=crypto.encrypt_json(creds.to_json(), conn_uuid),
        config=dict(info.config),
        createdByUuid=auth.actor_uuid,
    )
    _store_webhook_secrets(crypto, row, [secrets.token_urlsafe(32)])
    session.add(row)
    await session.commit()
    return row


async def save_credentials(
    session: AsyncSession, crypto: Crypto, conn: IntegrationConnection, creds: Credentials
) -> None:
    conn.credentialsEnc = crypto.encrypt_json(creds.to_json(), conn.uuid)
    conn.updatedAt = utcnow_ms()
    await session.commit()


async def fresh_credentials(
    session: AsyncSession, settings: Settings, crypto: Crypto, conn: IntegrationConnection, *, force: bool = False
) -> Credentials:
    """Decrypt, refreshing (and persisting) an expired OAuth token. Raises ProviderError(auth) when it cannot."""
    creds = load_credentials(crypto, conn)
    expired = creds.expires_at is not None and creds.expires_at - REFRESH_SKEW_SECONDS <= time.time()
    if not (expired or force) or conn.authType != "oauth":
        return creds
    app = settings.oauth_app(conn.provider)
    provider = registry.get(conn.provider)
    if app is None or provider is None or not creds.refresh_token:
        raise ProviderError("auth", "The access token expired and cannot be refreshed; reconnect the integration")
    renewed = await provider.refresh(OAuthApp(*app), creds)
    renewed.config = creds.config
    await save_credentials(session, crypto, conn, renewed)
    return renewed


async def set_connection_error(session: AsyncSession, conn: IntegrationConnection, message: str) -> None:
    conn.status = "error"
    conn.lastError = sanitize_error(message)
    conn.updatedAt = utcnow_ms()
    await session.commit()


async def delete_connection(session: AsyncSession, settings: Settings, conn: IntegrationConnection) -> None:
    """Best-effort vendor webhook removal, then every row that belongs to the connection."""
    crypto = Crypto.from_settings(settings)
    provider = registry.get(conn.provider)
    links = (
        (
            await session.execute(
                select(IntegrationProjectLink).where(IntegrationProjectLink.connectionUuid == conn.uuid)
            )
        )
        .scalars()
        .all()
    )
    if crypto is not None and provider is not None:
        try:
            creds = await fresh_credentials(session, settings, crypto, conn)
            for link in links:
                if link.externalWebhookId:
                    await provider.delete_webhook(creds, link.externalContainerId, link.externalWebhookId)
        except ProviderError:
            pass  # the vendor-side hook will 401 against us from now on; nothing else to do
    for model in (IntegrationOutbox, ExternalLink, IntegrationProjectLink, IntegrationInbound):
        await session.execute(delete(model).where(model.connectionUuid == conn.uuid))
    await session.delete(conn)
    await session.commit()


# ---- OAuth state (signed, expiring, single-use, bound to user + company) -----------------------------------------
def _state_key(settings: Settings) -> str:
    import hashlib

    key = settings.INTEGRATIONS_ENCRYPTION_KEY
    assert key is not None
    return hashlib.sha256(b"foundry-oauth-state|" + key.get_secret_value().encode()).hexdigest()


def make_oauth_state(settings: Settings, auth: UserAuthContext, provider: str) -> str:
    now = int(time.time())
    claims = {"u": auth.actor_uuid, "c": auth.company_uuid, "p": provider, "n": secrets.token_urlsafe(16)}
    return jwt.encode(claims | {"iat": now, "exp": now + OAUTH_STATE_TTL_SECONDS}, _state_key(settings), "HS256")


async def consume_oauth_state(
    session: AsyncSession, settings: Settings, auth: UserAuthContext, provider: str, state: str
) -> None:
    """Raises ApiError(400) for a forged, expired, replayed or foreign state."""
    bad = ApiError(ErrorCode.BAD_REQUEST, "Invalid or expired OAuth state", 400)
    try:
        claims = jwt.decode(state, _state_key(settings), algorithms=["HS256"], options={"require": ["exp", "iat"]})
    except jwt.PyJWTError:
        raise bad from None
    if claims.get("u") != auth.actor_uuid or claims.get("c") != auth.company_uuid or claims.get("p") != provider:
        raise bad
    burned = await session.execute(
        pg_insert(IntegrationInbound)
        .values(companyUuid=auth.company_uuid, connectionUuid=_OAUTH_NONCE_CONNECTION, deliveryId=str(claims["n"]))
        .on_conflict_do_nothing()
        .returning(IntegrationInbound.id)
    )
    if burned.first() is None:
        raise bad  # replay
    await session.commit()


def oauth_redirect_uri(settings: Settings, provider: str) -> str:
    base = settings.public_base_url
    if base is None:
        raise ApiError(ErrorCode.BAD_REQUEST, "PUBLIC_BASE_URL is not set; OAuth needs a callback URL", 400)
    return f"{base}/api/integrations/oauth/{provider}/callback"


# ---- project links -------------------------------------------------------------------------------------------------
def validate_status_mapping(mapping: Any) -> dict[str, str]:
    if not isinstance(mapping, dict) or len(mapping) > len(FOUNDRY_STATUSES):
        raise ApiError(ErrorCode.VALIDATION_ERROR, "Validation failed", 422, {"statusMapping": "Must be an object"})
    out: dict[str, str] = {}
    for key, value in mapping.items():
        if key not in FOUNDRY_STATUSES or not isinstance(value, str) or not value or len(value) > 200:
            raise ApiError(
                ErrorCode.VALIDATION_ERROR, "Validation failed", 422,
                {"statusMapping": f"Keys must be Foundry statuses ({', '.join(FOUNDRY_STATUSES)}); values status ids"},
            )  # fmt: skip
        out[key] = value
    return out


async def project_links(session: AsyncSession, company_uuid: str, project_uuid: str) -> list[IntegrationProjectLink]:
    rows = await session.execute(
        select(IntegrationProjectLink)
        .where(IntegrationProjectLink.companyUuid == company_uuid, IntegrationProjectLink.projectUuid == project_uuid)
        .order_by(IntegrationProjectLink.createdAt, IntegrationProjectLink.id)
    )
    return list(rows.scalars())


async def get_link(
    session: AsyncSession, company_uuid: str, project_uuid: str, link_uuid: str
) -> IntegrationProjectLink:
    row = (
        await session.execute(
            select(IntegrationProjectLink).where(
                IntegrationProjectLink.uuid == link_uuid,
                IntegrationProjectLink.companyUuid == company_uuid,
                IntegrationProjectLink.projectUuid == project_uuid,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise ApiError(ErrorCode.NOT_FOUND, "Integration link not found", 404)
    return row


async def upsert_link(
    session: AsyncSession,
    settings: Settings,
    *,
    company_uuid: str,
    project_uuid: str,
    body: dict[str, Any],
) -> tuple[IntegrationProjectLink, dict[str, Any]]:
    """PUT /projects/{uuid}/integrations. Returns (link, sync info)."""
    crypto = require_crypto(settings)
    connection_uuid, container_id = body.get("connectionUuid"), body.get("externalContainerId")
    if not isinstance(connection_uuid, str) or not isinstance(container_id, str) or not container_id:
        raise ApiError(
            ErrorCode.VALIDATION_ERROR, "Validation failed", 422,
            {"connectionUuid": "Required", "externalContainerId": "Required"},
        )  # fmt: skip
    mapping = validate_status_mapping(body.get("statusMapping", {}))
    flags: dict[str, bool] = {}
    for name in ("pushEnabled", "pullEnabled", "syncComments", "importNew", "enabled"):
        if name in body:
            if not isinstance(body[name], bool):
                raise ApiError(ErrorCode.VALIDATION_ERROR, "Validation failed", 422, {name: "Must be a boolean"})
            flags[name] = body[name]
    conn = await get_connection(session, company_uuid, connection_uuid)
    if conn.status != "active":
        raise ApiError(ErrorCode.CONFLICT, "The connection is not active; reconnect it first", 409)
    provider = provider_or_404(conn.provider)
    try:
        creds = await fresh_credentials(session, settings, crypto, conn)
        containers = await provider.list_containers(creds)
        container = next((c for c in containers if c.id == container_id), None)
        if container is None:
            raise ApiError(
                ErrorCode.VALIDATION_ERROR, "Validation failed", 422, {"externalContainerId": "Unknown container"}
            )
        known = {s.id for s in await provider.list_statuses(creds, container_id)}
    except ProviderError as exc:
        raise provider_error_to_api(exc) from None
    unknown = sorted(v for v in mapping.values() if v not in known)
    if unknown:
        raise ApiError(
            ErrorCode.VALIDATION_ERROR, "Validation failed", 422, {"statusMapping": "Unknown external status id"}
        )

    link = (
        await session.execute(
            select(IntegrationProjectLink).where(
                IntegrationProjectLink.connectionUuid == conn.uuid, IntegrationProjectLink.projectUuid == project_uuid
            )
        )
    ).scalar_one_or_none()
    old_hook = None
    if link is None:
        link = IntegrationProjectLink(
            companyUuid=company_uuid, connectionUuid=conn.uuid, projectUuid=project_uuid,
            externalContainerId=container.id, externalContainerName=container.name, statusMapping=mapping,
        )  # fmt: skip
        session.add(link)
    else:
        if link.externalContainerId != container.id:  # relinked elsewhere: drop the old hook and the old cursor
            old_hook = (link.externalContainerId, link.externalWebhookId)
            link.externalWebhookId = None
            link.cursor = None
        link.externalContainerId, link.externalContainerName, link.statusMapping = container.id, container.name, mapping
    for name, value in flags.items():
        setattr(link, name, value)
    if old_hook and old_hook[1]:
        with contextlib.suppress(ProviderError):
            await provider.delete_webhook(creds, old_hook[0], old_hook[1])
    await session.flush()

    info = await _ensure_webhook(session, settings, crypto, provider, conn, link, creds)
    await session.commit()
    return link, info


async def _ensure_webhook(
    session: AsyncSession,
    settings: Settings,
    crypto: Crypto,
    provider: Provider,
    conn: IntegrationConnection,
    link: IntegrationProjectLink,
    creds: Credentials,
) -> dict[str, Any]:
    url = webhook_url(settings, conn.uuid)
    if link.externalWebhookId:
        return {"mode": "webhook", "reason": None}
    if url is None:
        return {
            "mode": "polling",
            "reason": "PUBLIC_BASE_URL is not publicly reachable; changes are pulled periodically",
        }
    secrets_ = webhook_secrets(crypto, conn)
    if not secrets_:
        _store_webhook_secrets(crypto, conn, [secrets.token_urlsafe(32)])
        secrets_ = webhook_secrets(crypto, conn)
    config = dict(conn.config) if isinstance(conn.config, dict) else {}
    config["handshakePending"] = True  # lets a vendor-chosen secret (Asana) be accepted once, during registration
    conn.config = config
    await session.commit()
    try:
        hook_id = await provider.register_webhook(creds, link.externalContainerId, url, secrets_[0])
    except ProviderError as exc:
        return {
            "mode": "polling",
            "reason": f"Webhook registration failed ({sanitize_error(exc.message)}); polling instead",
        }
    finally:
        await session.refresh(conn)
        config = dict(conn.config) if isinstance(conn.config, dict) else {}
        config.pop("handshakePending", None)
        conn.config = config
    link.externalWebhookId = hook_id
    if hook_id is None:
        return {"mode": "polling", "reason": "This provider does not support webhooks; changes are pulled periodically"}
    return {"mode": "webhook", "reason": None}


async def delete_link(session: AsyncSession, settings: Settings, link: IntegrationProjectLink) -> None:
    crypto = Crypto.from_settings(settings)
    conn = (
        await session.execute(select(IntegrationConnection).where(IntegrationConnection.uuid == link.connectionUuid))
    ).scalar_one_or_none()
    provider = registry.get(conn.provider) if conn else None
    if crypto and conn and provider and link.externalWebhookId:
        try:
            creds = await fresh_credentials(session, settings, crypto, conn)
            await provider.delete_webhook(creds, link.externalContainerId, link.externalWebhookId)
        except ProviderError:
            pass
    task_uuids = select(Task.uuid).where(Task.projectUuid == link.projectUuid, Task.companyUuid == link.companyUuid)
    await session.execute(
        delete(ExternalLink).where(
            ExternalLink.connectionUuid == link.connectionUuid, ExternalLink.entityUuid.in_(task_uuids)
        )
    )
    await session.execute(
        delete(IntegrationOutbox).where(
            IntegrationOutbox.connectionUuid == link.connectionUuid, IntegrationOutbox.entityUuid.in_(task_uuids)
        )
    )
    await session.delete(link)
    await session.commit()


async def project_exists(session: AsyncSession, company_uuid: str, project_uuid: str) -> bool:
    found = await session.execute(
        select(func.count())
        .select_from(Project)
        .where(Project.uuid == project_uuid, Project.companyUuid == company_uuid)
    )
    return bool(found.scalar_one())


def now_utc() -> datetime:
    return datetime.now(UTC)
