"""FastAPI auth dependencies. Port of src/lib/auth.ts (requireAuth / requireUser / requireAgentPermission / …).

Resolution order (legacy getAuthContext): `fnd_` API key -> OIDC bearer -> Foundry JWT (bearer, then user_session
cookie) -> `oidc_access_token` cookie. SuperAdmin is never resolved here (see get_super_admin).
"""

from collections.abc import AsyncIterator, Callable, Coroutine
from typing import Annotated, Any

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.api_key import KEY_PREFIX, extract_bearer, validate_api_key
from app.auth.context import AgentAuthContext, AuthContext, SuperAdminAuthContext, UserAuthContext
from app.auth.oidc import JwksProvider, RemoteJwks, is_oidc_token, verify_oidc_access_token
from app.auth.permissions import compute_effective_permissions
from app.auth.tokens import ADMIN_COOKIE, verify_admin_token
from app.auth.user_session import get_user_session_from_request
from app.config import Settings
from app.core.errors import ApiError
from app.core.response import ErrorCode


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    db = request.app.state.db
    if db is None:
        raise ApiError(ErrorCode.DATABASE_ERROR, "Database not configured", 500)
    async with db.sessions() as session:
        try:
            yield session
            await session.commit()
        except BaseException:
            await session.rollback()
            raise


SessionDep = Annotated[AsyncSession, Depends(get_session)]


async def resolve_auth(request: Request, session: AsyncSession, *, track_usage: bool = True) -> AuthContext | None:
    token = extract_bearer(request.headers.get("authorization"))
    if token and token.startswith(KEY_PREFIX):
        result = await validate_api_key(session, token, track_usage=track_usage)
        if result.valid and result.key is not None:
            agent = result.key.agent
            return AgentAuthContext(
                company_uuid=agent.companyUuid,
                actor_uuid=agent.uuid,
                agent_name=agent.name,
                roles=list(agent.roles or []),
                permissions=compute_effective_permissions(agent.roles, agent.permissions),
                owner_uuid=agent.ownerUuid,
            )
    jwks = get_jwks(request)
    if token and is_oidc_token(token):
        oidc = await verify_oidc_access_token(session, jwks, token)
        if oidc is not None:
            return oidc
    # Foundry JWT: bearer first, then the user_session cookie. SuperAdmin is deliberately NOT resolved here (legacy
    # getAuthContext never returns it); see get_super_admin / require_super_admin.
    user = await get_user_session_from_request(request, session, _secret(request))
    if user is not None:
        return user
    cookie = request.cookies.get("oidc_access_token")
    if cookie and is_oidc_token(cookie):
        return await verify_oidc_access_token(session, jwks, cookie)
    return None


def get_jwks(request: Request) -> JwksProvider:
    jwks: JwksProvider | None = getattr(request.app.state, "jwks", None)
    if jwks is None:
        jwks = request.app.state.jwks = RemoteJwks()
    return jwks


def _settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def _secret(request: Request) -> str | None:
    s = _settings(request).NEXTAUTH_SECRET
    return s.get_secret_value() if s else None


def get_super_admin(request: Request) -> SuperAdminAuthContext | None:
    token = request.cookies.get(ADMIN_COOKIE)
    email = verify_admin_token(token, _secret(request)) if token else None
    return SuperAdminAuthContext(email=email) if email else None


async def require_super_admin(request: Request) -> SuperAdminAuthContext:
    admin = get_super_admin(request)
    if admin is None:
        raise ApiError(ErrorCode.UNAUTHORIZED, "Super Admin authentication required", 401)
    return admin


async def get_auth_context(request: Request, session: SessionDep) -> AuthContext | None:
    return await resolve_auth(request, session)


async def require_auth(auth: Annotated[AuthContext | None, Depends(get_auth_context)]) -> AuthContext:
    if auth is None:
        raise ApiError(ErrorCode.UNAUTHORIZED, "Authentication required", 401)
    return auth


async def require_user(auth: Annotated[AuthContext, Depends(require_auth)]) -> UserAuthContext:
    if not isinstance(auth, UserAuthContext):
        raise ApiError(ErrorCode.FORBIDDEN, "This operation requires user authentication", 403)
    return auth


def check_agent_permission(auth: AuthContext, permission: str) -> None:
    """Routes serving humans AND agents: users/super_admins pass, agents must hold the bit (403 otherwise)."""
    if isinstance(auth, AgentAuthContext) and permission not in auth.permissions:
        raise ApiError(ErrorCode.FORBIDDEN, f"Missing permission: {permission}", 403)


def require_agent_permission(
    permission: str,
) -> Callable[..., Coroutine[Any, Any, AgentAuthContext | SuperAdminAuthContext]]:
    async def dep(request: Request, session: SessionDep) -> AgentAuthContext | SuperAdminAuthContext:
        # SuperAdmin cookie wins and bypasses permission bits (legacy requireAgentPermission).
        admin = get_super_admin(request)
        if admin is not None:
            return admin
        auth = await require_auth(await get_auth_context(request, session))
        if not isinstance(auth, AgentAuthContext):
            raise ApiError(ErrorCode.FORBIDDEN, "This operation requires agent authentication", 403)
        if permission not in auth.permissions:
            raise ApiError(ErrorCode.FORBIDDEN, f"Missing permission: {permission}", 403)
        return auth

    return dep
