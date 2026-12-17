"""Resolve a verified session token against CURRENT account state. Port of resolveUserSession /
getUserSessionFromRequest in src/lib/user-session.ts.

A valid signature is not enough: the account must still exist, be active, and match the token's auth mode, so
suspending a user, deleting them, flipping the company auth mode or bumping `sessionVersion` revokes live sessions.
"""

import re

from fastapi import Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.context import UserAuthContext
from app.auth.tokens import USER_COOKIE, UserSessionPayload, verify_access_token
from app.models.schema import Company, User

_BEARER = re.compile(r"^Bearer\s+(.+)$", re.IGNORECASE)


async def resolve_user_session(session: AsyncSession, payload: UserSessionPayload) -> UserAuthContext | None:
    row = (
        await session.execute(
            select(User, Company)
            .join(Company, Company.uuid == User.companyUuid)
            .where(User.uuid == payload.userUuid, User.companyUuid == payload.companyUuid)
        )
    ).first()
    if row is None:
        return None
    user, company = row
    if user.deletedAt is not None or user.status != "active":
        return None
    local = user.authType == "local"
    if local:
        if (
            not company.localAuthEnabled
            or company.oidcEnabled
            or payload.authType != "local"
            or not isinstance(payload.sessionVersion, int)
            or isinstance(payload.sessionVersion, bool)
            or payload.sessionVersion != user.sessionVersion
        ):
            return None
    elif payload.authType == "local" or company.localAuthEnabled:
        return None
    return UserAuthContext(
        company_uuid=user.companyUuid,
        actor_uuid=user.uuid,
        email=user.email,
        name=user.name,
        auth_type="local" if local else "oidc",
        workspace_admin=local and bool(user.workspaceAdmin),
        local_auth_enabled=bool(company.localAuthEnabled),
    )


async def get_user_session_from_request(
    request: Request, session: AsyncSession, secret: str | None
) -> UserAuthContext | None:
    # 1. Bearer JWT first. A bearer that verifies is authoritative: if the account is ineligible we do NOT fall
    #    back to the cookie (legacy behaviour).
    m = _BEARER.match(request.headers.get("authorization") or "")
    if m:
        payload = verify_access_token(m.group(1), secret)
        if payload:
            return await resolve_user_session(session, payload)
    # 2. Cookie
    cookie = request.cookies.get(USER_COOKIE)
    if not cookie:
        return None
    payload = verify_access_token(cookie, secret)
    return await resolve_user_session(session, payload) if payload else None
