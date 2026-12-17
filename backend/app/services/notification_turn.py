"""Wake notification -> DaemonSessionTurn bridge. Port of src/services/notification-turn.ts (createTurnAndResolveTarget,
resolveWakeSessionAnchor, pin / origin selection). Callers: app/services/notification_create.py (the single place where
every wake-triggering Notification row is born) and app/services/daemon_instruction.py.
Tables read: Agent, AgentInstance, Task, Idea, Proposal, ProjectAgentCwdPreference, DaemonSession, DaemonConnection;
written via daemon_turn_create (DaemonSession upsert / origin repoint, DaemonSessionTurn insert).

Policy kept from legacy: only an ONLINE connection is wakeable; every pin (mention markup, task / idea agent_instance
assignment, project cwd preference) is HARD, so an offline pin is notify-only (no turn, no ping) and `suppressWake` is
set; a directed wake emits a `deliver_turn` control ping on the target connection. Any failure while creating the turn
is logged and swallowed (the notification itself stands).

Not ported (6d): research eligibility for `research_requested` (such wakes create no turn, as in legacy).
"""

import logging
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.hooks import utcnow_ms
from app.models.schema import (
    Agent,
    AgentInstance,
    DaemonSession,
    Idea,
    ProjectAgentCwdPreference,
    Proposal,
    Task,
)
from app.services import daemon_turn_create, daemon_turns
from app.services.daemon_connection import list_connections_for_agent
from app.services.daemon_transcript import parse_session_anchor, parse_wake_context
from app.services.lineage import resolve_direct_idea_uuid, resolve_root_idea
from app.services.project_access import can_actor_access_project

log = logging.getLogger(__name__)

ACTION_TO_TURN_TRIGGER: dict[str, str] = {
    "idea_creation_requested": "idea_creation_requested",
    "research_requested": "research_requested",
    "mentioned": "mentioned",
    "elaboration_requested": "elaboration",
    "elaboration_answered": "elaboration",
    "elaboration_verified": "elaboration_verified",
    "start_development": "start_development",
    "yolo_requested": "yolo_requested",
    "human_instruction": "human_instruction",
    "task_assigned": "task_assigned",
    "task_reopened": "task_assigned",
    "task_verified": "task_assigned",
    "idea_claimed": "task_assigned",
    "proposal_approved": "task_assigned",
    "proposal_rejected": "task_assigned",
}
LINEAGE_ENTITY_TYPES = ("task", "document", "proposal", "idea")
IDEA_SESSION_ORIGIN_UPGRADE_TRIGGERS = frozenset(
    {"task_assigned", "elaboration", "elaboration_verified", "start_development", "yolo_requested"}
)
RESIDUAL_CWD_UPGRADE_TRIGGERS = IDEA_SESSION_ORIGIN_UPGRADE_TRIGGERS | {"mentioned"}
INVALID_PROJECT_CWD_HOST = "\x00invalid-project-cwd"

Pin = dict[str, Any]  # {host, cwd, soft, runtimeCwd?}
Selection = tuple[str, dict[str, Any] | None]  # (kind, connection view)


def trigger_for_action(action: str) -> str | None:
    return ACTION_TO_TURN_TRIGGER.get(action)


def _make_pin(host: str | None, cwd: str | None, soft: bool) -> Pin | None:
    has_host, has_cwd = bool(host), bool(cwd)
    if not has_host and not has_cwd:
        return None
    return {"host": host or "", "cwd": cwd if has_cwd else None, "soft": soft}


async def _instance_place(session: AsyncSession, company: str, instance_uuid: str) -> Any:
    a = AgentInstance
    return (
        await session.execute(
            select(a.host, a.cwd, a.agentUuid).where(a.uuid == instance_uuid, a.companyUuid == company)
        )
    ).first()


async def _logical_assignee(session: AsyncSession, company: str, assignee: Any) -> str | None:
    if assignee is None:
        return None
    if assignee.assigneeType == "agent":
        return str(assignee.assigneeUuid) if assignee.assigneeUuid else None
    if assignee.assigneeType == "agent_instance" and assignee.assigneeUuid:
        place = await _instance_place(session, company, assignee.assigneeUuid)
        return str(place.agentUuid) if place else None
    return None


