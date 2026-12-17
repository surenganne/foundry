"""Outbound HTTP for adapters: the only sanctioned way to call a vendor.

Guards: https only; host must match the provider's allow-list (exact or `*.suffix`); IP-literal hosts and hosts that
resolve to loopback / private / link-local / reserved addresses are refused; redirects are never followed (a 30x is
returned as-is so an open redirect cannot pivot to an internal host); connect/read timeouts; the response body is
streamed and capped (`max_bytes`). Errors carry a status code only, never a body or a URL query.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any
from urllib.parse import urlsplit

import httpx

from app.integrations.errors import ProviderError, UrlNotAllowedError

DEFAULT_TIMEOUT = httpx.Timeout(20.0, connect=5.0)
DEFAULT_MAX_BYTES = 5 * 1024 * 1024
Resolver = Callable[[str], Awaitable[Sequence[str]]]


def _host_allowed(host: str, allowed: Sequence[str]) -> bool:
    host = host.lower().rstrip(".")
    for pattern in allowed:
        p = pattern.lower()
        if p.startswith("*."):
            if host.endswith(p[1:]) and len(host) > len(p) - 1:
                return True
        elif host == p:
            return True
    return False


def _is_public(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip.split("%")[0])
    except ValueError:
        return False
    return addr.is_global and not addr.is_multicast


def assert_url_allowed(url: str, allowed_hosts: Sequence[str]) -> str:
    """Synchronous part of the guard (scheme, userinfo, host allow-list, IP literals). Returns the lower-cased host."""
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        raise UrlNotAllowedError()
    host = parts.hostname.lower().rstrip(".")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        raise UrlNotAllowedError()  # IP literals are never allow-listed
    if not _host_allowed(host, allowed_hosts):
        raise UrlNotAllowedError()
    return host


async def _system_resolver(host: str) -> Sequence[str]:
    infos = await asyncio.get_running_loop().getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    return [str(info[4][0]) for info in infos]


class SafeHttp:
    """Async client bound to one provider's allow-list. Use as `async with SafeHttp(hosts) as http:`."""

    def __init__(
        self,
        allowed_hosts: Sequence[str],
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: httpx.Timeout = DEFAULT_TIMEOUT,
        max_bytes: int = DEFAULT_MAX_BYTES,
        resolver: Resolver | None = None,
    ) -> None:
        self._allowed = tuple(allowed_hosts)
        self._max = max_bytes
        # An injected transport (tests / recorded fixtures) never touches the network, so DNS is skipped for it.
        self._resolver: Resolver | None = (
            resolver if resolver is not None else (None if transport else _system_resolver)
        )
        self._client = httpx.AsyncClient(transport=transport, timeout=timeout, follow_redirects=False)

    async def __aenter__(self) -> SafeHttp:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self._client.aclose()

    async def request(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        json: Any = None,
        params: Mapping[str, str] | None = None,
        data: Mapping[str, str] | None = None,
        auth: tuple[str, str] | None = None,
    ) -> httpx.Response:
        host = assert_url_allowed(url, self._allowed)
        if self._resolver is not None:
            try:
                addresses = await self._resolver(host)
            except OSError:
                raise ProviderError("transient", "DNS lookup failed") from None
            if not addresses or not all(_is_public(a) for a in addresses):
                raise UrlNotAllowedError()
        try:
            async with self._client.stream(
                method, url, headers=headers, json=json, params=params, data=data, auth=auth
            ) as response:
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > self._max:
                        raise ProviderError("permanent", "Response from the provider is too large")
                return httpx.Response(
                    response.status_code, headers=response.headers, content=bytes(body), request=response.request
                )
        except ProviderError:
            raise
        except httpx.TimeoutException:
            raise ProviderError("transient", "The provider did not answer in time") from None
        except httpx.HTTPError:
            raise ProviderError("transient", "Could not reach the provider") from None


def raise_for_status(response: httpx.Response) -> None:
    """Map an HTTP status to a ProviderError (status code only in the message)."""
    code = response.status_code
    if code < 400:
        return
    if code in (401, 403):
        raise ProviderError("auth", f"The provider rejected the credentials (HTTP {code})")
    if code == 404:
        raise ProviderError("not_found", "The provider reported the item as not found (HTTP 404)")
    if code == 429:
        try:
            retry = float(response.headers.get("retry-after", ""))
        except ValueError:
            retry = None
        raise ProviderError("rate_limited", "The provider is rate limiting requests (HTTP 429)", retry)
    if code >= 500 or code in (408, 425):
        raise ProviderError("transient", f"The provider had a temporary error (HTTP {code})")
    raise ProviderError("permanent", f"The provider rejected the request (HTTP {code})")
