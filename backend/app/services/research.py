"""Explicit "Research" request for an idea. Port of requestResearch (src/services/research.service.ts).

Callers: app/api/research.py. Tables: Idea (read, optional assignee re-pin), Agent, Project / ProjectMember
(private-project re-check), DaemonConnection / DaemonSession / DaemonSessionTurn (origin + one pending turn),
Notification (audit row).

Order: validate the request and resolve the agent's directory target, then under the project + idea row locks re-check
everything that could have changed (assignment, owner, permissions, private-project membership, eligibility, origin
online), then create the session / pending turn / notification and ping the origin daemon.
shortcut: the legacy code did the last step in ONE transaction; the shared turn helpers here commit on their own, so a
failure after the turn is created leaves the turn without its audit notification. The wake itself re-checks eligibility
at admission (daemon_wake `research_stage_changed`), so a stale turn cannot run. Upgrade when the turn helpers accept
a caller-owned transaction.
"""

import os
import uuid as uuid_lib
from collections.abc import Mapping
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.permissions import compute_effective_permissions
from app.core.event_bus import event_bus
from app.models.hooks import utcnow_ms
from app.models.schema import Agent, DaemonConnection, DaemonSession, Idea, Notification, Project, ProjectMember
from app.services import daemon_connection, daemon_turns
from app.services.actor_identity import resolve_assignee_agent_uuid
from app.services.daemon_connection import is_effectively_online
from app.services.daemon_sessions import RESEARCH_INSTRUCTION_PREFIX, session_view
from app.services.daemon_turn_create import create_pending_turn, resolve_or_create_session
from app.services.project_access import filter_recipients_by_project_access
from app.services.project_agent_cwd import resolve_project_agent_cwd_target
from app.services.research_eligibility import get_research_eligibility, lock_research_project

REQUIRED_PERMISSIONS = ("idea:read", "idea:write", "proposal:read", "task:read", "document:read", "document:write")
LOCKED_IDEA_FIELDS = ("projectUuid", "assigneeType", "assigneeUuid", "cwdSource", "cwdHost", "runtimeCwd")


class ResearchError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def compose_research_instruction(idea_uuid: str) -> str:
    return "\n".join(
        [
            f"{RESEARCH_INSTRUCTION_PREFIX} Explicit, one-time research request for ideaUuid: {idea_uuid}.",
            "This is the existing Idea's root conversation. Before research and again before saving, re-read the Idea, "
            "ALL related proposals/tasks and execution history including theme descendants. If development has begun, "
            "report that the stage changed and STOP without research or edits.",
            "Invoke the shared research skill for ONE bounded pass (approximately 2–5 minutes, at most 5 deeply "  # noqa: RUF001 - verbatim legacy prompt
            "read sources). Reuse existing evidence. An explicit user instruction to skip research takes precedence. "
            "Tools unavailable, empty results, or exhausted budget: record the limitation and stop.",
            "Attach useful sources through existing references and obtain real UUIDs. Read the latest Idea content "
            "immediately before saving and MERGE concise findings, source citations using ref:UUID, implications, "
            "unknowns, and the stopping reason; preserve user text and existing evidence.",
            "Preserve all elaboration rounds, questions, answers and resolved state. Do not create or claim an Idea, "
            "start elaboration, submit or modify a Proposal, change task status, or start development. If findings "
            "affect an approved proposal, only record the impact and revision needs in the Idea.",
            "Report the findings and END this turn. This menu invocation does not resume the Idea or Proposal "
            "workflow. A later explicit Research request may run another bounded pass.",
        ]
    )


