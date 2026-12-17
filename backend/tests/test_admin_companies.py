"""Phase 5, admin/companies: CRUD, auth gating, and the complete tenant erase.
Needs FOUNDRY_TEST_DATABASE_URL except for the schema guard.
"""

import datetime
import re
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import Table, func, insert, select, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.auth.api_key import generate_api_key
from app.auth.tokens import UserSessionPayload, create_admin_token, create_user_access_token
from app.models.schema import Agent, ApiKey, Base, Company, Project, User
from app.services import company_admin
from tests.conftest import ADMIN_URL, make_app

needs_db = pytest.mark.skipif(not ADMIN_URL, reason="FOUNDRY_TEST_DATABASE_URL not set")

SECRET = "test-secret-not-real-0123456789abcdef"
ADMIN_EMAIL = "root@admin.example.test"
URL = "/api/admin/companies"


def test_every_table_is_erased_by_company_delete() -> None:
    """A new table must either carry companyUuid or be added to the child rules - never silently survive a delete."""
    assert company_admin.unscoped_child_tables() == company_admin.covered_child_tables()


# ---- fixtures ----------------------------------------------------------------
@pytest.fixture
async def env(session_factory: async_sessionmaker[AsyncSession]) -> AsyncIterator[Any]:
    clients: list[httpx.AsyncClient] = []

    def build(admin: bool = True) -> httpx.AsyncClient:
        app: FastAPI = make_app(NEXTAUTH_SECRET=SECRET, SUPER_ADMIN_EMAIL=ADMIN_EMAIL)
        app.state.db = SimpleNamespace(sessions=session_factory)
        c = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, raise_app_exceptions=False), base_url="https://test"
        )
        if admin:
            c.cookies.set("admin_session", create_admin_token(ADMIN_EMAIL, SECRET))
        clients.append(c)
        return c

    yield SimpleNamespace(build=build, sf=session_factory)
    for c in clients:
        await c.aclose()


async def _company(sf: async_sessionmaker[AsyncSession], **kw: Any) -> str:
    async with sf() as s, s.begin():
        c = Company(name=kw.pop("name", "Acme"), **kw)
        s.add(c)
        await s.flush()
        return c.uuid


# ---- auth gating -------------------------------------------------------------
@needs_db
async def test_every_route_requires_super_admin(env: Any) -> None:
    async with env.sf() as s, s.begin():
        c = Company(name="Acme", oidcEnabled=True)
        s.add(c)
        await s.flush()
        u = User(companyUuid=c.uuid, oidcSub="s", email="a@a.example.test")
        s.add(u)
        await s.flush()
        a = Agent(companyUuid=c.uuid, name="bot", roles=["pm_agent"], permissions=[], ownerUuid=u.uuid)
        s.add(a)
        await s.flush()
        key, kh, kp = generate_api_key()
        s.add(ApiKey(companyUuid=c.uuid, agentUuid=a.uuid, keyHash=kh, keyPrefix=kp, name="k"))
        cu = c.uuid
        uuid = u.uuid
    user_cookie = create_user_access_token(
        UserSessionPayload(userUuid=uuid, companyUuid=cu, email="a@a.example.test", oidcSub="s"), SECRET
    )
    calls = [("GET", URL), ("POST", URL), ("GET", f"{URL}/{cu}"), ("PATCH", f"{URL}/{cu}"), ("DELETE", f"{URL}/{cu}")]
    anon, user, agent = env.build(admin=False), env.build(admin=False), env.build(admin=False)
    user.cookies.set("user_session", user_cookie)
    for client, headers in ((anon, {}), (user, {}), (agent, {"Authorization": f"Bearer {key}"})):
        for method, url in calls:
            r = await client.request(method, url, headers=headers, json={})
            assert (r.status_code, r.json()["error"]["message"]) == (401, "Super Admin authentication required")


# ---- list / create / detail --------------------------------------------------
@needs_db
async def test_list_pagination_counts_and_order(env: Any) -> None:
    for i in range(3):
        cu = await _company(env.sf, name=f"C{i}", createdAt=datetime.datetime(2025, 1, 1 + i))
        async with env.sf() as s, s.begin():
            for j in range(i):
                s.add(User(companyUuid=cu, oidcSub=f"s{j}", email=f"u{j}@c{i}.example.test"))
    c = env.build()
    r = await c.get(URL)
    body = r.json()
    assert [x["name"] for x in body["data"]] == ["C2", "C1", "C0"]  # newest first
    assert [x["userCount"] for x in body["data"]] == [2, 1, 0]
    assert body["meta"] == {"page": 1, "pageSize": 20, "total": 3}
    assert body["data"][0]["createdAt"] == "2025-01-03T00:00:00.000Z"
    assert set(body["data"][0]) == {
        "uuid", "name", "emailDomains", "oidcEnabled", "localAuthEnabled", "userCount", "agentCount", "createdAt",
    }  # fmt: skip
    r = await c.get(URL, params={"page": "2", "pageSize": "2"})
    assert [x["name"] for x in r.json()["data"]] == ["C0"] and r.json()["meta"] == {
        "page": 2,
        "pageSize": 2,
        "total": 3,
    }
    for q in ({"pageSize": "9999"}, {"pageSize": "0"}, {"page": "-4"}, {"page": "abc", "pageSize": "x"}):
        r = await c.get(URL, params=q)
        assert r.status_code == 200 and 1 <= r.json()["meta"]["pageSize"] <= 100 and r.json()["meta"]["page"] >= 1


