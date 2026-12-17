"""Foreground CLI sessions (lease register / heartbeat / release). Port of src/services/daemon-cli-session.service.ts
and pathContains / lease constants from daemon-cli-lease.ts. Callers: app/api/daemon_sessions.py (POST
/daemon-sessions/cli, /cli/{uuid}/heartbeat, /cli/{uuid}/release).
Tables: DaemonSession, DaemonSessionTurn (write), DaemonConnection, DaemonDirectoryRequest, ProjectAgentCwdPreference,
Idea (read). Emits `turn_created` transcript and `session_started` activity events.
"""

import logging
import re
import uuid as uuid_lib
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.event_bus import event_bus
from app.models.hooks import utcnow_ms
from app.models.schema import (
    Agent,
    DaemonConnection,
    DaemonDirectoryRequest,
    DaemonSession,
    DaemonSessionTurn,
    Idea,
    ProjectAgentCwdPreference,
)
from app.services import daemon_turns
from app.services.daemon_connection import STALE_THRESHOLD_MS
from app.services.daemon_sessions import CLI_SESSION_TRIGGER, turn_view
from app.services.project_access import can_actor_access_project

log = logging.getLogger(__name__)

CLI_LEASE_TTL_SEC = 60
CLI_HEARTBEAT_INTERVAL_SEC = 15


class CliSessionNotFoundError(Exception):
    message = "Daemon session not found"


class CliLeaseConflictError(Exception):
    message = "The CLI lease is not held by this leaseHolder (released, expired and drained, or superseded)."


class CliInvalidIdeaError(Exception):
    message = "ideaUuid does not reference an Idea this agent can access."


def path_contains(root: str, candidate: str) -> bool:
    """Component-aware path containment (`/a/b` contains `/a/b` and `/a/b/c`, not `/a/bc`)."""

    def trim(p: str) -> str:
        return re.sub(r"[\\/]+$", "", p) if len(p) > 1 else p

    r, c = trim(root), trim(candidate)
    if not r or not c:
        return False
    if c == r:
        return True
    sep = "" if r.endswith(("/", "\\")) else ("\\" if "\\" in r and "/" not in r else "/")
    return c.startswith(r + sep)


def _lease_expiry(now: datetime) -> datetime:
    return now + timedelta(seconds=CLI_LEASE_TTL_SEC)


def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


async def _own_session(session: AsyncSession, company: str, agent: str, session_uuid: str) -> Any:
    ds = DaemonSession
    stmt = (
        select(ds.uuid, ds.originConnectionUuid, ds.continuable, ds.cliLeaseHolder)
        .where(ds.uuid == session_uuid, ds.companyUuid == company, ds.agentUuid == agent)
        .execution_options(populate_existing=True)
    )
    return (await session.execute(stmt)).first()


async def find_serving_connection(
    session: AsyncSession, company: str, agent: str, host: str, cwd: str, now: datetime | None = None
) -> dict[str, str | None] | None:
    """The online connection of this agent+host that can serve `cwd` (exact, discovered root, prior use, preference)."""
    clock = now or utcnow_ms()
    c = DaemonConnection
    rows = (
        await session.execute(
            select(c.uuid, c.cwd, c.lastSeenAt)
            .where(c.companyUuid == company, c.agentUuid == agent, c.host == host, c.status == "online")
            .order_by(c.uuid)
        )
    ).all()
    online = [r for r in rows if (clock - r.lastSeenAt).total_seconds() * 1000 <= STALE_THRESHOLD_MS]
    if not online:
        return None
    exact = next((r for r in online if r.cwd == cwd), None)
    if exact:
        return {"connectionUuid": exact.uuid, "runtimeCwd": None}
    online_uuids = [r.uuid for r in online]
    d = DaemonDirectoryRequest
    discovered = (
        await session.execute(
            select(d.targetConnectionUuid, d.operation, d.result)
            .where(
                d.companyUuid == company,
                d.agentUuid == agent,
                d.targetConnectionUuid.in_(online_uuids),
                d.status == "success",
                d.operation.in_(["validate", "roots"]),
            )
            .order_by(d.completedAt.desc())
        )
    ).all()
    for request in discovered:
        result = request.result if isinstance(request.result, dict) else None
        if result is None:
            continue
        if request.operation == "validate":
            served = result.get("normalizedPath") == cwd
        else:
            roots = result.get("roots")
            served = isinstance(roots, list) and any(isinstance(x, str) and path_contains(x, cwd) for x in roots)
        if served:
            return {"connectionUuid": request.targetConnectionUuid, "runtimeCwd": cwd}
    ds = DaemonSession
    directed = (
        await session.execute(
            select(ds.originConnectionUuid)
            .where(
                ds.companyUuid == company,
                ds.agentUuid == agent,
                ds.runtimeCwd == cwd,
                ds.originConnectionUuid.in_(online_uuids),
            )
            .order_by(ds.lastTurnAt.desc())
            .limit(1)
        )
    ).first()
    if directed and directed.originConnectionUuid:
        return {"connectionUuid": directed.originConnectionUuid, "runtimeCwd": cwd}
    pref = ProjectAgentCwdPreference
    preference = (
        await session.execute(
            select(pref.uuid)
            .where(pref.companyUuid == company, pref.agentUuid == agent, pref.host == host, pref.cwd == cwd)
            .limit(1)
        )
    ).first()
    if preference:
        return {"connectionUuid": online[0].uuid, "runtimeCwd": cwd}
    return None


