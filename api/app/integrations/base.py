"""The adapter contract. A provider (Linear, Jira Cloud, Asana, monday.com) is one class implementing `Provider`.

Rules for adapters (details and a worked example in docs/CONNECTORS.md):
  * only talk to the vendor through `SafeHttp` (app/integrations/http.py): it enforces https, the provider's host
    allow-list, no private addresses, no redirects, timeouts and a response size cap;
  * raise `ProviderError` (never let httpx exceptions or response bodies escape) with a message safe to store;
  * never log or raise credentials; `Credentials.__repr__` hides them but do not rely on it;
  * be stateless: the registry keeps ONE instance per provider and the engine calls it concurrently;
  * take `transport: httpx.AsyncBaseTransport | None = None` in `__init__` so tests can inject recorded fixtures.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal, Protocol, runtime_checkable

from app.integrations.errors import ProviderError

PROVIDER_KEYS = ("linear", "jira", "asana", "monday")
FOUNDRY_STATUSES = ("open", "assigned", "in_progress", "to_verify", "done", "closed")
FOUNDRY_PRIORITIES = ("low", "medium", "high", "critical")


@dataclass
class Credentials:
    """Decrypted credentials. `config` is the connection's non-secret config (Jira cloudId / site URL, ...) and is
    copied in by the engine; it is not part of the encrypted blob."""

    access_token: str = field(repr=False)
    refresh_token: str | None = field(default=None, repr=False)
    expires_at: float | None = None  # epoch seconds; None = does not expire (API tokens)
    email: str | None = field(default=None, repr=False)  # Jira API-token auth is email + token
    extra: dict[str, str] = field(default_factory=dict, repr=False)
    config: dict[str, Any] = field(default_factory=dict)

    def to_json(self) -> dict[str, Any]:
        return {
            "access_token": self.access_token,
            "refresh_token": self.refresh_token,
            "expires_at": self.expires_at,
            "email": self.email,
            "extra": self.extra,
        }

    @classmethod
    def from_json(cls, data: Mapping[str, Any], config: Mapping[str, Any] | None = None) -> Credentials:
        return cls(
            access_token=str(data["access_token"]),
            refresh_token=data.get("refresh_token"),
            expires_at=data.get("expires_at"),
            email=data.get("email"),
            extra=dict(data.get("extra") or {}),
            config=dict(config or {}),
        )

    def dumps(self) -> str:
        return json.dumps(self.to_json())


@dataclass(frozen=True)
class OAuthApp:
    client_id: str
    client_secret: str = field(repr=False)


@dataclass(frozen=True)
class AccountInfo:
    """Result of `verify`. `config` is merged into IntegrationConnection.config (e.g. {"cloudId": ..., "site": ...})."""

    account_id: str
    display_name: str
    config: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Container:
    """A Linear team, Jira project, Asana project or monday board."""

    id: str
    name: str


@dataclass(frozen=True)
class Status:
    id: str
    name: str
    category: str | None = None  # todo | in_progress | done when the vendor tells


@dataclass(frozen=True)
class IssueDraft:
    """Everything the engine ever sends: title, description (already containing the acceptance-criteria checklist and
    the Foundry back-link), status, priority, story points. Nothing else, never people."""

    title: str
    description: str
    status_id: str | None = None
    priority: Literal["low", "medium", "high", "critical"] = "medium"
    story_points: float | None = None


@dataclass(frozen=True)
class IssuePatch:
    """Same fields as IssueDraft; None means "leave unchanged"."""

    title: str | None = None
    description: str | None = None
    status_id: str | None = None
    priority: Literal["low", "medium", "high", "critical"] | None = None
    story_points: float | None = None


@dataclass(frozen=True)
class ExternalIssue:
    id: str
    key: str | None
    url: str | None
    title: str
    status_id: str | None
    updated_at: datetime | None  # timezone-aware; the loop guard and last-write-wins depend on it
    description: str | None = None
    container_id: str | None = None


EventKind = Literal["issue_created", "issue_updated", "issue_deleted", "comment"]


@dataclass(frozen=True)
class InboundEvent:
    kind: EventKind
    external_id: str
    delivery_id: str | None = None  # vendor delivery / event id; the engine falls back to a body hash
    container_id: str | None = None
    issue: ExternalIssue | None = None  # may be partial (title/status/updated_at); the engine re-fetches if None


@dataclass(frozen=True)
class Handshake:
    """Response to a vendor challenge (Asana `X-Hook-Secret`, monday `challenge`). `new_secret` is the secret the
    vendor chose (Asana); the engine stores it only while a registration is pending."""

    status_code: int = 200
    headers: dict[str, str] = field(default_factory=dict)
    body: dict[str, Any] = field(default_factory=dict)
    new_secret: str | None = None


@runtime_checkable
class Provider(Protocol):
    @property
    def key(self) -> str: ...  # one of PROVIDER_KEYS
    @property
    def display_name(self) -> str: ...
    @property
    def supports_oauth(self) -> bool: ...
    @property
    def allowed_hosts(self) -> Sequence[str]: ...  # https hosts; "*.example.com" matches sub-domains only

    async def verify(self, creds: Credentials) -> AccountInfo: ...
    async def list_containers(self, creds: Credentials, config: Mapping[str, Any] | None = None) -> list[Container]: ...
    async def list_statuses(self, creds: Credentials, container_id: str) -> list[Status]: ...
    async def create_issue(self, creds: Credentials, container_id: str, draft: IssueDraft) -> ExternalIssue: ...
    async def update_issue(self, creds: Credentials, external_id: str, patch: IssuePatch) -> ExternalIssue: ...
    async def get_issue(self, creds: Credentials, external_id: str) -> ExternalIssue: ...
    async def add_comment(self, creds: Credentials, external_id: str, body: str) -> None: ...
    async def list_changed(
        self, creds: Credentials, container_id: str, cursor: str | None
    ) -> tuple[list[ExternalIssue], str | None]: ...
    async def register_webhook(self, creds: Credentials, container_id: str, url: str, secret: str) -> str | None: ...
    async def delete_webhook(self, creds: Credentials, container_id: str, webhook_id: str) -> None: ...
    def verify_webhook(self, headers: Mapping[str, str], body: bytes, secret: str) -> bool: ...
    def parse_webhook(self, headers: Mapping[str, str], body: bytes) -> list[InboundEvent]: ...
    def handshake(self, headers: Mapping[str, str], body: bytes) -> Handshake | None: ...
    def authorize_url(self, app: OAuthApp, redirect_uri: str, state: str) -> str: ...
    async def exchange_code(self, app: OAuthApp, code: str, redirect_uri: str) -> Credentials: ...
    async def refresh(self, app: OAuthApp, creds: Credentials) -> Credentials: ...


class BaseProvider:
    """Optional convenience base: sensible defaults for the parts many vendors do not have. Subclass and override."""

    key = ""
    display_name = ""
    supports_oauth = False
    allowed_hosts: Sequence[str] = ()

    def handshake(self, headers: Mapping[str, str], body: bytes) -> Handshake | None:
        return None

    async def list_changed(
        self, creds: Credentials, container_id: str, cursor: str | None
    ) -> tuple[list[ExternalIssue], str | None]:
        return [], cursor

    async def register_webhook(self, creds: Credentials, container_id: str, url: str, secret: str) -> str | None:
        return None  # None = no webhook support: the engine polls

    async def delete_webhook(self, creds: Credentials, container_id: str, webhook_id: str) -> None:
        return None

    def authorize_url(self, app: OAuthApp, redirect_uri: str, state: str) -> str:
        raise ProviderError("config", "OAuth is not supported by this provider")

    async def exchange_code(self, app: OAuthApp, code: str, redirect_uri: str) -> Credentials:
        raise ProviderError("config", "OAuth is not supported by this provider")

    async def refresh(self, app: OAuthApp, creds: Credentials) -> Credentials:
        raise ProviderError("config", "OAuth is not supported by this provider")