@needs_db
async def test_create_company(env: Any) -> None:
    c = env.build()
    r = await c.post(
        URL,
        json={
            "name": "  New Co ",
            "emailDomains": ["Example.TEST", "B.test"],
            "oidcIssuer": " https://i.example.test/p ",
            "oidcClientId": " cid ",
        },
    )
    d = r.json()["data"]
    assert r.status_code == 200 and d["name"] == "New Co" and d["emailDomains"] == ["example.test", "b.test"]
    assert (d["oidcIssuer"], d["oidcClientId"], d["oidcEnabled"]) == ("https://i.example.test/p", "cid", True)
    assert d["userCount"] == 0 and d["agentCount"] == 0 and d["createdAt"].endswith("Z")
    r = await c.post(URL, json={"name": "Plain"})
    assert r.json()["data"]["oidcEnabled"] is False and r.json()["data"]["emailDomains"] == []
    r = await c.post(URL, json={"name": "Blank issuer", "oidcIssuer": "  ", "oidcClientId": "x"})
    assert r.status_code == 200 and r.json()["data"]["oidcEnabled"] is False  # trimmed to empty -> not enabled


@needs_db
@pytest.mark.parametrize(
    ("body", "details"),
    [
        ({}, {"name": "Name is required"}),
        ({"name": "   "}, {"name": "Name is required"}),
        ({"name": 5}, {"name": "Name is required"}),
        (
            {"name": "x", "oidcIssuer": "https://i"},
            {"oidcClientId": "Client ID is required when OIDC Issuer is provided"},
        ),
        ({"name": "x", "oidcClientId": "c"}, {"oidcIssuer": "OIDC Issuer is required when Client ID is provided"}),
        ({"name": "x", "emailDomains": "a.test"}, {"emailDomains": "emailDomains must be an array of strings"}),
    ],
)  # fmt: skip
async def test_create_validation(env: Any, body: dict[str, Any], details: dict[str, str]) -> None:
    r = await env.build().post(URL, json=body)
    assert r.status_code == 422 and r.json()["error"]["details"] == details
    assert (await env.build().post(URL, content=b"{")).status_code == 400


@needs_db
async def test_detail_counts_and_404(env: Any) -> None:
    cu = await _company(env.sf, localAuthEnabled=True)
    async with env.sf() as s, s.begin():
        u = User(companyUuid=cu, oidcSub="s", email="a@a.example.test")
        s.add(u)
        await s.flush()
        s.add(Project(companyUuid=cu, name="P", createdByUuid=u.uuid))
    c = env.build()
    d = (await c.get(f"{URL}/{cu}")).json()["data"]
    assert (d["userCount"], d["agentCount"], d["projectCount"], d["localAuthEnabled"]) == (1, 0, 1, True)
    assert d["updatedAt"].endswith("Z")
    r = await c.get(f"{URL}/00000000-0000-4000-8000-000000000999")
    assert (r.status_code, r.json()["error"]["message"]) == (404, "Company not found")


# ---- update ------------------------------------------------------------------
@needs_db
async def test_patch_company(env: Any) -> None:
    cu = await _company(env.sf, emailDomains=["old.test"])
    c = env.build()
    before = (await c.get(f"{URL}/{cu}")).json()["data"]["updatedAt"]
    r = await c.patch(
        f"{URL}/{cu}",
        json={"name": " Renamed ", "emailDomains": ["NEW.test"], "oidcIssuer": "https://i", "oidcClientId": "c",
              "oidcEnabled": True},
    )  # fmt: skip
    d = r.json()["data"]
    assert r.status_code == 200 and d["name"] == "Renamed" and d["emailDomains"] == ["new.test"] and d["oidcEnabled"]
    assert "localAuthEnabled" not in d and d["updatedAt"] >= before
    r = await c.patch(f"{URL}/{cu}", json={"oidcIssuer": None})
    assert r.json()["data"]["oidcIssuer"] is None and r.json()["data"]["name"] == "Renamed"  # absent keys untouched


@needs_db
async def test_patch_rejections_and_order(env: Any) -> None:
    cu = await _company(env.sf)
    c = env.build()
    ghost = "00000000-0000-4000-8000-000000000999"
    r = await c.patch(f"{URL}/{ghost}", content=b"{broken")  # 404 wins over a bad body
    assert (r.status_code, r.json()["error"]["message"]) == (404, "Company not found")
    assert (await c.patch(f"{URL}/{cu}", content=b"{broken")).status_code == 400
    for body in ({"localAuthEnabled": True}, {"localAuthEnabled": False, "name": "x"}, [1], "s"):
        r = await c.patch(f"{URL}/{cu}", json=body)
        assert (r.status_code, r.json()["error"]["message"]) == (
            400,
            "Authentication mode cannot be changed through company editing",
        )
    r = await c.patch(f"{URL}/{cu}", json={"name": "  "})
    assert r.status_code == 422 and r.json()["error"]["details"] == {"name": "Name cannot be empty"}


