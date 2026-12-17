"""Project agent team: a user's per-project roster of their own agents, copied from a template or frozen.
Port of src/services/project-agent-team.service.ts (+ lib/project-team-roles.ts). Callers: app/api/project_team.py and
later the handoff service / MCP. Reads/writes ProjectAgentTeam; reads AgentTeam(+members), Agent, daemon liveness.
The team is scoped to (company, owner, project); an agent actor resolves to its owner's team. Errors are ApiError with
the legacy ProjectTeamError code (FORBIDDEN 403 / NOT_FOUND 404 / VALIDATION_ERROR 422 / CONFLICT 409).
shortcut: legacy runs the save in a SERIALIZABLE transaction with retry; here a per-(project, owner) advisory lock
serializes concurrent saves instead. Stored overrides/snapshot JSON is trusted (legacy re-parses it with zod).
"""

import re
import uuid as uuid_lib
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.context import AgentAuthContext, UserAuthContext
from app.auth.permissions import compute_effective_permissions
from app.core.errors import ApiError
from app.core.response import ErrorCode
from app.models.hooks import utcnow_ms
from app.models.schema import Agent, AgentTeam, AgentTeamMember, ProjectAgentTeam
from app.services import daemon_connection
from app.services.agent_team_presets import AGENT_TEAM_ROLES, role_eligibility
from app.services.project_access import AccessScope, get_project_access, level_at_least
from app.services.project_group_mutation import group_auth

_UUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
_STATUS = {"FORBIDDEN": 403, "NOT_FOUND": 404, "VALIDATION_ERROR": 422, "CONFLICT": 409}

Auth = UserAuthContext | AgentAuthContext
Roles = dict[str, list[str]]


def team_error(code: str, message: str, details: Any = None) -> ApiError:
    return ApiError(ErrorCode(code), message, _STATUS[code], details)


def is_uuid(value: Any) -> bool:
    return isinstance(value, str) and _UUID.match(value) is not None


# ---- input validation (zod saveSchema / projectTeamOverridesSchema) ------------------------------------------------


def parse_overrides(value: Any, path: list[Any], issues: list[dict[str, Any]]) -> Roles | None:
    """Strict {product?, development?, review?, lead?}: arrays of uuids (lower-cased), no duplicates, max 200."""
    if not isinstance(value, dict):
        issues.append({"path": path, "message": "Invalid input: expected object"})
        return None
    before, out, total = len(issues), {}, 0
    for key in value:
        if key not in AGENT_TEAM_ROLES:
            issues.append({"path": path, "message": f'Unrecognized key: "{key}"'})
    for role in AGENT_TEAM_ROLES:
        if role not in value:
            continue
        members = value[role]
        if not isinstance(members, list):
            issues.append({"path": [*path, role], "message": "Invalid input: expected array"})
            continue
        if len(members) > 200:
            issues.append({"path": [*path, role], "message": "Too big: expected array to have <=200 items"})
        clean: list[str] = []
        for i, m in enumerate(members):
            if is_uuid(m):
                clean.append(m.lower())
            else:
                issues.append({"path": [*path, role, i], "message": "Invalid UUID"})
        if len(set(clean)) != len(clean):
            issues.append({"path": [*path, role], "message": "Duplicate member"})
        out[role] = clean
        total += len(clean)
    if len(issues) == before and total > 200:
        issues.append({"path": path, "message": "Too many members"})
    return out if len(issues) == before else None


def parse_save(body: Any) -> tuple[str | None, Roles]:
    issues: list[dict[str, Any]] = []
    if not isinstance(body, dict):
        raise team_error(
            "VALIDATION_ERROR", "Invalid project team", [{"path": [], "message": "Invalid input: expected object"}]
        )
    for key in body:
        if key not in ("templateUuid", "overrides"):
            issues.append({"path": [], "message": f'Unrecognized key: "{key}"'})
    template = body.get("templateUuid", _MISSING)
    if template is not None and not is_uuid(template):
        message = "Invalid input: expected string, received undefined" if template is _MISSING else "Invalid UUID"
        issues.append({"path": ["templateUuid"], "message": message})
    overrides: Roles | None = {}
    if "overrides" in body:
        overrides = parse_overrides(body["overrides"], ["overrides"], issues)
    if issues or overrides is None:
        raise team_error("VALIDATION_ERROR", "Invalid project team", issues)
    return (template.lower() if isinstance(template, str) else None), overrides


_MISSING: Any = object()


# ---- loading -------------------------------------------------------------------------------------------------------


def _owner_of(auth: Auth) -> str | None:
    return auth.actor_uuid if isinstance(auth, UserAuthContext) else auth.owner_uuid


