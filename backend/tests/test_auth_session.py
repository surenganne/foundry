"""Auth slice 2: session JWTs (wire-compatible with legacy jose), cookies, account-state resolution, SuperAdmin.

Pure tests run anywhere; DB tests need FOUNDRY_TEST_DATABASE_URL.
"""

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Annotated

import httpx
import jwt
import pytest
from fastapi import Depends, FastAPI, Response
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.auth.api_key import generate_api_key
from app.auth.context import AuthContext, SuperAdminAuthContext, UserAuthContext
from app.auth.cookies import clear_session_cookie, set_session_cookie
from app.auth.dependencies import require_agent_permission, require_auth, require_super_admin, require_user
from app.auth.tokens import (
    ADMIN_COOKIE,
    USER_COOKIE,
    UserSessionPayload,
    create_admin_token,
    create_user_access_token,
    verify_access_token,
    verify_admin_token,
)
from app.auth.user_session import resolve_user_session
from app.config import Settings
from app.core.response import success
from app.models.hooks import utcnow_ms
from app.models.schema import Agent, ApiKey, Company, User
from tests.conftest import ADMIN_URL, make_app

needs_db = pytest.mark.skipif(not ADMIN_URL, reason="FOUNDRY_TEST_DATABASE_URL not set")
FIX = json.loads((Path(__file__).parent / "fixtures" / "jose_tokens.json").read_text())
SECRET = FIX["secret"]  # throw-away test secret, not used anywhere real


# ---- wire compatibility with tokens minted by the legacy `jose` library ------------------------------------
@pytest.mark.parametrize("name", ["user_valid", "user_hs512"])
def test_legacy_user_tokens_verify(name: str) -> None:
    p = verify_access_token(FIX[name], SECRET)
    assert p is not None
    assert (p.userUuid, p.authType, p.sessionVersion, p.name) == (
        "00000000-0000-4000-8000-000000000011",
        "local",
        3,
        "Test User",
    )


@pytest.mark.parametrize(
    "name", ["user_expired", "user_wrong_secret", "user_not_access", "user_no_company", "alg_none", "admin_valid"]
)
def test_legacy_bad_or_wrong_kind_tokens_are_rejected_as_user_tokens(name: str) -> None:
    assert verify_access_token(FIX[name], SECRET) is None


def test_legacy_admin_token_verifies_and_user_token_is_not_an_admin() -> None:
    assert verify_admin_token(FIX["admin_valid"], SECRET) == "admin@example.test"
    assert verify_admin_token(FIX["user_valid"], SECRET) is None
    assert verify_admin_token(FIX["alg_none"], SECRET) is None


# ---- our own tokens ----------------------------------------------------------------------------------------
def _payload(**kw: object) -> UserSessionPayload:
    base: dict[str, object] = {"userUuid": "u1", "companyUuid": "c1", "email": "e@example.test", "oidcSub": "s"}
    return UserSessionPayload(**{**base, **kw})  # type: ignore[arg-type]


def test_roundtrip_and_none_claims_are_omitted() -> None:
    tok = create_user_access_token(_payload(authType="local", sessionVersion=2), SECRET)
    claims = jwt.decode(tok, SECRET.encode(), algorithms=["HS256"])
    assert claims["type"] == "user" and claims["tokenType"] == "access"
    assert claims["exp"] - claims["iat"] == 3600
    assert "name" not in claims and "oidcAccessToken" not in claims  # JS omits undefined
    p = verify_access_token(tok, SECRET)
    assert p is not None and p.sessionVersion == 2 and p.name is None


def test_missing_secret_fails_closed_on_verify_and_loudly_on_create() -> None:
    tok = create_user_access_token(_payload(), SECRET)
    assert verify_access_token(tok, None) is None and verify_access_token(tok, "") is None
    with pytest.raises(RuntimeError, match="NEXTAUTH_SECRET"):
        create_user_access_token(_payload(), None)
    with pytest.raises(RuntimeError, match="SUPER_ADMIN_EMAIL"):
        create_admin_token(None, SECRET)


def test_tampered_and_garbage_tokens_are_rejected() -> None:
    tok = create_user_access_token(_payload(), SECRET)
    head, body, sig = tok.split(".")
    assert verify_access_token(f"{head}.{body}.{sig[:-2]}xx", SECRET) is None
    assert verify_access_token("not.a.jwt", SECRET) is None
    assert verify_access_token("", SECRET) is None


def test_expired_token_is_rejected() -> None:
    assert verify_access_token(create_user_access_token(_payload(), SECRET, expires_in_s=-5), SECRET) is None


# ---- cookie flags --------------------------------------------------------------------------------------------
def _cookie(settings: Settings, *, clear: bool = False) -> str:
    r = Response()
    if clear:
        clear_session_cookie(r, settings, USER_COOKIE)
    else:
        set_session_cookie(r, settings, USER_COOKIE, "tok", 3600)
    return r.headers["set-cookie"]


