"""Review queue: what is waiting for a human, across every project the caller can see.

Callers: app/api/review_queue.py. Read-only. Pending proposals and tasks in `to_verify`, oldest first (the longest
waiting item is the one to look at; `stale` marks those waiting more than STALE_AFTER), visibility from the
same access engine as search. Each section is capped at `limit`; `counts` are the full totals so the UI can say
"showing 50 of 120".
"""

from datetime import timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.context import AgentAuthContext, UserAuthContext
from app.core.response import to_iso
from app.models.hooks import utcnow_ms
from app.models.schema import Project, Proposal, Task
from app.services.project_access import AccessScope, accessible_project_uuids
from app.services.project_group_mutation import group_auth
from app.services.pull_requests import summaries

Actor = UserAuthContext | AgentAuthContext

STALE_AFTER = timedelta(days=3)  # shortcut: fixed threshold, make it a setting when teams ask for a different one


async def _section(
    session: AsyncSession, model: Any, status: str, company_uuid: str, project_uuids: list[str], limit: int
) -> tuple[list[Any], int]:
    where = [model.companyUuid == company_uuid, model.status == status, model.projectUuid.in_(project_uuids)]
    total = await session.scalar(select(func.count()).select_from(model).where(*where)) or 0
    rows = (await session.scalars(select(model).where(*where).order_by(model.updatedAt.asc()).limit(limit))).all()
    return list(rows), total


async def review_queue(session: AsyncSession, auth: Actor, limit: int) -> dict[str, Any]:
    project_uuids = await accessible_project_uuids(AccessScope(session, group_auth(auth.company_uuid, auth)))
    proposals, n_proposals = await _section(session, Proposal, "pending", auth.company_uuid, project_uuids, limit)
    tasks, n_tasks = await _section(session, Task, "to_verify", auth.company_uuid, project_uuids, limit)
    used = {r.projectUuid for r in (*proposals, *tasks)}
    names: dict[str, str] = {}
    if used:
        names = dict((await session.execute(select(Project.uuid, Project.name).where(Project.uuid.in_(used)))).all())

    prs = await summaries(session, auth.company_uuid, [t.uuid for t in tasks])
    now = utcnow_ms()

    def item(kind: str, r: Any) -> dict[str, Any]:
        out = {
            "type": kind,
            "uuid": r.uuid,
            "title": r.title,
            "projectUuid": r.projectUuid,
            "projectName": names.get(r.projectUuid, ""),
            "waitingSince": to_iso(r.updatedAt),
            "stale": now - r.updatedAt > STALE_AFTER,
        }
        if kind == "task":  # GitHub PR evidence: {count, merged (any), checks, reviews (worst)}
            out["pullRequests"] = prs.get(r.uuid, {"count": 0, "merged": False, "checks": "none", "reviews": "none"})
        return out

    return {
        "proposals": [item("proposal", r) for r in proposals],
        "tasks": [item("task", r) for r in tasks],
        "counts": {"proposals": n_proposals, "tasks": n_tasks},
    }
