"""Auth slice 4: OIDC token verification, callback, sync-token, identify, company-oidc, default-login.
Tokens are minted with a throw-away RSA key generated per run; the JWKS provider is a fake that serves it (no network).
Needs FOUNDRY_TEST_DATABASE_URL except for the pure helper tests.
"""

import time
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.auth.oidc import is_oidc_token, unverified_issuer
from app.auth.tokens import USER_COOKIE, UserSessionPayload, create_user_access_token, verify_access_token
from app.models.schema import Company, User
from tests.conftest import ADMIN_URL, make_app

needs_db = pytest.mark.skipif(not ADMIN_URL, reason="FOUNDRY_TEST_DATABASE_URL not set")

SECRET = "test-secret-not-real-0123456789abcdef"
ISS_A = "https://idp.example.test/pool-a"
ISS_B = "https://idp.example.test/pool-b"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
DEFAULT_PW = "default-pw-not-real-0123"
DAY = 24 * 3600


class FakeJwks:
    def __init__(self) -> None:
        self.calls: list[str] = []

    async def signing_key(self, issuer: str, token: str) -> Any:
        self.calls.append(issuer)
        return KEY.public_key()


def mint(sub: str = "sub-1", iss: str = ISS_A, *, key: Any = KEY, alg: str = "RS256", **claims: Any) -> str:
    payload: dict[str, Any] = {"sub": sub, "iss": iss, "exp": int(time.time()) + 600, "token_use": "access", **claims}
    payload = {k: v for k, v in payload.items() if v is not None}
    return jwt.encode(payload, key, algorithm=alg)


# ---- pure helpers ------------------------------------------------------------
def test_is_oidc_token_routing() -> None:
    assert is_oidc_token(mint())
    assert not is_oidc_token("fnd_" + "a" * 40)
    assert not is_oidc_token(
        create_user_access_token(
            UserSessionPayload(userUuid="u", companyUuid="c", email="u@example.test", oidcSub="s"), SECRET
        )
    )
    assert not is_oidc_token("a.b") and not is_oidc_token("a.b.c") and not is_oidc_token("")
    assert unverified_issuer(mint()) == ISS_A and unverified_issuer("x.y.z") is None


# ---- fixtures ----------------------------------------------------------------
class World(SimpleNamespace):
    a: str  # company A uuid (issuer A, domain a.example.test)
    b: str
    user: str


async def _seed(s: AsyncSession) -> World:
    ca = Company(
        name="Acme",
        oidcEnabled=True,
        oidcIssuer=ISS_A,
        oidcClientId="client-a",
        localAuthEnabled=False,
        emailDomains=["a.example.test"],
    )
    cb = Company(
        name="Beta",
        oidcEnabled=True,
        oidcIssuer=ISS_B,
        oidcClientId="client-b",
        localAuthEnabled=False,
        emailDomains=["a.example.test"],
    )
    s.add_all([ca, cb])
    await s.flush()
    u = User(companyUuid=ca.uuid, oidcSub="sub-1", email="alice@a.example.test", name="Alice")
    s.add(u)
    await s.flush()
    return World(a=ca.uuid, b=cb.uuid, user=u.uuid)


@pytest.fixture
async def env(session_factory: async_sessionmaker[AsyncSession]) -> AsyncIterator[Any]:
    clients: list[httpx.AsyncClient] = []
    jwks = FakeJwks()

    def build(**settings: Any) -> httpx.AsyncClient:
        app: FastAPI = make_app(NEXTAUTH_SECRET=SECRET, **settings)
        app.state.db = SimpleNamespace(sessions=session_factory)
        app.state.jwks = jwks
        c = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, raise_app_exceptions=False), base_url="https://test"
        )
        clients.append(c)
        return c

    yield SimpleNamespace(build=build, jwks=jwks, sf=session_factory)
    for c in clients:
        await c.aclose()


async def _users(sf: async_sessionmaker[AsyncSession], company: str) -> list[User]:
    async with sf() as s:
        return list((await s.execute(select(User).where(User.companyUuid == company).order_by(User.id))).scalars())


async def _company(s: AsyncSession, uuid: str) -> Company:
    return (await s.execute(select(Company).where(Company.uuid == uuid))).scalar_one()


async def _user(s: AsyncSession, uuid: str) -> User:
    return (await s.execute(select(User).where(User.uuid == uuid))).scalar_one()


