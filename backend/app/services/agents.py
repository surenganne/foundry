"""Agents and their API keys. Port of src/services/agent.service.ts (+ agent-assignment-release.service.ts).

Callers: app/api/agents.py (/api/agents...) and app/api/api_keys.py (/api/api-keys...). Data: Agent, ApiKey,
AgentInstance, AgentSession, Task, Idea rows; deleting an agent cascades by hand (the schema has no foreign keys) over
keys, instances, sessions + check-ins, team membership, daemon rows and cwd preferences. Plaintext API keys are returned
once, at creation, and are never stored or logged: only the SHA-256 hash and a display prefix are persisted.
"""

import datetime
from collections.abc import Callable
from typing import Any

from sqlalchemy import ColumnElement, and_, delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.api_key import generate_api_key
from app.auth.permissions import compute_effective_permissions
from app.core.event_bus import event_bus
from app.core.events import publish_account_access_changed
from app.core.response import to_iso
from app.models.hooks import utcnow_ms
from app.models.schema import (
    Agent,
    AgentInstance,
    AgentSession,
    AgentTeamMember,
    ApiKey,
    DaemonConnection,
    DaemonDirectoryRequest,
    DaemonExecution,
    DaemonSession,
    DaemonSessionTurn,
    Idea,
    ProjectAgentCwdPreference,
    SessionTaskCheckin,
    Task,
)
from app.services.activity import ActivityParams, create_activity_in_tx
from app.services.idea_status import get_ideas_with_derived_status
from app.services.ideas import normalize_idea_status

RELEASABLE_TASK_STATUSES = ("assigned", "in_progress")
_CLEARED_ASSIGNMENT: dict[str, Any] = {
    "assigneeType": None,
    "assigneeUuid": None,
    "cwdSource": None,
    "cwdHost": None,
    "runtimeCwd": None,
    "assignedAt": None,
    "assignedByType": None,
    "assignedByUuid": None,
}


def _iso(value: datetime.datetime | None) -> str | None:
    return to_iso(value) if value else None


def agent_json(a: Agent, **extra: Any) -> dict[str, Any]:
    out: dict[str, Any] = {
        "uuid": a.uuid,
        "name": a.name,
        "roles": a.roles,
        "permissions": a.permissions,
        "effectivePermissions": compute_effective_permissions(a.roles, a.permissions),
        "persona": a.persona,
    }
    return out | extra


async def get_agent_row(session: AsyncSession, company_uuid: str, uuid: str) -> Agent | None:
    return (
        await session.execute(select(Agent).where(Agent.uuid == uuid, Agent.companyUuid == company_uuid))
    ).scalar_one_or_none()


async def list_agents(
    session: AsyncSession, company_uuid: str, skip: int, take: int
) -> tuple[list[dict[str, Any]], int]:
    total = (
        await session.execute(select(func.count()).select_from(Agent).where(Agent.companyUuid == company_uuid))
    ).scalar_one()
    rows = (
        (
            await session.execute(
                select(Agent)
                .where(Agent.companyUuid == company_uuid)
                .order_by(Agent.createdAt.desc(), Agent.id.desc())
                .offset(skip)
                .limit(take)
            )
        )
        .scalars()
        .all()
    )
    counts: dict[str, int] = {}
    if rows:
        counts = dict(
            (
                await session.execute(
                    select(ApiKey.agentUuid, func.count())
                    .where(ApiKey.agentUuid.in_([a.uuid for a in rows]))
                    .group_by(ApiKey.agentUuid)
                )
            ).all()
        )
    data = [
        agent_json(
            a,
            ownerUuid=a.ownerUuid,
            lastActiveAt=_iso(a.lastActiveAt),
            apiKeyCount=counts.get(a.uuid, 0),
            createdAt=to_iso(a.createdAt),
        )
        for a in rows
    ]
    return data, total


