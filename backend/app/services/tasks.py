"""Tasks, part 1 (read paths). Port of the read half of src/services/task.service.ts.

Callers: app/api/tasks.py (GET list / detail / dependency DAG). Data: Task, TaskDependency, AcceptanceCriterion,
Comment, Project rows (all UUID-keyed, no FKs). Legacy `include` of a dependency whose other task row is missing would
make Prisma fail; here such dangling edges are skipped.
"""

from typing import Any

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.errors import ApiError
from app.core.event_bus import event_bus
from app.core.response import ErrorCode, json_number, to_iso
from app.models.hooks import utcnow_ms
from app.models.schema import (
    AcceptanceCriterion,
    Activity,
    AgentInstance,
    AgentSession,
    Comment,
    Idea,
    Project,
    Proposal,
    SessionTaskCheckin,
    Task,
    TaskDependency,
)
from app.services.actor_identity import (
    batch_resolve_actor_identities,
    format_assignee_complete,
    format_created_by,
    identity_json,
)
from app.services.assignee_access import assert_assignee_project_access
from app.services.mentions import process_mentions
from app.services.proposals import ACCEPTANCE_CRITERIA_REQUIRED_MESSAGE, normalize_acceptance_criteria

EXECUTED_TASK_STATUSES = ("in_progress", "to_verify", "done")
TASK_IDEA_LINK_PROPOSAL_CONFLICT_MESSAGE = "A task linked to a proposal cannot also link to an idea directly"
TASK_IDEA_LINK_CROSS_PROJECT_MESSAGE = "Idea must be in the same project as the task"
TASK_IDEA_LINK_CONTAINER_MESSAGE = "Theme ideas cannot have tasks; link a child idea"

# Task status transition rules (ARCHITECTURE.md §7.2)
TASK_STATUS_TRANSITIONS: dict[str, list[str]] = {
    "open": ["assigned", "closed"],
    "assigned": ["open", "in_progress", "closed"],
    "in_progress": ["to_verify", "closed"],
    "to_verify": ["done", "in_progress", "closed"],
    "done": ["closed"],
    "closed": [],
}


def is_valid_task_status_transition(current: str, target: str) -> bool:
    return target in TASK_STATUS_TRANSITIONS.get(current, [])


def compute_acceptance_status(items: list[AcceptanceCriterion]) -> tuple[str, dict[str, int]]:
    summary = dict.fromkeys(
        ("total", "required", "passed", "failed", "pending", "requiredPassed", "requiredFailed", "requiredPending"), 0
    )
    if not items:
        return "not_started", summary
    summary["total"] = len(items)
    for item in items:
        if item.required:
            summary["required"] += 1
        bucket = item.status if item.status in ("passed", "failed") else "pending"
        summary[bucket] += 1
        if item.required:
            summary["required" + bucket.capitalize()] += 1
    if summary["requiredFailed"] > 0:
        return "failed", summary
    if summary["requiredPassed"] == summary["required"] and summary["required"] > 0:
        return "passed", summary
    if summary["passed"] > 0 or summary["failed"] > 0:
        return "in_progress", summary
    return "not_started", summary


def format_criterion(c: AcceptanceCriterion) -> dict[str, Any]:
    return {
        "uuid": c.uuid,
        "description": c.description,
        "required": c.required,
        "devStatus": c.devStatus,
        "devEvidence": c.devEvidence,
        "devMarkedByType": c.devMarkedByType,
        "devMarkedBy": c.devMarkedBy,
        "devMarkedAt": to_iso(c.devMarkedAt) if c.devMarkedAt else None,
        "status": c.status,
        "evidence": c.evidence,
        "markedByType": c.markedByType,
        "markedBy": c.markedBy,
        "markedAt": to_iso(c.markedAt) if c.markedAt else None,
        "sortOrder": c.sortOrder,
    }


async def get_task_row(session: AsyncSession, company_uuid: str, uuid: str) -> Task | None:
    """getTaskByUuid: the raw row, for permission checks."""
    return (
        await session.execute(select(Task).where(Task.uuid == uuid, Task.companyUuid == company_uuid))
    ).scalar_one_or_none()


