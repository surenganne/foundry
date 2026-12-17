"""Phase 5, local-user administration: /api/workspace/users/**, /api/admin/companies/local, .../initial-admin.

All data is synthetic (example.test, throw-away secrets). Needs FOUNDRY_TEST_DATABASE_URL except for the pure tests.
"""

import hashlib
import math
from collections.abc import AsyncIterator
from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import bcrypt
import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.auth.api_key import generate_api_key
from app.auth.tokens import UserSessionPayload, create_admin_token, create_user_access_token
from app.core import events
from app.core.errors import ApiError
from app.core.event_bus import EventBus
from app.core.request import is_safe_integer, js_number
from app.models.hooks import utcnow_ms
from app.models.schema import Agent, ApiKey, Company, LocalUserAudit, User, UserCredentialToken
from app.services import local_users
from tests.conftest import ADMIN_URL, make_app

needs_db = pytest.mark.skipif(not ADMIN_URL, reason="FOUNDRY_TEST_DATABASE_URL not set")
SECRET = "test-secret-not-real-0123456789abcdef"
ADMIN_EMAIL = "root@admin.example.test"
PASSWORD = "correct-horse-battery"
USERS = "/api/workspace/users"
LOCAL = "/api/admin/companies/local"
HASH = bcrypt.hashpw(PASSWORD.encode(), bcrypt.gensalt(4)).decode()
ACCEPT = "/api/auth/local/accept"
GUARD = "Cannot remove the last effective Workspace Admin"


# ---- pure helpers ------------------------------------------------------------
@pytest.mark.parametrize(
    ("text", "expected"),
    [("1", 1), ("", 0), ("  7 ", 7), ("0x10", 16), ("1e2", 100), ("1.5", 1.5), ("-3", -3), ("0b11", 3)],
)
def test_js_number(text: str, expected: float) -> None:
    assert js_number(text) == expected


@pytest.mark.parametrize("text", ["abc", "1 2", "0x", "--1", "1,5", "٣"])
def test_js_number_nan(text: str) -> None:
    assert math.isnan(js_number(text))


def test_safe_integer() -> None:
    assert is_safe_integer(3.0) and is_safe_integer(2**53 - 1)
    assert not is_safe_integer(2**53) and not is_safe_integer(1.5) and not is_safe_integer(float("nan"))
    assert not is_safe_integer(float("inf"))


@pytest.mark.parametrize(
    ("raw", "ok"),
    [("alice", True), ("  Alice.B-1_x ", True), ("ab", False), ("a@b", False), ("-abc", False), ("ünï", False),
     ("a" * 64, True), ("a" * 65, False), ("abc\n", True), ("ab\nc", False)],
)  # fmt: skip
def test_username_rules(raw: str, ok: bool) -> None:
    if ok:
        assert local_users.normalize_local_username(raw) == raw.strip().lower()
    else:
        with pytest.raises(ApiError, match="Username"):
            local_users.normalize_local_username(raw)


@pytest.mark.parametrize(
    ("raw", "ok"),
    [("a@b.co", True), ("A+b@X-y.io", True), ("a@b", False), ("a..b@x.de", False), ("a@x.de.", False),
     ("a@-x.io", False), ("a b@x.de", False), ("a@b.c", False), ("ünï@x.de", False), ("x@x.de\n", True),
     (("a" * 250) + "@x.de", False)],
)  # fmt: skip
def test_email_rules(raw: str, ok: bool) -> None:
    if ok:
        assert local_users.normalize_local_email(raw) == raw.strip().lower()
    else:
        with pytest.raises(ApiError, match="email"):
            local_users.normalize_local_email(raw)


# ---- fixtures ----------------------------------------------------------------
@pytest.fixture
async def env(session_factory: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Any]:
    clients: list[httpx.AsyncClient] = []
    seen: list[dict[str, Any]] = []
    monkeypatch.setattr(events, "event_bus", EventBus())  # isolate from other tests' listeners
    events.on_account_access_changed(seen.append)

    def build(*, user: SimpleNamespace | None = None, admin: bool = False, key: str | None = None) -> httpx.AsyncClient:
        app: FastAPI = make_app(NEXTAUTH_SECRET=SECRET, SUPER_ADMIN_EMAIL=ADMIN_EMAIL)
        app.state.db = SimpleNamespace(sessions=session_factory)
        c = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, raise_app_exceptions=False), base_url="https://test"
        )
        if user is not None:
            c.cookies.set("user_session", cookie_for(user))
        if admin:
            c.cookies.set("admin_session", create_admin_token(ADMIN_EMAIL, SECRET))
        if key:
            c.headers["Authorization"] = f"Bearer {key}"
        clients.append(c)
        return c

    yield SimpleNamespace(build=build, sf=session_factory, events=seen)
    for c in clients:
        await c.aclose()


