"""Research-phase eligibility. Port of src/services/research-eligibility.service.ts (B-45).

A research wake is allowed only before development: once any task of the idea (or its sub-ideas) has been executed,
a `start_development` activity / turn exists, or the idea is complete, the request is stale. Callers: the turn-advance
paths in `daemon_turns`, `daemon_wake` and `daemon_pending`, and `activity.create_activity` (start_development takes
the lock). Execution acceptance and research consumption share ONE project row lock (`lock_research_project`).
"""

from typing import Any, Literal

from sqlalchemy import and_, or_, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.hooks import utcnow_ms
from app.models.schema import Activity, DaemonSession, DaemonSessionTurn, Idea, Proposal, Task
from app.services.idea_status import compute_derived_status
from app.services.idea_task_context import load_idea_task_contexts

EXECUTED_TASK_STATUSES = ("in_progress", "to_verify", "done")
ResearchReason = Literal["development_started", "idea_completed", "idea_not_found"]
_EXECUTED_KEYS = ("status", "statusUpdated", "from", "to", "oldStatus", "newStatus")


async def lock_research_project(session: AsyncSession, company: str, project_uuid: str) -> None:
    await session.execute(
        text('SELECT uuid FROM "Project" WHERE uuid = :p AND "companyUuid" = :c FOR UPDATE'),
        {"p": project_uuid, "c": company},
    )


def proves_task_execution(action: str, value: Any) -> bool:
    if action in ("execution_started", "submitted", "verified", "completed"):
        return True
    if not isinstance(value, dict):
        return False
    return any(isinstance(value.get(k), str) and value[k] in EXECUTED_TASK_STATUSES for k in _EXECUTED_KEYS)


async def get_research_eligibility(
    session: AsyncSession, company: str, idea_uuid: str
) -> tuple[bool, ResearchReason | None]:
    idea = (
        await session.execute(select(Idea.projectUuid).where(Idea.companyUuid == company, Idea.uuid == idea_uuid))
    ).first()
    if idea is None:
        return False, "idea_not_found"
    project = idea.projectUuid
    rows = (
        await session.execute(
            select(Idea.uuid, Idea.parentUuid, Idea.status, Idea.elaborationStatus, Idea.isContainer).where(
                Idea.companyUuid == company, Idea.projectUuid == project
            )
        )
    ).all()
    related = {idea_uuid}
    grew = True
    while grew:
        grew = False
        for r in rows:
            if r.parentUuid in related and r.uuid not in related:
                related.add(r.uuid)
                grew = True
    ids = sorted(related)
    if any(r.uuid in related and r.status == "done" for r in rows):
        return False, "development_started"

    proposals = (
        (
            await session.execute(
                select(Proposal.uuid).where(
                    Proposal.companyUuid == company,
                    Proposal.projectUuid == project,
                    Proposal.inputType == "idea",
                    or_(*(Proposal.inputUuids.contains([i]) for i in ids)),
                )
            )
        )
        .scalars()
        .all()
    )
    task_arms = [Task.ideaUuid.in_(ids)]
    if proposals:
        task_arms.append(Task.proposalUuid.in_(list(proposals)))
    tasks = (
        await session.execute(select(Task.uuid, Task.status).where(Task.companyUuid == company, or_(*task_arms)))
    ).all()
    if any(t.status in EXECUTED_TASK_STATUSES for t in tasks):
        return False, "development_started"

    contexts = await load_idea_task_contexts(session, company, [(r.uuid, project) for r in rows if r.uuid in related])
    completed: dict[str, bool] = {}
    for r in rows:
        if r.uuid in related:
            derived = compute_derived_status(r.status, r.elaborationStatus, contexts.get(r.uuid)).status
            completed[r.uuid] = r.status == "done" or derived == "done"
    for _ in range(len(related)):  # bounded fixed point also tolerates malformed lineage
        for r in rows:
            if r.uuid not in related or not r.isContainer:
                continue
            children = [c for c in rows if c.parentUuid == r.uuid]
            if children:
                completed[r.uuid] = all(completed.get(c.uuid, False) for c in children)
    if completed.get(idea_uuid):
        return False, "idea_completed"

    task_uuids = list({t.uuid for t in tasks})
    arms = [
        and_(
            Activity.targetType == "idea",
            Activity.targetUuid.in_(ids),
            Activity.action.in_(["start_development", "execution_started"]),
        )
    ]
    if task_uuids:
        arms.append(and_(Activity.targetType == "task", Activity.targetUuid.in_(task_uuids)))
    activities = (
        await session.execute(
            select(Activity.action, Activity.value, Activity.targetType).where(
                Activity.companyUuid == company, Activity.projectUuid == project, or_(*arms)
            )
        )
    ).all()
    turn = (
        await session.execute(
            select(DaemonSessionTurn.uuid)
            .join(DaemonSession, DaemonSession.uuid == DaemonSessionTurn.sessionUuid)
            .where(
                DaemonSessionTurn.trigger == "start_development",
                DaemonSession.companyUuid == company,
                DaemonSession.directIdeaUuid.in_(ids),
            )
            .limit(1)
        )
    ).first()
    if turn is not None or any(a.targetType == "idea" or proves_task_execution(a.action, a.value) for a in activities):
        return False, "development_started"
    return True, None


async def recheck_research_turn(session: AsyncSession, company: str, idea_uuid: str, turn_uuid: str) -> bool:
    """Recheck at delivery/consumption, retiring a stale request so a reconnect cannot replay it."""
    project = (
        await session.execute(select(Idea.projectUuid).where(Idea.companyUuid == company, Idea.uuid == idea_uuid))
    ).scalar_one_or_none()
    if project:
        await lock_research_project(session, company, project)
    eligible, _ = await get_research_eligibility(session, company, idea_uuid)
    if eligible:
        await session.rollback()  # release the lock
        return True
    t = DaemonSessionTurn
    stale = select(DaemonSession.uuid).where(
        DaemonSession.companyUuid == company, DaemonSession.directIdeaUuid == idea_uuid
    )
    await session.execute(
        update(t)
        .where(t.uuid == turn_uuid, t.status == "pending", t.sessionUuid.in_(stale))
        .values(status="interrupted", interruptedReason="research_stage_changed", endedAt=utcnow_ms())
    )
    await session.commit()
    return False
