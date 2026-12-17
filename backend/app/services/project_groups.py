"""Project groups: create / read / list / update / delete, project moves and the group dashboard.
Port of project-group.service.ts.

A group has its own visibility and membership; a private group's Admins govern it, a public group is editable by
everyone in the company. Anything that changes who can see what (visibility, moving a project across a private
boundary) first requires the caller's confirmation token from the matching access preview.
"""

import math
from typing import Any

from sqlalchemy import ColumnElement, and_, delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError
from app.core.response import ErrorCode, to_iso
from app.models.hooks import utcnow_ms
from app.models.schema import (
    Activity,
    Idea,
    Project,
    ProjectGroup,
    ProjectGroupMember,
    Proposal,
    Task,
    User,
)
from app.services.project_access import (
    AccessScope,
    Actor,
    GroupAccessResult,
    GroupNotFoundError,
    ProjectAccessDeniedError,
    ProjectNotFoundError,
    accessible_group_clause,
    accessible_project_clause,
    compute_project_access,
    first_company_user,
    get_group_access,
    group_access_presentation,
    is_project_member_role,
    is_project_visibility,
    level_at_least,
    membership_principal,
    require_group_operation,
)
from app.services.project_access_preview import assert_access_confirmation
from app.services.project_cascade import delete_projects_cascade, detach_idea_lineage_for_projects
from app.services.project_group_mutation import (
    actor_type,
    audit_group,
    emit_group_change,
    group_auth,
    lock_groups,
    lock_projects,
    materialize_group_grants,
    publish_group_access,
)
from app.services.project_group_preview import get_group_visibility_preview, get_project_group_move_preview

UNSET: Any = object()  # "argument not supplied" (JSON null is a real, different value)


def _access_fields(access: GroupAccessResult) -> dict[str, Any]:
    assert access.group is not None
    return {
        "visibility": access.group.visibility,
        "accessLevel": access.level,
        "explicitRole": access.explicit_role,
        "canManage": access.can_manage,
        "canCreateProject": access.can_create_project,
        "accessInitialized": access.access_initialized,
        "implicitAdmin": access.implicit_admin,
    }


def _js_round(x: float) -> int:
    return math.floor(x + 0.5)  # Math.round rounds halves up; Python's round() is banker's


def _group_projects(scope: AccessScope, group_uuid: str, project_clause: ColumnElement[bool]) -> ColumnElement[bool]:
    return and_(Project.companyUuid == scope.auth.company_uuid, project_clause, Project.groupUuid == group_uuid)


async def create_project_group(
    session: AsyncSession,
    auth: Actor,
    *,
    name: str,
    description: str | None,
    visibility: str | None,
) -> dict[str, Any]:
    actor = group_auth(auth.company_uuid, auth)
    cu = actor.company_uuid
    principal = membership_principal(actor)
    vis = visibility if visibility is not None else "public"
    if not is_project_visibility(vis):
        raise ApiError(ErrorCode.BAD_REQUEST, "Invalid visibility", 400)
    if vis == "private" and not principal:
        raise ApiError(ErrorCode.BAD_REQUEST, "A private group requires an owner", 400)
    if (
        principal
        and (await session.execute(select(User.uuid).where(User.companyUuid == cu, User.uuid == principal))).first()
        is None
    ):
        raise ApiError(ErrorCode.NOT_FOUND, "Creator not found in this company", 404)
    group = ProjectGroup(
        companyUuid=cu,
        name=name,
        description=description if description is not None else "",
        visibility=vis,
        createdByUuid=principal,
        accessVersion=1 if principal else 0,
    )
    session.add(group)
    await session.flush()
    if principal:
        session.add(
            ProjectGroupMember(
                companyUuid=cu, groupUuid=group.uuid, userUuid=principal, role="admin", addedByUuid=principal
            )
        )
    await audit_group(session, actor, group.uuid, [], "group_created", {"visibility": vis})
    await session.refresh(group)
    await session.commit()
    emit_group_change(actor, group.uuid, "created")
    scope = AccessScope(session, actor)
    access = await get_group_access(scope, group.uuid)
    return {
        "uuid": group.uuid,
        "name": group.name,
        "description": group.description,
        "projectCount": 0,
        **_access_fields(access),
        "createdAt": to_iso(group.createdAt),
        "updatedAt": to_iso(group.updatedAt),
    }


