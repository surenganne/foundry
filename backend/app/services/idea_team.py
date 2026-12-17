"""Idea Team state. Port of the read half of src/services/idea-team.service.ts (resolveState / getIdeaTeamContext).

Callers: app/mcp/tools.py (foundry_get_idea_team_context). Reads Idea, Agent, AgentInstance, ProjectAgentTeam and
Activity rows plus the owner's project team. The write half (delegate / recommend) lives here too.
Not ported: the orchestrator lookups used by wake routing.
"""

import re
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.context import AgentAuthContext, UserAuthContext
from app.auth.permissions import compute_effective_permissions
from app.core.errors import ApiError
from app.core.response import ErrorCode
from app.models.schema import (
    Activity,
    Agent,
    AgentInstance,
    Comment,
    Document,
    Idea,
    ProjectAgentTeam,
    Proposal,
    Task,
    TaskDependency,
)
from app.services.activity import ActivityParams, create_activity
from app.services.agent_team_presets import role_eligibility
from app.services.comments import create_comment
from app.services.mentions import enrich_agent_liveness
from app.services.project_access import compute_project_access, level_at_least
from app.services.project_agent_team import get_project_agent_team

MAX_LINEAGE_DEPTH = 10
Actor = UserAuthContext | AgentAuthContext


@dataclass
class IdeaTeamState:
    idea_uuid: str
    project_uuid: str
    managed: bool = False
    active: bool = False
    reason: str | None = None
    owner_uuid: str | None = None
    orchestrator_uuid: str | None = None
    team: dict[str, Any] | None = None
    yolo: bool = False
    product_agent_uuid: str | None = None


async def _logical_agent(session: AsyncSession, company: str, type_: str | None, uuid: str | None) -> str | None:
    if not type_ or not uuid:
        return None
    if type_ == "agent":
        return uuid
    if type_ != "agent_instance":
        return None
    return await session.scalar(
        select(AgentInstance.agentUuid).where(AgentInstance.uuid == uuid, AgentInstance.companyUuid == company)
    )


async def _agent_eligible(session: AsyncSession, company: str, agent_uuid: str, project_uuid: str) -> bool:
    agent = (
        await session.execute(select(Agent).where(Agent.uuid == agent_uuid, Agent.companyUuid == company))
    ).scalar_one_or_none()
    if agent is None or "idea:write" not in compute_effective_permissions(agent.roles, agent.permissions):
        return False
    actor = AgentAuthContext(company, agent.uuid, agent.name, list(agent.roles or []), [], agent.ownerUuid)
    return level_at_least((await compute_project_access(session, actor, project_uuid)).level, "editor")