# ---- bearer / cookie authentication ------------------------------------------
@needs_db
async def test_oidc_bearer_and_cookie_authenticate(env: Any) -> None:
    async with env.sf() as s, s.begin():
        w = await _seed(s)
    c = env.build()
    r = await c.get("/api/auth/me", headers={"Authorization": f"Bearer {mint()}"})
    assert r.status_code == 200 and r.json()["data"]["user"]["uuid"] == w.user
    assert r.json()["data"]["company"]["uuid"] == w.a
    c.cookies.set("oidc_access_token", mint())
    assert (await c.get("/api/auth/me")).status_code == 200
    # an unverifiable bearer falls through to the cookie (legacy order)
    bad = mint(key=OTHER_KEY)
    assert (await c.get("/api/auth/me", headers={"Authorization": f"Bearer {bad}"})).status_code == 200


def _forged() -> str:
    return jwt.encode({"sub": "sub-1", "iss": ISS_A}, "x" * 40, algorithm="HS256")


@needs_db
@pytest.mark.parametrize(
    "case",
    [
        "wrong_key",
        "expired",
        "no_exp",
        "id_token",
        "unknown_issuer",
        "unknown_sub",
        "hs256_forgery",
        "local_company",
        "oidc_disabled",
        "local_user",
        "deleted_user",
        "suspended_user",
    ],
)
async def test_oidc_rejections_are_opaque_401(env: Any, case: str) -> None:
    async with env.sf() as s, s.begin():
        w = await _seed(s)
        company, user = await _company(s, w.a), await _user(s, w.user)
        if case == "local_company":
            company.localAuthEnabled = True
        elif case == "oidc_disabled":
            company.oidcEnabled = False
        elif case == "local_user":
            user.authType = "local"
        elif case == "deleted_user":
            user.status = "deleted"
        elif case == "suspended_user":
            user.status = "suspended"
    tokens = {
        "wrong_key": lambda: mint(key=OTHER_KEY),
        "expired": lambda: mint(exp=int(time.time()) - 5),
        "no_exp": lambda: mint(exp=None),
        "id_token": lambda: mint(token_use="id"),
        "unknown_issuer": lambda: mint(iss="https://evil.example.test/x"),
        "unknown_sub": lambda: mint(sub="nobody"),
        "hs256_forgery": _forged,
    }
    token = tokens.get(case, mint)()
    r = await env.build().get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 401 and r.json()["success"] is False


@needs_db
async def test_unknown_issuer_never_triggers_a_jwks_fetch(env: Any) -> None:
    """Legacy fetched <iss>/.well-known/jwks.json for any attacker-chosen issuer (blind SSRF)."""
    async with env.sf() as s, s.begin():
        await _seed(s)
    c = env.build()
    for iss in ("https://evil.example.test/x", "http://169.254.169.254/latest", ISS_A + "/"):
        await c.get("/api/auth/me", headers={"Authorization": f"Bearer {mint(iss=iss)}"})
    assert env.jwks.calls == []


# ---- callback ----------------------------------------------------------------
def _cb(w: World, token: str, **kw: Any) -> dict[str, Any]:
    return {
        "companyUuid": w.a,
        "oidcSub": "sub-new",
        "email": "bob@a.example.test",
        "name": "Bob",
        "accessToken": token,
        "refreshToken": "refresh-not-real",
        **kw,
    }


@needs_db
async def test_callback_creates_user_sets_cookies_and_session_works(env: Any) -> None:
    async with env.sf() as s, s.begin():
        w = await _seed(s)
    c = env.build()
    r = await c.post("/api/auth/callback", json=_cb(w, mint(sub="sub-new")))
    assert r.status_code == 200
    d = r.json()["data"]
    assert d["company"] == {"uuid": w.a, "name": "Acme"} and d["user"]["email"] == "bob@a.example.test"
    cookies = {x.split("=", 1)[0]: x for x in r.headers.get_list("set-cookie")}
    assert set(cookies) == {"oidc_access_token", "oidc_refresh_token", "oidc_client_id", "oidc_issuer"}
    assert all("HttpOnly" in v and "SameSite=lax" in v and "Secure" in v for v in cookies.values())
    assert "Max-Age=2592000" in cookies["oidc_refresh_token"] and "client-a" in cookies["oidc_client_id"]
    # byte-compatible with Next: percent-encoded (never quoted), Next's attribute order
    assert cookies["oidc_issuer"] == (
        "oidc_issuer=https%3A%2F%2Fidp.example.test%2Fpool-a; Path=/; Max-Age=2592000; Secure; HttpOnly; SameSite=lax"
    )
    me = await c.get("/api/auth/me")  # the oidc_access_token cookie alone authenticates
    assert me.status_code == 200 and me.json()["data"]["user"]["uuid"] == d["user"]["uuid"]
    again = await c.post("/api/auth/callback", json=_cb(w, mint(sub="sub-new"), email="bob2@a.example.test", name="B2"))
    assert again.json()["data"]["user"]["uuid"] == d["user"]["uuid"]
    assert again.json()["data"]["user"]["email"] == "bob2@a.example.test"
    assert len(await _users(env.sf, w.a)) == 2


