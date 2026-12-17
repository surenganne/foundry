"""/api/auth/* routes for SSO and default auth. Port of src/app/api/auth/{identify,company-oidc,callback,sync-token,
default-login}.

Contract details (legacy-pinned unless marked DEVIATION, see plan §16.3):
  * identify: throttled (30/min) BEFORE shape validation; every outcome is 200 except the legacy e-mail-shape 422s;
  * company-oidc: needs `uuid` AND `email`, and the company must be one of that e-mail's candidates (no UUID->config
    enumeration);
  * callback: DEVIATION S-1 - the access token is verified (signature, issuer = the company's issuer) and its `sub`
    must equal the body `oidcSub`; legacy trusted the body outright;
  * sync-token: the stale access token only IDENTIFIES the company; client_id / issuer cookies come from the DB;
  * default-login: DEVIATION S-2 - throttled like local login and compared in constant time.
"""

import hashlib
import hmac
import logging
import re
import time
from typing import Any
from urllib.parse import urlsplit

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select

from app.auth.cookies import REFRESH_TOKEN_COOKIE_MAX_AGE, set_session_cookie
from app.auth.dependencies import SessionDep, get_jwks
from app.auth.oidc import verify_oidc_claims
from app.auth.throttle import AuthThrottle
from app.auth.tokens import USER_COOKIE, UserSessionPayload, create_user_access_token
from app.config import Settings
from app.core.request import js_len, js_trim, parse_json_body
from app.core.response import errors, success
from app.models.schema import Company, User
from app.services.oidc_login import (
    CandidateCompany,
    candidate_companies_for_email,
    find_or_create_default_user,
    find_or_create_user_by_oidc,
)

router = APIRouter(prefix="/auth")
log = logging.getLogger("foundry.auth.sso")

_EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
DEFAULT_SESSION_S = 365 * 24 * 60 * 60
_NOT_FOUND = {"type": "not_found", "message": "No organization found for this identifier"}


def _settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def _throttle(request: Request) -> AuthThrottle:
    t: AuthThrottle | None = getattr(request.app.state, "throttle", None)
    if t is None:
        t = request.app.state.throttle = AuthThrottle(None)
    return t


def _fingerprint(token: str | None) -> str | None:
    """Same 8-hex SHA-256 prefix the legacy diagnostics log: traceable identity, never token material."""
    return hashlib.sha256(token.encode()).hexdigest()[:8] if token else None


def _default_email(s: Settings) -> str | None:
    return (s.DEFAULT_USER or "").strip().lower() or None


def _default_enabled(s: Settings) -> bool:
    return bool(s.DEFAULT_USER and s.DEFAULT_PASSWORD and s.DEFAULT_PASSWORD.get_secret_value())


def _oidc_company(c: CandidateCompany) -> dict[str, Any]:
    return {"uuid": c.uuid, "name": c.name, "oidcIssuer": c.oidcIssuer, "oidcClientId": c.oidcClientId}


def _issuer_host(issuer: str) -> str:
    try:
        return urlsplit(issuer).netloc or issuer
    except ValueError:
        return issuer


