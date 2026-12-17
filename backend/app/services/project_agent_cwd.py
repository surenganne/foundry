"""Per-project agent working-directory preferences. Port of the DB side of src/services/project-agent-cwd.service.ts.
Callers: app/api/project_agent_cwds.py (+ agent-cwd-options), app/api/projects.py (project create with agentCwds), and
later the daemon wake code (resolve_project_agent_cwd_target). Reads/writes ProjectAgentCwdPreference and AgentInstance;
reads Agent, Project, DaemonConnection, DaemonDirectoryRequest.
Not here (daemon slice 6b, needs the control channel): creating/answering DaemonDirectoryRequest rows.
"""

import uuid as uuid_lib
from datetime import timedelta
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.event_bus import control_event_name, event_bus
from app.core.response import to_iso
from app.models.hooks import utcnow_ms
from app.models.schema import (
    Agent,
    AgentInstance,
    DaemonConnection,
    DaemonDirectoryRequest,
    Project,
    ProjectAgentCwdPreference,
)
from app.services import daemon_connection

VALIDATION_FRESH = timedelta(seconds=60)


class CwdServiceError(Exception):
    """code: a DirectoryErrorCode, or NOT_FOUND / FORBIDDEN / VALIDATION_ERROR."""

    def __init__(self, code: str, message: str, agent_uuid: str | None = None) -> None:
        super().__init__(message)
        self.code, self.message, self.agent_uuid = code, message, agent_uuid


async def _require_owned_agent(session: AsyncSession, company: str, user: str, agent: str) -> None:
    stmt = select(Agent.uuid).where(Agent.uuid == agent, Agent.companyUuid == company, Agent.ownerUuid == user)
    if (await session.execute(stmt)).first() is None:
        raise CwdServiceError("NOT_FOUND", "Agent not found")


async def _require_project(session: AsyncSession, company: str, project: str) -> None:
    stmt = select(Project.uuid).where(Project.uuid == project, Project.companyUuid == company)
    if (await session.execute(stmt)).first() is None:
        raise CwdServiceError("NOT_FOUND", "Project not found")


async def materialize_agent_instance(session: AsyncSession, company: str, agent: str, host: str, cwd: str) -> str:
    """Upsert the (agent, host, cwd) instance; does not commit."""
    now = utcnow_ms()
    stmt = (
        pg_insert(AgentInstance)
        .values(uuid=str(uuid_lib.uuid4()), companyUuid=company, agentUuid=agent, host=host, cwd=cwd, updatedAt=now)
        .on_conflict_do_update(
            index_elements=[AgentInstance.companyUuid, AgentInstance.agentUuid, AgentInstance.host, AgentInstance.cwd],
            set_={"updatedAt": now},
        )
        .returning(AgentInstance.uuid)
    )
    return (await session.execute(stmt)).scalar_one()


def _normalized_path(result: object) -> str | None:
    if isinstance(result, dict) and isinstance(result.get("normalizedPath"), str):
        return str(result["normalizedPath"])
    return None


async def _fresh_validation(
    session: AsyncSession, company: str, user: str, agent: str, request_uuid: str
) -> DaemonDirectoryRequest | None:
    stmt = select(DaemonDirectoryRequest).where(
        DaemonDirectoryRequest.uuid == request_uuid,
        DaemonDirectoryRequest.companyUuid == company,
        DaemonDirectoryRequest.callerUserUuid == user,
        DaemonDirectoryRequest.agentUuid == agent,
        DaemonDirectoryRequest.operation == "validate",
        DaemonDirectoryRequest.status == "success",
        DaemonDirectoryRequest.completedAt >= utcnow_ms() - VALIDATION_FRESH,
    )
    return (await session.execute(stmt)).scalars().first()


async def _connection_host(
    session: AsyncSession, company: str, agent: str, connection_uuid: str, *, online_only: bool = False
) -> str | None:
    stmt = select(DaemonConnection.host).where(
        DaemonConnection.uuid == connection_uuid,
        DaemonConnection.companyUuid == company,
        DaemonConnection.agentUuid == agent,
    )
    if online_only:
        stmt = stmt.where(DaemonConnection.status == "online")
    return (await session.execute(stmt)).scalar_one_or_none()


