"""Auth throttle (port of src/lib/auth-throttle.ts). Redis tests need FOUNDRY_TEST_REDIS_URL."""

import hashlib
import os
import uuid
from typing import cast

import pytest
from fastapi import Request
from redis.asyncio import Redis

from app.auth import throttle as throttle_mod
from app.auth.throttle import Action, AuthThrottle, MemoryStore, RedisStore, trusted_address
from app.config import Settings
from app.core.errors import ApiError

REDIS_URL = os.environ.get("FOUNDRY_TEST_REDIS_URL")
needs_redis = pytest.mark.skipif(not REDIS_URL, reason="FOUNDRY_TEST_REDIS_URL not set")


def _req(xff: str | None = None) -> Request:
    headers = [(b"x-forwarded-for", xff.encode())] if xff is not None else []
    return Request({"type": "http", "method": "POST", "path": "/", "headers": headers, "query_string": b""})


def _trust(hops: str | None = None, flag: str | None = "true") -> Settings:
    return Settings(AUTH_TRUST_PROXY=flag, AUTH_TRUST_PROXY_HOPS=hops)


# ---- trusted client address (XFF) ---------------------------------------------------------------------------
@pytest.mark.parametrize("flag", [None, "", "True", "1", "yes", "TRUE"])
def test_proxy_is_trusted_only_for_the_literal_true(flag: str | None) -> None:
    assert trusted_address(_req("1.2.3.4"), _trust(flag=flag)) is None


@pytest.mark.parametrize(
    ("xff", "hops", "expected"),
    [
        ("9.9.9.9, 1.2.3.4", None, "1.2.3.4"),  # default hops=1 => rightmost
        ("9.9.9.9, 1.2.3.4", "2", "9.9.9.9"),
        ("1.2.3.4", "2", None),  # fewer entries than hops
        ("1.2.3.4", "0", None),
        ("1.2.3.4", "17", None),
        ("1.2.3.4", "abc", None),
        ("1.2.3.4", "1.5", None),
        ("1.2.3.4", "", None),  # Number("") === 0
        ("1.2.3.4", "1.0", "1.2.3.4"),  # Number("1.0") is the integer 1
        ("1.2.3.4:5678", None, "1.2.3.4"),  # ALB appends a client port
        ("[2001:DB8::1]:443", None, "2001:db8::1"),
        ("2001:0DB8:0:0:0:0:0:1", None, "2001:db8::1"),
        ("::ffff:1.2.3.4", None, "::ffff:102:304"),  # WHATWG form, not the dotted one
        ("0:0:0:0:0:0:0:0", None, "::"),
        ("1:0:0:0:0:0:0:1", None, "1::1"),
        ("1:0:2:3:4:5:6:7", None, "1:0:2:3:4:5:6:7"),  # a single zero group is not compressed
        ("1:0:0:2:0:0:0:3", None, "1:0:0:2::3"),  # the longest run wins
        ("fe80::1%eth0", None, None),  # zone ids rejected
        ("not-an-ip", None, None),
        ("999.1.1.1", None, None),
        ("  1.2.3.4  ", None, "1.2.3.4"),
    ],
)
def test_trusted_address(xff: str, hops: str | None, expected: str | None) -> None:
    assert trusted_address(_req(xff), _trust(hops)) == expected


def test_no_header_means_no_address() -> None:
    assert trusted_address(_req(None), _trust()) is None


# ---- in-memory store -----------------------------------------------------------------------------------------
async def test_memory_store_counts_expires_and_evicts(monkeypatch: pytest.MonkeyPatch) -> None:
    now = [1000.0]
    monkeypatch.setattr("time.monotonic", lambda: now[0])
    s = MemoryStore()
    assert (await s.hit("k"))[0] == 1 and (await s.hit("k"))[0] == 2
    count, ms = await s.hit("k")
    assert count == 3 and 59_000 <= ms <= 60_000
    now[0] += 61
    assert (await s.hit("k"))[0] == 1  # new window
    monkeypatch.setattr(throttle_mod, "CAPACITY", 2)
    await s.hit("a")
    await s.hit("b")  # evicts the least recently used ("k")
    assert (await s.hit("k"))[0] == 1


# ---- limiter behaviour (memory backend) -------------------------------------------------------------------------
async def _hit_n(t: AuthThrottle, s: Settings, action: Action, supp: str, n: int, xff: str | None = None) -> None:
    for _ in range(n):
        await t.check(_req(xff), s, action, supp)


