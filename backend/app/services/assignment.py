"""Agent self-service queries. Port of src/services/assignment.service.ts (getAvailableItems).

Callers: app/api/project_views.py (GET /projects/{uuid}/available and GET /me/assignments). Reads open Idea and Task
rows of one project (max 50 each) plus the creator identity (unscoped lookup, as legacy formatCreatedBy(uuid) has no
company argument). Project access is checked by the route, not here.
"""

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.context import AgentAuthContext, UserAuthContext
from app.core.response import to_iso
from app.models.schema import Idea, Task
from app.services.actor_identity import format_created_by_unscoped
from app.services.idea_tracker import build_idea_tracker, build_task_tracker


async def get_available_items(
    session: AsyncSession,
    company_uuid: str,
    project_uuid: str,
    can_claim_ideas: bool,
    can_claim_tasks: bool,
    proposal_uuids: list[str] | None = None,
) -> dict[str, list[dict[str, Any]]]:
    ideas: list[dict[str, Any]] = []
    tasks: list[dict[str, Any]] = []
    if can_claim_ideas:
        rows = await session.scalars(
            select(Idea)
            .where(Idea.projectUuid == project_uuid, Idea.companyUuid == company_uuid, Idea.status == "open")
            .order_by(Idea.createdAt.desc())
            .limit(50)
        )
        for i in rows:
            ideas.append(
                {
                    "uuid": i.uuid,
                    "title": i.title,
                    "content": i.content,
                    "status": i.status,
                    "parentUuid": i.parentUuid,
                    "createdBy": await format_created_by_unscoped(session, i.createdByUuid),
                    "createdAt": to_iso(i.createdAt),
                }
            )
    if can_claim_tasks:
        task_rows = await session.scalars(
            select(Task)
            .where(
                Task.projectUuid == project_uuid,
                Task.companyUuid == company_uuid,
                Task.status == "open",
                *([Task.proposalUuid.in_(proposal_uuids)] if proposal_uuids else []),
            )
            .order_by(Task.priority.desc(), Task.createdAt.desc())
            .limit(50)
        )
        for t in task_rows:
            tasks.append(
                {
                    "uuid": t.uuid,
                    "title": t.title,
                    "description": t.description,
                    "status": t.status,
                    "priority": t.priority,
                    "createdBy": await format_created_by_unscoped(session, t.createdByUuid),
                    "createdAt": to_iso(t.createdAt),
                }
            )
    return {"ideas": ideas, "tasks": tasks}


async def get_my_assignments(
    session: AsyncSession, auth: UserAuthContext | AgentAuthContext, project_uuids: list[str] | None
) -> dict[str, Any]:
    """The actor's full idea + task trackers grouped by project (no per-idea cap)."""
    return {
        "ideaTracker": await build_idea_tracker(session, auth, project_uuids),
        "taskTracker": await build_task_tracker(session, auth, project_uuids),
    }
