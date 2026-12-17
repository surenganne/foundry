"""Connector building blocks without a database: credential crypto, the SSRF guard / SafeHttp, the registry and the
reusable provider contract suite (exercised against an HTTP-backed fake adapter, so SafeHttp is covered too)."""

import base64
import json
from collections.abc import Mapping
from typing import Any

import httpx
import pytest

from app.config import Settings
from app.integrations import registry
from app.integrations.base import (
    AccountInfo,
    BaseProvider,
    Container,
    Credentials,
    ExternalIssue,
    InboundEvent,
    IssueDraft,
    IssuePatch,
    Status,
)
from app.integrations.crypto import Crypto, CryptoError, generate_key, needs_rotation
from app.integrations.errors import ProviderError, UrlNotAllowedError
from app.integrations.http import SafeHttp, assert_url_allowed, raise_for_status
from app.integrations.testing import (
    ContractScenario,
    FakeProvider,
    WebhookFixture,
    run_provider_contract,
    sign,
)

# ---- crypto ----------------------------------------------------------------------------------------------------


def test_crypto_round_trip_and_randomised_nonce() -> None:
    crypto = Crypto(generate_key())
    a, b = crypto.encrypt_json({"t": "secret-token"}, "conn-1"), crypto.encrypt_json({"t": "secret-token"}, "conn-1")
    assert a != b and a.startswith("v1.") and "secret-token" not in a
    assert crypto.decrypt_json(a, "conn-1") == {"t": "secret-token"}
    assert not needs_rotation(a) and needs_rotation("v0.abc")


def test_crypto_detects_tampering_wrong_key_and_wrong_context() -> None:
    crypto = Crypto(generate_key())
    token = crypto.encrypt("hello", "ctx")
    body = bytearray(base64.urlsafe_b64decode(token[3:] + "=="))
    body[-1] ^= 1  # flip one bit of the tag
    forged = "v1." + base64.urlsafe_b64encode(bytes(body)).decode()
    for bad, aad in ((forged, "ctx"), (token, "other"), ("v1.", "ctx"), ("v9." + token[3:], "ctx"), ("garbage", "ctx")):
        with pytest.raises(CryptoError):
            crypto.decrypt(bad, aad)
    with pytest.raises(CryptoError):
        Crypto(generate_key()).decrypt(token, "ctx")  # another key


def test_crypto_key_validation_and_settings() -> None:
    for bad in ("", "not base64 !!", base64.urlsafe_b64encode(b"short").decode()):
        with pytest.raises(CryptoError):
            Crypto(bad)
    assert Crypto.from_settings(Settings()) is None  # unset: feature "not configured", never plaintext
    assert Crypto.from_settings(Settings(INTEGRATIONS_ENCRYPTION_KEY="short")) is None  # type: ignore[arg-type]
    assert Crypto.from_settings(Settings(INTEGRATIONS_ENCRYPTION_KEY=generate_key())) is not None  # type: ignore[arg-type]


def test_credentials_repr_hides_secrets() -> None:
    creds = Credentials("tok-123", "ref-456", email="a@example.test", extra={"k": "v"})
    assert "tok-123" not in repr(creds) and "ref-456" not in repr(creds) and "a@example.test" not in repr(creds)


# ---- SSRF guard ---------------------------------------------------------------------------------------------------
HOSTS = ("api.vendor.example.com", "*.tenant.example.net")


@pytest.mark.parametrize(
    "url",
    [
        "http://api.vendor.example.com/x",  # not https
        "https://evil.example.org/x",
        "https://api.vendor.example.com.evil.test/x",
        "https://tenant.example.net/x",  # wildcard matches sub-domains only
        "https://127.0.0.1/x",
        "https://169.254.169.254/latest/meta-data",
        "https://[::1]/x",
        "https://user:pw@api.vendor.example.com/x",
        "file:///etc/passwd",
    ],
)
def test_ssrf_guard_rejects(url: str) -> None:
    with pytest.raises(UrlNotAllowedError):
        assert_url_allowed(url, HOSTS)


def test_ssrf_guard_accepts_allow_listed_hosts() -> None:
    assert assert_url_allowed("https://API.vendor.example.com/x?y=1", HOSTS) == "api.vendor.example.com"
    assert assert_url_allowed("https://acme.tenant.example.net/rest", HOSTS) == "acme.tenant.example.net"


