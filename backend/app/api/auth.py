"""/api/auth/* routes for local accounts. Port of src/app/api/auth/{local/login,local/accept,logout,me,check-default}.

Contract details pinned by the legacy goldens:
  * local/login: any body-shape failure is 401 "Invalid credentials" (NOT 422); malformed JSON is 400;
  * the throttle runs after body validation and before any credential work;
  * login sets `user_session` and clears every SSO cookie so a stale SSO session cannot override the chosen account;
  * local/accept never creates a session and answers with no-store / no-referrer headers;
  * logout is `{"success": true}` (no data) and clears all auth cookies.
"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select

from app.auth.context import AuthContext, UserAuthContext
from app.auth.cookies import clear_session_cookie, set_session_cookie
from app.auth.dependencies import SessionDep, get_auth_context
from app.auth.throttle import AuthThrottle
from app.auth.tokens import (
    ACCESS_TOKEN_EXPIRY_S,
    LEGACY_REFRESH_COOKIE,
    USER_COOKIE,
    UserSessionPayload,
    create_user_access_token,
)
from app.config import Settings
from app.core.request import UUID_RE, js_len, js_trim, parse_json_body
from app.core.response import errors, success
from app.models.schema import Company, User
from app.services.local_auth import accept_local_credential, verify_local_login_credentials

router = APIRouter(prefix="/auth")

SSO_COOKIES = ("oidc_access_token", "oidc_refresh_token", "oidc_client_id", "oidc_issuer")


def _settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def _throttle(request: Request) -> AuthThrottle:
    t: AuthThrottle | None = getattr(request.app.state, "throttle", None)
    if t is None:  # app built without lifespan (tests): per-process in-memory limits
        t = request.app.state.throttle = AuthThrottle(None)
    return t


def _parse_login(body: Any) -> tuple[str, str, str] | None:
    """zod: z.object({companyUuid: uuid, identifier: string 1..254, password: string <=256}).strict()"""
    if not isinstance(body, dict) or set(body) != {"companyUuid", "identifier", "password"}:
        return None
    c, i, p = body["companyUuid"], body["identifier"], body["password"]
    if not (isinstance(c, str) and isinstance(i, str) and isinstance(p, str)):
        return None
    if not UUID_RE.match(c) or not 1 <= js_len(i) <= 254 or js_len(p) > 256:
        return None
    return c, i, p


@router.post("/local/login")
async def local_login(request: Request, session: SessionDep) -> JSONResponse:
    settings = _settings(request)
    parsed = _parse_login(await parse_json_body(request))
    if parsed is None:
        return errors.unauthorized("Invalid credentials")
    company_uuid, identifier, password = parsed
    await _throttle(request).check(request, settings, "login", f"{company_uuid}:{js_trim(identifier).lower()}")
    account = await verify_local_login_credentials(session, company_uuid, identifier, password)
    if account is None:
        return errors.unauthorized("Invalid credentials")
    secret = settings.NEXTAUTH_SECRET.get_secret_value() if settings.NEXTAUTH_SECRET else None
    token = create_user_access_token(
        UserSessionPayload(
            userUuid=account.uuid,
            companyUuid=account.company_uuid,
            email=account.email,
            name=account.name,
            oidcSub=f"local_{account.uuid}",
            authType="local",
            sessionVersion=account.session_version,
        ),
        secret,
    )
    response = success(
        {
            "user": {
                "uuid": account.uuid,
                "companyUuid": account.company_uuid,
                "email": account.email,
                "name": account.name,
                "workspaceAdmin": account.workspace_admin,
            }
        }
    )
    set_session_cookie(response, settings, USER_COOKIE, token, ACCESS_TOKEN_EXPIRY_S)
    for name in SSO_COOKIES:
        clear_session_cookie(response, settings, name)
    return response


@router.post("/local/accept")
async def local_accept(request: Request, session: SessionDep) -> JSONResponse:
    body = await parse_json_body(request)
    token = body["token"] if isinstance(body, dict) and isinstance(body.get("token"), str) else "invalid"
    await _throttle(request).check(request, _settings(request), "accept", token)
    await accept_local_credential(session, body)
    response = success({"accepted": True})
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@router.post("/logout")
async def logout(request: Request) -> JSONResponse:
    settings = _settings(request)
    response = JSONResponse({"success": True})
    for name in (*SSO_COOKIES, USER_COOKIE, LEGACY_REFRESH_COOKIE):
        clear_session_cookie(response, settings, name)
    return response


@router.get("/me")
async def me(session: SessionDep, auth: Annotated[AuthContext | None, Depends(get_auth_context)]) -> JSONResponse:
    if not isinstance(auth, UserAuthContext):
        return errors.unauthorized()
    row = (
        await session.execute(
            select(User, Company)
            .join(Company, Company.uuid == User.companyUuid)
            .where(User.uuid == auth.actor_uuid, User.companyUuid == auth.company_uuid)
        )
    ).first()
    if row is None:
        return errors.unauthorized()
    user, company = row
    return success(
        {
            "user": {
                "uuid": user.uuid,
                "email": user.email,
                "name": user.name,
                "avatarSeed": user.avatarSeed,
                "authType": user.authType,
                "workspaceAdmin": user.authType == "local" and bool(user.workspaceAdmin),
            },
            "company": {"uuid": company.uuid, "name": company.name, "localAuthEnabled": company.localAuthEnabled},
        }
    )


@router.get("/check-default")
async def check_default(request: Request) -> JSONResponse:
    s = _settings(request)
    enabled = bool(s.DEFAULT_USER and s.DEFAULT_PASSWORD and s.DEFAULT_PASSWORD.get_secret_value())
    default_email = (s.DEFAULT_USER or "").strip().lower() or None
    admin_email = (s.SUPER_ADMIN_EMAIL or "").lower()
    collision = enabled and default_email is not None and bool(admin_email) and default_email == admin_email
    return success({"enabled": enabled, "superAdminCollision": collision})