@pytest.mark.parametrize(("action", "limit"), [("login", 10), ("accept", 10), ("identify", 30)])
async def test_limit_boundary_is_exact_and_429_shape(action: Action, limit: int) -> None:
    t, s = AuthThrottle(None), Settings()
    await _hit_n(t, s, action, "x", limit)  # `limit` attempts are allowed
    with pytest.raises(ApiError) as e:
        await t.check(_req(), s, action, "x")
    assert e.value.status == 429 and e.value.code == "RATE_LIMITED"
    assert e.value.message == "Too many authentication attempts. Please try again shortly."
    assert e.value.headers is not None and 1 <= int(e.value.headers["Retry-After"]) <= 60


async def test_other_identities_are_unaffected() -> None:
    t, s = AuthThrottle(None), Settings()
    await _hit_n(t, s, "login", "victim", 10)
    await t.check(_req(), s, "login", "someone-else")
    with pytest.raises(ApiError):
        await t.check(_req(), s, "login", "victim")


async def test_actions_have_independent_counters() -> None:
    t, s = AuthThrottle(None), Settings()
    await _hit_n(t, s, "login", "x", 10)
    await t.check(_req(), s, "accept", "x")


async def test_known_address_cannot_dodge_the_limit_by_rotating_identifiers() -> None:
    t, s = AuthThrottle(None), _trust()
    for i in range(10):
        await t.check(_req("8.8.8.8"), s, "login", f"id-{i}")
    with pytest.raises(ApiError):
        await t.check(_req("8.8.8.8"), s, "login", "id-brand-new")
    await t.check(_req("8.8.4.4"), s, "login", "id-brand-new")  # other address is fine


async def test_without_trusted_address_rotation_is_not_limited_but_one_identity_is() -> None:
    t, s = AuthThrottle(None), Settings()  # proxy not trusted => no address limiter
    for i in range(25):
        await t.check(_req("8.8.8.8"), s, "login", f"id-{i}")
    await _hit_n(t, s, "login", "same", 10)
    with pytest.raises(ApiError):
        await t.check(_req("8.8.8.8"), s, "login", "same")


# ---- failure modes --------------------------------------------------------------------------------------------
class _BrokenRedis:
    def pipeline(self, **_: object) -> object:
        raise ConnectionError("redis down")


async def test_redis_outage_falls_back_to_per_instance_limits_not_an_open_door() -> None:
    t, s = AuthThrottle(cast(Redis, _BrokenRedis())), Settings()
    await _hit_n(t, s, "login", "x", 10)
    with pytest.raises(ApiError) as e:
        await t.check(_req(), s, "login", "x")
    assert e.value.status == 429


async def test_unexpected_backend_error_fails_open(monkeypatch: pytest.MonkeyPatch) -> None:
    t, s = AuthThrottle(None), Settings()

    async def boom(self: MemoryStore, key: str) -> tuple[int, int]:
        raise RuntimeError("boom")

    monkeypatch.setattr(MemoryStore, "hit", boom)
    await t.check(_req(), s, "login", "x")  # no exception


# ---- real Redis: key layout compatible with rate-limiter-flexible -------------------------------------------------
@needs_redis
async def test_redis_store_uses_legacy_key_layout_and_ttl() -> None:
    assert REDIS_URL
    client: Redis = Redis.from_url(REDIS_URL, decode_responses=True)
    supp = f"compat-{uuid.uuid4()}"
    key = f"foundry:auth_rl:login:identity::{hashlib.sha256(supp.encode()).hexdigest()}"
    try:
        t, s = AuthThrottle(client), Settings()
        await _hit_n(t, s, "login", supp, 10)
        assert await client.get(key) == "10"  # plain integer string, like rate-limiter-flexible
        assert 0 < await client.ttl(key) <= 60
        with pytest.raises(ApiError) as e:
            await t.check(_req(), s, "login", supp)
        assert e.value.status == 429 and e.value.headers is not None
        assert 1 <= int(e.value.headers["Retry-After"]) <= 60
    finally:
        await client.delete(key)
        await client.aclose()


@needs_redis
async def test_redis_store_restarts_the_window_for_a_key_that_lost_its_ttl() -> None:
    assert REDIS_URL
    client: Redis = Redis.from_url(REDIS_URL, decode_responses=True)
    key = f"foundry:auth_rl:test:{uuid.uuid4()}"
    try:
        await client.set(key, "5")  # no TTL: would otherwise never expire and lock the identity out forever
        count, ms = await RedisStore(client).hit(key)
        assert count == 6 and 0 < ms <= 60_000 and await client.pttl(key) > 0
    finally:
        await client.delete(key)
        await client.aclose()
