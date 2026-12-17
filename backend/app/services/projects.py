"""Projects: list / create / read / update / delete. Port of the core of project.service.ts.

Creation of a project with per-agent working-directory preferences (`agentCwds`) is handled by `cwd_targets`
(project_agent_cwd.resolve_validated_preference); they are saved in the same transaction as the project.
"""

from typing import Any

from sqlalchemy import ColumnElement, and_, delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError
from app.core.event_bus import event_bus
from app.core.response import ErrorCode, to_iso
from app.models.hooks import utcnow_ms
from app.models.schema import (
    Activity,
    Document,
    Idea,
    Project,
    ProjectAgentCwdPreference,
    ProjectGroup,
    ProjectMember,
    Proposal,
    Task,
)
from app.services.activity import ActivityParams, create_activity_in_tx
from app.services.project_access import (
    AccessScope,
    Actor,
    ProjectAccessDeniedError,
    ProjectNotFoundError,
    accessible_project_clause,
    compute_project_access,
    level_at_least,
    require_group_operation,
)
from app.services.project_agent_cwd import add_preference_for_new_project, upsert_preference
from app.services.project_cascade import delete_projects_cascade, detach_idea_lineage_for_projects
from app.services.project_group_mutation import lock_groups
from app.services.project_visibility_preview import lock_project_access

DONE = ("done", "closed")


def _count(model: Any, *extra: ColumnElement[bool]) -> Any:
    return select(func.count()).where(model.projectUuid == Project.uuid, *extra).correlate(Project).scalar_subquery()


