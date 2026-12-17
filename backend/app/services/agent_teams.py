"""Agent teams (reusable role -> agent templates). Port of src/services/agent-team.service.ts.

Callers: app/api/agent_teams.py. Data: AgentTeam, AgentTeamMember, Agent (owner-scoped: a team only ever lists agents
its owner owns), ProjectAgentTeam (deleting a team freezes the projects that used it). Legacy ran these in SERIALIZABLE
transactions with retry; here update/delete take a row lock on the team instead (shortcut: concurrent member creation
for the same owner is not serialised, upgrade if duplicate-binding races show up). Validation errors are 422
`VALIDATION_ERROR` "Validation failed" with simplified `[{path, message}]` details (zod issue shape is not reproduced).
"""

import re
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.permissions import compute_effective_permissions
from app.core.errors import ApiError
from app.core.request import js_trim
from app.core.response import ErrorCode, to_iso
from app.models.hooks import utcnow_ms
from app.models.schema import Agent, AgentTeam, AgentTeamMember, ProjectAgentTeam
from app.services.agent_team_presets import AGENT_TEAM_ROLES, get_preset, role_eligibility

_UUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
_MISSING: Any = object()
Scope = tuple[str, str]  # (companyUuid, ownerUuid)


def _missing_string(key: str) -> dict[str, Any]:
    """zod v4 issue for an absent required string (B-38: legacy returns the raw issue list as `details`)."""
    return {
        "code": "invalid_type",
        "expected": "string",
        "message": "Invalid input: expected string, received undefined",
        "path": [key],
    }


def _invalid(issues: list[dict[str, Any]]) -> ApiError:
    return ApiError(ErrorCode.VALIDATION_ERROR, "Validation failed", 422, issues)


def _not_found() -> ApiError:
    return ApiError(ErrorCode.NOT_FOUND, "Agent team not found", 404)


def _js_len(value: str) -> int:
    return len(value.encode("utf-16-le")) // 2


def _text(body: dict[str, Any], key: str, *, min_len: int, max_len: int, issues: list[dict[str, Any]]) -> str | None:
    value = body[key]
    if not isinstance(value, str):
        issues.append({"path": [key], "message": "Expected string"})
        return None
    trimmed = js_trim(value)
    if _js_len(trimmed) < min_len:
        issues.append({"path": [key], "message": "Too small"})
    elif _js_len(trimmed) > max_len:
        issues.append({"path": [key], "message": "Too big"})
    else:
        return trimmed
    return None


def _members(value: Any, issues: list[dict[str, Any]]) -> list[dict[str, str]] | None:
    if not isinstance(value, list) or len(value) > 200:
        issues.append({"path": ["members"], "message": "Expected an array of at most 200 members"})
        return None
    out: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for i, m in enumerate(value):
        ok = (
            isinstance(m, dict)
            and set(m) == {"role", "agentUuid"}
            and m["role"] in AGENT_TEAM_ROLES
            and isinstance(m["agentUuid"], str)
            and _UUID.match(m["agentUuid"]) is not None
        )
        if not ok:
            issues.append({"path": ["members", i], "message": "Invalid member"})
            continue
        key = (m["role"], m["agentUuid"].lower())
        if key in seen:
            issues.append({"path": ["members"], "message": "Duplicate role-agent binding"})
        seen.add(key)
        out.append({"role": key[0], "agentUuid": key[1]})
    return out if not issues else None


def _parse(body: Any, *, create: bool) -> dict[str, Any]:
    """Strict object parse. create: name required, description ''/members [] by default; update: all optional, >=1."""
    if not isinstance(body, dict):
        raise _invalid([{"path": [], "message": "Expected object"}])
    issues: list[dict[str, Any]] = [
        {"path": [k], "message": "Unrecognized key"} for k in body if k not in ("name", "description", "members")
    ]
    out: dict[str, Any] = {}
    if "name" in body:
        out["name"] = _text(body, "name", min_len=1, max_len=100, issues=issues)
    elif create:
        issues.append(_missing_string("name"))
    if "description" in body:
        out["description"] = _text(body, "description", min_len=0, max_len=1000, issues=issues)
    elif create:
        out["description"] = ""
    if "members" in body:
        out["members"] = _members(body["members"], issues)
    elif create:
        out["members"] = []
    if not create and not issues and not any(k in body for k in ("name", "description", "members")):
        issues.append({"path": [], "message": "Provide at least one field"})
    if issues:
        raise _invalid(issues)
    return out