def cookie_for(u: SimpleNamespace) -> str:
    return create_user_access_token(
        UserSessionPayload(
            userUuid=u.uuid, companyUuid=u.company, email=u.email, oidcSub="local_x", authType="local",
            sessionVersion=u.sv,
        ),
        SECRET,
    )  # fmt: skip


async def _company(sf: async_sessionmaker[AsyncSession], **kw: Any) -> str:
    async with sf() as s, s.begin():
        c = Company(name="Acme", **{"localAuthEnabled": True, "oidcEnabled": False, **kw})
        s.add(c)
        await s.flush()
        return c.uuid


async def _user(sf: async_sessionmaker[AsyncSession], company: str, username: str, **kw: Any) -> SimpleNamespace:
    fields: dict[str, Any] = {
        "oidcSub": f"local_{username}", "authType": "local", "username": username,
        "localEmail": f"{username}@example.test", "email": f"{username}@example.test", "name": username.title(),
        "workspaceAdmin": False, "status": "active", "passwordHash": HASH, "sessionVersion": 3,
    }  # fmt: skip
    fields.update(kw)
    async with sf() as s, s.begin():
        u = User(companyUuid=company, **fields)
        s.add(u)
        await s.flush()
        return SimpleNamespace(uuid=u.uuid, company=company, email=u.email, sv=u.sessionVersion, username=username)


async def _world(sf: async_sessionmaker[AsyncSession]) -> SimpleNamespace:
    company = await _company(sf)
    admin = await _user(sf, company, "boss", workspaceAdmin=True)
    return SimpleNamespace(company=company, admin=admin)


async def _row(sf: async_sessionmaker[AsyncSession], uuid: str) -> User:
    async with sf() as s:
        return (await s.execute(select(User).where(User.uuid == uuid))).scalar_one()


async def _tokens(sf: async_sessionmaker[AsyncSession], uuid: str) -> list[UserCredentialToken]:
    async with sf() as s:
        q = select(UserCredentialToken).where(UserCredentialToken.userUuid == uuid)
        return list((await s.execute(q)).scalars())


async def _audits(sf: async_sessionmaker[AsyncSession], target: str) -> list[str]:
    async with sf() as s:
        q = select(LocalUserAudit.action).where(LocalUserAudit.targetUuid == target).order_by(LocalUserAudit.createdAt)
        return list((await s.execute(q)).scalars())


async def _count(sf: async_sessionmaker[AsyncSession], model: Any, *where: Any) -> int:
    async with sf() as s:
        return (await s.execute(select(func.count()).select_from(model).where(*where))).scalar_one()


def _token_of(link: dict[str, Any]) -> str:
    prefix = "/login/local/accept?token="
    assert link["url"].startswith(prefix)
    token: str = link["url"][len(prefix) :]
    assert len(token) == 43
    return token


def _msg(r: httpx.Response) -> tuple[int, str]:
    return r.status_code, r.json()["error"]["message"]


# ---- auth gating and validation order ---------------------------------------------------------------------------
@needs_db
async def test_workspace_routes_require_authentication(env: Any) -> None:
    anon = env.build()
    calls = [("GET", USERS), ("POST", USERS), ("PATCH", f"{USERS}/x"), ("DELETE", f"{USERS}/x"),
             ("POST", f"{USERS}/x/credentials")]  # fmt: skip
    for method, url in calls:
        r = await anon.request(method, url, json={})
        assert _msg(r) == (401, "Authentication required")


