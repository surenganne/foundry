"""Foundry session JWTs. Port of src/lib/user-session.ts + src/lib/super-admin.ts (token parts).

Wire-compatible with the legacy `jose` tokens: HS256, signed with NEXTAUTH_SECRET (UTF-8 bytes), claims as below.
Compatibility matters: users hold live cookies when the backend is swapped, and rollback must keep them valid.

Verification FAILS CLOSED: a bad signature, expiry, wrong shape, or an unset secret all return None (=> 401).
"""

import time
from dataclasses import asdict, dataclass
from typing import Any, Literal

import jwt

ACCESS_TOKEN_EXPIRY_S = 60 * 60  # "1h"
ADMIN_TOKEN_EXPIRY_S = 24 * 60 * 60  # "24h"
USER_COOKIE = "user_session"
LEGACY_REFRESH_COOKIE = "user_refresh"  # only ever cleared (its producer was deleted in legacy)
ADMIN_COOKIE = "admin_session"
# jose accepts any HMAC alg for a symmetric key; "none" and asymmetric algs must stay rejected.
_ALGS = ["HS256", "HS384", "HS512"]


@dataclass
class UserSessionPayload:
    userUuid: str
    companyUuid: str
    email: str | None
    oidcSub: str | None
    name: str | None = None
    authType: Literal["local", "oidc"] | None = None
    sessionVersion: int | None = None
    oidcAccessToken: str | None = None
    oidcRefreshToken: str | None = None
    oidcExpiresAt: int | None = None


def _key(secret: str | None) -> bytes:
    if not secret:
        raise RuntimeError("NEXTAUTH_SECRET is not set")
    return secret.encode()


def create_user_access_token(
    payload: UserSessionPayload, secret: str | None, expires_in_s: int = ACCESS_TOKEN_EXPIRY_S
) -> str:
    now = int(time.time())
    # JS drops undefined fields when serialising; mirror that by dropping None.
    claims: dict[str, Any] = {k: v for k, v in asdict(payload).items() if v is not None}
    claims.update(type="user", tokenType="access", iat=now, exp=now + expires_in_s)
    return jwt.encode(claims, _key(secret), algorithm="HS256")


def _decode(token: str, secret: str | None) -> dict[str, Any] | None:
    try:
        decoded: dict[str, Any] = jwt.decode(token, _key(secret), algorithms=_ALGS, options={"verify_aud": False})
        return decoded
    except Exception:  # bad signature / expired / malformed / missing secret — all fail closed
        return None


def verify_access_token(token: str, secret: str | None) -> UserSessionPayload | None:
    c = _decode(token, secret)
    if (
        c is None
        or c.get("type") != "user"
        or c.get("tokenType") != "access"
        or not isinstance(c.get("userUuid"), str)
        or not isinstance(c.get("companyUuid"), str)
    ):
        return None
    return UserSessionPayload(
        userUuid=c["userUuid"],
        companyUuid=c["companyUuid"],
        email=c.get("email"),
        name=c.get("name"),
        oidcSub=c.get("oidcSub"),
        authType=c.get("authType"),
        sessionVersion=c.get("sessionVersion"),
        oidcAccessToken=c.get("oidcAccessToken"),
        oidcRefreshToken=c.get("oidcRefreshToken"),
        oidcExpiresAt=c.get("oidcExpiresAt"),
    )


def create_admin_token(email: str | None, secret: str | None) -> str:
    if not email:
        raise RuntimeError("SUPER_ADMIN_EMAIL is not set")
    now = int(time.time())
    claims = {"type": "super_admin", "email": email, "iat": now, "exp": now + ADMIN_TOKEN_EXPIRY_S}
    return jwt.encode(claims, _key(secret), algorithm="HS256")


def verify_admin_token(token: str, secret: str | None) -> str | None:
    """Returns the admin email, or None."""
    c = _decode(token, secret)
    if c is not None and c.get("type") == "super_admin" and isinstance(c.get("email"), str):
        return str(c["email"])
    return None
