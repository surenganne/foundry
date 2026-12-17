"""Actor identity batch resolution. Port of batchResolveActorIdentities (src/lib/uuid-resolver.ts)."""

import datetime
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from sqlalchemy import ColumnElement, and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.context import AgentAuthContext, UserAuthContext
from app.core.response import to_iso
from app.models.schema import Agent, AgentInstance, User


@dataclass(frozen=True)
class ActorIdentity:
    type: str
    uuid: str
    name: str
    avatar_seed: str | None = None


async def batch_resolve_actor_identities(
    session: AsyncSession, company_uuid: str, actors: Iterable[tuple[str, str]]
) -> dict[str, ActorIdentity]:
    """Map `"<type>:<uuid>"` -> identity. Unknown actors are simply absent (callers default to "Unknown")."""
    pairs = list(actors)

    def uuids(kind: str) -> list[str]:
        return sorted({u for t, u in pairs if t == kind})

    out: dict[str, ActorIdentity] = {}
    if user_ids := uuids("user"):
        for u in (
            await session.execute(
                select(User.uuid, User.name, User.email, User.avatarSeed).where(
                    User.companyUuid == company_uuid, User.uuid.in_(user_ids)
                )
            )
        ).all():
            out[f"user:{u.uuid}"] = ActorIdentity("user", u.uuid, u.name or u.email or "Unknown", u.avatarSeed)
    if agent_ids := uuids("agent"):
        for a in (
            await session.execute(
                select(Agent.uuid, Agent.name).where(Agent.companyUuid == company_uuid, Agent.uuid.in_(agent_ids))
            )
        ).all():
            out[f"agent:{a.uuid}"] = ActorIdentity("agent", a.uuid, a.name)
    if inst_ids := uuids("agent_instance"):
        for i in (
            await session.execute(
                select(AgentInstance.uuid, Agent.name)
                .join(Agent, Agent.uuid == AgentInstance.agentUuid)
                .where(AgentInstance.companyUuid == company_uuid, AgentInstance.uuid.in_(inst_ids))
            )
        ).all():
            out[f"agent_instance:{i.uuid}"] = ActorIdentity("agent_instance", i.uuid, i.name)
    for uid in uuids("super_admin"):
        out[f"super_admin:{uid}"] = ActorIdentity("super_admin", uid, "Admin")
    return out


def identity_json(i: ActorIdentity) -> dict[str, Any]:
    """Legacy payload shape: only user identities carry `avatarSeed` (possibly null)."""
    out: dict[str, Any] = {"type": i.type, "uuid": i.uuid, "name": i.name}
    if i.type == "user":
        out["avatarSeed"] = i.avatar_seed
    return out


async def _identity(
    session: AsyncSession,
    company_uuid: str,
    kind: str,
    uuid: str,
    identities: Mapping[str, ActorIdentity] | None,
) -> ActorIdentity | None:
    if identities is not None:
        return identities.get(f"{kind}:{uuid}")
    return (await batch_resolve_actor_identities(session, company_uuid, [(kind, uuid)])).get(f"{kind}:{uuid}")


async def format_created_by(
    session: AsyncSession,
    company_uuid: str,
    created_by_uuid: str,
    creator_type: str | None = None,
    identities: Mapping[str, ActorIdentity] | None = None,
) -> dict[str, Any] | None:
    """formatCreatedBy: explicit type wins; otherwise try user, then agent."""
    kinds = [creator_type] if creator_type else ["user", "agent"]
    for kind in kinds:
        if found := await _identity(session, company_uuid, kind, created_by_uuid, identities):
            return identity_json(found)
    return None


async def format_created_by_unscoped(
    session: AsyncSession, created_by_uuid: str, creator_type: str | None = None
) -> dict[str, Any] | None:
    """formatCreatedBy without a company (documents, references): no tenant filter, no avatarSeed. Untyped: user
    first, then agent. Typed (getActorName): a missing user is still named "Unknown", a missing agent is None."""
    if creator_type == "user":
        row = (await session.execute(select(User.name, User.email).where(User.uuid == created_by_uuid))).first()
        name = (row.name or row.email) if row else None
        return {"type": "user", "uuid": created_by_uuid, "name": name or "Unknown"}
    if creator_type == "agent":
        agent = (await session.execute(select(Agent.name).where(Agent.uuid == created_by_uuid))).scalar_one_or_none()
        return {"type": "agent", "uuid": created_by_uuid, "name": agent} if agent else None
    user = (await session.execute(select(User.name, User.email).where(User.uuid == created_by_uuid))).first()
    if user:
        return {"type": "user", "uuid": created_by_uuid, "name": user.name or user.email or "Unknown"}
    agent_name = (await session.execute(select(Agent.name).where(Agent.uuid == created_by_uuid))).scalar_one_or_none()
    return {"type": "agent", "uuid": created_by_uuid, "name": agent_name} if agent_name is not None else None


async def format_review(
    session: AsyncSession,
    company_uuid: str,
    reviewed_by_uuid: str | None,
    review_note: str | None,
    reviewed_at: datetime.datetime | None,
    identities: Mapping[str, ActorIdentity] | None = None,
) -> dict[str, Any] | None:
    """formatReview: the reviewer is a user (unless it resolves to "Unknown") or else an agent."""
    if not reviewed_by_uuid:
        return None
    found = await _identity(session, company_uuid, "user", reviewed_by_uuid, identities)
    if not found or found.name == "Unknown":
        found = await _identity(session, company_uuid, "agent", reviewed_by_uuid, identities)
    if not found:
        return None
    return {
        "reviewedBy": identity_json(found),
        "reviewNote": review_note,
        "reviewedAt": to_iso(reviewed_at) if reviewed_at else None,
    }


