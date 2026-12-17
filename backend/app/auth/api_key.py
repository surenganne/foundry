"""Agent API keys (`fnd_` prefix, stored as SHA-256 hex). Port of src/lib/api-key.ts.

The error strings are part of the legacy contract (surfaced to logs/clients), so they are kept verbatim.
Keys are never logged; only the hash is used to look them up.
"""

import hashlib
import hmac
import logging
import secrets
from dataclasses import dataclass
from datetime import UTC

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.hooks import utcnow_ms
from app.models.schema import Agent, ApiKey, Company, User

KEY_PREFIX = "fnd_"
log = logging.getLogger("foundry.auth")


@dataclass(frozen=True)
class ValidatedKey:
    agent: Agent
    api_key_uuid: str
    expires_at_ms: int | None


@dataclass(frozen=True)
class KeyResult:
    valid: bool
    error: str | None = None
    key: ValidatedKey | None = None


def hash_api_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def generate_api_key() -> tuple[str, str, str]:
    """Returns (key, hash, display_prefix) — same shapes as the legacy generator."""
    random_part = secrets.token_urlsafe(32)  # 32 random bytes, base64url without padding (43 chars)
    key = f"{KEY_PREFIX}{random_part}"
    return key, hash_api_key(key), f"{KEY_PREFIX}{random_part[:4]}...{random_part[-4:]}"


def extract_bearer(auth_header: str | None) -> str | None:
    """Legacy getAuthContext: scheme is case-insensitive, token is whatever follows 'bearer ' (trimmed)."""
    if auth_header and auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip()
    return None


def secure_compare(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())


async def _owner_eligible(session: AsyncSession, agent: Agent) -> bool:
    row = (
        await session.execute(
            select(User, Company)
            .join(Company, Company.uuid == User.companyUuid)
            .where(User.uuid == agent.ownerUuid, User.companyUuid == agent.companyUuid)
        )
    ).first()
    if row is None:
        return False
    owner, company = row
    if owner.deletedAt is not None or owner.status != "active":
        return False
    return not (owner.authType == "local" and (not company.localAuthEnabled or company.oidcEnabled))


async def validate_api_key(session: AsyncSession, key: str, *, track_usage: bool = True) -> KeyResult:
    if not key.startswith(KEY_PREFIX):
        return KeyResult(False, "Invalid API key format")
    try:
        found = (
            await session.execute(
                select(ApiKey, Agent)
                .join(Agent, Agent.uuid == ApiKey.agentUuid)
                .where(ApiKey.keyHash == hash_api_key(key))
            )
        ).first()
        if found is None:
            return KeyResult(False, "API key not found")
        api_key, agent = found
        if api_key.revokedAt is not None:
            return KeyResult(False, "API key has been revoked")
        if api_key.expiresAt is not None and api_key.expiresAt < utcnow_ms():
            return KeyResult(False, "API key has expired")
        if agent.ownerUuid and not await _owner_eligible(session, agent):
            return KeyResult(False, "Agent owner is not eligible")
        if track_usage:
            # Best effort, must never fail the request (legacy: fire-and-forget with swallowed errors).
            try:
                async with session.begin_nested():
                    await session.execute(
                        update(ApiKey).where(ApiKey.uuid == api_key.uuid).values(lastUsed=utcnow_ms())
                    )
            except Exception:
                log.debug("lastUsed update failed", exc_info=False)
        expires_ms = int(api_key.expiresAt.replace(tzinfo=UTC).timestamp() * 1000) if api_key.expiresAt else None
        return KeyResult(True, key=ValidatedKey(agent, api_key.uuid, expires_ms))
    except Exception:
        log.error("API key validation error", exc_info=True)
        return KeyResult(False, "Internal validation error")