def _role_map(raw: Any) -> Roles:
    return {role: list(v) for role, v in (raw or {}).items() if role in AGENT_TEAM_ROLES and isinstance(v, list)}


def _template_roles(members: list[AgentTeamMember]) -> Roles:
    return {role: [m.agentUuid for m in members if m.role == role] for role in AGENT_TEAM_ROLES}


def effective_roles(base: Any, overrides: Any) -> Roles:
    return {**_role_map(base), **_role_map(overrides)}


async def _scope_for(
    session: AsyncSession, auth: Auth, project_uuid: str, *, write: bool = False
) -> tuple[dict[str, str] | None, AccessScope]:
    if write and not isinstance(auth, UserAuthContext):
        raise team_error("FORBIDDEN", "Only users can configure project teams")
    owner = _owner_of(auth)
    if not is_uuid(project_uuid):
        raise team_error("NOT_FOUND", "Project not found")
    scope = AccessScope(session, group_auth(auth.company_uuid, auth))
    access = await get_project_access(scope, project_uuid)
    if not level_at_least(access.level, "viewer"):
        raise team_error("NOT_FOUND", "Project not found")
    key = {"companyUuid": auth.company_uuid, "ownerUuid": owner, "projectUuid": project_uuid} if owner else None
    return key, scope


async def _owned(session: AsyncSession, key: dict[str, str], uuids: list[str]) -> dict[str, Agent]:
    stmt = select(Agent).where(
        Agent.companyUuid == key["companyUuid"], Agent.ownerUuid == key["ownerUuid"], Agent.uuid.in_(uuids)
    )
    return {a.uuid: a for a in await session.scalars(stmt)}


async def _template(
    session: AsyncSession, key: dict[str, str], uuid: str
) -> tuple[AgentTeam, list[AgentTeamMember]] | None:
    team = (
        await session.execute(
            select(AgentTeam).where(
                AgentTeam.uuid == uuid,
                AgentTeam.companyUuid == key["companyUuid"],
                AgentTeam.ownerUuid == key["ownerUuid"],
            )
        )
    ).scalar_one_or_none()
    if team is None:
        return None
    members = (await session.scalars(select(AgentTeamMember).where(AgentTeamMember.teamUuid == uuid))).all()
    return team, list(members)


async def _config(session: AsyncSession, key: dict[str, str]) -> ProjectAgentTeam | None:
    stmt = select(ProjectAgentTeam).where(
        ProjectAgentTeam.companyUuid == key["companyUuid"],
        ProjectAgentTeam.ownerUuid == key["ownerUuid"],
        ProjectAgentTeam.projectUuid == key["projectUuid"],
    )
    return (await session.execute(stmt.execution_options(populate_existing=True))).scalar_one_or_none()


async def _load(session: AsyncSession, auth: Auth, project_uuid: str) -> dict[str, Any] | None:
    key, scope = await _scope_for(session, auth, project_uuid)
    if key is None:
        return None
    config = await _config(session, key)
    if config is None:
        return None
    found = await _template(session, key, config.templateUuid) if config.templateUuid else None
    template = found[0] if found else None
    base = _template_roles(found[1]) if found else config.snapshot
    return {
        "key": key,
        "scope": scope,
        "config": config,
        "template": template,
        "effective": effective_roles(base, config.overrides),
    }


async def get_project_agent_team(session: AsyncSession, auth: Auth, project_uuid: str) -> dict[str, Any] | None:
    loaded = await _load(session, auth, project_uuid)
    if loaded is None:
        return None
    key, scope, config, template, effective = (loaded[k] for k in ("key", "scope", "config", "template", "effective"))
    member_uuids = list(
        dict.fromkeys(
            [
                *(a for v in effective.values() for a in v),
                *([config.lastLeadAgentUuid] if config.lastLeadAgentUuid else []),
            ]
        )
    )
    agents = await _owned(session, key, member_uuids)
    presence = await daemon_connection.agent_liveness(session, key["companyUuid"], list(agents))
    collaboration = level_at_least((await get_project_access(scope, project_uuid)).level, "editor")
    roles: dict[str, list[dict[str, Any]]] = {}
    for role in AGENT_TEAM_ROLES:
        members: list[dict[str, Any]] = []
        for agent_uuid in effective.get(role, []):
            agent = agents.get(agent_uuid)
            if agent is None:
                continue
            elig = role_eligibility(role, compute_effective_permissions(agent.roles, agent.permissions))
            live = presence.get(agent_uuid, {})
            members.append(
                {
                    "agentUuid": agent_uuid,
                    "agentName": agent.name,
                    **elig,
                    "eligible": bool(elig["eligible"]) and collaboration,
                    "hasProjectAccess": collaboration,
                    "online": live.get("online", False),
                    "activeCount": live.get("activeCount", 0),
                }
            )
        roles[role] = members
    warning = None
    if config.lastLeadAgentUuid:
        agent = agents.get(config.lastLeadAgentUuid)
        lead = next((m for m in roles["lead"] if m["agentUuid"] == config.lastLeadAgentUuid), None)
        if not (lead and lead["eligible"]):
            reason = "deleted" if agent is None else "removed_from_lead" if lead is None else "ineligible"
            warning = {
                "agentUuid": config.lastLeadAgentUuid,
                "agentName": agent.name if agent else None,
                "reason": reason,
            }
    mine = (
        [r for r in AGENT_TEAM_ROLES if any(m["agentUuid"] == auth.actor_uuid and m["eligible"] for m in roles[r])]
        if isinstance(auth, AgentAuthContext)
        else []
    )
    return {
        "projectUuid": project_uuid,
        "templateUuid": template.uuid if template else None,
        "templateName": template.name if template else config.templateName,
        "frozen": template is None,
        "revision": config.revision,
        "overrides": _role_map(config.overrides),
        "roles": roles,
        "myRoles": mine,
        "handoffWarning": warning,
    }


