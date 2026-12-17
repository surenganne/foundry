"""Notification inbox (read side) and preferences. Port of the read half of src/services/notification.service.ts.

Callers: app/api/notifications.py. Data: Notification, NotificationPreference; Comment (agent comment visibility),
Idea / Task / Proposal (orchestrator and lineage), DaemonSession + DaemonConnection + Agent (waker-session anchor).
The recipient is always the authenticated caller. Visibility is one SQL predicate applied before paging and counting:
empty-project notifications are the owner's own system messages; otherwise the project must be visible to the caller
and, for agents, the entity type must be one they hold `:read` on (comment notifications carry their target's
capability). Creation and fan-out (create / createBatch / wake turns / SSE) are Phase 6 and not here.
"""

import datetime
import uuid as uuid_lib
from typing import Any

from sqlalchemy import ColumnElement, and_, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.context import AgentAuthContext, UserAuthContext
from app.auth.permissions import RESOURCES
from app.core.errors import ApiError
from app.core.event_bus import event_bus
from app.core.response import ErrorCode, to_iso
from app.models.hooks import utcnow_ms
from app.models.schema import (
    Agent,
    Comment,
    DaemonConnection,
    DaemonSession,
    Idea,
    Notification,
    NotificationPreference,
    Proposal,
    Task,
)
from app.services.actor_identity import resolve_assignment_actor
from app.services.project_access import AccessScope, accessible_project_uuids
from app.services.project_group_mutation import group_auth

Actor = UserAuthContext | AgentAuthContext
STALE_THRESHOLD_MS = 90_000  # daemon-connection liveness window
PREFERENCE_FIELDS = (
    "taskAssigned",
    "taskStatusChanged",
    "taskVerified",
    "taskReopened",
    "proposalSubmitted",
    "proposalApproved",
    "proposalRejected",
    "ideaClaimed",
    "commentAdded",
    "elaborationRequested",
    "elaborationAnswered",
    "mentioned",
)


def recipient_of(auth: Actor) -> tuple[str, str]:
    return ("agent" if isinstance(auth, AgentAuthContext) else "user"), auth.actor_uuid


async def recipient_where(session: AsyncSession, auth: Actor) -> ColumnElement[bool]:
    rtype, ruuid = recipient_of(auth)
    projects = await accessible_project_uuids(AccessScope(session, group_auth(auth.company_uuid, auth)))
    entity_access: ColumnElement[bool] = and_(True)
    if isinstance(auth, AgentAuthContext):
        resources = [r for r in RESOURCES if f"{r}:read" in auth.permissions]
        comment_uuids: list[str] = []
        if resources and projects:
            candidates = (
                await session.scalars(
                    select(Notification.entityUuid)
                    .where(
                        Notification.companyUuid == auth.company_uuid,
                        Notification.recipientType == rtype,
                        Notification.recipientUuid == ruuid,
                        Notification.projectUuid.in_(projects),
                        Notification.entityType == "comment",
                    )
                    .distinct()
                )
            ).all()
            if candidates:
                comment_uuids = list(
                    (
                        await session.scalars(
                            select(Comment.uuid).where(
                                Comment.companyUuid == auth.company_uuid,
                                Comment.uuid.in_(candidates),
                                Comment.targetType.in_(resources),
                            )
                        )
                    ).all()
                )
        entity_access = or_(
            Notification.entityType.in_(resources),
            and_(Notification.entityType == "comment", Notification.entityUuid.in_(comment_uuids)),
        )
    return and_(
        Notification.companyUuid == auth.company_uuid,
        Notification.recipientType == rtype,
        Notification.recipientUuid == ruuid,
        or_(Notification.projectUuid == "", and_(Notification.projectUuid.in_(projects), entity_access)),
    )


async def _count_unread(session: AsyncSession, where: ColumnElement[bool]) -> int:
    return (
        await session.scalar(
            select(func.count())
            .select_from(Notification)
            .where(where, Notification.readAt.is_(None), Notification.archivedAt.is_(None))
        )
        or 0
    )


async def _direct_idea_of_proposal(session: AsyncSession, company_uuid: str, proposal_uuid: str) -> str | None:
    p = await session.scalar(
        select(Proposal).where(Proposal.companyUuid == company_uuid, Proposal.uuid == proposal_uuid)
    )
    ids = p.inputUuids if p and p.inputType == "idea" and isinstance(p.inputUuids, list) else []
    if not ids or not isinstance(ids[0], str):
        return None
    return await session.scalar(select(Idea.uuid).where(Idea.companyUuid == company_uuid, Idea.uuid == ids[0]))