async def format_tasks(
    session: AsyncSession,
    rows: list[Task],
    comment_counts: dict[str, int],
    projects: dict[str, dict[str, str]] | None,
    *,
    bare: bool = False,
) -> list[dict[str, Any]]:
    """formatTaskResponsesBatch / formatTaskResponse: bounded queries however many rows there are.

    `bare` is the shape legacy create/update/claim/release return: the row was read without the dependency and
    criteria includes, so dependsOn / dependedBy / criteria are empty and the acceptance status is not_started.
    """
    if not rows:
        return []
    company = rows[0].companyUuid
    uuids = [] if bare else [t.uuid for t in rows]
    deps_out = (
        await session.execute(
            select(TaskDependency.taskUuid, Task.uuid, Task.title, Task.status)
            .join(Task, Task.uuid == TaskDependency.dependsOnUuid)
            .where(TaskDependency.taskUuid.in_(uuids))
            .order_by(TaskDependency.id)
        )
    ).all()
    deps_in = (
        await session.execute(
            select(TaskDependency.dependsOnUuid, Task.uuid, Task.title, Task.status)
            .join(Task, Task.uuid == TaskDependency.taskUuid)
            .where(TaskDependency.dependsOnUuid.in_(uuids))
            .order_by(TaskDependency.id)
        )
    ).all()
    criteria = (
        (
            await session.execute(
                select(AcceptanceCriterion)
                .where(AcceptanceCriterion.taskUuid.in_(uuids))
                .order_by(AcceptanceCriterion.sortOrder, AcceptanceCriterion.id)
            )
        )
        .scalars()
        .all()
    )
    actors: list[tuple[str, str]] = []
    for t in rows:
        if t.assigneeType and t.assigneeUuid:
            actors.append((t.assigneeType, t.assigneeUuid))
        if t.assignedByUuid:
            actors += [("user", t.assignedByUuid), ("agent", t.assignedByUuid)]
        actors += [("user", t.createdByUuid), ("agent", t.createdByUuid)]
    identities = await batch_resolve_actor_identities(session, company, actors)

    out: list[dict[str, Any]] = []
    for t in rows:
        items = [c for c in criteria if c.taskUuid == t.uuid]
        acceptance_status, summary = compute_acceptance_status(items)
        entry: dict[str, Any] = {
            "uuid": t.uuid,
            "title": t.title,
            "description": t.description,
            "status": t.status,
            "priority": t.priority,
            "storyPoints": json_number(t.storyPoints),
            "acceptanceCriteria": t.acceptanceCriteria,
            "acceptanceCriteriaItems": [format_criterion(c) for c in items],
            "acceptanceStatus": acceptance_status,
            "acceptanceSummary": summary,
            "assignee": await format_assignee_complete(
                session,
                company,
                t.assigneeType,
                t.assigneeUuid,
                t.assignedAt,
                t.assignedByUuid,
                t.assignedByType,
                identities,
            ),
            "proposalUuid": t.proposalUuid,
            "ideaUuid": t.ideaUuid,
        }
        if projects is not None and t.projectUuid in projects:
            entry["project"] = projects[t.projectUuid]
        entry |= {
            "createdBy": await format_created_by(session, company, t.createdByUuid, None, identities),
            "dependsOn": [{"uuid": d.uuid, "title": d.title, "status": d.status} for d in deps_out if d[0] == t.uuid],
            "dependedBy": [{"uuid": d.uuid, "title": d.title, "status": d.status} for d in deps_in if d[0] == t.uuid],
            "commentCount": comment_counts.get(t.uuid, 0),
            "createdAt": to_iso(t.createdAt),
            "updatedAt": to_iso(t.updatedAt),
        }
        out.append(entry)
    return out


async def comment_counts(
    session: AsyncSession, company_uuid: str, task_uuids: list[str], target_type: str = "task"
) -> dict[str, int]:
    """Comments per target (tasks by default; the ideas overview passes "idea")."""
    if not task_uuids:
        return {}
    rows = await session.execute(
        select(Comment.targetUuid, func.count())
        .where(
            Comment.companyUuid == company_uuid, Comment.targetType == target_type, Comment.targetUuid.in_(task_uuids)
        )
        .group_by(Comment.targetUuid)
    )
    return dict(rows.all())


async def list_tasks(
    session: AsyncSession,
    company_uuid: str,
    project_uuid: str,
    *,
    skip: int,
    take: int,
    status: str | None = None,
    priority: str | None = None,
    proposal_uuids: list[str] | None = None,
    idea_uuid: str | None = None,
) -> tuple[list[dict[str, Any]], int]:
    where = [Task.projectUuid == project_uuid, Task.companyUuid == company_uuid]
    if status:
        where.append(Task.status == status)
    if priority:
        where.append(Task.priority == priority)
    if proposal_uuids:
        where.append(Task.proposalUuid.in_(proposal_uuids))
    if idea_uuid:
        where.append(Task.ideaUuid == idea_uuid)
    total = (await session.execute(select(func.count()).select_from(Task).where(*where))).scalar_one()
    rows = list(
        (
            await session.execute(
                select(Task)
                .where(*where)
                .order_by(Task.priority.desc(), Task.createdAt.desc(), Task.id.desc())
                .offset(skip)
                .limit(take)
            )
        )
        .scalars()
        .all()
    )
    counts = await comment_counts(session, company_uuid, [t.uuid for t in rows])
    return await format_tasks(session, rows, counts, None), total