async def resolve_state(session: AsyncSession, company: str, idea_uuid: str, depth: int = 0) -> IdeaTeamState | None:
    idea = (
        await session.execute(select(Idea).where(Idea.uuid == idea_uuid, Idea.companyUuid == company))
    ).scalar_one_or_none()
    if idea is None:
        return None
    unmanaged = IdeaTeamState(idea_uuid, idea.projectUuid)
    orchestrator = await _logical_agent(session, company, idea.assigneeType, idea.assigneeUuid)
    if not orchestrator or not idea.assignedAt or not idea.assignedByUuid:
        return unmanaged
    owner = await session.scalar(
        select(Agent.ownerUuid).where(Agent.uuid == orchestrator, Agent.companyUuid == company)
    )
    if not owner:
        return unmanaged
    authorized = idea.assignedByType == "user" and idea.assignedByUuid == owner
    if not authorized and idea.assignedByType == "agent" and idea.parentUuid and depth < MAX_LINEAGE_DEPTH:
        assigner_owner = await session.scalar(
            select(Agent.ownerUuid).where(Agent.uuid == idea.assignedByUuid, Agent.companyUuid == company)
        )
        parent = await resolve_state(session, company, idea.parentUuid, depth + 1) if assigner_owner == owner else None
        authorized = bool(parent and parent.managed and parent.owner_uuid == owner)
    if not authorized:
        return unmanaged
    bound = await session.scalar(
        select(ProjectAgentTeam.createdAt).where(
            ProjectAgentTeam.companyUuid == company,
            ProjectAgentTeam.projectUuid == idea.projectUuid,
            ProjectAgentTeam.ownerUuid == owner,
        )
    )
    if bound is None or idea.assignedAt < bound:
        return unmanaged
    team = await get_project_agent_team(session, UserAuthContext(company, owner), idea.projectUuid)
    if team is None:
        return unmanaged
    eligible = await _agent_eligible(session, company, orchestrator, idea.projectUuid)
    on_idea = (Activity.companyUuid == company, Activity.targetType == "idea", Activity.targetUuid == idea_uuid)
    yolo = (
        await session.scalar(
            select(func.count())
            .select_from(Activity)
            .where(*on_idea, Activity.action == "yolo_requested", Activity.actorType == "user")
        )
        or 0
    ) > 0
    delegation = await session.scalar(
        select(Activity.value)
        .where(*on_idea, Activity.action == "product_delegated", Activity.createdAt >= idea.assignedAt)
        .order_by(Activity.createdAt.desc())
        .limit(1)
    )
    delegated = delegation.get("agentUuid") if isinstance(delegation, dict) else None
    delegate_ok = isinstance(delegated, str) and any(
        m["agentUuid"] == delegated and m["eligible"] for m in team["roles"]["product"]
    )
    return IdeaTeamState(
        idea_uuid, idea.projectUuid, True, eligible, None if eligible else "orchestrator_ineligible", owner,
        orchestrator, team, yolo, delegated if delegate_ok else None,
    )  # fmt: skip


async def readable_state(session: AsyncSession, auth: Actor, idea_uuid: str) -> IdeaTeamState:
    not_found = ApiError(ErrorCode.NOT_FOUND, "Idea not found", 404)
    project_uuid = await session.scalar(
        select(Idea.projectUuid).where(Idea.uuid == idea_uuid, Idea.companyUuid == auth.company_uuid)
    )
    if project_uuid is None or not level_at_least(
        (await compute_project_access(session, auth, project_uuid)).level, "viewer"
    ):
        raise not_found
    state = await resolve_state(session, auth.company_uuid, idea_uuid)
    if state is None:
        raise not_found
    return state


def caller_owner_uuid(auth: Actor) -> str | None:
    return auth.actor_uuid if isinstance(auth, UserAuthContext) else auth.owner_uuid


async def get_idea_team_context(session: AsyncSession, auth: Actor, idea_uuid: str) -> dict[str, Any]:
    state = await readable_state(session, auth, idea_uuid)
    orchestrator = None
    if state.orchestrator_uuid and state.managed:
        name = await session.scalar(
            select(Agent.name).where(Agent.uuid == state.orchestrator_uuid, Agent.companyUuid == auth.company_uuid)
        )
        if name is not None:
            orchestrator = {"agentUuid": state.orchestrator_uuid, "agentName": name}
    is_owner = state.managed and caller_owner_uuid(auth) == state.owner_uuid
    routing = (
        {"ownerUuid": state.owner_uuid, "productAgentUuid": state.product_agent_uuid, "roles": state.team["roles"]}
        if is_owner and state.team and state.owner_uuid
        else None
    )
    return {
        "ideaUuid": idea_uuid,
        "managed": state.managed,
        "state": "unmanaged" if not state.managed else "active" if state.active else "paused",
        "reason": state.reason,
        "orchestrator": orchestrator,
        "yolo": state.yolo,
        "routing": routing,
    }


def _forbidden(message: str) -> ApiError:
    return ApiError(ErrorCode.FORBIDDEN, message, 403)


