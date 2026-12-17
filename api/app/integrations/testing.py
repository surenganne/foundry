"""Test helpers for connectors: `FakeProvider` (in-memory vendor, used by the engine tests) and
`run_provider_contract` (the reusable contract suite every real adapter runs against recorded fixtures).

Importing this module never registers anything; tests register `FakeProvider` explicitly. Not used in production code.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from app.integrations.base import (
    PROVIDER_KEYS,
    AccountInfo,
    BaseProvider,
    Container,
    Credentials,
    ExternalIssue,
    Handshake,
    InboundEvent,
    IssueDraft,
    IssuePatch,
    OAuthApp,
    Provider,
    Status,
)
from app.integrations.errors import ProviderError
from app.integrations.http import assert_url_allowed

_EPOCH = datetime(2030, 1, 1, tzinfo=UTC)


def sign(secret: str, body: bytes) -> str:
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


class FakeProvider(BaseProvider):
    """An in-memory tracker. `calls` records (method, args) for assertions; `fail_next` injects ProviderErrors;
    `external_edit` simulates a user editing the issue in the vendor UI. Time is a deterministic counter."""

    key = "linear"
    display_name = "Fake Tracker"
    supports_oauth = True
    allowed_hosts = ("api.fake-tracker.example.test",)

    def __init__(self, key: str = "linear", webhooks: bool = True) -> None:
        self.key = key
        self.webhooks = webhooks
        self.issues: dict[str, ExternalIssue] = {}
        self.comments: dict[str, list[str]] = {}
        self.statuses = [Status("s_todo", "Todo", "todo"), Status("s_doing", "Doing", "in_progress")]
        self.statuses += [Status("s_review", "Review", "in_progress"), Status("s_done", "Done", "done")]
        self.calls: list[tuple[str, Any]] = []
        self.fail_next: list[ProviderError] = []
        self.valid_tokens = {"good-token"}
        self.hooks: dict[str, str] = {}
        self._last = _EPOCH.replace(year=2000)
        self._seq = 0

    # -- helpers for tests ---------------------------------------------------------------------------------------
    def now(self) -> datetime:
        """Real time, forced strictly increasing by at least 1 ms (so edits order against Foundry's own writes)."""
        moment = max(datetime.now(UTC), self._last + timedelta(milliseconds=1))
        self._last = moment
        return moment

    def external_edit(self, external_id: str, **fields: Any) -> ExternalIssue:
        issue = replace(self.issues[external_id], updated_at=self.now(), **fields)
        self.issues[external_id] = issue
        return issue

    def seed(self, title: str, status_id: str = "s_todo", container_id: str = "c1") -> ExternalIssue:
        self._seq += 1
        issue = ExternalIssue(
            f"id{self._seq}", f"FAKE-{self._seq}", f"https://fake.example.test/i/{self._seq}", title, status_id,
            self.now(), None, container_id,
        )  # fmt: skip
        self.issues[issue.id] = issue
        return issue

    def webhook_request(
        self, kind: str, issue: ExternalIssue, secret: str, delivery_id: str
    ) -> tuple[dict[str, str], bytes]:
        body = json.dumps(
            {
                "deliveryId": delivery_id,
                "type": kind,
                "issue": {
                    "id": issue.id, "key": issue.key, "title": issue.title, "status": issue.status_id,
                    "updatedAt": issue.updated_at.isoformat() if issue.updated_at else None,
                    "container": issue.container_id,
                },
            }
        ).encode()  # fmt: skip
        return {"x-fake-signature": sign(secret, body), "content-type": "application/json"}, body

    def _enter(self, name: str, *args: Any) -> None:
        self.calls.append((name, args))
        if self.fail_next:
            raise self.fail_next.pop(0)

    def _auth(self, creds: Credentials) -> None:
        if creds.access_token not in self.valid_tokens:
            raise ProviderError("auth", "The provider rejected the credentials (HTTP 401)")

    # -- Provider ------------------------------------------------------------------------------------------------
    async def verify(self, creds: Credentials) -> AccountInfo:
        self._enter("verify")
        self._auth(creds)
        return AccountInfo("acct-1", "Fake Workspace", {"site": "fake"})

    async def list_containers(self, creds: Credentials, config: Mapping[str, Any] | None = None) -> list[Container]:
        self._enter("list_containers")
        self._auth(creds)
        return [Container("c1", "Container One"), Container("c2", "Container Two")]

    async def list_statuses(self, creds: Credentials, container_id: str) -> list[Status]:
        self._enter("list_statuses", container_id)
        self._auth(creds)
        return list(self.statuses)

    async def create_issue(self, creds: Credentials, container_id: str, draft: IssueDraft) -> ExternalIssue:
        self._enter("create_issue", container_id, draft)
        self._auth(creds)
        self._seq += 1
        issue = ExternalIssue(
            f"id{self._seq}", f"FAKE-{self._seq}", f"https://fake.example.test/i/{self._seq}", draft.title,
            draft.status_id or "s_todo", self.now(), draft.description, container_id,
        )  # fmt: skip
        self.issues[issue.id] = issue
        return issue

    async def update_issue(self, creds: Credentials, external_id: str, patch: IssuePatch) -> ExternalIssue:
        self._enter("update_issue", external_id, patch)
        self._auth(creds)
        if external_id not in self.issues:
            raise ProviderError("not_found", "The provider reported the item as not found (HTTP 404)")
        changes = {
            k: v
            for k, v in (("title", patch.title), ("description", patch.description), ("status_id", patch.status_id))
            if v is not None
        }
        return self.external_edit(external_id, **changes)

    async def get_issue(self, creds: Credentials, external_id: str) -> ExternalIssue:
        self._enter("get_issue", external_id)
        self._auth(creds)
        if external_id not in self.issues:
            raise ProviderError("not_found", "The provider reported the item as not found (HTTP 404)")
        return self.issues[external_id]

    async def add_comment(self, creds: Credentials, external_id: str, body: str) -> None:
        self._enter("add_comment", external_id, body)
        self._auth(creds)
        self.comments.setdefault(external_id, []).append(body)

    async def list_changed(
        self, creds: Credentials, container_id: str, cursor: str | None
    ) -> tuple[list[ExternalIssue], str | None]:
        self._enter("list_changed", container_id, cursor)
        self._auth(creds)
        since = datetime.fromisoformat(cursor) if cursor else datetime.min.replace(tzinfo=UTC)
        changed = [
            i for i in self.issues.values()
            if i.container_id == container_id and i.updated_at is not None and i.updated_at > since
        ]  # fmt: skip
        newest = max((i.updated_at for i in changed if i.updated_at), default=None)
        return changed, newest.isoformat() if newest else cursor

    async def register_webhook(self, creds: Credentials, container_id: str, url: str, secret: str) -> str | None:
        self._enter("register_webhook", container_id, url)
        self._auth(creds)
        if not self.webhooks:
            return None
        hook_id = f"hook{len(self.hooks) + 1}"
        self.hooks[hook_id] = secret
        return hook_id

    async def delete_webhook(self, creds: Credentials, container_id: str, webhook_id: str) -> None:
        self._enter("delete_webhook", container_id, webhook_id)
        self.hooks.pop(webhook_id, None)

    def verify_webhook(self, headers: Mapping[str, str], body: bytes, secret: str) -> bool:
        given = {k.lower(): v for k, v in headers.items()}.get("x-fake-signature", "")
        return bool(secret) and hmac.compare_digest(sign(secret, body), given)

    def parse_webhook(self, headers: Mapping[str, str], body: bytes) -> list[InboundEvent]:
        data = json.loads(body)
        raw = data.get("issue") or {}
        updated = datetime.fromisoformat(raw["updatedAt"]) if raw.get("updatedAt") else None
        issue = ExternalIssue(
            raw["id"],
            raw.get("key"),
            None,
            raw.get("title", ""),
            raw.get("status"),
            updated,
            None,
            raw.get("container"),
        )
        return [InboundEvent(data["type"], raw["id"], data.get("deliveryId"), raw.get("container"), issue)]

    def handshake(self, headers: Mapping[str, str], body: bytes) -> Handshake | None:
        h = {k.lower(): v for k, v in headers.items()}
        if "x-fake-hook-secret" in h:
            return Handshake(200, {"x-fake-hook-secret": h["x-fake-hook-secret"]}, {}, h["x-fake-hook-secret"])
        return None

    def authorize_url(self, app: OAuthApp, redirect_uri: str, state: str) -> str:
        return (
            f"https://fake.example.test/authorize?client_id={app.client_id}&redirect_uri={redirect_uri}&state={state}"
        )

    async def exchange_code(self, app: OAuthApp, code: str, redirect_uri: str) -> Credentials:
        self._enter("exchange_code")
        if code != "good-code":
            raise ProviderError("auth", "The provider rejected the authorization code (HTTP 400)")
        return Credentials("good-token", "refresh-1", _EPOCH.timestamp() + 3600)

    async def refresh(self, app: OAuthApp, creds: Credentials) -> Credentials:
        self._enter("refresh")
        if creds.refresh_token != "refresh-1":  # noqa: S105
            raise ProviderError("auth", "The provider rejected the refresh token (HTTP 400)")
        return Credentials("good-token", "refresh-1", datetime.now(UTC).timestamp() + 3600)


# ---- contract suite ----------------------------------------------------------------------------------------------
ProviderFactory = Callable[[httpx.AsyncBaseTransport | None], Provider]


@dataclass
class WebhookFixture:
    """A recorded, correctly signed delivery plus the secret it was signed with (use a throw-away test secret)."""

    headers: dict[str, str]
    body: bytes
    secret: str
    expected_kinds: Sequence[str] = ("issue_updated",)


@dataclass
class ContractScenario:
    """Everything the suite needs. `transport` serves the recorded vendor responses for the happy path (an
    `httpx.MockTransport` that replays your fixtures in the order the suite calls them).
    `error_secret` is the access token inside `creds`; the suite proves it never appears in an error message."""

    creds: Credentials
    container_id: str
    transport: Callable[[], httpx.AsyncBaseTransport]
    draft: IssueDraft = field(default_factory=lambda: IssueDraft("Contract task", "Body"))
    webhook: WebhookFixture | None = None
    oauth_app: OAuthApp = field(default_factory=lambda: OAuthApp("client-id", "client-secret"))
    skip: Sequence[str] = ()  # names of checks to skip, e.g. ("webhook",) for a poll-only vendor


def status_transport(status: int) -> httpx.MockTransport:
    return httpx.MockTransport(lambda request: httpx.Response(status, json={"error": "secret-looking-body"}))


async def _expects(kind: str, call: Callable[[], Awaitable[Any]], secret: str) -> None:
    try:
        await call()
    except ProviderError as exc:
        assert exc.kind == kind, f"expected ProviderError({kind!r}), got {exc.kind!r}"
        assert secret not in str(exc), "credentials leaked into an error message"
        assert "secret-looking-body" not in str(exc), "response body leaked into an error message"
    else:
        raise AssertionError(f"expected ProviderError({kind!r}), nothing was raised")


async def run_provider_contract(factory: ProviderFactory, scenario: ContractScenario) -> None:
    """Raises AssertionError describing the first contract violation. Call from one pytest test per adapter."""
    skip = set(scenario.skip)
    provider = factory(scenario.transport())
    c = scenario.creds

    assert provider.key in PROVIDER_KEYS and provider.display_name
    assert provider.allowed_hosts, "allowed_hosts must not be empty"
    for host in provider.allowed_hosts:
        assert host != "*" and not host.startswith(("http", "/")) and "/" not in host, f"bad allowed host {host!r}"
        assert_url_allowed(f"https://{host.replace('*.', 'tenant.')}/x", provider.allowed_hosts)
    for bad in (
        "http://" + provider.allowed_hosts[0].replace("*.", "t."),
        "https://169.254.169.254/",
        "https://evil.test/",
    ):
        try:
            assert_url_allowed(bad, provider.allowed_hosts)
        except ProviderError:
            pass
        else:
            raise AssertionError(f"SSRF guard accepted {bad}")

    info = await provider.verify(c)
    assert isinstance(info, AccountInfo) and info.account_id
    containers = await provider.list_containers(c)
    assert containers and all(isinstance(x, Container) and x.id and x.name for x in containers)
    statuses = await provider.list_statuses(c, scenario.container_id)
    assert statuses and all(isinstance(s, Status) and s.id for s in statuses)

    created = await provider.create_issue(c, scenario.container_id, scenario.draft)
    assert isinstance(created, ExternalIssue) and created.id
    assert created.updated_at is None or created.updated_at.tzinfo is not None, "updated_at must be timezone-aware"
    updated = await provider.update_issue(c, created.id, IssuePatch(title=scenario.draft.title + " v2"))
    assert isinstance(updated, ExternalIssue) and updated.id == created.id
    fetched = await provider.get_issue(c, created.id)
    assert fetched.id == created.id
    await provider.add_comment(c, created.id, "Comment from the contract suite")
    changed, cursor = await provider.list_changed(c, scenario.container_id, None)
    assert isinstance(changed, list) and all(isinstance(i, ExternalIssue) for i in changed)
    assert cursor is None or isinstance(cursor, str)

    if provider.supports_oauth:
        url = provider.authorize_url(scenario.oauth_app, "https://foundry.example.test/cb", "state-123")
        assert url.startswith("https://") and "state-123" in url and "client-secret" not in url

    if "webhook" not in skip and scenario.webhook is not None:
        w = scenario.webhook
        assert provider.verify_webhook(w.headers, w.body, w.secret) is True, "recorded signature must verify"
        assert provider.verify_webhook(w.headers, w.body + b" ", w.secret) is False, "tampered body must fail"
        assert provider.verify_webhook(w.headers, w.body, w.secret + "x") is False, "wrong secret must fail"
        assert provider.verify_webhook({}, w.body, w.secret) is False, "missing signature must fail"
        assert provider.verify_webhook(w.headers, w.body, "") is False, "empty secret must never verify"
        events = provider.parse_webhook(w.headers, w.body)
        assert [e.kind for e in events] == list(w.expected_kinds)
        assert all(isinstance(e, InboundEvent) and e.external_id for e in events)

    if "errors" not in skip:
        token = c.access_token
        for status, kind in ((401, "auth"), (429, "rate_limited"), (500, "transient"), (404, "not_found")):
            failing = factory(status_transport(status))
            await _expects(kind, lambda p=failing: p.get_issue(c, "missing"), token)  # type: ignore[misc]
