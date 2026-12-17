"""Cross-project idea move (cascade) and its non-mutating preview. Port of moveIdea / moveIdeaPreview.

Moving an idea carries its whole lineage subtree plus everything that hangs off it in the SOURCE project: the
proposals that cite any moved idea, those proposals' documents and tasks, Quick Tasks linked to a moved idea, and the
Activity rows targeting any of them. Every live assignee of a moved idea or task must be able to edit the target
project, otherwise the whole move is refused (nothing is written) with the blocked assignees in the error details.
"""

from typing import Any

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError
from app.core.event_bus import event_bus
from app.core.response import ErrorCode
from app.models.hooks import utcnow_ms
from app.models.schema import Activity, Document, Idea, Project, Proposal, Task
from app.services.activity import ActivityParams, create_activity_in_tx
from app.services.assignee_access import (
    ASSIGNEE_ACCESS_DENIED_MESSAGE,
    assignee_access_error,
    resolve_live_assignee,
)
from app.services.ideas import format_idea_response, get_descendant_rows, get_idea_row
from app.services.project_access import can_actor_access_project


def _not_found(message: str) -> ApiError:
    return ApiError(ErrorCode.NOT_FOUND, message, 404)


async def collect_blocked_assignees(
    session: AsyncSession, company_uuid: str, rows: list[dict[str, Any]], target_project_uuid: str
) -> list[dict[str, Any]]:
    """Live assignees lacking Editor on the target, each with the moved entities they hold (first-seen order).

    A dangling assignee (deleted user / agent / instance) counts as unassigned and is skipped.
    """
    groups: dict[str, dict[str, Any]] = {}
    for r in rows:
        if not r["assigneeType"] or not r["assigneeUuid"]:
            continue
        group = groups.setdefault(
            f"{r['assigneeType']}:{r['assigneeUuid']}",
            {"assigneeType": r["assigneeType"], "assigneeUuid": r["assigneeUuid"], "entities": []},
        )
        group["entities"].append({"type": r["entityType"], "uuid": r["uuid"], "title": r["title"]})
    blocked: list[dict[str, Any]] = []
    for group in groups.values():
        live = await resolve_live_assignee(session, company_uuid, group["assigneeType"], group["assigneeUuid"])
        if live is None:
            continue
        if not await can_actor_access_project(
            session, company_uuid, live.type, live.uuid, target_project_uuid, "editor"
        ):
            blocked.append({**group, "name": live.name})
    return blocked


def _plural(n: int, noun: str) -> str:
    return f"{n} {noun}{'' if n == 1 else 's'}"


def format_blocked_assignees_message(blocked: list[dict[str, Any]]) -> str:
    """ "Assignee does not have access to this project: Bob (2 tasks), Leo (1 idea)"."""
    parts = []
    for b in blocked:
        ideas = sum(1 for e in b["entities"] if e["type"] == "idea")
        tasks = len(b["entities"]) - ideas
        counts = " + ".join(
            [*([_plural(ideas, "idea")] if ideas else []), *([_plural(tasks, "task")] if tasks else [])]
        )
        parts.append(f"{b['name'] or b['assigneeUuid']} ({counts})")
    return f"{ASSIGNEE_ACCESS_DENIED_MESSAGE}: {', '.join(parts)}"


def _idea_rows(root: Any, descendants: list[Any]) -> list[dict[str, Any]]:
    return [
        {
            "entityType": "idea",
            "uuid": i.uuid,
            "title": i.title or "",
            "assigneeType": i.assigneeType,
            "assigneeUuid": i.assigneeUuid,
        }
        for i in [root, *descendants]
    ]


def _task_rows(tasks: list[Any]) -> list[dict[str, Any]]:
    return [
        {
            "entityType": "task",
            "uuid": t.uuid,
            "title": t.title or "",
            "assigneeType": t.assigneeType,
            "assigneeUuid": t.assigneeUuid,
        }
        for t in tasks
    ]


