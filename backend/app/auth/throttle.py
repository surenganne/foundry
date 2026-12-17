"""Auth rate limiting. Port of src/lib/auth-throttle.ts (rate-limiter-flexible, fixed 60 s windows).

Behaviour preserved:
  * limits: identify 30 / login 10 / accept 10 per 60 s window;
  * two limiters per action: by identity (sha256 of the supplemental value, prefixed with the trusted client address)
    and by trusted client address. A known client cannot evade its address limit by rotating identifiers; with no
    trusted address only the identity is limited (never "all users");
  * the client address comes ONLY from X-Forwarded-For, and only when AUTH_TRUST_PROXY=="true"; the entry used is the
    `hops`-th from the right (1..16), optionally with a port, IPv6 normalised the WHATWG way;
  * Redis keys use the same layout as rate-limiter-flexible (`foundry:auth_rl:<action>:<scope>:<key>`, plain integer
    with a TTL) so legacy and FastAPI instances share counters during a parallel run;
  * Redis down => per-instance in-memory insurance limits (never an open door, never a hang); any other backend error
    fails open (logged).
Rejection is HTTP 429, code RATE_LIMITED, with Retry-After.
"""

import hashlib
import ipaddress
import logging
import math
import re
import time
from collections import OrderedDict
from typing import Literal, Protocol

from fastapi import Request
from redis.asyncio import Redis

from app.config import Settings
from app.core.errors import ApiError
from app.core.response import ErrorCode

log = logging.getLogger("foundry.auth-throttle")

Action = Literal["identify", "login", "accept"]
Scope = Literal["identity", "address"]
LIMITS: dict[str, int] = {"identify": 30, "login": 10, "accept": 10}
WINDOW_SEC = 60
CAPACITY = 10_000  # in-memory counters are bounded; least recently used keys are evicted


class CounterStore(Protocol):
    async def hit(self, key: str) -> tuple[int, int]:
        """Count one attempt in the current window. Returns (count_including_this_one, ms_until_window_end)."""
        ...


class MemoryStore:
    def __init__(self) -> None:
        self._data: OrderedDict[str, tuple[int, float]] = OrderedDict()

    async def hit(self, key: str) -> tuple[int, int]:
        now = time.monotonic()
        count, expires = self._data.pop(key, (0, 0.0))
        if expires <= now:
            count, expires = 0, now + WINDOW_SEC
        count += 1
        self._data[key] = (count, expires)  # re-insert => most recently used
        if len(self._data) > CAPACITY:
            self._data.popitem(last=False)
        return count, max(0, int((expires - now) * 1000))


class RedisStore:
    def __init__(self, client: Redis) -> None:
        self._r = client

    async def hit(self, key: str) -> tuple[int, int]:
        pipe = self._r.pipeline(transaction=True)
        pipe.incr(key)
        pipe.pttl(key)
        count, pttl = await pipe.execute()
        if count == 1 or pttl < 0:  # first hit, or a key that lost its TTL: (re)start the window
            await self._r.pexpire(key, WINDOW_SEC * 1000)
            pttl = WINDOW_SEC * 1000
        return int(count), int(pttl)


def _whatwg_ipv6(addr: ipaddress.IPv6Address) -> str:
    """Canonical text like `new URL("http://[..]").hostname`: lowercase hex groups, longest zero run -> '::'."""
    groups = [(int(addr) >> (16 * (7 - i))) & 0xFFFF for i in range(8)]
    best_start, best_len, i = -1, 0, 0
    while i < 8:
        if groups[i] == 0:
            j = i
            while j < 8 and groups[j] == 0:
                j += 1
            if j - i > best_len:
                best_start, best_len = i, j - i
            i = j
        else:
            i += 1
    if best_len < 2:
        return ":".join(f"{g:x}" for g in groups)
    head = ":".join(f"{g:x}" for g in groups[:best_start])
    tail = ":".join(f"{g:x}" for g in groups[best_start + best_len :])
    return f"{head}::{tail}"


def trusted_address(request: Request, settings: Settings) -> str | None:
    if settings.AUTH_TRUST_PROXY != "true":
        return None
    raw = "1" if settings.AUTH_TRUST_PROXY_HOPS is None else settings.AUTH_TRUST_PROXY_HOPS.strip()
    try:
        n = float(raw) if raw else 0.0  # JS Number("") === 0
    except ValueError:
        return None
    if not n.is_integer() or not 1 <= n <= 16:
        return None
    hops = int(n)
    header = request.headers.get("x-forwarded-for")
    if header is None:
        return None
    parts = header.split(",")
    if len(parts) < hops:
        return None
    value = parts[-hops].strip()
    m = re.match(r"^\[([^\]]+)\]:\d+$", value) or re.match(r"^(\d+\.\d+\.\d+\.\d+):\d+$", value)
    address = m.group(1) if m else value
    if "%" in address:
        return None
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return None
    return str(ip) if isinstance(ip, ipaddress.IPv4Address) else _whatwg_ipv6(ip)


class AuthThrottle:
    def __init__(self, redis: Redis | None = None) -> None:
        self._redis = RedisStore(redis) if redis is not None else None
        self._memory: dict[str, MemoryStore] = {}  # one per action:scope, also the insurance when Redis fails

    def _mem(self, action: str, scope: str) -> MemoryStore:
        return self._memory.setdefault(f"{action}:{scope}", MemoryStore())

    async def _consume(self, action: Action, scope: Scope, key: str) -> None:
        prefix = f"foundry:auth_rl:{action}:{scope}"
        try:
            if self._redis is not None:
                try:
                    count, ms = await self._redis.hit(f"{prefix}:{key}")
                except Exception:
                    log.warning("Auth rate limiter: Redis command failed, using per-instance insurance limits")
                    count, ms = await self._mem(action, scope).hit(f"{prefix}:{key}")
            else:
                count, ms = await self._mem(action, scope).hit(f"{prefix}:{key}")
        except Exception:
            log.warning("Auth rate limiter: backend error, allowing request (fail-open)")
            return
        if count > LIMITS[action]:
            raise ApiError(
                ErrorCode.RATE_LIMITED,
                "Too many authentication attempts. Please try again shortly.",
                429,
                headers={"Retry-After": str(max(1, math.ceil(ms / 1000)))},
            )

    async def check(self, request: Request, settings: Settings, action: Action, supplemental: str = "") -> None:
        """Raises ApiError(429) when over the limit; returns None otherwise."""
        address = trusted_address(request, settings)
        identity = hashlib.sha256(supplemental.encode()).hexdigest()
        await self._consume(action, "identity", f"{address or ''}:{identity}")
        if address:
            await self._consume(action, "address", address)