async def resolve_validated_preference(
    session: AsyncSession, company: str, user: str, agent: str, validation_request_uuid: str
) -> dict[str, str]:
    """Turn a fresh successful `validate` request into {agentUuid, host, cwd}; the project is not touched."""
    try:
        await _require_owned_agent(session, company, user, agent)
    except CwdServiceError as e:
        raise CwdServiceError(e.code, e.message, agent) from None
    validation = await _fresh_validation(session, company, user, agent, validation_request_uuid)
    cwd = _normalized_path(validation.result) if validation else None
    if validation is None or not cwd:
        raise CwdServiceError("STALE_TARGET", "Fresh successful validation required", agent)
    host = await _connection_host(session, company, agent, validation.targetConnectionUuid)
    if host is None:
        raise CwdServiceError("STALE_TARGET", "Validation target is stale", agent)
    return {"agentUuid": agent, "host": host, "cwd": cwd}


async def add_preference_for_new_project(
    session: AsyncSession, company: str, user: str, project_uuid: str, target: dict[str, str]
) -> None:
    """Inside the project-create transaction: materialize the instance and insert the preference row."""
    instance = await materialize_agent_instance(session, company, target["agentUuid"], target["host"], target["cwd"])
    session.add(
        ProjectAgentCwdPreference(
            companyUuid=company,
            userUuid=user,
            projectUuid=project_uuid,
            agentUuid=target["agentUuid"],
            host=target["host"],
            cwd=target["cwd"],
            anchorAgentInstanceUuid=instance,
        )
    )


def _online_on_host(connections: list[dict[str, Any]], host: str) -> dict[str, Any] | None:
    return next((c for c in connections if c["host"] == host and c["effectiveStatus"] == "online"), None)


def _target(
    user: str,
    source: str,
    agent: str,
    host: str | None,
    cwd: str | None,
    availability: str,
    policy: str,
    connection: dict[str, Any] | None,
    instance: str | None,
) -> dict[str, Any]:
    return {
        "actorUserUuid": user,
        "source": source,
        "agentUuid": agent,
        "host": host,
        "cwd": cwd,
        "availability": availability,
        "promptPolicy": policy,
        "connectionUuid": connection["uuid"] if connection else None,
        "agentInstanceUuid": instance,
    }


async def resolve_project_agent_cwd_target(
    session: AsyncSession,
    company: str,
    actor_user: str,
    project: str,
    agent: str,
    *,
    temporary_target: dict[str, str] | None = None,
    registered_instance_uuid: str | None = None,
    registered_source: str | None = None,
    registered_host: str | None = None,
    registered_runtime_cwd: str | None = None,
) -> dict[str, Any]:
    """Where should this agent run for this user+project? Order: registered instance, saved preference, temporary
    target, else unconfigured (the UI prompts)."""
    pref_stmt = select(ProjectAgentCwdPreference).where(
        ProjectAgentCwdPreference.companyUuid == company,
        ProjectAgentCwdPreference.userUuid == actor_user,
        ProjectAgentCwdPreference.projectUuid == project,
        ProjectAgentCwdPreference.agentUuid == agent,
    )
    preference = (await session.execute(pref_stmt)).scalars().first()
    connections = await daemon_connection.list_connections_for_agent(session, company, agent)
    fixed = registered_source == "project_fixed"
    if registered_instance_uuid:
        inst_stmt = select(AgentInstance).where(
            AgentInstance.uuid == registered_instance_uuid,
            AgentInstance.companyUuid == company,
            AgentInstance.agentUuid == agent,
        )
        instance = (await session.execute(inst_stmt)).scalars().first()
        source = "project_fixed" if fixed else "registered_instance"
        policy = "suppress" if fixed else "none"
        if instance is None:
            return _target(actor_user, source, agent, None, None, "invalid", policy, None, registered_instance_uuid)
        host = (registered_host or instance.host) if registered_runtime_cwd else instance.host
        cwd = registered_runtime_cwd or instance.cwd
        if registered_runtime_cwd:
            connection = _online_on_host(connections, host)
        else:
            connection = next(
                (c for c in connections if c["host"] == host and c["cwd"] == cwd and c["effectiveStatus"] == "online"),
                None,
            )
        return _target(
            actor_user,
            source,
            agent,
            host,
            cwd,
            "ready" if connection else "offline",
            policy,
            connection,
            instance.uuid,
        )
    if preference is not None:
        if not preference.host or not preference.cwd:
            return _target(
                actor_user, "project_fixed", agent, preference.host or None, preference.cwd or None, "invalid",
                "suppress", None, preference.anchorAgentInstanceUuid,
            )  # fmt: skip
        instance_uuid = await materialize_agent_instance(session, company, agent, preference.host, preference.cwd)
        if preference.anchorAgentInstanceUuid != instance_uuid:
            preference.anchorAgentInstanceUuid = instance_uuid
        await session.commit()
        connection = _online_on_host(connections, preference.host)
        return _target(
            actor_user, "project_fixed", agent, preference.host, preference.cwd,
            "ready" if connection else "offline", "suppress", connection, instance_uuid,
        )  # fmt: skip
    if temporary_target:
        connection = _online_on_host(connections, temporary_target["host"])
        return _target(
            actor_user, "temporary", agent, temporary_target["host"], temporary_target["cwd"],
            "ready" if connection else "offline", "none", connection, None,
        )  # fmt: skip
    first_online = next((c for c in connections if c["effectiveStatus"] == "online"), None)
    return _target(
        actor_user, "unconfigured", agent, None, None, "ready" if first_online else "offline", "select",
        first_online, None,
    )  # fmt: skip