def test_cookie_secure_in_production_by_default_and_always_httponly_lax() -> None:
    c = _cookie(Settings(NODE_ENV="production"))
    assert "Secure" in c and "HttpOnly" in c and "SameSite=lax" in c and "Path=/" in c and "Max-Age=3600" in c


@pytest.mark.parametrize(
    ("env", "flag", "secure"),
    [
        ("production", "false", False),
        ("production", "true", True),
        ("production", "0", True),
        ("development", None, False),
    ],
)
def test_cookie_secure_matrix_matches_legacy(env: str, flag: str | None, secure: bool) -> None:
    c = _cookie(Settings(NODE_ENV=env, COOKIE_SECURE=flag))
    assert ("Secure" in c) is secure and "HttpOnly" in c


def test_clear_cookie_expires_immediately() -> None:
    c = _cookie(Settings(NODE_ENV="production"), clear=True)
    assert "Max-Age=0" in c and "user_session=" in c


# ---- account-state resolution ----------------------------------------------------------------------------------
async def _world(
    s: AsyncSession, *, user_kw: dict[str, object] | None = None, company_kw: dict[str, object] | None = None
) -> tuple[Company, User]:
    company = Company(name="Acme", **{"localAuthEnabled": True, "oidcEnabled": False, **(company_kw or {})})
    s.add(company)
    await s.flush()
    user = User(
        companyUuid=company.uuid,
        oidcSub="sub-1",
        email="u@example.test",
        name="U",
        **{"authType": "local", "status": "active", "sessionVersion": 5, **(user_kw or {})},
    )
    s.add(user)
    await s.flush()
    return company, user


def _tok(user: User, **kw: object) -> UserSessionPayload:
    base: dict[str, object] = {
        "userUuid": user.uuid,
        "companyUuid": user.companyUuid,
        "email": "u@example.test",
        "oidcSub": "sub-1",
        "authType": "local",
        "sessionVersion": 5,
    }
    return UserSessionPayload(**{**base, **kw})  # type: ignore[arg-type]


