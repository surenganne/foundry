"""Connector REST API: permission matrix, connections, OAuth state, project links, task badges. Synthetic data."""

import uuid
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import httpx
import jwt
import pytest
from sqlalchemy import select

from app.auth.context import AgentAuthContext, UserAuthContext
from app.auth.dependencies import get_session, require_auth
from app.integrations import registry
from app.integrations.testing import FakeProvider
from app.models.schema import (
    ExternalLink,
    IntegrationConnection,
    IntegrationInbound,
    IntegrationOutbox,
    IntegrationProjectLink,
)
from app.services import integrations as svc
from tests.conftest import ADMIN_URL, make_app
from tests.test_integrations_engine import CRYPTO, KEY, MAPPING, add_task, get, setup
from tests.test_project_groups import SF

pytestmark = pytest.mark.skipif(not ADMIN_URL, reason="FOUNDRY_TEST_DATABASE_URL not set")
LINEAR_APP = {"LINEAR_CLIENT_ID": "cid", "LINEAR_CLIENT_SECRET": "csecret"}


@pytest.fixture
def fake() -> Iterator[FakeProvider]:
    provider = FakeProvider("linear")
    registry.register(provider)
    yield provider
    registry.unregister("linear")


async def api(sf: SF, auth: Any, **settings: Any) -> tuple[httpx.AsyncClient, dict[str, Any], Any]:
    base = {"INTEGRATIONS_ENCRYPTION_KEY": KEY, "PUBLIC_BASE_URL": "https://foundry.example.com", **LINEAR_APP}
    app = make_app(**{**base, **settings})

    async def _session() -> Any:
        async with sf() as s:
            yield s

    who = {"auth": auth}
    app.dependency_overrides[get_session] = _session
    app.dependency_overrides[require_auth] = lambda: who["auth"]
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t"), who, app


def admin(w: SimpleNamespace) -> UserAuthContext:
    return UserAuthContext(company_uuid=w.c, actor_uuid=w.u[0])  # oldest user == implicit company admin


def member(w: SimpleNamespace) -> UserAuthContext:
    return UserAuthContext(company_uuid=w.c, actor_uuid=w.u[2])


def foreign_admin(w: SimpleNamespace) -> UserAuthContext:
    return UserAuthContext(company_uuid=w.d, actor_uuid=w.outsider)


def agent(w: SimpleNamespace) -> AgentAuthContext:
    return AgentAuthContext(
        company_uuid=w.c, actor_uuid=str(uuid.uuid4()), agent_name="bot", permissions=["task:read", "task:write"]
    )


TOKEN = {"provider": "linear", "credentials": {"token": "good-token"}}


# ---- permissions ----------------------------------------------------------------------------------
async def test_permission_matrix(session_factory: SF, fake: FakeProvider) -> None:
    sf = session_factory
    w = await setup(sf)
    link = (await get(sf, IntegrationProjectLink, connectionUuid=w.conn)).uuid
    t = await add_task(sf, w)
    routes = [
        ("GET", "/api/integrations/providers", None),
        ("GET", "/api/integrations/connections", None),
        ("POST", "/api/integrations/connections", TOKEN),
        ("DELETE", f"/api/integrations/connections/{w.conn}", None),
        ("POST", f"/api/integrations/connections/{w.conn}/retry", None),
        ("GET", f"/api/integrations/connections/{w.conn}/containers", None),
        ("GET", f"/api/integrations/connections/{w.conn}/containers/c1/statuses", None),
        ("GET", "/api/integrations/oauth/linear/start", None),
        ("GET", "/api/integrations/oauth/linear/callback?code=x&state=y", None),
        ("GET", f"/api/projects/{w.project}/integrations", None),
        ("PUT", f"/api/projects/{w.project}/integrations", {"connectionUuid": w.conn, "externalContainerId": "c1"}),
        ("POST", f"/api/projects/{w.project}/integrations/{link}/sync", None),
        ("DELETE", f"/api/projects/{w.project}/integrations/{link}", None),
        ("GET", f"/api/tasks/{t}/external-links", None),
    ]
    c, who, _ = await api(sf, agent(w))
    for method, path, body in routes:  # agents (API keys): 403 on everything
        r = await c.request(method, path, json=body)
        assert r.status_code == 403, (method, path, r.status_code)
    who["auth"] = member(w)  # a signed-in user who is neither company admin nor project admin
    for method, path, body in routes[:-1]:
        r = await c.request(method, path, json=body)
        assert r.status_code in (403, 404), (method, path, r.status_code)
    assert (await c.get("/api/integrations/connections")).status_code == 403
    assert (await c.get(f"/api/projects/{w.project}/integrations")).status_code in (403, 404)
    who["auth"] = foreign_admin(w)  # another company: nothing of ours is visible or reachable
    assert (await c.get("/api/integrations/connections")).json()["data"] == []
    assert (await c.delete(f"/api/integrations/connections/{w.conn}")).status_code == 404
    assert (await c.get(f"/api/integrations/connections/{w.conn}/containers")).status_code == 404
    assert (await c.get(f"/api/projects/{w.project}/integrations")).status_code in (403, 404)
    assert (await c.get(f"/api/tasks/{t}/external-links")).status_code in (403, 404)
    assert await get(sf, IntegrationConnection, uuid=w.conn) is not None
    who["auth"] = admin(w)
    assert (await c.get("/api/integrations/connections")).status_code == 200
    assert (await c.get(f"/api/tasks/{t}/external-links")).json()["data"] == []


