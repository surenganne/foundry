"""Phase 5, identity domain: /api/session, /api/users/me/{name,avatar}, /api/admin/{login,session}.
Needs FOUNDRY_TEST_DATABASE_URL except for the pure helper tests.
"""

from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any

import bcrypt
import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.auth.api_key import generate_api_key
from app.auth.tokens import UserSessionPayload, create_user_access_token
from app.core.request import _origin_of
from app.models.schema import Agent, ApiKey, Company, User
from app.services.user_profile import parse_display_name
from tests.conftest import ADMIN_URL, make_app

needs_db = pytest.mark.skipif(not ADMIN_URL, reason="FOUNDRY_TEST_DATABASE_URL not set")

SECRET = "test-secret-not-real-0123456789abcdef"
ADMIN_EMAIL = "Root@Admin.example.test"
ADMIN_PW = "admin-pw-not-real-0123"
ORIGIN = {"Origin": "https://test"}


# ---- pure helpers ------------------------------------------------------------
@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("  Alice  ", "Alice"),
        ("\U0001f600" * 32, "\U0001f600" * 32),  # code points, not UTF-16 units
        ("\U0001f600" * 33, None),
        ("a" * 33, None),
        ("", None),
        ("    ", None),
        ("a\x00b", None),
        ("a\ud800b", None),  # unpaired surrogate (JSON escape)
        (None, None),
        (5, None),
    ],
)
def test_display_name(value: object, expected: str | None) -> None:
    assert parse_display_name(value) == expected


@pytest.mark.parametrize(
    ("scheme", "host", "expected"),
    [
        ("https", "app.example.test", "https://app.example.test"),
        ("https", "APP.example.test:443", "https://app.example.test"),
        ("http", "localhost:8637", "http://localhost:8637"),
        ("http", "localhost:80", "http://localhost"),
        ("https", "user@evil.test", None),
        ("https", "a.test/path", None),
        ("https", "a.test?q=1", None),
        ("https", "[::1]:3000", "https://[::1]:3000"),
        ("https", "", None),
    ],
)
def test_origin_of(scheme: str, host: str, expected: str | None) -> None:
    assert _origin_of(scheme, host) == expected


# ---- fixtures ----------------------------------------------------------------
async def _seed(s: AsyncSession) -> SimpleNamespace:
    ca = Company(name="Acme", localAuthEnabled=False, oidcEnabled=True, oidcIssuer="https://i.example.test/a")
    cb = Company(name="Beta", localAuthEnabled=False, oidcEnabled=True, oidcIssuer="https://i.example.test/b")
    s.add_all([ca, cb])
    await s.flush()
    ua = User(companyUuid=ca.uuid, oidcSub="sub-a", email="a@a.example.test", name="Alice")
    ub = User(companyUuid=cb.uuid, oidcSub="sub-b", email="b@b.example.test", name="Bob")
    s.add_all([ua, ub])
    await s.flush()
    agent = Agent(companyUuid=ca.uuid, name="bot", roles=["pm_agent"], permissions=[], ownerUuid=ua.uuid)
    s.add(agent)
    await s.flush()
    key, key_hash, key_prefix = generate_api_key()
    s.add(ApiKey(companyUuid=ca.uuid, agentUuid=agent.uuid, keyHash=key_hash, keyPrefix=key_prefix, name="k"))
    await s.flush()
    return SimpleNamespace(a=ca.uuid, b=cb.uuid, ua=ua.uuid, ub=ub.uuid, key=key)


def _cookie(company: str, user: str) -> str:
    return create_user_access_token(
        UserSessionPayload(userUuid=user, companyUuid=company, email="x@example.test", oidcSub="s"), SECRET
    )


@pytest.fixture
async def env(session_factory: async_sessionmaker[AsyncSession]) -> AsyncIterator[Any]:
    clients: list[httpx.AsyncClient] = []

    def build(**settings: Any) -> httpx.AsyncClient:
        app: FastAPI = make_app(NEXTAUTH_SECRET=SECRET, **settings)
        app.state.db = SimpleNamespace(sessions=session_factory)
        c = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, raise_app_exceptions=False), base_url="https://test"
        )
        clients.append(c)
        return c

    yield SimpleNamespace(build=build, sf=session_factory)
    for c in clients:
        await c.aclose()


async def _user(sf: async_sessionmaker[AsyncSession], uuid: str) -> User:
    async with sf() as s:
        return (await s.execute(select(User).where(User.uuid == uuid))).scalar_one()


