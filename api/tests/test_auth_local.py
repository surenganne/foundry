"""Auth slice 3: local login / credential-link accept / logout / me / check-default, through the real router.

Needs FOUNDRY_TEST_DATABASE_URL except for the pure helper tests.
"""

import hashlib
import json
import secrets
from collections.abc import AsyncIterator
from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import bcrypt
import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.auth.api_key import generate_api_key
from app.auth.tokens import USER_COOKIE, UserSessionPayload, create_user_access_token, verify_access_token
from app.core import events
from app.core.request import UUID_RE, js_len, js_trim
from app.models.hooks import utcnow_ms
from app.models.schema import Agent, ApiKey, Company, LocalUserAudit, User, UserCredentialToken
from app.services import local_auth
from app.services.local_auth import normalize_local_identifier, validate_local_password
from tests.conftest import ADMIN_URL, make_app

needs_db = pytest.mark.skipif(not ADMIN_URL, reason="FOUNDRY_TEST_DATABASE_URL not set")
SECRET = "test-secret-not-real-0123456789abcdef"
PASSWORD = "correct-horse-battery"
LOGIN = "/api/auth/local/login"
ACCEPT = "/api/auth/local/accept"


# ---- pure helpers ------------------------------------------------------------
@pytest.mark.parametrize(
    ("pw", "ok"),
    [
        ("1234567", False),  # 7 chars
        ("12345678", True),
        ("a" * 72, True),
        ("a" * 73, False),  # > 72 bytes (bcrypt silently truncates beyond this)
        ("\U0001f600" * 8, True),  # 8 code points, 32 bytes
        ("\U0001f600" * 19, False),  # 76 bytes
        ("é" * 36, True),  # 72 bytes exactly
        ("é" * 37, False),
        (None, False),
        (12345678, False),
    ],
)
def test_password_policy(pw: object, ok: bool) -> None:
    if ok:
        assert validate_local_password(pw) == pw
    else:
        with pytest.raises(Exception, match="Password must contain at least 8 characters and at most 72 UTF-8 bytes"):
            validate_local_password(pw)


def test_js_string_semantics() -> None:
    assert js_trim("\ufeff \u00a0Ab \u3000") == "Ab" and js_trim("\x1ca\x1c") == "\x1ca\x1c"
    assert js_len("a\U0001f600") == 3  # UTF-16 code units, as schema counts
    assert normalize_local_identifier("  Foo@Example.TEST ") == "foo@example.test"
    assert UUID_RE.match("00000000-0000-4000-8000-000000000001") and UUID_RE.match(
        "ffffffff-ffff-ffff-ffff-ffffffffffff"
    )
    assert not UUID_RE.match("00000000-0000-4000-c000-000000000001")  # bad variant
    assert not UUID_RE.match("00000000000040008000000000000001") and not UUID_RE.match("nope")


# ---- fixtures ----------------------------------------------------------------
def _hash(pw: str) -> str:
    return bcrypt.hashpw(pw.encode(), bcrypt.gensalt(4)).decode()


class World(SimpleNamespace):
    company: str
    user: str
    token: str


async def _seed(
    s: AsyncSession,
    *,
    user_kw: dict[str, Any] | None = None,
    company_kw: dict[str, Any] | None = None,
    purpose: str | None = None,
) -> World:
    company = Company(name="Acme", **{"localAuthEnabled": True, "oidcEnabled": False, **(company_kw or {})})
    s.add(company)
    await s.flush()
    invited = purpose == "invite"
    user_fields: dict[str, Any] = {
        "oidcSub": "local_x",
        "authType": "local",
        "username": "alice",
        "localEmail": "alice@example.test",
        "email": "alice@example.test",
        "name": "Alice",
        "workspaceAdmin": True,
        "sessionVersion": 7,
        "status": "invited" if invited else "active",
        "passwordHash": None if invited else _hash(PASSWORD),
    }
    user = User(companyUuid=company.uuid, **{**user_fields, **(user_kw or {})})
    s.add(user)
    await s.flush()
    token = secrets.token_urlsafe(32)  # 43 chars
    if purpose:
        s.add(
            UserCredentialToken(
                companyUuid=company.uuid,
                userUuid=user.uuid,
                tokenHash=hashlib.sha256(token.encode()).hexdigest(),
                purpose=purpose,
                sessionVersion=7,
                expiresAt=utcnow_ms() + timedelta(hours=1),
            )
        )
    await s.flush()
    return World(company=company.uuid, user=user.uuid, token=token)