@router.post("/identify")
async def identify(request: Request, session: SessionDep) -> JSONResponse:
    s = _settings(request)
    body = await parse_json_body(request)
    body = body if isinstance(body, dict) else {}
    raw = body.get("identifier", body.get("email"))
    email = js_trim(raw).lower() if isinstance(raw, str) else ""
    await _throttle(request).check(request, s, "identify", email)
    if "identifier" not in body:
        if not body.get("email") or not isinstance(body.get("email"), str):
            return errors.validation_error({"email": "Email is required"})
        if not _EMAIL_RE.match(email):
            return errors.validation_error({"email": "Invalid email format"})
    if not email or js_len(email) > 254 or re.search(r"\s", email):
        return success(_NOT_FOUND)
    is_email = bool(_EMAIL_RE.match(email))
    admin_email = (s.SUPER_ADMIN_EMAIL or "").lower()
    is_super_admin = is_email and bool(admin_email) and email == admin_email
    is_default = is_email and _default_enabled(s) and email == _default_email(s)
    candidates = await candidate_companies_for_email(session, email) if is_email else []
    local_rows = (
        await session.execute(
            select(Company.uuid, Company.name)
            .join(User, User.companyUuid == Company.uuid)
            .where(
                User.authType == "local",
                User.deletedAt.is_(None),
                User.status != "deleted",
                (User.localEmail == email) if "@" in email else (User.username == email),
                Company.localAuthEnabled.is_(True),
                Company.oidcEnabled.is_(False),
            )
            .order_by(User.companyUuid)
        )
    ).all()
    local: dict[str, dict[str, str]] = {}
    for uuid, name in local_rows:
        local.setdefault(uuid, {"uuid": uuid, "name": name})
    roles: list[dict[str, Any]] = []
    if is_super_admin:
        roles.append({"kind": "super_admin"})
    if is_default:
        roles.append({"kind": "default_auth"})
    roles.extend({"kind": "oidc", "company": _oidc_company(c)} for c in candidates)
    roles.extend({"kind": "local", "company": c} for c in local.values())
    if not roles:
        return success(_NOT_FOUND)
    if len(roles) == 1:
        only = roles[0]
        if only["kind"] in ("super_admin", "default_auth"):
            return success({"type": only["kind"]})
        return success({"type": only["kind"], "company": only["company"]})
    if not is_super_admin and not is_default and not local:
        return success(
            {
                "type": "oidc_multi_match",
                "candidates": [
                    {"uuid": c.uuid, "name": c.name, "oidcIssuerHost": _issuer_host(c.oidcIssuer)} for c in candidates
                ],
            }
        )
    return success({"type": "multi_role", "roles": roles})


@router.get("/company-oidc")
async def company_oidc(request: Request, session: SessionDep) -> JSONResponse:
    uuid = request.query_params.get("uuid")
    email = request.query_params.get("email")
    if not uuid or not email:
        details = {}
        if not uuid:
            details["uuid"] = "uuid is required"
        if not email:
            details["email"] = "email is required"
        return errors.validation_error(details)
    company = next((c for c in await candidate_companies_for_email(session, email) if c.uuid == uuid), None)
    if company is None:
        return errors.not_found("Company")
    return success(_oidc_company(company))


def _str(body: dict[str, Any], key: str) -> str | None:
    v = body.get(key)
    return v if isinstance(v, str) and v else None


@router.post("/callback")
async def callback(request: Request, session: SessionDep) -> JSONResponse:
    s = _settings(request)
    body = await parse_json_body(request)
    body = body if isinstance(body, dict) else {}
    company_uuid, sub, email = _str(body, "companyUuid"), _str(body, "oidcSub"), _str(body, "email")
    if not company_uuid or not sub or not email:
        return errors.bad_request("Missing required fields: companyUuid, oidcSub, email")
    company = (await session.execute(select(Company).where(Company.uuid == company_uuid))).scalar_one_or_none()
    if company is None:
        return errors.not_found("Company not found")
    if not company.oidcEnabled or company.localAuthEnabled:
        return errors.bad_request("OIDC is not enabled for this company")
    access_token = _str(body, "accessToken")
    verified = await verify_oidc_claims(session, get_jwks(request), access_token) if access_token else None
    if access_token is None or verified is None:
        return errors.unauthorized("Invalid access token")
    if verified.company.uuid != company.uuid or verified.claims.get("sub") != sub:
        return errors.unauthorized("Invalid access token")
    name = body.get("name")
    user = await find_or_create_user_by_oidc(session, company.uuid, sub, email, name if isinstance(name, str) else None)
    response = success(
        {
            "user": {"uuid": user.uuid, "email": user.email, "name": user.name},
            "company": {"uuid": company.uuid, "name": company.name},
        }
    )
    exp = verified.claims["exp"]
    max_age = max(int(exp) - int(time.time()) + 60, 0) if isinstance(exp, int | float) else 3600
    set_session_cookie(response, s, "oidc_access_token", access_token, max_age)
    refresh = _str(body, "refreshToken")
    if refresh:
        set_session_cookie(response, s, "oidc_refresh_token", refresh, REFRESH_TOKEN_COOKIE_MAX_AGE)
    if company.oidcClientId:
        set_session_cookie(response, s, "oidc_client_id", company.oidcClientId, REFRESH_TOKEN_COOKIE_MAX_AGE)
    if company.oidcIssuer:
        set_session_cookie(response, s, "oidc_issuer", company.oidcIssuer, REFRESH_TOKEN_COOKIE_MAX_AGE)
    log.info("OIDC login tokens issued rtFp=%s userUuid=%s", _fingerprint(refresh), user.uuid)
    return response