async def list_projects(
    session: AsyncSession, auth: Actor, page: int, page_size: int
) -> tuple[list[dict[str, Any]], int]:
    scope = AccessScope(session, auth)
    where = and_(Project.companyUuid == auth.company_uuid, await accessible_project_clause(scope))
    rows = (
        await session.execute(
            select(
                Project.uuid,
                Project.name,
                Project.description,
                Project.groupUuid,
                Project.visibility,
                Project.createdAt,
                Project.updatedAt,
                _count(Idea).label("ideas"),
                _count(Document).label("documents"),
                _count(Task).label("tasks"),
                _count(Task, Task.status.in_(DONE)).label("doneTasks"),
                _count(Proposal).label("proposals"),
            )
            .where(where)
            .order_by(Project.updatedAt.desc(), Project.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).all()
    total = (await session.execute(select(func.count()).select_from(Project).where(where))).scalar_one()
    data = [
        {
            "uuid": r.uuid,
            "name": r.name,
            "description": r.description,
            "groupUuid": r.groupUuid,
            "visibility": r.visibility,
            "createdAt": to_iso(r.createdAt),
            "updatedAt": to_iso(r.updatedAt),
            "counts": {
                "ideas": r.ideas,
                "documents": r.documents,
                "tasks": r.tasks,
                "doneTasks": r.doneTasks,
                "proposals": r.proposals,
            },
        }
        for r in rows
    ]
    return data, int(total)


async def get_project_counts(session: AsyncSession, company_uuid: str, project_uuid: str) -> dict[str, int] | None:
    row = (
        await session.execute(
            select(
                _count(Idea).label("ideas"),
                _count(Document).label("documents"),
                _count(Task).label("tasks"),
                _count(Proposal).label("proposals"),
                _count(Activity).label("activities"),
            )
            .select_from(Project)
            .where(Project.uuid == project_uuid, Project.companyUuid == company_uuid)
        )
    ).first()
    if row is None:
        return None
    return {k: int(getattr(row, k)) for k in ("ideas", "documents", "tasks", "proposals", "activities")}


async def get_project_row(session: AsyncSession, company_uuid: str, project_uuid: str) -> Project | None:
    return (
        await session.execute(
            select(Project)
            .where(Project.uuid == project_uuid, Project.companyUuid == company_uuid)
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()


async def guard_project_creation(
    session: AsyncSession,
    scope: AccessScope,
    group_uuid: str | None,
    visibility: str | None,
    created_by_uuid: str | None,
) -> str:
    resolved = visibility or "public"
    if group_uuid:
        await lock_groups(session, scope.auth.company_uuid, [group_uuid])
        access = await require_group_operation(scope, group_uuid, "create_project")
        assert access.group is not None
        resolved = visibility or ("private" if access.group.visibility == "private" else "public")
        if access.group.visibility == "private" and resolved == "public":
            raise ApiError(ErrorCode.BAD_REQUEST, "A private group cannot contain public projects", 400)
    if resolved == "private" and not created_by_uuid:
        raise ApiError(ErrorCode.BAD_REQUEST, "A private project requires a creator", 400)
    return resolved


async def create_project(
    session: AsyncSession,
    auth: Actor,
    *,
    name: str,
    description: str | None,
    group_uuid: str | None,
    visibility: str | None,
    created_by_uuid: str | None,
    cwd_targets: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """`cwd_targets`: already-validated {agentUuid, host, cwd} preferences saved for the creator with the project."""
    scope = AccessScope(session, auth)
    cu = auth.company_uuid
    resolved = await guard_project_creation(session, scope, group_uuid, visibility, created_by_uuid)
    project = Project(
        companyUuid=cu,
        name=name,
        description=description,
        groupUuid=group_uuid,
        visibility=resolved,
        createdByUuid=created_by_uuid,
    )
    session.add(project)
    await session.flush()
    if created_by_uuid:
        session.add(
            ProjectMember(
                companyUuid=cu,
                projectUuid=project.uuid,
                userUuid=created_by_uuid,
                role="admin",
                addedByUuid=created_by_uuid,
            )
        )
    for target in cwd_targets or []:
        await add_preference_for_new_project(session, cu, auth.actor_uuid, project.uuid, target)
    _, publish = await create_activity_in_tx(
        session,
        ActivityParams(
            company_uuid=cu,
            project_uuid=project.uuid,
            target_type="project",
            target_uuid=project.uuid,
            actor_type="agent" if auth.type == "agent" else "user",
            actor_uuid=auth.actor_uuid,
            action="created",
            value={"visibility": resolved},
        ),
    )
    await session.refresh(project)
    out = project_summary(project)
    await session.commit()
    publish()
    event_bus.emit_change(
        {
            "companyUuid": cu,
            "projectUuid": out["uuid"],
            "entityType": "project",
            "entityUuid": out["uuid"],
            "action": "created",
        }
    )
    return out


def project_summary(project: Project) -> dict[str, Any]:
    return {
        "uuid": project.uuid,
        "name": project.name,
        "description": project.description,
        "groupUuid": project.groupUuid,
        "visibility": project.visibility,
        "createdAt": to_iso(project.createdAt),
        "updatedAt": to_iso(project.updatedAt),
    }


async def lock_project_management(session: AsyncSession, scope: AccessScope, project_uuid: str) -> None:
    await lock_project_access(session, scope.auth.company_uuid, project_uuid)
    access = await compute_project_access(session, scope.auth, project_uuid, scope)
    if access.project is None:
        raise ProjectNotFoundError()
    if not level_at_least(access.level, "admin" if access.project.visibility == "private" else "editor"):
        raise ProjectAccessDeniedError("Only project Admins can manage this private project")


async def update_project(session: AsyncSession, auth: Actor, project_uuid: str, data: dict[str, Any]) -> Project | None:
    """`data` holds only the supplied fields (name, description). Returns the updated row, or None if absent."""
    cu = auth.company_uuid
    if (await get_project_row(session, cu, project_uuid)) is None:
        return None
    scope = AccessScope(session, auth)
    await lock_project_management(session, scope, project_uuid)
    project = await get_project_row(session, cu, project_uuid)
    assert project is not None
    for key, value in data.items():
        setattr(project, key, value)
    project.updatedAt = utcnow_ms()  # Prisma stamps @updatedAt even for an empty patch
    await session.commit()
    return project


async def update_project_with_agent_cwds(
    session: AsyncSession,
    auth: Actor,
    project_uuid: str,
    data: dict[str, Any],
    upserts: list[dict[str, str]],
    clears: list[str],
) -> Project | None:
    """updateProjectWithAgentCwds: name/description plus the caller's per-agent cwd preferences in ONE transaction.
    `upserts` are already-validated targets ({agentUuid, host, cwd}); `clears` are agent uuids. None if absent."""
    cu = auth.company_uuid
    if (await get_project_row(session, cu, project_uuid)) is None:
        return None
    await lock_project_management(session, AccessScope(session, auth), project_uuid)
    project = await get_project_row(session, cu, project_uuid)
    assert project is not None
    for key, value in data.items():
        setattr(project, key, value)
    project.updatedAt = utcnow_ms()
    for target in upserts:
        await upsert_preference(session, cu, auth.actor_uuid, project_uuid, target)
    if clears:
        await session.execute(
            delete(ProjectAgentCwdPreference).where(
                ProjectAgentCwdPreference.companyUuid == cu,
                ProjectAgentCwdPreference.userUuid == auth.actor_uuid,
                ProjectAgentCwdPreference.projectUuid == project_uuid,
                ProjectAgentCwdPreference.agentUuid.in_(clears),
            )
        )
    await session.commit()
    return project


async def delete_project(session: AsyncSession, auth: Actor, project_uuid: str) -> bool:
    cu = auth.company_uuid
    if (await get_project_row(session, cu, project_uuid)) is None:
        return False
    scope = AccessScope(session, auth)
    await lock_project_management(session, scope, project_uuid)
    group_uuid = (
        await session.execute(select(Project.groupUuid).where(Project.companyUuid == cu, Project.uuid == project_uuid))
    ).scalar_one_or_none()
    await detach_idea_lineage_for_projects(session, cu, [project_uuid])
    await delete_projects_cascade(session, [project_uuid])
    if group_uuid:
        await session.execute(
            update(ProjectGroup)
            .where(ProjectGroup.uuid == group_uuid)
            .values(accessVersion=ProjectGroup.accessVersion + 1, updatedAt=utcnow_ms())
            .execution_options(synchronize_session=False)
        )
    await session.commit()
    event_bus.emit_change(
        {
            "companyUuid": cu,
            "projectUuid": project_uuid,
            "entityType": "project",
            "entityUuid": project_uuid,
            "action": "deleted",
        }
    )
    return True