async def register_cli_session(session: AsyncSession, company: str, agent: str, data: dict[str, Any]) -> dict[str, Any]:
    idea_uuid: str | None = data.get("ideaUuid") or None
    if idea_uuid:
        project = (
            await session.execute(select(Idea.projectUuid).where(Idea.uuid == idea_uuid, Idea.companyUuid == company))
        ).scalar_one_or_none()
        if project is None or not await can_actor_access_project(session, company, "agent", agent, project, "editor"):
            raise CliInvalidIdeaError
    now = utcnow_ms()
    binding = await find_serving_connection(session, company, agent, data["host"], data["cwd"], now)
    session_id, lease_holder = str(uuid_lib.uuid4()), str(uuid_lib.uuid4())
    expires = _lease_expiry(now)
    continuable = data["continuable"] if data.get("continuable") is not None else True
    backend_session_id = data.get("backendSessionId") or None
    ds = DaemonSession(
        companyUuid=company,
        agentUuid=agent,
        sessionId=session_id,
        directIdeaUuid=idea_uuid,
        originConnectionUuid=binding["connectionUuid"] if binding else None,
        runtimeCwd=binding["runtimeCwd"] if binding else None,
        backendSessionId=backend_session_id,
        cliLeaseHolder=lease_holder,
        cliLeaseExpiresAt=expires,
        cliHost=data["host"],
        cliCwd=data["cwd"],
        continuable=continuable,
        status="active",
        **({"title": data["title"]} if data.get("title") else {}),
    )
    session.add(ds)
    await session.flush()
    turn = DaemonSessionTurn(
        sessionUuid=ds.uuid,
        seq=1,
        trigger=CLI_SESSION_TRIGGER,
        status="running",
        startedAt=now,
        backendSessionId=backend_session_id,
    )
    session.add(turn)
    await session.commit()
    session_uuid, turn_uuid, origin, direct_idea = ds.uuid, turn.uuid, ds.originConnectionUuid, ds.directIdeaUuid
    fresh = await daemon_turns._fresh_turn(session, turn_uuid)
    if fresh is not None:
        daemon_turns.publish_transcript_event(company, session_uuid, turn_view(fresh), trigger="turn_created")
    owner = (await session.execute(select(Agent.ownerUuid).where(Agent.uuid == agent))).scalar_one_or_none()
    event_bus.emit(
        daemon_turns.SESSION_ACTIVITY_EVENT_NAME,
        {
            "type": "session_started",
            "companyUuid": company,
            "sessionUuid": session_uuid,
            "activityUuid": turn_uuid,
            "directIdeaUuid": direct_idea,
            "agentUuid": agent,
            "originConnectionUuid": origin,
            "agentOwnerUuid": owner,
        },
    )
    return {
        "sessionUuid": session_uuid,
        "sessionId": session_id,
        "turnUuid": turn_uuid,
        "leaseHolder": lease_holder,
        "leaseTtlSec": CLI_LEASE_TTL_SEC,
        "heartbeatIntervalSec": CLI_HEARTBEAT_INTERVAL_SEC,
        "leaseExpiresAt": _iso(expires),
        "originBound": origin is not None,
        "continuable": continuable,
    }


async def _claim_lease(
    session: AsyncSession, company: str, agent: str, session_uuid: str, holder: str, values: dict[str, Any]
) -> None:
    ds = DaemonSession
    claimed = await session.execute(
        update(ds)
        .where(ds.uuid == session_uuid, ds.companyUuid == company, ds.agentUuid == agent, ds.cliLeaseHolder == holder)
        .values(**values, updatedAt=utcnow_ms())
    )
    await session.commit()
    if claimed.rowcount == 0:  # type: ignore[attr-defined]
        if await _own_session(session, company, agent, session_uuid) is None:
            raise CliSessionNotFoundError
        raise CliLeaseConflictError


