"""Identity routes. Port of src/app/api/{session,users/me/name,users/me/avatar,admin/login,admin/session}/route.ts.

Legacy-pinned details:
  * GET /api/session: unknown user -> 401 `{"success":false,"error":{"message":"User not found"}}` (NO code field) and
    the session cookies are cleared; DELETE clears `user_session` + the legacy `user_refresh`;
  * PATCH users/me/*: 401 -> 403 (agents) -> 403 untrusted Origin -> 400 invalid JSON -> 400 shape, in that order;
  * admin/login: DEVIATION S-5 - throttled like the other password logins (legacy had no throttle on the Super Admin
    password); bcrypt truncates at 72 bytes (bcryptjs does silently, python-bcrypt raises), so we truncate too.
"""

import logging
from typing import Annotated, Any

import bcrypt
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select

from app.auth.context import AuthContext, UserAuthContext
from app.auth.cookies import clear_session_cookie, set_session_cookie
from app.auth.dependencies import SessionDep, get_auth_context, get_super_admin
from app.auth.throttle import AuthThrottle
from app.auth.tokens import ADMIN_COOKIE, ADMIN_TOKEN_EXPIRY_S, LEGACY_REFRESH_COOKIE, USER_COOKIE, create_admin_token
from app.config import Settings
from app.core.request import UUID_RE, has_trusted_origin, js_trim, parse_json_body
from app.core.response import errors, success
from app.models.schema import Company, User
from app.services.user_profile import parse_display_name, update_user_avatar, update_user_name

router = APIRouter()
log = logging.getLogger("foundry.identity")

AuthDep = Annotated[AuthContext | None, Depends(get_auth_context)]


def _settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def _throttle(request: Request) -> AuthThrottle:
    t: AuthThrottle | None = getattr(request.app.state, "throttle", None)
    if t is None:
        t = request.app.state.throttle = AuthThrottle(None)
    return t


# ---- /api/session -------------------------------------------------------------
def _clear_user_cookies(response: JSONResponse, settings: Settings) -> None:
    clear_session_cookie(response, settings, USER_COOKIE)
    clear_session_cookie(response, settings, LEGACY_REFRESH_COOKIE)


@router.get("/session")
async def get_session_probe(request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    if not isinstance(auth, UserAuthContext):
        return errors.unauthorized("No active session")
    row = (
        await session.execute(
            select(User, Company).join(Company, Company.uuid == User.companyUuid).where(User.uuid == auth.actor_uuid)
        )
    ).first()
    if row is None:
        response = JSONResponse({"success": False, "error": {"message": "User not found"}}, status_code=401)
        _clear_user_cookies(response, _settings(request))
        return response
    user, company = row
    return success(
        {
            "user": {"uuid": user.uuid, "email": user.email, "name": user.name, "avatarSeed": user.avatarSeed},
            "company": {"uuid": company.uuid, "name": company.name},
        }
    )


@router.delete("/session")
async def delete_session(request: Request) -> JSONResponse:
    response = success({"message": "Logged out"})
    _clear_user_cookies(response, _settings(request))
    return response


# ---- /api/users/me/{name,avatar} ---------------------------------------------
async def _guard_self_service(request: Request, auth: AuthContext | None, what: str) -> UserAuthContext | JSONResponse:
    if auth is None:
        return errors.unauthorized()
    if not isinstance(auth, UserAuthContext):
        return errors.forbidden(f"Only users can update their {what}")
    if not has_trusted_origin(request, _settings(request).NEXTAUTH_URL):
        return errors.forbidden("A trusted Origin is required")
    return auth


async def _json_or_400(request: Request) -> Any | JSONResponse:
    try:
        return await parse_json_body(request)
    except Exception:
        return errors.bad_request("Invalid JSON")


@router.patch("/users/me/name")
async def patch_name(request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    guard = await _guard_self_service(request, auth, "display name")
    if isinstance(guard, JSONResponse):
        return guard
    body = await _json_or_400(request)
    if isinstance(body, JSONResponse):
        return body
    if not isinstance(body, dict) or set(body) != {"name"} or parse_display_name(body["name"]) is None:
        return errors.bad_request("Expected only a valid display name")
    return success({"user": await update_user_name(session, guard, body["name"])})


@router.patch("/users/me/avatar")
async def patch_avatar(request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    guard = await _guard_self_service(request, auth, "avatar")
    if isinstance(guard, JSONResponse):
        return guard
    body = await _json_or_400(request)
    if isinstance(body, JSONResponse):
        return body
    seed = body.get("avatarSeed") if isinstance(body, dict) else None
    if (
        not isinstance(body, dict)
        or set(body) != {"avatarSeed"}
        or not isinstance(seed, str)
        or not UUID_RE.match(seed)
    ):
        return errors.bad_request("Expected only a valid avatarSeed UUID")
    return success({"user": await update_user_avatar(session, guard, seed)})


# ---- /api/admin/{login,session} ----------------------------------------------
def _verify_admin_password(settings: Settings, password: str) -> bool:
    stored = settings.SUPER_ADMIN_PASSWORD_HASH
    if stored is None or not stored.get_secret_value():
        log.error("SUPER_ADMIN_PASSWORD_HASH is not set")
        return False
    try:
        return bcrypt.checkpw(password.encode()[:72], stored.get_secret_value().encode())
    except ValueError:
        log.error("Password verification error")
        return False


@router.post("/admin/login")
async def admin_login(request: Request) -> JSONResponse:
    s = _settings(request)
    body = await parse_json_body(request)
    body = body if isinstance(body, dict) else {}
    raw_email, password = body.get("email"), body.get("password")
    if not raw_email or not isinstance(raw_email, str):
        return errors.validation_error({"email": "Email is required"})
    if not password or not isinstance(password, str):
        return errors.validation_error({"password": "Password is required"})
    email = js_trim(raw_email).lower()
    await _throttle(request).check(request, s, "login", f"admin:{email}")
    admin_email = (s.SUPER_ADMIN_EMAIL or "").lower()
    if not admin_email or email != admin_email:
        return errors.unauthorized("Invalid credentials")
    if not _verify_admin_password(s, password):
        return errors.unauthorized("Invalid credentials")
    secret = s.NEXTAUTH_SECRET.get_secret_value() if s.NEXTAUTH_SECRET else None
    token = create_admin_token(s.SUPER_ADMIN_EMAIL, secret)
    response = success({"email": email, "redirectTo": "/admin"})
    set_session_cookie(response, s, ADMIN_COOKIE, token, ADMIN_TOKEN_EXPIRY_S)
    return response


@router.get("/admin/session")
async def admin_session_get(request: Request) -> JSONResponse:
    admin = get_super_admin(request)
    if admin is None:
        return errors.unauthorized("Not authenticated")
    return success({"authenticated": True, "email": admin.email})


@router.delete("/admin/session")
async def admin_session_delete(request: Request) -> JSONResponse:
    response = success({"message": "Logged out successfully", "redirectTo": "/login"})
    clear_session_cookie(response, _settings(request), ADMIN_COOKIE)
    return response