@pytest.fixture
async def make_client(session_factory: async_sessionmaker[AsyncSession]) -> AsyncIterator[Any]:
    clients: list[httpx.AsyncClient] = []

    def build(**settings: Any) -> httpx.AsyncClient:
        app: FastAPI = make_app(NEXTAUTH_SECRET=SECRET, **settings)
        app.state.db = SimpleNamespace(sessions=session_factory)
        c = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, raise_app_exceptions=False), base_url="https://test"
        )
        clients.append(c)
        return c

    yield build
    for c in clients:
        await c.aclose()


def _body(w: World, **kw: Any) -> dict[str, Any]:
    return {"companyUuid": w.company, "identifier": "alice", "password": PASSWORD, **kw}


# ---- login -------------------------------------------------------------------
@needs_db
async def test_login_success_sets_session_cookie_clears_sso_and_works_with_me(
    session_factory: async_sessionmaker[AsyncSession], make_client: Any
) -> None:
    async with session_factory() as s, s.begin():
        w = await _seed(s)
    c = make_client()
    r = await c.post(LOGIN, json=_body(w))
    assert r.status_code == 200
    assert r.json() == {
        "success": True,
        "data": {
            "user": {
                "uuid": w.user,
                "companyUuid": w.company,
                "email": "alice@example.test",
                "name": "Alice",
                "workspaceAdmin": True,
            }
        },
    }
    cookies = r.headers.get_list("set-cookie")
    session_cookie = next(x for x in cookies if x.startswith("user_session=") and "Max-Age=3600" in x)
    assert "HttpOnly" in session_cookie and "SameSite=lax" in session_cookie and "Secure" in session_cookie
    cleared = {x.split("=", 1)[0] for x in cookies if "Max-Age=0" in x}
    assert cleared == {"oidc_access_token", "oidc_refresh_token", "oidc_client_id", "oidc_issuer"}
    token = c.cookies.get(USER_COOKIE)
    assert token is not None
    p = verify_access_token(token, SECRET)
    assert p is not None and p.authType == "local" and p.sessionVersion == 7 and p.oidcSub == f"local_{w.user}"
    me = await c.get("/api/auth/me")
    assert me.status_code == 200
    data = me.json()["data"]
    assert data["user"]["workspaceAdmin"] is True and data["user"]["authType"] == "local"
    assert set(data["user"]) == {"uuid", "email", "name", "avatarSeed", "authType", "workspaceAdmin"}
    assert data["company"] == {"uuid": w.company, "name": "Acme", "localAuthEnabled": True}


@needs_db
@pytest.mark.parametrize("identifier", ["alice", "  ALICE  ", "alice@example.test", "Alice@Example.TEST"])
async def test_login_accepts_normalised_username_or_email(
    session_factory: async_sessionmaker[AsyncSession], make_client: Any, identifier: str
) -> None:
    async with session_factory() as s, s.begin():
        w = await _seed(s)
    assert (await make_client().post(LOGIN, json=_body(w, identifier=identifier))).status_code == 200


@needs_db
@pytest.mark.parametrize(
    "mutate",
    [
        lambda b: {**b, "extra": 1},  # strict object
        lambda b: {k: v for k, v in b.items() if k != "password"},
        lambda b: {**b, "companyUuid": "not-a-uuid"},
        lambda b: {**b, "identifier": ""},
        lambda b: {**b, "identifier": "x" * 255},
        lambda b: {**b, "password": "p" * 257},
        lambda b: {**b, "password": 12345678},
        lambda b: [b],
        lambda b: "string",
        lambda b: None,
    ],
)
async def test_login_body_shape_failures_are_401_invalid_credentials_not_422(
    session_factory: async_sessionmaker[AsyncSession], make_client: Any, mutate: Any
) -> None:
    async with session_factory() as s, s.begin():
        w = await _seed(s)
    payload = json.dumps(mutate(_body(w)))  # json=None would send no body at all (=> 400); a JSON null must be 401
    r = await make_client().post(LOGIN, content=payload, headers={"content-type": "application/json"})
    assert r.status_code == 401
    assert r.json() == {"success": False, "error": {"code": "UNAUTHORIZED", "message": "Invalid credentials"}}


@needs_db
async def test_login_malformed_json_is_400(make_client: Any, session_factory: async_sessionmaker[AsyncSession]) -> None:
    c = make_client()
    for payload in ("{nope", "", "NaN", "[1,"):
        r = await c.post(LOGIN, content=payload, headers={"content-type": "application/json"})
        assert r.status_code == 400 and r.json()["error"] == {"code": "BAD_REQUEST", "message": "Invalid JSON body"}


