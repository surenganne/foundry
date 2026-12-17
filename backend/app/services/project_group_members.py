"""Project-group membership. Port of project-group-member.service.ts.

Rules pinned from legacy: `manage_members` is required before AND inside the lock; granting access needs an active,
non-deleted user of the same company; the computed ("automatic") group Admin can neither be removed nor demoted; the
last stored group Admin cannot be removed or demoted; every change bumps `ProjectGroup.accessVersion` (which
invalidates outstanding access-preview tokens) and writes an audit comment.
"""

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError
from app.core.response import ErrorCode, to_iso
from app.models.schema import Project, ProjectGroup, ProjectGroupMember, User
from app.services.project_access import (
    AccessScope,
    Actor,
    implicit_group_admin,
    is_project_member_role,
    level_at_least,
    membership_principal,
    require_group_operation,
)
from app.services.project_group_mutation import audit_group, lock_groups, publish_group_access


async def list_group_members(session: AsyncSession, auth: Actor, group_uuid: str) -> list[dict[str, Any]]:
    scope = AccessScope(session, auth)
    access = await require_group_operation(scope, group_uuid, "read_members")
    group = access.group
    assert group is not None
    cu = auth.company_uuid
    members = list(
        (
            await session.execute(
                select(ProjectGroupMember)
                .where(ProjectGroupMember.companyUuid == cu, ProjectGroupMember.groupUuid == group_uuid)
                .order_by(ProjectGroupMember.createdAt.asc(), ProjectGroupMember.id.asc())
            )
        ).scalars()
    )
    automatic_admin = await implicit_group_admin(session, cu, group_uuid)
    wanted = {m.userUuid for m in members} | ({automatic_admin} if automatic_admin else set())
    users = {
        u.uuid: u
        for u in (await session.execute(select(User).where(User.companyUuid == cu, User.uuid.in_(wanted)))).scalars()
    }

    def identity(user_uuid: str) -> dict[str, Any]:
        u = users.get(user_uuid)
        return {
            "name": u.name if u else None,
            "email": (u.email if u else None) or "",
            "avatarSeed": u.avatarSeed if u else None,
        }

    rows: list[dict[str, Any]] = []
    for m in members:
        row: dict[str, Any] = {
            "uuid": m.uuid,
            "userUuid": m.userUuid,
            "role": "admin" if m.userUuid == automatic_admin else m.role,
            **identity(m.userUuid),
            "addedByUuid": m.addedByUuid,
            "createdAt": to_iso(m.createdAt),
            "updatedAt": to_iso(m.updatedAt),
        }
        if m.userUuid == automatic_admin:
            row.update(implicit=True, automaticAdmin=True, directRole=m.role, effectiveRole="admin")
        rows.append(row)
    if automatic_admin and not any(m.userUuid == automatic_admin for m in members):
        rows.insert(
            0,
            {
                "uuid": f"implicit:{group_uuid}:{automatic_admin}",
                "userUuid": automatic_admin,
                "role": "admin",
                **identity(automatic_admin),
                "addedByUuid": None,
                "createdAt": to_iso(group.createdAt),
                "updatedAt": to_iso(group.updatedAt),
                "implicit": True,
                "automaticAdmin": True,
                "directRole": None,
                "effectiveRole": "admin",
            },
        )
    return rows