async def proposal_source_ideas(session: AsyncSession, company: str, proposal_uuid: str) -> list[str] | None:
    """Ideas behind a proposal (following document inputs back to their proposals); None when the chain is broken."""
    ideas: dict[str, None] = {}
    visited: set[str] = set()
    pending = [proposal_uuid]
    while pending:
        uuid = pending.pop()
        if uuid in visited:
            continue
        visited.add(uuid)
        row = (
            await session.execute(
                select(Proposal.inputType, Proposal.inputUuids).where(
                    Proposal.uuid == uuid, Proposal.companyUuid == company
                )
            )
        ).first()
        inputs = row.inputUuids if row else None
        if row is None or not isinstance(inputs, list) or any(not isinstance(i, str) for i in inputs):
            return None
        if row.inputType == "idea":
            found = await session.scalar(
                select(func.count()).select_from(Idea).where(Idea.companyUuid == company, Idea.uuid.in_(inputs))
            )
            if found != len(set(inputs)):
                return None
            ideas.update(dict.fromkeys(inputs))
        elif row.inputType == "document":
            docs = (
                await session.execute(
                    select(Document.proposalUuid).where(Document.companyUuid == company, Document.uuid.in_(inputs))
                )
            ).all()
            if len(docs) != len(set(inputs)):
                return None
            pending += [d.proposalUuid for d in docs if d.proposalUuid]
        else:
            return None
    return list(ideas)


async def delegate_product(session: AsyncSession, auth: Actor, idea_uuid: str, agent_uuid: str) -> dict[str, Any]:
    state = await readable_state(session, auth, idea_uuid)
    if not state.active:
        raise _forbidden(
            f"Idea Team automation is paused ({state.reason})" if state.managed else "Idea is not Team-managed"
        )
    is_orchestrator = isinstance(auth, AgentAuthContext) and auth.actor_uuid == state.orchestrator_uuid
    is_owner = isinstance(auth, UserAuthContext) and auth.actor_uuid == state.owner_uuid
    if not (is_orchestrator or is_owner):
        raise _forbidden("Only the Idea's current assignee or its Team owner can delegate product work")
    if agent_uuid == state.orchestrator_uuid:
        raise _forbidden(
            "The orchestrator does product work itself; no delegation needed "
            "(elaborate and author the proposal directly)"
        )
    assert state.team is not None
    member = next((m for m in state.team["roles"]["product"] if m["agentUuid"] == agent_uuid and m["eligible"]), None)
    if member is None:
        raise _forbidden("Product delegate must be an eligible product member of the owner's Team")
    if state.product_agent_uuid != agent_uuid:
        company, actor_type = auth.company_uuid, "agent" if isinstance(auth, AgentAuthContext) else "user"
        await create_activity(
            session,
            ActivityParams(company, state.project_uuid, "idea", idea_uuid, actor_type, auth.actor_uuid,
                           "product_delegated", {"agentUuid": agent_uuid}),
        )  # fmt: skip
        await create_comment(
            session, company_uuid=company, target_type="idea", target_uuid=idea_uuid, author_type=actor_type,
            author_uuid=auth.actor_uuid,
            content=(
                f"@[{member['agentName']}](agent:{agent_uuid}) Product delegation: call foundry_get_idea_team_context, "
                "elaborate this Idea and author/submit its proposal. Do not claim, release or reassign the Idea, "
                "resolve elaboration, approve proposals or verify tasks."
            ),
        )  # fmt: skip
    return await get_idea_team_context(session, auth, idea_uuid)


async def _logical(session: AsyncSession, company: str, type_: str | None, uuid: str | None) -> str | None:
    return await _logical_agent(session, company, type_, uuid)


