"""Assignment eligibility. Port of assertAssigneeProjectAccess / resolveLiveAssignee (src/services/task.service.ts).

A new assignment is allowed only when the ASSIGNEE (not the caller) has `editor` access to the project: users by
membership (and they must be active, not removed), agents via their owner, `agent_instance` via its agent.
"""

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError
from app.core.response import ErrorCode
from app.models.schema import Agent, AgentInstance, User
from app.services.project_access import can_actor_access_project

ASSIGNEE_ACCESS_DENIED_MESSAGE = "Assignee does not have access to this project"


def assignee_access_error(message: str = ASSIGNEE_ACCESS_DENIED_MESSAGE, details: object = None) -> ApiError:
    return ApiError(ErrorCode.FORBIDDEN, message, 403, details)


@dataclass(frozen=True)
class LiveAssignee:
    type: str  # "user" | "agent"
    uuid: str
    name: str | None


async def resolve_live_assignee(
    session: AsyncSession, company_uuid: str, assignee_type: str, assignee_uuid: str
) -> LiveAssignee | None:
    """The actor behind a stored assignee (`agent_instance` -> its agent), or None when it is dangling."""
    if assignee_type == "user":
        row = (
            await session.execute(select(User.name).where(User.uuid == assignee_uuid, User.companyUuid == company_uuid))
        ).first()
        return LiveAssignee("user", assignee_uuid, row.name) if row else None
    agent_uuid = assignee_uuid
    if assignee_type == "agent_instance":
        found = (
            await session.execute(
                select(AgentInstance.agentUuid).where(
                    AgentInstance.uuid == assignee_uuid, AgentInstance.companyUuid == company_uuid
                )
            )
        ).scalar_one_or_none()
        if found is None:
            return None
        agent_uuid = found
    elif assignee_type != "agent":
        return None
    agent = (
        await session.execute(select(Agent.name).where(Agent.uuid == agent_uuid, Agent.companyUuid == company_uuid))
    ).first()
    return LiveAssignee("agent", agent_uuid, agent.name) if agent else None


async def assert_assignee_project_access(
    session: AsyncSession, company_uuid: str, assignee_type: str, assignee_uuid: str, project_uuid: str
) -> None:
    if assignee_type == "user":
        # a public project's editor floor is not proof that this is a live user
        active = (
            await session.execute(
                select(User.uuid).where(
                    User.uuid == assignee_uuid,
                    User.companyUuid == company_uuid,
                    User.status == "active",
                    User.deletedAt.is_(None),
                )
            )
        ).first()
        if active is None:
            raise assignee_access_error()
    actor_type, actor_uuid = assignee_type, assignee_uuid
    if assignee_type == "agent_instance":
        agent_uuid = (
            await session.execute(
                select(AgentInstance.agentUuid).where(
                    AgentInstance.uuid == assignee_uuid, AgentInstance.companyUuid == company_uuid
                )
            )
        ).scalar_one_or_none()
        if agent_uuid is None:
            raise assignee_access_error()
        actor_type, actor_uuid = "agent", agent_uuid
    if not await can_actor_access_project(session, company_uuid, actor_type, actor_uuid, project_uuid, "editor"):
        raise assignee_access_error()
