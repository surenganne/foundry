"""Batched loader for the proposal/task state behind an Idea's derived status.

Port of src/services/idea-task-context.service.ts. Counting rule (one place): tasks of the idea's LATEST approved
proposal (pending/approved proposals whose inputUuids cite the idea, honoured only within the idea's project) UNION
tasks linked directly via Task.ideaUuid (Quick Tasks). Two queries regardless of idea count.
"""

import datetime
from collections.abc import Sequence
from dataclasses import dataclass, field

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.schema import Proposal, Task


@dataclass
class IdeaTaskContext:
    has_pending_proposal: bool = False
    has_approved_proposal: bool = False
    latest_approved_proposal_uuid: str | None = None
    proposal_task_statuses: list[str] = field(default_factory=list)
    linked_task_statuses: list[str] = field(default_factory=list)
    proposal_count: int = 0


def idea_task_statuses(ctx: IdeaTaskContext | None) -> list[str]:
    """The task set that counts toward the idea: approved-proposal tasks + linked tasks."""
    if ctx is None:
        return []
    return [*(ctx.proposal_task_statuses if ctx.has_approved_proposal else []), *ctx.linked_task_statuses]


async def load_idea_task_contexts(
    session: AsyncSession, company_uuid: str, ideas: Sequence[tuple[str, str]]
) -> dict[str, IdeaTaskContext]:
    """`ideas` is (idea uuid, project uuid) pairs; every idea gets an entry (empty when it has nothing)."""
    contexts = {uuid: IdeaTaskContext() for uuid, _ in ideas}
    if not ideas:
        return contexts
    project_by_idea = dict(ideas)
    proposals = (
        await session.execute(
            select(Proposal.uuid, Proposal.projectUuid, Proposal.status, Proposal.inputUuids, Proposal.createdAt)
            .where(
                Proposal.companyUuid == company_uuid,
                Proposal.projectUuid.in_(set(project_by_idea.values())),
                Proposal.status.in_(["approved", "pending"]),
            )
            .order_by(Proposal.createdAt.desc(), Proposal.uuid.asc())
        )
    ).all()

    latest_approved_at: dict[str, datetime.datetime] = {}
    for proposal in proposals:
        if not isinstance(proposal.inputUuids, list):
            continue
        cited: set[str] = set()
        for idea_uuid in proposal.inputUuids:
            if not isinstance(idea_uuid, str) or idea_uuid in cited:
                continue
            ctx = contexts.get(idea_uuid)
            if ctx is None or proposal.projectUuid != project_by_idea[idea_uuid]:
                continue  # inputs only count within the idea's own project
            cited.add(idea_uuid)
            ctx.proposal_count += 1
            if proposal.status == "pending":
                ctx.has_pending_proposal = True
            elif proposal.status == "approved":
                existing = latest_approved_at.get(idea_uuid)
                if existing is None or proposal.createdAt > existing:  # tie: first row (uuid asc) wins
                    latest_approved_at[idea_uuid] = proposal.createdAt
                    ctx.has_approved_proposal = True
                    ctx.latest_approved_proposal_uuid = proposal.uuid

    approved = {c.latest_approved_proposal_uuid for c in contexts.values() if c.latest_approved_proposal_uuid}
    arms = [Task.ideaUuid.in_(list(contexts))]
    if approved:
        arms.insert(0, Task.proposalUuid.in_(approved))
    tasks = (
        await session.execute(
            select(Task.proposalUuid, Task.ideaUuid, Task.status)
            .where(Task.companyUuid == company_uuid, or_(*arms))
            .order_by(Task.uuid.asc())
        )
    ).all()

    by_proposal: dict[str, list[str]] = {}
    for task in tasks:
        if task.proposalUuid:
            by_proposal.setdefault(task.proposalUuid, []).append(task.status)
    for ctx in contexts.values():
        if ctx.latest_approved_proposal_uuid:
            ctx.proposal_task_statuses = list(by_proposal.get(ctx.latest_approved_proposal_uuid, []))
    for task in tasks:
        if not task.ideaUuid:
            continue
        ctx = contexts.get(task.ideaUuid)
        # already counted through the latest approved proposal => do not double count
        if ctx is None or (task.proposalUuid and task.proposalUuid == ctx.latest_approved_proposal_uuid):
            continue
        ctx.linked_task_statuses.append(task.status)
    return contexts