@needs_db
async def test_only_active_local_workspace_admins_of_a_local_company_may_manage(env: Any) -> None:
    w = await _world(env.sf)
    member = await _user(env.sf, w.company, "member")
    invited_admin = await _user(env.sf, w.company, "inv", workspaceAdmin=True, status="invited", passwordHash=None)
    async with env.sf() as s, s.begin():
        agent = Agent(companyUuid=w.company, name="bot", roles=["pm_agent"], permissions=[], ownerUuid=w.admin.uuid)
        s.add(agent)
        await s.flush()
        key, kh, kp = generate_api_key()
        s.add(ApiKey(companyUuid=w.company, agentUuid=agent.uuid, keyHash=kh, keyPrefix=kp, name="k"))
    calls = [
        ("GET", USERS, None),
        ("POST", USERS, {"username": "newbie", "email": "n@example.test"}),
        ("PATCH", f"{USERS}/{member.uuid}", {"name": "X"}),
        ("DELETE", f"{USERS}/{member.uuid}", None),
        ("POST", f"{USERS}/{member.uuid}/credentials", {"purpose": "reset"}),
    ]
    for client in (env.build(user=member), env.build(key=key)):
        for method, url, body in calls:
            r = await client.request(method, url, json=body)
            assert r.status_code == 403, (method, url, r.text)
            assert r.json()["error"] == {"code": "FORBIDDEN", "message": "Active local Workspace Admin required"}
    # an invited admin has no session at all (inactive users never authenticate)
    assert (await env.build(user=invited_admin).get(USERS)).status_code == 401
    # an admin whose company has since turned OIDC-only is locked out too
    oidc_company = await _company(env.sf, localAuthEnabled=False, oidcEnabled=True)
    other = await _user(env.sf, oidc_company, "ghost", workspaceAdmin=True)
    assert (await env.build(user=other).get(USERS)).status_code in (401, 403)
    assert await _count(env.sf, User, User.username == "newbie") == 0


@needs_db
async def test_validation_runs_before_the_admin_check_and_json_errors_are_400(env: Any) -> None:
    w = await _world(env.sf)
    member = await _user(env.sf, w.company, "member")
    c = env.build(user=member)
    r = await c.post(USERS, content=b"{nope", headers={"content-type": "application/json"})
    assert _msg(r) == (400, "Invalid JSON body")
    r = await c.post(USERS, json={"username": "x", "email": "x@example.test", "extra": 1})
    assert _msg(r) == (400, "Invalid account input")
    r = await c.post(USERS, json={"username": "a@b", "email": "x@example.test"})
    assert r.status_code == 400 and r.json()["error"]["message"].startswith("Username must be")
    r = await c.post(USERS, json={"email": "x@example.test"})  # key missing: zod 4 rejects the shape itself
    assert _msg(r) == (400, "Invalid account input")
    r = await c.post(USERS, json={"username": None, "email": None})  # key present: normalisation speaks
    assert r.json()["error"]["message"] == "Username is required"
    r = await c.post(USERS, json={"username": "abc", "email": 7})
    assert r.json()["error"]["message"] == "Email is required"
    r = await c.post(USERS, json={"username": "abc", "email": "nope"})
    assert r.json()["error"]["message"] == "Valid email is required"
    r = await c.post(USERS, json={"username": "abc", "email": "ok@example.test"})
    assert r.status_code == 403  # shape valid -> now the admin check


# ---- create / list ---------------------------------------------------------------------------------------------
@needs_db
async def test_create_user_issues_a_single_use_link_stores_only_its_hash_and_audits(env: Any) -> None:
    w = await _world(env.sf)
    c = env.build(user=w.admin)
    body = {"username": "  Newbie ", "email": " New@Example.Test ", "name": "  Neo  ", "workspaceAdmin": True}
    r = await c.post(USERS, json=body)
    assert r.status_code == 200
    assert r.headers["cache-control"] == "no-store" and r.headers["referrer-policy"] == "no-referrer"
    data = r.json()["data"]
    user, link = data["user"], data["credentialLink"]
    assert user["username"] == "newbie" and user["email"] == "new@example.test" and user["name"] == "Neo"
    assert user["status"] == "invited" and user["workspaceAdmin"] is True and user["companyUuid"] == w.company
    assert set(user) == {"uuid", "companyUuid", "username", "email", "name", "workspaceAdmin", "status", "createdAt"}
    assert link["purpose"] == "invite" and link["expiresAt"].endswith("Z")
    token = _token_of(link)
    (row,) = await _tokens(env.sf, user["uuid"])
    assert row.tokenHash == hashlib.sha256(token.encode()).hexdigest() and token not in row.tokenHash
    assert timedelta(hours=23, minutes=59) < row.expiresAt - utcnow_ms() <= timedelta(hours=24)
    assert row.sessionVersion == (await _row(env.sf, user["uuid"])).sessionVersion and row.purpose == "invite"
    assert await _audits(env.sf, user["uuid"]) == ["local_user_created"]
    assert env.events == []  # creating an account changes nobody's access
    # the link really works end to end, and is single use
    acc = env.build()
    assert (await acc.post(ACCEPT, json={"token": token, "password": PASSWORD})).status_code == 200
    assert (await acc.post(ACCEPT, json={"token": token, "password": PASSWORD})).status_code == 400
    assert (await _row(env.sf, user["uuid"])).status == "active"


