"""Notification creation and fan-out. Port of createReturningTurn / create / createBatch / createBatchWithTurns /
recipientAuth / getUnreadCount(recipient) from src/services/notification.service.ts.
Callers: app/services/daemon_instruction.py now; mention, elaboration, task/idea/proposal flows in later slices.
Tables: Notification (insert), Agent (read, recipient auth), Project (via filter_recipients_by_project_access).
Every wake-triggering notification is born here; the wake turn comes from
notification_turn.create_turn_and_resolve_target and a `new_notification` event is emitted on
`notification:{type}:{uuid}` (in-process bus; Redis comes in 6e).
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.context import AgentAuthContext, UserAuthContext
from app.auth.permissions import compute_effective_permissions
from app.core.event_bus import event_bus
from app.models.schema import Agent, Notification
from app.services import notification_turn
from app.services.notifications import Actor, _count_unread, format_notifications, recipient_where
from app.services.project_access import ProjectAccessDeniedError, filter_recipients_by_project_access
from app.services.wake_context import create_wake_context

_COLUMNS = (
    "projectUuid",
    "recipientType",
    "recipientUuid",
    "entityType",
    "entityUuid",
    "entityTitle",
    "projectName",
    "action",
    "message",
    "actorType",
    "actorUuid",
    "actorName",
)


@dataclass
class NotificationParams:
    """Input of a notification (the legacy NotificationCreateParams); the optional fields steer the wake target."""

    companyUuid: str
    projectUuid: str
    recipientType: str
    recipientUuid: str
    entityType: str
    entityUuid: str
    entityTitle: str
    projectName: str
    action: str
    message: str
    actorType: str
    actorUuid: str
    actorName: str
    instructionText: str | None = None
    extra: dict[str, Any] = field(
        default_factory=dict
    )  # sessionAnchorHint, pinnedHost, pinnedCwd, temporary*, resolved*


def _row(params: NotificationParams) -> Notification:
    return Notification(
        companyUuid=params.companyUuid,
        instructionText=params.instructionText,
        **{key: getattr(params, key) for key in _COLUMNS},
    )


def _ctx(params: NotificationParams, wake_context: dict[str, Any] | None) -> dict[str, Any]:
    ctx: dict[str, Any] = {key: getattr(params, key) for key in _COLUMNS}
    ctx.update(companyUuid=params.companyUuid, instructionText=params.instructionText, wakeContext=wake_context)
    ctx.update(params.extra)
    return ctx


async def recipient_auth(session: AsyncSession, company: str, recipient_type: str, recipient_uuid: str) -> Actor:
    if recipient_type == "user":
        return UserAuthContext(company_uuid=company, actor_uuid=recipient_uuid)
    if recipient_type == "agent":
        agent = (
            await session.execute(
                select(Agent.ownerUuid, Agent.roles, Agent.permissions).where(
                    Agent.companyUuid == company, Agent.uuid == recipient_uuid
                )
            )
        ).first()
        if agent is not None:
            roles = list(agent.roles or [])
            return AgentAuthContext(
                company_uuid=company,
                actor_uuid=recipient_uuid,
                agent_name="",
                owner_uuid=agent.ownerUuid,
                roles=roles,
                permissions=compute_effective_permissions(roles, list(agent.permissions or [])),
            )
    raise ProjectAccessDeniedError("Notification recipient not found")


async def recipient_unread_count(session: AsyncSession, company: str, recipient_type: str, recipient_uuid: str) -> int:
    auth = await recipient_auth(session, company, recipient_type, recipient_uuid)
    return await _count_unread(session, await recipient_where(session, auth))


async def _allowed(session: AsyncSession, requested: Sequence[NotificationParams]) -> list[NotificationParams]:
    """Drop notifications whose recipient cannot see the (private) project, preserving order."""
    groups: dict[tuple[str, str], list[NotificationParams]] = {}
    for params in requested:
        if params.projectUuid:
            groups.setdefault((params.companyUuid, params.projectUuid), []).append(params)
    if not groups:
        return list(requested)
    kept: set[int] = set()
    for (company, project), group in groups.items():
        for params in await filter_recipients_by_project_access(
            session, company, project, group, lambda p: (p.recipientType, p.recipientUuid)
        ):
            kept.add(id(params))
    return [p for p in requested if not p.projectUuid or id(p) in kept]


def _event(
    notification_uuid: str, params: NotificationParams, wake: dict[str, Any], unread: int, **flags: Any
) -> dict[str, Any]:
    turn, wake_context = wake.get("turn"), wake.get("wakeContext")
    return {
        "type": "new_notification",
        "notificationUuid": notification_uuid,
        **({"sessionId": wake.get("sessionId")} if turn else {}),
        **flags,
        **({"turnUuid": turn["uuid"], "wakeContext": wake_context} if turn and wake_context else {}),
        "unreadCount": unread,
        "action": params.action,
        "actorName": params.actorName,
        "entityTitle": params.entityTitle,
        "entityType": params.entityType,
        "entityUuid": params.entityUuid,
        "projectUuid": params.projectUuid,
        "targetConnectionUuid": wake.get("targetConnectionUuid"),
        "runtimeCwd": wake.get("runtimeCwd"),
        "suppressWake": wake.get("suppressWake", False),
    }


async def _reload(session: AsyncSession, uuids: list[str]) -> list[Notification]:
    stmt = select(Notification).where(Notification.uuid.in_(uuids)).execution_options(populate_existing=True)
    by_uuid = {n.uuid: n for n in (await session.execute(stmt)).scalars().all()}
    return [by_uuid[u] for u in uuids]


async def create_returning_turn(session: AsyncSession, params: NotificationParams) -> dict[str, Any]:
    """Persist one notification and wake its agent recipient: `{notification, turn}`."""
    if params.projectUuid and not await _allowed(session, [params]):
        raise ProjectAccessDeniedError("Notification recipient cannot access this project")
    row = _row(params)
    session.add(row)
    await session.commit()
    notification_uuid = row.uuid
    snapshot = (await _reload(session, [notification_uuid]))[0]
    wake_context = create_wake_context(snapshot)
    unread = await recipient_unread_count(session, params.companyUuid, params.recipientType, params.recipientUuid)
    wake = await notification_turn.create_turn_and_resolve_target(session, _ctx(params, wake_context))
    event_bus.emit(
        f"notification:{params.recipientType}:{params.recipientUuid}",
        _event(notification_uuid, params, wake, unread),
    )
    formatted = (await format_notifications(session, await _reload(session, [notification_uuid])))[0]
    return {"notification": formatted, "turn": wake.get("turn")}


async def create(session: AsyncSession, params: NotificationParams) -> dict[str, Any]:
    return (await create_returning_turn(session, params))["notification"]  # type: ignore[no-any-return]


async def create_batch_with_turns(
    session: AsyncSession, requested: Sequence[NotificationParams]
) -> list[dict[str, Any]]:
    """Persist many notifications; one `new_notification` per recipient (later ones only when they carry a wake)."""
    notifications = await _allowed(session, requested)
    if not notifications:
        return []
    rows = [_row(p) for p in notifications]
    session.add_all(rows)
    await session.commit()
    uuids = [r.uuid for r in rows]
    snapshots = await _reload(session, uuids)
    contexts = [create_wake_context(n) for n in snapshots]
    wakes = [
        await notification_turn.create_turn_and_resolve_target(session, _ctx(p, contexts[i]))
        for i, p in enumerate(notifications)
    ]
    emitted: set[str] = set()
    for i, params in enumerate(notifications):
        unread = await recipient_unread_count(session, params.companyUuid, params.recipientType, params.recipientUuid)
        wake = wakes[i]
        key = f"{params.companyUuid}:{params.recipientType}:{params.recipientUuid}"
        recovery_only = key in emitted
        if recovery_only and not (wake.get("turn") and wake.get("wakeContext")):
            continue
        emitted.add(key)
        flags = {"wakeRecoveryOnly": True} if recovery_only else {}
        event_bus.emit(
            f"notification:{params.recipientType}:{params.recipientUuid}",
            _event(uuids[i], params, wake, unread, **flags),
        )
    formatted = await format_notifications(session, await _reload(session, uuids))
    return [
        {
            "notification": n,
            "turnUuid": wakes[i]["turn"]["uuid"] if wakes[i].get("turn") else None,
            "sessionId": wakes[i].get("sessionId") if wakes[i].get("turn") else None,
        }
        for i, n in enumerate(formatted)
    ]


async def create_batch(session: AsyncSession, requested: Sequence[NotificationParams]) -> list[dict[str, Any]]:
    return [entry["notification"] for entry in await create_batch_with_turns(session, requested)]