async def _owned_agents(session: AsyncSession, scope: Scope, uuids: list[str] | None = None) -> list[Agent]:
    stmt = select(Agent).where(Agent.companyUuid == scope[0], Agent.ownerUuid == scope[1])
    if uuids is not None:
        stmt = stmt.where(Agent.uuid.in_(uuids))
    return list((await session.scalars(stmt.order_by(Agent.name, Agent.uuid))).all())


async def _team_members(session: AsyncSession, scope: Scope, team_uuid: str) -> list[tuple[AgentTeamMember, Agent]]:
    rows = await session.execute(
        select(AgentTeamMember, Agent)
        .join(Agent, Agent.uuid == AgentTeamMember.agentUuid)
        .where(AgentTeamMember.teamUuid == team_uuid, Agent.companyUuid == scope[0], Agent.ownerUuid == scope[1])
        .order_by(AgentTeamMember.role, AgentTeamMember.agentUuid)
    )
    return [(m, a) for m, a in rows.all()]


async def _to_dto(session: AsyncSession, scope: Scope, team: AgentTeam) -> dict[str, Any]:
    members = []
    for m, a in await _team_members(session, scope, team.uuid):
        members.append(
            {
                "role": m.role,
                "agentUuid": m.agentUuid,
                "agentName": a.name,
                **role_eligibility(m.role, compute_effective_permissions(a.roles, a.permissions)),
            }
        )
    return {
        "uuid": team.uuid,
        "companyUuid": team.companyUuid,
        "ownerUuid": team.ownerUuid,
        "name": team.name,
        "description": team.description,
        "createdAt": to_iso(team.createdAt),
        "updatedAt": to_iso(team.updatedAt),
        "members": members,
    }


async def _require_team(session: AsyncSession, scope: Scope, uuid: str, *, lock: bool = False) -> AgentTeam:
    if not _UUID.match(uuid):
        raise _not_found()
    stmt = select(AgentTeam).where(
        AgentTeam.uuid == uuid.lower(), AgentTeam.companyUuid == scope[0], AgentTeam.ownerUuid == scope[1]
    )
    team = await session.scalar(stmt.with_for_update() if lock else stmt)
    if team is None:
        raise _not_found()
    return team


async def _validate_members(
    session: AsyncSession, scope: Scope, members: list[dict[str, str]], retained: set[tuple[str, str]] | None = None
) -> None:
    uuids = list(dict.fromkeys(m["agentUuid"] for m in members))
    agents = await _owned_agents(session, scope, uuids) if uuids else []
    if len(agents) != len(uuids):
        raise ApiError(ErrorCode.VALIDATION_ERROR, "Invalid team members", 422)
    effective = {a.uuid: compute_effective_permissions(a.roles, a.permissions) for a in agents}
    invalid = []
    for m in members:
        if (m["role"], m["agentUuid"]) in (retained or set()):
            continue
        el = role_eligibility(m["role"], effective[m["agentUuid"]])
        if not el["eligible"]:
            invalid.append({**m, "missingPermissions": el["missingPermissions"]})
    if invalid:
        raise ApiError(ErrorCode.VALIDATION_ERROR, "Members lack required permissions", 422, {"members": invalid})


async def list_teams(session: AsyncSession, scope: Scope) -> list[dict[str, Any]]:
    rows = await session.scalars(
        select(AgentTeam)
        .where(AgentTeam.companyUuid == scope[0], AgentTeam.ownerUuid == scope[1])
        .order_by(AgentTeam.updatedAt.desc(), AgentTeam.uuid)
    )
    return [await _to_dto(session, scope, t) for t in rows.all()]


async def get_team(session: AsyncSession, scope: Scope, uuid: str) -> dict[str, Any]:
    return await _to_dto(session, scope, await _require_team(session, scope, uuid))


async def list_candidates(session: AsyncSession, scope: Scope) -> list[dict[str, Any]]:
    return [
        {
            "uuid": a.uuid,
            "name": a.name,
            "effectivePermissions": compute_effective_permissions(a.roles, a.permissions),
        }
        for a in await _owned_agents(session, scope)
    ]