async def create_agent(
    session: AsyncSession,
    *,
    company_uuid: str,
    name: str,
    roles: list[str],
    permissions: list[str],
    persona: str | None,
    system_prompt: str | None,
    owner_uuid: str,
) -> dict[str, Any]:
    row = Agent(
        companyUuid=company_uuid,
        name=name,
        roles=roles,
        permissions=permissions,
        persona=persona,
        systemPrompt=system_prompt,
        ownerUuid=owner_uuid,
    )
    session.add(row)
    await session.commit()
    await session.refresh(row)
    return agent_json(
        row,
        systemPrompt=row.systemPrompt,
        ownerUuid=row.ownerUuid,
        lastActiveAt=None,
        apiKeyCount=0,
        createdAt=to_iso(row.createdAt),
    )


async def get_agent_detail(session: AsyncSession, row: Agent) -> dict[str, Any]:
    keys = (
        (
            await session.execute(
                select(ApiKey).where(ApiKey.agentUuid == row.uuid, ApiKey.revokedAt.is_(None)).order_by(ApiKey.id)
            )
        )
        .scalars()
        .all()
    )
    return agent_json(
        row,
        systemPrompt=row.systemPrompt,
        ownerUuid=row.ownerUuid,
        lastActiveAt=_iso(row.lastActiveAt),
        apiKeys=[
            {
                "uuid": k.uuid,
                "prefix": k.keyPrefix,
                "name": k.name,
                "lastUsed": _iso(k.lastUsed),
                "expiresAt": _iso(k.expiresAt),
                "createdAt": to_iso(k.createdAt),
            }
            for k in keys
        ],
        createdAt=to_iso(row.createdAt),
    )


async def update_agent(
    session: AsyncSession, row: Agent, changes: dict[str, Any], sync_key_names: bool = False
) -> dict[str, Any]:
    for key, value in changes.items():
        setattr(row, key, value)
    if sync_key_names and "name" in changes:  # updateAgentAction keeps the active keys' display names in step
        await session.execute(
            update(ApiKey).where(ApiKey.agentUuid == row.uuid, ApiKey.revokedAt.is_(None)).values(name=changes["name"])
        )
    await session.commit()
    await session.refresh(row)
    if "roles" in changes or "permissions" in changes:
        publish_account_access_changed(row.companyUuid, agent_uuid=row.uuid)
    return agent_json(
        row,
        systemPrompt=row.systemPrompt,
        ownerUuid=row.ownerUuid,
        lastActiveAt=_iso(row.lastActiveAt),
        createdAt=to_iso(row.createdAt),
    )


# ===== Delete (with release of unfinished work) =====


def _assignee_match(model: Any, agent_uuid: str, instance_uuids: list[str]) -> ColumnElement[bool]:
    arms = [and_(model.assigneeType == "agent", model.assigneeUuid == agent_uuid)]
    if instance_uuids:  # an empty IN matches nothing; the arm is omitted like legacy
        arms.append(and_(model.assigneeType == "agent_instance", model.assigneeUuid.in_(instance_uuids)))
    return or_(*arms)