async def resolve_wake_session_anchor(session: AsyncSession, ctx: dict[str, Any], direct_idea_uuid: str | None) -> str:
    if not direct_idea_uuid:
        return str(ctx["entityUuid"])
    company = ctx["companyUuid"]
    if ctx["action"] in ("human_instruction", "idea_creation_requested", "research_requested"):
        return direct_idea_uuid
    hint = ctx.get("sessionAnchorHint")
    if hint:
        if hint == "idea":
            return direct_idea_uuid
        anchor = parse_session_anchor(hint, direct_idea_uuid)
        if (
            anchor["kind"] in ("task", "review")
            and await resolve_direct_idea_uuid(session, company, anchor["entityType"], anchor["entityUuid"])
            == direct_idea_uuid
        ):
            return anchor["sessionId"]
        log.warning("Invalid wake session anchor hint; using Idea session: %s", hint)
        return direct_idea_uuid
    if ctx["entityType"] == "task":
        task = (
            await session.execute(
                select(Task.assigneeType, Task.assigneeUuid).where(
                    Task.companyUuid == company, Task.uuid == ctx["entityUuid"]
                )
            )
        ).first()
        if await _logical_assignee(session, company, task) == ctx["recipientUuid"]:
            idea = (
                await session.execute(
                    select(Idea.assigneeType, Idea.assigneeUuid).where(
                        Idea.companyUuid == company, Idea.uuid == direct_idea_uuid
                    )
                )
            ).first()
            orchestrator = await _logical_assignee(session, company, idea)
            if orchestrator != ctx["recipientUuid"] or ctx["action"] in ("task_assigned", "task_reopened"):
                return f"task:{ctx['entityUuid']}"
    return direct_idea_uuid


async def _idea_instance_pin(session: AsyncSession, ctx: dict[str, Any], idea_uuid: str | None) -> Pin | None:
    if not idea_uuid:
        return None
    idea = (
        await session.execute(
            select(Idea.assigneeType, Idea.assigneeUuid, Idea.cwdHost, Idea.runtimeCwd).where(
                Idea.uuid == idea_uuid, Idea.companyUuid == ctx["companyUuid"]
            )
        )
    ).first()
    if idea is None or idea.assigneeType != "agent_instance" or not idea.assigneeUuid:
        return None
    place = await _instance_place(session, ctx["companyUuid"], idea.assigneeUuid)
    if place is None or place.agentUuid != ctx["recipientUuid"]:
        return None
    if idea.runtimeCwd:
        host = idea.cwdHost if idea.cwdHost and idea.cwdHost.strip() else place.host
        return {"host": host, "cwd": None, "runtimeCwd": idea.runtimeCwd, "soft": False}
    return _make_pin(place.host, place.cwd, False)


async def _resolve_pinned_target(session: AsyncSession, ctx: dict[str, Any], trigger: str) -> Pin | None:
    source = ctx.get("resolvedCwdSource")
    if source and source != "unconfigured":
        invalid = ctx.get("resolvedCwdAvailability") == "invalid"
        host = INVALID_PROJECT_CWD_HOST if invalid else ctx.get("resolvedCwdHost")
        return {"host": host or "", "cwd": None, "runtimeCwd": ctx.get("resolvedRuntimeCwd"), "soft": False}
    if ctx.get("temporaryHost") and ctx.get("temporaryRuntimeCwd"):
        return {"host": ctx["temporaryHost"], "cwd": None, "runtimeCwd": ctx["temporaryRuntimeCwd"], "soft": False}
    if trigger == "mentioned":
        return _make_pin(ctx.get("pinnedHost"), ctx.get("pinnedCwd"), False)
    if ctx["entityType"] not in LINEAGE_ENTITY_TYPES:
        return None
    company = ctx["companyUuid"]
    if ctx["entityType"] == "task":
        task = (
            await session.execute(
                select(Task.assigneeType, Task.assigneeUuid, Task.cwdHost, Task.runtimeCwd).where(
                    Task.uuid == ctx["entityUuid"], Task.companyUuid == company
                )
            )
        ).first()
        if task is not None and task.assigneeType == "agent_instance" and task.assigneeUuid:
            place = await _instance_place(session, company, task.assigneeUuid)
            if place is not None:
                if task.runtimeCwd:
                    host = task.cwdHost if task.cwdHost and task.cwdHost.strip() else place.host
                    return {"host": host, "cwd": None, "runtimeCwd": task.runtimeCwd, "soft": False}
                pin = _make_pin(place.host, place.cwd, False)
                if pin:
                    return pin
    if ctx["entityType"] == "idea":
        own = await resolve_direct_idea_uuid(session, company, "idea", ctx["entityUuid"])
        own_pin = await _idea_instance_pin(session, ctx, own)
        if own_pin:
            return own_pin
    root = (await resolve_root_idea(session, company, ctx["entityType"], ctx["entityUuid"])).get("rootIdeaUuid")
    return await _idea_instance_pin(session, ctx, root)