async def test_project_admin_who_is_not_company_admin_can_link_but_a_plain_editor_cannot(
    session_factory: SF, fake: FakeProvider
) -> None:
    sf = session_factory
    w = await setup(sf)
    c, _, _ = await api(sf, member(w))
    body = {"connectionUuid": w.conn, "externalContainerId": "c1", "statusMapping": MAPPING}
    assert (await c.put(f"/api/projects/{w.project}/integrations", json=body)).status_code == 403
    from app.models.schema import ProjectMember

    async with sf() as s, s.begin():
        s.add(ProjectMember(companyUuid=w.c, projectUuid=w.project, userUuid=w.u[2], role="admin"))
    assert (await c.put(f"/api/projects/{w.project}/integrations", json=body)).status_code == 200


# ---- feature switch / providers -------------------------------------------------------------------
async def test_not_configured_refuses_credentials_and_reports_it(session_factory: SF, fake: FakeProvider) -> None:
    sf = session_factory
    w = await setup(sf)
    c, _, _ = await api(sf, admin(w), INTEGRATIONS_ENCRYPTION_KEY=None)
    info = (await c.get("/api/integrations/providers")).json()["data"]
    assert info["enabled"] is False and "INTEGRATIONS_ENCRYPTION_KEY" in info["reason"]
    r = await c.post("/api/integrations/connections", json=TOKEN)
    assert r.status_code == 400 and "not configured" in r.json()["error"]["message"]
    async with sf() as s:
        assert len((await s.execute(select(IntegrationConnection))).scalars().all()) == 1  # only the fixture row


async def test_providers_list_only_registered_adapters_and_oauth_only_with_an_app(
    session_factory: SF, fake: FakeProvider
) -> None:
    sf = session_factory
    w = await setup(sf)
    c, _, _ = await api(sf, admin(w))
    data = (await c.get("/api/integrations/providers")).json()["data"]
    assert data["enabled"] is True and data["webhooksReachable"] is True
    assert data["providers"] == [
        {"key": "linear", "name": "Fake Tracker", "authModes": ["token", "oauth"], "oauthConfigured": True},
        {"key": "github", "name": "GitHub (pull requests)", "authModes": ["token"], "oauthConfigured": False},
    ]
    c, _, _ = await api(
        sf, admin(w), LINEAR_CLIENT_ID=None, LINEAR_CLIENT_SECRET=None, PUBLIC_BASE_URL="http://localhost:3000"
    )
    data = (await c.get("/api/integrations/providers")).json()["data"]
    assert data["providers"][0]["authModes"] == ["token"] and data["webhooksReachable"] is False


