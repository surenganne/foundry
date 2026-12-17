"""Hand a user's open ideas over to the project team's lead agent: preview, then confirm with a signed token.
Port of src/services/project-team-handoff.service.ts. Callers: app/api/project_team.py. Reads Idea, Agent,
AgentInstance, ProjectAgentTeam/AgentTeam, ProjectAgentCwdPreference; on confirm rewrites the assignee of the candidate
ideas (status open -> elaborating), records an "assigned" activity each, re-anchors the cwd preference and bumps
the team revision. The token (HMAC-SHA256 over NEXTAUTH_SECRET, 5 minute TTL) binds the exact preview state:
any drift between preview and confirm is a 409 CONFLICT "preview again".
shortcut: the fingerprint is a canonical-JSON hash of the same ingredients as legacy, not byte-identical, so a token
minted by the legacy backend does not confirm here (and vice versa); previews are short lived so this only matters
for a request pair that straddles a backend switch. Concurrent confirms are serialized by the team advisory lock.
"""

import base64
import hashlib
import hmac
import json
import re
import time
from collections.abc import Callable
from dataclasses import asdict
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.context import UserAuthContext
from app.config import get_settings
from app.core.errors import ApiError
from app.core.event_bus import event_bus
from app.core.response import ErrorCode, to_iso
from app.models.hooks import utcnow_ms
from app.models.schema import Agent, AgentInstance, AgentTeam, Idea, ProjectAgentCwdPreference, ProjectAgentTeam
from app.services import project_agent_team as team_service
from app.services.activity import ActivityParams, create_activity_in_tx
from app.services.agent_team_presets import AGENT_TEAM_ROLES
from app.services.idea_status import compute_derived_status, rollup_theme_derived_status
from app.services.idea_task_context import load_idea_task_contexts
from app.services.project_access import AccessScope, get_project_access, level_at_least
from app.services.project_agent_cwd import materialize_agent_instance
from app.services.project_agent_team import team_error
from app.services.project_group_mutation import group_auth

PREVIEW_TTL_MS = 5 * 60 * 1000
_B64URL = re.compile(r"^[A-Za-z0-9_-]+$")
_HEX64 = re.compile(r"^[a-f0-9]{64}$")


def _conflict() -> ApiError:
    return team_error("CONFLICT", "Handoff preview changed or expired; preview again")


def _now_ms() -> int:
    return int(time.time() * 1000)


def _signature(payload: str) -> str:
    secret = get_settings().NEXTAUTH_SECRET
    if secret is None:
        raise ApiError(ErrorCode.INTERNAL_ERROR, "NEXTAUTH_SECRET is not set", 500)
    message = f"project-team-handoff:v1:{payload}".encode()
    return hmac.new(secret.get_secret_value().encode(), message, hashlib.sha256).hexdigest()


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _read_token(token: str) -> dict[str, Any]:
    parts = token.split(".")
    if len(parts) != 2 or not _B64URL.match(parts[0]) or not _HEX64.match(parts[1]):
        raise _conflict()
    if not hmac.compare_digest(_signature(parts[0]), parts[1]):
        raise _conflict()
    try:
        decoded = json.loads(base64.urlsafe_b64decode(parts[0] + "=" * (-len(parts[0]) % 4)))
    except ValueError:
        raise _conflict() from None
    ok = (
        isinstance(decoded, dict)
        and set(decoded) == {"version", "expiresAt", "fingerprint"}
        and decoded["version"] == 1
        and isinstance(decoded["expiresAt"], int)
        and not isinstance(decoded["expiresAt"], bool)
        and isinstance(decoded["fingerprint"], str)
        and _HEX64.match(decoded["fingerprint"]) is not None
    )
    if not ok or decoded["expiresAt"] <= _now_ms() or decoded["expiresAt"] > _now_ms() + PREVIEW_TTL_MS:
        raise _conflict()
    return dict(decoded)


