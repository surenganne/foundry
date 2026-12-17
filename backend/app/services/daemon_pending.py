"""Reconnect backfill of unstarted turns. Port of getPendingTurnsForConnection + canAgentReceiveSessionTurn from
src/services/daemon-session.service.ts. Caller: app/api/daemon.py (GET /daemon/pending-turns).
Tables: DaemonSession, DaemonSessionTurn, DaemonExecution, Notification (read); retires research turns (write).

A pending research turn is rechecked for eligibility at delivery (B-45) and retired as `research_stage_changed`
when the idea has moved past research.
"""

from datetime import datetime
from types import SimpleNamespace
from typing import Any

from sqlalchemy import and_, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.response import to_iso
from app.models.hooks import utcnow_ms
from app.models.schema import DaemonExecution, DaemonSession, DaemonSessionTurn, Notification
from app.services import daemon_turns
from app.services.daemon_sessions import CLI_SESSION_TRIGGER, is_operation_trigger, turn_view
from app.services.daemon_transcript import parse_wake_context
from app.services.daemon_turns import sweep_expired_cli_leases_for_connection
from app.services.project_access import can_actor_access_project, resolve_entity_project_uuid
from app.services.research_eligibility import recheck_research_turn

# WIRE CONTRACT: the exact prompts stored on server-created resume turns (see RESUME_TURN_PROMPT_TEXT in legacy).
RESUME_TURN_PROMPT_TEXT = {
    "user": "Resumed after an interrupt.",
    "crash": "Resumed after the previous run exited abnormally.",
}
_RESUME_REASON_BY_TEXT = {text: reason for reason, text in RESUME_TURN_PROMPT_TEXT.items()}
_ENTITY_TYPES = ("task", "comment", "idea", "proposal", "document", "project")


async def _viewer(session: AsyncSession, company: str, agent: str, project_uuid: str) -> bool:
    return await can_actor_access_project(session, company, "agent", agent, project_uuid, "viewer")


async def _has_project_provenance(session: AsyncSession, company: str, agent: str, turn: Any, entity: str) -> bool:
    note = await session.execute(
        select(Notification.uuid)
        .where(
            Notification.companyUuid == company,
            Notification.recipientType == "agent",
            Notification.recipientUuid == agent,
            Notification.entityUuid == entity,
            Notification.projectUuid != "",
        )
        .limit(1)
    )
    if note.first() is not None:
        return True
    t, ds = DaemonSessionTurn, DaemonSession
    autonomous = await session.execute(
        select(t.uuid)
        .join(ds, ds.uuid == t.sessionUuid)
        .where(
            t.sessionUuid == turn.sessionUuid,
            t.trigger.not_in(["human_instruction", CLI_SESSION_TRIGGER]),
            ds.companyUuid == company,
            ds.agentUuid == agent,
        )
        .limit(1)
    )
    return autonomous.first() is not None


async def can_agent_receive_session_turn(session: AsyncSession, company: str, agent: str, turn: Any) -> bool:
    """A persisted pending turn is not a permanent grant: re-resolve the current project access at delivery."""
    if turn.wakeContext is not None:
        context = parse_wake_context(turn.wakeContext)
        if context is None or context["notification"]["recipientUuid"] != agent:
            return False
        note = context["notification"]
        if note.get("projectUuid"):
            current = await resolve_entity_project_uuid(session, company, note["entityType"], note["entityUuid"])
            if not current or not await _viewer(session, company, agent, current):
                return False
            if not await _viewer(session, company, agent, str(note["projectUuid"])):
                return False
        elif note["action"] != "human_instruction" or note["entityType"] != "daemon_session":
            return False
    if turn.directIdeaUuid:
        project = await resolve_entity_project_uuid(session, company, "idea", turn.directIdeaUuid)
        return project is not None and await _viewer(session, company, agent, project)

    entity = turn.sessionId.split("::")[0] if turn.sessionId else ""
    if not entity:
        return False
    found = [await resolve_entity_project_uuid(session, company, kind, entity) for kind in _ENTITY_TYPES]
    projects = list(dict.fromkeys(p for p in found if p))
    if projects:
        return all([await _viewer(session, company, agent, p) for p in projects])
    # Autonomous turns always originate in project content; a deleted entity must not degrade to ad hoc chat.
    if turn.trigger != "human_instruction":
        return False
    return not await _has_project_provenance(session, company, agent, turn, entity)