async def update_project_group(
    session: AsyncSession,
    auth: Actor,
    group_uuid: str,
    *,
    name: Any = UNSET,
    description: Any = UNSET,
    visibility: Any = UNSET,
    confirmation_token: Any = None,
) -> dict[str, Any] | None:
    actor = group_auth(auth.company_uuid, auth)
    cu = actor.company_uuid
    if visibility is not UNSET and not is_project_visibility(visibility):
        raise ApiError(ErrorCode.BAD_REQUEST, "Invalid visibility", 400)
    scope = AccessScope(session, actor)
    if (await get_group_access(scope, group_uuid)).group is None:
        return None
    await lock_groups(session, cu, [group_uuid])
    current_access = await require_group_operation(scope, group_uuid, "manage_group")
    group = current_access.group
    assert group is not None
    before_visibility = group.visibility
    project_uuids = list(
        (
            await session.execute(
                select(Project.uuid)
                .where(Project.companyUuid == cu, Project.groupUuid == group_uuid)
                .order_by(Project.uuid.asc())
            )
        ).scalars()
    )
    await lock_projects(session, cu, project_uuids)
    access_changed = False
    if visibility is not UNSET:
        preview = await get_group_visibility_preview(scope, group_uuid, visibility)
        assert_access_confirmation(preview["confirmationToken"], confirmation_token)
        access_changed = visibility != before_visibility
        if visibility == "private" and visibility != before_visibility:
            await session.execute(
                update(Project)
                .where(Project.companyUuid == cu, Project.groupUuid == group_uuid, Project.visibility == "public")
                .values(visibility="private", updatedAt=utcnow_ms())
                .execution_options(synchronize_session=False)
            )
    if name is not UNSET:
        group.name = name
    if description is not UNSET:
        group.description = description
    if visibility is not UNSET:
        group.visibility = visibility
    if access_changed:
        group.accessVersion += 1
    group.updatedAt = utcnow_ms()  # Prisma stamps @updatedAt even when the patch is empty
    audit_value: dict[str, Any] = {}
    if visibility is not UNSET:
        audit_value.update(beforeVisibility=before_visibility, visibility=visibility)
    if name is not UNSET:
        audit_value["name"] = name
    if description is not UNSET:
        audit_value["description"] = description
    await audit_group(session, actor, group_uuid, project_uuids, "group_updated", audit_value)
    await session.commit()
    if access_changed:
        publish_group_access(scope, group_uuid, project_uuids)
    else:
        emit_group_change(actor, group_uuid, "updated")
    return await get_project_group(session, actor, group_uuid)


async def delete_project_group(
    session: AsyncSession, auth: Actor, group_uuid: str, delete_projects: bool = False
) -> bool:
    actor = group_auth(auth.company_uuid, auth)
    cu = actor.company_uuid
    scope = AccessScope(session, actor)
    if (await get_group_access(scope, group_uuid)).group is None:
        return False
    await lock_groups(session, cu, [group_uuid])
    await require_group_operation(scope, group_uuid, "delete_group")
    projects = list(
        (
            await session.execute(
                select(Project)
                .where(Project.companyUuid == cu, Project.groupUuid == group_uuid)
                .order_by(Project.uuid.asc())
            )
        ).scalars()
    )
    project_uuids = [p.uuid for p in projects]
    await lock_projects(session, cu, project_uuids)
    for project in projects:
        access = await compute_project_access(session, actor, project.uuid, scope)
        if access.project is None:
            raise ProjectNotFoundError()
        if not level_at_least(access.level, "admin" if project.visibility == "private" else "editor"):
            raise ProjectAccessDeniedError()
        if not delete_projects:
            await materialize_group_grants(session, actor, group_uuid, project.uuid)
    await audit_group(session, actor, group_uuid, project_uuids, "group_deleted", {"deleteProjects": delete_projects})
    if delete_projects:
        await detach_idea_lineage_for_projects(session, cu, project_uuids)
        await delete_projects_cascade(session, project_uuids)
    else:
        await session.execute(
            update(Project)
            .where(Project.companyUuid == cu, Project.groupUuid == group_uuid)
            .values(groupUuid=None, updatedAt=utcnow_ms())
            .execution_options(synchronize_session=False)
        )
    # no foreign keys: the group's memberships go with it (a Prisma cascade in legacy)
    await session.execute(delete(ProjectGroupMember).where(ProjectGroupMember.groupUuid == group_uuid))
    await session.execute(delete(ProjectGroup).where(ProjectGroup.uuid == group_uuid))
    await session.commit()
    publish_group_access(scope, group_uuid, project_uuids)
    emit_group_change(actor, group_uuid, "deleted")
    return True