async def get_unblocked_tasks(
    session: AsyncSession,
    company_uuid: str,
    project_uuid: str,
    proposal_uuids: list[str] | None,
    skip: int,
    take: int,
) -> tuple[list[dict[str, Any]], int]:
    """open / assigned tasks whose dependencies are all done or closed (MCP foundry_get_unblocked_tasks)."""
    dep = aliased(Task)
    blocker = (
        select(TaskDependency.id)
        .join(dep, dep.uuid == TaskDependency.dependsOnUuid)
        .where(TaskDependency.taskUuid == Task.uuid, dep.status.not_in(["done", "closed"]))
    )
    where = [
        Task.projectUuid == project_uuid,
        Task.companyUuid == company_uuid,
        Task.status.in_(["open", "assigned"]),
        ~blocker.exists(),
    ]
    if proposal_uuids:
        where.append(Task.proposalUuid.in_(proposal_uuids))
    total = (await session.execute(select(func.count()).select_from(Task).where(*where))).scalar_one()
    rows = list(
        (
            await session.execute(
                select(Task)
                .where(*where)
                .order_by(Task.priority.desc(), Task.createdAt.desc(), Task.id.desc())
                .offset(skip)
                .limit(take)
            )
        )
        .scalars()
        .all()
    )
    counts = await comment_counts(session, company_uuid, [t.uuid for t in rows])
    return await format_tasks(session, rows, counts, None), total


async def get_task(session: AsyncSession, company_uuid: str, uuid: str) -> dict[str, Any] | None:
    row = await get_task_row(session, company_uuid, uuid)
    if row is None:
        return None
    project = (await session.execute(select(Project.uuid, Project.name).where(Project.uuid == row.projectUuid))).first()
    counts = await comment_counts(session, company_uuid, [uuid])
    projects = {row.projectUuid: {"uuid": project.uuid, "name": project.name}} if project else None
    return (await format_tasks(session, [row], counts, projects))[0]


async def get_project_task_dependencies(session: AsyncSession, company_uuid: str, project_uuid: str) -> dict[str, Any]:
    tasks = (
        await session.execute(
            select(Task.uuid, Task.title, Task.status, Task.priority, Task.proposalUuid).where(
                Task.companyUuid == company_uuid, Task.projectUuid == project_uuid
            )
        )
    ).all()
    edges = (
        await session.execute(
            select(TaskDependency.taskUuid, TaskDependency.dependsOnUuid)
            .join(Task, Task.uuid == TaskDependency.taskUuid)
            .where(Task.companyUuid == company_uuid, Task.projectUuid == project_uuid)
        )
    ).all()
    return {
        "nodes": [
            {
                "uuid": t.uuid,
                "title": t.title,
                "status": t.status,
                "priority": t.priority,
                "proposalUuid": t.proposalUuid,
            }
            for t in tasks
        ],
        "edges": [{"from": e.taskUuid, "to": e.dependsOnUuid} for e in edges],
    }


# ===== Writes =====


def proves_task_execution(action: str, value: Any) -> bool:
    if action in ("execution_started", "submitted", "verified", "completed"):
        return True
    if not isinstance(value, dict):
        return False
    keys = ("status", "statusUpdated", "from", "to", "oldStatus", "newStatus")
    return any(isinstance(value.get(k), str) and value[k] in EXECUTED_TASK_STATUSES for k in keys)


async def lock_project(session: AsyncSession, company_uuid: str, project_uuid: str) -> None:
    """lockResearchProject: every execution-recording path takes this row lock first."""
    await session.execute(
        select(Project.uuid).where(Project.uuid == project_uuid, Project.companyUuid == company_uuid).with_for_update()
    )


async def assert_valid_task_idea_link(
    session: AsyncSession, company_uuid: str, project_uuid: str, proposal_uuid: str | None, idea_uuid: str | None
) -> None:
    """assertValidTaskIdeaLink: the single write-path guard for a Task -> Idea direct link."""
    if idea_uuid is None:
        return
    if proposal_uuid:
        raise ApiError(ErrorCode.BAD_REQUEST, TASK_IDEA_LINK_PROPOSAL_CONFLICT_MESSAGE, 400)
    idea = (
        await session.execute(
            select(Idea.projectUuid, Idea.isContainer).where(Idea.uuid == idea_uuid, Idea.companyUuid == company_uuid)
        )
    ).first()
    if idea is None:
        raise ApiError(ErrorCode.NOT_FOUND, "Idea not found", 404)
    if idea.projectUuid != project_uuid:
        raise ApiError(ErrorCode.BAD_REQUEST, TASK_IDEA_LINK_CROSS_PROJECT_MESSAGE, 400)
    if idea.isContainer:
        raise ApiError(ErrorCode.BAD_REQUEST, TASK_IDEA_LINK_CONTAINER_MESSAGE, 400)


