"""Daemon connection registry. Callers: app/api/agent_connections.py, the daemon stream/heartbeat routes, orchestrator
and wake code. Reads/writes DaemonConnection and AgentInstance (joins Agent for name/owner). A connection is
"effectively online" when its persisted status is online and it was seen within STALE_THRESHOLD_MS. The two
fire-and-forget follow-ups (CLI-session binding, new-generation orphan-turn reconcile) are module-level hooks, unset
until the daemon-session code registers them."""

import logging
import uuid as uuid_lib
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.request import js_trim
from app.core.response import to_iso
from app.models.hooks import utcnow_ms
from app.models.schema import Agent, AgentInstance, DaemonConnection, DaemonExecution

log = logging.getLogger(__name__)

DAEMON_CLIENT_TYPES = ("claude_code", "codex", "kiro", "dsh", "trae", "cursor")
LAUNCH_MODES = ("foreground", "background", "service")
STALE_THRESHOLD_MS = 90_000
_LAST = "\uffff"  # sorts after every real value: missing names and unknown cwd go last

# (company_uuid, connection_uuid) -> awaitable; registered by the daemon-session code.
BindCliSessions: Callable[[str, str], Awaitable[None]] | None = None
ReconcileOrphanTurns: Callable[[str, str], Awaitable[None]] | None = None


@dataclass
class SelfReport:
    client_type: str
    liveness_ack: str | None = None
    client_version: str | None = None
    host: str | None = None
    cwd: str | None = None
    started_at: datetime | None = None
    launch_mode: str | None = None


@dataclass
class ConnectionHandle:
    uuid: str
    connected_at: datetime


@dataclass
class ConnectionConflict:
    host: str
    cwd: str


def parse_self_report(params: Any) -> SelfReport:
    """`params` is a starlette QueryParams (or any mapping with .get)."""
    started: datetime | None = None
    raw = params.get("startedAt")
    if raw:
        try:  # shortcut: ISO-8601 only (looser date formats are rejected); upgrade if daemons send them
            parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            started = (parsed.astimezone(UTC) if parsed.tzinfo else parsed).replace(tzinfo=None)
        except ValueError:
            started = None
    return SelfReport(
        client_type=params.get("clientType") or "",
        liveness_ack=params.get("livenessAck"),
        client_version=params.get("clientVersion"),
        host=params.get("host"),
        cwd=params.get("cwd"),
        started_at=started,
        launch_mode=mode if (mode := params.get("launchMode")) in LAUNCH_MODES else None,
    )


def _naive_ms(dt: datetime) -> int:
    return int(dt.replace(tzinfo=UTC).timestamp() * 1000)


def is_effectively_online(status: str, last_seen: datetime, now_ms: int | None = None) -> bool:
    now = now_ms if now_ms is not None else int(datetime.now(UTC).timestamp() * 1000)
    return status == "online" and now - _naive_ms(last_seen) <= STALE_THRESHOLD_MS


def _view(row: DaemonConnection, agent_name: str | None, owner_uuid: str | None) -> dict[str, Any]:
    return {
        "uuid": row.uuid,
        "agentUuid": row.agentUuid,
        "agentName": agent_name,
        "ownerUuid": owner_uuid,
        "clientType": row.clientType,
        "clientVersion": row.clientVersion,
        "host": row.host,
        "cwd": row.cwd,
        "startedAt": to_iso(row.startedAt) if row.startedAt else None,
        "status": row.status,
        "effectiveStatus": "online" if is_effectively_online(row.status, row.lastSeenAt) else "offline",
        "connectedAt": to_iso(row.connectedAt),
        "lastSeenAt": to_iso(row.lastSeenAt),
        "disconnectedAt": to_iso(row.disconnectedAt) if row.disconnectedAt else None,
        "agentInstanceUuid": row.agentInstanceUuid,
        "launchMode": row.launchMode,
        "paused": bool(row.paused),
    }


def _name_key(name: str | None) -> str:
    trimmed = js_trim(name) if name else ""
    return trimmed.lower() if trimmed else _LAST