# ---- connections ----------------------------------------------------------------------------------
async def test_connection_lifecycle_never_exposes_or_stores_plaintext_credentials(
    session_factory: SF, fake: FakeProvider
) -> None:
    sf = session_factory
    w = await setup(sf)
    c, _, _ = await api(sf, admin(w))
    bad = await c.post("/api/integrations/connections", json={"provider": "linear", "credentials": {"token": "nope"}})
    assert bad.status_code == 400 and "nope" not in bad.text  # verified before anything is stored
    assert (
        await c.post("/api/integrations/connections", json={"provider": "nope", "credentials": {"token": "x"}})
    ).status_code == 404
    assert (
        await c.post("/api/integrations/connections", json={"provider": "linear", "credentials": {}})
    ).status_code == 422

    r = await c.post("/api/integrations/connections", json={**TOKEN, "displayName": "Acme Linear"})
    assert r.status_code == 201 and r.headers["cache-control"] == "no-store"
    created = r.json()["data"]
    assert created["displayName"] == "Acme Linear" and created["status"] == "active" and created["authType"] == "token"
    listed = (await c.get("/api/integrations/connections")).text
    for forbidden in ("good-token", "credentials", "Enc", "secret"):
        assert forbidden not in listed and forbidden not in r.text
    row = await get(sf, IntegrationConnection, uuid=created["uuid"])
    assert "good-token" not in row.credentialsEnc and row.credentialsEnc.startswith("v1.")
    assert CRYPTO.decrypt_json(row.credentialsEnc, row.uuid)["access_token"] == "good-token"
    assert row.webhookSecretEnc and row.webhookSecretEnc.startswith("v1.") and row.createdByUuid == w.u[0]
    assert (await c.get(f"/api/integrations/connections/{row.uuid}/containers")).json()["data"][0] == {
        "id": "c1",
        "name": "Container One",
    }
    statuses = (await c.get(f"/api/integrations/connections/{row.uuid}/containers/c1/statuses")).json()["data"]
    assert {s["id"] for s in statuses} >= {"s_todo", "s_done"}

    fake.fail_next = [
        __import__("app.integrations.errors", fromlist=["x"]).ProviderError("transient", "temporary (HTTP 503)")
    ]
    assert (await c.get(f"/api/integrations/connections/{row.uuid}/containers")).status_code == 502


async def test_retry_reactivates_a_connection_in_error(session_factory: SF, fake: FakeProvider) -> None:
    sf = session_factory
    w = await setup(sf)
    async with sf() as s:
        conn = await get(sf, IntegrationConnection, uuid=w.conn)
        conn = await s.merge(conn)
        conn.status, conn.lastError = "error", "HTTP 401"
        await s.commit()
    c, _, _ = await api(sf, admin(w))
    fake.valid_tokens = set()
    assert (await c.post(f"/api/integrations/connections/{w.conn}/retry")).status_code == 400
    fake.valid_tokens = {"good-token"}
    r = await c.post(f"/api/integrations/connections/{w.conn}/retry")
    assert r.json()["data"]["status"] == "active" and r.json()["data"]["lastError"] is None


async def test_delete_connection_deregisters_webhooks_and_removes_all_its_rows(
    session_factory: SF, fake: FakeProvider
) -> None:
    sf = session_factory
    w = await setup(sf)
    c, _, _ = await api(sf, admin(w))
    t = await add_task(sf, w)
    put = await c.put(
        f"/api/projects/{w.project}/integrations",
        json={"connectionUuid": w.conn, "externalContainerId": "c1", "statusMapping": MAPPING},
    )
    assert put.json()["data"]["sync"] == {"mode": "webhook", "reason": None}
    async with sf() as s, s.begin():
        s.add(IntegrationOutbox(companyUuid=w.c, connectionUuid=w.conn, entityUuid=t, op="create"))
        s.add(ExternalLink(companyUuid=w.c, connectionUuid=w.conn, entityUuid=t, externalId="x1"))
        s.add(IntegrationInbound(companyUuid=w.c, connectionUuid=w.conn, deliveryId="d"))
    assert fake.hooks
    assert (await c.delete(f"/api/integrations/connections/{w.conn}")).json()["data"] == {"deleted": True}
    assert not fake.hooks  # vendor-side webhook removed
    async with sf() as s:
        for model in (
            IntegrationConnection,
            IntegrationProjectLink,
            IntegrationOutbox,
            ExternalLink,
            IntegrationInbound,
        ):
            assert (await s.execute(select(model))).scalars().all() == [], model.__name__