async def release_agent_assignments(
    session: AsyncSession, company_uuid: str, agent_uuid: str, actor_uuid: str
) -> tuple[list[str], list[str], Callable[[], None]]:
    """Return unfinished tasks to open and non-done ideas to unassigned inside the caller's transaction.

    Finished work (to_verify / done / closed tasks, ideas whose derived status is done) keeps its assignee. Every write
    re-checks the assignee so a concurrent claim is left alone; only rows actually updated count as released.
    """
    instance_uuids = list(
        (
            await session.execute(
                select(AgentInstance.uuid).where(
                    AgentInstance.companyUuid == company_uuid, AgentInstance.agentUuid == agent_uuid
                )
            )
        )
        .scalars()
        .all()
    )
    task_match = _assignee_match(Task, agent_uuid, instance_uuids)
    idea_match = _assignee_match(Idea, agent_uuid, instance_uuids)
    task_candidates = (
        await session.execute(
            select(Task.uuid, Task.projectUuid).where(
                Task.companyUuid == company_uuid, Task.status.in_(RELEASABLE_TASK_STATUSES), task_match
            )
        )
    ).all()
    ideas = (
        await session.execute(
            select(Idea.uuid, Idea.projectUuid, Idea.status).where(Idea.companyUuid == company_uuid, idea_match)
        )
    ).all()
    derived: dict[str, str] = {}  # computed before any idea write so "done" reflects the pre-release state
    for project_uuid in sorted({i.projectUuid for i in ideas}):
        for entry in await get_ideas_with_derived_status(session, company_uuid, project_uuid):
            derived[entry["uuid"]] = entry["derivedStatus"]

    released: list[tuple[str, str, str]] = []
    for t in task_candidates:
        result = await session.execute(
            update(Task)
            .where(
                Task.companyUuid == company_uuid,
                Task.uuid == t.uuid,
                Task.status.in_(RELEASABLE_TASK_STATUSES),
                task_match,
            )
            .values(status="open", **_CLEARED_ASSIGNMENT, updatedAt=utcnow_ms())
        )
        if result.rowcount:  # type: ignore[attr-defined]
            released.append(("task", t.uuid, t.projectUuid))
    for i in ideas:
        if derived.get(i.uuid) == "done":
            continue
        values: dict[str, Any] = dict(_CLEARED_ASSIGNMENT)
        if normalize_idea_status(i.status) != "elaborated":
            values |= {"status": "open", "elaborationDepth": None, "elaborationStatus": None}
        result = await session.execute(
            update(Idea)
            .where(Idea.companyUuid == company_uuid, Idea.uuid == i.uuid, Idea.status == i.status, idea_match)
            .values(**values, updatedAt=utcnow_ms())
        )
        if result.rowcount:  # type: ignore[attr-defined]
            released.append(("idea", i.uuid, i.projectUuid))

    publishers: list[Callable[[], None]] = []
    for target_type, target_uuid, project_uuid in released:
        _, publish = await create_activity_in_tx(
            session,
            ActivityParams(company_uuid, project_uuid, target_type, target_uuid, "user", actor_uuid, "released"),
        )
        publishers.append(publish)

    def publish_all() -> None:
        for target_type, target_uuid, project_uuid in released:
            event_bus.emit_change(
                {"companyUuid": company_uuid, "projectUuid": project_uuid, "entityType": target_type}
                | {"entityUuid": target_uuid, "action": "updated"}
            )
        for publish in publishers:
            publish()

    return (
        [u for kind, u, _ in released if kind == "task"],
        [u for kind, u, _ in released if kind == "idea"],
        publish_all,
    )


async def delete_agent(session: AsyncSession, company_uuid: str, agent_uuid: str, actor_uuid: str) -> bool:
    """Release unfinished assignments, then delete the agent and everything that cascades from it. False if absent."""
    agent = await get_agent_row(session, company_uuid, agent_uuid)
    if agent is None:
        return False
    _, _, publish = await release_agent_assignments(session, company_uuid, agent.uuid, actor_uuid)
    sessions = select(AgentSession.uuid).where(AgentSession.agentUuid == agent.uuid)
    daemon_sessions = select(DaemonSession.uuid).where(DaemonSession.agentUuid == agent.uuid)
    await session.execute(delete(SessionTaskCheckin).where(SessionTaskCheckin.sessionUuid.in_(sessions)))
    await session.execute(delete(DaemonSessionTurn).where(DaemonSessionTurn.sessionUuid.in_(daemon_sessions)))
    for model in (
        AgentSession,
        AgentTeamMember,
        ApiKey,
        AgentInstance,
        DaemonConnection,
        DaemonDirectoryRequest,
        DaemonExecution,
        DaemonSession,
        ProjectAgentCwdPreference,
    ):
        await session.execute(delete(model).where(model.agentUuid == agent.uuid))
    await session.delete(agent)
    await session.commit()
    publish_account_access_changed(company_uuid, agent_uuid=agent_uuid)
    publish()
    return True


# ===== API keys =====


