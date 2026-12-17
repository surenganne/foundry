"""Project access control: visibility (public/private) x membership level. Port of project-access.service.ts,
project-group-access.service.ts and project-group-implicit-admin.service.ts.

Single source of truth for "what can this actor do in this project?" - every route, MCP tool and fan-out path
must go through here.

  levels (ordered)  none < viewer < editor < admin
  public project    explicit role, floored at editor (everyone keeps full content read/write)
  private project   project role / group role / "no-Admin fallback" (the company's first user), else none
  agents            inherit their owner's membership; ownerless agents only see public projects
  no access         is indistinguishable from "does not exist" (404); insufficient level is 403

A request-scoped `AccessScope` memoises results (legacy used a WeakMap keyed by the auth object); call
`scope.invalidate()` after a membership / visibility mutation so later checks in the same request see it.
Not ported yet (their consumers are not ported): redactLineageByAccess, filterExecutionViewsByAccess.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from sqlalchemy import ColumnElement, and_, exists, func, not_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.context import AgentAuthContext, UserAuthContext
from app.core.errors import ApiError
from app.core.response import ErrorCode
from app.models.schema import (
    Agent,
    Comment,
    Document,
    Idea,
    Project,
    ProjectGroup,
    ProjectGroupMember,
    ProjectMember,
    Proposal,
    Task,
    User,
)

Actor = UserAuthContext | AgentAuthContext  # a Super Admin has no project membership and never reaches here
ProjectMemberRole = Literal["viewer", "editor", "admin"]
ProjectAccessLevel = Literal["none", "viewer", "editor", "admin"]
ProjectOperation = Literal["manage_project", "change_visibility", "manage_members"]
GroupOperation = Literal[
    "manage_group", "create_project", "manage_members", "change_visibility", "delete_group", "read_members"
]

PROJECT_VISIBILITIES = ("public", "private")
PROJECT_MEMBER_ROLES: tuple[str, ...] = ("viewer", "editor", "admin")
_RANK = {"none": 0, "viewer": 1, "editor": 2, "admin": 3}
_ENTITY_LABEL = {
    "project": "Project",
    "idea": "Idea",
    "proposal": "Proposal",
    "task": "Task",
    "document": "Document",
    "comment": "Comment",
}


def level_at_least(level: str, minimum: str) -> bool:
    return _RANK[level] >= _RANK[minimum]


def is_project_visibility(value: Any) -> bool:
    return isinstance(value, str) and value in PROJECT_VISIBILITIES


def is_project_member_role(value: Any) -> bool:
    return isinstance(value, str) and value in PROJECT_MEMBER_ROLES


class ProjectNotFoundError(ApiError):
    """No access is indistinguishable from "does not exist"."""

    def __init__(self, entity_type: str = "project") -> None:
        super().__init__(ErrorCode.NOT_FOUND, f"{_ENTITY_LABEL.get(entity_type, 'Resource')} not found", 404)


class ProjectAccessDeniedError(ApiError):
    def __init__(self, message: str = "Insufficient project access") -> None:
        super().__init__(ErrorCode.FORBIDDEN, message, 403)


class GroupNotFoundError(ApiError):
    def __init__(self) -> None:
        super().__init__(ErrorCode.NOT_FOUND, "Project group not found", 404)


def membership_principal(auth: Actor) -> str | None:
    """The User whose membership governs this actor (agent -> owner). None = no membership possible."""
    return auth.actor_uuid if isinstance(auth, UserAuthContext) else auth.owner_uuid


def resolve_access_level(visibility: str, member_role: str | None) -> ProjectAccessLevel:
    role: str = member_role if member_role is not None and is_project_member_role(member_role) else "none"
    if visibility == "private":
        return role  # type: ignore[return-value]
    # public (and any unknown value: fail open to today's behaviour): floor at editor
    return role if level_at_least(role, "editor") else "editor"  # type: ignore[return-value]


def resolve_inherited_access_level(
    visibility: str, local_role: str | None, group_role: str | None
) -> ProjectAccessLevel:
    """Only real grants (or the no-Admin fallback) count: a public group's editor baseline never exposes its
    private children."""
    local = local_role if local_role is not None and is_project_member_role(local_role) else "none"
    inherited = group_role if group_role is not None and is_project_member_role(group_role) else "none"
    return resolve_access_level(visibility, inherited if level_at_least(inherited, local) else local)


def required_level_for_operation(op: ProjectOperation, visibility: str) -> ProjectMemberRole:
    if op == "manage_project":
        return "admin" if visibility == "private" else "editor"
    return "admin"  # the public editor floor alone never manages members or visibility


@dataclass
class ProjectAccessResult:
    project: Project | None
    level: ProjectAccessLevel


@dataclass
class AccessScope:
    """Per-request memo (project access + first company user). `invalidate()` after membership mutations."""

    session: AsyncSession
    auth: Actor
    _access: dict[str, ProjectAccessResult] = field(default_factory=dict)
    _first_user: dict[str, str | None] = field(default_factory=dict)

    def invalidate(self, project_uuid: str | None = None) -> None:
        self._first_user.clear()
        if project_uuid:
            self._access.pop(project_uuid, None)
        else:
            self._access.clear()


# ---- implicit ("no Admin yet") fallbacks ----------------------------------------------------------------------
async def first_company_user(session: AsyncSession, company_uuid: str, scope: AccessScope | None = None) -> str | None:
    if scope is not None and company_uuid in scope._first_user:
        return scope._first_user[company_uuid]
    found = (
        await session.execute(
            select(User.uuid)
            .where(User.companyUuid == company_uuid)
            .order_by(User.createdAt.asc(), User.id.asc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if scope is not None:
        scope._first_user[company_uuid] = found
    return found


async def implicit_group_admin(
    session: AsyncSession, company_uuid: str, group_uuid: str, scope: AccessScope | None = None
) -> str | None:
    """A computed fallback, never a stored membership or a public editor floor."""
    group = (
        await session.execute(
            select(ProjectGroup.uuid).where(ProjectGroup.companyUuid == company_uuid, ProjectGroup.uuid == group_uuid)
        )
    ).first()
    if group is None:
        return None
    has_admin = (
        await session.execute(
            select(ProjectGroupMember.uuid)
            .where(
                ProjectGroupMember.companyUuid == company_uuid,
                ProjectGroupMember.groupUuid == group_uuid,
                ProjectGroupMember.role == "admin",
            )
            .limit(1)
        )
    ).first()
    return None if has_admin else await first_company_user(session, company_uuid, scope)


async def implicit_project_admin(
    session: AsyncSession, company_uuid: str, project_uuid: str, scope: AccessScope | None = None
) -> str | None:
    project = (
        await session.execute(
            select(Project.uuid, Project.groupUuid).where(
                Project.companyUuid == company_uuid, Project.uuid == project_uuid
            )
        )
    ).first()
    if project is None:
        return None
    has_admin = (
        await session.execute(
            select(ProjectMember.uuid)
            .where(
                ProjectMember.companyUuid == company_uuid,
                ProjectMember.projectUuid == project_uuid,
                ProjectMember.role == "admin",
            )
            .limit(1)
        )
    ).first()
    if has_admin:
        return None
    if project.groupUuid:
        live_group = (
            await session.execute(
                select(ProjectGroup.uuid).where(
                    ProjectGroup.companyUuid == company_uuid, ProjectGroup.uuid == project.groupUuid
                )
            )
        ).first()
        if live_group:
            return None  # a live group supplies its own Admin
    return await first_company_user(session, company_uuid, scope)


async def implicit_project_admin_uuids(session: AsyncSession, company_uuid: str) -> list[str]:
    """Projects with no Admin member and no live group (also covers old missing / foreign group references)."""
    admin_exists = exists().where(
        ProjectMember.companyUuid == company_uuid,
        ProjectMember.projectUuid == Project.uuid,
        ProjectMember.role == "admin",
    )
    projects = (
        await session.execute(
            select(Project.uuid, Project.groupUuid).where(Project.companyUuid == company_uuid, not_(admin_exists))
        )
    ).all()
    group_uuids = {p.groupUuid for p in projects if p.groupUuid}
    live: set[str] = set()
    if group_uuids:
        live = set(
            (
                await session.execute(
                    select(ProjectGroup.uuid).where(
                        ProjectGroup.companyUuid == company_uuid, ProjectGroup.uuid.in_(group_uuids)
                    )
                )
            ).scalars()
        )
    return [p.uuid for p in projects if not p.groupUuid or p.groupUuid not in live]


# ---- core resolution --------------------------------------------------------------------------------------------
async def compute_project_access(
    session: AsyncSession, auth: Actor, project_uuid: str, scope: AccessScope | None = None
) -> ProjectAccessResult:
    project = (
        await session.execute(
            select(Project)
            .where(Project.uuid == project_uuid, Project.companyUuid == auth.company_uuid)
            .limit(1)
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if project is None:
        return ProjectAccessResult(None, "none")
    principal = membership_principal(auth)
    member_role: str | None = None
    if principal:
        member_role = (
            await session.execute(
                select(ProjectMember.role).where(
                    ProjectMember.companyUuid == auth.company_uuid,
                    ProjectMember.projectUuid == project_uuid,
                    ProjectMember.userUuid == principal,
                )
            )
        ).scalar_one_or_none()
    group_member_role: str | None = None
    automatic_group_admin: str | None = None
    if project.groupUuid and principal:
        group_member_role = (
            await session.execute(
                select(ProjectGroupMember.role)
                .where(
                    ProjectGroupMember.companyUuid == auth.company_uuid,
                    ProjectGroupMember.groupUuid == project.groupUuid,
                    ProjectGroupMember.userUuid == principal,
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        automatic_group_admin = await implicit_group_admin(session, auth.company_uuid, project.groupUuid, scope)
    group_role = "admin" if principal and principal == automatic_group_admin else group_member_role
    automatic_project_admin: str | None = None
    if principal and group_role != "admin" and member_role != "admin":
        automatic_project_admin = await implicit_project_admin(session, auth.company_uuid, project_uuid, scope)
    local = "admin" if principal and principal == automatic_project_admin else member_role
    level = resolve_inherited_access_level(project.visibility, local, group_role)
    return ProjectAccessResult(None if level == "none" else project, level)


async def get_project_access(scope: AccessScope, project_uuid: str) -> ProjectAccessResult:
    cached = scope._access.get(project_uuid)
    if cached is None:
        cached = await compute_project_access(scope.session, scope.auth, project_uuid, scope)
        scope._access[project_uuid] = cached
    return cached


async def require_project_access(
    scope: AccessScope, project_uuid: str, minimum: ProjectMemberRole
) -> tuple[Project, ProjectMemberRole]:
    result = await get_project_access(scope, project_uuid)
    if result.project is None or result.level == "none":
        raise ProjectNotFoundError("project")
    if not level_at_least(result.level, minimum):
        raise ProjectAccessDeniedError()
    return result.project, result.level


async def require_project_operation(
    scope: AccessScope, project_uuid: str, op: ProjectOperation
) -> tuple[Project, ProjectMemberRole]:
    result = await get_project_access(scope, project_uuid)
    if result.project is None or result.level == "none":
        raise ProjectNotFoundError("project")
    if not level_at_least(result.level, required_level_for_operation(op, result.project.visibility)):
        raise ProjectAccessDeniedError(
            "Only project admins can manage this project"
            if op == "manage_project"
            else "Only project admins can perform this action"
        )
    return result.project, result.level


# ---- entity -> project ------------------------------------------------------------------------------------------
_ENTITY_MODELS: dict[str, Any] = {"idea": Idea, "proposal": Proposal, "task": Task, "document": Document}


async def resolve_entity_project_uuid(
    session: AsyncSession, company_uuid: str, entity_type: str, entity_uuid: str
) -> str | None:
    """Company-scoped; None when the entity does not exist in the company."""
    if entity_type == "project":
        return (
            await session.execute(
                select(Project.uuid).where(Project.uuid == entity_uuid, Project.companyUuid == company_uuid)
            )
        ).scalar_one_or_none()
    model = _ENTITY_MODELS.get(entity_type)
    if model is not None:
        return (
            await session.execute(
                select(model.projectUuid).where(model.uuid == entity_uuid, model.companyUuid == company_uuid).limit(1)
            )
        ).scalar_one_or_none()
    if entity_type == "comment":
        row = (
            await session.execute(
                select(Comment.targetType, Comment.targetUuid).where(
                    Comment.uuid == entity_uuid, Comment.companyUuid == company_uuid
                )
            )
        ).first()
        if row is None or row.targetType == "comment":
            return None
        return await resolve_entity_project_uuid(session, company_uuid, row.targetType, row.targetUuid)
    return None


async def require_entity_access(
    scope: AccessScope, entity_type: str, entity_uuid: str, minimum: ProjectMemberRole
) -> tuple[str, ProjectMemberRole]:
    project_uuid = await resolve_entity_project_uuid(scope.session, scope.auth.company_uuid, entity_type, entity_uuid)
    if not project_uuid:
        raise ProjectNotFoundError(entity_type)
    result = await get_project_access(scope, project_uuid)
    if result.project is None or result.level == "none":
        raise ProjectNotFoundError(entity_type)
    if not level_at_least(result.level, minimum):
        raise ProjectAccessDeniedError()
    return project_uuid, result.level


# ---- multi-project filters -------------------------------------------------------------------------------------
async def accessible_project_clause(scope: AccessScope) -> ColumnElement[bool]:
    """SQL for "projects this actor can see". AND it with any extra filter."""
    session, auth = scope.session, scope.auth
    cu = auth.company_uuid
    principal = membership_principal(auth)
    options: list[ColumnElement[bool]] = [Project.visibility != "private"]
    if principal:
        options.append(
            Project.uuid.in_(
                select(ProjectMember.projectUuid).where(
                    ProjectMember.companyUuid == cu, ProjectMember.userUuid == principal
                )
            )
        )
    automatic_admin = principal is not None and principal == await first_company_user(session, cu, scope)
    if automatic_admin:
        automatic = await implicit_project_admin_uuids(session, cu)
        if automatic:
            options.append(Project.uuid.in_(automatic))
    if principal:
        options.append(
            Project.groupUuid.in_(
                select(ProjectGroup.uuid)
                .join(ProjectGroupMember, ProjectGroupMember.groupUuid == ProjectGroup.uuid)
                .where(
                    ProjectGroup.companyUuid == cu,
                    ProjectGroupMember.companyUuid == cu,
                    ProjectGroupMember.userUuid == principal,
                    ProjectGroupMember.role.in_(PROJECT_MEMBER_ROLES),
                )
            )
        )
    if automatic_admin:
        group_has_admin = exists().where(
            ProjectGroupMember.companyUuid == cu,
            ProjectGroupMember.groupUuid == ProjectGroup.uuid,
            ProjectGroupMember.role == "admin",
        )
        options.append(
            Project.groupUuid.in_(
                select(ProjectGroup.uuid).where(ProjectGroup.companyUuid == cu, not_(group_has_admin))
            )
        )
    return and_(Project.companyUuid == cu, or_(*options))


async def accessible_project_uuids(scope: AccessScope) -> list[str]:
    where = await accessible_project_clause(scope)
    return list((await scope.session.execute(select(Project.uuid).where(where))).scalars())


async def filter_rows_by_project_access[T](
    scope: AccessScope, rows: Sequence[T], project_of: Callable[[T], str | None]
) -> list[T]:
    """Keep only rows whose project the caller can see. Rows with no project are dropped."""
    if not rows:
        return []
    visible = set(await accessible_project_uuids(scope))
    return [r for r in rows if (p := project_of(r)) and p in visible]


async def can_actor_access_project(
    session: AsyncSession, company_uuid: str, actor_type: str, actor_uuid: str, project_uuid: str, minimum: str
) -> bool:
    """Access check for a third party (recipient / mention target / assignee), not the caller."""
    actor: Actor
    if actor_type == "agent":
        agent = (
            await session.execute(
                select(Agent.ownerUuid).where(Agent.uuid == actor_uuid, Agent.companyUuid == company_uuid)
            )
        ).first()
        if agent is None:
            return False
        actor = AgentAuthContext(
            company_uuid=company_uuid, actor_uuid=actor_uuid, agent_name="", owner_uuid=agent.ownerUuid
        )
    elif actor_type == "user":
        actor = UserAuthContext(company_uuid=company_uuid, actor_uuid=actor_uuid)
    else:
        return False
    result = await compute_project_access(session, actor, project_uuid)
    return level_at_least(result.level, minimum)


async def _member_uuids(
    session: AsyncSession, company_uuid: str, project_uuid: str, group_uuid: str | None, principals: set[str] | None
) -> set[str]:
    q = select(ProjectMember.userUuid).where(
        ProjectMember.companyUuid == company_uuid, ProjectMember.projectUuid == project_uuid
    )
    if principals is not None:
        q = q.where(ProjectMember.userUuid.in_(principals))
    members = set((await session.execute(q)).scalars())
    auto_project = await implicit_project_admin(session, company_uuid, project_uuid)
    if auto_project and (principals is None or auto_project in principals):
        members.add(auto_project)
    if group_uuid:
        gq = select(ProjectGroupMember.userUuid).where(
            ProjectGroupMember.companyUuid == company_uuid,
            ProjectGroupMember.groupUuid == group_uuid,
            ProjectGroupMember.role.in_(PROJECT_MEMBER_ROLES),
        )
        if principals is not None:
            gq = gq.where(ProjectGroupMember.userUuid.in_(principals))
        members |= set((await session.execute(gq)).scalars())
        auto_group = await implicit_group_admin(session, company_uuid, group_uuid)
        if auto_group and (principals is None or auto_group in principals):
            members.add(auto_group)
    return members


async def filter_recipients_by_project_access[T](
    session: AsyncSession,
    company_uuid: str,
    project_uuid: str,
    recipients: Sequence[T],
    key: Callable[[T], tuple[str, str]],
) -> list[T]:
    """Keep only recipients who can see the project (users by membership, agents via their owner), so a private
    project never notifies - and therefore never wakes - an outsider. `key(r)` -> (type, uuid)."""
    if not recipients:
        return []
    project = (
        await session.execute(
            select(Project.visibility, Project.groupUuid).where(
                Project.uuid == project_uuid, Project.companyUuid == company_uuid
            )
        )
    ).first()
    if project is None:
        return []
    if project.visibility != "private":
        return [r for r in recipients if key(r)[0] in ("user", "agent")]
    agent_uuids = {key(r)[1] for r in recipients if key(r)[0] == "agent"}
    owner_of: dict[str, str | None] = {}
    if agent_uuids:
        rows = await session.execute(
            select(Agent.uuid, Agent.ownerUuid).where(Agent.companyUuid == company_uuid, Agent.uuid.in_(agent_uuids))
        )
        owner_of = {a.uuid: a.ownerUuid for a in rows}
    principals: set[str] = set()
    for r in recipients:
        kind, uid = key(r)
        if kind == "user":
            principals.add(uid)
        elif kind == "agent" and (owner := owner_of.get(uid)):
            principals.add(owner)
    members = (
        await _member_uuids(session, company_uuid, project_uuid, project.groupUuid, principals) if principals else set()
    )
    allowed: list[T] = []
    for r in recipients:
        kind, uid = key(r)
        if (kind == "user" and uid in members) or (
            kind == "agent" and (owner := owner_of.get(uid)) and owner in members
        ):
            allowed.append(r)
    return allowed


async def private_project_member_uuids(session: AsyncSession, company_uuid: str, project_uuid: str) -> list[str] | None:
    """For a PRIVATE project, its members' user UUIDs. None for public / unknown projects (apply no restriction)."""
    project = (
        await session.execute(
            select(Project.visibility, Project.groupUuid).where(
                Project.uuid == project_uuid, Project.companyUuid == company_uuid
            )
        )
    ).first()
    if project is None or project.visibility != "private":
        return None
    return sorted(await _member_uuids(session, company_uuid, project_uuid, project.groupUuid, None))