async def _agent_ok(session: AsyncSession, company: str, agent_uuid: str, owner: str) -> Agent:
    agent = (
        await session.execute(
            select(Agent)
            .where(Agent.companyUuid == company, Agent.uuid == agent_uuid)
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if agent is None or agent.ownerUuid != owner:
        raise ResearchError("permission_denied")
    perms = compute_effective_permissions(agent.roles, agent.permissions)
    if not all(p in perms for p in REQUIRED_PERMISSIONS):
        raise ResearchError("permission_denied")
    return agent


async def request_research(
    session: AsyncSession,
    *,
    company: str,
    actor_uuid: str,
    idea_uuid: str,
    temporary_cwd: dict[str, str] | None = None,
    temporary_agent_uuid: str | None = None,
    selection: Mapping[str, str | None] | None = None,
) -> dict[str, Any]:
    idea = (
        await session.execute(select(Idea).where(Idea.companyUuid == company, Idea.uuid == idea_uuid))
    ).scalar_one_or_none()
    if idea is None:
        raise ResearchError("idea_not_found")
    project_uuid, title = idea.projectUuid, idea.title
    snapshot = {k: getattr(idea, k) for k in LOCKED_IDEA_FIELDS}
    assigned_agent = await resolve_assignee_agent_uuid(session, company, idea.assigneeType, idea.assigneeUuid)
    agent_uuid = (selection or {}).get("agentUuid") or assigned_agent
    if not agent_uuid:
        raise ResearchError("assignment_required")
    if assigned_agent and agent_uuid != assigned_agent:
        raise ResearchError("target_changed")
    if temporary_cwd and temporary_agent_uuid != agent_uuid:
        raise ResearchError("target_changed")
    agent = await _agent_ok(session, company, agent_uuid, actor_uuid)
    owner_uuid = agent.ownerUuid
    allowed = await filter_recipients_by_project_access(
        session, company, project_uuid, [("agent", agent_uuid)], lambda r: r
    )
    if not allowed:
        raise ResearchError("permission_denied")

    same_agent = assigned_agent == agent_uuid
    target = await resolve_project_agent_cwd_target(
        session,
        company,
        actor_uuid,
        project_uuid,
        agent_uuid,
        temporary_target=temporary_cwd,
        registered_instance_uuid=snapshot["assigneeUuid"]
        if same_agent and snapshot["assigneeType"] == "agent_instance"
        else None,
        registered_source="project_fixed" if same_agent and snapshot["cwdSource"] == "project_fixed" else None,
        registered_host=snapshot["cwdHost"] if same_agent else None,
        registered_runtime_cwd=snapshot["runtimeCwd"] if same_agent else None,
    )
    picked = (selection or {}).get("instanceUuid")
    if picked and target["source"] != "project_fixed":  # a picked instance never overrides the fixed directory
        target = await resolve_project_agent_cwd_target(
            session,
            company,
            actor_uuid,
            project_uuid,
            agent_uuid,
            temporary_target=temporary_cwd,
            registered_instance_uuid=picked,
        )

    existing = (
        await session.execute(
            select(DaemonSession).where(
                DaemonSession.companyUuid == company,
                DaemonSession.agentUuid == agent_uuid,
                DaemonSession.sessionId == idea_uuid,
            )
        )
    ).scalar_one_or_none()
    if existing is None and target["source"] == "unconfigured":
        connections = await daemon_connection.list_connections_for_agent(session, company, agent_uuid)
        if sum(1 for c in connections if c["effectiveStatus"] == "online") > 1:
            raise ResearchError("assignment_required")
    origin_uuid = (existing.originConnectionUuid if existing else None) or target["connectionUuid"]
    if not origin_uuid:
        raise ResearchError("agent_offline")
    if target["source"] != "unconfigured" and (
        target["availability"] != "ready"
        or (
            existing
            and (
                target["connectionUuid"] != existing.originConnectionUuid
                or (existing.runtimeCwd and target["cwd"] != existing.runtimeCwd)
            )
        )
    ):
        raise ResearchError("agent_offline" if target["availability"] != "ready" else "origin_conflict")

    instruction = compose_research_instruction(idea_uuid)
    dedicated = os.environ.get("FOUNDRY_DEDICATED_OPERATION_WRITES") != "false"

    await lock_research_project(session, company, project_uuid)
    await session.execute(
        text('SELECT uuid FROM "Idea" WHERE uuid = :u AND "companyUuid" = :c FOR UPDATE'),
        {"u": idea_uuid, "c": company},
    )
    current = (
        await session.execute(
            select(Idea)
            .where(Idea.companyUuid == company, Idea.uuid == idea_uuid)
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if current is None:
        raise ResearchError("idea_not_found")
    if any(getattr(current, k) != v for k, v in snapshot.items()):
        raise ResearchError("target_changed")
    agent = await _agent_ok(session, company, agent_uuid, actor_uuid)
    visibility = (
        await session.execute(
            select(Project.visibility).where(Project.uuid == project_uuid, Project.companyUuid == company)
        )
    ).scalar_one_or_none()
    if visibility is None:
        raise ResearchError("idea_not_found")
    if visibility == "private":  # re-checked under the project lock, which membership changes also take

        async def role_of(user: str | None) -> str | None:
            if not user:
                return None
            return (
                await session.execute(
                    select(ProjectMember.role).where(
                        ProjectMember.projectUuid == project_uuid, ProjectMember.userUuid == user
                    )
                )
            ).scalar_one_or_none()

        owner_role, actor_role = await role_of(owner_uuid), await role_of(actor_uuid)
        if not owner_role or not actor_role or actor_role == "viewer":
            raise ResearchError("permission_denied")
    eligible, reason = await get_research_eligibility(session, company, idea_uuid)
    if not eligible:
        raise ResearchError(reason or "idea_not_found")
    origin = (
        await session.execute(
            select(DaemonConnection).where(
                DaemonConnection.companyUuid == company,
                DaemonConnection.uuid == origin_uuid,
                DaemonConnection.agentUuid == agent_uuid,
            )
        )
    ).scalar_one_or_none()
    if origin is None or not is_effectively_online(origin.status, origin.lastSeenAt):
        raise ResearchError("agent_offline")
    if target["source"] != "unconfigured" and (
        origin.host != target["host"]
        or (target["source"] == "registered_instance" and not snapshot["runtimeCwd"] and origin.cwd != target["cwd"])
    ):
        raise ResearchError("target_changed")
    pinned = (
        await session.execute(
            select(DaemonSession).where(
                DaemonSession.companyUuid == company,
                DaemonSession.agentUuid == agent_uuid,
                DaemonSession.sessionId == idea_uuid,
            )
        )
    ).scalar_one_or_none()
    if pinned and (
        pinned.originConnectionUuid != origin_uuid
        or pinned.directIdeaUuid != idea_uuid
        or (target["source"] != "unconfigured" and pinned.runtimeCwd and pinned.runtimeCwd != target["cwd"])
    ):
        raise ResearchError("origin_conflict")
    ds = await resolve_or_create_session(
        session,
        company=company,
        agent=agent_uuid,
        session_id=idea_uuid,
        direct_idea_uuid=idea_uuid,
        origin_connection_uuid=origin_uuid,
        runtime_cwd=(pinned.runtimeCwd if pinned else None) or target["cwd"] or origin.cwd,
    )
    if ds.originConnectionUuid != origin_uuid or ds.directIdeaUuid != idea_uuid:
        raise ResearchError("origin_conflict")
    session_uuid, runtime_cwd = ds.uuid, ds.runtimeCwd
    await session.execute(text('SELECT uuid FROM "DaemonSession" WHERE uuid = :u FOR UPDATE'), {"u": session_uuid})
    turn = await create_pending_turn(
        session,
        session_uuid=session_uuid,
        trigger="research_requested" if dedicated else "human_instruction",
        prompt_text=instruction,
        operation_payload={"version": 1, "kind": "research", "ideaUuid": idea_uuid} if dedicated else None,
    )
    now = utcnow_ms()
    if selection:  # an explicit selection is not a lifecycle assignment: status / elaboration / content are kept
        instance = target["agentInstanceUuid"] or origin.agentInstanceUuid
        row = (
            await session.execute(select(Idea).where(Idea.uuid == idea_uuid, Idea.companyUuid == company))
        ).scalar_one()
        row.assigneeType = "agent_instance" if instance else "agent"
        row.assigneeUuid = instance or agent_uuid
        row.assignedByType, row.assignedByUuid, row.assignedAt = "user", actor_uuid, now
        row.cwdSource = "project_fixed" if target["source"] == "project_fixed" else None
        row.cwdHost = target["host"] or origin.host
        row.runtimeCwd = runtime_cwd
        row.updatedAt = now
    session.add(
        Notification(
            uuid=str(uuid_lib.uuid4()),
            companyUuid=company,
            projectUuid=project_uuid,
            projectName="",
            recipientType="agent",
            recipientUuid=agent_uuid,
            entityType="idea",
            entityUuid=idea_uuid,
            entityTitle=title,
            action="research_requested" if dedicated else "human_instruction",
            message="Research requested",
            actorType="user",
            actorUuid=actor_uuid,
            actorName="",
            instructionText=instruction,
            updatedAt=now,
        )
    )
    await session.commit()
    daemon_turns.deliver_turn_ping(target_connection_uuid=origin_uuid, turn_uuid=turn["uuid"], runtime_cwd=runtime_cwd)
    event_bus.emit_change(
        {"companyUuid": company, "projectUuid": project_uuid, "entityType": "idea", "entityUuid": idea_uuid}
        | {"action": "updated"}
    )
    ds_row = (await session.execute(select(DaemonSession).where(DaemonSession.uuid == session_uuid))).scalar_one()
    return {
        "session": session_view(ds_row, None),
        "sessionUuid": session_uuid,
        "turnUuid": turn["uuid"],
        "agentUuid": agent_uuid,
    }
