"""Daemon turn lifecycle. Port of advanceTurn, endCliTurn, retireNotContinuableQueuedTurns, drainQueuedTurns,
expireCliLeaseAndDrain, drainExpiredCliLeases, sweepExpiredCliLeasesForConnection, reconcileOrphanTurns(+ForSessions)
from src/services/daemon-session.service.ts and dispatchControl from daemon-control.service.ts.
Callers: app/services/daemon_sessions.py (read-time convergence), app/api/daemon.py.
Tables: DaemonSession, DaemonSessionTurn, DaemonConnection (read/write); emits in-process events
`transcript:{session}`, `session_activity`, `control:{conn}`.

Deviations: (B-45) a pending research turn moving to running fails closed (retired as `research_stage_changed`)
because the idea-stage eligibility check is not ported yet (Phase 6d); every transition claims with a status guard
(legacy's no-guard branch could clobber a concurrent terminal transition); Redis fan-out of events is 6e.
"""

import logging
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import and_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.event_bus import control_event_name, event_bus
from app.models.hooks import utcnow_ms
from app.models.schema import Agent, DaemonConnection, DaemonSession, DaemonSessionTurn, Idea
from app.services.daemon_connection import STALE_THRESHOLD_MS, is_effectively_online
from app.services.daemon_sessions import (
    CLI_SESSION_TRIGGER,
    RESEARCH_INSTRUCTION_PREFIX,
    is_operation_trigger,
    normalize_wake_error,
    turn_view,
)
from app.services.research_eligibility import get_research_eligibility, lock_research_project

log = logging.getLogger(__name__)

SESSION_ACTIVITY_EVENT_NAME = "session_activity"
NEXT_TURN_STATUS: dict[str, tuple[str, ...]] = {
    "pending": ("running",),
    "running": ("ended", "interrupted"),
    "ended": (),
    "interrupted": (),
}
NOT_CONTINUABLE_INTERRUPT_REASON = "session_not_continuable"
_UNSET: Any = object()


def _ms(dt: datetime) -> int:
    return int(dt.replace(tzinfo=UTC).timestamp() * 1000)


def transcript_event_name(session_uuid: str) -> str:
    return f"transcript:{session_uuid}"


def publish_transcript_event(
    company: str, session_uuid: str, turn: dict[str, Any], trigger: str = "turn_status_changed"
) -> None:
    event_bus.emit(
        transcript_event_name(session_uuid),
        {
            "companyUuid": company,
            "sessionUuid": session_uuid,
            "trigger": trigger,
            "turn": turn,
            "messages": [],
        },
    )


async def _session_activity_base(session: AsyncSession, session_uuid: str) -> dict[str, Any] | None:
    owner = select(Agent.ownerUuid).where(Agent.uuid == DaemonSession.agentUuid).scalar_subquery()
    row = (
        await session.execute(
            select(
                DaemonSession.companyUuid,
                DaemonSession.directIdeaUuid,
                DaemonSession.agentUuid,
                DaemonSession.originConnectionUuid,
                owner,
            ).where(DaemonSession.uuid == session_uuid)
        )
    ).first()
    if row is None:
        return None
    return {
        "companyUuid": row[0],
        "sessionUuid": session_uuid,
        "directIdeaUuid": row[1],
        "agentUuid": row[2],
        "originConnectionUuid": row[3],
        "agentOwnerUuid": row[4],
    }


def dispatch_control(
    *,
    target_connection_uuid: str,
    command: str,
    turn_uuid: str | None = None,
    entity_type: str | None = None,
    entity_uuid: str | None = None,
    session_id: str | None = None,
    resume_reason: str | None = None,
    runtime_cwd: str | None = None,
    orchestrator: Any = None,
) -> None:
    """Fan a control command out to the daemon connection's control channel (in-process; Redis comes in 6e)."""
    event: dict[str, Any] = {"type": "control", "command": command, "targetConnectionUuid": target_connection_uuid}
    if command == "deliver_turn":
        event["turnUuid"] = turn_uuid
    else:
        event["entityType"] = entity_type
        event["entityUuid"] = entity_uuid
        if session_id is not None:
            event["sessionId"] = session_id
        if resume_reason:
            event["resumeReason"] = resume_reason
        if command == "resume":
            if turn_uuid:
                event["turnUuid"] = turn_uuid
            event["orchestrator"] = orchestrator
    if runtime_cwd:
        event["runtimeCwd"] = runtime_cwd
    event_bus.emit(control_event_name(target_connection_uuid), event)