# ---- writes --------------------------------------------------------------------------------------------------------


async def lock_team(session: AsyncSession, key: dict[str, str]) -> None:
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:k))"),
        {"k": f"project-team:{key['projectUuid']}:{key['ownerUuid']}"},
    )


async def save_project_agent_team(
    session: AsyncSession, auth: Auth, project_uuid: str, body: Any
) -> dict[str, Any] | None:
    template_uuid, overrides = parse_save(body)
    key, scope = await _scope_for(session, auth, project_uuid, write=True)
    if key is None:
        raise team_error("FORBIDDEN", "Personal owner required")
    await lock_team(session, key)
    existing = await _load(session, auth, project_uuid)
    found = await _template(session, key, template_uuid) if template_uuid else None
    if template_uuid and found is None:
        raise team_error("NOT_FOUND", "Template not found")
    if found is None and (existing is None or existing["config"].templateUuid):
        raise team_error("VALIDATION_ERROR", "Choose a template")
    base = _template_roles(found[1]) if found else existing["config"].snapshot  # type: ignore[index]
    candidate = effective_roles(base, overrides)
    member_uuids = list(dict.fromkeys(a for v in candidate.values() for a in v))
    agents = await _owned(session, key, member_uuids)
    submitted = member_uuids if found else [a for v in overrides.values() for a in v]
    if any(a not in agents for a in submitted):
        raise team_error("VALIDATION_ERROR", "Invalid team members")

    def retain_owned(roles: Roles) -> Roles:
        return {role: [a for a in members if a in agents] for role, members in roles.items()}

    effective = retain_owned(candidate)
    retained = (
        retain_owned(existing["effective"]) if existing and existing["config"].templateUuid == template_uuid else {}
    )
    editor = level_at_least((await get_project_access(scope, project_uuid)).level, "editor")
    for role in AGENT_TEAM_ROLES:
        for agent_uuid in effective.get(role, []):
            if agent_uuid in retained.get(role, []):
                continue
            agent = agents[agent_uuid]
            elig = role_eligibility(role, compute_effective_permissions(agent.roles, agent.permissions))
            if not elig["eligible"] or not editor:
                raise team_error(
                    "VALIDATION_ERROR",
                    "Member is not eligible for this project role",
                    {"agentUuid": agent_uuid, "role": role, "missingPermissions": elig["missingPermissions"]},
                )
    name = found[0].name if found else existing["config"].templateName  # type: ignore[index]
    now = utcnow_ms()
    values = {"templateUuid": template_uuid, "templateName": name, "overrides": overrides, "snapshot": effective}
    await session.execute(
        pg_insert(ProjectAgentTeam)
        .values(uuid=str(uuid_lib.uuid4()), **key, **values, updatedAt=now)
        .on_conflict_do_update(
            index_elements=[ProjectAgentTeam.projectUuid, ProjectAgentTeam.ownerUuid],
            set_={**values, "revision": ProjectAgentTeam.revision + 1, "updatedAt": now},
        )
    )
    await session.commit()
    return await get_project_agent_team(session, auth, project_uuid)


async def delete_project_agent_team(session: AsyncSession, auth: Auth, project_uuid: str) -> dict[str, bool]:
    key, _ = await _scope_for(session, auth, project_uuid, write=True)
    if key is None:
        raise team_error("FORBIDDEN", "Personal owner required")
    await lock_team(session, key)
    row = await _config(session, key)
    if row is not None:
        await session.delete(row)
    await session.commit()
    return {"deleted": True}
