"""Shared plumbing for every project-group mutation. Port of project-group-mutation.service.ts.

Lock order is always group(s) (sorted) then project(s) (sorted), so concurrent mutations cannot deadlock. Locks are
row `SELECT ... FOR UPDATE` inside the caller's transaction and are released by its commit/rollback.
"""

import json
from collections.abc import Iterable
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.context import AuthContext, SuperAdminAuthContext
from app.core.errors import ApiError
from app.core.event_bus import event_bus
from app.core.response import ErrorCode
from app.models.schema import Activity, Comment, ProjectGroupMember, ProjectMember
from app.services.project_access import (
    AccessScope,
    Actor,
    implicit_group_admin,
    level_at_least,
    membership_principal,
    resolve_inherited_access_level,
)

_AUDITED_ON_PROJECTS = ("group_updated", "group_deleted")


def group_auth(company_uuid: str, auth: AuthContext | None) -> Actor:
    if auth is None or isinstance(auth, SuperAdminAuthContext) or auth.company_uuid != company_uuid:
        raise ApiError(ErrorCode.FORBIDDEN, "Authenticated company actor is required", 403)
    return auth


def actor_type(auth: Actor) -> str:
    return "agent" if auth.type == "agent" else "user"


async def lock_groups(session: AsyncSession, company_uuid: str, group_uuids: Iterable[str | None]) -> None:
    for uuid in sorted({u for u in group_uuids if u}):
        await session.execute(
            text('SELECT uuid FROM "ProjectGroup" WHERE uuid = :u AND "companyUuid" = :c FOR UPDATE'),
            {"u": uuid, "c": company_uuid},
        )


async def lock_projects(session: AsyncSession, company_uuid: str, project_uuids: Iterable[str]) -> None:
    for uuid in sorted(set(project_uuids)):
        await session.execute(
            text('SELECT uuid FROM "Project" WHERE uuid = :u AND "companyUuid" = :c FOR UPDATE'),
            {"u": uuid, "c": company_uuid},
        )


async def audit_group(
    session: AsyncSession,
    auth: Actor,
    group_uuid: str,
    project_uuids: list[str],
    action: str,
    value: dict[str, Any],
) -> None:
    """A Comment on the group (its audit trail) and, for settings/delete changes, an Activity on each project."""
    session.add(
        Comment(
            companyUuid=auth.company_uuid,
            targetType="project_group",
            targetUuid=group_uuid,
            authorType=actor_type(auth),
            authorUuid=auth.actor_uuid,
            content=json.dumps({"action": action, **value}, separators=(",", ":"), ensure_ascii=False),
        )
    )
    if action in _AUDITED_ON_PROJECTS:
        for project_uuid in project_uuids:
            session.add(
                Activity(
                    companyUuid=auth.company_uuid,
                    projectUuid=project_uuid,
                    targetType="project_group",
                    targetUuid=group_uuid,
                    actorType=actor_type(auth),
                    actorUuid=auth.actor_uuid,
                    action=action,
                    value=value,
                )
            )
    await session.flush()


def publish_group_access(
    scope: AccessScope, group_uuid: str, project_uuids: Iterable[str], user_uuids: Iterable[str] = ()
) -> None:
    """After COMMIT: drop the request memo and tell subscribers that access (and the entities) changed."""
    auth = scope.auth
    scope.invalidate()
    users = list(user_uuids)
    for project_uuid in project_uuids:
        event_bus.emit_project_access_changed(
            {"companyUuid": auth.company_uuid, "projectUuid": project_uuid, "userUuids": users}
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
    emit_group_change(auth, group_uuid, "updated")


def emit_group_change(auth: Actor, group_uuid: str, action: str) -> None:
    event_bus.emit_change(
        {
            "companyUuid": auth.company_uuid,
            "projectUuid": "",
            "entityType": "project_group",
            "entityUuid": group_uuid,
            "action": action,
            "actorUuid": auth.actor_uuid,
        }
    )


async def materialize_group_grants(session: AsyncSession, auth: Actor, group_uuid: str, project_uuid: str) -> None:
    """Before a project leaves its group, copy what the group granted into direct memberships so nobody silently
    loses access. Refuses (400) when that would leave the project without an Admin."""
    cu = auth.company_uuid
    direct = list(
        (
            await session.execute(
                select(ProjectMember).where(ProjectMember.companyUuid == cu, ProjectMember.projectUuid == project_uuid)
            )
        ).scalars()
    )
    inherited = list(
        (
            await session.execute(
                select(ProjectGroupMember).where(
                    ProjectGroupMember.companyUuid == cu, ProjectGroupMember.groupUuid == group_uuid
                )
            )
        ).scalars()
    )
    automatic_admin = await implicit_group_admin(session, cu, group_uuid)
    roles: dict[str, str] = {m.userUuid: m.role for m in direct}
    for member in inherited:
        role = resolve_inherited_access_level("private", roles.get(member.userUuid), member.role)
        if role != "none":
            roles[member.userUuid] = role
    if automatic_admin:
        roles[automatic_admin] = "admin"
    if "admin" not in roles.values():
        raise ApiError(ErrorCode.BAD_REQUEST, "Detaching must retain a project Admin", 400)
    by_user = {m.userUuid: m for m in direct}
    for user_uuid, granted in roles.items():
        current = by_user.get(user_uuid)
        if current is not None and level_at_least(current.role, granted):
            continue
        if current is not None:
            current.role = granted
        else:
            session.add(
                ProjectMember(
                    companyUuid=cu,
                    projectUuid=project_uuid,
                    userUuid=user_uuid,
                    role=granted,
                    addedByUuid=membership_principal(auth),
                )
            )
    await session.flush()