# ---- OAuth ----------------------------------------------------------------------------------------
async def test_oauth_flow_and_state_attacks(
    session_factory: SF, fake: FakeProvider, monkeypatch: pytest.MonkeyPatch
) -> None:
    sf = session_factory
    w = await setup(sf)
    c, _, app = await api(sf, admin(w))
    start = await c.get("/api/integrations/oauth/linear/start")
    assert start.status_code == 302
    location = start.headers["location"]
    assert location.startswith("https://fake.example.test/authorize?client_id=cid")
    assert "redirect_uri=https://foundry.example.com/api/integrations/oauth/linear/callback" in location
    assert "csecret" not in location
    state = location.split("state=")[1]
    claims = jwt.decode(state, options={"verify_signature": False})
    assert claims["u"] == w.u[0] and claims["c"] == w.c and claims["exp"] - claims["iat"] == svc.OAUTH_STATE_TTL_SECONDS

    cb = "/api/integrations/oauth/linear/callback"
    # tampered signature, garbage, other provider, other user
    assert (await c.get(f"{cb}?code=good-code&state={state[:-3]}abc")).status_code == 400
    assert (await c.get(f"{cb}?code=good-code&state=garbage")).status_code == 400
    forged = jwt.encode(claims, "not-the-server-key", "HS256")
    assert (await c.get(f"{cb}?code=good-code&state={forged}")).status_code == 400
    other_user_state = svc.make_oauth_state(
        app.state.settings, UserAuthContext(company_uuid=w.c, actor_uuid=w.u[4]), "linear"
    )
    assert (await c.get(f"{cb}?code=good-code&state={other_user_state}")).status_code == 400
    wrong_provider = svc.make_oauth_state(app.state.settings, admin(w), "jira")
    assert (await c.get(f"{cb}?code=good-code&state={wrong_provider}")).status_code == 400

    # expired
    monkeypatch.setattr(svc, "OAUTH_STATE_TTL_SECONDS", -5)
    expired = svc.make_oauth_state(app.state.settings, admin(w), "linear")
    monkeypatch.undo()
    assert (await c.get(f"{cb}?code=good-code&state={expired}")).status_code == 400

    # bad code: redirect with error, state burned
    fresh = svc.make_oauth_state(app.state.settings, admin(w), "linear")
    failed = await c.get(f"{cb}?code=bad-code&state={fresh}")
    assert failed.status_code == 302 and "error=oauth_failed" in failed.headers["location"]
    assert (await c.get(f"{cb}?code=good-code&state={fresh}")).status_code == 400  # single use

    # happy path, then replay
    good = svc.make_oauth_state(app.state.settings, admin(w), "linear")
    ok = await c.get(f"{cb}?code=good-code&state={good}")
    assert ok.status_code == 302 and "connected=" in ok.headers["location"]
    conn_uuid = ok.headers["location"].split("connected=")[1]
    conn = await get(sf, IntegrationConnection, uuid=conn_uuid)
    assert (
        conn.authType == "oauth" and CRYPTO.decrypt_json(conn.credentialsEnc, conn.uuid)["refresh_token"] == "refresh-1"
    )
    assert (await c.get(f"{cb}?code=good-code&state={good}")).status_code == 400
    # not configured -> no start
    c2, _, _ = await api(sf, admin(w), LINEAR_CLIENT_ID=None, LINEAR_CLIENT_SECRET=None)
    assert (await c2.get("/api/integrations/oauth/linear/start")).status_code == 400