class _Plan:
    """Everything a move touches, resolved once (shared by the move and its preview)."""

    def __init__(self) -> None:
        self.idea_uuids: list[str] = []
        self.proposal_uuids: list[str] = []
        self.document_uuids: list[str] = []
        self.tasks: list[Any] = []
        self.assignee_rows: list[dict[str, Any]] = []

    @property
    def task_uuids(self) -> list[str]:
        return [t.uuid for t in self.tasks]

    def activity_clause(self, company_uuid: str) -> Any:
        return and_(
            Activity.companyUuid == company_uuid,
            or_(
                and_(Activity.targetType == "idea", Activity.targetUuid.in_(self.idea_uuids)),
                and_(Activity.targetType == "proposal", Activity.targetUuid.in_(self.proposal_uuids)),
                and_(Activity.targetType == "task", Activity.targetUuid.in_(self.task_uuids)),
                and_(Activity.targetType == "document", Activity.targetUuid.in_(self.document_uuids)),
            ),
        )


async def _plan(session: AsyncSession, company_uuid: str, idea: Idea) -> _Plan:
    plan = _Plan()
    descendants = await get_descendant_rows(session, company_uuid, idea.uuid)
    plan.idea_uuids = [idea.uuid, *(d.uuid for d in descendants)]
    # Only proposals beside the idea follow it (another project's proposal citing it stays put).
    plan.proposal_uuids = list(
        (
            await session.execute(
                select(Proposal.uuid)
                .where(
                    Proposal.companyUuid == company_uuid,
                    Proposal.projectUuid == idea.projectUuid,
                    Proposal.inputType == "idea",
                    or_(*(Proposal.inputUuids.contains([u]) for u in plan.idea_uuids)),
                )
                .order_by(Proposal.id)
            )
        )
        .scalars()
        .all()
    )
    if plan.proposal_uuids:
        plan.document_uuids = list(
            (
                await session.execute(
                    select(Document.uuid).where(
                        Document.companyUuid == company_uuid, Document.proposalUuid.in_(plan.proposal_uuids)
                    )
                )
            )
            .scalars()
            .all()
        )
    linked = and_(Task.projectUuid == idea.projectUuid, Task.ideaUuid.in_(plan.idea_uuids))
    task_where = or_(Task.proposalUuid.in_(plan.proposal_uuids), linked) if plan.proposal_uuids else linked
    plan.tasks = list(
        (
            await session.execute(
                select(Task.uuid, Task.title, Task.assigneeType, Task.assigneeUuid)
                .where(Task.companyUuid == company_uuid, task_where)
                .order_by(Task.id)
            )
        ).all()
    )
    plan.assignee_rows = [*_idea_rows(idea, descendants), *_task_rows(plan.tasks)]
    return plan


async def _load(session: AsyncSession, company_uuid: str, idea_uuid: str, target_uuid: str) -> tuple[Idea, Project]:
    idea = await get_idea_row(session, company_uuid, idea_uuid)
    if idea is None:
        raise _not_found("Idea not found")
    target = (
        await session.execute(select(Project).where(Project.uuid == target_uuid, Project.companyUuid == company_uuid))
    ).scalar_one_or_none()
    if target is None:
        raise _not_found("Target project not found")
    if idea.projectUuid == target_uuid:
        raise ApiError(ErrorCode.BAD_REQUEST, "Idea is already in the target project", 400)
    return idea, target


async def _bulk(session: AsyncSession, stmt: Any) -> int:
    result = await session.execute(stmt.execution_options(synchronize_session=False))
    return int(result.rowcount)  # type: ignore[attr-defined]


