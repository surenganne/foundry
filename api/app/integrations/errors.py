"""Errors adapters raise. Messages must be safe to persist in `IntegrationConnection.lastError`: no tokens, no URLs with
secrets, no response bodies."""

from __future__ import annotations

from typing import Literal

ErrorKind = Literal["auth", "rate_limited", "not_found", "transient", "permanent", "config"]


class ProviderError(Exception):
    """kind drives the engine: auth -> refresh / connection `error`; rate_limited and transient -> backoff and retry;
    not_found and permanent -> the outbox row is `dead` at once; config -> the link/connection is misconfigured."""

    def __init__(self, kind: ErrorKind, message: str, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.kind: ErrorKind = kind
        self.message = message
        self.retry_after = retry_after

    @property
    def retryable(self) -> bool:
        return self.kind in ("rate_limited", "transient", "auth")


class UrlNotAllowedError(ProviderError):
    """SSRF guard rejection: non-https, a host outside the provider's allow-list, or a private/loopback address."""

    def __init__(self, message: str = "URL is not allowed for this provider") -> None:
        super().__init__("config", message)


class WebhookHandshakeError(Exception):
    pass