# ---- /api/session ------------------------------------------------------------
@needs_db
async def test_session_probe_and_logout(env: Any) -> None:
    async with env.sf() as s, s.begin():
        w = await _seed(s)
    c = env.build()
    r = await c.get("/api/session")
    assert (r.status_code, r.json()["error"]["message"]) == (401, "No active session")
    r = await c.get("/api/session", headers={"Authorization": f"Bearer {w.key}"})  # agents are not sessions
    assert (r.status_code, r.json()["error"]["message"]) == (401, "No active session")
    c.cookies.set("user_session", _cookie(w.a, w.ua))
    r = await c.get("/api/session")
    d = r.json()["data"]
    assert r.status_code == 200 and d["company"] == {"uuid": w.a, "name": "Acme"}
    assert set(d["user"]) == {"uuid", "email", "name", "avatarSeed"} and d["user"]["uuid"] == w.ua
    r = await c.delete("/api/session")
    assert r.json() == {"success": True, "data": {"message": "Logged out"}}
    assert r.headers.get_list("set-cookie") == [
        "user_session=; Path=/; Max-Age=0; Secure; HttpOnly; SameSite=lax",
        "user_refresh=; Path=/; Max-Age=0; Secure; HttpOnly; SameSite=lax",
    ]


# ---- name / avatar -----------------------------------------------------------
@needs_db
async def test_patch_name_guards_in_legacy_order(env: Any) -> None:
    async with env.sf() as s, s.begin():
        w = await _seed(s)
    c = env.build(NEXTAUTH_URL="https://app.example.test")
    url, body = "/api/users/me/name", {"name": "New"}
    assert (await c.patch(url, json=body, headers=ORIGIN)).status_code == 401
    r = await c.patch(url, json=body, headers={**ORIGIN, "Authorization": f"Bearer {w.key}"})
    assert (r.status_code, r.json()["error"]["message"]) == (403, "Only users can update their display name")
    c.cookies.set("user_session", _cookie(w.a, w.ua))
    for headers in ({}, {"Origin": "https://evil.example.test"}, {"Origin": "http://test"}, {"Origin": ""}):
        r = await c.patch(url, json=body, headers=headers)
        assert (r.status_code, r.json()["error"]["message"]) == (403, "A trusted Origin is required")
    r = await c.patch(url, content=b"{nope", headers=ORIGIN)
    assert (r.status_code, r.json()["error"]["message"]) == (400, "Invalid JSON")
    bad_bodies: list[Any] = [{}, {"name": ""}, {"name": "x", "extra": 1}, {"name": 5}, [], "str", {"name": "a" * 33}]
    for bad in bad_bodies:
        r = await c.patch(url, json=bad, headers=ORIGIN)
        assert (r.status_code, r.json()["error"]["message"]) == (400, "Expected only a valid display name"), bad
    assert (await _user(env.sf, w.ua)).name == "Alice"


@needs_db
async def test_patch_name_updates_and_is_tenant_scoped(env: Any) -> None:
    async with env.sf() as s, s.begin():
        w = await _seed(s)
    c = env.build(NEXTAUTH_URL="https://app.example.test")
    c.cookies.set("user_session", _cookie(w.a, w.ua))
    for origin in ("https://test", "https://app.example.test"):  # own origin and the configured one
        r = await c.patch("/api/users/me/name", json={"name": "  Ünïcode  "}, headers={"Origin": origin})
        assert r.status_code == 200 and r.json() == {
            "success": True,
            "data": {"user": {"uuid": w.ua, "name": "Ünïcode"}},
        }
    me = await _user(env.sf, w.ua)
    assert me.name == "Ünïcode" and me.nameCustomized is True
    assert (await _user(env.sf, w.ub)).name == "Bob"
    raw = await c.patch("/api/users/me/name", content=b'{"name":"a\\ud800b"}', headers=ORIGIN)
    assert raw.status_code == 400  # lone surrogate


@needs_db
async def test_patch_avatar(env: Any) -> None:
    async with env.sf() as s, s.begin():
        w = await _seed(s)
    c = env.build()
    c.cookies.set("user_session", _cookie(w.a, w.ua))
    seed = "11111111-1111-4111-8111-111111111111"
    r = await c.patch("/api/users/me/avatar", json={"avatarSeed": seed}, headers=ORIGIN)
    assert r.json() == {"success": True, "data": {"user": {"uuid": w.ua, "avatarSeed": seed}}}
    assert (await _user(env.sf, w.ua)).avatarSeed == seed and (await _user(env.sf, w.ub)).avatarSeed != seed
    for bad in ({}, {"avatarSeed": "nope"}, {"avatarSeed": seed, "x": 1}, {"avatarSeed": 1}):
        r = await c.patch("/api/users/me/avatar", json=bad, headers=ORIGIN)
        assert (r.status_code, r.json()["error"]["message"]) == (400, "Expected only a valid avatarSeed UUID")
    assert (await c.patch("/api/users/me/avatar", json={"avatarSeed": seed})).status_code == 403  # no Origin
    # a valid agent key in the Authorization header wins over the user cookie (legacy order) -> not a user
    agent = await c.patch(
        "/api/users/me/avatar", json={"avatarSeed": seed}, headers={**ORIGIN, "Authorization": f"Bearer {w.key}"}
    )
    assert (agent.status_code, agent.json()["error"]["message"]) == (403, "Only users can update their avatar")