async def _options(session: AsyncSession, company: str, user: str, project: str | None) -> list[dict[str, Any]]:
    agents = (
        await session.execute(
            select(Agent.uuid, Agent.name)
            .where(Agent.companyUuid == company, Agent.ownerUuid == user)
            .order_by(Agent.name.asc(), Agent.uuid.asc())
        )
    ).all()
    prefs: dict[str, ProjectAgentCwdPreference] = {}
    if project:
        rows = await session.execute(
            select(ProjectAgentCwdPreference).where(
                ProjectAgentCwdPreference.companyUuid == company,
                ProjectAgentCwdPreference.userUuid == user,
                ProjectAgentCwdPreference.projectUuid == project,
            )
        )
        prefs = {p.agentUuid: p for p in rows.scalars()}
    conns = (
        await session.execute(
            select(
                DaemonConnection.uuid,
                DaemonConnection.agentUuid,
                DaemonConnection.agentInstanceUuid,
                DaemonConnection.host,
                DaemonConnection.cwd,
            ).where(
                DaemonConnection.companyUuid == company,
                DaemonConnection.agentUuid.in_([a.uuid for a in agents]),
                DaemonConnection.status == "online",
            )
        )
    ).all()
    online_hosts = {(c.agentUuid, c.host) for c in conns}
    out: list[dict[str, Any]] = []
    for agent in agents:
        pref = prefs.get(agent.uuid)
        instances = [
            {
                "connectionUuid": c.uuid,
                "agentInstanceUuid": c.agentInstanceUuid,
                "host": c.host,
                "cwd": c.cwd,
                "effectiveStatus": "online",
            }
            for c in conns
            if c.agentUuid == agent.uuid
        ]
        if not instances and pref is None:
            continue
        out.append(
            {
                "agent": {"uuid": agent.uuid, "name": agent.name},
                "onlineInstances": instances,
                "preference": None
                if pref is None
                else {
                    "uuid": pref.uuid,
                    "host": pref.host,
                    "cwd": pref.cwd,
                    "anchorAgentInstanceUuid": pref.anchorAgentInstanceUuid,
                    "status": "valid" if (agent.uuid, pref.host) in online_hosts else "offline",
                    "updatedAt": to_iso(pref.updatedAt),
                },
            }
        )
    return out


async def list_project_agent_cwd_preferences(
    session: AsyncSession, company: str, user: str, project: str
) -> list[dict[str, Any]]:
    await _require_project(session, company, project)
    return await _options(session, company, user, project)


async def list_available_agent_cwd_options(session: AsyncSession, company: str, user: str) -> list[dict[str, Any]]:
    return await _options(session, company, user, None)


async def resolve_temporary_runtime_cwd(
    session: AsyncSession, company: str, user: str, agent: str, validation_request_uuid: str
) -> dict[str, str]:
    await _require_owned_agent(session, company, user, agent)
    validation = await _fresh_validation(session, company, user, agent, validation_request_uuid)
    path = _normalized_path(validation.result) if validation else None
    if validation is None or not path:
        raise CwdServiceError("STALE_TARGET", "Fresh successful validation required")
    host = await _connection_host(session, company, agent, validation.targetConnectionUuid, online_only=True)
    if host is None:
        raise CwdServiceError("HOST_OFFLINE", "Target host is offline")
    return {"host": host, "cwd": path}


async def upsert_preference(
    session: AsyncSession, company: str, user: str, project: str, target: dict[str, str]
) -> ProjectAgentCwdPreference:
    """Materialize the (agent, host, cwd) instance and upsert the user's preference row; does not commit."""
    agent, host, cwd = target["agentUuid"], target["host"], target["cwd"]
    anchor = await materialize_agent_instance(session, company, agent, host, cwd)
    now = utcnow_ms()
    return (
        await session.execute(
            pg_insert(ProjectAgentCwdPreference)
            .values(
                uuid=str(uuid_lib.uuid4()),
                companyUuid=company,
                userUuid=user,
                projectUuid=project,
                agentUuid=agent,
                host=host,
                cwd=cwd,
                anchorAgentInstanceUuid=anchor,
                updatedAt=now,
            )
            .on_conflict_do_update(
                index_elements=[
                    ProjectAgentCwdPreference.userUuid,
                    ProjectAgentCwdPreference.projectUuid,
                    ProjectAgentCwdPreference.agentUuid,
                ],
                set_={"host": host, "cwd": cwd, "anchorAgentInstanceUuid": anchor, "updatedAt": now},
            )
            .returning(ProjectAgentCwdPreference)
        )
    ).scalar_one()