async def require_proposal_inputs_access(scope: AccessScope, proposal_uuid: str) -> None:
    """Every stored input (idea / document) must still be readable; a hidden input 404s like a missing one."""
    proposal = (
        await scope.session.execute(
            select(Proposal.inputType, Proposal.inputUuids).where(
                Proposal.uuid == proposal_uuid, Proposal.companyUuid == scope.auth.company_uuid
            )
        )
    ).first()
    if proposal is None:
        raise ProjectNotFoundError("proposal")
    input_type = "document" if proposal.inputType == "document" else "idea"
    uuids = [u for u in proposal.inputUuids if isinstance(u, str)] if isinstance(proposal.inputUuids, list) else []
    for uuid in uuids:
        await require_entity_access(scope, input_type, uuid, "viewer")


# ---- project groups -----------------------------------------------------------------------------------------------
@dataclass
class GroupAccessResult:
    group: ProjectGroup | None
    level: ProjectAccessLevel
    explicit_role: ProjectMemberRole | None
    can_manage: bool
    can_create_project: bool
    access_initialized: bool
    implicit_admin: bool


_HIDDEN_GROUP = GroupAccessResult(None, "none", None, False, False, False, False)


def group_access_presentation(
    group: ProjectGroup, explicit_role: ProjectMemberRole | None, access_initialized: bool, implicit_admin: bool = False
) -> GroupAccessResult:
    public_editing = group.visibility == "public"
    level: ProjectAccessLevel = (
        ("admin" if explicit_role == "admin" else "editor") if public_editing else (explicit_role or "viewer")
    )
    return GroupAccessResult(
        group,
        level,
        explicit_role,
        public_editing or explicit_role == "admin",
        public_editing or (explicit_role is not None and level_at_least(explicit_role, "editor")),
        access_initialized,
        implicit_admin,
    )