async def _bare(session: AsyncSession, row: Task, project: dict[str, str] | None = None) -> dict[str, Any]:
    projects = {row.projectUuid: project} if project else None
    return (await format_tasks(session, [row], {}, projects, bare=True))[0]


async def create_task(
    session: AsyncSession,
    *,
    company_uuid: str,
    project_uuid: str,
    title: str,
    description: str | None,
    priority: str,
    story_points: float | None,
    idea_uuid: str | None,
    created_by_uuid: str,
    acceptance_criteria: str | None = None,
    proposal_uuid: str | None = None,
) -> dict[str, Any]:
    await assert_valid_task_idea_link(session, company_uuid, project_uuid, proposal_uuid, idea_uuid)
    row = Task(
        companyUuid=company_uuid,
        projectUuid=project_uuid,
        title=title,
        description=description,
        status="open",
        priority=priority,
        storyPoints=story_points,
        acceptanceCriteria=acceptance_criteria,
        proposalUuid=proposal_uuid,
        ideaUuid=idea_uuid,
        createdByUuid=created_by_uuid,
    )
    session.add(row)
    await session.commit()
    await session.refresh(row)
    event_bus.emit_change(
        {"companyUuid": company_uuid, "projectUuid": project_uuid, "entityType": "task", "entityUuid": row.uuid}
        | {"action": "created"}
    )
    return await _bare(session, row)


async def _preserve_idea_execution(
    session: AsyncSession, task: Task, idea_uuid: str | None, actor: tuple[str, str] | None
) -> None:
    """preserveIdeaExecution: stamp `execution_started` on each input Idea so the boundary outlives the task."""
    candidates: list[str] = []
    if task.proposalUuid:
        inputs = (
            await session.execute(
                select(Proposal.inputUuids).where(
                    Proposal.uuid == task.proposalUuid,
                    Proposal.companyUuid == task.companyUuid,
                    Proposal.projectUuid == task.projectUuid,
                    Proposal.inputType == "idea",
                )
            )
        ).scalar_one_or_none()
        if isinstance(inputs, list):
            candidates = [i for i in inputs if isinstance(i, str)]
    elif idea_uuid:
        candidates = [idea_uuid]
    if not candidates:
        return
    ideas = (
        (
            await session.execute(
                select(Idea.uuid).where(
                    Idea.companyUuid == task.companyUuid,
                    Idea.projectUuid == task.projectUuid,
                    Idea.uuid.in_(candidates),
                )
            )
        )
        .scalars()
        .all()
    )
    value = (
        {"taskUuid": task.uuid, "proposalUuid": task.proposalUuid}
        if task.proposalUuid
        else {"taskUuid": task.uuid, "ideaUuid": idea_uuid}
    )
    for idea in ideas:
        session.add(
            Activity(
                companyUuid=task.companyUuid,
                projectUuid=task.projectUuid,
                targetType="idea",
                targetUuid=idea,
                action="execution_started",
                actorType=actor[0] if actor else "system",
                actorUuid=actor[1] if actor else "",
                value=value,
            )
        )