@needs_db
async def test_create_rejects_duplicates_in_the_workspace_only_and_rolls_back(env: Any) -> None:
    w = await _world(env.sf)
    other_company = await _company(env.sf)
    await _user(env.sf, other_company, "shared")
    c = env.build(user=w.admin)
    ok = await c.post(USERS, json={"username": "shared", "email": "shared@example.test"})
    assert ok.status_code == 200  # same username in ANOTHER workspace is fine
    for body in (
        {"username": "SHARED", "email": "different@example.test"},
        {"username": "different", "email": "Shared@example.test"},
    ):
        r = await c.post(USERS, json=body)
        expected = {"code": "CONFLICT", "message": "Username or email already exists in this workspace"}
        assert (r.status_code, r.json()["error"]) == (409, expected)
    async with env.sf() as s:
        names = set((await s.execute(select(User.username).where(User.companyUuid == w.company))).scalars())
    assert names == {"boss", "shared"}  # the failed attempts left no half-created user
    assert await _count(env.sf, UserCredentialToken, UserCredentialToken.companyUuid == w.company) == 1


@needs_db
async def test_list_is_scoped_ordered_paginated_and_validated(env: Any) -> None:
    w = await _world(env.sf)
    other = await _company(env.sf)
    await _user(env.sf, other, "alien")
    gone = await _user(env.sf, w.company, "gone", status="deleted", deletedAt=utcnow_ms())
    oidc = await _user(env.sf, w.company, "sso", authType="oidc")
    for i in range(3):
        await _user(env.sf, w.company, f"user{i}")
    c = env.build(user=w.admin)
    r = await c.get(USERS)
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store" and "referrer-policy" not in r.headers
    uuids = {u["uuid"] for u in r.json()["data"]}
    assert {u["username"] for u in r.json()["data"]} == {"boss", "user0", "user1", "user2"}
    assert r.json()["meta"] == {"page": 1, "pageSize": 20, "total": 4}
    assert gone.uuid not in uuids and oidc.uuid not in uuids
    r = await c.get(USERS, params={"page": "2", "pageSize": "3"})
    assert len(r.json()["data"]) == 1 and r.json()["meta"] == {"page": 2, "pageSize": 3, "total": 4}
    bad_queries = [{"page": "0"}, {"page": "1.5"}, {"page": "abc"}, {"page": ""}, {"pageSize": "101"},
                   {"pageSize": "0"}, {"pageSize": "-1"}, {"page": "9007199254740992"}]  # fmt: skip
    for q in bad_queries:
        r = await c.get(USERS, params=q)
        assert _msg(r) == (400, "Invalid pagination"), q
    r = await c.get(USERS + "?page=2&page=1&pageSize=2")
    assert r.json()["meta"]["page"] == 2  # first value wins, like URLSearchParams.get


# ---- update ----------------------------------------------------------------------------------------------------
@needs_db
async def test_update_revokes_sessions_and_links_and_reissues_for_invited(env: Any) -> None:
    w = await _world(env.sf)
    victim = await _user(env.sf, w.company, "victim")
    c = env.build(user=w.admin)
    patch = {"name": "  Renamed ", "email": "NEW@example.test", "username": "Victim2"}
    r = await c.patch(f"{USERS}/{victim.uuid}", json=patch)
    assert r.status_code == 200 and r.headers["referrer-policy"] == "no-referrer"
    data = r.json()["data"]
    assert data["user"]["name"] == "Renamed" and data["user"]["email"] == "new@example.test"
    assert "credentialLink" not in data
    row = await _row(env.sf, victim.uuid)
    assert (row.username, row.localEmail, row.email) == ("victim2", "new@example.test", "new@example.test")
    assert row.sessionVersion == 4
    assert env.events == [{"companyUuid": w.company, "userUuid": victim.uuid}]
    assert await _audits(env.sf, victim.uuid) == ["local_user_updated"]
    # the victim's old session cookie (sessionVersion 3) no longer authenticates
    assert (await env.build(user=victim).get("/api/auth/me")).status_code == 401
    # invited users get a fresh link and the old one dies
    invited = await _user(env.sf, w.company, "pending", status="invited", passwordHash=None)
    first = (await c.post(f"{USERS}/{invited.uuid}/credentials", json={"purpose": "invite"})).json()["data"]
    second = (await c.patch(f"{USERS}/{invited.uuid}", json={"name": "Pending"})).json()["data"]
    t1, t2 = _token_of(first["credentialLink"]), _token_of(second["credentialLink"])
    assert t1 != t2
    (only,) = await _tokens(env.sf, invited.uuid)
    assert only.tokenHash == hashlib.sha256(t2.encode()).hexdigest()
    assert (await env.build().post(ACCEPT, json={"token": t1, "password": PASSWORD})).status_code == 400