@needs_db
async def test_callback_does_not_overwrite_a_customised_name(env: Any) -> None:
    async with env.sf() as s, s.begin():
        w = await _seed(s)
        (await _user(s, w.user)).nameCustomized = True
    body = _cb(w, mint(), oidcSub="sub-1", email="alice@a.example.test", name="X")
    r = await env.build().post("/api/auth/callback", json=body)
    assert r.json()["data"]["user"]["name"] == "Alice"


MISSING = "Missing required fields: companyUuid, oidcSub, email"
BAD_TOKEN = "Invalid access token"


@needs_db
@pytest.mark.parametrize(
    ("mutate", "status", "message"),
    [
        (lambda b: b.pop("email"), 400, MISSING),
        (lambda b: b.update(oidcSub=""), 400, MISSING),
        (
            lambda b: b.update(companyUuid="00000000-0000-4000-8000-000000000009"),
            404,
            "Company not found not found",
        ),  # legacy quirk: notFound() appends " not found"
        (lambda b: b.pop("accessToken"), 401, BAD_TOKEN),
        (lambda b: b.update(accessToken=mint(sub="sub-new", key=OTHER_KEY)), 401, BAD_TOKEN),
        (lambda b: b.update(accessToken=mint(sub="someone-else")), 401, BAD_TOKEN),  # sub binding
        (lambda b: b.update(accessToken=mint(sub="sub-new", iss=ISS_B)), 401, BAD_TOKEN),  # other tenant
    ],
)
async def test_callback_rejections(env: Any, mutate: Any, status: int, message: str) -> None:
    async with env.sf() as s, s.begin():
        w = await _seed(s)
    body = _cb(w, mint(sub="sub-new"))
    mutate(body)
    r = await env.build().post("/api/auth/callback", json=body)
    assert (r.status_code, r.json()["error"]["message"]) == (status, message)
    assert "set-cookie" not in r.headers and len(await _users(env.sf, w.a)) == 1


@needs_db
async def test_callback_refuses_disabled_company_and_malformed_json(env: Any) -> None:
    async with env.sf() as s, s.begin():
        w = await _seed(s)
        (await _company(s, w.a)).oidcEnabled = False
    c = env.build()
    r = await c.post("/api/auth/callback", json=_cb(w, mint(sub="sub-new")))
    assert (r.status_code, r.json()["error"]["message"]) == (400, "OIDC is not enabled for this company")
    assert (await c.post("/api/auth/callback", content=b"{nope")).status_code == 400


@needs_db
async def test_callback_cannot_take_over_an_existing_account(env: Any) -> None:
    """S-1: legacy let anyone re-point a user's oidcSub by naming their e-mail."""
    async with env.sf() as s, s.begin():
        w = await _seed(s)
    attacker = _cb(w, mint(sub="attacker-sub"), oidcSub="attacker-sub", email="alice@a.example.test")
    r = await env.build().post("/api/auth/callback", json=attacker)
    assert r.status_code == 401 and r.json()["error"]["message"] == "Invalid credentials"
    assert [u.oidcSub for u in await _users(env.sf, w.a)] == ["sub-1"]


@needs_db
async def test_callback_relinks_only_default_auth_placeholders(env: Any) -> None:
    async with env.sf() as s, s.begin():
        w = await _seed(s)
        (await _user(s, w.user)).oidcSub = "default_alice@a.example.test"
    body = _cb(w, mint(sub="real-sub"), oidcSub="real-sub", email="alice@a.example.test")
    r = await env.build().post("/api/auth/callback", json=body)
    assert r.status_code == 200 and r.json()["data"]["user"]["uuid"] == w.user
    assert [u.oidcSub for u in await _users(env.sf, w.a)] == ["real-sub"]


# ---- sync-token --------------------------------------------------------------
@needs_db
async def test_sync_token_accepts_stale_token_and_takes_config_from_the_db(env: Any) -> None:
    async with env.sf() as s, s.begin():
        await _seed(s)
    stale = mint(exp=int(time.time()) - 7 * DAY)
    r = await env.build().post("/api/auth/sync-token", json={"accessToken": stale, "refreshToken": "r-not-real"})
    assert r.status_code == 200 and r.json() == {"success": True, "data": {"recovered": True}}
    cookies = {x.split("=", 1)[0]: x for x in r.headers.get_list("set-cookie")}
    assert set(cookies) == {"oidc_refresh_token", "oidc_client_id", "oidc_issuer"}  # never the expired access token
    assert "client-a" in cookies["oidc_client_id"] and "idp.example.test" in cookies["oidc_issuer"]