def parse_input(body: Any) -> dict[str, Any]:
    """zod union: {leadAgentUuid, preview: true} | {leadAgentUuid, confirmationToken: 1..1024 chars}, both strict."""
    invalid = team_error(
        "VALIDATION_ERROR", "Invalid handoff request", {"formErrors": ["Invalid input"], "fieldErrors": {}}
    )
    if not isinstance(body, dict) or not team_service.is_uuid(body.get("leadAgentUuid")):
        raise invalid
    keys = set(body) - {"leadAgentUuid"}
    token = body.get("confirmationToken")
    if keys == {"preview"} and body["preview"] is True:
        return {"leadAgentUuid": body["leadAgentUuid"].lower(), "token": None}
    if keys == {"confirmationToken"} and isinstance(token, str) and 1 <= len(token) <= 1024:
        return {"leadAgentUuid": body["leadAgentUuid"].lower(), "token": token}
    raise invalid


def _derived_statuses(ideas: list[Idea], contexts: dict[str, Any]) -> dict[str, str]:
    """Leaf status from the idea + its proposals/tasks; containers roll up their children (cycles stay leaves)."""
    statuses = {
        i.uuid: compute_derived_status(i.status, i.elaborationStatus, contexts.get(i.uuid)).status for i in ideas
    }
    by_uuid = {i.uuid: i for i in ideas}
    children: dict[str, list[str]] = {}
    for idea in ideas:
        if idea.parentUuid and idea.parentUuid in by_uuid:
            children.setdefault(idea.parentUuid, []).append(idea.uuid)
    cyclic: set[str] = set()
    scanned: set[str] = set()
    for idea in ideas:
        path: list[str] = []
        index: dict[str, int] = {}
        cursor: str | None = idea.uuid
        while cursor and cursor in by_uuid and cursor not in scanned:
            if cursor in index:
                cyclic.update(path[index[cursor] :])
                break
            index[cursor] = len(path)
            path.append(cursor)
            cursor = by_uuid[cursor].parentUuid
        scanned.update(path)
    unresolved = {i.uuid: 0 for i in ideas if i.isContainer and i.uuid in children and i.uuid not in cyclic}
    ready: list[str] = []
    for uuid in unresolved:
        unresolved[uuid] = sum(1 for c in children[uuid] if c in unresolved)
        if not unresolved[uuid]:
            ready.append(uuid)
    for uuid in ready:  # appended to while iterating: a topological sweep, children before parents
        statuses[uuid] = rollup_theme_derived_status([statuses[c] for c in children[uuid]])[0].status
        parent = by_uuid[uuid].parentUuid
        if parent and parent in unresolved:
            unresolved[parent] -= 1
            if not unresolved[parent]:
                ready.append(parent)
    return statuses


def _plain(value: Any) -> Any:
    if isinstance(value, datetime):
        return to_iso(value)
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_plain(v) for v in value]
    return value


def _row(obj: Any) -> dict[str, Any] | None:
    return None if obj is None else {c.key: getattr(obj, c.key) for c in obj.__table__.columns if c.key != "id"}