async def resolve_assignment_actor(
    session: AsyncSession,
    company_uuid: str,
    assigned_by_type: str | None,
    assigned_by_uuid: str | None,
    identities: Mapping[str, ActorIdentity] | None = None,
) -> dict[str, Any] | None:
    """resolveAssignmentActor: legacy rows have no type, so user is tried first and then agent."""
    if not assigned_by_uuid:
        return None
    if assigned_by_type in ("user", None):
        user = await _identity(session, company_uuid, "user", assigned_by_uuid, identities)
        if user:
            return identity_json(user)
        if assigned_by_type == "user":
            return None
    if assigned_by_type in ("agent", None):
        agent = await _identity(session, company_uuid, "agent", assigned_by_uuid, identities)
        if agent:
            return {"type": "agent", "uuid": agent.uuid, "name": agent.name}
    return None


async def format_assignee_complete(
    session: AsyncSession,
    company_uuid: str,
    assignee_type: str | None,
    assignee_uuid: str | None,
    assigned_at: datetime.datetime | None,
    assigned_by_uuid: str | None,
    assigned_by_type: str | None = None,
    identities: Mapping[str, ActorIdentity] | None = None,
) -> dict[str, Any] | None:
    """formatAssigneeComplete: identity + assignedAt + assignedBy (+ pinned instance for agent_instance)."""
    if not assignee_type or not assignee_uuid:
        return None
    identity = await _identity(session, company_uuid, assignee_type, assignee_uuid, identities)
    if identity is None:
        return None
    instance = None
    if assignee_type == "agent_instance":
        instance = (
            await session.execute(
                select(AgentInstance.agentUuid, AgentInstance.host, AgentInstance.cwd).where(
                    AgentInstance.uuid == assignee_uuid
                )
            )
        ).first()
    out = identity_json(identity) | {
        "assignedAt": to_iso(assigned_at) if assigned_at else None,
        "assignedBy": await resolve_assignment_actor(
            session, company_uuid, assigned_by_type, assigned_by_uuid, identities
        ),
    }
    if instance:
        out["instance"] = {"agentUuid": instance.agentUuid, "host": instance.host, "cwd": instance.cwd}
    return out


async def resolve_assignee_agent_uuid(
    session: AsyncSession, company_uuid: str, assignee_type: str | None, assignee_uuid: str | None
) -> str | None:
    """Canonical owning AGENT uuid of an assignment (agent_instance -> its agent)."""
    if not assignee_type or not assignee_uuid:
        return None
    if assignee_type == "agent":
        return assignee_uuid
    if assignee_type == "agent_instance":
        return (
            await session.execute(
                select(AgentInstance.agentUuid).where(
                    AgentInstance.uuid == assignee_uuid, AgentInstance.companyUuid == company_uuid
                )
            )
        ).scalar_one_or_none()
    return None


async def is_assignment_owned_by_actor(
    session: AsyncSession,
    auth: UserAuthContext | AgentAuthContext,
    assignee_type: str | None,
    assignee_uuid: str | None,
) -> bool:
    """isAssignmentOwnedByActor: agent / owned instance / owner-as-assignee user arms."""
    if not assignee_type or not assignee_uuid:
        return False
    if assignee_type == "agent":
        return assignee_uuid == auth.actor_uuid
    if assignee_type == "agent_instance":
        agent = await resolve_assignee_agent_uuid(session, auth.company_uuid, assignee_type, assignee_uuid)
        return agent is not None and agent == auth.actor_uuid
    if assignee_type == "user":
        owner = auth.owner_uuid if isinstance(auth, AgentAuthContext) else None
        return bool(owner) and assignee_uuid == owner
    return False


async def assignee_match(
    session: AsyncSession, auth: UserAuthContext | AgentAuthContext, model: Any
) -> ColumnElement[bool]:
    """buildAssigneeMatch as one OR clause over `model.assigneeType/assigneeUuid` (Idea or Task).

    Agent: itself, its owner (owner-as-assignee) and any of its AgentInstances; user: itself.
    """
    if not isinstance(auth, AgentAuthContext):
        return and_(model.assigneeType == "user", model.assigneeUuid == auth.actor_uuid)
    arms: list[ColumnElement[bool]] = [and_(model.assigneeType == "agent", model.assigneeUuid == auth.actor_uuid)]
    if auth.owner_uuid:
        arms.append(and_(model.assigneeType == "user", model.assigneeUuid == auth.owner_uuid))
    instances = (
        (
            await session.execute(
                select(AgentInstance.uuid).where(
                    AgentInstance.companyUuid == auth.company_uuid, AgentInstance.agentUuid == auth.actor_uuid
                )
            )
        )
        .scalars()
        .all()
    )
    if instances:  # an empty IN matches nothing; omit the dead arm like legacy
        arms.append(and_(model.assigneeType == "agent_instance", model.assigneeUuid.in_(instances)))
    return or_(*arms)


async def get_actor_name(session: AsyncSession, actor_type: str, actor_uuid: str) -> str | None:
    """Display name of an actor (legacy getActorName): Admin / user name or email / agent name."""
    if actor_type == "super_admin":
        return "Admin"
    if actor_type == "user":
        row = (await session.execute(select(User.name, User.email).where(User.uuid == actor_uuid))).first()
        return (row.name or row.email or "Unknown") if row else None
    if actor_type == "agent_instance":
        actor_uuid = (
            await session.execute(select(AgentInstance.agentUuid).where(AgentInstance.uuid == actor_uuid))
        ).scalar_one_or_none() or ""
    if actor_type in ("agent", "agent_instance"):
        return (await session.execute(select(Agent.name).where(Agent.uuid == actor_uuid))).scalar_one_or_none()
    return None