async def _direct_idea_of_task(session: AsyncSession, company_uuid: str, task_uuid: str) -> str | None:
    task = await session.scalar(select(Task).where(Task.companyUuid == company_uuid, Task.uuid == task_uuid))
    if task is None:
        return None
    if task.ideaUuid:
        return await session.scalar(
            select(Idea.uuid).where(Idea.companyUuid == company_uuid, Idea.uuid == task.ideaUuid)
        )
    return await _direct_idea_of_proposal(session, company_uuid, task.proposalUuid) if task.proposalUuid else None


async def resolve_resource_orchestrator(
    session: AsyncSession, company: str, entity_type: str, entity_uuid: str
) -> dict[str, Any] | None:
    """The agent that assigned an idea/task, when the assignment was made by an agent."""
    if entity_type not in ("idea", "task"):
        return None
    model: Any = Idea if entity_type == "idea" else Task
    row = (
        await session.execute(
            select(model.assignedByType, model.assignedByUuid).where(
                model.uuid == entity_uuid, model.companyUuid == company
            )
        )
    ).first()
    if row is None or not row.assignedByUuid or row.assignedByType == "user":
        return None
    actor = await resolve_assignment_actor(session, company, row.assignedByType, row.assignedByUuid)
    return (
        {"type": "agent", "uuid": actor["uuid"], "name": actor["name"]} if actor and actor["type"] == "agent" else None
    )


async def _orchestrator(session: AsyncSession, n: Notification) -> dict[str, Any] | None:
    return await resolve_resource_orchestrator(session, n.companyUuid, n.entityType, n.entityUuid)


async def _waker_anchor(session: AsyncSession, n: Notification) -> dict[str, Any] | None:
    """The agent's live daemon session for the idea this agent-authored notification belongs to, if online."""
    if n.actorType != "agent" or not n.actorUuid:
        return None
    idea_uuid: str | None = None
    if n.entityType == "idea":
        idea_uuid = n.entityUuid
    elif n.entityType == "task":
        idea_uuid = await _direct_idea_of_task(session, n.companyUuid, n.entityUuid)
    if not idea_uuid:
        return None
    origin = await session.scalar(
        select(DaemonSession.originConnectionUuid).where(
            DaemonSession.companyUuid == n.companyUuid,
            DaemonSession.agentUuid == n.actorUuid,
            DaemonSession.sessionId == idea_uuid,
        )
    )
    if origin is None:
        return None
    conn = await session.scalar(
        select(DaemonConnection).where(
            DaemonConnection.companyUuid == n.companyUuid,
            DaemonConnection.agentUuid == n.actorUuid,
            DaemonConnection.uuid == origin,
        )
    )
    age_ms = (utcnow_ms() - conn.lastSeenAt).total_seconds() * 1000 if conn else None
    if conn is None or conn.status != "online" or age_ms is None or age_ms > STALE_THRESHOLD_MS:
        return None
    name = await session.scalar(select(Agent.name).where(Agent.uuid == n.actorUuid))
    return {"agentUuid": n.actorUuid, "agentName": name or "", "ideaUuid": idea_uuid}


async def format_notifications(session: AsyncSession, rows: list[Notification]) -> list[dict[str, Any]]:
    out = []
    for n in rows:
        out.append(
            {
                "uuid": n.uuid,
                "projectUuid": n.projectUuid,
                "projectName": n.projectName,
                "recipientType": n.recipientType,
                "recipientUuid": n.recipientUuid,
                "entityType": n.entityType,
                "entityUuid": n.entityUuid,
                "entityTitle": n.entityTitle,
                "action": n.action,
                "message": n.message,
                "actorType": n.actorType,
                "actorUuid": n.actorUuid,
                "actorName": n.actorName,
                "readAt": to_iso(n.readAt) if n.readAt else None,
                "archivedAt": to_iso(n.archivedAt) if n.archivedAt else None,
                "createdAt": to_iso(n.createdAt),
                "instructionText": n.instructionText,
                "orchestrator": await _orchestrator(session, n),
                "wakerSession": await _waker_anchor(session, n),
            }
        )
    return out


def _emit_count(auth: Actor, unread: int) -> None:
    rtype, ruuid = recipient_of(auth)
    event_bus.emit(f"notification:{rtype}:{ruuid}", {"type": "count_update", "unreadCount": unread})


async def list_notifications(
    session: AsyncSession, auth: Actor, project_uuid: str | None, unread_only: bool, skip: int, take: int
) -> dict[str, Any]:
    access = await recipient_where(session, auth)
    where = [access, Notification.archivedAt.is_(None)]
    if project_uuid:
        where.append(Notification.projectUuid == project_uuid)
    if unread_only:
        where.append(Notification.readAt.is_(None))
    rows = (
        await session.scalars(
            select(Notification).where(*where).order_by(Notification.createdAt.desc()).offset(skip).limit(take)
        )
    ).all()
    return {
        "notifications": await format_notifications(session, list(rows)),
        "unreadCount": await _count_unread(session, access),
    }