async def recommend_role(
    session: AsyncSession,
    auth: Actor,
    idea_uuid: str,
    role: str,
    task_uuid: str | None = None,
    proposal_uuid: str | None = None,
) -> dict[str, Any]:
    state = await readable_state(session, auth, idea_uuid)
    company = auth.company_uuid
    if task_uuid and proposal_uuid:
        raise ApiError(ErrorCode.VALIDATION_ERROR, "Supply at most one of taskUuid and proposalUuid", 400)

    def result(
        decision: str, reason: str, candidates: list[dict[str, Any]] | None = None, agent_uuid: str | None = None
    ) -> dict[str, Any]:
        return {"decision": decision, "reason": reason, "candidates": candidates or [], "agentUuid": agent_uuid}

    if not state.managed:
        return result("manual", "unmanaged")
    if caller_owner_uuid(auth) != state.owner_uuid:
        raise _forbidden("Private Team routing is owner-only")
    if not state.active or not state.team:
        return result("paused", state.reason or "paused")
    task = None
    if task_uuid:
        task = (
            await session.execute(
                select(Task).where(
                    Task.uuid == task_uuid, Task.companyUuid == company, Task.projectUuid == state.project_uuid
                )
            )
        ).scalar_one_or_none()
        belongs = task is not None and (
            idea_uuid in (await proposal_source_ideas(session, company, task.proposalUuid) or [])
            if task.proposalUuid
            else task.ideaUuid == idea_uuid
        )
        if not belongs:
            raise _forbidden("Task does not belong to this Idea")
    if proposal_uuid and idea_uuid not in (await proposal_source_ideas(session, company, proposal_uuid) or []):
        raise _forbidden("Proposal does not belong to this Idea")
    eligible = [m for m in state.team["roles"][role] if m["eligible"]]
    orchestrator = state.orchestrator_uuid
    if role == "review":
        online = [m for m in eligible if m["online"]]
        if not online:
            return result("recommended", "review_orchestrator_subagent_fallback", [], orchestrator)
        target_type = "task" if task_uuid else "proposal" if proposal_uuid else "idea"
        rows = (
            await session.execute(
                select(Comment.authorUuid, Comment.content)
                .where(
                    Comment.companyUuid == company, Comment.targetType == target_type,
                    Comment.targetUuid == (task_uuid or proposal_uuid or idea_uuid), Comment.authorType == "agent",
                    Comment.content.contains("VERDICT:"),
                )
                .order_by(Comment.createdAt.desc(), Comment.id.desc())
            )
        ).all()  # fmt: skip
        verdict = re.compile(r"^VERDICT: (PASS WITH NOTES|PASS|FAIL)\b", re.MULTILINE)
        previous = next((r.authorUuid for r in rows if verdict.search(r.content)), None)
        preferred = next((m for m in online if m["agentUuid"] == previous), None)
        if preferred:
            return result("recommended", "rereview_affinity", [preferred], preferred["agentUuid"])
        if previous and previous == orchestrator:
            return result("recommended", "rereview_affinity", [], previous)
        low = min(m["activeCount"] for m in online)
        candidates = [m for m in online if m["activeCount"] == low]
        if len(candidates) == 1:
            return result("recommended", "minimum_load", candidates, candidates[0]["agentUuid"])
        return result("lead_decision", "equal_candidates", candidates)
    if not eligible:
        return result("manual", "role_empty_or_ineligible")
    online = [m for m in eligible if m["online"]]
    if not online:
        agent = (
            (
                await session.execute(select(Agent).where(Agent.uuid == orchestrator, Agent.companyUuid == company))
            ).scalar_one_or_none()
            if orchestrator
            else None
        )
        if (
            agent is not None
            and role_eligibility(role, compute_effective_permissions(agent.roles, agent.permissions))["eligible"]
        ):
            presence: list[dict[str, Any]] = [{"uuid": agent.uuid, "name": agent.name, "type": "agent"}]
            await enrich_agent_liveness(session, company, presence)
            if presence[0].get("online"):
                fallback = {
                    "agentUuid": agent.uuid, "agentName": agent.name, "eligible": True, "missingPermissions": [],
                    "hasProjectAccess": True, "online": True, "activeCount": presence[0].get("activeCount", 0),
                }  # fmt: skip
                return result("recommended", "role_offline_orchestrator_fallback", [fallback], agent.uuid)
        return result("manual", "role_offline", eligible)
    if role == "development" and task is not None:
        reopened = await session.scalar(
            select(func.count()).select_from(Activity).where(
                Activity.companyUuid == company, Activity.targetType == "task", Activity.targetUuid == task.uuid,
                Activity.action == "reopened",
            )
        )  # fmt: skip
        original = await _logical(session, company, task.assigneeType, task.assigneeUuid)
        preferred = next((m for m in online if m["agentUuid"] == original), None) if reopened else None
        if preferred:
            return result("recommended", "reopen_affinity", [preferred], preferred["agentUuid"])
    low = min(m["activeCount"] for m in online)
    candidates = [m for m in online if m["activeCount"] == low]
    if role == "development" and task is not None and len(candidates) > 1:
        related: set[str] = set()
        visited = {task.uuid}
        frontier = [task.uuid]
        while frontier:
            edges = (
                await session.execute(
                    select(Task)
                    .join(TaskDependency, TaskDependency.dependsOnUuid == Task.uuid)
                    .where(TaskDependency.taskUuid.in_(frontier))
                )
            ).scalars()
            frontier = []
            for dep in edges:
                if dep.companyUuid != company or dep.uuid in visited:
                    continue
                visited.add(dep.uuid)
                frontier.append(dep.uuid)
                agent_uuid = await _logical(session, company, dep.assigneeType, dep.assigneeUuid)
                if agent_uuid:
                    related.add(agent_uuid)
        affinity = [m for m in candidates if m["agentUuid"] in related]
        candidates = affinity or candidates
    if len(candidates) == 1:
        return result("recommended", "minimum_load_then_dependency_affinity", candidates, candidates[0]["agentUuid"])
    return result("lead_decision", "equal_candidates", candidates)


