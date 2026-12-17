"""Daemon turn-advance for a wake (legacy protocol). Port of advanceTurnForWake (non-exact path) from
src/services/daemon-session.service.ts, validateOperationPayload from daemon-operation.ts and
connectionBelongsToAgent from daemon-execution.service.ts.
Caller: app/api/daemon.py (POST /daemon/turn-advance). Tables: DaemonSession, DaemonSessionTurn (read/write),
DaemonExecution, DaemonConnection, Idea (read). Emits turn_status_changed events for coalesced (`merged`) turns.

`advance_exact_wake` is the exact wake-recovery protocol (admissionUuid + turnUuids). Deviation: legacy runs it in a
SERIALIZABLE transaction; here the session row is locked FOR UPDATE and every claim is a conditional UPDATE whose
row count is checked, which gives the same admit-once guarantee. A research turn takes the research-project lock
and is admitted only while the idea is still eligible (B-45).
"""

from datetime import datetime
from types import SimpleNamespace
from typing import Any

from sqlalchemy import and_, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.event_bus import event_bus
from app.models.hooks import utcnow_ms
from app.models.schema import DaemonConnection, DaemonExecution, DaemonSession, DaemonSessionTurn, Idea
from app.services import daemon_turns
from app.services.daemon_pending import can_agent_receive_session_turn
from app.services.daemon_sessions import (
    CLI_SESSION_TRIGGER,
    is_operation_trigger,
    non_operation_turn,
    non_research_turn,
    normalize_wake_error,
    turn_view,
)
from app.services.daemon_transcript import parse_session_anchor, resolve_legacy_idea_turn
from app.services.research_eligibility import get_research_eligibility, lock_research_project

MERGED_TURN_STATUS = "merged"
DESCRIPTION_MAX = 3000
_ABORT_REASONS = ("crash", "invalid_path", "user")
_UNSET = daemon_turns._UNSET


