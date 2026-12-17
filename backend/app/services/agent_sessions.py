"""Agent work sessions (AgentSession + SessionTaskCheckin): the read side and close/reopen.
Port of the used half of src/services/session.service.ts. Callers: app/api/sessions.py. A session counts as fresh
(shown in UI / worker counts) while active and touched within SESSION_STALE_THRESHOLD.
The MCP session tools add create / list / heartbeat / check-in / check-out. Worker counts and the project's active
workers (PixelCanvas) serve the dashboard panels.
Legacy plain Errors for a missing session / wrong state surface as 500 there; here they are 404 / 400.
"""

from datetime import timedelta
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError
from app.core.event_bus import event_bus
from app.core.response import ErrorCode, to_iso
from app.models.hooks import utcnow_ms
from app.models.schema import Agent, AgentInstance, AgentSession, SessionTaskCheckin, Task

SESSION_STALE_THRESHOLD = timedelta(hours=1)


def _fresh() -> tuple[Any, ...]:
    return AgentSession.status == "active", AgentSession.lastActiveAt > utcnow_ms() - SESSION_STALE_THRESHOLD


def _checkins(rows: list[SessionTaskCheckin]) -> list[dict[str, Any]]:
    return [
        {
            "taskUuid": c.taskUuid,
            "checkinAt": to_iso(c.checkinAt),
            "checkoutAt": to_iso(c.checkoutAt) if c.checkoutAt else None,
        }
        for c in rows
    ]


def _format(s: AgentSession, checkins: list[SessionTaskCheckin]) -> dict[str, Any]:
    return {
        "uuid": s.uuid,
        "agentUuid": s.agentUuid,
        "name": s.name,
        "description": s.description,
        "status": s.status,
        "lastActiveAt": to_iso(s.lastActiveAt),
        "createdAt": to_iso(s.createdAt),
        "updatedAt": to_iso(s.updatedAt),
        "checkins": _checkins(checkins),
    }


async def _open_checkins(session: AsyncSession, uuids: list[str]) -> dict[str, list[SessionTaskCheckin]]:
    out: dict[str, list[SessionTaskCheckin]] = {u: [] for u in uuids}
    if uuids:
        stmt = (
            select(SessionTaskCheckin)
            .where(SessionTaskCheckin.sessionUuid.in_(uuids), SessionTaskCheckin.checkoutAt.is_(None))
            .order_by(SessionTaskCheckin.id)
        )
        for c in (await session.execute(stmt)).scalars():
            out[c.sessionUuid].append(c)
    return out


async def _find(session: AsyncSession, company: str, uuid: str) -> AgentSession | None:
    stmt = select(AgentSession).where(AgentSession.uuid == uuid, AgentSession.companyUuid == company)
    return (await session.execute(stmt.execution_options(populate_existing=True))).scalar_one_or_none()


async def get_session(session: AsyncSession, company: str, uuid: str) -> dict[str, Any] | None:
    """Reading an open session counts as activity (legacy touches lastActiveAt)."""
    row = await _find(session, company, uuid)
    if row is None:
        return None
    if row.status != "closed":
        row.lastActiveAt = utcnow_ms()
        await session.commit()
        await session.refresh(row)
    return _format(row, (await _open_checkins(session, [uuid]))[uuid])


async def list_agent_sessions_for_ui(session: AsyncSession, company: str, agent: str) -> list[dict[str, Any]]:
    stmt = (
        select(AgentSession)
        .where(AgentSession.companyUuid == company, AgentSession.agentUuid == agent, *_fresh())
        .order_by(AgentSession.createdAt.desc(), AgentSession.id.desc())
    )
    rows = list((await session.execute(stmt)).scalars())
    open_ = await _open_checkins(session, [r.uuid for r in rows])
    return [_format(r, open_[r.uuid]) for r in rows]


async def get_sessions_for_task(session: AsyncSession, company: str, task: str) -> list[dict[str, Any]]:
    stmt = (
        select(SessionTaskCheckin, AgentSession, Agent.name)
        .join(AgentSession, AgentSession.uuid == SessionTaskCheckin.sessionUuid)
        .join(Agent, Agent.uuid == AgentSession.agentUuid)
        .where(
            SessionTaskCheckin.taskUuid == task,
            SessionTaskCheckin.checkoutAt.is_(None),
            AgentSession.companyUuid == company,
            *_fresh(),
        )
        .order_by(SessionTaskCheckin.id)
    )
    return [
        {
            "sessionUuid": s.uuid,
            "sessionName": s.name,
            "agentUuid": s.agentUuid,
            "agentName": agent_name,
            "checkinAt": to_iso(c.checkinAt),
        }
        for c, s, agent_name in (await session.execute(stmt)).all()
    ]