async def create_team(session: AsyncSession, scope: Scope, body: Any) -> dict[str, Any]:
    data = _parse(body, create=True)
    await _validate_members(session, scope, data["members"])
    team = AgentTeam(companyUuid=scope[0], ownerUuid=scope[1], name=data["name"], description=data["description"])
    session.add(team)
    await session.flush()
    members = data["members"]
    session.add_all(AgentTeamMember(teamUuid=team.uuid, agentUuid=m["agentUuid"], role=m["role"]) for m in members)
    await session.commit()
    await session.refresh(team)
    return await _to_dto(session, scope, team)


async def update_team(session: AsyncSession, scope: Scope, uuid: str, body: Any) -> dict[str, Any]:
    team = await _require_team(session, scope, uuid, lock=True)
    data = _parse(body, create=False)
    if "members" in data:
        current = {(m.role, m.agentUuid) for m, _ in await _team_members(session, scope, team.uuid)}
        await _validate_members(session, scope, data["members"], current)
        await session.execute(delete(AgentTeamMember).where(AgentTeamMember.teamUuid == team.uuid))
        session.add_all(
            AgentTeamMember(teamUuid=team.uuid, agentUuid=m["agentUuid"], role=m["role"]) for m in data["members"]
        )
    for key in ("name", "description"):
        if key in data:
            setattr(team, key, data[key])
    await session.flush()
    team.updatedAt = utcnow_ms()  # Prisma @updatedAt bumps even when only members changed
    await session.commit()
    await session.refresh(team)
    return await _to_dto(session, scope, team)


async def delete_team(session: AsyncSession, scope: Scope, uuid: str) -> dict[str, bool]:
    team = await _require_team(session, scope, uuid, lock=True)
    members = [m for m, _ in await _team_members(session, scope, team.uuid)]
    base = {r: [m.agentUuid for m in members if m.role == r] for r in AGENT_TEAM_ROLES}
    configs = await session.scalars(
        select(ProjectAgentTeam).where(
            ProjectAgentTeam.companyUuid == scope[0],
            ProjectAgentTeam.ownerUuid == scope[1],
            ProjectAgentTeam.templateUuid == team.uuid,
        )
    )
    for cfg in configs.all():
        overrides = cfg.overrides if isinstance(cfg.overrides, dict) else {}
        cfg.snapshot = {**base, **overrides}
        cfg.templateUuid = None
        cfg.templateName = team.name
        cfg.revision = cfg.revision + 1
    await session.execute(delete(AgentTeamMember).where(AgentTeamMember.teamUuid == team.uuid))
    await session.delete(team)
    await session.commit()
    return {"deleted": True}


async def create_from_preset(session: AsyncSession, scope: Scope, body: Any) -> dict[str, Any]:
    issues: list[dict[str, Any]] = []
    if not isinstance(body, dict):
        raise _invalid([{"path": [], "message": "Expected object"}])
    issues = [{"path": [k], "message": "Unrecognized key"} for k in body if k != "presetId"]
    preset_id = _text(body, "presetId", min_len=1, max_len=10**9, issues=issues) if "presetId" in body else None
    if "presetId" not in body:
        issues.append(_missing_string("presetId"))
    if issues:
        raise _invalid(issues)
    preset = get_preset(preset_id or "")
    if preset is None:
        raise ApiError(ErrorCode.NOT_FOUND, "Agent team preset not found", 404)
    created: list[tuple[Agent, str]] = []
    for pm in preset.members:
        agent = Agent(
            companyUuid=scope[0],
            ownerUuid=scope[1],
            name=pm.agent_name,
            roles=list(pm.roles),
            permissions=list(pm.permissions),
            persona=pm.persona,
        )
        session.add(agent)
        created.append((agent, pm.role))
    await session.flush()
    team = AgentTeam(companyUuid=scope[0], ownerUuid=scope[1], name=preset.name, description=preset.description)
    session.add(team)
    await session.flush()
    session.add_all(AgentTeamMember(teamUuid=team.uuid, agentUuid=a.uuid, role=r) for a, r in created)
    await session.commit()
    await session.refresh(team)
    for a, _ in created:
        await session.refresh(a)
    return {
        "team": await _to_dto(session, scope, team),
        "createdAgents": [{"uuid": a.uuid, "name": a.name, "role": r} for a, r in created],
    }
