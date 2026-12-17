"""Redis fan-out between event-bus instances and presence throttling (port of the Redis layer in src/lib/event-bus.ts).

Callers: pytest. Redis tests need FOUNDRY_TEST_REDIS_URL; payloads are synthetic.
"""

import asyncio
import os
from typing import Any

import pytest
from redis.asyncio import Redis

from app.core.event_bus import EventBus

REDIS_URL = os.environ.get("FOUNDRY_TEST_REDIS_URL")
needs_redis = pytest.mark.skipif(not REDIS_URL, reason="FOUNDRY_TEST_REDIS_URL not set")


async def _until(predicate: Any, timeout: float = 3.0) -> None:
    for _ in range(int(timeout / 0.02)):
        if predicate():
            return
        await asyncio.sleep(0.02)
    raise AssertionError("condition not met")


@needs_redis
async def test_events_reach_other_instances_tagged_remote_and_not_echoed() -> None:
    assert REDIS_URL
    redis = Redis.from_url(REDIS_URL, decode_responses=True)
    a, b = EventBus(), EventBus()
    got_a: list[Any] = []
    got_b: list[Any] = []
    a.on("change", got_a.append)
    b.on("change", got_b.append)
    for bus in (a, b):
        bus.attach_redis(redis)
    subscribers = [asyncio.create_task(bus.run_subscriber(redis)) for bus in (a, b)]
    try:
        await asyncio.sleep(0.3)  # let both subscribe
        a.emit_change({"entityUuid": "e1", "action": "updated"})
        await _until(lambda: len(got_b) == 1)
        assert got_b == [{"entityUuid": "e1", "action": "updated", "_remote": True}]
        await asyncio.sleep(0.2)
        assert got_a == [{"entityUuid": "e1", "action": "updated"}]  # local only, no echo
    finally:
        for task in subscribers:
            task.cancel()
        await asyncio.gather(*subscribers, return_exceptions=True)
        await redis.aclose()


def test_presence_is_throttled_per_agent_and_entity() -> None:
    bus = EventBus()
    seen: list[Any] = []
    bus.on("presence", seen.append)
    base = {"agentUuid": "a1", "entityType": "task", "entityUuid": "t1"}
    bus.emit_presence(base)
    bus.emit_presence(base)  # inside the 2 s window
    bus.emit_presence(base | {"entityUuid": "t2"})
    assert [e["entityUuid"] for e in seen] == ["t1", "t2"]


async def test_notification_listener_skips_remote_activity(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services import notification_listener as nl

    bus, seen = EventBus(), []

    async def fake_handle(session: Any, event: Any) -> None:
        seen.append(event["n"])

    class _S:
        async def __aenter__(self) -> None:
            return None

        async def __aexit__(self, *a: Any) -> None:
            return None

    monkeypatch.setattr(nl, "event_bus", bus)
    monkeypatch.setattr(nl, "handle_activity", fake_handle)
    off = nl.install(lambda: _S())  # type: ignore[arg-type]
    bus._dispatch("activity", {"n": 1, "_remote": True})
    bus._dispatch("activity", {"n": 2})
    await asyncio.sleep(0.05)
    off()
    assert seen == [2]
