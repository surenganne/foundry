"""Connector worker: drains IntegrationOutbox and polls links. Safe with several replicas.

Claiming uses `SELECT ... FOR UPDATE SKIP LOCKED` and leases the rows by pushing `nextAttemptAt` into the future before
the (slow) vendor call, so no transaction is held open across HTTP and a crashed replica's rows come back when the
lease expires. Failures back off exponentially up to MAX_ATTEMPTS, then the row is `dead`. Repeated auth failures put
the connection into `error` (sanitised lastError) and stop sending until it is reconnected.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import random
from datetime import timedelta

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.integrations.crypto import Crypto
from app.integrations.errors import ProviderError
from app.models.hooks import utcnow_ms
from app.models.schema import IntegrationConnection, IntegrationInbound, IntegrationOutbox
from app.services import integration_sync as sync
from app.services import integrations as svc

log = logging.getLogger("foundry.integrations")
MAX_ATTEMPTS = 8
AUTH_FAILURES_BEFORE_ERROR = 3
BATCH = 20
LEASE = timedelta(minutes=5)
BACKOFF_BASE_SECONDS = 30.0
BACKOFF_CAP_SECONDS = 3600.0
RETENTION = timedelta(days=7)


def backoff_seconds(attempts: int, retry_after: float | None = None) -> float:
    delay = min(BACKOFF_BASE_SECONDS * 2 ** max(attempts - 1, 0), BACKOFF_CAP_SECONDS)
    delay += random.uniform(0, delay * 0.1)  # noqa: S311 - jitter, not security
    return float(max(delay, min(retry_after or 0.0, BACKOFF_CAP_SECONDS)))


async def claim(session: AsyncSession, limit: int = BATCH) -> list[IntegrationOutbox]:
    now = utcnow_ms()
    rows = list(
        (
            await session.execute(
                select(IntegrationOutbox)
                .where(IntegrationOutbox.status == "pending", IntegrationOutbox.nextAttemptAt <= now)
                .order_by(IntegrationOutbox.id)
                .limit(limit)
                .with_for_update(skip_locked=True)
            )
        ).scalars()
    )
    for row in rows:
        row.nextAttemptAt = now + LEASE
    await session.commit()
    return rows


async def _fail(
    session: AsyncSession, row: IntegrationOutbox, conn: IntegrationConnection | None, exc: ProviderError
) -> str:
    row.lastError = svc.sanitize_error(exc.message)
    if not exc.retryable:
        row.status = "dead"
        await session.commit()
        return "dead"
    if exc.kind == "auth":
        row.attempts += 1
        if conn is not None and row.attempts >= AUTH_FAILURES_BEFORE_ERROR:
            await svc.set_connection_error(session, conn, exc.message)
        row.nextAttemptAt = utcnow_ms() + timedelta(seconds=backoff_seconds(row.attempts))
        await session.commit()
        return "auth_failed"
    row.attempts += 1
    if row.attempts >= MAX_ATTEMPTS:
        row.status = "dead"
    else:
        row.nextAttemptAt = utcnow_ms() + timedelta(seconds=backoff_seconds(row.attempts, exc.retry_after))
    await session.commit()
    return row.status if row.status == "dead" else "retry"


async def process_row(session: AsyncSession, settings: Settings, crypto: Crypto, row_id: int) -> str:
    row = (await session.execute(select(IntegrationOutbox).where(IntegrationOutbox.id == row_id))).scalar_one_or_none()
    if row is None or row.status != "pending":
        return "gone"
    conn = (
        await session.execute(select(IntegrationConnection).where(IntegrationConnection.uuid == row.connectionUuid))
    ).scalar_one_or_none()
    if conn is None:
        row.status = "dead"
        row.lastError = "Connection no longer exists"
        await session.commit()
        return "dead"
    if conn.status != "active":
        row.nextAttemptAt = utcnow_ms() + timedelta(minutes=10)  # waits for a reconnect; does not burn attempts
        await session.commit()
        return "deferred"
    conn_uuid, provider_key = conn.uuid, conn.provider
    try:
        creds = await svc.fresh_credentials(session, settings, crypto, conn)
        try:
            result = await sync.push(session, settings, conn, creds, row)
        except ProviderError as exc:
            if exc.kind != "auth" or conn.authType != "oauth":
                raise
            creds = await svc.fresh_credentials(session, settings, crypto, conn, force=True)  # one forced refresh
            result = await sync.push(session, settings, conn, creds, row)
    except ProviderError as exc:
        await session.rollback()
        await session.refresh(row)
        await session.refresh(conn)
        log.warning(
            "Connector push failed", extra={"connection": conn_uuid, "provider": provider_key, "kind": exc.kind}
        )
        return await _fail(session, row, conn, exc)
    row.status = "done"
    row.lastError = None
    await session.commit()
    return result


async def run_once(sessions: async_sessionmaker[AsyncSession], settings: Settings, crypto: Crypto) -> int:
    """One outbox pass. Returns the number of rows handled."""
    async with sessions() as s:
        rows = await claim(s)
        ids = [r.id for r in rows]
    for row_id in ids:
        async with sessions() as s:
            try:
                await process_row(s, settings, crypto, row_id)
            except Exception:
                await s.rollback()
                log.error("Connector row crashed", exc_info=False)
    return len(ids)


async def poll_once(sessions: async_sessionmaker[AsyncSession], settings: Settings, crypto: Crypto) -> int:
    async with sessions() as s:
        links = await sync.claim_due_links(s, settings.INTEGRATIONS_POLL_INTERVAL_SECONDS)
    handled = 0
    for link_snapshot in links:
        async with sessions() as s:
            conn = (
                await s.execute(
                    select(IntegrationConnection).where(IntegrationConnection.uuid == link_snapshot.connectionUuid)
                )
            ).scalar_one_or_none()
            link = await s.merge(link_snapshot) if conn else None
            if conn is None or link is None:
                continue
            conn_uuid, provider_key = conn.uuid, conn.provider
            try:
                handled += await sync.poll_link(s, settings, crypto, conn, link)
            except ProviderError as exc:
                await s.rollback()
                log.warning(
                    "Connector poll failed", extra={"connection": conn_uuid, "provider": provider_key, "kind": exc.kind}
                )
                if exc.kind == "auth":
                    await s.refresh(conn)
                    await svc.set_connection_error(s, conn, exc.message)
            except Exception:
                await s.rollback()
                log.error("Connector poll crashed", extra={"connection": conn_uuid}, exc_info=False)
    return handled


async def prune(sessions: async_sessionmaker[AsyncSession]) -> None:
    cutoff = utcnow_ms() - RETENTION
    async with sessions() as s:
        await s.execute(
            delete(IntegrationOutbox).where(IntegrationOutbox.status == "done", IntegrationOutbox.createdAt < cutoff)
        )
        await s.execute(delete(IntegrationInbound).where(IntegrationInbound.receivedAt < cutoff))
        await s.commit()


async def reset_for_reconnect(session: AsyncSession, connection_uuid: str) -> None:
    """After a reconnect: clear the error and let held rows retry now."""
    await session.execute(
        update(IntegrationOutbox)
        .where(IntegrationOutbox.connectionUuid == connection_uuid, IntegrationOutbox.status == "pending")
        .values(attempts=0, nextAttemptAt=utcnow_ms())
    )
    await session.execute(
        update(IntegrationConnection)
        .where(IntegrationConnection.uuid == connection_uuid)
        .values(status="active", lastError=None)
    )
    await session.commit()


class IntegrationWorker:
    """Lifespan-managed loop. `start()` is a no-op (returns False) when connectors are not configured."""

    def __init__(self, sessions: async_sessionmaker[AsyncSession], settings: Settings) -> None:
        self._sessions = sessions
        self._settings = settings
        self._stop = asyncio.Event()
        self._task: asyncio.Task[None] | None = None

    def start(self) -> bool:
        crypto = Crypto.from_settings(self._settings)
        if crypto is None:
            return False
        self._task = asyncio.get_running_loop().create_task(self._loop(crypto))
        return True

    async def _loop(self, crypto: Crypto) -> None:
        passes = 0
        while not self._stop.is_set():
            try:
                await run_once(self._sessions, self._settings, crypto)
                await poll_once(self._sessions, self._settings, crypto)
                passes += 1
                if passes % 720 == 0:  # roughly hourly at the default 5 s interval
                    await prune(self._sessions)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.error("Connector worker pass failed", exc_info=False)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._stop.wait(), self._settings.INTEGRATIONS_WORKER_INTERVAL_SECONDS)

    async def stop(self, timeout: float = 10.0) -> None:
        """Graceful: let the current pass finish (rows are leased, so a hard stop is safe too), then cancel."""
        self._stop.set()
        if self._task is None:
            return
        try:
            await asyncio.wait_for(self._task, timeout)
        except (TimeoutError, asyncio.CancelledError):
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
        self._task = None