@needs_db
@pytest.mark.parametrize(
    ("label", "user_kw", "company_kw", "override"),
    [
        ("wrong password", {}, {}, {"password": "wrong-password"}),
        ("unknown identifier", {}, {}, {"identifier": "nobody"}),
        ("short password", {}, {}, {"password": "short"}),
        ("wrong company", {}, {}, {"companyUuid": "00000000-0000-4000-8000-0000000000aa"}),
        ("disabled user", {"status": "disabled"}, {}, {}),
        ("invited user", {"status": "invited"}, {}, {}),
        ("deleted user", {"deletedAt": utcnow_ms()}, {}, {}),
        ("no password hash", {"passwordHash": None}, {}, {}),
        ("company local auth off", {}, {"localAuthEnabled": False}, {}),
        ("company on oidc", {}, {"oidcEnabled": True}, {}),
        ("oidc user cannot use local login", {"authType": "oidc"}, {}, {}),
    ],
)
async def test_login_rejections_are_all_the_same_opaque_401(
    session_factory: async_sessionmaker[AsyncSession],
    make_client: Any,
    label: str,
    user_kw: dict[str, Any],
    company_kw: dict[str, Any],
    override: dict[str, Any],
) -> None:
    async with session_factory() as s, s.begin():
        w = await _seed(s, user_kw=user_kw, company_kw=company_kw)
    r = await make_client().post(LOGIN, json=_body(w, **override))
    assert r.status_code == 401 and r.json()["error"]["message"] == "Invalid credentials", label
    assert "set-cookie" not in r.headers