async def list_api_keys(
    session: AsyncSession, company_uuid: str, skip: int, take: int
) -> tuple[list[dict[str, Any]], int]:
    where = [ApiKey.companyUuid == company_uuid, ApiKey.revokedAt.is_(None)]
    total = (await session.execute(select(func.count()).select_from(ApiKey).where(*where))).scalar_one()
    rows = (
        await session.execute(
            select(ApiKey, Agent.uuid, Agent.name, Agent.roles)
            .join(Agent, Agent.uuid == ApiKey.agentUuid)
            .where(*where)
            .order_by(ApiKey.createdAt.desc(), ApiKey.id.desc())
            .offset(skip)
            .limit(take)
        )
    ).all()
    data = [
        {
            "uuid": k.uuid,
            "prefix": k.keyPrefix,
            "name": k.name,
            "agent": {"uuid": a_uuid, "name": a_name, "roles": a_roles},
            "lastUsed": _iso(k.lastUsed),
            "expiresAt": _iso(k.expiresAt),
            "createdAt": to_iso(k.createdAt),
        }
        for k, a_uuid, a_name, a_roles in rows
    ]
    return data, total


async def create_api_key(
    session: AsyncSession, company_uuid: str, agent: Agent, name: str | None, expires_at: datetime.datetime | None
) -> dict[str, Any]:
    key, key_hash, prefix = generate_api_key()
    row = ApiKey(
        companyUuid=company_uuid,
        agentUuid=agent.uuid,
        keyHash=key_hash,
        keyPrefix=prefix,
        name=name,
        expiresAt=expires_at,
    )
    session.add(row)
    await session.commit()
    await session.refresh(row)
    return {
        "uuid": row.uuid,
        "key": key,  # the only time the plaintext is visible
        "prefix": row.keyPrefix,
        "name": row.name,
        "agent": {"uuid": agent.uuid, "name": agent.name, "roles": agent.roles},
        "lastUsed": None,
        "expiresAt": _iso(row.expiresAt),
        "createdAt": to_iso(row.createdAt),
    }


async def get_api_key_row(session: AsyncSession, company_uuid: str, uuid: str) -> ApiKey | None:
    return (
        await session.execute(select(ApiKey).where(ApiKey.uuid == uuid, ApiKey.companyUuid == company_uuid))
    ).scalar_one_or_none()


async def revoke_api_key(session: AsyncSession, row: ApiKey) -> None:
    row.revokedAt = utcnow_ms()
    await session.commit()
    publish_account_access_changed(row.companyUuid, key_uuid=row.uuid)


async def list_owned_api_keys(session: AsyncSession, company_uuid: str, owner_uuid: str) -> list[dict[str, Any]]:
    """Settings page: the caller's own active keys with their agent's roles, permissions and persona (first 100)."""
    stmt = (
        select(ApiKey, Agent)
        .join(Agent, Agent.uuid == ApiKey.agentUuid)
        .where(ApiKey.companyUuid == company_uuid, ApiKey.revokedAt.is_(None), Agent.ownerUuid == owner_uuid)
        .order_by(ApiKey.createdAt.desc(), ApiKey.id.desc())
        .limit(100)
    )
    return [
        {
            "uuid": k.uuid,
            "keyPrefix": k.keyPrefix,
            "name": a.name or k.name,
            "lastUsed": None,
            "expiresAt": _iso(k.expiresAt),
            "createdAt": to_iso(k.createdAt),
            "roles": a.roles,
            "permissions": a.permissions,
            "effectivePermissions": compute_effective_permissions(a.roles, a.permissions),
            "agentUuid": a.uuid,
            "persona": a.persona,
        }
        for k, a in (await session.execute(stmt)).all()
    ]


async def get_owned_api_key(session: AsyncSession, company_uuid: str, uuid: str, owner_uuid: str) -> ApiKey | None:
    stmt = (
        select(ApiKey)
        .join(Agent, Agent.uuid == ApiKey.agentUuid)
        .where(ApiKey.uuid == uuid, ApiKey.companyUuid == company_uuid, Agent.ownerUuid == owner_uuid)
    )
    return (await session.execute(stmt)).scalar_one_or_none()