async def list_with_total(session: AsyncSession, auth: Actor, read_filter: str, skip: int, take: int) -> dict[str, Any]:
    """MCP listing: read_filter unread|read|all, archived rows included, with the filtered total."""
    access = await recipient_where(session, auth)
    where = [access]
    if read_filter == "unread":
        where.append(Notification.readAt.is_(None))
    elif read_filter == "read":
        where.append(Notification.readAt.is_not(None))
    rows = (
        await session.scalars(
            select(Notification).where(*where).order_by(Notification.createdAt.desc()).offset(skip).limit(take)
        )
    ).all()
    total = (await session.execute(select(func.count()).select_from(Notification).where(*where))).scalar_one()
    return {
        "notifications": await format_notifications(session, list(rows)),
        "total": total,
        "unreadCount": await _count_unread(session, access),
    }


async def get_unread_count(session: AsyncSession, auth: Actor) -> int:
    return await _count_unread(session, await recipient_where(session, auth))


async def _touch(session: AsyncSession, auth: Actor, uuid: str, column: str) -> dict[str, Any]:
    access = await recipient_where(session, auth)
    attr = getattr(Notification, column)
    await session.execute(
        update(Notification)
        .where(access, Notification.uuid == uuid, attr.is_(None))
        .values({column: utcnow_ms(), "updatedAt": utcnow_ms()})
    )
    await session.commit()
    row = await session.scalar(select(Notification).where(access, Notification.uuid == uuid))
    if row is None:
        raise ApiError(ErrorCode.NOT_FOUND, "Notification not found", 404)
    _emit_count(auth, await _count_unread(session, access))
    return (await format_notifications(session, [row]))[0]


async def mark_read(session: AsyncSession, auth: Actor, uuid: str) -> dict[str, Any]:
    return await _touch(session, auth, uuid, "readAt")


async def archive(session: AsyncSession, auth: Actor, uuid: str) -> dict[str, Any]:
    return await _touch(session, auth, uuid, "archivedAt")


async def mark_all_read(session: AsyncSession, auth: Actor, project_uuid: str | None) -> dict[str, int]:
    access = await recipient_where(session, auth)
    where = [access, Notification.readAt.is_(None)]
    if project_uuid:
        where.append(Notification.projectUuid == project_uuid)
    now = utcnow_ms()
    result = await session.execute(update(Notification).where(*where).values(readAt=now, updatedAt=now))
    await session.commit()
    _emit_count(auth, await _count_unread(session, access))
    return {"count": getattr(result, "rowcount", 0) or 0}


def _prefs_json(p: NotificationPreference) -> dict[str, Any]:
    return {"uuid": p.uuid, "ownerType": p.ownerType, "ownerUuid": p.ownerUuid} | {
        k: getattr(p, k) for k in PREFERENCE_FIELDS
    }


async def _upsert_preferences(session: AsyncSession, auth: Actor, values: dict[str, bool]) -> NotificationPreference:
    owner_type, owner_uuid = recipient_of(auth)
    now: datetime.datetime = utcnow_ms()
    stmt = pg_insert(NotificationPreference).values(
        uuid=str(uuid_lib.uuid4()),
        companyUuid=auth.company_uuid,
        ownerType=owner_type,
        ownerUuid=owner_uuid,
        updatedAt=now,
        **values,
    )
    # A plain GET creates defaults and leaves an existing row alone; an update touches updatedAt like Prisma does.
    stmt = (
        stmt.on_conflict_do_update(
            index_elements=[NotificationPreference.ownerType, NotificationPreference.ownerUuid],
            set_={**values, "updatedAt": now},
        )
        if values
        else stmt.on_conflict_do_nothing(
            index_elements=[NotificationPreference.ownerType, NotificationPreference.ownerUuid]
        )
    )
    await session.execute(stmt)
    await session.commit()
    row = await session.scalar(
        select(NotificationPreference).where(
            NotificationPreference.ownerType == owner_type, NotificationPreference.ownerUuid == owner_uuid
        )
    )
    assert row is not None
    return row


async def get_preferences(session: AsyncSession, auth: Actor) -> dict[str, Any]:
    return _prefs_json(await _upsert_preferences(session, auth, {}))


async def update_preferences(session: AsyncSession, auth: Actor, values: dict[str, bool]) -> dict[str, Any]:
    return _prefs_json(await _upsert_preferences(session, auth, values))