async def save_project_agent_cwd_preference(
    session: AsyncSession, company: str, user: str, project: str, agent: str, validation_request_uuid: str
) -> dict[str, Any]:
    await _require_project(session, company, project)
    await _require_owned_agent(session, company, user, agent)
    validation = await _fresh_validation(session, company, user, agent, validation_request_uuid)
    if validation is None or not validation.cwd:
        raise CwdServiceError("STALE_TARGET", "Fresh successful validation required")
    cwd = _normalized_path(validation.result)
    if not cwd:
        raise CwdServiceError("STALE_TARGET", "Validation result is missing normalized path")
    host = await _connection_host(session, company, agent, validation.targetConnectionUuid)
    if host is None:
        raise CwdServiceError("STALE_TARGET", "Validation target is stale")
    row = await upsert_preference(session, company, user, project, {"agentUuid": agent, "host": host, "cwd": cwd})
    await session.commit()
    await session.refresh(row)
    return {
        "uuid": row.uuid,
        "companyUuid": row.companyUuid,
        "userUuid": row.userUuid,
        "projectUuid": row.projectUuid,
        "agentUuid": row.agentUuid,
        "host": row.host,
        "cwd": row.cwd,
        "anchorAgentInstanceUuid": row.anchorAgentInstanceUuid,
        "createdAt": to_iso(row.createdAt),
        "updatedAt": to_iso(row.updatedAt),
    }


async def clear_project_agent_cwd_preference(
    session: AsyncSession, company: str, user: str, project: str, agent: str
) -> None:
    await _require_project(session, company, project)
    await session.execute(
        delete(ProjectAgentCwdPreference).where(
            ProjectAgentCwdPreference.companyUuid == company,
            ProjectAgentCwdPreference.userUuid == user,
            ProjectAgentCwdPreference.projectUuid == project,
            ProjectAgentCwdPreference.agentUuid == agent,
        )
    )
    await session.commit()


async def cleanup_directory_requests(session: AsyncSession) -> int:
    cutoff = utcnow_ms() - timedelta(hours=1)
    result = await session.execute(
        delete(DaemonDirectoryRequest).where(
            (DaemonDirectoryRequest.deadlineAt < cutoff) | (DaemonDirectoryRequest.completedAt < cutoff)
        )
    )
    await session.commit()
    return int(result.rowcount or 0)  # type: ignore[attr-defined]


# ---- daemon directory requests (browse / validate a path on a connected daemon) -----------------------------------

DIRECTORY_ERROR_CODES = (
    "HOST_OFFLINE",
    "TIMEOUT",
    "INVALID_PATH",
    "OUTSIDE_ROOT",
    "NOT_DIRECTORY",
    "ACCESS_DENIED",
    "STALE_TARGET",
    "LIMIT_EXCEEDED",
    "INTERNAL_ERROR",
)
REQUEST_TTL = timedelta(seconds=15)
DEFAULT_LIMIT = 50
MAX_LIMIT = 100


def directory_request_json(row: DaemonDirectoryRequest) -> dict[str, Any]:
    """The row as legacy returned it, minus the serial id."""
    return {
        "uuid": row.uuid,
        "companyUuid": row.companyUuid,
        "callerUserUuid": row.callerUserUuid,
        "agentUuid": row.agentUuid,
        "targetConnectionUuid": row.targetConnectionUuid,
        "operation": row.operation,
        "prefix": row.prefix,
        "cwd": row.cwd,
        "cursor": row.cursor,
        "limit": row.limit,
        "status": row.status,
        "result": row.result,
        "errorCode": row.errorCode,
        "deadlineAt": to_iso(row.deadlineAt),
        "completedAt": to_iso(row.completedAt) if row.completedAt else None,
        "createdAt": to_iso(row.createdAt),
        "updatedAt": to_iso(row.updatedAt),
    }