@router.post("/sync-token")
async def sync_token(request: Request, session: SessionDep) -> JSONResponse:
    s = _settings(request)
    body = await parse_json_body(request)
    body = body if isinstance(body, dict) else {}
    access, refresh = _str(body, "accessToken"), _str(body, "refreshToken")
    if not access:
        return errors.bad_request("Missing required field: accessToken")
    if not refresh:
        return errors.bad_request("Missing required field: refreshToken")
    verified = await verify_oidc_claims(session, get_jwks(request), access, leeway_s=REFRESH_TOKEN_COOKIE_MAX_AGE)
    if verified is None:
        return errors.unauthorized("Invalid access token")
    if not verified.company.oidcClientId:
        return errors.bad_request("Company has no OIDC client configured")
    response = success({"recovered": True})
    set_session_cookie(response, s, "oidc_refresh_token", refresh, REFRESH_TOKEN_COOKIE_MAX_AGE)
    set_session_cookie(response, s, "oidc_client_id", verified.company.oidcClientId, REFRESH_TOKEN_COOKIE_MAX_AGE)
    set_session_cookie(response, s, "oidc_issuer", verified.issuer, REFRESH_TOKEN_COOKIE_MAX_AGE)
    log.info(
        "Session recovery: incomingRtFp=%s cookieRtFp=%s",
        _fingerprint(refresh),
        _fingerprint(request.cookies.get("oidc_refresh_token")),
    )
    return response


@router.post("/default-login")
async def default_login(request: Request, session: SessionDep) -> JSONResponse:
    s = _settings(request)
    if not _default_enabled(s):
        return errors.bad_request("Default auth is not enabled")
    body = await parse_json_body(request)
    body = body if isinstance(body, dict) else {}
    raw_email, password = body.get("email"), body.get("password")
    if not raw_email or not isinstance(raw_email, str):
        return errors.validation_error({"email": "Email is required"})
    if not password or not isinstance(password, str):
        return errors.validation_error({"password": "Password is required"})
    email = js_trim(raw_email).lower()
    await _throttle(request).check(request, s, "login", f"default:{email}")
    expected = s.DEFAULT_PASSWORD.get_secret_value() if s.DEFAULT_PASSWORD else ""
    # compare_digest on bytes: constant time, and tolerant of non-ASCII input
    password_ok = hmac.compare_digest(password.encode(), expected.encode())
    if email != _default_email(s) or not password_ok:
        return errors.unauthorized("Invalid credentials")
    user, company = await find_or_create_default_user(session, email)
    secret = s.NEXTAUTH_SECRET.get_secret_value() if s.NEXTAUTH_SECRET else None
    token = create_user_access_token(
        UserSessionPayload(
            userUuid=user.uuid,
            companyUuid=user.companyUuid,
            email=user.email or email,
            name=user.name,
            oidcSub=user.oidcSub,
        ),
        secret,
        DEFAULT_SESSION_S,
    )
    response = success(
        {
            "user": {
                "uuid": user.uuid,
                "email": user.email,
                "name": user.name,
                "companyUuid": user.companyUuid,
                "companyName": company.name,
            },
            "redirectTo": "/",
        }
    )
    set_session_cookie(response, s, USER_COOKIE, token, DEFAULT_SESSION_S)
    return response