async def get_project_group(session: AsyncSession, auth: Actor, group_uuid: str) -> dict[str, Any] | None:
    scope = AccessScope(session, auth)
    access = await get_group_access(scope, group_uuid)
    group = access.group
    if group is None:
        return None
    where = _group_projects(scope, group_uuid, await accessible_project_clause(scope))
    projects = (
        await session.execute(
            select(Project.uuid, Project.name, Project.description)
            .where(where)
            .order_by(Project.updatedAt.desc(), Project.id.desc())
        )
    ).all()
    return {
        "uuid": group.uuid,
        "name": group.name,
        "description": group.description,
        "projectCount": len(projects),
        **_access_fields(access),
        "projects": [{"uuid": p.uuid, "name": p.name, "description": p.description} for p in projects],
        "createdAt": to_iso(group.createdAt),
        "updatedAt": to_iso(group.updatedAt),
    }


async def list_project_groups(session: AsyncSession, auth: Actor) -> dict[str, Any]:
    scope = AccessScope(session, auth)
    cu = auth.company_uuid
    project_clause = await accessible_project_clause(scope)
    groups = list(
        (
            await session.execute(
                select(ProjectGroup)
                .where(await accessible_group_clause(scope))
                .order_by(ProjectGroup.createdAt.asc(), ProjectGroup.id.asc())
                .execution_options(populate_existing=True)
            )
        ).scalars()
    )
    group_uuids = [g.uuid for g in groups]
    counts: dict[str | None, int] = {}
    if group_uuids:
        counts = {
            r.groupUuid: r.n
            for r in (
                await session.execute(
                    select(Project.groupUuid, func.count().label("n"))
                    .where(Project.companyUuid == cu, project_clause, Project.groupUuid.in_(group_uuids))
                    .group_by(Project.groupUuid)
                )
            ).all()
        }
    principal = membership_principal(auth)
    first_user = await first_company_user(session, cu, scope)
    members: list[Any] = []
    if group_uuids:
        member_filter = [ProjectGroupMember.role == "admin"]
        if principal:
            member_filter.append(ProjectGroupMember.userUuid == principal)
        members = list(
            (
                await session.execute(
                    select(ProjectGroupMember.groupUuid, ProjectGroupMember.userUuid, ProjectGroupMember.role).where(
                        ProjectGroupMember.companyUuid == cu,
                        ProjectGroupMember.groupUuid.in_(group_uuids),
                        or_(*member_filter),
                    )
                )
            ).all()
        )
    result: list[dict[str, Any]] = []
    for g in groups:
        role = next((m.role for m in members if m.groupUuid == g.uuid and m.userUuid == principal), None)
        has_admin = any(m.groupUuid == g.uuid and m.role == "admin" for m in members)
        is_automatic = not has_admin and principal is not None and principal == first_user
        explicit = "admin" if is_automatic else (role if is_project_member_role(role) else None)
        if g.visibility == "private" and not explicit and not counts.get(g.uuid):
            continue
        presentation = group_access_presentation(g, explicit, has_admin or first_user is not None, is_automatic)  # type: ignore[arg-type]
        result.append(
            {
                "uuid": g.uuid,
                "name": g.name,
                "description": g.description,
                "projectCount": counts.get(g.uuid, 0),
                **_access_fields(presentation),
                "createdAt": to_iso(g.createdAt),
                "updatedAt": to_iso(g.updatedAt),
            }
        )
    ungrouped = (
        await session.execute(
            select(func.count())
            .select_from(Project)
            .where(Project.companyUuid == cu, project_clause, Project.groupUuid.is_(None))
        )
    ).scalar_one()
    return {"groups": result, "total": len(result), "ungroupedCount": ungrouped}