@needs_db
@pytest.mark.parametrize(
    ("body", "status", "message"),
    [
        ({"refreshToken": "r"}, 400, "Missing required field: accessToken"),
        ({"accessToken": "x"}, 400, "Missing required field: refreshToken"),
        ({"accessToken": "garbage", "refreshToken": "r"}, 401, BAD_TOKEN),
        ({"accessToken": mint(key=OTHER_KEY), "refreshToken": "r"}, 401, BAD_TOKEN),
        ({"accessToken": mint(exp=int(time.time()) - 40 * DAY), "refreshToken": "r"}, 401, BAD_TOKEN),
        ({"accessToken": mint(token_use="id"), "refreshToken": "r"}, 401, BAD_TOKEN),
    ],
)
async def test_sync_token_rejections(env: Any, body: dict[str, Any], status: int, message: str) -> None:
    async with env.sf() as s, s.begin():
        await _seed(s)
    r = await env.build().post("/api/auth/sync-token", json=body)
    assert (r.status_code, r.json()["error"]["message"]) == (status, message) and "set-cookie" not in r.headers


@needs_db
async def test_sync_token_requires_a_configured_client(env: Any) -> None:
    async with env.sf() as s, s.begin():
        w = await _seed(s)
        (await _company(s, w.a)).oidcClientId = None
    r = await env.build().post("/api/auth/sync-token", json={"accessToken": mint(), "refreshToken": "r"})
    assert (r.status_code, r.json()["error"]["message"]) == (400, "Company has no OIDC client configured")


# ---- default-login -----------------------------------------------------------
def _default_settings() -> dict[str, Any]:
    return {"DEFAULT_USER": "Admin@Dev.example.test", "DEFAULT_PASSWORD": DEFAULT_PW}


@needs_db
async def test_default_login_disabled_and_validation(env: Any) -> None:
    r = await env.build().post("/api/auth/default-login", json={"email": "a@b.test", "password": "x"})
    assert (r.status_code, r.json()["error"]["message"]) == (400, "Default auth is not enabled")
    c = env.build(**_default_settings())
    r = await c.post("/api/auth/default-login", json={"password": "x"})
    assert r.status_code == 422 and r.json()["error"]["details"] == {"email": "Email is required"}
    r = await c.post("/api/auth/default-login", json={"email": "a@b.test"})
    assert r.status_code == 422 and r.json()["error"]["details"] == {"password": "Password is required"}


@needs_db
async def test_default_login_success_provisions_company_and_user(env: Any) -> None:
    c = env.build(**_default_settings())
    for _ in range(2):  # the second login reuses the same rows
        r = await c.post("/api/auth/default-login", json={"email": " admin@dev.example.test ", "password": DEFAULT_PW})
        assert r.status_code == 200
    d = r.json()["data"]
    assert d["redirectTo"] == "/" and d["user"]["companyName"] == "dev.example.test"
    assert d["user"]["email"] == "admin@dev.example.test" and d["user"]["name"] == "admin"
    cookie = next(x for x in r.headers.get_list("set-cookie") if x.startswith("user_session="))
    assert "Max-Age=31536000" in cookie and "HttpOnly" in cookie
    payload = verify_access_token(c.cookies[USER_COOKIE], SECRET)
    assert payload is not None and payload.userUuid == d["user"]["uuid"]
    assert (await c.get("/api/auth/me")).json()["data"]["user"]["uuid"] == d["user"]["uuid"]
    async with env.sf() as s:
        assert len((await s.execute(select(Company))).scalars().all()) == 1
        assert len((await s.execute(select(User))).scalars().all()) == 1


@needs_db
@pytest.mark.parametrize(
    "body",
    [
        {"email": "admin@dev.example.test", "password": "wrong"},
        {"email": "other@dev.example.test", "password": DEFAULT_PW},
        {"email": "admin@dev.example.test", "password": DEFAULT_PW + "é"},
    ],
)
async def test_default_login_rejects_bad_credentials(env: Any, body: dict[str, str]) -> None:
    r = await env.build(**_default_settings()).post("/api/auth/default-login", json=body)
    assert (r.status_code, r.json()["error"]["message"]) == (401, "Invalid credentials")
    assert "set-cookie" not in r.headers