def deliver_turn_ping(*, target_connection_uuid: str, turn_uuid: str, runtime_cwd: str | None = None) -> None:
    """Live `deliver_turn` ping; non-fatal (the persisted turn is recovered by the daemon's reconnect backfill)."""
    try:
        dispatch_control(
            target_connection_uuid=target_connection_uuid,
            command="deliver_turn",
            turn_uuid=turn_uuid,
            runtime_cwd=runtime_cwd,
        )
    except Exception:
        log.warning("deliver_turn live ping failed; turn %s stays pending for reconnect backfill", turn_uuid)


def _is_research(trigger: str, prompt: str | None) -> bool:
    return trigger == "research_requested" or (
        trigger == "human_instruction" and prompt is not None and prompt.startswith(RESEARCH_INSTRUCTION_PREFIX)
    )


def _backend_unbound_or(column: Any, value: str) -> Any:
    """`column IS NULL OR column = value` (a turn's backend-session binding is write-once)."""
    return column.is_(None) | (column == value)


async def _fresh_turn(session: AsyncSession, turn_uuid: str) -> DaemonSessionTurn | None:
    stmt = (
        select(DaemonSessionTurn).where(DaemonSessionTurn.uuid == turn_uuid).execution_options(populate_existing=True)
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def advance_turn(
    session: AsyncSession,
    turn_uuid: str,
    status: str,
    *,
    started_at: datetime | None = _UNSET,
    ended_at: datetime | None = _UNSET,
    execution_uuid: str | None = _UNSET,
    interrupted_reason: str | None = _UNSET,
    relay_error: str | None = _UNSET,
    wake_error: Any = None,
    usage: dict[str, Any] | None = None,
    expected_status: str | None = None,
    origin_fence: dict[str, str] | None = None,
    backend_session_id: str | None = None,
    operation_launch_abort: bool = False,
) -> dict[str, Any]:
    """Move one daemon-owned turn along pending -> running -> ended|interrupted. Returns {ok, turn} or {ok, reason}."""
    t = DaemonSessionTurn
    head_stmt = select(t.sessionUuid, t.status, t.trigger, t.promptText).where(t.uuid == turn_uuid)
    head = (await session.execute(head_stmt)).first()
    if head is None:
        return {"ok": False, "reason": "not_found"}
    session_uuid, current, trigger, prompt = head
    if trigger == CLI_SESSION_TRIGGER:
        return {"ok": False, "reason": "invalid_transition", "from": CLI_SESSION_TRIGGER, "to": status}
    reason_now = None if interrupted_reason is _UNSET else interrupted_reason
    abort_ok = (
        operation_launch_abort
        and current == "pending"
        and expected_status == "pending"
        and (_is_research(trigger, prompt) or is_operation_trigger(trigger))
        and status == "interrupted"
        and reason_now in ("crash", "invalid_path", "user")
    )
    if status not in NEXT_TURN_STATUS.get(current, ()) and not abort_ok:
        return {"ok": False, "reason": "invalid_transition", "from": current, "to": status}

    data: dict[str, Any] = {"status": status}
    if started_at is not _UNSET:
        data["startedAt"] = started_at
    if ended_at is not _UNSET:
        data["endedAt"] = ended_at
    if execution_uuid is not _UNSET:
        data["executionUuid"] = execution_uuid
    if status == "interrupted" and interrupted_reason is not _UNSET:
        data["interruptedReason"] = interrupted_reason
    terminal = status in ("ended", "interrupted")
    if terminal and relay_error is not _UNSET:
        data["relayError"] = relay_error
    if status == "interrupted" and reason_now in ("crash", "invalid_path"):
        normalized = normalize_wake_error(wake_error)
        if normalized:
            data["wakeError"] = normalized
    usage_to_write = usage if terminal and usage else None
    if usage_to_write:
        data["usage"] = usage_to_write

    research_idea: str | None = None
    if status == "running" and _is_research(trigger, prompt):
        # Research consumption and development acceptance share ONE project lock, held until the claim commits.
        anchor = (
            await session.execute(
                select(DaemonSession.companyUuid, DaemonSession.directIdeaUuid).where(
                    DaemonSession.uuid == session_uuid
                )
            )
        ).first()
        research_idea = anchor.directIdeaUuid if anchor else None
        retire = research_idea is None
        if anchor is not None and research_idea is not None:
            project = (
                await session.execute(
                    select(Idea.projectUuid).where(Idea.uuid == research_idea, Idea.companyUuid == anchor.companyUuid)
                )
            ).scalar_one_or_none()
            if project:
                await lock_research_project(session, anchor.companyUuid, project)
            eligible, _ = await get_research_eligibility(session, anchor.companyUuid, research_idea)
            retire = not eligible
        if retire:
            await session.execute(
                update(t)
                .where(t.uuid == turn_uuid, t.status == "pending")
                .values(status="interrupted", interruptedReason="research_stage_changed", endedAt=utcnow_ms())
            )
            await session.commit()
            latest = await _fresh_turn(session, turn_uuid)
            company = (await _session_activity_base(session, session_uuid) or {}).get("companyUuid")
            if latest is not None and company:
                publish_transcript_event(company, session_uuid, turn_view(latest))
            return {"ok": False, "reason": "invalid_transition", "from": "research_stage_changed", "to": status}

    expected = expected_status or current
    guard = [t.uuid == turn_uuid, t.status == expected]
    if origin_fence:
        fence = and_(*(getattr(DaemonSession, k) == v for k, v in origin_fence.items()))
        guard.append(t.sessionUuid.in_(select(DaemonSession.uuid).where(fence)))
    if backend_session_id:
        guard.append(_backend_unbound_or(t.backendSessionId, backend_session_id))
        data["backendSessionId"] = backend_session_id
    claimed = await session.execute(update(t).where(*guard).values(**data))
    if claimed.rowcount == 0:  # type: ignore[attr-defined]
        await session.rollback()
        latest_row = (await session.execute(select(t.status, t.backendSessionId).where(t.uuid == turn_uuid))).first()
        if latest_row is None:
            return {"ok": False, "reason": "not_found"}
        if backend_session_id and latest_row[0] == expected and latest_row[1] and latest_row[1] != backend_session_id:
            return {"ok": False, "reason": "backend_session_conflict"}
        return {"ok": False, "reason": "invalid_transition", "from": latest_row[0], "to": status}
    ds = DaemonSession
    if backend_session_id:
        await session.execute(
            update(ds)
            .where(ds.uuid == session_uuid, ds.backendSessionId.is_(None))
            .values(backendSessionId=backend_session_id, updatedAt=utcnow_ms())
        )
    if usage_to_write:
        bump = {
            "totalInputTokens": ds.totalInputTokens + int(usage_to_write.get("inputTokens") or 0),
            "totalOutputTokens": ds.totalOutputTokens + int(usage_to_write.get("outputTokens") or 0),
            "totalCacheReadTokens": ds.totalCacheReadTokens + int(usage_to_write.get("cacheReadTokens") or 0),
            "totalCacheCreationTokens": ds.totalCacheCreationTokens
            + int(usage_to_write.get("cacheCreationTokens") or 0),
        }
        await session.execute(update(ds).where(ds.uuid == session_uuid).values(**bump, updatedAt=utcnow_ms()))
    await session.commit()

    updated = await _fresh_turn(session, turn_uuid)
    base = await _session_activity_base(session, session_uuid)
    if updated is None or base is None:
        raise RuntimeError(f"advance_turn: session {session_uuid} missing for just-updated turn {turn_uuid}")
    view = turn_view(updated)
    publish_transcript_event(base["companyUuid"], session_uuid, view)
    event_bus.emit(
        SESSION_ACTIVITY_EVENT_NAME,
        {"type": "session_started" if status == "running" else "session_ended", "activityUuid": turn_uuid, **base},
    )
    return {"ok": True, "turn": view}


async def end_cli_turn(session: AsyncSession, session_uuid: str, now: datetime | None = None) -> list[dict[str, Any]]:
    """End every running CLI-owned turn of a session (lease expired or released)."""
    clock = now or utcnow_ms()
    t = DaemonSessionTurn
    running_stmt = select(t.uuid).where(
        t.sessionUuid == session_uuid, t.trigger == CLI_SESSION_TRIGGER, t.status == "running"
    )
    running = (await session.execute(running_stmt)).scalars().all()
    ended: list[dict[str, Any]] = []
    for uuid_ in running:
        claimed = await session.execute(
            update(t)
            .where(t.uuid == uuid_, t.trigger == CLI_SESSION_TRIGGER, t.status == "running")
            .values(status="ended", endedAt=clock)
        )
        if claimed.rowcount == 0:  # type: ignore[attr-defined]
            continue
        await session.commit()
        row = await _fresh_turn(session, uuid_)
        if row is not None:
            ended.append(turn_view(row))
    if not ended:
        return ended
    base = await _session_activity_base(session, session_uuid)
    if base is not None:
        for view in ended:
            publish_transcript_event(base["companyUuid"], session_uuid, view)
            event_bus.emit(SESSION_ACTIVITY_EVENT_NAME, {"type": "session_ended", "activityUuid": view["uuid"], **base})
    return ended


async def retire_not_continuable_queued_turns(
    session: AsyncSession, company: str, session_uuid: str, now: datetime | None = None
) -> list[str]:
    clock = now or utcnow_ms()
    t = DaemonSessionTurn
    pending_stmt = (
        select(t.uuid)
        .where(t.sessionUuid == session_uuid, t.status == "pending", t.trigger == "human_instruction")
        .order_by(t.seq)
    )
    retired: list[str] = []
    for uuid_ in (await session.execute(pending_stmt)).scalars().all():
        claimed = await session.execute(
            update(t)
            .where(t.uuid == uuid_, t.status == "pending")
            .values(status="interrupted", interruptedReason=NOT_CONTINUABLE_INTERRUPT_REASON, endedAt=clock)
        )
        if claimed.rowcount == 0:  # type: ignore[attr-defined]
            continue
        await session.commit()
        retired.append(uuid_)
        fresh = await _fresh_turn(session, uuid_)
        if fresh is not None:
            publish_transcript_event(company, session_uuid, turn_view(fresh))
    return retired


def _cli_leased(holder: str | None, expires: datetime | None, now: datetime) -> bool:
    return holder is not None and expires is not None and expires > now


async def drain_queued_turns(
    session: AsyncSession, company: str, session_uuid: str, now: datetime | None = None
) -> list[str]:
    """Deliver queued daemon-owned turns once the CLI no longer holds the session and the origin is online."""
    clock = now or utcnow_ms()
    ds = DaemonSession
    row = (
        await session.execute(
            select(
                ds.originConnectionUuid, ds.runtimeCwd, ds.cliLeaseHolder, ds.cliLeaseExpiresAt, ds.continuable
            ).where(ds.uuid == session_uuid, ds.companyUuid == company)
        )
    ).first()
    if row is None or _cli_leased(row[2], row[3], clock):
        return []
    origin, runtime_cwd, continuable = row[0], row[1], row[4]
    if continuable is False:
        await retire_not_continuable_queued_turns(session, company, session_uuid, clock)
        return []
    if not origin:
        return []
    t = DaemonSessionTurn
    pending = (
        await session.execute(
            select(t.uuid, t.wakeTargetConnectionUuid, t.wakeRuntimeCwd)
            .where(
                t.sessionUuid == session_uuid,
                t.status == "pending",
                t.drainedAt.is_(None),
                t.trigger != CLI_SESSION_TRIGGER,
            )
            .order_by(t.seq)
        )
    ).all()
    if not pending:
        return []
    conn = (
        await session.execute(
            select(DaemonConnection.status, DaemonConnection.lastSeenAt).where(
                DaemonConnection.uuid == origin, DaemonConnection.companyUuid == company
            )
        )
    ).first()
    if conn is None or not is_effectively_online(conn[0], conn[1], _ms(clock)):
        return []
    delivered: list[str] = []
    for turn_uuid, wake_target, wake_cwd in pending:
        claimed = await session.execute(
            update(t).where(t.uuid == turn_uuid, t.status == "pending", t.drainedAt.is_(None)).values(drainedAt=clock)
        )
        if claimed.rowcount == 0:  # type: ignore[attr-defined]
            continue
        await session.commit()
        try:
            dispatch_control(
                target_connection_uuid=wake_target or origin,
                command="deliver_turn",
                turn_uuid=turn_uuid,
                runtime_cwd=wake_cwd if wake_target else runtime_cwd,
            )
            delivered.append(turn_uuid)
        except Exception:
            log.warning("CLI drain deliver_turn ping failed; reconnect backfill will recover it", exc_info=True)
    return delivered


async def expire_cli_lease_and_drain(
    session: AsyncSession, company: str, session_uuid: str, holder: str, now: datetime | None = None
) -> bool:
    clock = now or utcnow_ms()
    ds = DaemonSession
    claimed = await session.execute(
        update(ds)
        .where(
            ds.uuid == session_uuid,
            ds.companyUuid == company,
            ds.cliLeaseHolder == holder,
            ds.cliLeaseExpiresAt <= clock,
        )
        .values(cliLeaseHolder=None, cliLeaseExpiresAt=None, updatedAt=utcnow_ms())
    )
    if claimed.rowcount == 0:  # type: ignore[attr-defined]
        return False
    await session.commit()
    await end_cli_turn(session, session_uuid, clock)
    await drain_queued_turns(session, company, session_uuid, clock)
    return True


async def drain_expired_cli_leases(
    session: AsyncSession, company: str, rows: list[Any], now: datetime | None = None
) -> int:
    """Lazily release CLI leases that lapsed without a heartbeat. Never raises into the caller."""
    clock = now or utcnow_ms()
    released = 0
    try:
        for s in rows:
            holder = s.cliLeaseHolder
            if holder is None or _cli_leased(holder, s.cliLeaseExpiresAt, clock):
                continue
            if await expire_cli_lease_and_drain(session, company, s.uuid, holder, clock):
                released += 1
    except Exception:
        log.exception("Lazy CLI lease expiry failed (caller continues)")
    return released


async def sweep_expired_cli_leases_for_connection(
    session: AsyncSession, company: str, connection_uuid: str, now: datetime | None = None
) -> int:
    clock = now or utcnow_ms()
    ds = DaemonSession
    try:
        stmt = (
            select(ds)
            .where(
                ds.companyUuid == company,
                ds.originConnectionUuid == connection_uuid,
                ds.cliLeaseHolder.is_not(None),
                ds.cliLeaseExpiresAt <= clock,
            )
            .limit(50)
        )
        expired = list((await session.execute(stmt)).scalars().all())
        return await drain_expired_cli_leases(session, company, expired, clock)
    except Exception:
        log.exception("CLI lease heartbeat sweep failed")
        return 0


async def reconcile_orphan_turns(
    session: AsyncSession, company: str, connection_uuid: str, *, force: bool = False
) -> int:
    """Interrupt `running` daemon-owned turns of a connection that vanished (stale heartbeat) with reason `offline`."""
    t = DaemonSessionTurn
    try:
        mine = select(DaemonSession.uuid).where(
            DaemonSession.companyUuid == company, DaemonSession.originConnectionUuid == connection_uuid
        )
        running_stmt = select(t.uuid).where(
            t.status == "running", t.trigger != CLI_SESSION_TRIGGER, t.sessionUuid.in_(mine)
        )
        running = (await session.execute(running_stmt)).scalars().all()
        if not running:
            return 0
        if not force:
            seen = (
                await session.execute(
                    select(DaemonConnection.lastSeenAt).where(
                        DaemonConnection.companyUuid == company, DaemonConnection.uuid == connection_uuid
                    )
                )
            ).scalar_one_or_none()
            if seen is not None and _ms(utcnow_ms()) - _ms(seen) <= STALE_THRESHOLD_MS:
                return 0
        now = utcnow_ms()
        finalized = 0
        for turn_uuid in running:
            result = await advance_turn(session, turn_uuid, "interrupted", interrupted_reason="offline", ended_at=now)
            if result["ok"]:
                finalized += 1
        return finalized
    except Exception:
        log.exception("Failed to reconcile orphaned running turns")
        return 0


async def reconcile_orphan_turns_for_sessions(session: AsyncSession, company: str, rows: list[Any]) -> int:
    """Read-time fallback: converge orphaned running turns of the given sessions (never raises)."""
    if not rows:
        return 0
    t = DaemonSessionTurn
    try:
        running_stmt = select(t.sessionUuid).where(
            t.status == "running", t.trigger != CLI_SESSION_TRIGGER, t.sessionUuid.in_([r.uuid for r in rows])
        )
        with_running = set((await session.execute(running_stmt)).scalars().all())
        origins = {r.originConnectionUuid for r in rows if r.uuid in with_running and r.originConnectionUuid}
        return sum([await reconcile_orphan_turns(session, company, c) for c in origins])
    except Exception:
        log.exception("Read-time orphan-turn fallback failed (read continues unconverged)")
        return 0