async def update_task(
    session: AsyncSession, row: Task, changes: dict[str, Any], actor: tuple[str, str]
) -> dict[str, Any]:
    """updateTask: `changes` holds only the keys the caller sent (title/description/status/priority/...)."""
    old_description = row.description
    if "ideaUuid" in changes:
        await assert_valid_task_idea_link(
            session, row.companyUuid, row.projectUuid, row.proposalUuid, changes["ideaUuid"]
        )
    new_status = changes.get("status")
    if new_status:
        await lock_project(session, row.companyUuid, row.projectUuid)
        await session.refresh(row)  # re-read after the lock: an execution/reopen may have committed while waiting
        prior = row.status
        if new_status in EXECUTED_TASK_STATUSES or prior in EXECUTED_TASK_STATUSES:
            session.add(
                Activity(
                    companyUuid=row.companyUuid,
                    projectUuid=row.projectUuid,
                    targetType="task",
                    targetUuid=row.uuid,
                    action="execution_started",
                    actorType=actor[0],
                    actorUuid=actor[1],
                    value={"from": prior, "to": new_status},
                )
            )
            await _preserve_idea_execution(session, row, changes.get("ideaUuid", row.ideaUuid), actor)
        if new_status != "done" and prior == "to_verify":
            await session.execute(
                update(AcceptanceCriterion)
                .where(AcceptanceCriterion.taskUuid == row.uuid)
                .values(
                    status="pending",
                    evidence=None,
                    markedByType=None,
                    markedBy=None,
                    markedAt=None,
                    devStatus="pending",
                    devEvidence=None,
                    devMarkedByType=None,
                    devMarkedBy=None,
                    devMarkedAt=None,
                    updatedAt=utcnow_ms(),
                )
            )
    for key, value in changes.items():
        setattr(row, key, value)
    row.updatedAt = utcnow_ms()  # Prisma bumps @updatedAt even for an empty update
    await session.commit()
    await session.refresh(row)
    event_bus.emit_change(
        {"companyUuid": row.companyUuid, "projectUuid": row.projectUuid, "entityType": "task", "entityUuid": row.uuid}
        | {"action": "updated"}
    )
    if changes.get("description"):
        await process_mentions(
            session,
            company=row.companyUuid,
            project_uuid=row.projectUuid,
            source_type="task",
            source_uuid=row.uuid,
            target_type="task",
            target_uuid=row.uuid,
            entity_title=row.title,
            content=changes["description"],
            actor_type=actor[0],
            actor_uuid=actor[1],
            old_content=old_description,
            exclude_old=True,
        )
    project = (await session.execute(select(Project.uuid, Project.name).where(Project.uuid == row.projectUuid))).first()
    return await _bare(session, row, {"uuid": project.uuid, "name": project.name} if project else None)


async def delete_task(session: AsyncSession, row: Task) -> None:
    """deleteTask: keeps the idea execution boundary, then cascades dependencies and criteria (no FKs in the schema)."""
    await lock_project(session, row.companyUuid, row.projectUuid)
    await session.refresh(row)
    if row.proposalUuid or row.ideaUuid:
        history = (
            await session.execute(
                select(Activity.action, Activity.value).where(
                    Activity.companyUuid == row.companyUuid,
                    Activity.projectUuid == row.projectUuid,
                    Activity.targetType == "task",
                    Activity.targetUuid == row.uuid,
                )
            )
        ).all()
        if row.status in EXECUTED_TASK_STATUSES or any(proves_task_execution(a.action, a.value) for a in history):
            await _preserve_idea_execution(session, row, row.ideaUuid, None)
    company, project, uuid = row.companyUuid, row.projectUuid, row.uuid
    await session.execute(
        delete(TaskDependency).where((TaskDependency.taskUuid == uuid) | (TaskDependency.dependsOnUuid == uuid))
    )
    await session.execute(delete(AcceptanceCriterion).where(AcceptanceCriterion.taskUuid == uuid))
    await session.delete(row)
    await session.commit()
    event_bus.emit_change(
        {"companyUuid": company, "projectUuid": project, "entityType": "task", "entityUuid": uuid}
        | {"action": "deleted"}
    )


async def check_dependencies_resolved(session: AsyncSession, task_uuid: str) -> dict[str, Any]:
    """checkDependenciesResolved: every dependency must be done/closed; otherwise list the blockers."""
    deps = (
        (
            await session.execute(
                select(Task)
                .join(TaskDependency, TaskDependency.dependsOnUuid == Task.uuid)
                .where(TaskDependency.taskUuid == task_uuid)
                .order_by(TaskDependency.id)
            )
        )
        .scalars()
        .all()
    )
    unresolved = [d for d in deps if d.status not in ("done", "closed")]
    if not unresolved:
        return {"resolved": True, "blockers": []}
    checkins = (
        await session.execute(
            select(SessionTaskCheckin.taskUuid, SessionTaskCheckin.sessionUuid, AgentSession.name)
            .join(AgentSession, AgentSession.uuid == SessionTaskCheckin.sessionUuid)
            .where(
                SessionTaskCheckin.taskUuid.in_([d.uuid for d in unresolved]), SessionTaskCheckin.checkoutAt.is_(None)
            )
            .order_by(SessionTaskCheckin.id)
        )
    ).all()
    by_task = {c.taskUuid: {"sessionUuid": c.sessionUuid, "sessionName": c.name} for c in checkins}
    identities = await batch_resolve_actor_identities(
        session,
        unresolved[0].companyUuid,
        [(d.assigneeType, d.assigneeUuid) for d in unresolved if d.assigneeType and d.assigneeUuid],
    )
    blockers = []
    for d in unresolved:
        found = identities.get(f"{d.assigneeType}:{d.assigneeUuid}") if d.assigneeType and d.assigneeUuid else None
        blockers.append(
            {
                "uuid": d.uuid,
                "title": d.title,
                "status": d.status,
                "assignee": identity_json(found) if found else None,
                "sessionCheckin": by_task.get(d.uuid),
            }
        )
    return {"resolved": False, "blockers": blockers}


