"""monday.com adapter: contract suite plus vendor quirks, replayed from synthetic fixtures (no network)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from app.integrations.base import Credentials, IssueDraft, IssuePatch, OAuthApp
from app.integrations.errors import ProviderError
from app.integrations.providers.monday import API_VERSION, PROVIDER, MondayProvider
from app.integrations.testing import ContractScenario, run_provider_contract

FIX = Path(__file__).parent / "fixtures" / "monday"
TOKEN = "test-personal-token"
CREDS = Credentials(TOKEN)


def fx(name: str) -> dict[str, Any]:
    return json.loads((FIX / f"{name}.json").read_text())  # type: ignore[no-any-return]


# (substring of the GraphQL text, fixture) in match order
ROUTES = [
    ("me {", "me"),
    ("boards(limit", "boards"),
    ("settings", "columns"),
    ("create_item(", "create_item"),
    ("next_items_page", "next_items_page"),
    ("items_page(", "items_page"),
    ("items(ids", "item"),
    ("columns { id type } } }", "columns"),  # board columns lookup
]


class Recorder:
    def __init__(self, overrides: dict[str, dict[str, Any]] | None = None) -> None:
        self.requests: list[httpx.Request] = []
        self.bodies: list[dict[str, Any]] = []
        self.overrides = overrides or {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.host == "auth.monday.com":
            self.bodies.append(json.loads(request.content))
            return httpx.Response(200, json=fx("token"))
        body = json.loads(request.content)
        self.bodies.append(body)
        text = body["query"]
        for needle, name in ROUTES:
            if needle in text:
                payload = self.overrides.get(needle) or fx(name)
                if name == "item":  # answer for whichever item was asked for
                    payload["data"]["items"][0]["id"] = body["variables"]["ids"][0]
                return httpx.Response(200, json=payload)
        return httpx.Response(200, json=fx("ok"))

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)


def provider(rec: Recorder) -> MondayProvider:
    return MondayProvider(transport=rec.transport())


async def test_monday_contract() -> None:
    rec = Recorder()
    scenario = ContractScenario(
        creds=CREDS,
        container_id="1001",
        transport=rec.transport,
        skip=("webhook",),  # poll-only by design: see docs/connectors/monday.md
    )
    await run_provider_contract(lambda t: MondayProvider(transport=t), scenario)


def test_registered_module_level_provider() -> None:
    assert PROVIDER.key == "monday" and PROVIDER.supports_oauth


async def test_headers_personal_token_is_bare_and_version_pinned() -> None:
    rec = Recorder()
    await provider(rec).verify(CREDS)
    req = rec.requests[0]
    assert req.headers["authorization"] == TOKEN  # no Bearer for personal tokens
    assert req.headers["api-version"] == API_VERSION
    assert str(req.url) == "https://api.monday.com/v2"


async def test_headers_oauth_token_uses_bearer() -> None:
    rec = Recorder()
    await provider(rec).verify(Credentials("oauth-at", extra={"scheme": "bearer"}))
    assert rec.requests[0].headers["authorization"] == "Bearer oauth-at"


async def test_list_containers_skips_subitem_boards_and_filters_by_query() -> None:
    rec = Recorder()
    assert [c.id for c in await provider(rec).list_containers(CREDS)] == ["1001", "1003"]
    assert [c.id for c in await provider(rec).list_containers(CREDS, {"query": "bug"})] == ["1003"]


async def test_status_column_discovery_picks_first_status_column_and_maps_labels() -> None:
    statuses = await provider(Recorder()).list_statuses(CREDS, "1001")
    # first status column is "priority_col" (one label)
    assert [(s.id, s.name) for s in statuses] == [("0", "Low")]


async def test_status_labels_use_label_id_done_category_and_hide_deactivated() -> None:
    data = fx("columns")
    data["data"]["boards"][0]["columns"].pop(1)  # drop priority_col: status2 becomes the first status column
    statuses = await provider(Recorder({"settings": data})).list_statuses(CREDS, "1001")
    assert [(s.id, s.name, s.category) for s in statuses] == [
        ("0", "Working on it", None),
        ("1", "Done", "done"),
        ("2", "Stuck", None),
    ]


async def test_board_without_status_column_is_config_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": {"boards": [{"columns": [{"id": "name", "type": "name"}]}]}})

    with pytest.raises(ProviderError) as exc:
        await MondayProvider(transport=httpx.MockTransport(handler)).list_statuses(CREDS, "1")
    assert exc.value.kind == "config"


async def test_get_issue_reads_status_from_first_status_column() -> None:
    issue = await provider(Recorder()).get_issue(CREDS, "9001")
    assert issue.status_id == "0"  # priority_col comes first; its value is {"index":0}
    assert issue.container_id == "1001" and issue.updated_at == datetime(2026, 3, 20, 12, tzinfo=UTC)


async def test_get_issue_empty_result_is_not_found() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": {"items": []}})

    with pytest.raises(ProviderError) as exc:
        await MondayProvider(transport=httpx.MockTransport(handler)).get_issue(CREDS, "1")
    assert exc.value.kind == "not_found"


async def test_create_issue_sends_status_label_id_and_sets_description() -> None:
    rec = Recorder()
    issue = await provider(rec).create_issue(CREDS, "1001", IssueDraft("T" * 300, "# Body", status_id="1"))
    create = next(b for b in rec.bodies if "create_item(" in b["query"])
    assert len(create["variables"]["name"]) == 255
    assert json.loads(create["variables"]["cv"]) == {"priority_col": {"index": 1}}
    desc = next(b for b in rec.bodies if "set_item_description_content" in b["query"])
    assert desc["variables"] == {"item": "9002", "md": "# Body"}
    assert issue.id == "9002" and issue.container_id == "1001"


async def test_update_issue_changes_name_and_status_in_one_call_and_description_idempotently() -> None:
    rec = Recorder()
    await provider(rec).update_issue(CREDS, "9001", IssuePatch(title="New", status_id="2", description="D"))
    change = next(b for b in rec.bodies if "change_multiple_column_values" in b["query"])
    assert json.loads(change["variables"]["cv"]) == {"name": "New", "priority_col": {"index": 2}}
    assert change["variables"]["board"] == "1001"
    # description uses the replacing mutation, never create_update
    assert not any("create_update" in b["query"] for b in rec.bodies)


async def test_update_issue_noop_patch_writes_nothing() -> None:
    rec = Recorder()
    await provider(rec).update_issue(CREDS, "9001", IssuePatch())
    assert all("mutation" not in b["query"] for b in rec.bodies)


async def test_non_numeric_status_id_is_config_error() -> None:
    with pytest.raises(ProviderError) as exc:
        await provider(Recorder()).update_issue(CREDS, "9001", IssuePatch(status_id="Done"))
    assert exc.value.kind == "config"


async def test_comment_is_html_escaped() -> None:
    rec = Recorder()
    await provider(rec).add_comment(CREDS, "9001", "a <b>\nline")
    assert rec.bodies[0]["variables"]["body"] == "a &lt;b&gt;<br>line"


async def test_list_changed_paginates_and_filters_by_cursor() -> None:
    rec = Recorder()
    changed, cursor = await provider(rec).list_changed(CREDS, "1001", "2026-03-10T00:00:00+00:00")
    assert [i.id for i in changed] == ["9002", "9003"]  # 9001 is older than the cursor
    assert cursor == datetime(2026, 3, 25, 8, tzinfo=UTC).isoformat()
    assert any(b["variables"].get("cursor") == "CURSOR_PAGE_2" for b in rec.bodies)
    # baseline: no cursor returns everything and a cursor at the newest change; feeding it back yields nothing
    everything, cursor = await provider(rec).list_changed(CREDS, "1001", None)
    assert len(everything) == 3
    again, same = await provider(rec).list_changed(CREDS, "1001", cursor)
    assert again == [] and same == cursor


@pytest.mark.parametrize(
    ("fixture", "kind"),
    [
        ("error_complexity", "rate_limited"),
        ("error_legacy_complexity", "rate_limited"),
        ("error_rate_message", "rate_limited"),
        ("error_too_big", "permanent"),
        ("error_unauthorized", "auth"),
        ("error_invalid_value", "permanent"),
    ],
)
async def test_graphql_errors_in_http_200_map_to_provider_error_kinds(fixture: str, kind: str) -> None:
    transport = httpx.MockTransport(lambda r: httpx.Response(200, json=fx(fixture)))
    with pytest.raises(ProviderError) as exc:
        await MondayProvider(transport=transport).get_issue(CREDS, "9001")
    assert exc.value.kind == kind
    assert "secret-looking-body" not in str(exc.value) and "Complexity budget" not in str(exc.value)


async def test_rate_limit_error_carries_retry_in_seconds() -> None:
    transport = httpx.MockTransport(lambda r: httpx.Response(200, json=fx("error_complexity")))
    with pytest.raises(ProviderError) as exc:
        await MondayProvider(transport=transport).verify(CREDS)
    assert exc.value.retry_after == 17


async def test_legacy_top_level_error_shape() -> None:
    body = {"error_code": "ResourceNotFoundException", "error_message": "x", "status_code": 404}
    transport = httpx.MockTransport(lambda r: httpx.Response(200, json=body))
    with pytest.raises(ProviderError) as exc:
        await MondayProvider(transport=transport).verify(CREDS)
    assert exc.value.kind == "not_found"


async def test_unreadable_body_is_transient() -> None:
    transport = httpx.MockTransport(lambda r: httpx.Response(200, content=b"<html>"))
    with pytest.raises(ProviderError) as exc:
        await MondayProvider(transport=transport).verify(CREDS)
    assert exc.value.kind == "transient"


def test_challenge_handshake_echoes_token() -> None:
    hs = PROVIDER.handshake({}, b'{"challenge": "abc123"}')
    assert hs is not None and hs.status_code == 200 and hs.body == {"challenge": "abc123"}
    assert PROVIDER.handshake({}, b'{"event": {}}') is None
    assert PROVIDER.handshake({}, b"not json") is None


async def test_webhooks_are_never_registered_and_never_accepted() -> None:
    assert await PROVIDER.register_webhook(CREDS, "1001", "https://x.example/hook", "s3cret") is None
    body = b'{"event": {"type": "update_column_value"}}'
    # tamper / wrong secret / missing header / empty secret all fail; so does a "good" one: inbound is poll-only
    assert PROVIDER.verify_webhook({"authorization": "a.b.c"}, body, "s3cret") is False
    assert PROVIDER.verify_webhook({}, body, "") is False


def test_authorize_url_uses_pkce_scopes_and_no_secret() -> None:
    app = OAuthApp("cid", "very-secret")
    url = PROVIDER.authorize_url(app, "https://foundry.example.test/api/integrations/oauth/monday/callback", "st-1")
    parts = urlsplit(url)
    q = parse_qs(parts.query)
    assert f"{parts.scheme}://{parts.netloc}{parts.path}" == "https://auth.monday.com/oauth2/authorize"
    assert q["state"] == ["st-1"] and q["code_challenge_method"] == ["S256"]
    assert q["scope"] == ["me:read boards:read boards:write updates:write"]
    assert "very-secret" not in url


async def test_exchange_code_sends_matching_verifier_and_returns_bearer_credentials() -> None:
    import base64
    import hashlib

    rec = Recorder()
    app = OAuthApp("cid", "very-secret")
    redirect = "https://foundry.example.test/cb"
    creds = await provider(rec).exchange_code(app, "code-1", redirect)
    sent = rec.bodies[0]
    assert sent["grant_type"] == "authorization_code" and sent["code"] == "code-1"
    challenge = parse_qs(urlsplit(PROVIDER.authorize_url(app, redirect, "s")).query)["code_challenge"][0]
    digest = base64.urlsafe_b64encode(hashlib.sha256(sent["code_verifier"].encode()).digest()).rstrip(b"=").decode()
    assert digest == challenge and 43 <= len(sent["code_verifier"]) <= 128
    assert creds.access_token == "NEW_ACCESS" and creds.refresh_token == "NEW_REFRESH"
    assert creds.extra["scheme"] == "bearer" and creds.expires_at is not None


async def test_refresh_rotates_token_and_invalid_grant_is_auth() -> None:
    rec = Recorder()
    old = Credentials("a", "r", extra={"scheme": "bearer"}, config={"k": "v"})
    new = await provider(rec).refresh(OAuthApp("cid", "sec"), old)
    assert rec.bodies[0]["refresh_token"] == "r" and new.refresh_token == "NEW_REFRESH" and new.config == {"k": "v"}
    bad = MondayProvider(transport=httpx.MockTransport(lambda r: httpx.Response(400, json={"error": "invalid_grant"})))
    with pytest.raises(ProviderError) as exc:
        await bad.refresh(OAuthApp("cid", "sec"), old)
    assert exc.value.kind == "auth"
    with pytest.raises(ProviderError):
        await PROVIDER.refresh(OAuthApp("cid", "sec"), Credentials("a"))