async def _retire_research_turn(session: AsyncSession, company: str, session_uuid: str, turn_uuid: str) -> None:
    t = DaemonSessionTurn
    claimed = await session.execute(
        update(t)
        .where(t.uuid == turn_uuid, t.status == "pending")
        .values(status="interrupted", interruptedReason="research_stage_changed", endedAt=utcnow_ms())
    )
    await session.commit()
    del claimed  # idempotent: `recheck_research_turn` may already have retired it; publish the latest state either way
    fresh = await daemon_turns._fresh_turn(session, turn_uuid)
    if fresh is not None:
        daemon_turns.publish_transcript_event(company, session_uuid, turn_view(fresh))


async def get_pending_turns_for_connection(
    session: AsyncSession,
    *,
    company: str,
    agent: str,
    connection_uuid: str,
    operation_protocol: bool = False,
    wake_recovery_protocol: bool = False,
) -> list[dict[str, Any]]:
    now: datetime = utcnow_ms()
    await sweep_expired_cli_leases_for_connection(session, company, connection_uuid, now)
    t, ds = DaemonSessionTurn, DaemonSession
    stmt = (
        select(t, ds.sessionId, ds.directIdeaUuid, ds.runtimeCwd)
        .join(ds, ds.uuid == t.sessionUuid)
        .where(
            t.status == "pending",
            t.trigger != CLI_SESSION_TRIGGER,
            ds.companyUuid == company,
            ds.agentUuid == agent,
            ds.continuable.is_(True),
            or_(ds.cliLeaseHolder.is_(None), ds.cliLeaseExpiresAt.is_(None), ds.cliLeaseExpiresAt <= now),
            or_(
                t.wakeTargetConnectionUuid == connection_uuid,
                and_(t.wakeTargetConnectionUuid.is_(None), ds.originConnectionUuid == connection_uuid),
            ),
        )
        .order_by(ds.createdAt, t.seq)
    )
    rows = [
        SimpleNamespace(
            **{c.key: getattr(r[0], c.key) for c in t.__table__.columns},
            sessionId=r[1],
            directIdeaUuid=r[2],
            runtimeCwd=r[3],
        )
        for r in (await session.execute(stmt)).all()
    ]
    resume_uuids = [r.executionUuid for r in rows if r.trigger == "resume" and r.executionUuid]
    entities: dict[str, dict[str, str]] = {}
    if resume_uuids:
        e = DaemonExecution
        found = await session.execute(
            select(e.uuid, e.entityType, e.entityUuid).where(e.companyUuid == company, e.uuid.in_(resume_uuids))
        )
        entities = {u: {"entityType": et, "entityUuid": eu} for u, et, eu in found.all()}

    deliverable: list[Any] = []
    verdicts: dict[str, bool] = {}
    for row in rows:
        key = row.uuid if row.wakeContext is not None else f"{row.sessionUuid}:{row.trigger}"
        if key not in verdicts:
            verdicts[key] = await can_agent_receive_session_turn(session, company, agent, row)
        if not verdicts[key]:
            continue
        if daemon_turns._is_research(row.trigger, row.promptText) and (
            not row.directIdeaUuid or not await recheck_research_turn(session, company, row.directIdeaUuid, row.uuid)
        ):
            await _retire_research_turn(session, company, row.sessionUuid, row.uuid)
            continue
        deliverable.append(row)

    views: list[dict[str, Any]] = []
    for r in deliverable:
        view: dict[str, Any] = {"turnUuid": r.uuid}
        if wake_recovery_protocol:
            view["wakeContext"] = parse_wake_context(r.wakeContext)
        view.update(
            sessionUuid=r.sessionUuid,
            sessionId=r.sessionId,
            directIdeaUuid=r.directIdeaUuid,
            runtimeCwd=r.wakeRuntimeCwd if r.wakeTargetConnectionUuid else r.runtimeCwd,
            seq=r.seq,
            trigger="human_instruction" if not operation_protocol and is_operation_trigger(r.trigger) else r.trigger,
        )
        if operation_protocol:
            view["operationPayload"] = r.operationPayload
        view["promptText"] = r.promptText
        view["createdAt"] = to_iso(r.createdAt) if r.createdAt else None
        entity = entities.get(r.executionUuid) if r.trigger == "resume" and r.executionUuid else None
        if entity:
            view["resume"] = {**entity, "resumedFrom": _RESUME_REASON_BY_TEXT.get(r.promptText or "", "user")}
        views.append(view)
    return views