async def heartbeat_cli_session(
    session: AsyncSession, company: str, agent: str, session_uuid: str, data: dict[str, Any]
) -> dict[str, Any]:
    expires = _lease_expiry(utcnow_ms())
    await _claim_lease(session, company, agent, session_uuid, data["leaseHolder"], {"cliLeaseExpiresAt": expires})
    if data.get("backendSessionId"):
        await _record_backend_session_id(session, session_uuid, data["backendSessionId"])
    own = await _own_session(session, company, agent, session_uuid)
    return {
        "leaseTtlSec": CLI_LEASE_TTL_SEC,
        "heartbeatIntervalSec": CLI_HEARTBEAT_INTERVAL_SEC,
        "leaseExpiresAt": _iso(expires),
        "originBound": own is not None and own.originConnectionUuid is not None,
    }


async def _record_backend_session_id(session: AsyncSession, session_uuid: str, backend_session_id: str) -> None:
    ds, t = DaemonSession, DaemonSessionTurn
    await session.execute(
        update(ds)
        .where(ds.uuid == session_uuid, ds.backendSessionId.is_(None))
        .values(backendSessionId=backend_session_id, updatedAt=utcnow_ms())
    )
    await session.execute(
        update(t)
        .where(t.sessionUuid == session_uuid, t.trigger == CLI_SESSION_TRIGGER, t.backendSessionId.is_(None))
        .values(backendSessionId=backend_session_id)
    )
    await session.commit()


async def release_cli_session(
    session: AsyncSession, company: str, agent: str, session_uuid: str, data: dict[str, Any]
) -> dict[str, Any]:
    now = utcnow_ms()
    values: dict[str, Any] = {"cliLeaseHolder": None, "cliLeaseExpiresAt": None}
    if data["continuable"] is False:
        values["continuable"] = False
    await _claim_lease(session, company, agent, session_uuid, data["leaseHolder"], values)
    if data.get("reason"):
        log.info("CLI session released", extra={"sessionUuid": session_uuid, "reason": data["reason"]})
    await daemon_turns.end_cli_turn(session, session_uuid, now)
    delivered = await daemon_turns.drain_queued_turns(session, company, session_uuid, now)
    own = await _own_session(session, company, agent, session_uuid)
    return {
        "released": True,
        "continuable": own.continuable if own is not None else data["continuable"],
        "originBound": own is not None and own.originConnectionUuid is not None,
        "deliveredTurnUuids": delivered,
    }


async def bind_unbound_cli_sessions_for_connection(session: AsyncSession, company: str, connection_uuid: str) -> int:
    """When a connection comes online, bind CLI sessions of its agent+host that had no origin yet (B-46 hook)."""
    try:
        conn = (
            await session.execute(
                select(DaemonConnection.agentUuid, DaemonConnection.host).where(
                    DaemonConnection.uuid == connection_uuid, DaemonConnection.companyUuid == company
                )
            )
        ).first()
        if conn is None:
            return 0
        ds = DaemonSession
        unbound = (
            await session.execute(
                select(ds.uuid, ds.cliCwd)
                .where(
                    ds.companyUuid == company,
                    ds.agentUuid == conn.agentUuid,
                    ds.originConnectionUuid.is_(None),
                    ds.cliHost == conn.host,
                    ds.cliCwd.is_not(None),
                )
                .order_by(ds.lastTurnAt.desc())
                .limit(50)
            )
        ).all()
        bound = 0
        for row in unbound:
            target = await find_serving_connection(session, company, conn.agentUuid, conn.host, row.cliCwd)
            if target is None:
                continue
            updated = await session.execute(
                update(ds)
                .where(ds.uuid == row.uuid, ds.companyUuid == company, ds.originConnectionUuid.is_(None))
                .values(
                    originConnectionUuid=target["connectionUuid"],
                    runtimeCwd=target["runtimeCwd"],
                    updatedAt=utcnow_ms(),
                )
            )
            await session.commit()
            if updated.rowcount == 0:  # type: ignore[attr-defined]
                continue
            bound += 1
            await daemon_turns.drain_queued_turns(session, company, row.uuid)
        return bound
    except Exception:
        log.exception("Failed to bind unbound CLI sessions")
        return 0