async def test_safe_http_blocks_private_resolution_redirects_and_oversize() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/redirect":
            return httpx.Response(302, headers={"location": "https://169.254.169.254/"})
        if request.url.path == "/big":
            return httpx.Response(200, content=b"x" * 2048)
        return httpx.Response(200, json={"ok": True})

    transport = httpx.MockTransport(handler)

    async def private(_: str) -> list[str]:
        return ["10.0.0.5"]

    async def public(_: str) -> list[str]:
        return ["93.184.216.34"]

    async with SafeHttp(HOSTS, transport=transport, resolver=private) as http:  # DNS rebinding to a private address
        with pytest.raises(UrlNotAllowedError):
            await http.request("GET", "https://api.vendor.example.com/x")
    async with SafeHttp(HOSTS, transport=transport, resolver=public, max_bytes=1024) as http:
        assert (await http.request("GET", "https://api.vendor.example.com/ok")).json() == {"ok": True}
        redirected = await http.request("GET", "https://api.vendor.example.com/redirect")
        assert redirected.status_code == 302  # never followed
        with pytest.raises(ProviderError, match="too large"):
            await http.request("GET", "https://api.vendor.example.com/big")
        with pytest.raises(UrlNotAllowedError):
            await http.request("GET", "https://evil.example.org/ok")


def test_status_mapping_never_leaks_bodies() -> None:
    for code, kind in (
        (401, "auth"),
        (403, "auth"),
        (404, "not_found"),
        (429, "rate_limited"),
        (503, "transient"),
        (400, "permanent"),
    ):
        with pytest.raises(ProviderError) as exc:
            raise_for_status(httpx.Response(code, text="Bearer abc.def.ghi leaked-body"))
        assert exc.value.kind == kind and "leaked-body" not in str(exc.value)


# ---- registry ----------------------------------------------------------------------------------------------------
def test_registry_lists_only_registered_adapters() -> None:
    fake = FakeProvider("asana")
    assert registry.get("asana") is None
    registry.register(fake)
    try:
        assert [p.key for p in registry.list_providers()] == ["asana"]
    finally:
        registry.unregister("asana")
    assert registry.list_providers() == []
    with pytest.raises(ValueError):
        registry.register(FakeProvider("trello"))


# ---- contract suite, exercised with an HTTP-backed fake adapter ----------------------------------------------------
class HttpFake(BaseProvider):
    """A tiny adapter written the way real ones are: SafeHttp + raise_for_status + recorded-style fixtures."""

    key = "monday"
    display_name = "HttpFake"
    allowed_hosts = ("api.httpfake.example.test",)
    BASE = "https://api.httpfake.example.test"

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport

    async def _call(self, creds: Credentials, method: str, path: str, **kw: Any) -> Any:
        async with SafeHttp(self.allowed_hosts, transport=self._transport) as http:
            r = await http.request(
                method, self.BASE + path, headers={"authorization": f"Bearer {creds.access_token}"}, **kw
            )
        raise_for_status(r)
        return r.json()

    @staticmethod
    def _issue(d: Mapping[str, Any]) -> ExternalIssue:
        from datetime import datetime

        return ExternalIssue(
            d["id"], d.get("key"), None, d["title"], d.get("status"), datetime.fromisoformat(d["updated"])
        )

    async def verify(self, creds: Credentials) -> AccountInfo:
        d = await self._call(creds, "GET", "/me")
        return AccountInfo(d["id"], d["name"])

    async def list_containers(self, creds: Credentials, config: Mapping[str, Any] | None = None) -> list[Container]:
        return [Container(c["id"], c["name"]) for c in await self._call(creds, "GET", "/boards")]

    async def list_statuses(self, creds: Credentials, container_id: str) -> list[Status]:
        return [Status(s["id"], s["name"]) for s in await self._call(creds, "GET", f"/boards/{container_id}/statuses")]

    async def create_issue(self, creds: Credentials, container_id: str, draft: IssueDraft) -> ExternalIssue:
        return self._issue(await self._call(creds, "POST", "/issues", json={"title": draft.title}))

    async def update_issue(self, creds: Credentials, external_id: str, patch: IssuePatch) -> ExternalIssue:
        return self._issue(await self._call(creds, "PATCH", f"/issues/{external_id}", json={"title": patch.title}))

    async def get_issue(self, creds: Credentials, external_id: str) -> ExternalIssue:
        return self._issue(await self._call(creds, "GET", f"/issues/{external_id}"))

    async def add_comment(self, creds: Credentials, external_id: str, body: str) -> None:
        await self._call(creds, "POST", f"/issues/{external_id}/comments", json={"body": body})

    async def list_changed(
        self, creds: Credentials, container_id: str, cursor: str | None
    ) -> tuple[list[ExternalIssue], str | None]:
        return [self._issue(i) for i in await self._call(creds, "GET", "/changed")], "cursor-1"

    def verify_webhook(self, headers: Mapping[str, str], body: bytes, secret: str) -> bool:
        import hmac

        return bool(secret) and hmac.compare_digest(sign(secret, body), headers.get("x-sig", ""))

    def parse_webhook(self, headers: Mapping[str, str], body: bytes) -> list[InboundEvent]:
        return [InboundEvent("issue_updated", json.loads(body)["id"])]