# ===== Dependencies =====


async def would_create_cycle(session: AsyncSession, start_uuid: str, target_uuid: str) -> bool:
    """DFS over ALL existing edges (legacy is not project-scoped): is `target` reachable from `start`?"""
    adjacency: dict[str, list[str]] = {}
    for dep in (await session.execute(select(TaskDependency.taskUuid, TaskDependency.dependsOnUuid))).all():
        adjacency.setdefault(dep.taskUuid, []).append(dep.dependsOnUuid)
    visited: set[str] = set()
    stack = [start_uuid]
    while stack:
        current = stack.pop()
        if current == target_uuid:
            return True
        if current in visited:
            continue
        visited.add(current)
        stack.extend(n for n in adjacency.get(current, []) if n not in visited)
    return False


def _emit_updated(task: Task) -> None:
    event_bus.emit_change(
        {"companyUuid": task.companyUuid, "projectUuid": task.projectUuid, "entityType": "task"}
        | {"entityUuid": task.uuid, "action": "updated"}
    )


async def add_task_dependency(
    session: AsyncSession, company_uuid: str, task_uuid: str, depends_on_uuid: str
) -> dict[str, Any]:
    """addTaskDependency (legacy plain Errors, mapped by message: cycle 409, not found / same project 400)."""
    if task_uuid == depends_on_uuid:  # legacy: unmapped plain Error -> 500 (B-35: 400 here)
        raise ApiError(ErrorCode.BAD_REQUEST, "A task cannot depend on itself", 400)
    task = await get_task_row(session, company_uuid, task_uuid)
    depends_on = await get_task_row(session, company_uuid, depends_on_uuid)
    if task is None:
        raise ApiError(ErrorCode.BAD_REQUEST, "Task not found", 400)
    if depends_on is None:
        raise ApiError(ErrorCode.BAD_REQUEST, "Dependency task not found", 400)
    if task.projectUuid != depends_on.projectUuid:
        raise ApiError(ErrorCode.BAD_REQUEST, "Tasks must belong to the same project", 400)
    if await would_create_cycle(session, depends_on_uuid, task_uuid):
        raise ApiError(ErrorCode.CONFLICT, "Adding this dependency would create a cycle", 409)
    dep = TaskDependency(taskUuid=task_uuid, dependsOnUuid=depends_on_uuid)
    session.add(dep)
    await session.commit()
    await session.refresh(dep)
    _emit_updated(task)
    _emit_updated(depends_on)
    return {"taskUuid": dep.taskUuid, "dependsOnUuid": dep.dependsOnUuid, "createdAt": to_iso(dep.createdAt)}


async def remove_task_dependency(session: AsyncSession, task: Task, depends_on_uuid: str) -> None:
    other = await get_task_row(session, task.companyUuid, depends_on_uuid)
    await session.execute(
        delete(TaskDependency).where(
            TaskDependency.taskUuid == task.uuid, TaskDependency.dependsOnUuid == depends_on_uuid
        )
    )
    await session.commit()
    _emit_updated(task)
    if other is not None:
        _emit_updated(other)


async def get_task_dependencies(session: AsyncSession, task: Task) -> dict[str, Any]:
    full = (await format_tasks(session, [task], {}, None))[0]
    return {"dependsOn": full["dependsOn"], "dependedBy": full["dependedBy"]}


# ===== Claim / release =====


class TaskAlreadyClaimedError(Exception):
    """claimTask matched no open/assigned row (AlreadyClaimedError)."""


class TaskNotClaimedError(Exception):
    """releaseTask matched no assigned row (NotClaimedError)."""


async def _reload_bare(session: AsyncSession, task_uuid: str) -> dict[str, Any]:
    row = (
        await session.execute(select(Task).where(Task.uuid == task_uuid).execution_options(populate_existing=True))
    ).scalar_one()
    project = (await session.execute(select(Project.uuid, Project.name).where(Project.uuid == row.projectUuid))).first()
    _emit_updated(row)
    return await _bare(session, row, {"uuid": project.uuid, "name": project.name} if project else None)