@needs_db
async def test_update_status_and_shape_rules(env: Any) -> None:
    w = await _world(env.sf)
    c = env.build(user=w.admin)
    invited = await _user(env.sf, w.company, "pending", status="invited", passwordHash=None)
    r = await c.patch(f"{USERS}/{invited.uuid}", json={"status": "active"})
    assert _msg(r) == (400, "Accept an invitation before activating this user")
    # disabling an active user, then re-enabling, restores access
    member = await _user(env.sf, w.company, "member")
    r = await c.patch(f"{USERS}/{member.uuid}", json={"status": "disabled"})
    assert r.json()["data"]["user"]["status"] == "disabled"
    r = await c.patch(f"{USERS}/{member.uuid}", json={"status": "active"})
    assert r.json()["data"]["user"]["status"] == "active"
    # a disabled never-activated invitation returns as invited (with a link), never as an active passwordless account
    ghost = await _user(env.sf, w.company, "ghost", status="disabled", passwordHash=None)
    d = (await c.patch(f"{USERS}/{ghost.uuid}", json={"status": "active"})).json()["data"]
    assert d["user"]["status"] == "invited" and d["credentialLink"]["purpose"] == "invite"
    bad_bodies = [{}, {"status": "deleted"}, {"status": "invited"}, {"name": ""}, {"name": "   "}, {"name": None},
                  {"name": "x" * 201}, {"workspaceAdmin": "yes"}, {"username": 5}, {"email": None}, {"extra": 1},
                  [], "x"]  # fmt: skip
    for bad in bad_bodies:
        r = await c.patch(f"{USERS}/{member.uuid}", json=bad)
        assert _msg(r) == (400, "Invalid account input"), bad
    assert (await c.patch(f"{USERS}/{member.uuid}", json={"name": "x" * 200})).status_code == 200