async def accessible_group_clause(scope: AccessScope) -> ColumnElement[bool]:
    """Groups visible to the actor. Project-only discovery shows a group without granting authority over it."""
    session, auth = scope.session, scope.auth
    cu = auth.company_uuid
    principal = membership_principal(auth)
    automatic_admin = principal is not None and principal == await first_company_user(session, cu, scope)
    options: list[ColumnElement[bool]] = [ProjectGroup.visibility == "public"]
    if automatic_admin:
        admin_member = exists().where(
            ProjectGroupMember.companyUuid == cu,
            ProjectGroupMember.groupUuid == ProjectGroup.uuid,
            ProjectGroupMember.role == "admin",
        )
        options.append(not_(admin_member))
    child_visible: ColumnElement[bool]
    if principal:
        options.append(
            exists().where(
                ProjectGroupMember.companyUuid == cu,
                ProjectGroupMember.groupUuid == ProjectGroup.uuid,
                ProjectGroupMember.userUuid == principal,
                ProjectGroupMember.role.in_(PROJECT_MEMBER_ROLES),
            )
        )
        child_visible = or_(
            Project.visibility == "public",
            exists().where(
                ProjectMember.companyUuid == cu,
                ProjectMember.projectUuid == Project.uuid,
                ProjectMember.userUuid == principal,
                ProjectMember.role.in_(PROJECT_MEMBER_ROLES),
            ),
        )
    else:
        child_visible = Project.visibility == "public"
    options.append(exists().where(Project.companyUuid == cu, Project.groupUuid == ProjectGroup.uuid, child_visible))
    return and_(ProjectGroup.companyUuid == cu, or_(*options))