@needs_db
async def test_local_company_cannot_be_converted_to_oidc(env: Any) -> None:
    cu = await _company(env.sf, localAuthEnabled=True)
    c = env.build()
    for body in (
        {"oidcEnabled": True},
        {"oidcIssuer": "https://i"},
        {"oidcClientId": "c"},
        {"emailDomains": ["a.test"]},
    ):
        r = await c.patch(f"{URL}/{cu}", json=body)
        assert (r.status_code, r.json()["error"]["message"]) == (400, "Local workspaces cannot be converted to OIDC")
    assert (await c.patch(f"{URL}/{cu}", json={"name": "Renamed"})).status_code == 200


# ---- delete: complete erase --------------------------------------------------
CHILD_PARENTS: dict[str, dict[str, str]] = {
    "AcceptanceCriterion": {"taskUuid": "Task"},
    "TaskDependency": {"taskUuid": "Task", "dependsOnUuid": "Task"},
    "AgentTeamMember": {"teamUuid": "AgentTeam"},
    "ElaborationQuestion": {"roundUuid": "ElaborationRound"},
    "SessionTaskCheckin": {"sessionUuid": "AgentSession", "taskUuid": "Task"},
    "DaemonSessionTurn": {"sessionUuid": "DaemonSession"},
    "DaemonTranscriptMessage": {"turnUuid": "DaemonSessionTurn"},
}


def _dummy(col: Any, tag: str, table: str) -> Any:
    t = col.type
    if isinstance(t, ARRAY):
        return []
    if isinstance(t, JSONB) or t.__class__.__name__ in {"JSON", "JSONB"}:
        return {}
    try:
        py = t.python_type
    except NotImplementedError:
        return f"{table}-{col.name}-{tag}"
    if py is bool:
        return False
    if py is int:
        return 0
    if py is float:
        return 0.0
    if py is datetime.datetime:
        return datetime.datetime(2025, 1, 1)
    return f"{table}-{col.name}-{tag}"


def _check_values(table: Table) -> dict[str, str]:
    """First allowed literal of every `col = ANY (ARRAY['a'::text, ...])` CHECK, so dummy rows satisfy enums."""
    found: dict[str, str] = {}
    for con in table.constraints:
        sql = str(getattr(con, "sqltext", ""))
        for col, body in re.findall(r"(\w+) = ANY \(ARRAY\[(.*?)\]\)", sql):
            m = re.search(r"'([^']*)'", body)
            if m:
                found[col] = m.group(1)
    return found


async def _populate(s: AsyncSession, company_uuid: str, tag: str) -> None:
    """One row in EVERY table (generated from the schema, so new tables are covered automatically)."""
    for table in Base.metadata.sorted_tables:
        if table.name == "Company":
            continue
        values: dict[str, Any] = {}
        for col in table.columns:
            if col.primary_key and col.autoincrement is True and col.name == "id":
                continue
            if (col.nullable or col.server_default is not None) and col.name != "uuid":
                continue
            values[col.name] = _dummy(col, tag, table.name)
        values.update({k: v for k, v in _check_values(table).items() if k in values})
        if "companyUuid" in table.c:
            values["companyUuid"] = company_uuid
        values.update({"uuid": f"{table.name}-uuid-{tag}"} if "uuid" in table.c else {})
        for col_name, parent in CHILD_PARENTS.get(table.name, {}).items():
            values[col_name] = f"{parent}-uuid-{tag}"
        await s.execute(insert(table).values(**values))


async def _counts(s: AsyncSession) -> dict[str, int]:
    out: dict[str, int] = {}
    for t in Base.metadata.sorted_tables:
        if isinstance(t, Table) and t.name != "Company":
            out[t.name] = int((await s.execute(select(func.count()).select_from(t))).scalar_one())
    return out


@needs_db
async def test_delete_erases_every_table_and_only_that_tenant(env: Any) -> None:
    victim = await _company(env.sf, name="Victim")
    other = await _company(env.sf, name="Other")
    async with env.sf() as s, s.begin():
        await s.execute(text("SET CONSTRAINTS ALL DEFERRED"))
        await _populate(s, victim, "v")
        await _populate(s, other, "o")
    async with env.sf() as s:
        populated = await _counts(s)
    assert all(n == 2 for n in populated.values()), {k: v for k, v in populated.items() if v != 2}

    r = await env.build().delete(f"{URL}/{victim}")
    assert r.status_code == 200 and r.json() == {"success": True, "data": {"deleted": True}}

    async with env.sf() as s:
        after = await _counts(s)
        companies = (await s.execute(select(Company.uuid))).scalars().all()
    assert companies == [other]
    leftovers = {k: v for k, v in after.items() if v != 1}
    assert not leftovers, f"rows of the deleted tenant (or the other tenant's) wrong in: {leftovers}"
    assert (await env.build().get(f"{URL}/{victim}")).status_code == 404
    assert (await env.build().delete(f"{URL}/{victim}")).status_code == 404
