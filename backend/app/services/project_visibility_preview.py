"""Project-level lock + visibility preview. Port of lockProjectAccess / getProjectVisibilityPreview
(project-access-preview.service.ts). Group-level previews live in project_group_preview.py.
"""

from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError
from app.core.response import ErrorCode
from app.models.schema import Project, ProjectGroup, ProjectGroupMember, ProjectMember, User
from app.services.project_access import (
    AccessScope,
    ProjectAccessDeniedError,
    ProjectNotFoundError,
    compute_project_access,
    implicit_group_admin,
    implicit_project_admin,
    is_project_visibility,
    level_at_least,
    membership_principal,
    resolve_inherited_access_level,
)
from app.services.project_access_preview import (
    PermissionChange,
    access_confirmation_token,
    company_access,
    retained_project_permission_changes,
    summarize_access_changes,
)


async def _group_uuid_of(session: AsyncSession, company_uuid: str, project_uuid: str) -> str | None:
    row = (
        await session.execute(
            select(Project.groupUuid).where(Project.companyUuid == company_uuid, Project.uuid == project_uuid)
        )
    ).first()
    if row is None:
        raise ProjectNotFoundError()
    return str(row.groupUuid) if row.groupUuid else None


async def lock_project_access(session: AsyncSession, company_uuid: str, project_uuid: str) -> None:
    """Lock order is group then project everywhere. If a move changed the group between the first read and lock
    acquisition, abort rather than authorise against a group whose membership lock we do not hold."""
    group_uuid = await _group_uuid_of(session, company_uuid, project_uuid)
    if group_uuid:
        await session.execute(
            text('SELECT uuid FROM "ProjectGroup" WHERE uuid = :u AND "companyUuid" = :c FOR UPDATE'),
            {"u": group_uuid, "c": company_uuid},
        )
    await session.execute(
        text('SELECT uuid FROM "Project" WHERE uuid = :u AND "companyUuid" = :c FOR UPDATE'),
        {"u": project_uuid, "c": company_uuid},
    )
    if await _group_uuid_of(session, company_uuid, project_uuid) != group_uuid:
        raise ApiError(ErrorCode.CONFLICT, "Project group changed; retry with a fresh access preview", 409)


async def get_project_visibility_preview(scope: AccessScope, project_uuid: str, visibility: str) -> dict[str, Any]:
    session, auth = scope.session, scope.auth
    if not is_project_visibility(visibility):
        raise ApiError(ErrorCode.BAD_REQUEST, "Invalid visibility", 400)
    cu = auth.company_uuid
    access = await compute_project_access(session, auth, project_uuid, scope)
    project = access.project
    if project is None:
        raise ProjectNotFoundError()
    if not level_at_least(access.level, "admin"):
        raise ProjectAccessDeniedError()
    group_row = None
    if project.groupUuid:
        group_row = (
            await session.execute(
                select(ProjectGroup.uuid, ProjectGroup.visibility, ProjectGroup.accessVersion).where(
                    ProjectGroup.companyUuid == cu, ProjectGroup.uuid == project.groupUuid
                )
            )
        ).first()
    group = (
        {"uuid": group_row.uuid, "visibility": group_row.visibility, "accessVersion": group_row.accessVersion}
        if group_row
        else None
    )
    if visibility == "public" and group is not None and group["visibility"] == "private":
        raise ApiError(ErrorCode.BAD_REQUEST, "A private group cannot contain public projects", 400)
    direct = [
        {"userUuid": r.userUuid, "role": r.role}
        for r in (
            await session.execute(
                select(ProjectMember.userUuid, ProjectMember.role)
                .where(ProjectMember.companyUuid == cu, ProjectMember.projectUuid == project_uuid)
                .order_by(ProjectMember.userUuid.asc())
            )
        ).all()
    ]
    inherited: list[dict[str, Any]] = []
    if project.groupUuid:
        inherited = [
            {"userUuid": r.userUuid, "role": r.role}
            for r in (
                await session.execute(
                    select(ProjectGroupMember.userUuid, ProjectGroupMember.role)
                    .where(ProjectGroupMember.companyUuid == cu, ProjectGroupMember.groupUuid == project.groupUuid)
                    .order_by(ProjectGroupMember.userUuid.asc())
                )
            ).all()
        ]
    users = (
        await session.execute(
            select(User.uuid, User.name, User.email).where(User.companyUuid == cu).order_by(User.uuid.asc())
        )
    ).all()
    local_roles: dict[str, str] = {m["userUuid"]: m["role"] for m in direct}
    group_roles: dict[str, str] = {m["userUuid"]: m["role"] for m in inherited}
    implicit_admin = await implicit_group_admin(session, cu, group["uuid"], scope) if group else None
    project_implicit_admin = await implicit_project_admin(session, cu, project_uuid, scope)
    if implicit_admin:
        group_roles[implicit_admin] = "admin"
    if project_implicit_admin:
        local_roles[project_implicit_admin] = "admin"
    changes: list[dict[str, Any]] = []
    permission_changes: list[PermissionChange] = []
    for u in users:
        local, group_role = local_roles.get(u.uuid), group_roles.get(u.uuid)
        before = resolve_inherited_access_level(project.visibility, local, group_role)
        after = resolve_inherited_access_level(visibility, local, group_role)
        permission_changes.extend(
            retained_project_permission_changes(u.uuid, before, after, project.visibility, visibility)
        )
        if before != after:
            changes.append(
                {"userUuid": u.uuid, "name": u.name, "email": u.email, "beforeRole": before, "afterRole": after}
            )
    return {
        "projectUuid": project_uuid,
        "name": project.name,
        "fromVisibility": project.visibility,
        "visibility": visibility,
        "companyAccess": company_access(project.visibility, visibility),
        "changes": changes,
        "summary": summarize_access_changes(changes, 1 if project.visibility != visibility else 0, permission_changes),
        "confirmationToken": access_confirmation_token(
            {
                "operation": "project_visibility",
                "companyUuid": cu,
                "principal": membership_principal(auth),
                "actorType": auth.type,
                "actorUuid": auth.actor_uuid,
                "project": {"uuid": project.uuid, "visibility": project.visibility, "groupUuid": project.groupUuid},
                "visibility": visibility,
                "group": group,
                "direct": direct,
                "inherited": inherited,
                "implicitAdminUuid": implicit_admin,
                "projectImplicitAdminUuid": project_implicit_admin,
                "users": [{"uuid": u.uuid} for u in users],
            }
        ),
    }