async def accessible_group_uuids(scope: AccessScope) -> list[str]:
    where = await accessible_group_clause(scope)
    return list((await scope.session.execute(select(ProjectGroup.uuid).where(where))).scalars())


async def get_group_access(scope: AccessScope, group_uuid: str) -> GroupAccessResult:
    session, auth = scope.session, scope.auth
    cu = auth.company_uuid
    group = (
        await session.execute(
            select(ProjectGroup)
            .where(ProjectGroup.uuid == group_uuid, ProjectGroup.companyUuid == cu)
            .limit(1)
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if group is None:
        return _HIDDEN_GROUP
    principal = membership_principal(auth)
    member_role: str | None = None
    if principal:
        member_role = (
            await session.execute(
                select(ProjectGroupMember.role)
                .where(
                    ProjectGroupMember.companyUuid == cu,
                    ProjectGroupMember.groupUuid == group_uuid,
                    ProjectGroupMember.userUuid == principal,
                )
                .limit(1)
            )
        ).scalar_one_or_none()
    automatic_admin = await implicit_group_admin(session, cu, group_uuid, scope)
    is_automatic = principal is not None and principal == automatic_admin
    explicit: ProjectMemberRole | None
    if is_automatic:
        explicit = "admin"
    elif member_role is not None and is_project_member_role(member_role):
        explicit = member_role  # type: ignore[assignment]
    else:
        explicit = None
    initialized = automatic_admin is not None
    if not initialized:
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
        initialized = admins > 0
    if group.visibility == "private" and not explicit:
        child_filters: list[ColumnElement[bool]] = [Project.visibility == "public"]
        if principal:
            child_filters.append(
                exists().where(
                    ProjectMember.companyUuid == cu,
                    ProjectMember.projectUuid == Project.uuid,
                    ProjectMember.userUuid == principal,
                    ProjectMember.role.in_(PROJECT_MEMBER_ROLES),
                )
            )
        child = (
            await session.execute(
                select(Project.uuid)
                .where(Project.companyUuid == cu, Project.groupUuid == group_uuid, or_(*child_filters))
                .limit(1)
            )
        ).first()
        if child is None:
            return _HIDDEN_GROUP
    return group_access_presentation(group, explicit, initialized, is_automatic)


async def require_group_operation(scope: AccessScope, group_uuid: str, operation: GroupOperation) -> GroupAccessResult:
    access = await get_group_access(scope, group_uuid)
    if access.group is None:
        raise GroupNotFoundError()
    if operation == "manage_group":
        allowed = access.can_manage
    elif operation == "create_project":
        allowed = access.can_create_project
    elif operation == "read_members":
        allowed = access.explicit_role is not None
    else:
        allowed = access.explicit_role == "admin"
    if not allowed:
        raise ProjectAccessDeniedError("Insufficient project group access")
    return access
