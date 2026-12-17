"""Daemon executions (what each daemon connection is running). Port of the snapshot/read half of
src/services/daemon-execution.service.ts, resolveControlSessionId (daemon-session.service.ts),
conversationNameFromInstruction (daemon-session-naming.ts) and filterExecutionViewsByAccess (project-access.service.ts).
Callers: app/api/daemon.py (/daemon/executions, /daemon/execution-state, /daemon/control).
Tables: DaemonExecution (read/upsert/end), DaemonConnection, DaemonSession, Task, Idea, Proposal, Document (read).
Emits `execution:{connection}` with the connection's refreshed execution list.
Also: reportExecutionInterrupt / resumeExecution / restoreInterruptedExecution (report-interrupt + resume routes).
"""

import logging
import re
import uuid as uuid_lib
from typing import Any

from sqlalchemy import and_, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.context import AgentAuthContext, UserAuthContext
from app.core.event_bus import event_bus
from app.core.response import to_iso
from app.models.hooks import utcnow_ms
from app.models.schema import (
    Agent,
    DaemonConnection,
    DaemonExecution,
    DaemonSession,
    DaemonSessionTurn,
    Document,
    Idea,
    Proposal,
    Task,
)
from app.services.daemon_connection import ACTIVE_EXECUTION_STATUSES, is_effectively_online
from app.services.daemon_sessions import CLI_SESSION_TRIGGER, first_instructions
from app.services.project_access import AccessScope, accessible_project_uuids, resolve_entity_project_uuid
from app.services.project_group_mutation import group_auth

log = logging.getLogger(__name__)

ENDED_EXECUTION_STATUS = "ended"
INTERRUPTED_EXECUTION_STATUS = "interrupted"
DISPLAYABLE_EXECUTION_STATUSES = (*ACTIVE_EXECUTION_STATUSES, INTERRUPTED_EXECUTION_STATUS)
EXECUTION_ENTITY_TYPES = ("task", "idea", "proposal", "document", "daemon_session")
CONVERSATION_NAME_MAX = 60
_ENTITY_MODELS: dict[str, Any] = {"task": Task, "idea": Idea, "proposal": Proposal, "document": Document}

Caller = UserAuthContext | AgentAuthContext


def execution_event_name(connection_uuid: str) -> str:
    return f"execution:{connection_uuid}"


def conversation_name_from_instruction(prompt: str | None) -> str:
    flat = re.sub(r"\s+", " ", prompt or "").strip()
    if not flat:
        return ""
    return f"{flat[:CONVERSATION_NAME_MAX].rstrip()}…" if len(flat) > CONVERSATION_NAME_MAX else flat


def _owner_scope(auth: Caller) -> Any:
    if auth.type == "agent":
        return DaemonExecution.agentUuid == auth.actor_uuid
    return DaemonExecution.agentUuid.in_(select(Agent.uuid).where(Agent.ownerUuid == auth.actor_uuid))


async def _enrich(session: AsyncSession, company: str, rows: list[DaemonExecution]) -> dict[str, dict[Any, Any]]:
    entity: dict[tuple[str, str], tuple[str, str | None]] = {}
    for kind, model in _ENTITY_MODELS.items():
        uuids = {r.entityUuid for r in rows if r.entityType == kind}
        if not uuids:
            continue
        found = await session.execute(
            select(model.uuid, model.title, model.projectUuid).where(
                model.companyUuid == company, model.uuid.in_(uuids)
            )
        )
        for uuid_, title, project in found.all():
            entity[(kind, uuid_)] = (title, project)
    session_ids = {r.entityUuid for r in rows if r.entityType == "daemon_session"}
    if session_ids:
        ds = DaemonSession
        found_sessions = (
            await session.execute(
                select(ds.sessionId, ds.uuid, ds.title).where(ds.companyUuid == company, ds.sessionId.in_(session_ids))
            )
        ).all()
        first = await first_instructions(session, [u for _s, u, _t in found_sessions])
        for session_id, uuid_, title in found_sessions:
            name = (title or "").strip() or conversation_name_from_instruction(first.get(uuid_)) or ""
            entity[("daemon_session", session_id)] = (name, None)
    root_ideas = {r.rootIdeaUuid for r in rows if r.rootIdeaUuid}
    ideas = {u: entity[("idea", u)][0] for u in root_ideas if ("idea", u) in entity}
    missing = [u for u in root_ideas if u not in ideas]
    if missing:
        titles = await session.execute(
            select(Idea.uuid, Idea.title).where(Idea.companyUuid == company, Idea.uuid.in_(missing))
        )
        ideas.update(dict(titles.tuples().all()))
    return {"entity": entity, "idea": ideas}