def _recorded(request: httpx.Request) -> httpx.Response:
    issue = {"id": "i1", "key": "K-1", "title": "T", "status": "s1", "updated": "2030-01-01T00:00:00+00:00"}
    routes: dict[tuple[str, str], Any] = {
        ("GET", "/me"): {"id": "u1", "name": "Acme"},
        ("GET", "/boards"): [{"id": "b1", "name": "Board"}],
        ("GET", "/boards/b1/statuses"): [{"id": "s1", "name": "Todo"}],
        ("POST", "/issues"): issue,
        ("PATCH", "/issues/i1"): issue,
        ("GET", "/issues/i1"): issue,
        ("POST", "/issues/i1/comments"): {},
        ("GET", "/changed"): [issue],
    }
    if request.headers["authorization"] != "Bearer contract-token":
        return httpx.Response(401, json={"error": "secret-looking-body"})
    return httpx.Response(200, json=routes[(request.method, request.url.path)])


async def test_contract_suite_passes_for_a_correct_adapter() -> None:
    body = json.dumps({"id": "i1"}).encode()
    scenario = ContractScenario(
        creds=Credentials("contract-token"),
        container_id="b1",
        transport=lambda: httpx.MockTransport(_recorded),
        webhook=WebhookFixture({"x-sig": sign("whsec", body)}, body, "whsec"),
    )

    def factory(transport: httpx.AsyncBaseTransport | None) -> HttpFake:
        return HttpFake(transport)

    # error probes answer 401/429/500/404 regardless of the route, with a secret-looking body that must not leak
    await run_provider_contract(factory, scenario)


async def test_contract_suite_catches_violations() -> None:
    class LeakyWebhook(HttpFake):
        def verify_webhook(self, headers: Mapping[str, str], body: bytes, secret: str) -> bool:
            return True  # accepts anything: must be flagged

    body = b'{"id": "i1"}'
    scenario = ContractScenario(
        creds=Credentials("contract-token"),
        container_id="b1",
        transport=lambda: httpx.MockTransport(_recorded),
        webhook=WebhookFixture({"x-sig": sign("whsec", body)}, body, "whsec"),
    )
    with pytest.raises(AssertionError, match="tampered"):
        await run_provider_contract(lambda t: LeakyWebhook(t), scenario)

    class Wide(HttpFake):
        allowed_hosts = ("*",)

    with pytest.raises(AssertionError, match="bad allowed host"):
        await run_provider_contract(lambda t: Wide(t), scenario)


async def test_fake_provider_matches_the_protocol_surface() -> None:
    fake = FakeProvider()
    creds = Credentials("good-token")
    issue = await fake.create_issue(creds, "c1", IssueDraft("T", "D", "s_todo"))
    edited = fake.external_edit(issue.id, title="Edited")
    headers, body = fake.webhook_request("issue_updated", edited, "sec", "d1")
    assert fake.verify_webhook(headers, body, "sec") and not fake.verify_webhook(headers, body, "other")
    assert not fake.verify_webhook(headers, body, "")
    events = fake.parse_webhook(headers, body)
    assert events[0].issue is not None and events[0].issue.title == "Edited"