async def get_idea_team_orchestrators(
    session: AsyncSession, company: str, target_type: str, target_uuid: str
) -> list[dict[str, str]]:
    """Orchestrators of the active Team-managed Ideas behind an idea/proposal/task (legacy getIdeaTeamOrchestrators)."""
    idea_uuids: list[str] = []
    if target_type == "idea":
        idea_uuids = [target_uuid]
    else:
        task = (
            (
                await session.execute(
                    select(Task.proposalUuid, Task.ideaUuid).where(
                        Task.uuid == target_uuid, Task.companyUuid == company
                    )
                )
            ).first()
            if target_type == "task"
            else None
        )
        proposal_uuid = target_uuid if target_type == "proposal" else (task.proposalUuid if task else None)
        if proposal_uuid:
            project = await session.scalar(
                select(Proposal.projectUuid).where(Proposal.uuid == proposal_uuid, Proposal.companyUuid == company)
            )
            if project is None or not await _project_has_teams(session, company, project):
                return []
            idea_uuids = await proposal_source_ideas(session, company, proposal_uuid) or []
        elif task and task.ideaUuid:  # linked Quick Task (no proposal) belongs directly to its Idea
            project = await session.scalar(
                select(Idea.projectUuid).where(Idea.uuid == task.ideaUuid, Idea.companyUuid == company)
            )
            if project is None or not await _project_has_teams(session, company, project):
                return []
            idea_uuids = [task.ideaUuid]
        else:
            return []
    result: list[dict[str, str]] = []
    for idea_uuid in idea_uuids:
        state = await resolve_state(session, company, idea_uuid)
        if state and state.active and state.orchestrator_uuid:
            result.append({"ideaUuid": idea_uuid, "agentUuid": state.orchestrator_uuid})
    return result


async def _project_has_teams(session: AsyncSession, company: str, project: str) -> bool:
    return bool(
        await session.scalar(
            select(func.count())
            .select_from(ProjectAgentTeam)
            .where(ProjectAgentTeam.companyUuid == company, ProjectAgentTeam.projectUuid == project)
        )
    )