async def _deliverable_turn(
    session: AsyncSession, company: str, agent: str, turn_uuid: str, connection_uuid: str | None, *, pending_only: bool
) -> Any | None:
    """The turn row (+ session fields) when it is a daemon-owned turn of this agent's continuable, non-leased
    session that targets `connection_uuid`, and current access still allows delivery; else None."""
    t, ds = DaemonSessionTurn, DaemonSession
    now = utcnow_ms()
    conds = [
        t.uuid == turn_uuid,
        t.trigger != CLI_SESSION_TRIGGER,
        ds.companyUuid == company,
        ds.agentUuid == agent,
        ds.continuable.is_(True),
        or_(ds.cliLeaseHolder.is_(None), ds.cliLeaseExpiresAt.is_(None), ds.cliLeaseExpiresAt <= now),
    ]
    if pending_only:
        conds.append(t.status == "pending")
    if connection_uuid:
        conds.append(
            or_(
                t.wakeTargetConnectionUuid == connection_uuid,
                and_(t.wakeTargetConnectionUuid.is_(None), ds.originConnectionUuid == connection_uuid),
            )
        )
    stmt = select(t, ds.sessionId, ds.directIdeaUuid, ds.runtimeCwd).join(ds, ds.uuid == t.sessionUuid).where(*conds)
    found = (await session.execute(stmt)).first()
    if found is None:
        return None
    row = SimpleNamespace(
        **{c.key: getattr(found[0], c.key) for c in t.__table__.columns},
        sessionId=found[1],
        directIdeaUuid=found[2],
        runtimeCwd=found[3],
    )
    return row if await can_agent_receive_session_turn(session, company, agent, row) else None


async def can_agent_receive_turn(
    session: AsyncSession, company: str, agent: str, turn_uuid: str, connection_uuid: str | None = None
) -> bool:
    """SSE `deliver_turn` gate: the turn must still be deliverable to this agent right now."""
    return await _deliverable_turn(session, company, agent, turn_uuid, connection_uuid, pending_only=False) is not None


async def get_wake_recovery_delivery(
    session: AsyncSession, company: str, agent: str, connection_uuid: str, turn_uuid: str
) -> dict[str, Any] | None:
    """Fresh delivery payload for a pending wake turn (wake-recovery protocol), or None when it may not be delivered."""
    row = await _deliverable_turn(session, company, agent, turn_uuid, connection_uuid, pending_only=True)
    if row is None:
        return None
    context = parse_wake_context(row.wakeContext)
    out: dict[str, Any] = {"turnUuid": row.uuid, "wakeContext": context}
    if context:
        out["notificationUuid"] = context["notificationUuid"]
    out["runtimeCwd"] = row.wakeRuntimeCwd if row.wakeTargetConnectionUuid else row.runtimeCwd
    out["targetConnectionUuid"] = connection_uuid
    return out