async def create_directory_request(
    session: AsyncSession,
    company: str,
    user: str,
    agent: str,
    connection_uuid: str,
    operation: str,
    *,
    prefix: str | None = None,
    cwd: str | None = None,
    cursor: str | None = None,
    limit: int | None = None,
) -> dict[str, Any]:
    await cleanup_directory_requests(session)
    await _require_owned_agent(session, company, user, agent)
    if operation == "list" and not prefix:
        raise CwdServiceError("VALIDATION_ERROR", "prefix is required")
    if operation == "validate" and not cwd:
        raise CwdServiceError("VALIDATION_ERROR", "cwd is required")
    online = (
        await session.execute(
            select(DaemonConnection.uuid).where(
                DaemonConnection.uuid == connection_uuid,
                DaemonConnection.companyUuid == company,
                DaemonConnection.agentUuid == agent,
                DaemonConnection.status == "online",
            )
        )
    ).scalar_one_or_none()
    if online is None:
        raise CwdServiceError("HOST_OFFLINE", "Target host is offline")
    now = utcnow_ms()
    row = DaemonDirectoryRequest(
        companyUuid=company,
        callerUserUuid=user,
        agentUuid=agent,
        targetConnectionUuid=online,
        operation=operation,
        prefix=prefix,
        cwd=cwd,
        cursor=cursor,
        limit=max(1, min(limit if limit is not None else DEFAULT_LIMIT, MAX_LIMIT)),
        deadlineAt=now + REQUEST_TTL,
    )
    session.add(row)
    await session.commit()
    await session.refresh(row)
    event_bus.emit(
        control_event_name(online),
        {
            "type": "control",
            "command": "browse_directory",
            "targetConnectionUuid": online,
            "requestUuid": row.uuid,
            "operation": operation,
            "prefix": prefix,
            "cwd": cwd,
            "cursor": cursor,
            "limit": row.limit,
            "deadlineAt": to_iso(row.deadlineAt),
        },
    )
    return directory_request_json(row)


async def _time_out(session: AsyncSession, row: DaemonDirectoryRequest) -> None:
    row.status, row.errorCode, row.completedAt = "error", "TIMEOUT", utcnow_ms()
    await session.commit()
    await session.refresh(row)


async def get_directory_request(session: AsyncSession, company: str, user: str, uuid: str) -> dict[str, Any]:
    stmt = select(DaemonDirectoryRequest).where(
        DaemonDirectoryRequest.uuid == uuid,
        DaemonDirectoryRequest.companyUuid == company,
        DaemonDirectoryRequest.callerUserUuid == user,
    )
    row = (await session.execute(stmt.execution_options(populate_existing=True))).scalars().first()
    if row is None:
        raise CwdServiceError("NOT_FOUND", "Directory request not found")
    if row.status == "pending" and row.deadlineAt <= utcnow_ms():
        await _time_out(session, row)
    return directory_request_json(row)


def _valid_roots(result: Any) -> bool:
    roots = result.get("roots") if isinstance(result, dict) else None
    return isinstance(roots, list) and bool(roots) and all(isinstance(r, str) and r for r in roots)


async def complete_directory_request(
    session: AsyncSession,
    company: str,
    agent: str,
    connection_uuid: str,
    request_uuid: str,
    status: str,
    result: Any = None,
    error_code: str | None = None,
) -> dict[str, Any]:
    stmt = select(DaemonDirectoryRequest).where(
        DaemonDirectoryRequest.uuid == request_uuid,
        DaemonDirectoryRequest.companyUuid == company,
        DaemonDirectoryRequest.agentUuid == agent,
        DaemonDirectoryRequest.targetConnectionUuid == connection_uuid,
        DaemonDirectoryRequest.status == "pending",
    )
    row = (await session.execute(stmt.execution_options(populate_existing=True))).scalars().first()
    if row is None:
        raise CwdServiceError("NOT_FOUND", "Directory request not found")
    if row.deadlineAt <= utcnow_ms():
        await _time_out(session, row)
        raise CwdServiceError("TIMEOUT", "Directory request timed out")
    if status == "error" and not error_code:
        raise CwdServiceError("VALIDATION_ERROR", "errorCode is required")
    if status == "success" and row.operation == "roots" and not _valid_roots(result):
        row.status, row.errorCode, row.completedAt = "error", "INTERNAL_ERROR", utcnow_ms()
        await session.commit()
        await session.refresh(row)
        return directory_request_json(row)
    row.status = status
    row.result = result if status == "success" else row.result
    row.errorCode = error_code if status == "error" else None
    row.completedAt = utcnow_ms()
    await session.commit()
    await session.refresh(row)
    if status == "success" and row.operation in ("roots", "validate"):
        await daemon_connection.schedule_cli_session_binding(company, connection_uuid)
    return directory_request_json(row)
