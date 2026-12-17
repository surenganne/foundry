"""Per-user project quick access (recent + pinned). Port of src/services/project-visit.service.ts.

Callers: app/api/project_visits.py. Data: ProjectVisit (one row per user+project; pinnedAt set = pinned), read together
with the Project rows the user can see and their ProjectGroup names. Writes are skipped for projects the user cannot see
(forged or foreign UUIDs leak nothing). Pinned order = pinnedAt asc; recent = lastVisitedAt desc, stale rows dropped
before the cap of 5.
"""

import uuid as uuid_lib
from typing import Any

from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.context import UserAuthContext
from app.models.hooks import utcnow_ms
from app.models.schema import Project, ProjectGroup, ProjectVisit
from app.services.project_access import AccessScope, accessible_project_clause
from app.services.project_group_mutation import group_auth

RECENT_LIMIT = 5


def _scope(session: AsyncSession, company_uuid: str, user_uuid: str) -> AccessScope:
    auth = UserAuthContext(company_uuid=company_uuid, actor_uuid=user_uuid)
    return AccessScope(session, group_auth(company_uuid, auth))


async def _visible(session: AsyncSession, company_uuid: str, user_uuid: str, project_uuid: str) -> bool:
    clause = await accessible_project_clause(_scope(session, company_uuid, user_uuid))
    return await session.scalar(select(Project.uuid).where(clause, Project.uuid == project_uuid)) is not None


async def _upsert(
    session: AsyncSession,
    company_uuid: str,
    user_uuid: str,
    project_uuid: str,
    on_conflict: dict[str, Any],
    **create: Any,
) -> None:
    now = utcnow_ms()
    stmt = pg_insert(ProjectVisit).values(
        uuid=str(uuid_lib.uuid4()),
        companyUuid=company_uuid,
        userUuid=user_uuid,
        projectUuid=project_uuid,
        updatedAt=now,
        **create,
    )
    await session.execute(
        stmt.on_conflict_do_update(
            index_elements=[ProjectVisit.userUuid, ProjectVisit.projectUuid], set_={**on_conflict, "updatedAt": now}
        )
    )
    await session.commit()


async def record_visit(session: AsyncSession, company_uuid: str, user_uuid: str, project_uuid: str) -> None:
    if not await _visible(session, company_uuid, user_uuid, project_uuid):
        return
    now = utcnow_ms()
    await _upsert(session, company_uuid, user_uuid, project_uuid, {"lastVisitedAt": now}, lastVisitedAt=now)


async def pin_project(session: AsyncSession, company_uuid: str, user_uuid: str, project_uuid: str) -> None:
    if not await _visible(session, company_uuid, user_uuid, project_uuid):
        return
    pinned = await session.scalar(
        select(ProjectVisit.pinnedAt).where(
            ProjectVisit.userUuid == user_uuid, ProjectVisit.projectUuid == project_uuid
        )
    )
    if pinned is not None:  # re-pinning keeps the original pin order
        return
    now = utcnow_ms()
    await _upsert(session, company_uuid, user_uuid, project_uuid, {"pinnedAt": now}, pinnedAt=now, lastVisitedAt=now)


async def unpin_project(session: AsyncSession, company_uuid: str, user_uuid: str, project_uuid: str) -> None:
    await session.execute(
        update(ProjectVisit)
        .where(
            ProjectVisit.companyUuid == company_uuid,
            ProjectVisit.userUuid == user_uuid,
            ProjectVisit.projectUuid == project_uuid,
        )
        .values(pinnedAt=None, updatedAt=utcnow_ms())
    )
    await session.commit()


async def forget_visit(session: AsyncSession, company_uuid: str, user_uuid: str, project_uuid: str) -> None:
    """Remove from recent. Pinned rows are never deleted (only unpin removes them)."""
    await session.execute(
        delete(ProjectVisit).where(
            ProjectVisit.companyUuid == company_uuid,
            ProjectVisit.userUuid == user_uuid,
            ProjectVisit.projectUuid == project_uuid,
            ProjectVisit.pinnedAt.is_(None),
        )
    )
    await session.commit()


async def get_sidebar_quick_access(session: AsyncSession, company_uuid: str, user_uuid: str) -> dict[str, Any]:
    base = (ProjectVisit.companyUuid == company_uuid, ProjectVisit.userUuid == user_uuid)
    pinned = (
        await session.scalars(
            select(ProjectVisit.projectUuid)
            .where(*base, ProjectVisit.pinnedAt.is_not(None))
            .order_by(ProjectVisit.pinnedAt)
        )
    ).all()
    recent = (
        await session.scalars(
            select(ProjectVisit.projectUuid)
            .where(*base, ProjectVisit.pinnedAt.is_(None))
            .order_by(ProjectVisit.lastVisitedAt.desc())
        )
    ).all()
    uuids = list(dict.fromkeys([*pinned, *recent]))
    clause = await accessible_project_clause(_scope(session, company_uuid, user_uuid))
    projects = {
        p.uuid: p for p in (await session.scalars(select(Project).where(clause, Project.uuid.in_(uuids)))).all()
    }
    group_uuids = list({p.groupUuid for p in projects.values() if p.groupUuid})
    groups = {
        g.uuid: g.name
        for g in (
            await session.scalars(
                select(ProjectGroup).where(ProjectGroup.companyUuid == company_uuid, ProjectGroup.uuid.in_(group_uuids))
            )
        ).all()
    }

    def ref(p: Project) -> dict[str, Any]:
        return {
            "uuid": p.uuid,
            "name": p.name,
            "visibility": p.visibility or "public",
            "groupUuid": p.groupUuid,
            "groupName": groups.get(p.groupUuid) if p.groupUuid else None,
        }

    live_recent = [projects[u] for u in recent if u in projects][:RECENT_LIMIT]
    return {"pinned": [ref(projects[u]) for u in pinned if u in projects], "recent": [ref(p) for p in live_recent]}
