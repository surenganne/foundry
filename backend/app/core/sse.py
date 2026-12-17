"""SSE delivery with event-driven auth revocation and a bounded lease. Port of src/lib/sse-auth.ts.

Callers: app/api/events.py (browser + daemon stream) and the notification stream. Every outbound frame (and every gate
decision queued with `enqueue`) runs on ONE serial worker, so order is preserved. Before a frame is written the lease
must be fresh: a normal send only checks memory and the deadline, an `account_access_changed` event for this identity
invalidates it, and a failed re-validation (or a 30 s lease that was not renewed) closes the stream. Redis is best
effort: even a missed broadcast cannot extend delivery for a revoked identity beyond the lease.

Deliberate difference: legacy re-validates the credential it captured at login; the Python auth layer keeps none, so
`validate` re-resolves the caller from the same request (no API-key usage write) and compares identity and permissions.
"""

import asyncio
import contextlib
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

from app.core.events import on_account_access_changed

log = logging.getLogger("foundry.sse")

SSE_AUTH_LEASE_S = 30.0
RENEW_EARLY_S = 5.0
Step = Callable[[], Awaitable[None]]


class SseGate:
    def __init__(
        self,
        validate: Callable[[], Awaitable[bool]],
        cleanup: Callable[[], None],
        *,
        company_uuid: str,
        actor_uuid: str,
        owner_uuid: str | None,
        is_agent: bool,
        lease: float = SSE_AUTH_LEASE_S,
    ) -> None:
        self.out: asyncio.Queue[str | None] = asyncio.Queue()
        self.closed = False
        self._validate = validate
        self._cleanup = cleanup
        self._lease = lease
        self._ids = (company_uuid, actor_uuid, owner_uuid, is_agent)
        self._revision = 0
        self._validated = -1
        self._deadline = time.monotonic() + lease
        self._checking: asyncio.Task[None] | None = None
        self._timers: list[asyncio.TimerHandle] = []
        self._steps: asyncio.Queue[Step] = asyncio.Queue()
        self._worker = asyncio.get_running_loop().create_task(self._run())
        self._off = on_account_access_changed(self._changed)
        self._schedule()
        self.refresh_soon()

    # ----- lifecycle -----
    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        for timer in self._timers:
            timer.cancel()
        self._off()
        self._worker.cancel()
        if self._checking is not None and self._checking is not asyncio.current_task():
            self._checking.cancel()
        try:
            self._cleanup()
        finally:
            self.out.put_nowait(None)

    def _expired(self) -> bool:
        return time.monotonic() >= self._deadline

    def _schedule(self) -> None:
        for timer in self._timers:
            timer.cancel()
        loop = asyncio.get_running_loop()
        remaining = max(0.0, self._deadline - time.monotonic())
        self._timers = [loop.call_later(remaining, self.close)]
        renew_after = max(0.0, remaining - RENEW_EARLY_S)
        if renew_after < remaining:
            self._timers.append(loop.call_later(renew_after, self.refresh_soon))

    def refresh_soon(self) -> None:
        if not self.closed:
            asyncio.get_running_loop().create_task(self.refresh())

    async def refresh(self) -> None:
        if self.closed:
            return
        if self._checking is None:
            self._checking = asyncio.get_running_loop().create_task(self._check())
        with contextlib.suppress(asyncio.CancelledError):
            await asyncio.shield(self._checking)

    async def _check(self) -> None:
        try:
            for _ in range(3):
                if self.closed:
                    return
                version, started = self._revision, time.monotonic()
                try:
                    valid = await self._validate()
                except Exception:
                    log.exception("SSE auth re-validation failed")
                    valid = False
                if self.closed:
                    return
                if version != self._revision:
                    continue
                if not valid or started + self._lease <= time.monotonic():
                    self.close()
                    return
                self._deadline = started + self._lease  # measured from query START, not completion
                self._validated = version
                self._schedule()
                return
            self.close()
        finally:
            self._checking = None
            if not self.closed and self._validated != self._revision:
                self.refresh_soon()

    def _changed(self, event: dict[str, Any]) -> None:
        company, actor, owner, is_agent = self._ids
        if event.get("companyUuid") != company:
            return
        user = event.get("userUuid")
        mine = (user is not None and user in (actor, owner)) or event.get("agentUuid") == actor
        # A key revocation names the key, which this gate does not track: re-check any agent stream (cheap).
        if not mine and not (is_agent and event.get("keyUuid")):
            return
        self._revision += 1
        self.refresh_soon()

    # ----- serial delivery -----
    async def _run(self) -> None:
        while True:
            step = await self._steps.get()
            try:
                await step()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("SSE step failed")

    def enqueue(self, step: Step) -> None:
        if not self.closed:
            self._steps.put_nowait(step)

    async def deliver(
        self, data: str, after: Callable[[], None] | None = None, allowed: Callable[[], bool] | None = None
    ) -> None:
        """Write one frame from inside a queued step (the lease is checked first; `allowed` at the last moment)."""
        if self.closed:
            return
        if self._expired():
            self.close()
            return
        while not self.closed and (self._checking is not None or self._validated != self._revision):
            await self.refresh()
        if self.closed:
            return
        if self._expired():
            self.close()
            return
        if allowed is not None and not allowed():
            return
        self.out.put_nowait(data)
        if after is not None:
            after()

    def send(
        self, data: str, after: Callable[[], None] | None = None, allowed: Callable[[], bool] | None = None
    ) -> None:
        self.enqueue(lambda: self.deliver(data, after, allowed))