@needs_db
async def test_local_user_resolves_with_matching_session_version(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as s, s.begin():
        _, u = await _world(s, user_kw={"workspaceAdmin": True})
        ctx = await resolve_user_session(s, _tok(u))
        assert ctx == UserAuthContext(u.companyUuid, u.uuid, "u@example.test", "U", "local", True, True)


_OIDC_CO = {"localAuthEnabled": False}


@needs_db
@pytest.mark.parametrize(
    ("label", "user_kw", "company_kw", "payload_kw", "ok"),
    [
        ("version mismatch revokes", {}, {}, {"sessionVersion": 4}, False),
        ("version missing", {}, {}, {"sessionVersion": None}, False),
        ("version is a bool", {}, {}, {"sessionVersion": True}, False),
        ("token says oidc for local user", {}, {}, {"authType": "oidc"}, False),
        ("company disabled local auth", {}, {"localAuthEnabled": False}, {}, False),
        ("company switched to oidc", {}, {"oidcEnabled": True}, {}, False),
        ("suspended", {"status": "suspended"}, {}, {}, False),
        ("soft deleted", {"deletedAt": utcnow_ms()}, {}, {}, False),
        ("oidc user ok", {"authType": "oidc"}, _OIDC_CO, {"authType": "oidc", "sessionVersion": None}, True),
        ("oidc user, token claims local", {"authType": "oidc"}, _OIDC_CO, {"authType": "local"}, False),
        (
            "oidc user but company enabled local",
            {"authType": "oidc"},
            {"localAuthEnabled": True},
            {"authType": "oidc"},
            False,
        ),
    ],
)
async def test_resolution_matrix(
    session_factory: async_sessionmaker[AsyncSession],
    label: str,
    user_kw: dict[str, object],
    company_kw: dict[str, object],
    payload_kw: dict[str, object],
    ok: bool,
) -> None:
    async with session_factory() as s, s.begin():
        _, u = await _world(s, user_kw=user_kw, company_kw=company_kw)
        assert (await resolve_user_session(s, _tok(u, **payload_kw)) is not None) is ok, label


@needs_db
async def test_cross_company_and_unknown_user_never_resolve(session_factory: async_sessionmaker[AsyncSession]) -> None:
    async with session_factory() as s, s.begin():
        _, u = await _world(s)
        other = Company(name="Globex", localAuthEnabled=True)
        s.add(other)
        await s.flush()
        assert await resolve_user_session(s, _tok(u, companyUuid=other.uuid)) is None
        assert await resolve_user_session(s, _tok(u, userUuid="00000000-0000-4000-8000-0000000000ff")) is None


# ---- through FastAPI ------------------------------------------------------------------------------------------
def _app(session_factory: async_sessionmaker[AsyncSession]) -> FastAPI:
    app = make_app(NEXTAUTH_SECRET=SECRET)
    app.state.db = SimpleNamespace(sessions=session_factory)

    @app.get("/t/me")
    async def me(auth: Annotated[AuthContext, Depends(require_auth)]) -> object:
        return success({"type": auth.type})

    @app.get("/t/user")
    async def user(u: Annotated[UserAuthContext, Depends(require_user)]) -> object:
        return success({"auth": u.auth_type})

    @app.get("/t/admin")
    async def admin(a: Annotated[SuperAdminAuthContext, Depends(require_super_admin)]) -> object:
        return success({"email": a.email})

    @app.get("/t/perm")
    async def perm(a: Annotated[AuthContext, Depends(require_agent_permission("project:admin"))]) -> object:
        return success({"type": a.type})

    return app


@needs_db
async def test_http_session_resolution_rules(session_factory: async_sessionmaker[AsyncSession]) -> None:
    async with session_factory() as s, s.begin():
        _, u = await _world(s)
        company = Company(name="Dev", localAuthEnabled=True)
        s.add(company)
        await s.flush()
        agent = Agent(name="bot", companyUuid=company.uuid, roles=["developer"], permissions=[])
        s.add(agent)
        await s.flush()
        key, h, p = generate_api_key()
        s.add(ApiKey(companyUuid=company.uuid, agentUuid=agent.uuid, keyHash=h, keyPrefix=p))
    good = create_user_access_token(_tok(u), SECRET)
    stale = create_user_access_token(_tok(u, sessionVersion=1), SECRET)
    admin = create_admin_token("admin@example.test", SECRET)
    t = httpx.ASGITransport(app=_app(session_factory), raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=t, base_url="http://test") as c:
        # cookie and bearer both work
        ok = await c.get("/t/me", cookies={USER_COOKIE: good})
        assert ok.status_code == 200 and ok.json()["data"] == {"type": "user"}
        assert (await c.get("/t/user", headers={"Authorization": f"Bearer {good}"})).json()["data"] == {"auth": "local"}
        # nothing / garbage / stale => 401
        assert (await c.get("/t/me")).status_code == 401
        assert (await c.get("/t/me", cookies={USER_COOKIE: "garbage"})).status_code == 401
        assert (await c.get("/t/me", cookies={USER_COOKIE: stale})).status_code == 401
        # a verifying-but-ineligible bearer does NOT fall back to a good cookie (legacy behaviour)
        r = await c.get("/t/me", headers={"Authorization": f"Bearer {stale}"}, cookies={USER_COOKIE: good})
        assert r.status_code == 401
        # a bearer that does not verify at all DOES fall back to the cookie
        r = await c.get("/t/me", headers={"Authorization": "Bearer garbage"}, cookies={USER_COOKIE: good})
        assert r.status_code == 200
        # API key still takes precedence and is not a user
        assert (await c.get("/t/user", headers={"Authorization": f"Bearer {key}"})).status_code == 403
        # SuperAdmin cookie is NOT a general auth context ...
        assert (await c.get("/t/me", cookies={ADMIN_COOKIE: admin})).status_code == 401
        # ... but is accepted where a route explicitly allows it, and bypasses permission bits
        a = await c.get("/t/admin", cookies={ADMIN_COOKIE: admin})
        assert a.status_code == 200 and a.json()["data"] == {"email": "admin@example.test"}
        assert (await c.get("/t/perm", cookies={ADMIN_COOKIE: admin})).json()["data"] == {"type": "super_admin"}
        no = await c.get("/t/admin")
        assert no.status_code == 401 and no.json()["error"]["message"] == "Super Admin authentication required"
        # a user token in the admin cookie, or an admin token in the user cookie, grants nothing
        assert (await c.get("/t/admin", cookies={ADMIN_COOKIE: good})).status_code == 401
        assert (await c.get("/t/me", cookies={USER_COOKIE: admin})).status_code == 401
        # agent without the bit => 403; user hitting an agent-only gate => 403
        assert (await c.get("/t/perm", headers={"Authorization": f"Bearer {key}"})).status_code == 403
        assert (await c.get("/t/perm", cookies={USER_COOKIE: good})).status_code == 403


async def test_no_secret_configured_means_nobody_is_authenticated() -> None:
    app = make_app()  # NEXTAUTH_SECRET unset
    app.state.db = SimpleNamespace(sessions=None)

    @app.get("/t/admin")
    async def admin(a: Annotated[SuperAdminAuthContext, Depends(require_super_admin)]) -> object:
        return success({})

    t = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=t, base_url="http://test") as c:
        token = create_admin_token("admin@example.test", SECRET)
        assert (await c.get("/t/admin", cookies={ADMIN_COOKIE: token})).status_code == 401