@needs_db
async def test_update_duplicate_identity_is_409_and_changes_nothing(env: Any) -> None:
    w = await _world(env.sf)
    await _user(env.sf, w.company, "aaa")
    b = await _user(env.sf, w.company, "bbb")
    c = env.build(user=w.admin)
    r = await c.patch(f"{USERS}/{b.uuid}", json={"name": "Changed", "username": "aaa"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "CONFLICT"
    row = await _row(env.sf, b.uuid)
    assert (row.username, row.name, row.sessionVersion) == ("bbb", "Bbb", 3)
    assert await _audits(env.sf, b.uuid) == [] and env.events == []


@needs_db
async def test_last_effective_workspace_admin_can_never_be_removed_demoted_or_disabled(env: Any) -> None:
    w = await _world(env.sf)
    c = env.build(user=w.admin)
    for patch in ({"workspaceAdmin": False}, {"status": "disabled"}):
        r = await c.patch(f"{USERS}/{w.admin.uuid}", json=patch)
        assert _msg(r) == (409, GUARD), patch
    assert _msg(await c.delete(f"{USERS}/{w.admin.uuid}")) == (409, GUARD)
    row = await _row(env.sf, w.admin.uuid)
    assert (row.workspaceAdmin, row.status, row.deletedAt, row.sessionVersion) == (True, "active", None, 3)
    # an invited / disabled admin does not count as "another admin"
    await _user(env.sf, w.company, "inv", workspaceAdmin=True, status="invited", passwordHash=None)
    await _user(env.sf, w.company, "off", workspaceAdmin=True, status="disabled")
    assert (await c.delete(f"{USERS}/{w.admin.uuid}")).status_code == 409
    # an edit that keeps admin rights is fine
    assert (await c.patch(f"{USERS}/{w.admin.uuid}", json={"name": "Boss", "workspaceAdmin": True})).status_code == 200
    w.admin.sv += 1  # every self-edit bumps sessionVersion, which also signs the editor out
    c = env.build(user=w.admin)
    # once a second effective admin exists the first may step down - and the second then becomes the last
    second = await _user(env.sf, w.company, "second", workspaceAdmin=True)
    assert (await c.patch(f"{USERS}/{w.admin.uuid}", json={"workspaceAdmin": False})).status_code == 200
    assert (await env.build(user=second).delete(f"{USERS}/{second.uuid}")).status_code == 409


@needs_db
async def test_guard_also_protects_a_pending_initial_admin(env: Any) -> None:
    r = await env.build(admin=True).post(
        LOCAL, json={"name": "Solo", "initialAdmin": {"username": "founder", "email": "f@example.test"}}
    )
    assert r.status_code == 200
    # nobody can act yet (an invited admin cannot sign in), so exercise the guard directly through the service
    async with env.sf() as s:
        user = (await s.execute(select(User).where(User.username == "founder"))).scalar_one()
        await local_users._guard_last_admin(s, user, next_admin=True, next_status="invited")
        for admin, status in ((False, "invited"), (True, "disabled")):
            with pytest.raises(ApiError, match="last effective"):
                await local_users._guard_last_admin(s, user, next_admin=admin, next_status=status)


# ---- delete / credentials -----------------------------------------------------------------------------------------
@needs_db
async def test_remove_tombstones_releases_identifiers_and_is_tenant_scoped(env: Any) -> None:
    w = await _world(env.sf)
    other = await _company(env.sf)
    stranger = await _user(env.sf, other, "stranger")
    victim = await _user(env.sf, w.company, "victim", workspaceAdmin=True)
    async with env.sf() as s, s.begin():
        s.add(
            UserCredentialToken(
                companyUuid=w.company, userUuid=victim.uuid, tokenHash="h" * 64, purpose="reset", sessionVersion=3,
                expiresAt=utcnow_ms() + timedelta(hours=1),
            )
        )  # fmt: skip
    c = env.build(user=w.admin)
    r = await c.delete(f"{USERS}/{victim.uuid}")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store" and "referrer-policy" not in r.headers
    assert r.json()["data"]["user"]["status"] == "deleted" and set(r.json()["data"]) == {"user"}
    row = await _row(env.sf, victim.uuid)
    assert row.status == "deleted" and row.deletedAt is not None and row.sessionVersion == 4
    assert (row.username, row.localEmail, row.passwordHash, row.workspaceAdmin) == (None, None, None, False)
    assert await _tokens(env.sf, victim.uuid) == []
    assert await _audits(env.sf, victim.uuid) == ["local_user_removed"]
    assert env.events == [{"companyUuid": w.company, "userUuid": victim.uuid}]
    # the removed user can no longer sign in, the name is free again, and a second delete is a 404
    assert (await env.build(user=victim).get("/api/auth/me")).status_code == 401
    assert (await c.post(USERS, json={"username": "victim", "email": "victim@example.test"})).status_code == 200
    assert (await c.delete(f"{USERS}/{victim.uuid}")).status_code == 404
    # another tenant's user is invisible: 404 for every verb, and untouched
    cross = [("PATCH", f"{USERS}/{stranger.uuid}", {"name": "pwn"}), ("DELETE", f"{USERS}/{stranger.uuid}", None),
             ("POST", f"{USERS}/{stranger.uuid}/credentials", {"purpose": "reset"})]  # fmt: skip
    for method, url, body in cross:
        r = await c.request(method, url, json=body)
        assert (r.status_code, r.json()["error"]) == (404, {"code": "NOT_FOUND", "message": "Local user not found"})
    assert (await _row(env.sf, stranger.uuid)).sessionVersion == 3


@needs_db
async def test_issue_credential_rules_and_one_live_link_at_a_time(env: Any) -> None:
    w = await _world(env.sf)
    c = env.build(user=w.admin)
    member = await _user(env.sf, w.company, "member")
    pending = await _user(env.sf, w.company, "pending", status="invited", passwordHash=None)
    msg = "Invitation requires an invited user; reset requires an active user"
    assert _msg(await c.post(f"{USERS}/{member.uuid}/credentials", json={"purpose": "invite"})) == (400, msg)
    assert _msg(await c.post(f"{USERS}/{pending.uuid}/credentials", json={"purpose": "reset"})) == (400, msg)
    bad_purposes: list[Any] = [{}, {"purpose": "other"}, {"purpose": "reset", "x": 1}, {"purpose": None}, []]
    for bad in bad_purposes:
        r = await c.post(f"{USERS}/{member.uuid}/credentials", json=bad)
        assert _msg(r) == (400, "Invalid account input"), bad
    one = (await c.post(f"{USERS}/{member.uuid}/credentials", json={"purpose": "reset"})).json()["data"]
    two = (await c.post(f"{USERS}/{member.uuid}/credentials", json={"purpose": "reset"})).json()["data"]
    t1, t2 = _token_of(one["credentialLink"]), _token_of(two["credentialLink"])
    assert one["credentialLink"]["purpose"] == "reset" and t1 != t2
    assert (await _row(env.sf, member.uuid)).sessionVersion == 5  # each issuance revokes live sessions
    (live,) = await _tokens(env.sf, member.uuid)
    assert live.tokenHash == hashlib.sha256(t2.encode()).hexdigest() and live.purpose == "reset"
    acc = env.build()
    assert (await acc.post(ACCEPT, json={"token": t1, "password": PASSWORD})).status_code == 400
    assert (await acc.post(ACCEPT, json={"token": t2, "password": "brand-new-password"})).status_code == 200
    assert await _audits(env.sf, member.uuid) == ["local_reset_issued", "local_reset_issued", "local_reset_accepted"]
    assert len(env.events) == 3 and all(e["userUuid"] == member.uuid for e in env.events)


# ---- bootstrap + initial admin ----------------------------------------------------------------------------------
@needs_db
async def test_bootstrap_requires_super_admin_validates_and_creates_everything_atomically(env: Any) -> None:
    plain_admin = await _user(env.sf, await _company(env.sf), "u", workspaceAdmin=True)
    for client in (env.build(), env.build(user=plain_admin)):
        r = await client.post(LOCAL, json={})
        assert _msg(r) == (401, "Super Admin authentication required")
    c = env.build(admin=True)
    ok_admin = {"username": "abc", "email": "a@b.co"}
    bad = [{}, {"name": "A"}, {"name": "", "initialAdmin": {}},
           {"name": "A", "initialAdmin": {**ok_admin, "workspaceAdmin": True}},
           {"name": "A", "initialAdmin": "x"}, {"name": "A", "initialAdmin": ok_admin, "x": 1}, []]  # fmt: skip
    for body in bad:
        assert _msg(await c.post(LOCAL, json=body)) == (400, "Invalid account input"), body
    r = await c.post(LOCAL, json={"name": "A", "initialAdmin": {"username": "x", "email": "a@b.co"}})
    assert r.json()["error"]["message"].startswith("Username must be")
    assert await _count(env.sf, Company, Company.name == "A") == 0
    body = {"name": "  Fresh  ", "initialAdmin": {"username": "Founder", "email": "F@Example.test", "name": ""}}
    r = await c.post(LOCAL, json=body)
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    assert r.headers["referrer-policy"] == "no-referrer"
    d = r.json()["data"]
    assert d["company"] == {
        "uuid": d["company"]["uuid"],
        "name": "Fresh",
        "localAuthEnabled": True,
        "oidcEnabled": False,
    }
    assert d["user"]["workspaceAdmin"] is True and d["user"]["status"] == "invited" and d["user"]["name"] is None
    assert d["credentialLink"]["purpose"] == "invite"
    assert await _audits(env.sf, d["user"]["uuid"]) == ["local_workspace_bootstrapped"]
    async with env.sf() as s:
        q = select(LocalUserAudit).where(LocalUserAudit.targetUuid == d["user"]["uuid"])
        audit = (await s.execute(q)).scalar_one()
    assert (audit.actorType, audit.actorUuid) == ("super_admin", ADMIN_EMAIL)


@needs_db
async def test_initial_admin_lifecycle_reinvite_replace_revoke_and_lockout_after_acceptance(env: Any) -> None:
    c = env.build(admin=True)
    first_admin = {"username": "first", "email": "first@example.test"}
    d = (await c.post(LOCAL, json={"name": "Co", "initialAdmin": first_admin})).json()["data"]
    company, first = d["company"]["uuid"], d["user"]["uuid"]
    url = f"/api/admin/companies/{company}/initial-admin"
    plain_admin = await _user(env.sf, await _company(env.sf), "u", workspaceAdmin=True)
    for client in (env.build(), env.build(user=plain_admin)):
        assert (await client.get(url)).status_code == 401 and (await client.post(url, json={})).status_code == 401
    r = await c.get(url)
    assert r.headers["cache-control"] == "no-store" and r.headers["referrer-policy"] == "no-referrer"
    assert r.json()["data"] == {"user": d["user"], "manageable": True}
    # optimistic-concurrency guard
    r = await c.post(url, json={"action": "reinvite", "expectedUserUuid": "someone-else"})
    assert _msg(r) == (409, "Initial admin setup has changed or is no longer manageable")
    # reinvite replaces the link and revokes the old one
    old = _token_of(d["credentialLink"])
    again = (await c.post(url, json={"action": "reinvite", "expectedUserUuid": first})).json()["data"]
    assert again["manageable"] is True and _token_of(again["credentialLink"]) != old
    assert (await env.build().post(ACCEPT, json={"token": old, "password": PASSWORD})).status_code == 400
    # replace tombstones the old identity and frees its username
    r = await c.post(url, json={"action": "replace", "expectedUserUuid": first, "initialAdmin": first_admin})
    assert r.status_code == 200
    second = r.json()["data"]["user"]["uuid"]
    assert second != first and (await _row(env.sf, first)).status == "deleted"
    expected_history = ["local_workspace_bootstrapped", "local_initial_admin_reinvited", "local_initial_admin_revoked"]
    assert await _audits(env.sf, first) == expected_history
    # revoke leaves no admin; replace with expectedUserUuid=null then recreates one
    assert (await c.post(url, json={"action": "revoke", "expectedUserUuid": first})).status_code == 409  # stale
    r = await c.post(url, json={"action": "revoke", "expectedUserUuid": second})
    assert r.json()["data"] == {"user": None, "manageable": True}
    assert (await c.get(url)).json()["data"] == {"user": None, "manageable": True}
    third_admin = {"username": "third", "email": "third@example.test", "name": "T"}
    r = await c.post(url, json={"action": "replace", "expectedUserUuid": None, "initialAdmin": third_admin})
    third = r.json()["data"]
    assert third["user"]["name"] == "T"
    # once the invitation is accepted the Super Admin can no longer touch that workspace's admin
    token = _token_of(third["credentialLink"])
    assert (await env.build().post(ACCEPT, json={"token": token, "password": PASSWORD})).status_code == 200
    assert (await c.get(url)).json()["data"]["manageable"] is False
    for action in ("reinvite", "revoke"):
        r = await c.post(url, json={"action": action, "expectedUserUuid": third["user"]["uuid"]})
        assert r.status_code == 409
    assert (await _row(env.sf, third["user"]["uuid"])).status == "active"
    # defence in depth: even if that admin were somehow back to "invited", the acceptance marker still locks recovery
    async with env.sf() as s, s.begin():
        row = (await s.execute(select(User).where(User.uuid == third["user"]["uuid"]))).scalar_one()
        row.status, row.passwordHash = "invited", None
    assert (await c.get(url)).json()["data"]["manageable"] is False
    assert (await c.post(url, json={"action": "revoke", "expectedUserUuid": third["user"]["uuid"]})).status_code == 409


@needs_db
async def test_initial_admin_input_validation_and_non_local_companies(env: Any) -> None:
    c = env.build(admin=True)
    ok_admin = {"username": "abc", "email": "a@b.co"}
    body = {"name": "Co", "initialAdmin": {"username": "first", "email": "first@example.test"}}
    d = (await c.post(LOCAL, json=body)).json()["data"]
    url = f"/api/admin/companies/{d['company']['uuid']}/initial-admin"
    uid = d["user"]["uuid"]
    bad_bodies = [{}, {"action": "nope"}, {"action": "reinvite"}, {"action": "reinvite", "expectedUserUuid": ""},
                  {"action": "reinvite", "expectedUserUuid": None},
                  {"action": "revoke", "expectedUserUuid": uid, "x": 1},
                  {"action": "replace", "expectedUserUuid": uid},
                  {"action": "replace", "initialAdmin": ok_admin},
                  {"action": "replace", "expectedUserUuid": uid, "initialAdmin": {**ok_admin, "workspaceAdmin": False}},
                  []]  # fmt: skip
    for bad in bad_bodies:
        assert _msg(await c.post(url, json=bad)) == (400, "Invalid account input"), bad
    r = await c.post(url, content=b"nope", headers={"content-type": "application/json"})
    assert r.json()["error"]["message"] == "Invalid JSON body"
    # unknown company and non-local company are both the legacy 403
    oidc = await _company(env.sf, localAuthEnabled=False, oidcEnabled=True)
    for target in (oidc, "00000000-0000-4000-8000-000000000000"):
        r = await c.get(f"/api/admin/companies/{target}/initial-admin")
        assert _msg(r) == (403, "Active local Workspace Admin required")
    # a company that never went through bootstrap has nothing to manage
    plain = await _company(env.sf)
    assert (await c.get(f"/api/admin/companies/{plain}/initial-admin")).json()["data"] == {
        "user": None,
        "manageable": False,
    }
    r = await c.post(
        f"/api/admin/companies/{plain}/initial-admin",
        json={"action": "replace", "expectedUserUuid": None, "initialAdmin": ok_admin},
    )
    assert r.status_code == 409
