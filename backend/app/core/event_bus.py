"""In-process event bus. Port of the EventEmitter core of src/lib/event-bus.ts.

Used by the services after a change COMMITS ("change", "activity", "project_access_changed"). Phase 6 adds the parts
that are not ported yet: Redis fan-out between instances, presence throttling, control events and the SSE streams
that subscribe here.

Deliberate difference: Node's `emit` lets a throwing listener break the emitting request; here a listener error is
logged and swallowed, because a broadcast is best effort and must never undo or fail an already committed change.
"""

import asyncio
import json
import logging
import time
import uuid
from collections.abc import Callable
from typing import Any

from redis.asyncio import Redis

log = logging.getLogger("foundry.event_bus")
Listener = Callable[[Any], None]


REDIS_CHANNEL = "foundry:events"  # one channel for everything (ElastiCache Serverless has no PSUBSCRIBE)
PRESENCE_THROTTLE_MS = 2000


class EventBus:
    def __init__(self) -> None:
        self._listeners: dict[str, list[Listener]] = {}
        self._instance_id = str(uuid.uuid4())  # skips our own Redis echoes
        self._redis: Redis | None = None
        self._presence_seen: dict[str, float] = {}
        self._tasks: set[asyncio.Task[Any]] = set()

    def attach_redis(self, redis: Redis | None) -> None:
        """Publish every emit to Redis as well (other instances relay it back through `run_subscriber`)."""
        self._redis = redis

    async def run_subscriber(self, redis: Redis) -> None:
        """Relay events published by other instances to local listeners, tagged `_remote: True`. Runs until
        cancelled; a Redis failure is logged and retried, never raised (Redis is optional)."""
        while True:
            try:
                pubsub = redis.pubsub()
                await pubsub.subscribe(REDIS_CHANNEL)
                try:
                    async for message in pubsub.listen():
                        if message.get("type") == "message":
                            self._relay(message["data"])
                finally:
                    await pubsub.aclose()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.error("Redis subscriber failed, retrying", exc_info=False)
            await asyncio.sleep(1)

    def _relay(self, raw: str) -> None:
        try:
            envelope = json.loads(raw)
            if envelope["_origin"] == self._instance_id:
                return
            data = envelope["data"]
            if isinstance(data, dict):
                data = data | {"_remote": True}
            self._dispatch(envelope["channel"], data)
        except (ValueError, KeyError, TypeError):
            return  # malformed message

    def _publish(self, event: str, payload: Any) -> None:
        redis = self._redis
        if redis is None:
            return
        try:
            body = json.dumps({"_origin": self._instance_id, "channel": event, "data": payload}, default=str)
            task = asyncio.get_running_loop().create_task(self._send(redis, body))
        except (RuntimeError, TypeError, ValueError):
            return  # no running loop or unserialisable payload: local delivery still works
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    @staticmethod
    async def _send(redis: Redis, body: str) -> None:
        try:
            await redis.publish(REDIS_CHANNEL, body)
        except Exception:
            log.error("Redis publish failed", exc_info=False)

    def emit_presence(self, event: dict[str, Any]) -> None:
        """Throttled per (agent, entity, sub-entity): at most one presence event per 2 s."""
        key = ":".join(
            str(event.get(k))
            for k in ("agentUuid", "entityType", "entityUuid", "subEntityType", "subEntityUuid")
            if event.get(k)
        )
        now = time.monotonic() * 1000
        last = self._presence_seen.get(key)
        if last is not None and now - last < PRESENCE_THROTTLE_MS:
            return
        self._presence_seen[key] = now
        if len(self._presence_seen) > 1024:  # evict stale keys, like legacy's 30 s sweep
            self._presence_seen = {k: t for k, t in self._presence_seen.items() if now - t < 30_000}
        self.emit("presence", event)

    def on(self, event: str, listener: Listener) -> Callable[[], None]:
        """Subscribe; returns the matching unsubscribe function."""
        self._listeners.setdefault(event, []).append(listener)

        def off() -> None:
            if listener in self._listeners.get(event, []):
                self._listeners[event].remove(listener)

        return off

    def emit(self, event: str, payload: Any) -> bool:
        self._publish(event, payload)
        return self._dispatch(event, payload)

    def _dispatch(self, event: str, payload: Any) -> bool:
        listeners = list(self._listeners.get(event, []))  # a listener may unsubscribe while we iterate
        for listener in listeners:
            try:
                listener(payload)
            except Exception:
                log.error("Event listener failed", extra={"event_name": event}, exc_info=False)
        return bool(listeners)

    def emit_change(self, event: dict[str, Any]) -> None:
        """{companyUuid, projectUuid, entityType, entityUuid, action: created|updated|deleted, actorUuid?}"""
        self.emit("change", event)

    def emit_project_access_changed(self, event: dict[str, Any]) -> None:
        """{companyUuid, projectUuid, userUuids}"""
        self.emit("project_access_changed", event)

    def clear(self) -> None:
        self._listeners.clear()
        self._presence_seen.clear()


event_bus = EventBus()


def control_event_name(connection_uuid: str) -> str:
    """Per-daemon-connection control channel (browse_directory, wake, ...)."""
    return f"control:{connection_uuid}"