def _view(row: DaemonExecution, enrichment: dict[str, dict[Any, Any]]) -> dict[str, Any]:
    entity = enrichment["entity"].get((row.entityType, row.entityUuid))
    return {
        "uuid": row.uuid,
        "agentUuid": row.agentUuid,
        "connectionUuid": row.connectionUuid,
        "entityType": row.entityType,
        "entityUuid": row.entityUuid,
        "sessionId": row.sessionId or "",
        "rootIdeaUuid": row.rootIdeaUuid,
        "directIdeaUuid": row.directIdeaUuid,
        "status": row.status,
        "interruptedReason": row.interruptedReason,
        "startedAt": to_iso(row.startedAt) if row.startedAt else None,
        "createdAt": to_iso(row.createdAt),
        "updatedAt": to_iso(row.updatedAt),
        "entityTitle": entity[0] if entity else None,
        "projectUuid": entity[1] if entity else None,
        "rootIdeaTitle": enrichment["idea"].get(row.rootIdeaUuid) if row.rootIdeaUuid else None,
    }


def _sorted(views: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Running first, then most recently updated."""
    views = sorted(views, key=lambda v: v["updatedAt"], reverse=True)
    return sorted(views, key=lambda v: 0 if v["status"] == "running" else 1)


async def _live_only(session: AsyncSession, company: str, rows: list[DaemonExecution]) -> list[DaemonExecution]:
    if not rows:
        return rows
    conns = await session.execute(
        select(DaemonConnection.uuid, DaemonConnection.status, DaemonConnection.lastSeenAt).where(
            DaemonConnection.companyUuid == company, DaemonConnection.uuid.in_({r.connectionUuid for r in rows})
        )
    )
    live = {u for u, st, seen in conns.all() if is_effectively_online(st, seen)}
    return [r for r in rows if r.status == INTERRUPTED_EXECUTION_STATUS or r.connectionUuid in live]


async def _views_for(session: AsyncSession, company: str, stmt: Any) -> list[dict[str, Any]]:
    rows = list((await session.execute(stmt)).scalars().all())
    live = await _live_only(session, company, rows)
    enrichment = await _enrich(session, company, live)
    return _sorted([_view(r, enrichment) for r in live])


async def get_executions_for_connection(
    session: AsyncSession, company: str, connection_uuid: str
) -> list[dict[str, Any]]:
    x = DaemonExecution
    stmt = select(x).where(
        x.companyUuid == company, x.connectionUuid == connection_uuid, x.status.in_(DISPLAYABLE_EXECUTION_STATUSES)
    )
    return await _views_for(session, company, stmt)


async def get_visible_executions(session: AsyncSession, auth: Caller) -> list[dict[str, Any]]:
    x = DaemonExecution
    stmt = select(x).where(
        x.companyUuid == auth.company_uuid, x.status.in_(DISPLAYABLE_EXECUTION_STATUSES), _owner_scope(auth)
    )
    return await _views_for(session, auth.company_uuid, stmt)


async def connection_visible_to_caller(session: AsyncSession, auth: Caller, connection_uuid: str) -> bool:
    c = DaemonConnection
    if auth.type == "agent":
        owner = c.agentUuid == auth.actor_uuid
    else:
        owner = c.agentUuid.in_(select(Agent.uuid).where(Agent.ownerUuid == auth.actor_uuid))
    stmt = select(c.uuid).where(c.uuid == connection_uuid, c.companyUuid == auth.company_uuid, owner)
    return (await session.execute(stmt)).first() is not None


async def is_connection_live(session: AsyncSession, company: str, connection_uuid: str) -> bool:
    c = DaemonConnection
    stmt = select(c.status, c.lastSeenAt).where(c.uuid == connection_uuid, c.companyUuid == company)
    row = (await session.execute(stmt)).first()
    return row is not None and is_effectively_online(row[0], row[1])


async def has_running_execution(
    session: AsyncSession,
    company: str,
    connection_uuid: str,
    entity_type: str,
    entity_uuid: str,
    session_id: str | None,
) -> bool:
    x = DaemonExecution
    conds: list[Any] = [x.companyUuid == company, x.connectionUuid == connection_uuid, x.status == "running"]
    if session_id is not None:
        conds.append(x.sessionId == session_id)
    if entity_type == "idea":
        match = and_(x.entityType == entity_type, x.entityUuid == entity_uuid)
        conds.append(or_(match, x.directIdeaUuid == entity_uuid))
    else:
        conds += [x.entityType == entity_type, x.entityUuid == entity_uuid]
    return (await session.execute(select(x.id).where(*conds).limit(1))).first() is not None


async def filter_valid_execution_entities(
    session: AsyncSession, company: str, executions: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Drop snapshot entries whose entity is gone or foreign; unknown root ideas are nulled."""
    if not executions:
        return []
    existing: dict[str, set[str]] = {k: set() for k in EXECUTION_ENTITY_TYPES}
    for kind, model in _ENTITY_MODELS.items():
        uuids = {e["entityUuid"] for e in executions if e["entityType"] == kind}
        if uuids:
            found = await session.execute(select(model.uuid).where(model.companyUuid == company, model.uuid.in_(uuids)))
            existing[kind] = set(found.scalars())
    session_ids = {e["entityUuid"] for e in executions if e["entityType"] == "daemon_session"}
    if session_ids:
        ds = DaemonSession
        found = await session.execute(
            select(ds.sessionId).where(ds.companyUuid == company, ds.sessionId.in_(session_ids))
        )
        existing["daemon_session"] = set(found.scalars())
    roots = {e.get("rootIdeaUuid") for e in executions if e.get("rootIdeaUuid")}
    valid_roots: set[str] = set()
    if roots:
        found = await session.execute(select(Idea.uuid).where(Idea.companyUuid == company, Idea.uuid.in_(roots)))
        valid_roots = set(found.scalars())
    kept = []
    for e in executions:
        if e["entityType"] not in existing or e["entityUuid"] not in existing[e["entityType"]]:
            continue
        root = e.get("rootIdeaUuid")
        kept.append({**e, "rootIdeaUuid": root if root and root in valid_roots else None})
    return kept


async def reconcile_snapshot(
    session: AsyncSession, company: str, agent: str, connection_uuid: str, executions: list[dict[str, Any]]
) -> int:
    """Replace the connection's active executions with the daemon's snapshot; returns ended + upserted counts."""
    x = DaemonExecution

    def key(e: Any) -> tuple[str, str, str]:
        return (e["entityType"], e["entityUuid"], e.get("sessionId") or "")

    kept = {key(e) for e in executions}
    active = (
        await session.execute(
            select(x.id, x.entityType, x.entityUuid, x.sessionId).where(
                x.companyUuid == company, x.connectionUuid == connection_uuid, x.status.in_(ACTIVE_EXECUTION_STATUSES)
            )
        )
    ).all()
    end_ids = [r[0] for r in active if (r[1], r[2], r[3] or "") not in kept]
    ended = 0
    if end_ids:
        result = await session.execute(
            update(x).where(x.id.in_(end_ids)).values(status=ENDED_EXECUTION_STATUS, updatedAt=utcnow_ms())
        )
        ended = result.rowcount or 0  # type: ignore[attr-defined]
    for e in executions:
        fields = {
            "companyUuid": company,
            "agentUuid": agent,
            "rootIdeaUuid": e.get("rootIdeaUuid"),
            "directIdeaUuid": e.get("directIdeaUuid"),
            "status": e["status"],
            "startedAt": e.get("startedAt"),
            "interruptedReason": None,
            "updatedAt": utcnow_ms(),
        }
        stmt = pg_insert(x).values(
            uuid=str(uuid_lib.uuid4()),
            connectionUuid=connection_uuid,
            entityType=e["entityType"],
            entityUuid=e["entityUuid"],
            sessionId=e.get("sessionId") or "",
            **fields,
        )
        index = [x.connectionUuid, x.entityType, x.entityUuid, x.sessionId]
        await session.execute(stmt.on_conflict_do_update(index_elements=index, set_=fields))
    await session.commit()
    return ended + len(executions)


async def publish_execution_change(session: AsyncSession, company: str, connection_uuid: str) -> None:
    try:
        executions = await get_executions_for_connection(session, company, connection_uuid)
        event_bus.emit(
            execution_event_name(connection_uuid),
            {"companyUuid": company, "connectionUuid": connection_uuid, "executions": executions},
        )
    except Exception:
        log.exception("Failed to publish daemon execution change")


async def resolve_control_session_id(
    session: AsyncSession, *, company: str, agent: str, connection_uuid: str, entity_uuid: str, session_id: str | None
) -> tuple[str | None, bool]:
    """The session an interrupt for this entity should settle: (sessionId, ambiguous)."""
    ds = DaemonSession
    if session_id:
        stmt = select(ds.sessionId).where(ds.companyUuid == company, ds.agentUuid == agent, ds.sessionId == session_id)
        found = (await session.execute(stmt)).first()
        return (found[0] if found else None), False
    prefix = ds.sessionId.startswith(f"{entity_uuid}::", autoescape=True)
    candidates = (
        await session.execute(
            select(ds.uuid, ds.sessionId).where(
                ds.companyUuid == company,
                ds.agentUuid == agent,
                or_(ds.sessionId == entity_uuid, and_(prefix, ds.originConnectionUuid == connection_uuid)),
            )
        )
    ).all()
    if not candidates:
        return None, False
    if len(candidates) == 1:
        return candidates[0][1], False
    t = DaemonSessionTurn
    running_stmt = (
        select(t.sessionUuid)
        .where(t.sessionUuid.in_([c[0] for c in candidates]), t.status == "running", t.trigger != CLI_SESSION_TRIGGER)
        .distinct()
    )
    running = list((await session.execute(running_stmt)).scalars().all())
    if not running:
        return None, False
    if len(running) > 1:
        return None, True
    return next((c[1] for c in candidates if c[0] == running[0]), None), False


async def filter_execution_views_by_access(
    session: AsyncSession, auth: Caller, rows: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Hide executions of projects the caller cannot see; redact idea anchors they cannot see."""
    if not rows:
        return rows
    scope = AccessScope(session, group_auth(auth.company_uuid, auth))
    visible = set(await accessible_project_uuids(scope))
    idea_project: dict[str, str | None] = {}

    async def idea_visible(idea_uuid: str) -> bool:
        if idea_uuid not in idea_project:
            idea_project[idea_uuid] = await resolve_entity_project_uuid(session, auth.company_uuid, "idea", idea_uuid)
        project = idea_project[idea_uuid]
        return bool(project) and project in visible

    out: list[dict[str, Any]] = []
    for row in rows:
        direct_ok = await idea_visible(row["directIdeaUuid"]) if row["directIdeaUuid"] else None
        root_ok = await idea_visible(row["rootIdeaUuid"]) if row["rootIdeaUuid"] else None
        if row["projectUuid"]:
            own_visible = row["projectUuid"] in visible
        else:
            own_visible = direct_ok if direct_ok is not None else root_ok if root_ok is not None else True
        if not own_visible:
            continue
        redacted = dict(row)
        if direct_ok is False:
            redacted["directIdeaUuid"] = None
        if root_ok is False:
            redacted["rootIdeaUuid"] = None
            redacted["rootIdeaTitle"] = None
        out.append(redacted)
    return out


INTERRUPTED_STATUS = "interrupted"
INTERRUPT_REASONS = ("user", "crash")


def _execution_key(
    company: str, connection_uuid: str, entity_type: str, entity_uuid: str, session_id: str
) -> list[Any]:
    e = DaemonExecution
    return [
        e.companyUuid == company,
        e.connectionUuid == connection_uuid,
        e.entityType == entity_type,
        e.entityUuid == entity_uuid,
        e.sessionId == session_id,
    ]


async def report_execution_interrupt(
    session: AsyncSession,
    company: str,
    connection_uuid: str,
    entity_type: str,
    entity_uuid: str,
    reason: str,
    session_id: str = "",
) -> bool:
    key = _execution_key(company, connection_uuid, entity_type, entity_uuid, session_id)
    result = await session.execute(
        update(DaemonExecution)
        .where(*key)
        .values(status=INTERRUPTED_STATUS, interruptedReason=reason, updatedAt=utcnow_ms())
    )
    await session.commit()
    return bool(result.rowcount)  # type: ignore[attr-defined]


async def resume_execution(
    session: AsyncSession,
    company: str,
    connection_uuid: str,
    entity_type: str,
    entity_uuid: str,
    session_id: str = "",
) -> dict[str, Any]:
    """Flip an interrupted execution back to running: `{ok: True, resumedFrom}` or `{ok: False, reason, ...}`."""
    e = DaemonExecution
    key = _execution_key(company, connection_uuid, entity_type, entity_uuid, session_id)
    row = (await session.execute(select(e.id, e.status, e.interruptedReason).where(*key).limit(1))).first()
    if row is None:
        return {"ok": False, "reason": "not_found"}
    resumed_from = row.interruptedReason if row.interruptedReason in INTERRUPT_REASONS else None
    if row.status != INTERRUPTED_STATUS or resumed_from is None:
        return {
            "ok": False,
            "reason": "not_resumable",
            "status": row.status,
            "interruptedReason": row.interruptedReason,
        }
    now = utcnow_ms()
    await session.execute(
        update(e).where(e.id == row.id).values(status="running", interruptedReason=None, startedAt=now, updatedAt=now)
    )
    await session.commit()
    return {"ok": True, "resumedFrom": resumed_from}


async def restore_interrupted_execution(
    session: AsyncSession,
    company: str,
    connection_uuid: str,
    entity_type: str,
    entity_uuid: str,
    interrupted_reason: str,
    session_id: str = "",
) -> None:
    """Undo a resume whose continuation turn could not be created (running -> interrupted again)."""
    key = _execution_key(company, connection_uuid, entity_type, entity_uuid, session_id)
    await session.execute(
        update(DaemonExecution)
        .where(*key, DaemonExecution.status == "running")
        .values(status=INTERRUPTED_STATUS, interruptedReason=interrupted_reason, updatedAt=utcnow_ms())
    )
    await session.commit()


async def list_visible_connection_uuids(session: AsyncSession, auth: Caller) -> list[str]:
    """Connections whose `execution:{uuid}` events this caller may receive (its own, or its owned agents')."""
    c = DaemonConnection
    if auth.type == "agent":
        owner = c.agentUuid == auth.actor_uuid
    else:
        owner = c.agentUuid.in_(select(Agent.uuid).where(Agent.ownerUuid == auth.actor_uuid))
    return list((await session.execute(select(c.uuid).where(c.companyUuid == auth.company_uuid, owner))).scalars())


async def reconcile_offline(session: AsyncSession, company: str, connection_uuid: str) -> int:
    """A disconnected daemon's running/queued rows become `ended` (history kept). Never raises (disconnect path)."""
    x = DaemonExecution
    try:
        result = await session.execute(
            update(x)
            .where(
                x.companyUuid == company, x.connectionUuid == connection_uuid, x.status.in_(ACTIVE_EXECUTION_STATUSES)
            )
            .values(status=ENDED_EXECUTION_STATUS)
        )
        await session.commit()
        return int(getattr(result, "rowcount", 0) or 0)
    except Exception:
        log.exception("Failed to reconcile daemon execution offline")
        await session.rollback()
        return 0