@needs_db
async def test_login_always_does_bcrypt_work_so_timing_does_not_reveal_accounts(
    session_factory: async_sessionmaker[AsyncSession], make_client: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with session_factory() as s, s.begin():
        w = await _seed(s, user_kw={"status": "disabled"})
    calls: list[str] = []
    real = local_auth._check

    async def spy(password: str, hashed: str) -> bool:
        calls.append(password)
        return await real(password, hashed)

    monkeypatch.setattr(local_auth, "_check", spy)
    c = make_client()
    await c.post(LOGIN, json=_body(w))  # ineligible account, right password
    await c.post(LOGIN, json=_body(w, identifier="ghost"))  # unknown account
    await c.post(LOGIN, json=_body(w, password="short"))  # policy-violating password
    assert len(calls) == 3
    assert calls[2] == "invalid-password"  # never the attacker's string for a policy-violating password


@needs_db
async def test_login_is_throttled_after_ten_attempts_per_identity(
    session_factory: async_sessionmaker[AsyncSession], make_client: Any
) -> None:
    async with session_factory() as s, s.begin():
        w = await _seed(s)
    c = make_client()
    for _ in range(10):
        assert (await c.post(LOGIN, json=_body(w, password="wrong-password"))).status_code == 401
    r = await c.post(LOGIN, json=_body(w, password="wrong-password"))
    assert r.status_code == 429 and 1 <= int(r.headers["retry-after"]) <= 60
    assert r.json() == {
        "success": False,
        "error": {"code": "RATE_LIMITED", "message": "Too many authentication attempts. Please try again shortly."},
    }
    # the throttle key is normalised: same account in different case/whitespace is the same bucket
    assert (await c.post(LOGIN, json=_body(w, identifier=" ALICE "))).status_code == 429
    assert (await c.post(LOGIN, json=_body(w, identifier="bob"))).status_code == 401  # other identity unaffected
    # body-shape failures never reach the throttle (and therefore never lock anyone out)
    assert (await c.post(LOGIN, json={"nope": 1})).status_code == 401


# ---- accept ------------------------------------------------------------------
@needs_db
@pytest.mark.parametrize("purpose", ["invite", "reset"])
async def test_accept_sets_password_revokes_sessions_and_audits(
    session_factory: async_sessionmaker[AsyncSession], make_client: Any, purpose: str
) -> None:
    seen: list[dict[str, Any]] = []
    events.on_account_access_changed(seen.append)
    async with session_factory() as s, s.begin():
        w = await _seed(s, purpose=purpose)
        s.add(
            UserCredentialToken(  # a sibling link that must be destroyed on acceptance
                companyUuid=w.company,
                userUuid=w.user,
                tokenHash="f" * 64,
                purpose="reset",
                sessionVersion=7,
                expiresAt=utcnow_ms() + timedelta(hours=1),
            )
        )
    old_session = create_user_access_token(
        UserSessionPayload(
            userUuid=w.user, companyUuid=w.company, email="a", oidcSub="s", authType="local", sessionVersion=7
        ),
        SECRET,
    )
    c = make_client()
    r = await c.post(ACCEPT, json={"token": w.token, "password": "a-brand-new-password"})
    assert r.status_code == 200 and r.json() == {"success": True, "data": {"accepted": True}}
    assert r.headers["cache-control"] == "no-store" and r.headers["referrer-policy"] == "no-referrer"
    assert "set-cookie" not in r.headers  # accepting never creates a session
    async with session_factory() as s:
        u = (await s.execute(select(User).where(User.uuid == w.user))).scalar_one()
        assert u.status == "active" and u.sessionVersion == 8
        assert u.passwordHash and bcrypt.checkpw(b"a-brand-new-password", u.passwordHash.encode())
        assert u.passwordHash.startswith("$2") and "$12$" in u.passwordHash[:7]
        toks = (
            (await s.execute(select(UserCredentialToken).where(UserCredentialToken.userUuid == w.user))).scalars().all()
        )
        assert [t.purpose for t in toks] == [purpose] and toks[0].usedAt is not None  # sibling deleted, used one kept
        audit = (await s.execute(select(LocalUserAudit).where(LocalUserAudit.targetUuid == w.user))).scalars().all()
        assert [a.action for a in audit] == [f"local_{purpose}_accepted"] and audit[0].actorType == "user"
    assert {"companyUuid": w.company, "userUuid": w.user} in seen  # published only after commit
    # the pre-existing session (sessionVersion 7) is now revoked
    me = await make_client().get("/api/auth/me", headers={"Authorization": f"Bearer {old_session}"})
    assert me.status_code == 401
    # a login with the new password works, the old one does not
    assert (await make_client().post(LOGIN, json=_body(w, password="a-brand-new-password"))).status_code == 200


@needs_db
async def test_accept_link_is_single_use_and_failures_are_opaque(
    session_factory: async_sessionmaker[AsyncSession], make_client: Any
) -> None:
    async with session_factory() as s, s.begin():
        w = await _seed(s, purpose="invite")
    c = make_client()
    ok = await c.post(ACCEPT, json={"token": w.token, "password": "a-brand-new-password"})
    assert ok.status_code == 200
    again = await c.post(ACCEPT, json={"token": w.token, "password": "another-password-1"})
    assert again.status_code == 400
    assert again.json()["error"] == {"code": "BAD_REQUEST", "message": "Invalid or expired credential link"}


@needs_db
@pytest.mark.parametrize(
    "case",
    [
        "expired",
        "used_but_otherwise_valid",
        "bad_purpose",
        "wrong_session_version",
        "company_oidc",
        "user_deleted",
        "invite_but_active",
        "reset_but_invited",
    ],
)
async def test_accept_rejects_stale_or_inconsistent_links(
    session_factory: async_sessionmaker[AsyncSession], make_client: Any, case: str
) -> None:
    purpose = "reset" if case == "reset_but_invited" else "invite"
    async with session_factory() as s, s.begin():
        w = await _seed(s, purpose=purpose)
        h = hashlib.sha256(w.token.encode()).hexdigest()
        if case == "expired":
            await s.execute(update(UserCredentialToken).values(expiresAt=utcnow_ms() - timedelta(seconds=1)))
        if case == "used_but_otherwise_valid":
            await s.execute(update(UserCredentialToken).values(usedAt=utcnow_ms() - timedelta(minutes=1)))
        if case == "bad_purpose":
            await s.execute(update(UserCredentialToken).values(purpose="login"))
        if case == "wrong_session_version":
            await s.execute(update(User).values(sessionVersion=99))
        if case == "company_oidc":
            await s.execute(update(Company).values(oidcEnabled=True))
        if case == "user_deleted":
            await s.execute(update(User).values(deletedAt=utcnow_ms()))
        if case == "invite_but_active":
            await s.execute(update(User).values(status="active"))
        if case == "reset_but_invited":
            await s.execute(update(User).values(status="invited", passwordHash=None))
        assert h
    r = await make_client().post(ACCEPT, json={"token": w.token, "password": "a-brand-new-password"})
    assert r.status_code == 400 and r.json()["error"]["message"] == "Invalid or expired credential link", case


@needs_db
@pytest.mark.parametrize(
    ("body", "message"),
    [
        ({"token": "short", "password": "a-brand-new-password"}, "Invalid or expired credential link"),
        ({"token": "x" * 43 + "!", "password": "a-brand-new-password"}, "Invalid or expired credential link"),
        ({"password": "a-brand-new-password"}, "Invalid or expired credential link"),
        ({"token": "A" * 43, "password": "a-brand-new-password", "extra": 1}, "Invalid or expired credential link"),
        ([], "Invalid or expired credential link"),
        ({"token": "A" * 43}, "Password must contain at least 8 characters and at most 72 UTF-8 bytes"),
        (
            {"token": "A" * 43, "password": "short"},
            "Password must contain at least 8 characters and at most 72 UTF-8 bytes",
        ),
        (
            {"token": "A" * 43, "password": "a-brand-new-password"},
            "Invalid or expired credential link",
        ),  # unknown token
    ],
)
async def test_accept_validation_order_and_messages(make_client: Any, body: Any, message: str) -> None:
    r = await make_client().post(ACCEPT, json=body)
    assert r.status_code == 400 and r.json()["error"]["message"] == message


@needs_db
async def test_accept_is_throttled_per_token_and_never_logs_the_token(
    make_client: Any, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("DEBUG")
    c = make_client()
    tok = "Z" * 43
    for _ in range(10):
        assert (await c.post(ACCEPT, json={"token": tok, "password": "a-brand-new-password"})).status_code == 400
    r = await c.post(ACCEPT, json={"token": tok, "password": "a-brand-new-password"})
    assert r.status_code == 429
    assert "Z" * 43 not in caplog.text and "a-brand-new-password" not in caplog.text


# ---- logout / me / check-default ---------------------------------------------
async def test_logout_clears_every_auth_cookie_and_has_no_data_field() -> None:
    app = make_app(NEXTAUTH_SECRET=SECRET)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://test") as c:
        r = await c.post("/api/auth/logout")
    assert r.status_code == 200 and r.json() == {"success": True}
    cleared = {x.split("=", 1)[0] for x in r.headers.get_list("set-cookie") if "Max-Age=0" in x}
    assert cleared == {
        "oidc_access_token",
        "oidc_refresh_token",
        "oidc_client_id",
        "oidc_issuer",
        "user_session",
        "user_refresh",
    }


@needs_db
async def test_me_requires_a_user_session_not_an_agent_key(
    session_factory: async_sessionmaker[AsyncSession], make_client: Any
) -> None:
    async with session_factory() as s, s.begin():
        w = await _seed(s)
        agent = Agent(name="bot", companyUuid=w.company, roles=["developer"], permissions=[])
        s.add(agent)
        await s.flush()
        key, h, p = generate_api_key()
        s.add(ApiKey(companyUuid=w.company, agentUuid=agent.uuid, keyHash=h, keyPrefix=p))
    c = make_client()
    anon = await c.get("/api/auth/me")
    assert anon.status_code == 401 and anon.json()["error"]["message"] == "Authentication required"
    assert (await c.get("/api/auth/me", headers={"Authorization": f"Bearer {key}"})).status_code == 401


@pytest.mark.parametrize(
    ("kw", "expected"),
    [
        ({}, {"enabled": False, "superAdminCollision": False}),
        ({"DEFAULT_USER": "Admin@Example.test"}, {"enabled": False, "superAdminCollision": False}),  # no password
        (
            {"DEFAULT_USER": "dev@example.test", "DEFAULT_PASSWORD": "x"},
            {"enabled": True, "superAdminCollision": False},
        ),
        (
            {
                "DEFAULT_USER": " Admin@Example.test ",
                "DEFAULT_PASSWORD": "x",
                "SUPER_ADMIN_EMAIL": "ADMIN@example.TEST",
            },
            {"enabled": True, "superAdminCollision": True},
        ),
        (
            {"DEFAULT_PASSWORD": "x", "SUPER_ADMIN_EMAIL": "admin@example.test"},
            {"enabled": False, "superAdminCollision": False},
        ),
    ],
)
async def test_check_default(kw: dict[str, str], expected: dict[str, bool]) -> None:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=make_app(**kw)), base_url="https://test") as c:
        r = await c.get("/api/auth/check-default")
    assert r.status_code == 200 and r.json() == {"success": True, "data": expected}
    assert "example.test" not in r.text  # the email is never echoed back
