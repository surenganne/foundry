"""Asana adapter: contract suite plus vendor quirks, replayed from synthetic fixtures (no network)."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest

from app.integrations.base import Credentials, IssueDraft, IssuePatch, OAuthApp
from app.integrations.errors import ProviderError
from app.integrations.providers.asana import COMPLETED, PROVIDER, AsanaProvider
from app.integrations.testing import ContractScenario, WebhookFixture, run_provider_contract, sign

FIX = Path(__file__).parent / "fixtures" / "asana"
CREDS = Credentials("pat-test-token")


def fx(name: str) -> dict[str, Any]:
    return json.loads((FIX / name).read_text())  # type: ignore[no-any-return]


def server(
    routes: dict[tuple[str, str], Callable[[httpx.Request], Any] | Any],
) -> tuple[httpx.MockTransport, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        route = routes.get((request.method, request.url.path.removeprefix("/api/1.0")))
        if route is None:
            return httpx.Response(404, json={"errors": [{"message": "nope"}]})
        result = route(request) if callable(route) else route
        return result if isinstance(result, httpx.Response) else httpx.Response(200, json=result)

    return httpx.MockTransport(handle), seen


def happy_routes() -> dict[tuple[str, str], Any]:
    return {
        ("GET", "/users/me"): fx("user_me.json"),
        ("GET", "/workspaces"): fx("workspaces.json"),
        ("GET", "/projects"): fx("projects.json"),
        ("GET", "/projects/2001/sections"): fx("sections.json"),
        ("POST", "/tasks"): httpx.Response(201, json=fx("task.json")),
        ("PUT", "/tasks/4001"): fx("task.json"),
        ("GET", "/tasks/4001"): fx("task.json"),
        ("POST", "/sections/3002/addTask"): {"data": {}},
        ("POST", "/tasks/4001/stories"): httpx.Response(201, json={"data": {"gid": "5001"}}),
        ("GET", "/tasks"): fx("tasks_page2.json"),
    }


def provider(routes: dict[tuple[str, str], Any]) -> tuple[AsanaProvider, list[httpx.Request]]:
    transport, seen = server(routes)
    return AsanaProvider(transport=transport), seen


def body_of(request: httpx.Request) -> dict[str, Any]:
    return json.loads(request.content)["data"]  # type: ignore[no-any-return]


# ---- contract -------------------------------------------------------------------------------------------------------
async def test_asana_contract() -> None:
    secret = "hook-secret-1"
    body = json.dumps({"events": [fx("webhook_events.json")["events"][0]]}).encode()
    headers = {"X-Hook-Signature": sign(secret, body), "Content-Type": "application/json"}
    scenario = ContractScenario(
        creds=CREDS,
        container_id="2001",
        transport=lambda: server(happy_routes())[0],
        webhook=WebhookFixture(headers, body, secret),
    )
    await run_provider_contract(lambda transport: AsanaProvider(transport=transport), scenario)


def test_module_provider_is_registered_shape() -> None:
    assert PROVIDER.key == "asana" and PROVIDER.allowed_hosts == ("app.asana.com",)


# ---- reads ----------------------------------------------------------------------------------------------------------
async def test_verify_and_containers_with_query_filter() -> None:
    p, seen = provider(happy_routes())
    info = await p.verify(CREDS)
    assert (info.account_id, info.display_name) == ("1001", "Test User")
    assert seen[0].headers["authorization"] == "Bearer pat-test-token"
    assert [c.id for c in await p.list_containers(CREDS)] == ["2001", "2002"]
    assert [c.name for c in await p.list_containers(CREDS, {"query": "ops"})] == ["Ops"]


async def test_statuses_are_sections_plus_completed_marker() -> None:
    p, _ = provider(happy_routes())
    statuses = await p.list_statuses(CREDS, "2001")
    assert [(s.id, s.name, s.category) for s in statuses] == [
        ("3001", "To do", None),
        ("3002", "Doing", None),
        (COMPLETED, "Completed", "done"),
    ]


async def test_get_issue_maps_section_completed_and_timezone() -> None:
    routes = happy_routes()
    p, seen = provider(routes)
    issue = await p.get_issue(CREDS, "4001")
    assert (issue.status_id, issue.container_id, issue.description) == ("3001", "2001", "Body")
    assert issue.updated_at is not None and issue.updated_at.utcoffset() is not None
    assert "memberships.section.gid" in seen[0].url.params["opt_fields"]
    routes[("GET", "/tasks/4001")] = fx("task_completed.json")
    p2, _ = provider(routes)
    assert (await p2.get_issue(CREDS, "4001")).status_id == COMPLETED


# ---- writes ---------------------------------------------------------------------------------------------------------
async def test_create_places_task_in_project_and_section() -> None:
    p, seen = provider(happy_routes())
    await p.create_issue(CREDS, "2001", IssueDraft("T", "D", status_id="3002"))
    create = next(r for r in seen if r.method == "POST" and r.url.path.endswith("/tasks"))
    assert body_of(create) == {"name": "T", "notes": "D", "projects": ["2001"]}
    move = next(r for r in seen if r.url.path.endswith("/sections/3002/addTask"))
    assert body_of(move) == {"task": "4001"}


async def test_update_moves_between_sections_and_reopens() -> None:
    p, seen = provider(happy_routes())
    await p.update_issue(CREDS, "4001", IssuePatch(status_id="3002"))
    put = next(r for r in seen if r.method == "PUT")
    assert body_of(put) == {"completed": False}
    assert any(r.url.path.endswith("/sections/3002/addTask") for r in seen)


async def test_update_completed_flag_does_not_move_section() -> None:
    p, seen = provider(happy_routes())
    await p.update_issue(CREDS, "4001", IssuePatch(title="New", status_id=COMPLETED))
    assert body_of(next(r for r in seen if r.method == "PUT")) == {"name": "New", "completed": True}
    assert not any("addTask" in r.url.path for r in seen)


async def test_update_without_status_leaves_completed_alone() -> None:
    p, seen = provider(happy_routes())
    await p.update_issue(CREDS, "4001", IssuePatch(description="x"))
    assert body_of(next(r for r in seen if r.method == "PUT")) == {"notes": "x"}


async def test_comment_posts_story() -> None:
    p, seen = provider(happy_routes())
    await p.add_comment(CREDS, "4001", "hello")
    assert body_of(seen[0]) == {"text": "hello"}


# ---- polling --------------------------------------------------------------------------------------------------------
async def test_list_changed_baseline_makes_no_call() -> None:
    p, seen = provider(happy_routes())
    issues, cursor = await p.list_changed(CREDS, "2001", None)
    assert issues == [] and cursor and cursor.endswith("Z") and not seen


async def test_list_changed_follows_next_page_and_advances_cursor() -> None:
    def tasks(request: httpx.Request) -> dict[str, Any]:
        q = parse_qs(request.url.query.decode())
        assert (
            q["project"] == ["2001"] and q["modified_since"] == ["2026-03-01T00:00:00.000Z"] and q["limit"] == ["100"]
        )
        return fx("tasks_page2.json") if q.get("offset") == ["OFF1"] else fx("tasks_page1.json")

    p, seen = provider({("GET", "/tasks"): tasks})
    issues, cursor = await p.list_changed(CREDS, "2001", "2026-03-01T00:00:00.000Z")
    assert [i.id for i in issues] == ["4001", "4002", "4003"] and len(seen) == 2
    assert issues[2].status_id == COMPLETED
    assert cursor == "2026-03-02T09:30:00.500Z"


async def test_list_changed_empty_keeps_cursor() -> None:
    p, _ = provider({("GET", "/tasks"): {"data": [], "next_page": None}})
    assert await p.list_changed(CREDS, "2001", "2026-03-01T00:00:00.000Z") == ([], "2026-03-01T00:00:00.000Z")


# ---- webhooks -------------------------------------------------------------------------------------------------------
def test_handshake_echoes_secret_and_ignores_normal_deliveries() -> None:
    hs = PROVIDER.handshake({"x-hook-secret": "abc123"}, b"{}")
    assert hs is not None and hs.status_code == 200
    assert hs.headers == {"X-Hook-Secret": "abc123"} and hs.new_secret == "abc123"
    assert PROVIDER.handshake({"X-Hook-Secret": "UPPER"}, b"")  # any header case
    assert PROVIDER.handshake({"X-Hook-Signature": "deadbeef"}, b'{"events": []}') is None


def test_verify_against_every_stored_secret() -> None:
    body = b'{"events": []}'
    secrets = ["secret-a", "secret-b", "secret-c"]  # one per registered webhook
    headers = {"x-hook-signature": sign("secret-b", body)}
    assert [PROVIDER.verify_webhook(headers, body, s) for s in secrets] == [False, True, False]
    assert any(PROVIDER.verify_webhook(headers, body, s) for s in secrets)
    assert not any(PROVIDER.verify_webhook(headers, body + b"x", s) for s in secrets)  # tamper


def test_verify_signature_is_case_insensitive_hex_and_rejects_garbage() -> None:
    body = b"{}"
    assert PROVIDER.verify_webhook({"X-Hook-Signature": sign("s", body).upper()}, body, "s")
    assert not PROVIDER.verify_webhook({"X-Hook-Signature": "not-hex"}, body, "s")
    assert not PROVIDER.verify_webhook({"X-Hook-Signature": ""}, body, "s")


def test_heartbeat_and_malformed_bodies_yield_nothing() -> None:
    for body in (b'{"events": []}', b"{}", b"", b"not json", b"[]", b'{"events": "x"}'):
        assert PROVIDER.parse_webhook({}, body) == []


def test_parse_events_are_thin_deduplicated_and_filtered() -> None:
    body = json.dumps(fx("webhook_events.json")).encode()
    got = [(e.kind, e.external_id, e.container_id, e.issue, e.delivery_id) for e in PROVIDER.parse_webhook({}, body)]
    assert got == [
        ("issue_updated", "4001", None, None, None),  # two changes of one task collapse
        ("issue_created", "4002", "2001", None, None),
        ("issue_deleted", "4003", None, None, None),
        ("comment", "4001", None, None, None),  # story added -> parent task; subtask add and project change dropped
    ]


async def test_register_and_delete_webhook() -> None:
    routes = happy_routes()
    routes[("POST", "/webhooks")] = httpx.Response(201, json=fx("webhook_created.json"))
    routes[("DELETE", "/webhooks/6001")] = {"data": {}}
    p, seen = provider(routes)
    assert await p.register_webhook(CREDS, "2001", "https://foundry.example.test/h", "unused") == "6001"
    data = body_of(seen[0])
    assert data["resource"] == "2001" and data["target"] == "https://foundry.example.test/h"
    assert {"resource_type": "task", "action": "changed"} in data["filters"]
    await p.delete_webhook(CREDS, "2001", "6001")
    await p.delete_webhook(CREDS, "2001", "gone")  # 404 is fine


# ---- errors ---------------------------------------------------------------------------------------------------------
async def test_429_carries_retry_after_without_leaking() -> None:
    p, _ = provider({("GET", "/tasks/4001"): httpx.Response(429, headers={"Retry-After": "37"}, json={"x": 1})})
    with pytest.raises(ProviderError) as info:
        await p.get_issue(CREDS, "4001")
    assert info.value.kind == "rate_limited" and info.value.retry_after == 37
    assert "pat-test-token" not in str(info.value)


async def test_garbage_success_body_is_permanent_not_a_crash() -> None:
    p, _ = provider({("GET", "/tasks/4001"): httpx.Response(200, text="<html>")})
    with pytest.raises(ProviderError) as info:
        await p.get_issue(CREDS, "4001")
    assert info.value.kind == "permanent"


# ---- OAuth ----------------------------------------------------------------------------------------------------------
def test_authorize_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ASANA_OAUTH_SCOPES", raising=False)
    url = PROVIDER.authorize_url(OAuthApp("cid", "sec"), "https://f.example.test/cb", "st")
    q = parse_qs(url.split("?", 1)[1])
    assert url.startswith("https://app.asana.com/-/oauth_authorize?")
    assert q["response_type"] == ["code"] and q["state"] == ["st"] and "scope" not in q and "sec" not in url
    monkeypatch.setenv("ASANA_OAUTH_SCOPES", "tasks:read tasks:write")
    assert parse_qs(PROVIDER.authorize_url(OAuthApp("cid", "sec"), "https://f.example.test/cb", "st").split("?", 1)[1])[
        "scope"
    ] == ["tasks:read tasks:write"]


async def test_exchange_and_refresh_keep_refresh_token() -> None:
    def token(request: httpx.Request) -> dict[str, Any]:
        form = parse_qs(request.content.decode())
        if form["grant_type"] == ["authorization_code"]:
            assert form["code"] == ["c0de"] and form["redirect_uri"] == ["https://f.example.test/cb"]
            return {"access_token": "at1", "refresh_token": "rt1", "expires_in": 3600, "token_type": "bearer"}
        assert form["refresh_token"] == ["rt1"]
        return {"access_token": "at2", "expires_in": 3600, "token_type": "bearer"}  # Asana does not rotate

    def raw(request: httpx.Request) -> httpx.Response:  # the token URL lives outside /api/1.0
        assert request.url.path == "/-/oauth_token"
        return httpx.Response(200, json=token(request))

    p = AsanaProvider(transport=httpx.MockTransport(raw))
    app = OAuthApp("cid", "sec")
    c1 = await p.exchange_code(app, "c0de", "https://f.example.test/cb")
    assert (c1.access_token, c1.refresh_token) == ("at1", "rt1") and c1.expires_at
    c2 = await p.refresh(app, c1)
    assert (c2.access_token, c2.refresh_token) == ("at2", "rt1")
    with pytest.raises(ProviderError):
        await p.refresh(app, Credentials("x"))