# ---- project links --------------------------------------------------------------------------------
async def test_link_validation_webhook_registration_polling_fallback_and_delete(
    session_factory: SF, fake: FakeProvider
) -> None:
    sf = session_factory
    w = await setup(sf)
    async with sf() as s:  # start without the fixture link
        await s.execute(IntegrationProjectLink.__table__.delete())  # type: ignore[attr-defined]
        await s.commit()
    c, _, _ = await api(sf, admin(w))
    url = f"/api/projects/{w.project}/integrations"
    base = {"connectionUuid": w.conn, "externalContainerId": "c1", "statusMapping": MAPPING}
    assert (await c.put(url, json={**base, "statusMapping": {"bogus": "s_todo"}})).status_code == 422
    assert (await c.put(url, json={**base, "statusMapping": {"open": "unknown-id"}})).status_code == 422
    assert (await c.put(url, json={**base, "externalContainerId": "nope"})).status_code == 422
    assert (await c.put(url, json={**base, "importNew": "yes"})).status_code == 422
    assert (await c.put(url, json={**base, "connectionUuid": str(uuid.uuid4())})).status_code == 404

    r = await c.put(url, json=base)
    data = r.json()["data"]
    assert r.status_code == 200 and data["sync"] == {"mode": "webhook", "reason": None}
    link = data["link"]
    assert (link["pushEnabled"], link["pullEnabled"], link["syncComments"], link["importNew"]) == (
        True,
        True,
        False,
        False,
    )
    assert link["externalContainerName"] == "Container One" and link["webhookRegistered"] is True
    assert fake.calls and any(
        c_[0] == "register_webhook" and c_[1][1].endswith(f"/api/integrations/webhooks/{w.conn}") for c_ in fake.calls
    )
    conn = await get(sf, IntegrationConnection, uuid=w.conn)
    assert "handshakePending" not in conn.config

    r2 = await c.put(url, json={**base, "syncComments": True, "importNew": True})  # update in place
    assert r2.json()["data"]["link"]["uuid"] == link["uuid"] and r2.json()["data"]["link"]["importNew"] is True
    assert len(fake.hooks) == 1
    got = (await c.get(url)).json()["data"]
    assert [x["uuid"] for x in got["links"]] == [link["uuid"]] and got["webhooksReachable"] is True
    assert "statusMapping" in got["links"][0] and "credentials" not in str(got)

    synced = await c.post(f"{url}/{link['uuid']}/sync")
    assert synced.json()["data"] == {"queued": 0, "tasks": 0}
    assert (await c.post(f"{url}/{uuid.uuid4()}/sync")).status_code == 404

    assert (await c.delete(f"{url}/{link['uuid']}")).status_code == 200
    assert not fake.hooks
    assert (await c.get(url)).json()["data"]["links"] == []

    # not publicly reachable -> polling, said in the response; provider without webhooks -> polling too
    c2, _, _ = await api(sf, admin(w), PUBLIC_BASE_URL="http://localhost:3000")
    local = (await c2.put(url, json=base)).json()["data"]["sync"]
    assert local["mode"] == "polling" and "PUBLIC_BASE_URL" in local["reason"]
    fake.webhooks = False
    await c.delete(f"{url}/{(await c2.get(url)).json()['data']['links'][0]['uuid']}")
    nohook = (await c.put(url, json=base)).json()["data"]["sync"]
    assert nohook["mode"] == "polling" and "does not support webhooks" in nohook["reason"]


async def test_link_is_scoped_to_the_company(session_factory: SF, fake: FakeProvider) -> None:
    sf = session_factory
    w = await setup(sf)
    c, _, _ = await api(sf, foreign_admin(w))
    r = await c.put(
        f"/api/projects/{w.project}/integrations",
        json={"connectionUuid": w.conn, "externalContainerId": "c1", "statusMapping": {}},
    )
    assert r.status_code in (403, 404)
    assert (await get(sf, IntegrationProjectLink, connectionUuid=w.conn)).companyUuid == w.c


async def test_task_external_links_badge_data(session_factory: SF, fake: FakeProvider) -> None:
    sf = session_factory
    w = await setup(sf)
    t = await add_task(sf, w)
    async with sf() as s, s.begin():
        s.add(
            ExternalLink(
                companyUuid=w.c, connectionUuid=w.conn, entityUuid=t, externalId="id9", externalKey="FAKE-9",
                externalUrl="https://fake.example.test/i/9", lastPushedHash="h",
            )
        )  # fmt: skip
    c, _, _ = await api(sf, admin(w))
    (item,) = (await c.get(f"/api/tasks/{t}/external-links")).json()["data"]
    assert item == {
        "connectionUuid": w.conn, "provider": "linear", "connectionName": "Fake", "externalId": "id9",
        "externalKey": "FAKE-9", "externalUrl": "https://fake.example.test/i/9",
    }  # fmt: skip
