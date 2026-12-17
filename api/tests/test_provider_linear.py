"""Linear adapter tests: synthetic fixtures (tests/fixtures/linear) replayed through httpx.MockTransport."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from app.integrations.base import Credentials, IssueDraft, IssuePatch, OAuthApp
from app.integrations.errors import ProviderError
from app.integrations.providers.linear import PROVIDER, LinearProvider
from app.integrations.testing import ContractScenario, WebhookFixture, run_provider_contract

FIX = Path(__file__).parent / "fixtures" / "linear"
SECRET = "whsec-test"
RESET = str(int(time.time() * 1000) + 600_000)
APP = OAuthApp("client-id", "client-secret")


def fx(name: str) -> dict[str, Any]:
    return json.loads((FIX / f"{name}.json").read_text())  # type: ignore[no-any-return]


def signed(name: str, secret: str = SECRET, age_ms: int = 0, **top: Any) -> tuple[dict[str, str], bytes]:
    payload = {**fx(name), "webhookTimestamp": int(time.time() * 1000) - age_ms, **top}
    body = json.dumps(payload, separators=(",", ":")).encode()
    sig = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return {"Linear-Signature": sig, "Linear-Delivery": "d-1", "Linear-Event": payload["type"]}, body


class Replay:
    """Routes a GraphQL request to a fixture by operation text; records requests."""

    def __init__(self, overrides: dict[str, Any] | None = None) -> None:
        self.requests: list[httpx.Request] = []
        self.overrides = overrides or {}

    def gql(self, request: httpx.Request) -> dict[str, Any]:
        return json.loads(request.content)  # type: ignore[no-any-return]

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.path == "/oauth/token":
            return httpx.Response(200, json=fx("oauth_token"))
        q = self.gql(request)["query"]
        v = self.gql(request)["variables"]
        for needle, name in (
            ("viewer", "viewer"),
            ("issueCreate", "issue_create"),
            ("issueUpdate", "issue_update"),
            ("commentCreate", "comment_create"),
            ("webhookCreate", "webhook_create"),
            ("webhookDelete", "webhook_delete"),
            ("team(id: $id) { issueEstimationType", "team_estimates_on"),
            ("issue(id: $id) { team", "issue_estimates_on"),
            ("states(", "states"),
            ("teams(", "teams"),
            ("issue(id", "issue"),
        ):
            if needle in q:
                return self.respond(name)
        if "issues(" in q:  # baseline (first=1), then the paged changes
            if v["first"] == 1:
                return self.respond("issues_newest")
            return self.respond("issues_page2" if v["after"] else "issues_page1")
        raise AssertionError(q)

    def respond(self, name: str) -> httpx.Response:
        item = self.overrides.get(name, name)
        return item if isinstance(item, httpx.Response) else httpx.Response(200, json=fx(item))


def provider(replay: Callable[[httpx.Request], httpx.Response] | None = None) -> tuple[LinearProvider, Replay]:
    r = replay if isinstance(replay, Replay) else Replay()
    return LinearProvider(transport=httpx.MockTransport(replay or r)), r


KEY = Credentials("lin_api_synthetic")
OAUTH = Credentials("synthetic-oauth", extra={"auth": "oauth"})


async def test_contract() -> None:
    headers, body = signed("webhook_issue_update")
    scenario = ContractScenario(
        creds=KEY,
        container_id="team-1",
        transport=lambda: httpx.MockTransport(Replay()),
        webhook=WebhookFixture(headers, body, SECRET),
    )
    await run_provider_contract(lambda t: LinearProvider(transport=t), scenario)


def test_module_exposes_provider() -> None:
    assert isinstance(PROVIDER, LinearProvider)


async def test_auth_header_style() -> None:
    p, r = provider()
    await p.verify(KEY)
    await p.verify(OAUTH)
    assert r.requests[0].headers["authorization"] == "lin_api_synthetic"  # personal key: no Bearer
    assert r.requests[1].headers["authorization"] == "Bearer synthetic-oauth"
    assert str(r.requests[0].url) == "https://api.linear.app/graphql"


async def test_containers_statuses_and_pagination() -> None:
    pages = [fx("teams_page1"), fx("teams_page2")]
    seen: list[Any] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append(body["variables"]["after"])
        return httpx.Response(200, json=pages[len(seen) - 1])

    p, _ = provider(handler)
    assert [c.id for c in await p.list_containers(KEY)] == ["team-1", "team-2"]
    assert seen == [None, "c-1"]

    p, _ = provider()
    statuses = await p.list_statuses(KEY, "team-1")
    assert [(s.id, s.category) for s in statuses] == [
        ("state-1", "todo"), ("state-2", "in_progress"), ("state-3", "done"), ("state-4", "done"),
    ]  # fmt: skip


async def test_list_changed_baseline_and_paged_changes() -> None:
    p, r = provider()
    issues, cursor = await p.list_changed(KEY, "team-1", None)
    assert issues == [] and cursor == "2026-03-02T09:00:00+00:00"

    issues, cursor = await p.list_changed(KEY, "team-1", "2026-03-01T00:00:00+00:00")
    assert [i.key for i in issues] == ["ENG-2", "ENG-3"]  # both pages
    assert cursor == "2026-03-02T09:00:00+00:00"  # newest updatedAt
    assert issues[1].status_id == "state-2" and issues[1].updated_at and issues[1].updated_at.tzinfo
    sent = r.gql(r.requests[-1])["variables"]
    assert sent["filter"] == {"team": {"id": {"eq": "team-1"}}, "updatedAt": {"gt": "2026-03-01T00:00:00+00:00"}}
    assert sent["after"] == "i-1"  # second page used page 1's endCursor
    assert "orderBy: updatedAt" in r.gql(r.requests[-1])["query"]


async def test_list_changed_nothing_new_keeps_cursor() -> None:
    empty = {"data": {"issues": {"nodes": [], "pageInfo": {"hasNextPage": False, "endCursor": None}}}}
    p, _ = provider(lambda request: httpx.Response(200, json=empty))
    assert await p.list_changed(KEY, "team-1", "c0") == ([], "c0")


async def test_priority_and_estimate_mapping() -> None:
    p, r = provider()
    await p.create_issue(KEY, "team-1", IssueDraft("T", "D", "state-2", "critical", 5.0))
    create = r.gql(r.requests[-1])["variables"]["input"]
    assert create == {
        "teamId": "team-1", "title": "T", "description": "D", "priority": 1, "stateId": "state-2", "estimate": 5,
    }  # fmt: skip

    for prio, expected in (("high", 2), ("medium", 3), ("low", 4)):
        await p.update_issue(KEY, "issue-1", IssuePatch(priority=prio))  # type: ignore[arg-type]
        assert r.gql(r.requests[-1])["variables"]["input"] == {"priority": expected}

    await p.update_issue(KEY, "issue-1", IssuePatch(story_points=3.4))
    assert r.gql(r.requests[-1])["variables"]["input"] == {"estimate": 3}


async def test_estimate_omitted_when_team_has_none() -> None:
    p, r = provider(Replay({"team_estimates_on": "team_estimates_off"}))
    await p.create_issue(KEY, "team-1", IssueDraft("T", "D", None, "low", 8))
    assert "estimate" not in r.gql(r.requests[-1])["variables"]["input"]
    assert "stateId" not in r.gql(r.requests[-1])["variables"]["input"]


async def test_empty_patch_just_fetches() -> None:
    p, r = provider()
    issue = await p.update_issue(KEY, "issue-1", IssuePatch())
    assert issue.title == "Contract task v2" and "issueUpdate" not in r.gql(r.requests[-1])["query"]


async def test_comment_and_unsuccessful_mutation() -> None:
    p, r = provider()
    await p.add_comment(KEY, "issue-1", "hello")
    assert r.gql(r.requests[-1])["variables"]["input"] == {"issueId": "issue-1", "body": "hello"}
    bad = httpx.Response(200, json={"data": {"commentCreate": {"success": False}}})
    p, _ = provider(Replay({"comment_create": bad}))
    with pytest.raises(ProviderError) as exc:
        await p.add_comment(KEY, "issue-1", "x")
    assert exc.value.kind == "permanent"


@pytest.mark.parametrize(
    ("response", "kind"),
    [
        (httpx.Response(200, json=fx("error_ratelimited"),
            headers={"X-RateLimit-Requests-Reset": RESET}), "rate_limited"),
        (httpx.Response(429, json=fx("error_ratelimited"), headers={"Retry-After": "7"}), "rate_limited"),
        (httpx.Response(400, json=fx("error_auth")), "auth"),
        (httpx.Response(200, json=fx("error_forbidden")), "auth"),
        (httpx.Response(200, json=fx("issue_missing")), "not_found"),
        (httpx.Response(200, json=fx("error_invalid")), "permanent"),
        (httpx.Response(200, text="<html>secret-looking-body</html>"), "transient"),
        (httpx.Response(200, json={"data": None}), "transient"),
    ],
)  # fmt: skip
async def test_graphql_errors_map_to_provider_error(response: httpx.Response, kind: str) -> None:
    p, _ = provider(lambda request: response)
    with pytest.raises(ProviderError) as exc:
        await p.get_issue(KEY, "issue-1")
    assert exc.value.kind == kind
    assert "secret-looking-body" not in str(exc.value) and KEY.access_token not in str(exc.value)


async def test_rate_limit_retry_after_values() -> None:
    reset = str(int(time.time() * 1000) + 30_000)
    p, _ = provider(
        lambda r: httpx.Response(200, json=fx("error_ratelimited"), headers={"X-RateLimit-Requests-Reset": reset})
    )
    with pytest.raises(ProviderError) as exc:
        await p.verify(KEY)
    assert exc.value.retry_after is not None and 25 < exc.value.retry_after <= 30
    p, _ = provider(lambda r: httpx.Response(429, json={}, headers={"Retry-After": "7"}))
    with pytest.raises(ProviderError) as exc:
        await p.verify(KEY)
    assert exc.value.retry_after == 7.0


async def test_missing_issue_is_not_found() -> None:
    p, _ = provider(lambda r: httpx.Response(200, json={"data": {"issue": None}}))
    with pytest.raises(ProviderError) as exc:
        await p.get_issue(KEY, "nope")
    assert exc.value.kind == "not_found"


# -- webhooks ---------------------------------------------------------------------------------------------------------
def test_webhook_verify_accepts_fresh_signature() -> None:
    headers, body = signed("webhook_issue_update")
    assert PROVIDER.verify_webhook(headers, body, SECRET)
    assert PROVIDER.verify_webhook({k.lower(): v for k, v in headers.items()}, body, SECRET)  # any header case


@pytest.mark.parametrize("age_ms", [61_000, -61_000, 3_600_000])
def test_webhook_replay_window(age_ms: int) -> None:
    headers, body = signed("webhook_issue_update", age_ms=age_ms)  # correctly signed but stale / from the future
    assert PROVIDER.verify_webhook(headers, body, SECRET) is False


def test_webhook_inside_window_and_bad_timestamps() -> None:
    headers, body = signed("webhook_issue_update", age_ms=30_000)
    assert PROVIDER.verify_webhook(headers, body, SECRET) is True
    for stamp in ("soon", None, True):
        headers, body = signed("webhook_issue_update", webhookTimestamp=stamp)
        assert PROVIDER.verify_webhook(headers, body, SECRET) is False


def test_webhook_tamper_and_garbage() -> None:
    headers, body = signed("webhook_issue_update")
    assert PROVIDER.verify_webhook(headers, body.replace(b"issue-1", b"issue-2"), SECRET) is False
    assert PROVIDER.verify_webhook({**headers, "Linear-Signature": "zz-not-hex-é"}, body, SECRET) is False
    assert PROVIDER.verify_webhook(headers, body, "other-secret") is False
    raw = b"not json"
    sig = hmac.new(SECRET.encode(), raw, hashlib.sha256).hexdigest()
    assert PROVIDER.verify_webhook({"linear-signature": sig}, raw, SECRET) is False


def test_parse_webhook() -> None:
    headers, body = signed("webhook_issue_update")
    (ev,) = PROVIDER.parse_webhook(headers, body)
    assert (ev.kind, ev.external_id, ev.delivery_id, ev.container_id) == ("issue_updated", "issue-1", "d-1", "team-1")
    assert ev.issue and ev.issue.status_id == "state-2" and ev.issue.key == "ENG-1"
    assert ev.issue.updated_at and ev.issue.updated_at.tzinfo

    assert [e.kind for e in PROVIDER.parse_webhook(*signed("webhook_issue_remove"))] == ["issue_deleted"]
    (comment,) = PROVIDER.parse_webhook(*signed("webhook_comment_create"))
    assert (comment.kind, comment.external_id, comment.issue) == ("comment", "issue-1", None)
    assert PROVIDER.parse_webhook(*signed("webhook_other")) == []
    assert PROVIDER.parse_webhook({}, b"{") == []


async def test_register_and_delete_webhook() -> None:
    p, r = provider()
    assert (
        await p.register_webhook(KEY, "team-1", "https://foundry.example.test/api/integrations/webhooks/x", SECRET)
        == "hook-1"
    )
    sent = r.gql(r.requests[-1])["variables"]["input"]
    assert sent == {
        "url": "https://foundry.example.test/api/integrations/webhooks/x", "teamId": "team-1",
        "resourceTypes": ["Issue", "Comment"], "secret": SECRET,
    }  # fmt: skip
    await p.delete_webhook(KEY, "team-1", "hook-1")
    assert r.gql(r.requests[-1])["variables"] == {"id": "hook-1"}


async def test_webhook_registration_without_admin_falls_back_to_polling() -> None:
    p, _ = provider(lambda r: httpx.Response(200, json=fx("error_forbidden")))
    assert await p.register_webhook(OAUTH, "team-1", "https://x.example.test/h", SECRET) is None
    p, _ = provider(lambda r: httpx.Response(200, json=fx("error_auth")))
    with pytest.raises(ProviderError):
        await p.register_webhook(OAUTH, "team-1", "https://x.example.test/h", SECRET)


async def test_delete_webhook_already_gone_is_fine() -> None:
    p, _ = provider(lambda r: httpx.Response(200, json=fx("issue_missing")))
    await p.delete_webhook(KEY, "team-1", "gone")
    p, _ = provider(lambda r: httpx.Response(500))
    with pytest.raises(ProviderError):
        await p.delete_webhook(KEY, "team-1", "x")


# -- OAuth ------------------------------------------------------------------------------------------------------------
def test_authorize_url() -> None:
    url = PROVIDER.authorize_url(APP, "https://foundry.example.test/api/integrations/oauth/linear/callback", "st8")
    parts = urlsplit(url)
    q = parse_qs(parts.query)
    assert f"{parts.scheme}://{parts.netloc}{parts.path}" == "https://linear.app/oauth/authorize"
    assert q["state"] == ["st8"] and q["response_type"] == ["code"] and q["client_id"] == ["client-id"]
    assert q["scope"] == ["read,issues:create,comments:create"]
    assert q["redirect_uri"] == ["https://foundry.example.test/api/integrations/oauth/linear/callback"]
    assert "client-secret" not in url


async def test_exchange_code_and_refresh() -> None:
    p, r = provider()
    creds = await p.exchange_code(APP, "code-1", "https://foundry.example.test/cb")
    assert creds.access_token == "synthetic-access" and creds.refresh_token == "synthetic-refresh"
    assert creds.expires_at and creds.expires_at > time.time() + 80_000 and creds.extra == {"auth": "oauth"}
    form = parse_qs(r.requests[-1].content.decode())
    assert form["grant_type"] == ["authorization_code"] and form["code"] == ["code-1"]
    assert form["client_secret"] == ["client-secret"] and r.requests[-1].url.path == "/oauth/token"

    # refresh without a rotated refresh_token keeps the old one and carries the config over
    p, r = provider(lambda req: httpx.Response(200, json=fx("oauth_token_norefresh")))
    old = Credentials("old", refresh_token="refresh-0", config={"k": "v"})
    new = await p.refresh(APP, old)
    assert new.access_token == "synthetic-access-2" and new.refresh_token == "refresh-0" and new.config == {"k": "v"}
    assert LinearProvider._auth_header(new) == "Bearer synthetic-access-2"


async def test_refresh_failures() -> None:
    p, _ = provider(lambda req: httpx.Response(400, json={"error": "invalid_grant"}))
    with pytest.raises(ProviderError) as exc:
        await p.refresh(APP, Credentials("a", refresh_token="r"))
    assert exc.value.kind == "auth" and "invalid_grant" not in str(exc.value)
    with pytest.raises(ProviderError) as exc:
        await p.refresh(APP, Credentials("a"))
    assert exc.value.kind == "auth"