@needs_db
async def test_suspended_user_cannot_edit_profile(env: Any) -> None:
    async with env.sf() as s, s.begin():
        w = await _seed(s)
        (await s.execute(select(User).where(User.uuid == w.ua))).scalar_one().status = "suspended"
    c = env.build()
    c.cookies.set("user_session", _cookie(w.a, w.ua))
    r = await c.patch("/api/users/me/name", json={"name": "X"}, headers=ORIGIN)
    assert r.status_code == 401


# ---- admin -------------------------------------------------------------------
def _admin_settings() -> dict[str, Any]:
    pw_hash = bcrypt.hashpw(ADMIN_PW.encode(), bcrypt.gensalt(4)).decode()
    return {"SUPER_ADMIN_EMAIL": ADMIN_EMAIL, "SUPER_ADMIN_PASSWORD_HASH": pw_hash}


@needs_db
async def test_admin_login_session_logout(env: Any) -> None:
    c = env.build(**_admin_settings())
    assert (await c.get("/api/admin/session")).json()["error"]["message"] == "Not authenticated"
    r = await c.post("/api/admin/login", json={"email": "  ROOT@admin.example.test ", "password": ADMIN_PW})
    assert r.json() == {"success": True, "data": {"email": "root@admin.example.test", "redirectTo": "/admin"}}
    cookie = r.headers["set-cookie"]
    assert cookie.startswith("admin_session=") and "Max-Age=86400" in cookie and "HttpOnly" in cookie
    assert (await c.get("/api/admin/session")).json()["data"] == {"authenticated": True, "email": ADMIN_EMAIL}
    r = await c.delete("/api/admin/session")
    assert r.json()["data"] == {"message": "Logged out successfully", "redirectTo": "/login"}
    assert r.headers["set-cookie"] == "admin_session=; Path=/; Max-Age=0; Secure; HttpOnly; SameSite=lax"


@needs_db
async def test_admin_login_rejections(env: Any) -> None:
    c = env.build(**_admin_settings())
    r = await c.post("/api/admin/login", json={"password": "x"})
    assert r.status_code == 422 and r.json()["error"]["details"] == {"email": "Email is required"}
    r = await c.post("/api/admin/login", json={"email": "a@b.test"})
    assert r.status_code == 422 and r.json()["error"]["details"] == {"password": "Password is required"}
    assert (await c.post("/api/admin/login", content=b"{")).status_code == 400
    for body in (
        {"email": ADMIN_EMAIL, "password": "wrong"},
        {"email": "other@admin.example.test", "password": ADMIN_PW},
    ):
        r = await c.post("/api/admin/login", json=body)
        assert (r.status_code, r.json()["error"]["message"]) == (401, "Invalid credentials")
        assert "set-cookie" not in r.headers
    # no hash configured, or no admin e-mail configured: nobody can log in
    for kw in ({"SUPER_ADMIN_PASSWORD_HASH": None}, {"SUPER_ADMIN_EMAIL": None}):
        r = await env.build(**{**_admin_settings(), **kw}).post(
            "/api/admin/login", json={"email": ADMIN_EMAIL, "password": ADMIN_PW}
        )
        assert r.status_code == 401


@needs_db
async def test_admin_login_bcrypt_72_byte_truncation_matches_bcryptjs(env: Any) -> None:
    long_pw = "p" * 72
    settings = {
        "SUPER_ADMIN_EMAIL": ADMIN_EMAIL,
        "SUPER_ADMIN_PASSWORD_HASH": bcrypt.hashpw(long_pw.encode(), bcrypt.gensalt(4)).decode(),
    }
    r = await env.build(**settings).post("/api/admin/login", json={"email": ADMIN_EMAIL, "password": long_pw + "tail"})
    assert r.status_code == 200  # bcryptjs ignores bytes past 72; python-bcrypt would raise ValueError


@needs_db
async def test_admin_login_is_throttled(env: Any) -> None:
    c = env.build(**_admin_settings())
    body = {"email": ADMIN_EMAIL, "password": "wrong"}
    codes = [(await c.post("/api/admin/login", json=body)).status_code for _ in range(11)]
    assert codes == [401] * 10 + [429]