async def claim_task(
    session: AsyncSession,
    *,
    task_uuid: str,
    company_uuid: str,
    assignee_type: str,
    assignee_uuid: str,
    assigned_by_type: str | None = None,
    assigned_by_uuid: str | None = None,
    instance_uuid: str | None = None,
    cwd_source: str | None = None,
    cwd_host: str | None = None,
    runtime_cwd: str | None = None,
) -> dict[str, Any]:
    """claimTask: atomic (only an open/assigned row matches); an instance pin turns the assignee into agent_instance."""
    if instance_uuid:
        instance = (
            await session.execute(
                select(AgentInstance.uuid).where(
                    AgentInstance.uuid == instance_uuid, AgentInstance.companyUuid == company_uuid
                )
            )
        ).scalar_one_or_none()
        if instance is None:  # company scoped: a foreign instance reads as missing
            raise ApiError(ErrorCode.BAD_REQUEST, "Agent instance not found", 400)
        assignee_type, assignee_uuid = "agent_instance", instance
    if bool(assigned_by_type) != bool(assigned_by_uuid):
        raise ApiError(ErrorCode.BAD_REQUEST, "Assignment provenance type and UUID must be provided together", 400)
    anchor = await get_task_row(session, company_uuid, task_uuid)
    if anchor is None:
        raise TaskAlreadyClaimedError
    await assert_assignee_project_access(session, company_uuid, assignee_type, assignee_uuid, anchor.projectUuid)
    values: dict[str, Any] = {
        "status": "assigned",
        "assigneeType": assignee_type,
        "assigneeUuid": assignee_uuid,
        "cwdSource": cwd_source if runtime_cwd and cwd_source and cwd_source.strip() else None,
        "cwdHost": cwd_host if runtime_cwd else None,
        "runtimeCwd": runtime_cwd or None,
        "assignedAt": utcnow_ms(),
        "updatedAt": utcnow_ms(),
    }
    if assigned_by_type and assigned_by_uuid:  # absent provenance leaves the previous values untouched (legacy)
        values |= {"assignedByType": assigned_by_type, "assignedByUuid": assigned_by_uuid}
    result = await session.execute(
        update(Task).where(Task.uuid == task_uuid, Task.status.in_(["open", "assigned"])).values(**values)
    )
    if result.rowcount == 0:  # type: ignore[attr-defined]
        raise TaskAlreadyClaimedError
    await session.commit()
    return await _reload_bare(session, task_uuid)


async def release_task(session: AsyncSession, task_uuid: str) -> dict[str, Any]:
    result = await session.execute(
        update(Task)
        .where(Task.uuid == task_uuid, Task.status == "assigned")
        .values(
            status="open",
            assigneeType=None,
            assigneeUuid=None,
            cwdSource=None,
            cwdHost=None,
            runtimeCwd=None,
            assignedAt=None,
            assignedByType=None,
            assignedByUuid=None,
            updatedAt=utcnow_ms(),
        )
    )
    if result.rowcount == 0:  # type: ignore[attr-defined]
        raise TaskNotClaimedError
    await session.commit()
    return await _reload_bare(session, task_uuid)


# ===== Acceptance criteria (service-only: legacy exposes these through MCP / server actions, not REST) =====


def _task_missing() -> ApiError:
    return ApiError(ErrorCode.NOT_FOUND, "Task not found", 404)


