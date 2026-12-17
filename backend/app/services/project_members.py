"""Project membership and visibility changes. Port of project-member.service.ts.

Every mutation runs under the project's lock (group first, then project), re-checks the operation inside the lock,
writes an Activity in the same transaction and only after COMMIT publishes the access-changed events.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError
from app.core.event_bus import event_bus
from app.core.response import ErrorCode, to_iso
from app.models.schema import Project, ProjectGroup, ProjectGroupMember, ProjectMember, User
from app.services.activity import ActivityParams, create_activity_in_tx
from app.services.project_access import (
    AccessScope,
    Actor,
    ProjectAccessDeniedError,
    ProjectNotFoundError,
    compute_project_access,
    implicit_group_admin,
    implicit_project_admin,
    is_project_member_role,
    is_project_visibility,
    level_at_least,
    membership_principal,
    require_project_access,
    require_project_operation,
    required_level_for_operation,
    resolve_inherited_access_level,
)
from app.services.project_access_preview import assert_access_confirmation
from app.services.project_visibility_preview import get_project_visibility_preview, lock_project_access

UNSET: Any = object()  # "argument not supplied" (JSON null is a real, different value)


def last_admin_error() -> ApiError:
    return ApiError(ErrorCode.BAD_REQUEST, "A project must keep at least one admin", 400)


def _bad(message: str) -> ApiError:
    return ApiError(ErrorCode.BAD_REQUEST, message, 400)


def _member_not_found() -> ApiError:
    return ApiError(ErrorCode.NOT_FOUND, "Member not found", 404)


@dataclass
class Locked:
    result: Any
    activity: tuple[str, dict[str, Any]] | None = None
    changed_user_uuids: list[str] | None = None
    extra: dict[str, Any] = field(default_factory=dict)


async def _assert_operation_under_lock(scope: AccessScope, project_uuid: str, op: str) -> Project:
    access = await compute_project_access(scope.session, scope.auth, project_uuid, scope)
    if access.project is None or access.level == "none":
        raise ProjectNotFoundError("project")
    if not level_at_least(access.level, required_level_for_operation(op, access.project.visibility)):  # type: ignore[arg-type]
        raise ProjectAccessDeniedError("Only project admins can perform this action")
    return access.project


async def _assert_admin_remains(session: AsyncSession, project_uuid: str) -> None:
    admins = (
        await session.execute(
            select(func.count())
            .select_from(ProjectMember)
            .where(ProjectMember.projectUuid == project_uuid, ProjectMember.role == "admin")
        )
    ).scalar_one()
    if admins > 0:
        return
    project = (
        await session.execute(select(Project.companyUuid, Project.groupUuid).where(Project.uuid == project_uuid))
    ).first()
    group_uuid = None
    if project is not None and project.groupUuid:
        group_uuid = (
            await session.execute(
                select(ProjectGroup.uuid).where(
                    ProjectGroup.companyUuid == project.companyUuid, ProjectGroup.uuid == project.groupUuid
                )
            )
        ).scalar_one_or_none()
    if project is not None and group_uuid:
        inherited_admins = (
            await session.execute(
                select(func.count())
                .select_from(ProjectGroupMember)
                .where(
                    ProjectGroupMember.companyUuid == project.companyUuid,
                    ProjectGroupMember.groupUuid == group_uuid,
                    ProjectGroupMember.role == "admin",
                )
            )
        ).scalar_one()
        if inherited_admins:
            return
        if await implicit_group_admin(session, project.companyUuid, group_uuid):
            return
    raise last_admin_error()


async def mutate_under_lock(
    session: AsyncSession,
    auth: Actor,
    project_uuid: str,
    op: str,
    fn: Callable[[AccessScope, Project], Awaitable[Locked]],
) -> Any:
    scope = AccessScope(session, auth)
    await require_project_operation(scope, project_uuid, op)  # type: ignore[arg-type]
    await lock_project_access(session, auth.company_uuid, project_uuid)
    project = await _assert_operation_under_lock(scope, project_uuid, op)
    out = await fn(scope, project)
    publish: Callable[[], None] | None = None
    if out.activity is not None:
        action, value = out.activity
        _, publish = await create_activity_in_tx(
            session,
            ActivityParams(
                company_uuid=auth.company_uuid,
                project_uuid=project_uuid,
                target_type="project",
                target_uuid=project_uuid,
                actor_type="agent" if auth.type == "agent" else "user",
                actor_uuid=auth.actor_uuid,
                action=action,
                value=value,
            ),
        )
    await session.commit()
    if out.changed_user_uuids is not None:
        scope.invalidate(project_uuid)
        event_bus.emit_project_access_changed(
            {"companyUuid": auth.company_uuid, "projectUuid": project_uuid, "userUuids": out.changed_user_uuids}
        )
        event_bus.emit_change(
            {
                "companyUuid": auth.company_uuid,
                "projectUuid": project_uuid,
                "entityType": "project",
                "entityUuid": project_uuid,
                "action": "updated",
                "actorUuid": auth.actor_uuid,
            }
        )
    if publish is not None:
        publish()
    return out.result


async def _active_user_exists(session: AsyncSession, company_uuid: str, user_uuid: str) -> bool:
    return (
        await session.execute(
            select(User.uuid).where(
                User.uuid == user_uuid,
                User.companyUuid == company_uuid,
                User.status == "active",
                User.deletedAt.is_(None),
            )
        )
    ).first() is not None


async def _find_member(session: AsyncSession, project_uuid: str, user_uuid: str) -> ProjectMember | None:
    return (
        await session.execute(
            select(ProjectMember)
            .where(ProjectMember.projectUuid == project_uuid, ProjectMember.userUuid == user_uuid)
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()


def _role_or_viewer(role: str) -> str:
    return role if is_project_member_role(role) else "viewer"


async def list_members(session: AsyncSession, auth: Actor, project_uuid: str) -> list[dict[str, Any]]:
    scope = AccessScope(session, auth)
    cu = auth.company_uuid
    project, _ = await require_project_access(scope, project_uuid, "viewer")
    members = list(
        (
            await session.execute(
                select(ProjectMember)
                .where(ProjectMember.projectUuid == project_uuid, ProjectMember.companyUuid == cu)
                .order_by(ProjectMember.createdAt.asc(), ProjectMember.id.asc())
            )
        ).scalars()
    )
    automatic_project_admin = await implicit_project_admin(session, cu, project_uuid, scope)
    wanted = {m.userUuid for m in members} | ({automatic_project_admin} if automatic_project_admin else set())
    users: dict[str, User] = {
        u.uuid: u
        for u in (await session.execute(select(User).where(User.companyUuid == cu, User.uuid.in_(wanted)))).scalars()
    }

    def ident(user_uuid: str) -> dict[str, Any]:
        u = users.get(user_uuid)
        return {
            "name": u.name if u else None,
            "email": u.email if u else None,
            "avatarSeed": u.avatarSeed if u else None,
        }

    direct_rows: list[dict[str, Any]] = []
    for m in members:
        row: dict[str, Any] = {
            "uuid": m.uuid,
            "userUuid": m.userUuid,
            **ident(m.userUuid),
            "role": "admin" if m.userUuid == automatic_project_admin else _role_or_viewer(m.role),
            "createdAt": to_iso(m.createdAt),
        }
        if m.userUuid == automatic_project_admin:
            row.update(
                source="project",
                directRole=_role_or_viewer(m.role),
                inheritedRole=None,
                effectiveRole="admin",
                implicit=True,
                automaticAdmin=True,
            )
        direct_rows.append(row)
    if automatic_project_admin and not any(m.userUuid == automatic_project_admin for m in members):
        direct_rows.insert(
            0,
            {
                "uuid": f"implicit:{project_uuid}:{automatic_project_admin}",
                "userUuid": automatic_project_admin,
                **ident(automatic_project_admin),
                "role": "admin",
                "createdAt": to_iso(project.createdAt),
                "source": "project",
                "directRole": None,
                "inheritedRole": None,
                "effectiveRole": "admin",
                "implicit": True,
                "automaticAdmin": True,
            },
        )
    if not project.groupUuid:
        return direct_rows
    group_exists = (
        await session.execute(
            select(ProjectGroup.uuid).where(ProjectGroup.companyUuid == cu, ProjectGroup.uuid == project.groupUuid)
        )
    ).first()
    if group_exists is None:
        return direct_rows
    inherited: list[dict[str, Any]] = [
        {"uuid": m.uuid, "userUuid": m.userUuid, "role": m.role, "createdAt": m.createdAt}
        for m in (
            await session.execute(
                select(ProjectGroupMember).where(
                    ProjectGroupMember.companyUuid == cu, ProjectGroupMember.groupUuid == project.groupUuid
                )
            )
        ).scalars()
    ]
    automatic_admin = await implicit_group_admin(session, cu, project.groupUuid, scope)
    if automatic_admin:
        existing = next((m for m in inherited if m["userUuid"] == automatic_admin), None)
        if existing is not None:
            existing["role"] = "admin"
        else:
            inherited.insert(
                0,
                {
                    "uuid": f"implicit:{project.groupUuid}:{automatic_admin}",
                    "userUuid": automatic_admin,
                    "role": "admin",
                    "createdAt": project.createdAt,
                },
            )
    for u in (
        await session.execute(
            select(User).where(User.companyUuid == cu, User.uuid.in_([m["userUuid"] for m in inherited]))
        )
    ).scalars():
        users[u.uuid] = u
    by_member: dict[str, dict[str, Any]] = {r["userUuid"]: r for r in direct_rows}
    inherited_by_user = {g["userUuid"]: g for g in inherited}
    for g in inherited:
        if g["userUuid"] not in by_member:
            by_member[g["userUuid"]] = {
                "uuid": f"inherited:{g['uuid']}",
                "userUuid": g["userUuid"],
                **ident(g["userUuid"]),
                "role": _role_or_viewer(g["role"]),
                "createdAt": to_iso(g["createdAt"]),
            }
    out: list[dict[str, Any]] = []
    for row in by_member.values():
        group_row = inherited_by_user.get(row["userUuid"])
        direct_row = next((r for r in direct_rows if r["userUuid"] == row["userUuid"]), None)
        if direct_row is None:
            direct = None
        elif "directRole" in direct_row:
            direct = direct_row["directRole"]
        else:
            direct = direct_row["role"]
        inherited_role = group_row["role"] if group_row and is_project_member_role(group_row["role"]) else None
        effective = (
            "admin"
            if row["userUuid"] == automatic_project_admin
            else resolve_inherited_access_level(project.visibility, direct, inherited_role)
        )
        merged = {
            **row,
            "role": effective,
            "source": "both" if direct and inherited_role else "group" if inherited_role else "project",
            "directRole": direct,
            "inheritedRole": inherited_role,
            "effectiveRole": effective,
        }
        if row["userUuid"] == automatic_admin:
            merged.update(implicit=True, automaticAdmin=True)
        out.append(merged)
    return out


def _check_role(role: Any) -> None:
    if not is_project_member_role(role):
        raise _bad(f"Invalid role: {role}")


async def add_member(
    session: AsyncSession, auth: Actor, project_uuid: str, user_uuid: str, role: str
) -> dict[str, Any]:
    _check_role(role)
    cu = auth.company_uuid

    async def work(scope: AccessScope, _project: Project) -> Locked:
        automatic = await implicit_project_admin(session, cu, project_uuid, scope)
        if automatic == user_uuid and role != "admin":
            raise _bad("Cannot remove or demote the automatic project Admin")
        if not await _active_user_exists(session, cu, user_uuid):
            raise _bad("User not found in this company")
        if await _find_member(session, project_uuid, user_uuid) is not None:
            raise ApiError(ErrorCode.CONFLICT, "User is already a member of this project", 409)
        member = ProjectMember(
            companyUuid=cu,
            projectUuid=project_uuid,
            userUuid=user_uuid,
            role=role,
            addedByUuid=membership_principal(auth),
        )
        session.add(member)
        await session.flush()
        changed = list(dict.fromkeys([user_uuid, *([automatic] if automatic and role == "admin" else [])]))
        return Locked(
            {"uuid": member.uuid, "userUuid": member.userUuid, "role": member.role},
            ("project_member_added", {"userUuid": user_uuid, "role": role}),
            changed,
        )

    return await mutate_under_lock(session, auth, project_uuid, "manage_members", work)  # type: ignore[no-any-return]


async def update_member_role(
    session: AsyncSession, auth: Actor, project_uuid: str, user_uuid: str, role: str
) -> dict[str, Any]:
    _check_role(role)
    cu = auth.company_uuid

    async def work(scope: AccessScope, _project: Project) -> Locked:
        automatic = await implicit_project_admin(session, cu, project_uuid, scope)
        if automatic == user_uuid and role != "admin":
            raise _bad("Cannot remove or demote the automatic project Admin")
        member = await _find_member(session, project_uuid, user_uuid)
        if member is None:
            raise _member_not_found()
        if member.role == role:
            return Locked({"uuid": member.uuid, "userUuid": user_uuid, "role": role})
        before = member.role
        if not level_at_least(before, role) and not await _active_user_exists(session, cu, user_uuid):
            raise _bad("User not found in this company")
        member.role = role
        await session.flush()
        if before == "admin":
            await _assert_admin_remains(session, project_uuid)
        changed = list(dict.fromkeys([user_uuid, *([automatic] if automatic and role == "admin" else [])]))
        return Locked(
            {"uuid": member.uuid, "userUuid": member.userUuid, "role": member.role},
            ("project_member_role_changed", {"userUuid": user_uuid, "fromRole": before, "toRole": role}),
            changed,
        )

    return await mutate_under_lock(session, auth, project_uuid, "manage_members", work)  # type: ignore[no-any-return]


async def remove_member(session: AsyncSession, auth: Actor, project_uuid: str, user_uuid: str) -> dict[str, Any]:
    cu = auth.company_uuid

    async def work(scope: AccessScope, _project: Project) -> Locked:
        if await implicit_project_admin(session, cu, project_uuid, scope) == user_uuid:
            raise _bad("Cannot remove or demote the automatic project Admin")
        member = await _find_member(session, project_uuid, user_uuid)
        if member is None:
            raise _member_not_found()
        member_uuid, role = member.uuid, member.role
        await session.delete(member)
        await session.flush()
        if role == "admin":
            await _assert_admin_remains(session, project_uuid)
        return Locked(
            {"uuid": member_uuid, "userUuid": user_uuid},
            ("project_member_removed", {"userUuid": user_uuid, "role": role}),
            [user_uuid],
        )

    return await mutate_under_lock(session, auth, project_uuid, "manage_members", work)  # type: ignore[no-any-return]


async def set_visibility(
    session: AsyncSession,
    auth: Actor,
    project_uuid: str,
    visibility: Any,
    confirmation_token: Any = UNSET,
    settings: dict[str, Any] | None = None,
) -> dict[str, Any]:
    settings = settings or {}
    if not is_project_visibility(visibility):
        raise _bad(f"Invalid visibility: {visibility}")
    principal = membership_principal(auth)
    if visibility == "private" and not principal:
        raise _bad("An agent without an owner cannot make a project private")
    cu = auth.company_uuid

    async def work(scope: AccessScope, project: Project) -> Locked:
        before = project.visibility
        if confirmation_token is not UNSET or before != visibility or settings:
            preview = await get_project_visibility_preview(scope, project_uuid, visibility)
            assert_access_confirmation(
                preview["confirmationToken"], None if confirmation_token is UNSET else confirmation_token
            )
        for key, value in settings.items():
            setattr(project, key, value)
        if before == visibility:
            await session.flush()
            return Locked({"uuid": project_uuid, "visibility": visibility})
        project.visibility = visibility
        await session.flush()
        if (
            visibility == "private"
            and principal
            and not project.groupUuid
            and not await implicit_project_admin(session, cu, project_uuid)
        ):
            existing = await _find_member(session, project_uuid, principal)
            if existing is not None:
                existing.role = "admin"
            else:
                session.add(
                    ProjectMember(
                        companyUuid=cu,
                        projectUuid=project_uuid,
                        userUuid=principal,
                        role="admin",
                        addedByUuid=principal,
                    )
                )
            await session.flush()
        return Locked(
            {"uuid": project_uuid, "visibility": visibility},
            ("project_visibility_changed", {"fromVisibility": before, "toVisibility": visibility}),
            [],
        )

    return await mutate_under_lock(session, auth, project_uuid, "change_visibility", work)  # type: ignore[no-any-return]