async def close_session(session: AsyncSession, company: str, uuid: str) -> dict[str, Any]:
    row = await _find(session, company, uuid)
    if row is None:
        raise ApiError(ErrorCode.NOT_FOUND, "Session not found", 404)
    open_ = (await _open_checkins(session, [uuid]))[uuid]
    projects = {
        t.uuid: t.projectUuid
        for t in (await session.execute(select(Task).where(Task.uuid.in_([c.taskUuid for c in open_])))).scalars()
    }
    now = utcnow_ms()
    for c in open_:
        c.checkoutAt = now
    row.lastActiveAt = now  # touchLastActiveAt runs before the status flips
    row.status = "closed"
    await session.commit()
    await session.refresh(row)
    for c in open_:
        if c.taskUuid in projects:
            event_bus.emit_change(
                {"companyUuid": company, "projectUuid": projects[c.taskUuid], "entityType": "task"}
                | {"entityUuid": c.taskUuid, "action": "updated"}
            )
    all_rows = (
        await session.execute(
            select(SessionTaskCheckin).where(SessionTaskCheckin.sessionUuid == uuid).order_by(SessionTaskCheckin.id)
        )
    ).scalars()
    return _format(row, list(all_rows))


async def reopen_session(session: AsyncSession, company: str, uuid: str) -> dict[str, Any]:
    row = await _find(session, company, uuid)
    if row is None:
        raise ApiError(ErrorCode.NOT_FOUND, "Session not found", 404)
    if row.status != "closed":
        raise ApiError(ErrorCode.BAD_REQUEST, "Only closed sessions can be reopened", 400)
    row.status, row.lastActiveAt = "active", utcnow_ms()
    await session.commit()
    await session.refresh(row)
    return _format(row, (await _open_checkins(session, [uuid]))[uuid])


async def list_agent_sessions(
    session: AsyncSession, company: str, agent: str, status: str | None = None
) -> list[dict[str, Any]]:
    """MCP foundry_list_sessions: every session of the agent (any age), newest first, optional status filter."""
    where = [AgentSession.companyUuid == company, AgentSession.agentUuid == agent]
    if status:
        where.append(AgentSession.status == status)
    rows = list(
        (await session.execute(select(AgentSession).where(*where).order_by(AgentSession.createdAt.desc()))).scalars()
    )
    open_ = await _open_checkins(session, [r.uuid for r in rows])
    return [_format(r, open_[r.uuid]) for r in rows]


async def create_session(
    session: AsyncSession, company: str, agent: str, name: str, description: str | None
) -> dict[str, Any]:
    row = AgentSession(companyUuid=company, agentUuid=agent, name=name, description=description, status="active")
    session.add(row)
    await session.commit()
    await session.refresh(row)
    return _format(row, [])


async def _touch(session: AsyncSession, uuid: str) -> None:
    now = utcnow_ms()
    await session.execute(update(AgentSession).where(AgentSession.uuid == uuid).values(lastActiveAt=now, updatedAt=now))


async def heartbeat_session(session: AsyncSession, company: str, uuid: str) -> None:
    if await _find(session, company, uuid) is None:
        raise ApiError(ErrorCode.NOT_FOUND, "Session not found", 404)
    await _touch(session, uuid)
    await session.commit()


async def session_checkin_to_task(session: AsyncSession, company: str, uuid: str, task_uuid: str) -> dict[str, Any]:
    """Check a session in to a task, claiming the task for the session's agent when it has no assignee."""
    from app.services.tasks import claim_task  # tasks imports this module's siblings; avoid an import cycle

    row = await _find(session, company, uuid)
    if row is None or row.status != "active":
        raise ApiError(ErrorCode.NOT_FOUND, "Session not found or not active", 404)
    task = (
        await session.execute(select(Task).where(Task.uuid == task_uuid, Task.companyUuid == company))
    ).scalar_one_or_none()
    if task is None:
        raise ApiError(ErrorCode.NOT_FOUND, "Task not found", 404)
    agent_uuid, project_uuid = row.agentUuid, task.projectUuid
    if not task.assigneeUuid:
        try:
            await claim_task(
                session, task_uuid=task_uuid, company_uuid=company, assignee_type="agent", assignee_uuid=agent_uuid
            )
        except ApiError:
            await session.rollback()  # legacy ignores a lost claim race; the checkin still records
    now = utcnow_ms()
    stmt = pg_insert(SessionTaskCheckin).values(sessionUuid=uuid, taskUuid=task_uuid, checkinAt=now)
    await session.execute(
        stmt.on_conflict_do_update(
            index_elements=["sessionUuid", "taskUuid"], set_={"checkoutAt": None, "checkinAt": now}
        )
    )
    await _touch(session, uuid)
    await session.commit()
    event_bus.emit_change(
        {"companyUuid": company, "projectUuid": project_uuid, "entityType": "task"}
        | {"entityUuid": task_uuid, "action": "updated"}
    )
    return {"taskUuid": task_uuid, "checkinAt": to_iso(now), "checkoutAt": None}


