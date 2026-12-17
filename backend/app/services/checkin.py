"""Agent check-in payload. Port of src/services/checkin.service.ts.

Callers: app/mcp/tools.py (foundry_checkin). Touches Agent.lastActiveAt (committed), reads the owner User row, the idea
tracker, the project teams of the owner and the unread notifications (the latest 5 are marked read). Returns the legacy
`CheckinResponse` dict. Not ported: the `agent_checkin` presence event to the owner's notification stream.
"""

import datetime
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.context import AgentAuthContext
from app.auth.permissions import ACTIONS, compute_effective_permissions, is_valid_permission
from app.core.errors import ApiError
from app.core.response import to_iso
from app.models.schema import Agent, User
from app.services import notifications
from app.services.idea_tracker import build_active_project_distribution
from app.services.project_agent_team import get_project_agent_team


def group_permissions_by_resource(permissions: list[str]) -> dict[str, list[str]]:
    grouped: dict[str, list[str]] = {}
    for p in permissions:
        if is_valid_permission(p):
            resource, action = p.split(":")
            grouped.setdefault(resource, []).append(action)
    for actions in grouped.values():
        actions.sort(key=ACTIONS.index)
    return {r: grouped[r] for r in grouped}  # insertion order = first seen, like the legacy object


async def _notification_summary(session: AsyncSession, auth: AgentAuthContext) -> dict[str, Any]:
    listed = await notifications.list_notifications(session, auth, None, True, 0, 5)
    recent = [
        {"uuid": n["uuid"], "action": n["action"], "entity": n["entityType"], "title": n["entityTitle"],
         "actor": n["actorName"], "at": n["createdAt"]}
        for n in listed["notifications"]
    ]  # fmt: skip
    marked = 0
    for n in recent:
        try:
            await notifications.mark_read(session, auth, n["uuid"])
            marked += 1
        except ApiError:
            pass
    return {"unread": max(0, listed["unreadCount"] - marked), "recent": recent}


async def build_checkin_response(
    session: AsyncSession, auth: AgentAuthContext, project_uuids: list[str] | None = None
) -> dict[str, Any]:
    now = datetime.datetime.now(datetime.UTC).replace(tzinfo=None)
    await session.execute(update(Agent).where(Agent.uuid == auth.actor_uuid).values(lastActiveAt=now))
    await session.commit()
    agent = (await session.execute(select(Agent).where(Agent.uuid == auth.actor_uuid))).scalar_one()
    effective = compute_effective_permissions(agent.roles, agent.permissions)
    owner = (
        (await session.execute(select(User).where(User.uuid == agent.ownerUuid))).scalar_one_or_none()
        if agent.ownerUuid
        else None
    )
    active = await build_active_project_distribution(session, auth, project_uuids)
    summary = await _notification_summary(session, auth)
    teams: dict[str, Any] = {}
    if agent.ownerUuid and "project:read" in effective:
        team_auth = AgentAuthContext(
            auth.company_uuid, auth.actor_uuid, auth.agent_name, auth.roles, auth.permissions, agent.ownerUuid
        )
        for project_uuid in dict.fromkeys([*active, *(project_uuids or [])]):
            try:
                teams[project_uuid] = await get_project_agent_team(session, team_auth, project_uuid)
            except ApiError as exc:
                if exc.status != 404:
                    raise
    return {
        "checkinTime": to_iso(now),
        "agent": {
            "uuid": agent.uuid,
            "name": agent.name,
            "permissions": group_permissions_by_resource(effective),
            "persona": agent.persona,
            "systemPrompt": agent.systemPrompt,
            "owner": {"uuid": owner.uuid, "name": owner.name, "email": owner.email} if owner else None,
        },
        "activeProjects": active,
        "projectTeams": teams,
        "notifications": summary,
    }
