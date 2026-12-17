"""Group visibility and project-move previews. Port of project-group-preview.service.ts.

Each preview answers "who gains/loses access if I do this?" and returns a confirmation token over every input it
read; the matching mutation recomputes the preview under its row locks and requires the token to still match.
"""

from typing import Any

from sqlalchemy import select

from app.core.errors import ApiError
from app.core.response import ErrorCode
from app.models.schema import Project, ProjectGroup, ProjectGroupMember, ProjectMember, User
from app.services.project_access import (
    AccessScope,
    GroupNotFoundError,
    ProjectAccessDeniedError,
    ProjectNotFoundError,
    compute_project_access,
    implicit_group_admin,
    implicit_project_admin,
    is_project_member_role,
    is_project_visibility,
    level_at_least,
    membership_principal,
    require_group_operation,
    resolve_inherited_access_level,
)
from app.services.project_access_preview import (
    PermissionChange,
    access_confirmation_token,
    company_access,
    retained_project_permission_changes,
    role_raises,
    summarize_access_changes,
)


async def get_group_visibility_preview(scope: AccessScope, group_uuid: str, visibility: str) -> dict[str, Any]:
    session, auth = scope.session, scope.auth
    if not is_project_visibility(visibility):
        raise ApiError(ErrorCode.BAD_REQUEST, "Invalid visibility", 400)
    cu = auth.company_uuid
    access = await require_group_operation(scope, group_uuid, "change_visibility")
    group = access.group
    assert group is not None
    projects = [
        {"uuid": r.uuid, "name": r.name, "visibility": r.visibility, "groupUuid": r.groupUuid}
        for r in (
            await session.execute(
                select(Project.uuid, Project.name, Project.visibility, Project.groupUuid)
                .where(Project.companyUuid == cu, Project.groupUuid == group_uuid)
                .order_by(Project.uuid.asc())
            )
        ).all()
    ]
    inherited = [
        {"userUuid": r.userUuid, "role": r.role}
        for r in (
            await session.execute(
                select(ProjectGroupMember.userUuid, ProjectGroupMember.role)
                .where(ProjectGroupMember.companyUuid == cu, ProjectGroupMember.groupUuid == group_uuid)
                .order_by(ProjectGroupMember.userUuid.asc())
            )
        ).all()
    ]
    users = (
        await session.execute(
            select(User.uuid, User.name, User.email).where(User.companyUuid == cu).order_by(User.uuid.asc())
        )
    ).all()
    project_uuids = [p["uuid"] for p in projects]
    direct = [
        {"projectUuid": r.projectUuid, "userUuid": r.userUuid, "role": r.role}
        for r in (
            await session.execute(
                select(ProjectMember.projectUuid, ProjectMember.userUuid, ProjectMember.role)
                .where(ProjectMember.companyUuid == cu, ProjectMember.projectUuid.in_(project_uuids))
                .order_by(ProjectMember.projectUuid.asc(), ProjectMember.userUuid.asc())
            )
        ).all()
    ]
    group_roles: dict[str, str] = {m["userUuid"]: m["role"] for m in inherited}
    implicit_admin_uuid = await implicit_group_admin(session, cu, group_uuid, scope)
    if implicit_admin_uuid:
        group_roles[implicit_admin_uuid] = "admin"
    before_child: set[str] = set()
    after_child: set[str] = set()
    permission_changes: list[PermissionChange] = []
    impacts: list[dict[str, Any]] = []
    for p in projects:
        after = "private" if visibility == "private" else p["visibility"]
        local = {m["userUuid"]: m["role"] for m in direct if m["projectUuid"] == p["uuid"]}
        changes: list[dict[str, Any]] = []
        for u in users:
            before_role = resolve_inherited_access_level(p["visibility"], local.get(u.uuid), group_roles.get(u.uuid))
            after_role = resolve_inherited_access_level(after, local.get(u.uuid), group_roles.get(u.uuid))
            permission_changes.extend(
                retained_project_permission_changes(u.uuid, before_role, after_role, p["visibility"], after)
            )
            if before_role != "none":
                before_child.add(u.uuid)
            if after_role != "none":
                after_child.add(u.uuid)
            if before_role != after_role:
                changes.append(
                    {
                        "userUuid": u.uuid,
                        "name": u.name,
                        "email": u.email,
                        "beforeRole": before_role,
                        "afterRole": after_role,
                    }
                )
        impacts.append(
            {
                "projectUuid": p["uuid"],
                "name": p["name"],
                "fromVisibility": p["visibility"],
                "visibility": after,
                "companyAccess": company_access(p["visibility"], after),
                "changes": changes,
            }
        )
    group_changes: list[dict[str, Any]] = []
    for u in users:
        role = group_roles.get(u.uuid)
        explicit = role if is_project_member_role(role) else None
        group_before = (
            ("admin" if explicit == "admin" else "editor")
            if group.visibility == "public"
            else explicit or ("viewer" if u.uuid in before_child else "none")
        )
        group_after = (
            ("admin" if explicit == "admin" else "editor")
            if visibility == "public"
            else explicit or ("viewer" if u.uuid in after_child else "none")
        )
        if group_before != group_after:
            group_changes.append({"userUuid": u.uuid, "beforeRole": group_before, "afterRole": group_after})
    settings_changes = (
        []
        if group.visibility == visibility
        else [PermissionChange(u.uuid, visibility == "public") for u in users if group_roles.get(u.uuid) == "editor"]
    )
    affected_projects = sum(1 for i in impacts if i["fromVisibility"] != i["visibility"] or i["changes"])
    return {
        "groupUuid": group_uuid,
        "fromVisibility": group.visibility,
        "visibility": visibility,
        "companyAccess": company_access(group.visibility, visibility),
        "projects": impacts,
        "summary": summarize_access_changes(
            [*group_changes, *(c for i in impacts for c in i["changes"])],
            affected_projects,
            [*settings_changes, *permission_changes],
        ),
        "confirmationToken": access_confirmation_token(
            {
                "operation": "group_visibility",
                "companyUuid": cu,
                "principal": membership_principal(auth),
                "actorType": auth.type,
                "actorUuid": auth.actor_uuid,
                "group": {"uuid": group.uuid, "visibility": group.visibility, "accessVersion": group.accessVersion},
                "visibility": visibility,
                "projects": projects,
                "direct": direct,
                "inherited": inherited,
                "implicitAdminUuid": implicit_admin_uuid,
                "users": [{"uuid": u.uuid} for u in users],
            }
        ),
    }