async def _criteria_rows(session: AsyncSession, task_uuid: str) -> list[AcceptanceCriterion]:
    return list(
        (
            await session.execute(
                select(AcceptanceCriterion)
                .where(AcceptanceCriterion.taskUuid == task_uuid)
                .order_by(AcceptanceCriterion.sortOrder, AcceptanceCriterion.id)
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )


async def create_acceptance_criteria(
    session: AsyncSession, task_uuid: str, items: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Bulk create (items: description, optional required / sortOrder)."""
    rows = [
        AcceptanceCriterion(
            taskUuid=task_uuid,
            description=item["description"],
            required=item.get("required", True),
            sortOrder=item.get("sortOrder", i),
            updatedAt=utcnow_ms(),
        )
        for i, item in enumerate(items)
    ]
    session.add_all(rows)
    await session.commit()
    for r in rows:
        await session.refresh(r)
    return [format_criterion(r) for r in rows]


async def replace_acceptance_criteria(
    session: AsyncSession, company_uuid: str, task_uuid: str, items: object
) -> list[dict[str, Any]]:
    """Atomic delete + recreate; prior dev/admin marks are discarded because the definition of done changed."""
    task = await get_task_row(session, company_uuid, task_uuid)
    if task is None:
        raise _task_missing()
    normalized = normalize_acceptance_criteria(items)
    if not normalized:
        raise ApiError(ErrorCode.BAD_REQUEST, ACCEPTANCE_CRITERIA_REQUIRED_MESSAGE, 400)
    await session.execute(delete(AcceptanceCriterion).where(AcceptanceCriterion.taskUuid == task_uuid))
    session.add_all(
        AcceptanceCriterion(
            taskUuid=task_uuid,
            description=item["description"],
            required=item["required"],
            sortOrder=i,
            updatedAt=utcnow_ms(),
        )
        for i, item in enumerate(normalized)
    )
    await session.commit()
    _emit_updated(task)
    return [format_criterion(r) for r in await _criteria_rows(session, task_uuid)]


async def _mark(
    session: AsyncSession,
    company_uuid: str,
    task_uuid: str,
    criteria: list[dict[str, Any]],
    values_for: Any,
) -> dict[str, Any]:
    task = await get_task_row(session, company_uuid, task_uuid)
    if task is None:
        raise _task_missing()
    valid = {r.uuid for r in await _criteria_rows(session, task_uuid)}
    for c in criteria:  # pre-validate everything so the update is all-or-nothing
        if c["uuid"] not in valid:
            raise ApiError(ErrorCode.BAD_REQUEST, f"Criterion {c['uuid']} does not belong to task {task_uuid}", 400)
    for c in criteria:
        await session.execute(
            update(AcceptanceCriterion)
            .where(AcceptanceCriterion.uuid == c["uuid"])
            .values(**values_for(c), updatedAt=utcnow_ms())
        )
    await session.commit()
    _emit_updated(task)
    return await get_acceptance_status(session, company_uuid, task_uuid)


async def mark_acceptance_criteria(
    session: AsyncSession, company_uuid: str, task_uuid: str, criteria: list[dict[str, Any]], actor: tuple[str, str]
) -> dict[str, Any]:
    """Admin / user verification marks: each item is {uuid, status: passed|failed, evidence?}."""
    return await _mark(
        session,
        company_uuid,
        task_uuid,
        criteria,
        lambda c: {
            "status": c["status"],
            "evidence": c.get("evidence"),
            "markedByType": actor[0],
            "markedBy": actor[1],
            "markedAt": utcnow_ms(),
        },
    )


async def report_criteria_self_check(
    session: AsyncSession, company_uuid: str, task_uuid: str, criteria: list[dict[str, Any]], actor: tuple[str, str]
) -> dict[str, Any]:
    """Dev agent self-check: each item is {uuid, devStatus: passed|failed, devEvidence?}."""
    return await _mark(
        session,
        company_uuid,
        task_uuid,
        criteria,
        lambda c: {
            "devStatus": c["devStatus"],
            "devEvidence": c.get("devEvidence"),
            "devMarkedByType": actor[0],
            "devMarkedBy": actor[1],
            "devMarkedAt": utcnow_ms(),
        },
    )


async def reset_acceptance_criterion(
    session: AsyncSession, company_uuid: str, task_uuid: str, criterion_uuid: str
) -> None:
    task = await get_task_row(session, company_uuid, task_uuid)
    if task is None:
        raise _task_missing()
    found = (
        await session.execute(
            select(AcceptanceCriterion.id).where(
                AcceptanceCriterion.uuid == criterion_uuid, AcceptanceCriterion.taskUuid == task_uuid
            )
        )
    ).first()
    if found is None:
        raise ApiError(ErrorCode.NOT_FOUND, "Criterion not found for this task", 404)
    await session.execute(
        update(AcceptanceCriterion)
        .where(AcceptanceCriterion.uuid == criterion_uuid)
        .values(status="pending", evidence=None, markedByType=None, markedBy=None, markedAt=None, updatedAt=utcnow_ms())
    )
    await session.commit()
    _emit_updated(task)


async def get_acceptance_status(session: AsyncSession, company_uuid: str, task_uuid: str) -> dict[str, Any]:
    if await get_task_row(session, company_uuid, task_uuid) is None:
        raise _task_missing()
    rows = await _criteria_rows(session, task_uuid)
    status, summary = compute_acceptance_status(rows)
    return {"items": [format_criterion(r) for r in rows], "status": status, "summary": summary}


async def check_acceptance_criteria_gate(session: AsyncSession, task_uuid: str) -> dict[str, Any]:
    """to_verify -> done gate: no criteria means allowed (backward compat); otherwise every required one must pass."""
    rows = await _criteria_rows(session, task_uuid)
    if not rows or all(r.status == "passed" for r in rows if r.required):
        return {"allowed": True}
    _, summary = compute_acceptance_status(rows)
    return {
        "allowed": False,
        "reason": (
            "Not all required acceptance criteria are passed. "
            f"Required: {summary['required']}, Passed: {summary['requiredPassed']}, "
            f"Failed: {summary['requiredFailed']}, Pending: {summary['requiredPending']}"
        ),
        "summary": summary,
        "unresolvedCriteria": [format_criterion(r) for r in rows if r.required and r.status != "passed"],
    }