def sort_connection_views(views: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Online first, then agent name (case-insensitive, missing last), agent, cwd (null last), host, client, uuid."""
    return sorted(
        views,
        key=lambda v: (
            0 if v["effectiveStatus"] == "online" else 1,
            _name_key(v["agentName"]),
            v["agentUuid"],
            _LAST if v["cwd"] is None else v["cwd"],
            v["host"],
            v["clientType"],
            v["uuid"],
        ),
    )


async def _list(session: AsyncSession, *where: Any) -> list[dict[str, Any]]:
    stmt = (
        select(DaemonConnection, Agent.name, Agent.ownerUuid)
        .join(Agent, Agent.uuid == DaemonConnection.agentUuid, isouter=True)
        .where(*where)
    )
    rows = (await session.execute(stmt)).all()
    return sort_connection_views([_view(r[0], r[1], r[2]) for r in rows])


async def list_connections_for_owner(session: AsyncSession, company_uuid: str, owner_uuid: str) -> list[dict[str, Any]]:
    return await _list(session, DaemonConnection.companyUuid == company_uuid, Agent.ownerUuid == owner_uuid)


async def list_connections_for_agent(session: AsyncSession, company_uuid: str, agent_uuid: str) -> list[dict[str, Any]]:
    return await _list(session, DaemonConnection.companyUuid == company_uuid, DaemonConnection.agentUuid == agent_uuid)


async def _upsert_instance(
    session: AsyncSession, company_uuid: str, agent_uuid: str, host: str, cwd: str | None
) -> str | None:
    """Best effort: a failure leaves the connection registered with a null instance link."""
    now = utcnow_ms()
    try:
        if cwd is None:  # NULLs never collide in the unique index, so look the row up by hand
            found = (
                await session.execute(
                    select(AgentInstance.uuid).where(
                        AgentInstance.companyUuid == company_uuid,
                        AgentInstance.agentUuid == agent_uuid,
                        AgentInstance.host == host,
                        AgentInstance.cwd.is_(None),
                    )
                )
            ).scalar_one_or_none()
            if found:
                await session.execute(update(AgentInstance).where(AgentInstance.uuid == found).values(updatedAt=now))
                return found
        new_uuid = str(uuid_lib.uuid4())
        stmt = pg_insert(AgentInstance).values(
            uuid=new_uuid, companyUuid=company_uuid, agentUuid=agent_uuid, host=host, cwd=cwd, updatedAt=now
        )
        if cwd is not None:
            stmt = stmt.on_conflict_do_update(
                index_elements=[
                    AgentInstance.companyUuid,
                    AgentInstance.agentUuid,
                    AgentInstance.host,
                    AgentInstance.cwd,
                ],
                set_={"updatedAt": now},
            )
        return (await session.execute(stmt.returning(AgentInstance.uuid))).scalar_one()
    except Exception:
        log.error("Failed to upsert AgentInstance; connection registers with a null instance link", exc_info=True)
        await session.rollback()
        return None


async def _conflict(
    session: AsyncSession, agent_uuid: str, host: str, cwd: str, incoming_started: datetime | None, now_ms: int
) -> bool:
    """Another live daemon already holds this (agent, host, cwd) with a different start time."""
    rows = (
        await session.execute(
            select(DaemonConnection.status, DaemonConnection.lastSeenAt, DaemonConnection.startedAt).where(
                DaemonConnection.agentUuid == agent_uuid, DaemonConnection.host == host, DaemonConnection.cwd == cwd
            )
        )
    ).all()
    for status, last_seen, started in rows:
        if not is_effectively_online(status, last_seen, now_ms):
            continue
        if incoming_started is None and started is None:
            continue
        if incoming_started is not None and started is not None and started == incoming_started:
            continue
        return True
    return False


async def register_connection(
    session: AsyncSession, company_uuid: str, agent_uuid: str, report: SelfReport
) -> ConnectionHandle | ConnectionConflict | None:
    """None = unknown client type or a storage failure (the caller treats both as "could not register")."""
    if report.client_type not in DAEMON_CLIENT_TYPES:
        return None
    host, cwd = report.host or "", report.cwd
    now = utcnow_ms()
    try:
        if cwd is not None and await _conflict(session, agent_uuid, host, cwd, report.started_at, _naive_ms(now)):
            log.warning("Skipping daemon connection registration: a live daemon already holds this (agent, host, cwd)")
            return ConnectionConflict(host=host, cwd=cwd)
        instance_uuid = await _upsert_instance(session, company_uuid, agent_uuid, host, cwd)
        refresh: dict[str, Any] = {
            "companyUuid": company_uuid,
            "clientVersion": report.client_version,
            "startedAt": report.started_at,
            "status": "online",
            "connectedAt": now,
            "lastSeenAt": now,
            "disconnectedAt": None,
            "agentInstanceUuid": instance_uuid,
            "launchMode": report.launch_mode,
            "paused": False,  # a fresh daemon process starts unpaused
            "updatedAt": now,
        }
        keys = {"agentUuid": agent_uuid, "clientType": report.client_type, "host": host, "cwd": cwd}
        prior_started: datetime | None = None
        had_prior = False
        if cwd is None:
            existing = (
                await session.execute(
                    select(DaemonConnection.uuid).where(
                        DaemonConnection.agentUuid == agent_uuid,
                        DaemonConnection.clientType == report.client_type,
                        DaemonConnection.host == host,
                        DaemonConnection.cwd.is_(None),
                    )
                )
            ).scalar_one_or_none()
            if existing:
                await session.execute(
                    update(DaemonConnection).where(DaemonConnection.uuid == existing).values(**refresh)
                )
                conn_uuid = existing
            else:
                conn_uuid = str(uuid_lib.uuid4())
                await session.execute(pg_insert(DaemonConnection).values(uuid=conn_uuid, **keys, **refresh))
        else:
            prior = (
                await session.execute(
                    select(DaemonConnection.startedAt).where(
                        DaemonConnection.agentUuid == agent_uuid,
                        DaemonConnection.clientType == report.client_type,
                        DaemonConnection.host == host,
                        DaemonConnection.cwd == cwd,
                    )
                )
            ).first()
            had_prior, prior_started = prior is not None, prior[0] if prior else None
            conn_uuid = (
                await session.execute(
                    pg_insert(DaemonConnection)
                    .values(uuid=str(uuid_lib.uuid4()), **keys, **refresh)
                    .on_conflict_do_update(
                        index_elements=[
                            DaemonConnection.agentUuid,
                            DaemonConnection.clientType,
                            DaemonConnection.host,
                            DaemonConnection.cwd,
                        ],
                        set_=refresh,
                    )
                    .returning(DaemonConnection.uuid)
                )
            ).scalar_one()
        await session.commit()
        new_generation = (
            had_prior
            and prior_started is not None
            and report.started_at is not None
            and prior_started != report.started_at
        )
        await _follow_up(company_uuid, conn_uuid, new_generation)
        return ConnectionHandle(uuid=conn_uuid, connected_at=now)
    except Exception:
        log.error("Failed to register daemon connection", exc_info=True)
        await session.rollback()
        return None


async def _follow_up(company_uuid: str, connection_uuid: str, new_generation: bool) -> None:
    """Fire-and-forget: a failing follow-up is logged and never fails the registration."""
    for hook, wanted in ((ReconcileOrphanTurns, new_generation), (BindCliSessions, True)):
        if hook is None or not wanted:
            continue
        try:
            await hook(company_uuid, connection_uuid)
        except Exception:
            log.error("Daemon connection follow-up failed", exc_info=True)


async def mark_disconnected(session: AsyncSession, company_uuid: str, handle: ConnectionHandle) -> None:
    """Only the generation that registered may mark itself offline (connectedAt is the fence)."""
    try:
        await session.execute(
            update(DaemonConnection)
            .where(
                DaemonConnection.uuid == handle.uuid,
                DaemonConnection.companyUuid == company_uuid,
                DaemonConnection.connectedAt == handle.connected_at,
            )
            .values(status="offline", disconnectedAt=utcnow_ms(), updatedAt=utcnow_ms())
        )
        await session.commit()
    except Exception:
        log.error("Failed to mark daemon connection disconnected", exc_info=True)
        await session.rollback()


async def touch_connection(
    session: AsyncSession,
    company_uuid: str,
    handle: ConnectionHandle,
    agent_uuid: str | None = None,
    paused: bool | None = None,
) -> bool:
    try:
        conds = [
            DaemonConnection.uuid == handle.uuid,
            DaemonConnection.companyUuid == company_uuid,
            DaemonConnection.connectedAt == handle.connected_at,
        ]
        if agent_uuid:
            conds.append(DaemonConnection.agentUuid == agent_uuid)
        now = utcnow_ms()
        values: dict[str, Any] = {"status": "online", "lastSeenAt": now, "updatedAt": now}
        if paused is not None:
            values["paused"] = paused
        result = await session.execute(update(DaemonConnection).where(*conds).values(**values))
        await session.commit()
        return (result.rowcount or 0) > 0  # type: ignore[attr-defined]
    except Exception:
        log.error("Failed to touch daemon connection", exc_info=True)
        await session.rollback()
        return False


async def resolve_instance_by_tuple(
    session: AsyncSession, company_uuid: str, agent_uuid: str, host: str | None, cwd: str | None
) -> str | None:
    stmt = select(AgentInstance.uuid).where(
        AgentInstance.companyUuid == company_uuid,
        AgentInstance.agentUuid == agent_uuid,
        AgentInstance.host == (host or ""),
        AgentInstance.cwd.is_(None) if cwd is None else AgentInstance.cwd == cwd,
    )
    return (await session.execute(stmt.limit(1))).scalar_one_or_none()


async def resolve_instance_for_connection(session: AsyncSession, company_uuid: str, connection_uuid: str) -> str | None:
    stmt = select(DaemonConnection.agentInstanceUuid).where(
        DaemonConnection.uuid == connection_uuid, DaemonConnection.companyUuid == company_uuid
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def list_instances_for_agent(session: AsyncSession, company_uuid: str, agent_uuid: str) -> list[dict[str, Any]]:
    now = int(datetime.now(UTC).timestamp() * 1000)
    instances = (
        (
            await session.execute(
                select(AgentInstance).where(
                    AgentInstance.companyUuid == company_uuid, AgentInstance.agentUuid == agent_uuid
                )
            )
        )
        .scalars()
        .all()
    )
    links = (
        await session.execute(
            select(DaemonConnection.agentInstanceUuid, DaemonConnection.status, DaemonConnection.lastSeenAt).where(
                DaemonConnection.agentInstanceUuid.in_([i.uuid for i in instances])
            )
        )
    ).all()
    views: list[dict[str, Any]] = [
        {
            "uuid": i.uuid,
            "agentUuid": i.agentUuid,
            "host": i.host,
            "cwd": i.cwd,
            "online": any(is_effectively_online(s, seen, now) for inst, s, seen in links if inst == i.uuid),
            "createdAt": to_iso(i.createdAt),
            "updatedAt": to_iso(i.updatedAt),
        }
        for i in instances
    ]
    views.sort(key=lambda v: v["updatedAt"], reverse=True)  # newest first, then stable-sort online to the front
    views.sort(key=lambda v: not v["online"])
    return views


ACTIVE_EXECUTION_STATUSES = ("running", "queued")


async def agent_liveness(session: AsyncSession, company_uuid: str, agent_uuids: list[str]) -> dict[str, dict[str, Any]]:
    """enrichAgentLiveness: {agentUuid: {online, activeCount}}. An agent is online with any fresh online connection;
    activeCount (running/queued executions) only counts while it is online."""
    if not agent_uuids:
        return {}
    now = int(datetime.now(UTC).timestamp() * 1000)
    conns = (
        await session.execute(
            select(DaemonConnection.agentUuid, DaemonConnection.status, DaemonConnection.lastSeenAt).where(
                DaemonConnection.companyUuid == company_uuid, DaemonConnection.agentUuid.in_(agent_uuids)
            )
        )
    ).all()
    online = {a for a, status, seen in conns if is_effectively_online(status, seen, now)}
    rows = (
        await session.execute(
            select(DaemonExecution.agentUuid, func.count())
            .where(
                DaemonExecution.companyUuid == company_uuid,
                DaemonExecution.agentUuid.in_(agent_uuids),
                DaemonExecution.status.in_(ACTIVE_EXECUTION_STATUSES),
            )
            .group_by(DaemonExecution.agentUuid)
        )
    ).all()
    counts = {r[0]: r[1] for r in rows}
    return {a: {"online": a in online, "activeCount": counts.get(a, 0) if a in online else 0} for a in agent_uuids}


async def schedule_cli_session_binding(company_uuid: str, connection_uuid: str) -> None:
    await _follow_up(company_uuid, connection_uuid, False)