async def get_project_group_move_preview(
    scope: AccessScope, project_uuid: str, group_uuid: str | None
) -> dict[str, Any]:
    session, auth = scope.session, scope.auth
    cu = auth.company_uuid
    access = await compute_project_access(session, auth, project_uuid, scope)
    project, level = access.project, access.level
    if project is None:
        raise ProjectNotFoundError()
    if not level_at_least(level, "admin" if project.visibility == "private" else "editor"):
        raise ProjectAccessDeniedError()

    async def group_row(uuid: str | None) -> ProjectGroup | None:
        if not uuid:
            return None
        return (
            await session.execute(
                select(ProjectGroup)
                .where(ProjectGroup.companyUuid == cu, ProjectGroup.uuid == uuid)
                .limit(1)
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()

    source = await group_row(project.groupUuid)
    target = await group_row(group_uuid)
    if group_uuid and target is None:
        raise GroupNotFoundError()
    if target is not None:
        await require_group_operation(scope, target.uuid, "create_project")
    private_boundary = "private" in (
        project.visibility,
        source.visibility if source else None,
        target.visibility if target else None,
    )
    if private_boundary:
        if source is not None:
            await require_group_operation(scope, source.uuid, "change_visibility")
        elif not level_at_least(level, "admin"):
            raise ProjectAccessDeniedError()
        if target is not None:
            await require_group_operation(scope, target.uuid, "change_visibility")
    include_identities = level_at_least(level, "admin")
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
    group_uuids = list(dict.fromkeys(g.uuid for g in (source, target) if g is not None))
    inherited = [
        {"groupUuid": r.groupUuid, "userUuid": r.userUuid, "role": r.role}
        for r in (
            await session.execute(
                select(ProjectGroupMember.groupUuid, ProjectGroupMember.userUuid, ProjectGroupMember.role)
                .where(ProjectGroupMember.companyUuid == cu, ProjectGroupMember.groupUuid.in_(group_uuids))
                .order_by(ProjectGroupMember.groupUuid.asc(), ProjectGroupMember.userUuid.asc())
            )
        ).all()
    ]
    users = (
        await session.execute(
            select(User.uuid, User.name, User.email).where(User.companyUuid == cu).order_by(User.uuid.asc())
        )
    ).all()
    local = {m["userUuid"]: m["role"] for m in direct}
    before_group = {m["userUuid"]: m["role"] for m in inherited if source is not None and m["groupUuid"] == source.uuid}
    after_group = {m["userUuid"]: m["role"] for m in inherited if target is not None and m["groupUuid"] == target.uuid}
    source_admin = await implicit_group_admin(session, cu, source.uuid, scope) if source else None
    target_admin = await implicit_group_admin(session, cu, target.uuid, scope) if target else None
    project_admin = await implicit_project_admin(session, cu, project_uuid, scope)
    if source_admin:
        before_group[source_admin] = "admin"
    if target_admin:
        after_group[target_admin] = "admin"
    after_visibility = "private" if target is not None and target.visibility == "private" else project.visibility
    permission_changes: list[PermissionChange] = []
    changes: list[dict[str, Any]] = []
    for u in users:
        before_local = "admin" if u.uuid == project_admin else local.get(u.uuid)
        before_role = resolve_inherited_access_level(project.visibility, before_local, before_group.get(u.uuid))
        retained = (
            resolve_inherited_access_level("private", local.get(u.uuid), before_group.get(u.uuid))
            if target is None and source is not None
            else local.get(u.uuid)
        )
        after_local = "admin" if target is None and u.uuid == project_admin else retained
        after_role = resolve_inherited_access_level(after_visibility, after_local, after_group.get(u.uuid))
        permission_changes.extend(
            retained_project_permission_changes(u.uuid, before_role, after_role, project.visibility, after_visibility)
        )
        if before_role != after_role:
            change: dict[str, Any] = {"userUuid": u.uuid}
            if include_identities:
                change.update(name=u.name, email=u.email)
            change.update(beforeRole=before_role, afterRole=after_role)
            changes.append(change)
    if any(role_raises(c["beforeRole"], c["afterRole"]) for c in changes) and not level_at_least(level, "admin"):
        raise ProjectAccessDeniedError("Only source project Admins can confirm a move that expands access")
    moved = project.groupUuid != group_uuid
    return {
        "projectUuid": project_uuid,
        "name": project.name,
        "sourceGroupUuid": project.groupUuid,
        "groupUuid": group_uuid,
        "fromVisibility": project.visibility,
        "visibility": after_visibility,
        "companyAccess": company_access(project.visibility, after_visibility),
        "changes": changes,
        "summary": summarize_access_changes(
            changes, 1 if moved or project.visibility != after_visibility else 0, permission_changes
        ),
        "requiresConfirmation": bool(changes) or project.visibility != after_visibility or (private_boundary and moved),
        "confirmationToken": access_confirmation_token(
            {
                "operation": "project_group_move",
                "companyUuid": cu,
                "principal": membership_principal(auth),
                "actorType": auth.type,
                "actorUuid": auth.actor_uuid,
                "project": {
                    "uuid": project.uuid,
                    "name": project.name,
                    "visibility": project.visibility,
                    "groupUuid": project.groupUuid,
                },
                "source": (
                    {"uuid": source.uuid, "visibility": source.visibility, "accessVersion": source.accessVersion}
                    if source
                    else None
                ),
                "target": (
                    {"uuid": target.uuid, "visibility": target.visibility, "accessVersion": target.accessVersion}
                    if target
                    else None
                ),
                "groupUuid": group_uuid,
                "direct": direct,
                "inherited": inherited,
                "sourceImplicitAdminUuid": source_admin,
                "targetImplicitAdminUuid": target_admin,
                "projectImplicitAdminUuid": project_admin,
                "users": [{"uuid": u.uuid} for u in users],
            }
        ),
    }