@needs_db
async def test_default_login_is_throttled_and_refuses_local_auth_companies(env: Any) -> None:
    c = env.build(**_default_settings())
    bad = {"email": "admin@dev.example.test", "password": "wrong"}
    codes = [(await c.post("/api/auth/default-login", json=bad)).status_code for _ in range(11)]
    assert codes == [401] * 10 + [429]
    async with env.sf() as s, s.begin():
        s.add(Company(name="dev", emailDomains=["dev.example.test"], localAuthEnabled=True))
    r = await env.build(**_default_settings()).post(
        "/api/auth/default-login", json={"email": "admin@dev.example.test", "password": DEFAULT_PW}
    )
    assert r.status_code == 401


# ---- identify / company-oidc -------------------------------------------------
async def _identify(c: httpx.AsyncClient, **body: Any) -> dict[str, Any]:
    r = await c.post("/api/auth/identify", json=body)
    assert r.status_code == 200, r.text
    data: dict[str, Any] = r.json()["data"]
    return data


@needs_db
async def test_identify_shapes(env: Any) -> None:
    async with env.sf() as s, s.begin():
        await _seed(s)
        solo = Company(
            name="Solo",
            oidcEnabled=True,
            oidcIssuer="https://solo.example.test/p",
            oidcClientId="cs",
            emailDomains=["solo.example.test"],
        )
        loc = Company(name="Loc", localAuthEnabled=True, emailDomains=[])
        s.add_all([solo, loc])
        await s.flush()
        s.add(
            User(
                companyUuid=loc.uuid,
                oidcSub="local_1",
                authType="local",
                username="carol",
                localEmail="carol@loc.example.test",
                status="active",
            )
        )
        loc_uuid = loc.uuid
    c = env.build(SUPER_ADMIN_EMAIL="root@solo.example.test", **_default_settings())
    nf = {"type": "not_found", "message": "No organization found for this identifier"}
    assert await _identify(c, email="nobody@nowhere.test") == nf
    assert await _identify(c, email="admin@dev.example.test") == {"type": "default_auth"}
    one = await _identify(c, email="x@solo.example.test")
    assert one["type"] == "oidc" and one["company"]["name"] == "Solo" and one["company"]["oidcClientId"] == "cs"
    multi = await _identify(c, email="alice@a.example.test")
    assert multi["type"] == "oidc_multi_match"
    assert [(x["name"], x["oidcIssuerHost"]) for x in multi["candidates"]] == [
        ("Acme", "idp.example.test"),
        ("Beta", "idp.example.test"),
    ]
    both = await _identify(c, email="root@solo.example.test")
    assert both["type"] == "multi_role" and [r["kind"] for r in both["roles"]] == ["super_admin", "oidc"]
    assert await _identify(c, identifier="carol") == {"type": "local", "company": {"uuid": loc_uuid, "name": "Loc"}}
    assert (await _identify(c, identifier="carol@loc.example.test"))["type"] == "local"
    assert (await _identify(c, identifier="has space")) == nf


@needs_db
async def test_identify_validation_and_super_admin(env: Any) -> None:
    c = env.build(SUPER_ADMIN_EMAIL="Root@Admin.example.test")
    assert await _identify(c, email="root@admin.example.test") == {"type": "super_admin"}
    r = await c.post("/api/auth/identify", json={})
    assert r.status_code == 422 and r.json()["error"]["details"] == {"email": "Email is required"}
    r = await c.post("/api/auth/identify", json={"email": "not-an-email"})
    assert r.status_code == 422 and r.json()["error"]["details"] == {"email": "Invalid email format"}
    assert (await c.post("/api/auth/identify", content=b"{")).status_code == 400


@needs_db
async def test_identify_is_throttled_to_30_per_minute(env: Any) -> None:
    c = env.build()
    codes = [(await c.post("/api/auth/identify", json={"email": "x@y.test"})).status_code for _ in range(31)]
    assert codes == [200] * 30 + [429]


@needs_db
async def test_company_oidc(env: Any) -> None:
    async with env.sf() as s, s.begin():
        w = await _seed(s)
    c = env.build()
    r = await c.get("/api/auth/company-oidc")
    assert r.status_code == 422
    assert r.json()["error"]["details"] == {"uuid": "uuid is required", "email": "email is required"}
    r = await c.get("/api/auth/company-oidc", params={"uuid": w.a, "email": "alice@a.example.test"})
    assert r.json()["data"] == {"uuid": w.a, "name": "Acme", "oidcIssuer": ISS_A, "oidcClientId": "client-a"}
    r = await c.get("/api/auth/company-oidc", params={"uuid": w.a, "email": "alice@elsewhere.test"})
    assert (r.status_code, r.json()["error"]["message"]) == (404, "Company not found")