async def _project_owner_cwd_pin(session: AsyncSession, company: str, agent: str, project_uuid: str) -> Pin | None:
    try:
        owner = (
            await session.execute(select(Agent.ownerUuid).where(Agent.uuid == agent, Agent.companyUuid == company))
        ).scalar_one_or_none()
        if not owner:
            return None
        p = ProjectAgentCwdPreference
        pref = (
            await session.execute(
                select(p.host, p.cwd)
                .where(
                    p.companyUuid == company, p.userUuid == owner, p.projectUuid == project_uuid, p.agentUuid == agent
                )
                .limit(1)
            )
        ).first()
        return _make_pin(pref.host, pref.cwd, False) if pref else None
    except Exception:
        log.warning("resolveProjectOwnerCwdPin failed; degrading to online-first", exc_info=True)
        return None


def _online(connections: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [c for c in connections if c["effectiveStatus"] == "online"]


def select_origin_connection(connections: list[dict[str, Any]], pin: Pin | None) -> Selection:
    if pin:
        for c in connections:
            same_cwd = True if pin.get("runtimeCwd") else c["cwd"] == pin["cwd"]
            if c["host"] == pin["host"] and same_cwd and c["effectiveStatus"] == "online":
                return "directed", c
        if not pin["soft"]:
            return "offline_pin", None
    online = _online(connections)
    return ("online_first", online[0]) if online else ("none", None)


async def resolve_idea_session_origin_target(
    session: AsyncSession, company: str, agent: str, direct_idea_uuid: str | None, connections: list[dict[str, Any]]
) -> dict[str, Any] | None:
    if not direct_idea_uuid:
        return None
    origin = (
        await session.execute(
            select(DaemonSession.originConnectionUuid).where(
                DaemonSession.companyUuid == company,
                DaemonSession.agentUuid == agent,
                DaemonSession.sessionId == direct_idea_uuid,
            )
        )
    ).first()
    if origin is None:
        return None
    return next((c for c in _online(connections) if c["uuid"] == origin.originConnectionUuid), None)


def _empty() -> dict[str, Any]:
    return {"turn": None, "targetConnectionUuid": None, "runtimeCwd": None, "suppressWake": False}


async def _entity_title(session: AsyncSession, company: str, anchor: dict[str, str]) -> str | None:
    model: Any = {"task": Task, "proposal": Proposal}.get(anchor["entityType"], Idea)
    return (
        await session.execute(
            select(model.title).where(model.companyUuid == company, model.uuid == anchor["entityUuid"])
        )
    ).scalar_one_or_none()


async def create_turn_and_resolve_target(session: AsyncSession, ctx: dict[str, Any]) -> dict[str, Any]:
    """Create the wake turn (when the recipient is an agent with an online, allowed connection) and say where to wake.

    Result: `{turn, sessionId?, wakeContext?, targetConnectionUuid, runtimeCwd, suppressWake}`.
    """
    trigger = trigger_for_action(ctx["action"])
    if trigger is None or trigger in ("idea_creation_requested", "research_requested"):
        return _empty()
    if ctx["recipientType"] != "agent":
        return _empty()
    company, agent = ctx["companyUuid"], ctx["recipientUuid"]
    suppressed = {**_empty(), "suppressWake": True}

    async def can_receive() -> bool:
        project = ctx.get("projectUuid")
        return not project or await can_actor_access_project(session, company, "agent", agent, project, "viewer")

    try:
        if not await can_receive():
            return suppressed
        connections = await list_connections_for_agent(session, company, agent)
        pin = await _resolve_pinned_target(session, ctx, trigger)
        kind, origin = select_origin_connection(connections, pin)
        direct_idea: str | None = None
        if ctx["entityType"] in LINEAGE_ENTITY_TYPES:
            direct_idea = await resolve_direct_idea_uuid(session, company, ctx["entityType"], ctx["entityUuid"])
        if trigger in RESIDUAL_CWD_UPGRADE_TRIGGERS and kind == "online_first":
            idea_target = await resolve_idea_session_origin_target(session, company, agent, direct_idea, connections)
            if idea_target:
                kind, origin = "directed", idea_target
        if kind == "online_first" and trigger in RESIDUAL_CWD_UPGRADE_TRIGGERS and ctx.get("projectUuid"):
            project_pin = await _project_owner_cwd_pin(session, company, agent, ctx["projectUuid"])
            if project_pin:
                pin = project_pin
                kind, origin = select_origin_connection(connections, project_pin)
        review_action = ctx["action"] in ("proposal_approved", "proposal_rejected")
        if review_action and kind == "online_first" and len(_online(connections)) >= 2:
            return suppressed
        if trigger in RESIDUAL_CWD_UPGRADE_TRIGGERS and kind == "online_first":
            kind = "directed"
        if kind == "offline_pin":
            return {**suppressed, "runtimeCwd": (pin or {}).get("runtimeCwd")}
        if kind == "none" or origin is None:
            return _empty()
        directed = kind == "directed"
        runtime_cwd = (pin or {}).get("runtimeCwd")
        session_id = await resolve_wake_session_anchor(session, ctx, direct_idea)
        anchor = parse_session_anchor(session_id, direct_idea)
        scoped = anchor["kind"] in ("task", "review")
        idea_session = None
        if scoped and not pin and direct_idea:
            idea_session = (
                await session.execute(
                    select(DaemonSession.originConnectionUuid, DaemonSession.runtimeCwd).where(
                        DaemonSession.companyUuid == company,
                        DaemonSession.agentUuid == agent,
                        DaemonSession.sessionId == direct_idea,
                    )
                )
            ).first()
        same_origin = idea_session is not None and idea_session.originConnectionUuid == origin["uuid"]
        inherited = idea_session.runtimeCwd if idea_session is not None and same_origin else None
        directed_cwd = inherited or ((runtime_cwd or origin["cwd"]) if directed else runtime_cwd)
        title: str | None = None
        if scoped:
            found = await _entity_title(session, company, anchor)
            if found:
                title = f"{'Task' if anchor['kind'] == 'task' else 'Review'}: {found}"[:200]
        if directed:
            existing = (
                await session.execute(
                    select(DaemonSession.uuid, DaemonSession.originConnectionUuid).where(
                        DaemonSession.companyUuid == company,
                        DaemonSession.agentUuid == agent,
                        DaemonSession.sessionId == session_id,
                    )
                )
            ).first()
            if existing is not None and existing.originConnectionUuid != origin["uuid"]:
                repoint: dict[str, Any] = {"originConnectionUuid": origin["uuid"], "updatedAt": utcnow_ms()}
                if directed_cwd:
                    repoint["runtimeCwd"] = directed_cwd
                await session.execute(
                    update(DaemonSession)
                    .where(DaemonSession.uuid == existing.uuid, DaemonSession.companyUuid == company)
                    .values(**repoint)
                )
                await session.commit()
        if not await can_receive():
            return suppressed
        ds = await daemon_turn_create.resolve_or_create_session(
            session,
            company=company,
            agent=agent,
            session_id=session_id,
            direct_idea_uuid=direct_idea,
            title=title,
            origin_connection_uuid=origin["uuid"],
            runtime_cwd=directed_cwd or None,
        )
        session_uuid, session_cwd = ds.uuid, ds.runtimeCwd
        effective_cwd = directed_cwd or session_cwd or None
        prompt = ctx.get("instructionText") if trigger == "human_instruction" else None
        turn = (
            await daemon_turn_create.find_reusable_pending_instruction_turn(session, session_uuid, prompt)
            if trigger == "human_instruction" and prompt
            else None
        )
        wake_context = ctx.get("wakeContext")
        if turn and wake_context:
            persisted = await daemon_turns._fresh_turn(session, turn["uuid"])
            wake_context = parse_wake_context(persisted.wakeContext if persisted else None)
        if not turn:
            turn = await daemon_turn_create.create_pending_turn(
                session,
                session_uuid=session_uuid,
                trigger=trigger,
                prompt_text=prompt,
                wake_context=wake_context,
                wake_target_connection_uuid=origin["uuid"] if pin else None,
                wake_runtime_cwd=directed_cwd if pin else None,
            )
        if directed:
            if not await can_receive():
                return suppressed
            daemon_turns.deliver_turn_ping(
                target_connection_uuid=origin["uuid"], turn_uuid=turn["uuid"], runtime_cwd=effective_cwd
            )
            return {
                "turn": turn,
                "sessionId": session_id,
                "wakeContext": wake_context,
                "targetConnectionUuid": origin["uuid"],
                "runtimeCwd": effective_cwd,
                "suppressWake": False,
            }
        return {
            "turn": turn,
            "sessionId": session_id,
            "wakeContext": wake_context,
            "targetConnectionUuid": None,
            "runtimeCwd": None,
            "suppressWake": False,
        }
    except Exception:
        await session.rollback()
        log.exception(
            "Failed to create DaemonSessionTurn for wake notification (notification was still created): %s/%s/%s",
            ctx["action"],
            ctx["entityType"],
            ctx["entityUuid"],
        )
        return _empty()