async def move_idea(
    session: AsyncSession, company_uuid: str, idea_uuid: str, target_uuid: str, actor: tuple[str, str]
) -> dict[str, Any]:
    """`actor` is (actor_type, actor_uuid)."""
    idea, target = await _load(session, company_uuid, idea_uuid, target_uuid)
    from_uuid = idea.projectUuid
    from_name = (await session.execute(select(Project.name).where(Project.uuid == from_uuid))).scalar_one()
    had_parent = idea.parentUuid is not None
    plan = await _plan(session, company_uuid, idea)

    blocked = await collect_blocked_assignees(session, company_uuid, plan.assignee_rows, target_uuid)
    if blocked:
        raise assignee_access_error(format_blocked_assignees_message(blocked), {"blockedAssignees": blocked})

    now = utcnow_ms()
    idea_count = await _bulk(
        session,
        update(Idea)
        .where(Idea.companyUuid == company_uuid, Idea.uuid.in_(plan.idea_uuids))
        .values(projectUuid=target_uuid, updatedAt=now),
    )
    if had_parent:  # a parent is always an ancestor, never part of the moved set: detach the moved root
        await _bulk(session, update(Idea).where(Idea.uuid == idea_uuid).values(parentUuid=None, updatedAt=now))
    proposal_count = document_count = task_count = 0
    if plan.proposal_uuids:
        proposal_count = await _bulk(
            session,
            update(Proposal)
            .where(Proposal.companyUuid == company_uuid, Proposal.uuid.in_(plan.proposal_uuids))
            .values(projectUuid=target_uuid, updatedAt=now),
        )
        document_count = await _bulk(
            session,
            update(Document)
            .where(Document.companyUuid == company_uuid, Document.proposalUuid.in_(plan.proposal_uuids))
            .values(projectUuid=target_uuid, updatedAt=now),
        )
    if plan.tasks:
        task_count = await _bulk(
            session,
            update(Task)
            .where(Task.companyUuid == company_uuid, Task.uuid.in_(plan.task_uuids))
            .values(projectUuid=target_uuid, updatedAt=now),
        )
    activity_count = await _bulk(
        session, update(Activity).where(plan.activity_clause(company_uuid)).values(projectUuid=target_uuid)
    )
    moved = {
        "ideas": idea_count,
        "proposals": proposal_count,
        "documents": document_count,
        "tasks": task_count,
        "activities": activity_count,
    }
    # the "moved" event itself lives on the new project's stream, so it is written after the cascade above
    _, publish = await create_activity_in_tx(
        session,
        ActivityParams(
            company_uuid,
            target_uuid,
            "idea",
            idea_uuid,
            actor[0],
            actor[1],
            "moved",
            {
                "fromProjectUuid": from_uuid,
                "fromProjectName": from_name,
                "toProjectUuid": target_uuid,
                "toProjectName": target.name,
                "moved": moved,
            },
        ),
    )
    await session.commit()
    for project_uuid in (from_uuid, target_uuid):
        event_bus.emit_change(
            {
                "companyUuid": company_uuid,
                "projectUuid": project_uuid,
                "entityType": "idea",
                "entityUuid": idea_uuid,
                "action": "updated",
            }
        )
    publish()
    updated = (
        await session.execute(select(Idea).where(Idea.uuid == idea_uuid).execution_options(populate_existing=True))
    ).scalar_one()
    ref = {"uuid": target.uuid, "name": target.name}
    return {**await format_idea_response(session, updated, ref), "moved": moved}


async def move_idea_preview(
    session: AsyncSession, company_uuid: str, idea_uuid: str, target_uuid: str
) -> dict[str, Any]:
    idea, _ = await _load(session, company_uuid, idea_uuid, target_uuid)
    plan = await _plan(session, company_uuid, idea)
    blocked = await collect_blocked_assignees(session, company_uuid, plan.assignee_rows, target_uuid)
    activities = (
        await session.execute(select(func.count()).select_from(Activity).where(plan.activity_clause(company_uuid)))
    ).scalar_one()
    return {
        "moved": {
            "ideas": len(plan.idea_uuids),
            "proposals": len(plan.proposal_uuids),
            "documents": len(plan.document_uuids),
            "tasks": len(plan.tasks),
            "activities": activities,
        },
        "blockedAssignees": blocked,
    }