async def session_checkout_from_task(session: AsyncSession, company: str, uuid: str, task_uuid: str) -> None:
    if await _find(session, company, uuid) is None:
        raise ApiError(ErrorCode.NOT_FOUND, "Session not found", 404)
    project_uuid = await session.scalar(
        select(Task.projectUuid).where(Task.uuid == task_uuid, Task.companyUuid == company)
    )
    await session.execute(
        update(SessionTaskCheckin)
        .where(
            SessionTaskCheckin.sessionUuid == uuid,
            SessionTaskCheckin.taskUuid == task_uuid,
            SessionTaskCheckin.checkoutAt.is_(None),
        )
        .values(checkoutAt=utcnow_ms())
    )
    await _touch(session, uuid)
    await session.commit()
    if project_uuid:
        event_bus.emit_change(
            {"companyUuid": company, "projectUuid": project_uuid, "entityType": "task"}
            | {"entityUuid": task_uuid, "action": "updated"}
        )


async def batch_worker_counts(session: AsyncSession, company: str, task_uuids: list[str]) -> dict[str, int]:
    """Fresh open check-ins per task, one grouped query. Tasks without workers are absent from the result."""
    if not task_uuids:
        return {}
    stmt = (
        select(SessionTaskCheckin.taskUuid, func.count())
        .join(AgentSession, AgentSession.uuid == SessionTaskCheckin.sessionUuid)
        .where(
            SessionTaskCheckin.taskUuid.in_(task_uuids),
            SessionTaskCheckin.checkoutAt.is_(None),
            AgentSession.companyUuid == company,
            *_fresh(),
        )
        .group_by(SessionTaskCheckin.taskUuid)
    )
    return dict((await session.execute(stmt)).all())


_MAX_ACTIVE_WORKERS = 7


async def get_active_sessions_for_project(session: AsyncSession, company: str, project: str) -> list[dict[str, Any]]:
    """Up to 7 workers: fresh sessions with open check-ins on the project's tasks (first check-in per session, oldest
    first), then agents working in_progress tasks directly (no session check-in), one per owning agent."""
    stmt = (
        select(SessionTaskCheckin, AgentSession, Agent.name)
        .join(AgentSession, AgentSession.uuid == SessionTaskCheckin.sessionUuid)
        .join(Agent, Agent.uuid == AgentSession.agentUuid)
        .join(Task, Task.uuid == SessionTaskCheckin.taskUuid)
        .where(
            SessionTaskCheckin.checkoutAt.is_(None),
            Task.projectUuid == project,
            AgentSession.companyUuid == company,
            *_fresh(),
        )
        .order_by(SessionTaskCheckin.checkinAt, SessionTaskCheckin.id)
    )
    results: list[dict[str, Any]] = []
    seen: set[str] = set()
    with_checkins: set[str] = set()
    for c, s, agent_name in (await session.execute(stmt)).all():
        with_checkins.add(c.taskUuid)
        if s.uuid in seen:
            continue
        seen.add(s.uuid)
        results.append(_worker(s.uuid, s.name, s.agentUuid, agent_name, c.checkinAt))
        if len(results) >= _MAX_ACTIVE_WORKERS:
            return results

    direct = select(Task.assigneeType, Task.assigneeUuid, Task.updatedAt).where(
        Task.projectUuid == project,
        Task.companyUuid == company,
        Task.status == "in_progress",
        Task.assigneeType.in_(["agent", "agent_instance"]),
        Task.assigneeUuid.is_not(None),
    )
    if with_checkins:
        direct = direct.where(Task.uuid.not_in(with_checkins))
    tasks = (await session.execute(direct.order_by(Task.updatedAt, Task.id))).all()

    # An agent_instance assignee stores the AgentInstance uuid: resolve to the owning agent before de-duplicating.
    instance_uuids = [t.assigneeUuid for t in tasks if t.assigneeType == "agent_instance"]
    owner: dict[str, str] = {}
    if instance_uuids:
        inst = select(AgentInstance.uuid, AgentInstance.agentUuid).where(
            AgentInstance.uuid.in_(instance_uuids), AgentInstance.companyUuid == company
        )
        owner = dict((await session.execute(inst)).all())
    picked: dict[str, Any] = {}
    for t in tasks:
        agent_uuid = owner.get(t.assigneeUuid) if t.assigneeType == "agent_instance" else t.assigneeUuid
        if not agent_uuid or agent_uuid in picked:
            continue
        picked[agent_uuid] = t.updatedAt
        if len(results) + len(picked) >= _MAX_ACTIVE_WORKERS:
            break
    if picked:
        names = dict((await session.execute(select(Agent.uuid, Agent.name).where(Agent.uuid.in_(list(picked))))).all())
        for agent_uuid, touched in picked.items():
            if agent_uuid in names:
                results.append(_worker("", names[agent_uuid], agent_uuid, names[agent_uuid], touched))
    return results


def _worker(session_uuid: str, session_name: str, agent_uuid: str, agent_name: str, at: Any) -> dict[str, Any]:
    return {
        "sessionUuid": session_uuid,
        "sessionName": session_name,
        "agentUuid": agent_uuid,
        "agentName": agent_name,
        "checkinAt": to_iso(at),
    }