async def _read_state(session: AsyncSession, auth: UserAuthContext, project_uuid: str, lead: str) -> dict[str, Any]:
    scope = AccessScope(session, group_auth(auth.company_uuid, auth))
    access = await get_project_access(scope, project_uuid)
    if access.project is None or not level_at_least(access.level, "viewer"):
        raise team_error("NOT_FOUND", "Project not found")
    if not level_at_least(access.level, "editor"):
        raise team_error("FORBIDDEN", "Editor project access is required for handoff")
    company, owner = auth.company_uuid, auth.actor_uuid
    team = await team_service.get_project_agent_team(session, auth, project_uuid)
    config = (
        await session.execute(
            select(ProjectAgentTeam)
            .where(
                ProjectAgentTeam.companyUuid == company,
                ProjectAgentTeam.ownerUuid == owner,
                ProjectAgentTeam.projectUuid == project_uuid,
            )
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if team is None or config is None:
        raise team_error("NOT_FOUND", "Project team not found")
    if not any(m["agentUuid"] == lead and m["eligible"] for m in team["roles"]["lead"]):
        raise team_error("CONFLICT", "Select a current eligible lead and preview again")
    owned = set(await session.scalars(select(Agent.uuid).where(Agent.companyUuid == company, Agent.ownerUuid == owner)))
    if lead not in owned:
        raise _conflict()
    instance_rows = (
        await session.execute(
            select(AgentInstance.uuid, AgentInstance.agentUuid).where(
                AgentInstance.companyUuid == company, AgentInstance.agentUuid.in_(owned)
            )
        )
    ).all()
    instance_agents = {r.uuid: r.agentUuid for r in instance_rows}
    ideas = list(
        (
            await session.scalars(
                select(Idea)
                .where(Idea.companyUuid == company, Idea.projectUuid == project_uuid)
                .order_by(Idea.uuid.asc())
                .execution_options(populate_existing=True)
            )
        ).all()
    )
    contexts = await load_idea_task_contexts(session, company, [(i.uuid, project_uuid) for i in ideas])
    statuses = _derived_statuses(ideas, contexts)

    def candidate(idea: Idea) -> bool:
        if not idea.assigneeUuid or statuses[idea.uuid] == "done" or idea.status in ("done", "closed"):
            return False
        if idea.assigneeType == "user":
            return idea.assigneeUuid == owner
        if idea.assigneeType == "agent":
            return idea.assigneeUuid in owned
        return idea.assigneeType == "agent_instance" and idea.assigneeUuid in instance_agents

    candidates = [i for i in ideas if candidate(i)]
    template = None
    if config.templateUuid:
        template = (
            await session.execute(
                select(AgentTeam.uuid, AgentTeam.updatedAt).where(
                    AgentTeam.uuid == config.templateUuid,
                    AgentTeam.companyUuid == company,
                    AgentTeam.ownerUuid == owner,
                )
            )
        ).first()
    preference = (
        await session.execute(
            select(ProjectAgentCwdPreference)
            .where(
                ProjectAgentCwdPreference.companyUuid == company,
                ProjectAgentCwdPreference.userUuid == owner,
                ProjectAgentCwdPreference.projectUuid == project_uuid,
                ProjectAgentCwdPreference.agentUuid == lead,
            )
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    fields = (
        "uuid",
        "status",
        "assigneeType",
        "assigneeUuid",
        "assignedAt",
        "updatedAt",
        "cwdSource",
        "cwdHost",
        "runtimeCwd",
    )
    fingerprint_source = {
        "companyUuid": company,
        "actorUuid": owner,
        "projectUuid": project_uuid,
        "leadAgentUuid": lead,
        "config": _row(config),
        "template": None if template is None else {"uuid": template.uuid, "updatedAt": template.updatedAt},
        "preference": _row(preference),
        "roles": [
            [
                role,
                sorted(
                    (
                        {
                            "agentUuid": m["agentUuid"],
                            "eligible": m["eligible"],
                            "hasProjectAccess": m["hasProjectAccess"],
                            "missingPermissions": sorted(m["missingPermissions"]),
                        }
                        for m in team["roles"][role]
                    ),
                    key=lambda m: m["agentUuid"],
                ),
            ]
            for role in AGENT_TEAM_ROLES
        ],
        "candidates": [
            {**{f: getattr(i, f) for f in fields}, "logicalAgentUuid": instance_agents.get(i.assigneeUuid or "")}
            for i in candidates
        ],
        "lifecycle": {
            "ideas": [
                {f: getattr(i, f) for f in ("uuid", "status", "elaborationStatus", "parentUuid", "isContainer")}
                for i in ideas
            ],
            "contexts": {uuid: asdict(ctx) for uuid, ctx in contexts.items()},
        },
    }
    canonical = json.dumps(_plain(fingerprint_source), sort_keys=True, separators=(",", ":"), default=str)
    return {
        "config": config,
        "preference": preference,
        "fingerprint": hashlib.sha256(canonical.encode()).hexdigest(),
        "candidates": candidates,
        "instance_agents": instance_agents,
        "statuses": statuses,
    }


def _public(state: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {
            "uuid": i.uuid,
            "title": i.title,
            "status": i.status,
            "assigneeType": i.assigneeType,
            "assigneeUuid": i.assigneeUuid,
            "derivedStatus": state["statuses"][i.uuid],
        }
        for i in state["candidates"]
    ]


async def handoff_project_team(
    session: AsyncSession, auth: UserAuthContext, project_uuid: str, body: Any
) -> dict[str, Any]:
    request = parse_input(body)
    if not team_service.is_uuid(project_uuid):
        raise team_error("NOT_FOUND", "Project not found")
    project_uuid = project_uuid.lower()
    lead: str = request["leadAgentUuid"]
    confirmed = _read_token(request["token"]) if request["token"] else None
    company, owner = auth.company_uuid, auth.actor_uuid
    if confirmed is None:
        state = await _read_state(session, auth, project_uuid, lead)
        expires = _now_ms() + PREVIEW_TTL_MS
        payload = _b64url(
            json.dumps(
                {"version": 1, "expiresAt": expires, "fingerprint": state["fingerprint"]}, separators=(",", ":")
            ).encode()
        )
        candidates = _public(state)
        return {
            "candidates": candidates,
            "count": len(candidates),
            "confirmationToken": f"{payload}.{_signature(payload)}",
            "expiresAt": to_iso(datetime.fromtimestamp(expires / 1000, UTC).replace(tzinfo=None)),
        }

    await team_service.lock_team(session, {"projectUuid": project_uuid, "ownerUuid": owner})
    state = await _read_state(session, auth, project_uuid, lead)
    if confirmed["expiresAt"] <= _now_ms() or confirmed["fingerprint"] != state["fingerprint"]:
        raise _conflict()
    instance_agents: dict[str, str] = state["instance_agents"]
    changed = [
        i
        for i in state["candidates"]
        if not (i.assigneeType == "agent" and i.assigneeUuid == lead)
        and not (i.assigneeType == "agent_instance" and instance_agents.get(i.assigneeUuid or "") == lead)
    ]
    preference: ProjectAgentCwdPreference | None = state["preference"]
    instance_uuid: str | None = None
    if changed and preference is not None:
        if not preference.host or not preference.cwd:
            raise team_error("CONFLICT", "Project fixed working directory is invalid")
        instance_uuid = await materialize_agent_instance(session, company, lead, preference.host, preference.cwd)
        preference.anchorAgentInstanceUuid = instance_uuid
    publishers: list[Callable[[], None]] = []
    for idea in changed:
        now = utcnow_ms()
        result = await session.execute(
            update(Idea)
            .where(
                Idea.uuid == idea.uuid,
                Idea.companyUuid == company,
                Idea.projectUuid == project_uuid,
                Idea.assigneeType == idea.assigneeType,
                Idea.assigneeUuid == idea.assigneeUuid,
                Idea.status == idea.status,
                Idea.updatedAt == idea.updatedAt,
            )
            .values(
                assigneeType="agent_instance" if instance_uuid else "agent",
                assigneeUuid=instance_uuid or lead,
                status="elaborating" if idea.status == "open" else idea.status,
                assignedByType="user",
                assignedByUuid=owner,
                assignedAt=now,
                cwdSource="project_fixed" if preference else None,
                cwdHost=preference.host if preference else None,
                runtimeCwd=preference.cwd if preference else None,
                updatedAt=now,
            )
        )
        if result.rowcount != 1:  # type: ignore[attr-defined]
            raise _conflict()
        value: dict[str, Any] = {"assigneeType": "agent", "assigneeUuid": lead}
        if instance_uuid:
            value["instanceUuid"] = instance_uuid
        if preference:
            value |= {"resolvedCwdSource": "project_fixed", "resolvedCwdHost": preference.host}
            value["resolvedRuntimeCwd"] = preference.cwd
        _, publish = await create_activity_in_tx(
            session,
            ActivityParams(
                company_uuid=company,
                project_uuid=project_uuid,
                target_type="idea",
                target_uuid=idea.uuid,
                actor_type="user",
                actor_uuid=owner,
                action="assigned",
                value=value,
            ),
        )
        event = {"companyUuid": company, "projectUuid": project_uuid, "entityType": "idea", "entityUuid": idea.uuid}
        publishers += [publish, lambda e=event: event_bus.emit_change({**e, "action": "updated"})]  # type: ignore[misc]
    config: ProjectAgentTeam = state["config"]
    saved = await session.execute(
        update(ProjectAgentTeam)
        .where(
            ProjectAgentTeam.uuid == config.uuid,
            ProjectAgentTeam.companyUuid == company,
            ProjectAgentTeam.ownerUuid == owner,
            ProjectAgentTeam.projectUuid == project_uuid,
            ProjectAgentTeam.revision == config.revision,
        )
        .values(lastLeadAgentUuid=lead, revision=ProjectAgentTeam.revision + 1, updatedAt=utcnow_ms())
    )
    if saved.rowcount != 1:  # type: ignore[attr-defined]
        raise _conflict()
    candidates = _public(state)
    await session.commit()
    for publish in publishers:
        publish()
    return {"candidates": candidates, "count": len(candidates), "changedCount": len(changed)}
