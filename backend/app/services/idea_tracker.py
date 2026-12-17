"""Per-actor work trackers. Port of src/services/idea-tracker.service.ts (buildIdeaTracker / buildTaskTracker).

Callers: app/services/assignment.py (get_my_assignments -> GET /api/me/assignments). Reads Idea, Task,
AcceptanceCriterion and Project rows for what is assigned to the actor (agents also match their owner and their
AgentInstances) inside the projects the actor can access, grouped by project. Ideas: closed and done are dropped,
containers take their children's rolled-up status, ordered updatedAt desc. Tasks: done/closed dropped, ordered priority
desc then assignedAt desc; `ac.passed` counts admin-verified criteria only. (Legacy also honoured an auth-level project
header that nothing sets.)
"""

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.context import AgentAuthContext, UserAuthContext
from app.core.response import to_iso
from app.models.schema import AcceptanceCriterion, Idea, Project, Task
from app.services.actor_identity import assignee_match
from app.services.idea_status import compute_derived_status, get_ideas_with_derived_status
from app.services.idea_task_context import idea_task_statuses, load_idea_task_contexts
from app.services.project_access import AccessScope, accessible_project_uuids
from app.services.project_group_mutation import group_auth

Actor = UserAuthContext | AgentAuthContext


async def _projects(session: AsyncSession, auth: Actor, only: list[str] | None) -> list[str]:
    accessible = await accessible_project_uuids(AccessScope(session, group_auth(auth.company_uuid, auth)))
    return [u for u in accessible if only is None or u in only]


async def build_idea_tracker(
    session: AsyncSession, auth: Actor, project_uuids: list[str] | None = None
) -> dict[str, Any]:
    allowed = await _projects(session, auth, project_uuids)
    match = await assignee_match(session, auth, Idea)
    ideas = (
        await session.scalars(
            select(Idea)
            .where(Idea.companyUuid == auth.company_uuid, match, Idea.status != "closed", Idea.projectUuid.in_(allowed))
            .order_by(Idea.updatedAt.desc())
        )
    ).all()
    if not ideas:
        return {}
    contexts = await load_idea_task_contexts(session, auth.company_uuid, [(i.uuid, i.projectUuid) for i in ideas])
    names = dict(
        (
            await session.execute(
                select(Project.uuid, Project.name).where(
                    Project.companyUuid == auth.company_uuid, Project.uuid.in_({i.projectUuid for i in ideas})
                )
            )
        ).all()
    )
    rolled: dict[str, str] = {}
    for project_uuid in dict.fromkeys(i.projectUuid for i in ideas if i.isContainer):
        for item in await get_ideas_with_derived_status(session, auth.company_uuid, project_uuid):
            if item["isContainer"]:
                rolled[item["uuid"]] = item["derivedStatus"]

    tracker: dict[str, Any] = {}
    for i in ideas:
        ctx = contexts.get(i.uuid)
        own = compute_derived_status(i.status, i.elaborationStatus, ctx).status
        status = rolled.get(i.uuid, own) if i.isContainer else own
        if status == "done":
            continue
        group = tracker.setdefault(i.projectUuid, {"name": names.get(i.projectUuid, ""), "ideas": []})
        group["ideas"].append(
            {
                "uuid": i.uuid,
                "title": i.title,
                "status": status,
                "parentUuid": i.parentUuid,
                "proposals": ctx.proposal_count if ctx else 0,
                "tasks": len(idea_task_statuses(ctx)),
            }
        )
    return tracker


async def build_task_tracker(
    session: AsyncSession, auth: Actor, project_uuids: list[str] | None = None
) -> dict[str, Any]:
    allowed = await _projects(session, auth, project_uuids)
    match = await assignee_match(session, auth, Task)
    tasks = (
        await session.scalars(
            select(Task)
            .where(
                Task.companyUuid == auth.company_uuid,
                match,
                Task.status.not_in(["done", "closed"]),
                Task.projectUuid.in_(allowed),
            )
            .order_by(Task.priority.desc(), Task.assignedAt.desc())
        )
    ).all()
    if not tasks:
        return {}
    counts = {
        task_uuid: (passed, total)
        for task_uuid, passed, total in (
            await session.execute(
                select(
                    AcceptanceCriterion.taskUuid,
                    func.count().filter(AcceptanceCriterion.status == "passed"),
                    func.count(),
                )
                .where(AcceptanceCriterion.taskUuid.in_([t.uuid for t in tasks]))
                .group_by(AcceptanceCriterion.taskUuid)
            )
        ).all()
    }
    names = dict(
        (
            await session.execute(
                select(Project.uuid, Project.name).where(Project.uuid.in_({t.projectUuid for t in tasks}))
            )
        ).all()
    )
    tracker: dict[str, Any] = {}
    for t in tasks:
        passed, total = counts.get(t.uuid, (0, 0))
        group = tracker.setdefault(t.projectUuid, {"name": names.get(t.projectUuid, ""), "tasks": []})
        group["tasks"].append(
            {
                "uuid": t.uuid,
                "title": t.title,
                "status": t.status,
                "priority": t.priority,
                "assignedAt": to_iso(t.assignedAt) if t.assignedAt else None,
                "ac": {"passed": passed, "total": total},
            }
        )
    return tracker


MAX_ACTIVE_PROJECTS = 10


async def build_active_project_distribution(
    session: AsyncSession, auth: Actor, project_uuids: list[str] | None = None
) -> dict[str, dict[str, Any]]:
    """checkin overview: project -> {name, activeIdeaCount}, truncated to the first 10 projects."""
    tracker = await build_idea_tracker(session, auth, project_uuids)
    out: dict[str, dict[str, Any]] = {}
    for project_uuid, project in tracker.items():
        out[project_uuid] = {"name": project["name"], "activeIdeaCount": len(project["ideas"])}
        if len(out) >= MAX_ACTIVE_PROJECTS:
            break
    return out