def _utf16_len(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def _bounded_id(value: Any) -> bool:
    return isinstance(value, str) and 1 <= _utf16_len(value) <= 100


def validate_operation_payload(trigger: str, raw: Any, direct_idea_uuid: str | None, project_uuid: str | None) -> bool:
    """True when the stored operation payload matches the strict schema and its authorized session and idea."""
    if not isinstance(raw, dict) or raw.get("version") != 1 or not _bounded_id(raw.get("ideaUuid")):
        return False
    kind = raw.get("kind")
    if kind == "idea_creation":
        text = raw.get("descriptionText")
        ok = (
            set(raw) == {"version", "kind", "ideaUuid", "projectUuid", "mode", "researchFirst", "descriptionText"}
            and _bounded_id(raw.get("projectUuid"))
            and raw.get("mode") in ("elaborate", "decompose")
            and isinstance(raw.get("researchFirst"), bool)
            and isinstance(text, str)
            and 1 <= _utf16_len(text) <= DESCRIPTION_MAX
            and text.strip() != ""
        )
    elif kind == "research":
        ok = set(raw) == {"version", "kind", "ideaUuid"}
    else:
        return False
    if not ok:
        return False
    by_trigger = {"idea_creation_requested": "idea_creation", "research_requested": "research"}
    if by_trigger.get(trigger) != kind or raw["ideaUuid"] != direct_idea_uuid or not project_uuid:
        return False
    return bool(kind != "idea_creation" or raw["projectUuid"] == project_uuid)


async def connection_belongs_to_agent(session: AsyncSession, company: str, agent: str, connection_uuid: str) -> bool:
    found = await session.execute(
        select(DaemonConnection.uuid).where(
            DaemonConnection.uuid == connection_uuid,
            DaemonConnection.companyUuid == company,
            DaemonConnection.agentUuid == agent,
        )
    )
    return found.first() is not None


def _execution_session_id(session_id: str) -> str:
    return session_id if parse_session_anchor(session_id)["kind"] in ("task", "review") else ""


async def advance_turn_for_wake(
    session: AsyncSession,
    *,
    company: str,
    agent: str,
    connection_uuid: str,
    session_id: str,
    status: str,
    turn_uuid: str | None = None,
    operation_protocol: bool = False,
    research_mode: str = "legacy",
    backend_session_id: str | None = None,
    entity_type: str | None = None,
    entity_uuid: str | None = None,
    started_at: datetime | None = _UNSET,
    ended_at: datetime | None = _UNSET,
    interrupted_reason: str | None = _UNSET,
    relay_error: str | None = _UNSET,
    wake_error: Any = _UNSET,
    usage: dict[str, Any] | None = _UNSET,
    coalesced_count: int = 1,
) -> dict[str, Any]:
    if not turn_uuid:
        handled, resolved = await resolve_legacy_idea_turn(
            session,
            company=company,
            agent=agent,
            session_id=session_id,
            connection_uuid=connection_uuid,
            status=status,
            entity_type=entity_type,
            entity_uuid=entity_uuid,
        )
        if handled:
            if not resolved:
                return {"ok": False, "reason": "not_found"}
            return await advance_turn_for_wake(
                session,
                company=company,
                agent=agent,
                connection_uuid=connection_uuid,
                session_id=session_id,
                status=status,
                turn_uuid=resolved,
                operation_protocol=operation_protocol,
                research_mode=research_mode,
                backend_session_id=backend_session_id,
                entity_type=entity_type,
                entity_uuid=entity_uuid,
                started_at=started_at,
                ended_at=ended_at,
                interrupted_reason=interrupted_reason,
                relay_error=relay_error,
                wake_error=wake_error,
                usage=usage,
                coalesced_count=coalesced_count,
            )
    ds, t = DaemonSession, DaemonSessionTurn
    conds: list[Any] = [ds.agentUuid == agent, ds.companyUuid == company]
    if turn_uuid:
        conds += [
            ds.uuid.in_(select(t.sessionUuid).where(t.uuid == turn_uuid)),
            or_(ds.sessionId == session_id, ds.directIdeaUuid == session_id),
        ]
    else:
        conds.append(ds.sessionId == session_id)
    cols = (ds.uuid, ds.originConnectionUuid, ds.sessionId, ds.cliLeaseHolder, ds.cliLeaseExpiresAt, ds.directIdeaUuid)
    head = (await session.execute(select(*cols).where(*conds).limit(1))).first()
    if head is None:
        return {"ok": False, "reason": "not_found"}
    sess_uuid, origin, stored_session_id, lease_holder, lease_expires, direct_idea = head
    if status == "running" and lease_holder is not None and lease_expires is not None and lease_expires > utcnow_ms():
        return {"ok": False, "reason": "invalid_transition", "from": "cli_leased", "to": status}

    isolate_ops = operation_protocol
    isolate_research = isolate_ops or research_mode != "legacy"
    fence = {"companyUuid": company, "agentUuid": agent, "originConnectionUuid": connection_uuid}
    fence_sessions = select(ds.uuid).where(*(getattr(ds, k) == v for k, v in fence.items()))
    origin_compatible = or_(non_operation_turn(), t.sessionUuid.in_(fence_sessions))
    if isolate_ops or origin != connection_uuid:
        operation_filter: Any = non_operation_turn()
    elif isolate_research:
        operation_filter = and_(non_research_turn(), origin_compatible)
    else:
        operation_filter = origin_compatible
    delivery = or_(t.wakeTargetConnectionUuid.is_(None), t.wakeTargetConnectionUuid == connection_uuid)
    owned = t.trigger != CLI_SESSION_TRIGGER
    fifo = and_(operation_filter, delivery, owned)
    from_status = "pending" if status == "running" else "running" if status in ("ended", "interrupted") else None
    if turn_uuid:
        turn_stmt = select(t).where(t.uuid == turn_uuid, t.sessionUuid == sess_uuid, delivery, owned)
    else:
        by_status = [t.status == from_status] if from_status else []
        turn_stmt = select(t).where(t.sessionUuid == sess_uuid, fifo, *by_status)
    turn = (await session.execute(turn_stmt.order_by(t.seq).limit(1))).scalar_one_or_none()
    if turn is None:
        return {"ok": False, "reason": "not_found"}
    t_uuid, t_seq, t_status, t_trigger = turn.uuid, turn.seq, turn.status, turn.trigger
    t_prompt, t_backend, t_payload = turn.promptText, turn.backendSessionId, turn.operationPayload
    already = turn_view(turn)

    is_research = daemon_turns._is_research(t_trigger, t_prompt)
    is_operation = is_operation_trigger(t_trigger)
    isolated = (is_research and isolate_research) or (is_operation and isolate_ops)
    if is_research or is_operation:
        if isolated and not turn_uuid:
            return {"ok": False, "reason": "not_found"}
        if origin != connection_uuid:
            return {"ok": False, "reason": "not_found"}
        if isolated and coalesced_count != 1:
            return {"ok": False, "reason": "invalid_transition", "from": t_status, "to": status}
        if status == "running" and t_status != "pending":
            return {"ok": False, "reason": "invalid_transition", "from": t_status, "to": status}
    if is_operation and status == "running":
        project = None
        if direct_idea:
            idea_stmt = select(Idea.projectUuid).where(Idea.uuid == direct_idea, Idea.companyUuid == company)
            project = (await session.execute(idea_stmt)).scalar_one_or_none()
        if not validate_operation_payload(t_trigger, t_payload, direct_idea, project):
            return {"ok": False, "reason": "invalid_operation_payload"}
    interrupted_now = None if interrupted_reason is _UNSET else interrupted_reason
    abort = (
        (is_research or is_operation)
        and bool(turn_uuid)
        and t_status == "pending"
        and status == "interrupted"
        and interrupted_now in _ABORT_REASONS
        and not backend_session_id
        and not t_backend
        and coalesced_count == 1
        and (usage is _UNSET or usage is None)
    )
    if t_status == "pending" and status in ("ended", "interrupted") and not abort:
        return {"ok": False, "reason": "invalid_transition", "from": t_status, "to": status}
    terminal = status in ("ended", "interrupted")
    if turn_uuid and terminal and t_status == status:
        if (t_backend or None) != (backend_session_id or None):
            return {"ok": False, "reason": "backend_session_conflict"}
        return {"ok": True, "turn": already}
    if backend_session_id and not is_research and not is_operation:
        bound = await session.execute(
            update(t)
            .where(t.uuid == t_uuid, t.backendSessionId.is_(None) | (t.backendSessionId == backend_session_id))
            .values(backendSessionId=backend_session_id)
        )
        if bound.rowcount == 0:  # type: ignore[attr-defined]
            await session.rollback()
            return {"ok": False, "reason": "backend_session_conflict"}
        await session.execute(
            update(ds)
            .where(ds.uuid == sess_uuid, ds.backendSessionId.is_(None) | (ds.backendSessionId == session_id))
            .values(backendSessionId=backend_session_id, updatedAt=utcnow_ms())
        )
        await session.commit()

    execution_uuid: Any = _UNSET
    if entity_type and entity_uuid:
        x = DaemonExecution
        found_execution = select(x.uuid).where(
            x.companyUuid == company,
            x.connectionUuid == connection_uuid,
            x.entityType == entity_type,
            x.entityUuid == entity_uuid,
            x.sessionId == _execution_session_id(stored_session_id or session_id),
        )
        execution_uuid = (await session.execute(found_execution.limit(1))).scalar_one_or_none()
    now = utcnow_ms()
    started = (now if status == "running" else _UNSET) if started_at is _UNSET else started_at
    ended = (now if terminal else _UNSET) if ended_at is _UNSET else ended_at
    kwargs: dict[str, Any] = {"expected_status": t_status}
    for key, value in (
        ("started_at", started),
        ("ended_at", ended),
        ("execution_uuid", execution_uuid),
        ("interrupted_reason", interrupted_reason),
        ("relay_error", relay_error),
        ("wake_error", wake_error),
        ("usage", usage),
    ):
        if value is not _UNSET:
            kwargs[key] = value
    if is_research or is_operation:
        kwargs["origin_fence"] = fence
        kwargs["backend_session_id"] = backend_session_id
    if abort:
        kwargs["operation_launch_abort"] = True
    result = await daemon_turns.advance_turn(session, t_uuid, status, **kwargs)
    if not result["ok"]:
        if result["reason"] in ("not_found", "backend_session_conflict"):
            return {"ok": False, "reason": result["reason"]}
        if turn_uuid and terminal:
            again = select(t).where(t.uuid == turn_uuid, t.sessionUuid == sess_uuid)
            latest = (await session.execute(again.execution_options(populate_existing=True))).scalar_one_or_none()
            if latest is not None and latest.status == status:
                if (latest.backendSessionId or None) == (backend_session_id or None):
                    return {"ok": True, "turn": turn_view(latest)}
                return {"ok": False, "reason": "backend_session_conflict"}
        return {"ok": False, "reason": "invalid_transition", "from": result.get("from"), "to": result.get("to")}
    if status == "running" and coalesced_count > 1:
        await _merge_superseded(session, company, sess_uuid, t_seq, fifo, coalesced_count - 1)
    return {"ok": True, "turn": result["turn"]}


async def _merge_superseded(
    session: AsyncSession, company: str, session_uuid: str, after_seq: int, fifo: Any, limit: int
) -> None:
    t = DaemonSessionTurn
    pending = select(t).where(t.sessionUuid == session_uuid, t.status == "pending", t.seq > after_seq, fifo)
    rows = list(
        (await session.execute(pending.order_by(t.seq).limit(limit).execution_options(populate_existing=True)))
        .scalars()
        .all()
    )
    if not rows:
        return
    views = [{**turn_view(r), "status": MERGED_TURN_STATUS} for r in rows]
    merge = update(t).where(t.uuid.in_([r.uuid for r in rows]), t.status == "pending", fifo)
    await session.execute(merge.values(status=MERGED_TURN_STATUS))
    await session.commit()
    for view in views:
        daemon_turns.publish_transcript_event(company, session_uuid, view)


class _ExactConflict(Exception):
    pass


def _turn_like(row: DaemonSessionTurn, sess: Any) -> Any:
    """A turn row with the session fields `can_agent_receive_session_turn` reads."""
    data = {c.key: getattr(row, c.key) for c in DaemonSessionTurn.__table__.columns}
    return SimpleNamespace(**data, sessionId=sess.sessionId, directIdeaUuid=sess.directIdeaUuid)


async def advance_exact_wake(
    session: AsyncSession,
    *,
    company: str,
    agent: str,
    connection_uuid: str,
    session_id: str,
    status: str,
    turn_uuid: str | None,
    admission_uuid: str | None,
    turn_uuids: list[str] | None,
    backend_session_id: str | None = None,
    entity_type: str | None = None,
    entity_uuid: str | None = None,
    started_at: datetime | None = _UNSET,
    ended_at: datetime | None = _UNSET,
    interrupted_reason: str | None = _UNSET,
    relay_error: str | None = _UNSET,
    wake_error: Any = _UNSET,
    usage: dict[str, Any] | None = _UNSET,
) -> dict[str, Any]:
    """Admit (running) or settle (ended/interrupted) one exact wake: the primary turn plus the turns it coalesced."""

    def conflict(from_: str = "admission_conflict") -> dict[str, Any]:
        return {"ok": False, "reason": "invalid_transition", "from": from_, "to": status}

    if not turn_uuid or not admission_uuid or status not in ("running", "ended", "interrupted"):
        return conflict()
    requested = turn_uuids
    if status == "running" and not requested:
        return conflict()
    if requested and (len(set(requested)) != len(requested) or turn_uuid not in requested):
        return conflict()
    ds, t = DaemonSession, DaemonSessionTurn
    changed: list[dict[str, Any]] = []
    activity_uuid = ""
    sess_uuid = ""
    try:
        locked = select(ds).where(
            ds.companyUuid == company,
            ds.agentUuid == agent,
            ds.uuid.in_(select(t.sessionUuid).where(t.uuid == turn_uuid)),
            or_(ds.sessionId == session_id, ds.directIdeaUuid == session_id),
        )
        sess = (
            await session.execute(locked.with_for_update().limit(1).execution_options(populate_existing=True))
        ).scalar_one_or_none()
        owned_connection = None
        if sess is not None:
            c = DaemonConnection
            owned_connection = (
                await session.execute(
                    select(c.uuid).where(c.uuid == connection_uuid, c.companyUuid == company, c.agentUuid == agent)
                )
            ).first()
        if sess is None or owned_connection is None:
            await session.rollback()
            return {"ok": False, "reason": "not_found"}
        sess_uuid = sess.uuid
        expires = sess.cliLeaseExpiresAt
        if status == "running" and sess.cliLeaseHolder is not None and expires is not None and expires > utcnow_ms():
            await session.rollback()
            return conflict("cli_leased")
        primary = (
            await session.execute(
                select(t)
                .where(t.uuid == turn_uuid, t.sessionUuid == sess_uuid)
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if primary is None:
            await session.rollback()
            return {"ok": False, "reason": "not_found"}
        stored = primary.admissionTurnUuids
        stored_ok = isinstance(stored, list) and all(isinstance(v, str) for v in stored)
        members: list[str] = requested or (list(stored) if stored_ok and isinstance(stored, list) else [])
        if not members or primary.uuid not in members:
            await session.rollback()
            return conflict()
        rows = list(
            (
                await session.execute(
                    select(t)
                    .where(t.uuid.in_(members), t.sessionUuid == sess_uuid)
                    .execution_options(populate_existing=True)
                )
            ).scalars()
        )
        if len(rows) != len(members) or any(r.trigger == CLI_SESSION_TRIGGER for r in rows):
            await session.rollback()
            return {"ok": False, "reason": "not_found"}
        for row in rows:
            target = row.wakeTargetConnectionUuid or sess.originConnectionUuid
            if status == "running" and target != connection_uuid:
                await session.rollback()
                return {"ok": False, "reason": "not_found"}
            if not await can_agent_receive_session_turn(session, company, agent, _turn_like(row, sess)):
                await session.rollback()
                return {"ok": False, "reason": "not_found"}
        p_status, p_backend = primary.status, primary.backendSessionId
        primary_view = turn_view(primary)  # read before any rollback expires the row
        if primary.admissionUuid:
            if primary.admissionConnectionUuid != connection_uuid:
                await session.rollback()
                return {"ok": False, "reason": "not_found"}
            others_unmerged = any(r.uuid != primary.uuid and r.status != MERGED_TURN_STATUS for r in rows)
            if primary.admissionUuid != admission_uuid or stored != members or others_unmerged:
                await session.rollback()
                return conflict()
            if (p_backend or None) != (backend_session_id or None) and not (
                p_status == "running" and status != "running" and not p_backend
            ):
                await session.rollback()
                return {"ok": False, "reason": "backend_session_conflict"}
            if status == "running":
                await session.rollback()
                return {"ok": True, "turn": primary_view} if p_status == "running" else conflict(p_status)
            if p_status == status:
                await session.rollback()
                return {"ok": True, "turn": primary_view}
            if p_status != "running":
                await session.rollback()
                return conflict(p_status)
        else:
            if status != "running" or any(r.status != "pending" or r.admissionUuid for r in rows):
                await session.rollback()
                return conflict(p_status)
            isolated = any(
                daemon_turns._is_research(r.trigger, r.promptText) or is_operation_trigger(r.trigger) for r in rows
            )
            if isolated and len(rows) != 1:
                await session.rollback()
                return conflict()
            if is_operation_trigger(primary.trigger):
                project = None
                if sess.directIdeaUuid:
                    project = (
                        await session.execute(
                            select(Idea.projectUuid).where(
                                Idea.uuid == sess.directIdeaUuid, Idea.companyUuid == company
                            )
                        )
                    ).scalar_one_or_none()
                if not validate_operation_payload(
                    primary.trigger, primary.operationPayload, sess.directIdeaUuid, project
                ):
                    await session.rollback()
                    return {"ok": False, "reason": "invalid_operation_payload"}
            if daemon_turns._is_research(primary.trigger, primary.promptText):
                project = None
                if sess.directIdeaUuid:
                    project = (
                        await session.execute(
                            select(Idea.projectUuid).where(
                                Idea.uuid == sess.directIdeaUuid, Idea.companyUuid == company
                            )
                        )
                    ).scalar_one_or_none()
                if not project or not sess.directIdeaUuid:
                    await session.rollback()
                    return conflict()
                await lock_research_project(session, company, project)
                eligible, _ = await get_research_eligibility(session, company, sess.directIdeaUuid)
                if not eligible:
                    await session.rollback()
                    return conflict("research_stage_changed")
            if p_backend and p_backend != backend_session_id:
                await session.rollback()
                return {"ok": False, "reason": "backend_session_conflict"}
        terminal = status != "running"
        reason = None if interrupted_reason is _UNSET else interrupted_reason
        normalized = (
            normalize_wake_error(None if wake_error is _UNSET else wake_error)
            if status == "interrupted" and reason in ("crash", "invalid_path")
            else None
        )
        execution = None
        if not terminal and entity_type and entity_uuid:
            x = DaemonExecution
            execution = (
                await session.execute(
                    select(x.uuid)
                    .where(
                        x.companyUuid == company,
                        x.connectionUuid == connection_uuid,
                        x.entityType == entity_type,
                        x.entityUuid == entity_uuid,
                        x.sessionId == _execution_session_id(sess.sessionId),
                    )
                    .limit(1)
                )
            ).scalar_one_or_none()
        now = utcnow_ms()
        data: dict[str, Any]
        if terminal:
            data = {
                "status": status,
                "endedAt": now if ended_at is _UNSET or ended_at is None else ended_at,
                "interruptedReason": reason if status == "interrupted" else None,
            }
            if backend_session_id:
                data["backendSessionId"] = backend_session_id
            if relay_error is not _UNSET:
                data["relayError"] = relay_error
            if normalized:
                data["wakeError"] = normalized
            if usage is not _UNSET and usage:
                data["usage"] = usage
        else:
            data = {
                "status": "running",
                "startedAt": now if started_at is _UNSET or started_at is None else started_at,
                "admissionUuid": admission_uuid,
                "admissionTurnUuids": members,
                "admissionConnectionUuid": connection_uuid,
                "backendSessionId": backend_session_id,
            }
            if execution:
                data["executionUuid"] = execution
        fence = select(ds.uuid).where(ds.companyUuid == company, ds.agentUuid == agent)
        claimed = await session.execute(
            update(t)
            .where(t.uuid == primary.uuid, t.sessionUuid == sess_uuid, t.status == p_status, t.sessionUuid.in_(fence))
            .values(**data)
        )
        if claimed.rowcount != 1:  # type: ignore[attr-defined]
            raise _ExactConflict
        if not terminal:
            secondary = [u for u in members if u != primary.uuid]
            if secondary:
                settled = await session.execute(
                    update(t)
                    .where(
                        t.uuid.in_(secondary),
                        t.sessionUuid == sess_uuid,
                        t.status == "pending",
                        t.sessionUuid.in_(fence),
                    )
                    .values(status=MERGED_TURN_STATUS)
                )
                if settled.rowcount != len(secondary):  # type: ignore[attr-defined]
                    raise _ExactConflict
                changed += [{**turn_view(r), "status": MERGED_TURN_STATUS} for r in rows if r.uuid in secondary]
        elif usage is not _UNSET and usage:
            bump = {
                "totalInputTokens": ds.totalInputTokens + int(usage.get("inputTokens") or 0),
                "totalOutputTokens": ds.totalOutputTokens + int(usage.get("outputTokens") or 0),
                "totalCacheReadTokens": ds.totalCacheReadTokens + int(usage.get("cacheReadTokens") or 0),
                "totalCacheCreationTokens": ds.totalCacheCreationTokens + int(usage.get("cacheCreationTokens") or 0),
            }
            await session.execute(update(ds).where(ds.uuid == sess_uuid).values(**bump, updatedAt=utcnow_ms()))
        if backend_session_id:
            await session.execute(
                update(ds)
                .where(ds.uuid == sess_uuid, ds.backendSessionId.is_(None) | (ds.backendSessionId == session_id))
                .values(backendSessionId=backend_session_id, updatedAt=utcnow_ms())
            )
        activity_uuid = primary.uuid
        await session.commit()
    except (_ExactConflict, IntegrityError):
        await session.rollback()
        return conflict()
    fresh = await daemon_turns._fresh_turn(session, activity_uuid)
    if fresh is None:
        return {"ok": False, "reason": "not_found"}
    view = turn_view(fresh)
    for turn in [view, *changed]:
        daemon_turns.publish_transcript_event(company, sess_uuid, turn)
    base = await daemon_turns._session_activity_base(session, sess_uuid)
    if base is not None:
        kind = "session_started" if status == "running" else "session_ended"
        event_bus.emit(daemon_turns.SESSION_ACTIVITY_EVENT_NAME, {"type": kind, "activityUuid": activity_uuid, **base})
    return {"ok": True, "turn": view}