async def _mutate_member(
    session: AsyncSession, auth: Actor, group_uuid: str, user_uuid: str, role: str | None, *, create: bool
) -> dict[str, Any]:
    if role is not None and not is_project_member_role(role):
        raise ApiError(ErrorCode.BAD_REQUEST, "Invalid member role", 400)
    scope = AccessScope(session, auth)
    cu = auth.company_uuid
    await require_group_operation(scope, group_uuid, "manage_members")
    await lock_groups(session, cu, [group_uuid])
    await require_group_operation(scope, group_uuid, "manage_members")
    automatic_admin = await implicit_group_admin(session, cu, group_uuid)
    existing = (
        await session.execute(
            select(ProjectGroupMember)
            .where(ProjectGroupMember.groupUuid == group_uuid, ProjectGroupMember.userUuid == user_uuid)
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    grants_access = create or (role is not None and existing is not None and not level_at_least(existing.role, role))
    user_query = select(User.uuid).where(User.uuid == user_uuid, User.companyUuid == cu)
    if grants_access:
        user_query = user_query.where(User.status == "active", User.deletedAt.is_(None))
    if (await session.execute(user_query)).first() is None:
        raise ApiError(ErrorCode.NOT_FOUND, "User not found in this company", 404)
    if automatic_admin == user_uuid and role != "admin":
        raise ApiError(ErrorCode.BAD_REQUEST, "Cannot remove or demote the automatic group Admin", 400)
    if not create and existing is None:
        raise ApiError(ErrorCode.NOT_FOUND, "Group member not found", 404)
    if create and existing is not None:
        raise ApiError(ErrorCode.CONFLICT, "Group member already exists", 409)
    if existing is not None and existing.role == "admin" and role != "admin":
        admins = (
            await session.execute(
                select(func.count())
                .select_from(ProjectGroupMember)
                .where(
                    ProjectGroupMember.companyUuid == cu,
                    ProjectGroupMember.groupUuid == group_uuid,
                    ProjectGroupMember.role == "admin",
                )
            )
        ).scalar_one()
        if admins <= 1:
            raise ApiError(ErrorCode.BAD_REQUEST, "Cannot remove or demote the last group Admin", 400)
    before_role = existing.role if existing is not None else None
    if role is None:
        assert existing is not None
        result = existing
        await session.delete(existing)
    elif create:
        result = ProjectGroupMember(
            companyUuid=cu, groupUuid=group_uuid, userUuid=user_uuid, role=role, addedByUuid=membership_principal(auth)
        )
        session.add(result)
    else:
        assert existing is not None
        existing.role = role
        result = existing
    await session.flush()
    if create:
        await session.refresh(result)  # server-default createdAt
    group = (
        await session.execute(
            select(ProjectGroup).where(ProjectGroup.uuid == group_uuid).execution_options(populate_existing=True)
        )
    ).scalar_one()
    group.accessVersion += 1  # under the group row lock
    project_uuids = list(
        (
            await session.execute(
                select(Project.uuid).where(Project.companyUuid == cu, Project.groupUuid == group_uuid)
            )
        ).scalars()
    )
    await audit_group(
        session,
        auth,
        group_uuid,
        project_uuids,
        "group_member_removed" if role is None else "group_member_changed",
        {"userUuid": user_uuid, "beforeRole": before_role, "role": role},
    )
    user_uuids = list(dict.fromkeys([user_uuid, *([automatic_admin] if automatic_admin and role == "admin" else [])]))
    out = {
        "id": result.id,
        "uuid": result.uuid,
        "companyUuid": result.companyUuid,
        "groupUuid": result.groupUuid,
        "userUuid": result.userUuid,
        "role": result.role,
        "addedByUuid": result.addedByUuid,
        "createdAt": to_iso(result.createdAt),
        "updatedAt": to_iso(result.updatedAt),
    }
    await session.commit()
    publish_group_access(scope, group_uuid, project_uuids, user_uuids)
    return out


async def add_group_member(
    session: AsyncSession, auth: Actor, group_uuid: str, user_uuid: str, role: str
) -> dict[str, Any]:
    return await _mutate_member(session, auth, group_uuid, user_uuid, role, create=True)


async def update_group_member(
    session: AsyncSession, auth: Actor, group_uuid: str, user_uuid: str, role: str
) -> dict[str, Any]:
    return await _mutate_member(session, auth, group_uuid, user_uuid, role, create=False)


async def remove_group_member(session: AsyncSession, auth: Actor, group_uuid: str, user_uuid: str) -> dict[str, bool]:
    await _mutate_member(session, auth, group_uuid, user_uuid, None, create=False)
    return {"removed": True}
