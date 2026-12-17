"""OIDC access-token verification. Port of src/lib/oidc-auth.ts.

Differences from legacy, all deliberate and listed in the migration plan (§16.3):
  * the company is looked up from the token's UNVERIFIED `iss` first and the JWKS is fetched only for an issuer an
    administrator configured. Legacy fetched `<iss>/.well-known/jwks.json` for any attacker-chosen issuer before
    checking it against a company (blind SSRF);
  * only asymmetric algorithms are accepted (RS*/ES*), and `exp` is required.
Everything else (access tokens only, `token_use`, company must be OIDC and not local-auth, user matched by `sub`,
managed/deleted/inactive users rejected, failures answer None and are logged without token material) is unchanged.
"""

import asyncio
import base64
import json
import logging
from dataclasses import dataclass
from typing import Any, Protocol

import jwt
from jwt import PyJWKClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.context import UserAuthContext
from app.models.schema import Company, User

log = logging.getLogger("foundry.auth.oidc")

ASYMMETRIC_ALGS = ["RS256", "RS384", "RS512", "ES256", "ES384", "ES512"]


class JwksProvider(Protocol):
    async def signing_key(self, issuer: str, token: str) -> Any:
        """Return the key that verifies `token`, fetched for `issuer`. Raise on any failure."""
        ...


class RemoteJwks:
    """JWKS fetched from `<issuer>/.well-known/jwks.json` (the legacy URL), cached per issuer by PyJWKClient."""

    def __init__(self) -> None:
        self._clients: dict[str, PyJWKClient] = {}

    async def signing_key(self, issuer: str, token: str) -> Any:
        client = self._clients.get(issuer)
        if client is None:
            url = f"{issuer.rstrip('/')}/.well-known/jwks.json"
            client = self._clients[issuer] = PyJWKClient(url, cache_keys=True, timeout=5)
        key = await asyncio.to_thread(client.get_signing_key_from_jwt, token)
        return key.key


def _b64json(part: str) -> dict[str, Any] | None:
    try:
        value = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def is_oidc_token(token: str) -> bool:
    """Routing check only (legacy isOidcToken): a JWT-shaped, non-`fnd_` token with an RS*/ES* header."""
    if token.startswith("fnd_"):
        return False
    parts = token.split(".")
    if len(parts) != 3:
        return False
    header = _b64json(parts[0])
    alg = header.get("alg") if header else None
    return isinstance(alg, str) and alg.startswith(("RS", "ES"))


def unverified_issuer(token: str) -> str | None:
    parts = token.split(".")
    if len(parts) != 3:
        return None
    payload = _b64json(parts[1])
    iss = payload.get("iss") if payload else None
    return iss if isinstance(iss, str) and iss else None


@dataclass(frozen=True)
class VerifiedOidcToken:
    company: Company
    issuer: str
    claims: dict[str, Any]


async def verify_oidc_claims(
    session: AsyncSession, jwks: JwksProvider, token: str, *, leeway_s: int = 0
) -> VerifiedOidcToken | None:
    """Signature, issuer, expiry (± leeway), `token_use` and company eligibility. Never raises."""
    try:
        issuer = unverified_issuer(token)
        if issuer is None:
            return None
        company = (
            await session.execute(
                select(Company)
                .where(Company.oidcEnabled.is_(True), Company.oidcIssuer == issuer)
                .order_by(Company.id)
                .limit(1)
            )
        ).scalar_one_or_none()
        if company is None or company.localAuthEnabled:
            return None
        key = await jwks.signing_key(issuer, token)
        claims = jwt.decode(
            token,
            key,
            algorithms=ASYMMETRIC_ALGS,
            issuer=issuer,
            leeway=leeway_s,
            options={"require": ["exp", "sub"], "verify_aud": False},
        )
        if claims.get("token_use") not in (None, "access"):
            return None
        return VerifiedOidcToken(company=company, issuer=issuer, claims=claims)
    except Exception as exc:
        log.error("OIDC token verification failed: %s", type(exc).__name__)
        return None


async def verify_oidc_access_token(session: AsyncSession, jwks: JwksProvider, token: str) -> UserAuthContext | None:
    verified = await verify_oidc_claims(session, jwks, token)
    if verified is None:
        return None
    sub = verified.claims["sub"]
    if not isinstance(sub, str):
        return None
    user = (
        await session.execute(select(User).where(User.companyUuid == verified.company.uuid, User.oidcSub == sub))
    ).scalar_one_or_none()
    if user is None or user.authType == "local" or user.deletedAt is not None or user.status != "active":
        return None
    email = user.email or verified.claims.get("email")
    name = user.name or verified.claims.get("name")
    return UserAuthContext(
        company_uuid=verified.company.uuid,
        actor_uuid=user.uuid,
        email=email if isinstance(email, str) else None,
        name=name if isinstance(name, str) else None,
    )