async def move_project_to_group(
    session: AsyncSession,
    auth: Actor,
    project_uuid: str,
    target_group_uuid: str | None,
    confirmation_token: Any = UNSET,
) -> dict[str, Any]:
    actor = group_auth(auth.company_uuid, auth)
    cu = actor.company_uuid
    scope = AccessScope(session, actor)
    initial = await compute_project_access(session, actor, project_uuid, scope)
    if initial.project is None:
        raise ProjectNotFoundError()
    source_group_uuid = initial.project.groupUuid
    await lock_groups(session, cu, [source_group_uuid, target_group_uuid])
    await lock_projects(session, cu, [project_uuid])
    locked = (
        await session.execute(
            select(Project)
            .where(Project.companyUuid == cu, Project.uuid == project_uuid)
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if locked is None:
        raise ProjectNotFoundError()
    if locked.groupUuid != source_group_uuid:
        raise ApiError(ErrorCode.CONFLICT, "Project group changed; review a fresh access preview", 409)
    preview = await get_project_group_move_preview(scope, project_uuid, target_group_uuid)
    if preview["requiresConfirmation"] or confirmation_token is not UNSET:
        assert_access_confirmation(
            preview["confirmationToken"], None if confirmation_token is UNSET else confirmation_token
        )
    if locked.groupUuid == target_group_uuid:
        await session.commit()
        return _moved(locked)
    if not target_group_uuid and locked.groupUuid:
        source = (
            await session.execute(
                select(ProjectGroup.uuid).where(ProjectGroup.companyUuid == cu, ProjectGroup.uuid == locked.groupUuid)
            )
        ).first()
        if source is not None:  # a dangling reference (group already gone) has nothing to materialise
            await materialize_group_grants(session, actor, source.uuid, project_uuid)
    previous_group = locked.groupUuid
    locked.groupUuid = target_group_uuid
    locked.visibility = preview["visibility"]
    for uuid in dict.fromkeys(u for u in (previous_group, target_group_uuid) if u):
        changed = await session.execute(
            update(ProjectGroup)
            .where(ProjectGroup.companyUuid == cu, ProjectGroup.uuid == uuid)
            .values(accessVersion=ProjectGroup.accessVersion + 1, updatedAt=utcnow_ms())
            .execution_options(synchronize_session=False)
        )
        if changed.rowcount == 0:  # type: ignore[attr-defined]
            if uuid == target_group_uuid:
                raise GroupNotFoundError()
            continue
        await audit_group(
            session,
            actor,
            uuid,
            [],
            "project_moved",
            {
                "projectUuid": project_uuid,
                "sourceGroupUuid": previous_group,
                "groupUuid": target_group_uuid,
                "visibility": preview["visibility"],
            },
        )
    session.add(
        Activity(
            companyUuid=cu,
            projectUuid=project_uuid,
            targetType="project",
            targetUuid=project_uuid,
            actorType=actor_type(actor),
            actorUuid=actor.actor_uuid,
            action="project_group_changed",
            value={"groupUuid": target_group_uuid, "visibility": preview["visibility"]},
        )
    )
    await session.flush()
    result = _moved(locked)
    await session.commit()
    refresh_group = target_group_uuid or previous_group or ""
    publish_group_access(scope, refresh_group, [project_uuid])
    if previous_group and previous_group != refresh_group:
        publish_group_access(scope, previous_group, [])
    return result


def _moved(project: Project) -> dict[str, Any]:
    return {
        "uuid": project.uuid,
        "name": project.name,
        "groupUuid": project.groupUuid,
        "visibility": project.visibility,
    }


async def get_group_dashboard(session: AsyncSession, auth: Actor, group_uuid: str) -> dict[str, Any] | None:
    scope = AccessScope(session, auth)
    cu = auth.company_uuid
    access = await get_group_access(scope, group_uuid)
    group = access.group
    if group is None:
        return None
    where = _group_projects(scope, group_uuid, await accessible_project_clause(scope))
    projects = (await session.execute(select(Project.uuid, Project.name, Project.visibility).where(where))).all()
    group_info = {
        "uuid": group.uuid,
        "name": group.name,
        "description": group.description,
        **_access_fields(access),
    }
    if not projects:
        return {
            "group": group_info,
            "stats": {
                "projectCount": 0,
                "totalTasks": 0,
                "completedTasks": 0,
                "completionRate": 0,
                "openIdeas": 0,
                "activeProposals": 0,
            },
            "projects": [],
            "recentActivity": [],
        }
    uuids = [p.uuid for p in projects]

    async def count(model: Any, *extra: ColumnElement[bool]) -> int:
        return int(
            (
                await session.execute(
                    select(func.count())
                    .select_from(model)
                    .where(model.projectUuid.in_(uuids), model.companyUuid == cu, *extra)
                )
            ).scalar_one()
        )

    done = ("done", "closed")
    total_tasks = await count(Task)
    completed_tasks = await count(Task, Task.status.in_(done))
    open_ideas = await count(Idea, Idea.status.in_(("open", "elaborating")))
    active_proposals = await count(Proposal, Proposal.status.in_(("draft", "pending")))

    async def per_project(*extra: ColumnElement[bool]) -> dict[str, int]:
        rows = await session.execute(
            select(Task.projectUuid, func.count().label("n"))
            .where(Task.projectUuid.in_(uuids), Task.companyUuid == cu, *extra)
            .group_by(Task.projectUuid)
        )
        return {r.projectUuid: r.n for r in rows.all()}

    task_counts = await per_project()
    done_counts = await per_project(Task.status.in_(done))
    project_stats = []
    for p in projects:
        tc, dc = task_counts.get(p.uuid, 0), done_counts.get(p.uuid, 0)
        project_stats.append(
            {
                "uuid": p.uuid,
                "name": p.name,
                "visibility": p.visibility or "public",
                "taskCount": tc,
                "completionRate": _js_round(dc / tc * 100) if tc > 0 else 0,
            }
        )
    activities = list(
        (
            await session.execute(
                select(Activity)
                .where(Activity.projectUuid.in_(uuids), Activity.companyUuid == cu)
                .order_by(Activity.createdAt.desc(), Activity.id.desc())
                .limit(20)
            )
        ).scalars()
    )
    user_uuids = {a.actorUuid for a in activities if a.actorType == "user"}
    seeds: dict[str, str | None] = {}
    if user_uuids:
        seeds = {
            r.uuid: r.avatarSeed
            for r in (
                await session.execute(
                    select(User.uuid, User.avatarSeed).where(User.companyUuid == cu, User.uuid.in_(user_uuids))
                )
            ).all()
        }
    names = {p.uuid: p.name for p in projects}
    recent: list[dict[str, Any]] = []
    for a in activities:
        row: dict[str, Any] = {
            "uuid": a.uuid,
            "projectUuid": a.projectUuid,
            "projectName": names.get(a.projectUuid, "Unknown"),
            "targetType": a.targetType,
            "targetUuid": a.targetUuid,
            "action": a.action,
            "value": a.value,
            "actorType": a.actorType,
            "actorUuid": a.actorUuid,
        }
        if a.actorType == "user":
            row["actorAvatarSeed"] = seeds.get(a.actorUuid)
        row["createdAt"] = to_iso(a.createdAt)
        recent.append(row)
    return {
        "group": group_info,
        "stats": {
            "projectCount": len(projects),
            "totalTasks": total_tasks,
            "completedTasks": completed_tasks,
            "completionRate": _js_round(completed_tasks / total_tasks * 100) if total_tasks > 0 else 0,
            "openIdeas": open_ideas,
            "activeProposals": active_proposals,
        },
        "projects": project_stats,
        "recentActivity": recent,
    }
