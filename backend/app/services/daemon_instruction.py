"""Human instructions to daemon sessions. Port of validateInstructionText, sendInstruction,
createAdHocSessionWithInstruction and repointSessionOriginAndSend from src/services/daemon-instruction.service.ts.
Callers: app/api/daemon_sessions.py (POST /daemon-sessions/ad-hoc, /{uuid}/instruction, /{uuid}/repoint).
Tables: DaemonSession (read / repoint), Agent (ownership), Idea (project access), Notification + DaemonSessionTurn via
notification_create. The turn is always born through the notification chokepoint (`human_instruction` wake).

createConversationalIdeaSession (conversational ideas) lives at the bottom; its prompt text mirrors
cli/operation-prompts.mjs (`compose_conversational_idea_instruction`) and must be kept in step with it.
"""

import os
import uuid as uuid_lib
from datetime import datetime
from types import SimpleNamespace
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.event_bus import event_bus
from app.core.request import js_trim
from app.models.hooks import utcnow_ms
from app.models.schema import Agent, DaemonConnection, DaemonSession, DaemonSessionTurn, Idea, Project
from app.services import daemon_turn_create, daemon_turns
from app.services.daemon_executions import is_connection_live
from app.services.daemon_sessions import session_view, turn_view
from app.services.daemon_turn_create import SessionNotContinuableError, SessionUnboundError
from app.services.daemon_wake import connection_belongs_to_agent
from app.services.notification_create import NotificationParams, create_returning_turn
from app.services.project_access import can_actor_access_project, resolve_entity_project_uuid
from app.services.project_agent_cwd import resolve_project_agent_cwd_target

MAX_INSTRUCTION_CHARS = 4000
AD_HOC_ENTITY_TYPE = "daemon_session"


class SessionNotVisibleError(Exception):
    message = "Daemon session not found"


class ConnectionNotVisibleError(Exception):
    message = "Connection not found"


class ConnectionOfflineError(Exception):
    message = (
        "The chosen connection is offline. An instruction can only run on an online "
        "daemon connection (claude --resume is cwd/machine-bound)."
    )


class RepointOriginLiveError(Exception):
    message = (
        "This conversation's origin is still online, so it cannot be re-pointed. "
        "Re-pointing only rescues a read-only conversation whose origin went offline; "
        "send to the live origin instead."
    )


class InstructionTextError(Exception):
    def __init__(self, reason: str, max_chars: int = MAX_INSTRUCTION_CHARS) -> None:
        super().__init__(reason)
        self.reason = reason
        self.message = (
            "Instruction text must not be empty."
            if reason == "empty"
            else f"Instruction text exceeds the maximum of {max_chars} characters."
        )


class Caller:
    """The authenticated user or agent sending an instruction."""

    def __init__(self, auth_type: str, company: str, actor: str) -> None:
        self.type, self.company, self.actor = auth_type, company, actor


def validate_instruction_text(text: str, max_chars: int = MAX_INSTRUCTION_CHARS) -> str:
    trimmed = js_trim(text or "")
    if len(trimmed.encode("utf-16-le")) // 2 == 0:
        raise InstructionTextError("empty")
    if len(trimmed.encode("utf-16-le")) // 2 > max_chars:
        raise InstructionTextError("too_long", max_chars)
    return trimmed


async def _find_visible_session(session: AsyncSession, caller: Caller, session_uuid: str) -> DaemonSession | None:
    ds = DaemonSession
    stmt = select(ds).where(ds.uuid == session_uuid, ds.companyUuid == caller.company)
    if caller.type == "agent":
        stmt = stmt.where(ds.agentUuid == caller.actor)
    else:
        stmt = stmt.where(ds.agentUuid.in_(select(Agent.uuid).where(Agent.ownerUuid == caller.actor)))
    return (await session.execute(stmt.execution_options(populate_existing=True))).scalar_one_or_none()


def _keys_on_own_session_id(row: Any) -> bool:
    return row.cliHost is not None and row.directIdeaUuid is not None and row.sessionId != row.directIdeaUuid


def _leased(holder: str | None, expires: datetime | None, now: datetime) -> bool:
    return holder is not None and expires is not None and expires > now


async def _is_session_cli_leased(session: AsyncSession, company: str, session_uuid: str) -> bool:
    ds = DaemonSession
    row = (
        await session.execute(
            select(ds.cliLeaseHolder, ds.cliLeaseExpiresAt)
            .where(ds.uuid == session_uuid, ds.companyUuid == company)
            .execution_options(populate_existing=True)
        )
    ).first()
    return row is not None and _leased(row.cliLeaseHolder, row.cliLeaseExpiresAt, utcnow_ms())


async def _create_instruction_turn(
    session: AsyncSession,
    caller: Caller,
    *,
    agent_uuid: str,
    session_uuid: str,
    session_id: str,
    direct_idea_uuid: str | None,
    instruction_text: str,
    project_uuid: str = "",
    key_on_session_id: bool = False,
    queue_directly: bool = False,
) -> dict[str, Any]:
    lineage = direct_idea_uuid is not None and not key_on_session_id
    entity_type = "idea" if lineage else AD_HOC_ENTITY_TYPE
    entity_uuid = direct_idea_uuid if lineage and direct_idea_uuid else session_id
    result = await create_returning_turn(
        session,
        NotificationParams(
            companyUuid=caller.company,
            projectUuid=project_uuid if lineage else "",
            projectName="",
            recipientType="agent",
            recipientUuid=agent_uuid,
            entityType=entity_type,
            entityUuid=entity_uuid,
            entityTitle="",
            action="human_instruction",
            message="Human instruction",
            actorType="agent" if caller.type == "agent" else "user",
            actorUuid=caller.actor,
            actorName="",
            instructionText=instruction_text,
        ),
    )
    turn: dict[str, Any] | None = result["turn"]
    if turn is None and queue_directly:
        reusable = await daemon_turn_create.find_reusable_pending_instruction_turn(
            session, session_uuid, instruction_text
        )
        return reusable or await daemon_turn_create.create_pending_turn(
            session, session_uuid=session_uuid, trigger="human_instruction", prompt_text=instruction_text
        )
    if turn is None:
        raise ValueError(
            f"Instruction turn was not created on session {session_uuid} (no online origin at chokepoint)."
        )
    return turn


async def _assert_idea_session_project_access(session: AsyncSession, caller: Caller, row: Any) -> str:
    if not row.directIdeaUuid:
        return ""
    project = await resolve_entity_project_uuid(session, caller.company, "idea", row.directIdeaUuid)
    if not project:
        raise SessionNotVisibleError
    caller_ok = await can_actor_access_project(session, caller.company, caller.type, caller.actor, project, "editor")
    agent_ok = await can_actor_access_project(session, caller.company, "agent", row.agentUuid, project, "editor")
    if not caller_ok or not agent_ok:
        raise SessionNotVisibleError
    return project


def _snapshot(row: DaemonSession) -> Any:
    """Detach the fields we need before later commits expire the ORM row."""
    names = ("uuid", "agentUuid", "sessionId", "directIdeaUuid", "originConnectionUuid", "runtimeCwd")
    extra = ("cliLeaseHolder", "cliLeaseExpiresAt", "cliHost", "continuable")
    return SimpleNamespace(**{n: getattr(row, n) for n in (*names, *extra)})


async def send_instruction(
    session: AsyncSession, caller: Caller, session_uuid: str, instruction_text: str
) -> dict[str, Any]:
    text = validate_instruction_text(instruction_text)
    found = await _find_visible_session(session, caller, session_uuid)
    if found is None:
        raise SessionNotVisibleError
    row = _snapshot(found)
    project = await _assert_idea_session_project_access(session, caller, row)
    now = utcnow_ms()
    await daemon_turns.drain_expired_cli_leases(session, caller.company, [found], now)
    leased_at_send = _leased(row.cliLeaseHolder, row.cliLeaseExpiresAt, now)
    if leased_at_send:
        if row.continuable is False:
            raise SessionNotContinuableError
        if row.originConnectionUuid is None:
            raise SessionUnboundError
    else:
        await daemon_turn_create.assert_continuable(session, caller.company, session_uuid)
    turn = await _create_instruction_turn(
        session,
        caller,
        agent_uuid=row.agentUuid,
        session_uuid=session_uuid,
        session_id=row.sessionId,
        direct_idea_uuid=row.directIdeaUuid,
        project_uuid=project,
        instruction_text=text,
        key_on_session_id=_keys_on_own_session_id(row),
        queue_directly=leased_at_send,
    )
    if await _is_session_cli_leased(session, caller.company, session_uuid):
        return {"turn": turn, "queued": True}
    daemon_turns.deliver_turn_ping(
        target_connection_uuid=row.originConnectionUuid,
        turn_uuid=turn["uuid"],
        runtime_cwd=row.runtimeCwd if row.cliHost is not None and row.runtimeCwd else None,
    )
    return {"turn": turn, "queued": False}


async def _caller_owns_agent(session: AsyncSession, caller: Caller, agent_uuid: str) -> bool:
    if caller.type == "agent":
        return agent_uuid == caller.actor
    found = await session.execute(
        select(Agent.uuid).where(
            Agent.uuid == agent_uuid, Agent.companyUuid == caller.company, Agent.ownerUuid == caller.actor
        )
    )
    return found.first() is not None


async def _fresh_session(session: AsyncSession, session_uuid: str) -> DaemonSession:
    stmt = select(DaemonSession).where(DaemonSession.uuid == session_uuid).execution_options(populate_existing=True)
    return (await session.execute(stmt)).scalar_one()


async def create_ad_hoc_session_with_instruction(
    session: AsyncSession, caller: Caller, agent_uuid: str, connection_uuid: str, instruction_text: str
) -> dict[str, Any]:
    text = validate_instruction_text(instruction_text)
    owns = await _caller_owns_agent(session, caller, agent_uuid)
    belongs = await connection_belongs_to_agent(session, caller.company, agent_uuid, connection_uuid)
    if not owns or not belongs:
        raise ConnectionNotVisibleError
    if not await is_connection_live(session, caller.company, connection_uuid):
        raise ConnectionOfflineError
    session_id = str(uuid_lib.uuid4())
    created = await daemon_turn_create.resolve_or_create_session(
        session,
        company=caller.company,
        agent=agent_uuid,
        session_id=session_id,
        direct_idea_uuid=None,
        origin_connection_uuid=connection_uuid,
    )
    session_uuid = created.uuid
    turn = await _create_instruction_turn(
        session,
        caller,
        agent_uuid=agent_uuid,
        session_uuid=session_uuid,
        session_id=session_id,
        direct_idea_uuid=None,
        instruction_text=text,
    )
    daemon_turns.deliver_turn_ping(target_connection_uuid=connection_uuid, turn_uuid=turn["uuid"])
    fresh = await _fresh_session(session, session_uuid)
    return {"session": session_view(fresh, None), "turn": turn}


async def repoint_session_origin_and_send(
    session: AsyncSession, caller: Caller, session_uuid: str, connection_uuid: str, instruction_text: str
) -> dict[str, Any]:
    text = validate_instruction_text(instruction_text)
    found = await _find_visible_session(session, caller, session_uuid)
    if found is None:
        raise SessionNotVisibleError
    row = _snapshot(found)
    project = await _assert_idea_session_project_access(session, caller, row)
    if row.continuable is False:
        raise SessionNotContinuableError
    if row.originConnectionUuid is None:
        raise SessionUnboundError
    if await is_connection_live(session, caller.company, row.originConnectionUuid):
        raise RepointOriginLiveError
    if not await connection_belongs_to_agent(session, caller.company, row.agentUuid, connection_uuid):
        raise ConnectionNotVisibleError
    if not await is_connection_live(session, caller.company, connection_uuid):
        raise ConnectionOfflineError
    await session.execute(
        update(DaemonSession)
        .where(DaemonSession.uuid == session_uuid, DaemonSession.companyUuid == caller.company)
        .values(originConnectionUuid=connection_uuid, updatedAt=utcnow_ms())
    )
    await session.commit()
    turn = await _create_instruction_turn(
        session,
        caller,
        agent_uuid=row.agentUuid,
        session_uuid=session_uuid,
        session_id=row.sessionId,
        direct_idea_uuid=row.directIdeaUuid,
        project_uuid=project,
        instruction_text=text,
        key_on_session_id=_keys_on_own_session_id(row),
    )
    if not await _is_session_cli_leased(session, caller.company, session_uuid):
        daemon_turns.deliver_turn_ping(target_connection_uuid=connection_uuid, turn_uuid=turn["uuid"])
    return {"session": session_view(await _fresh_session(session, session_uuid), None), "turn": turn}


class ProjectNotVisibleError(Exception):
    message = "Project not found"


class ConnectionInstanceMissingError(Exception):
    message = (
        "The chosen connection has no registered agent instance yet. "
        "Wait for the daemon to finish its handshake and retry."
    )


class ProjectCwdTargetUnavailableError(Exception):
    def __init__(self, availability: str) -> None:
        super().__init__(availability)
        self.message = f"Project fixed working directory is {availability}"


INSTRUCTION_ERRORS = (
    SessionNotVisibleError,
    ConnectionNotVisibleError,
    ConnectionOfflineError,
    RepointOriginLiveError,
    InstructionTextError,
    SessionUnboundError,
    SessionNotContinuableError,
    daemon_turn_create.SessionReadOnlyError,
    ProjectNotVisibleError,
    ConnectionInstanceMissingError,
    ProjectCwdTargetUnavailableError,
)


CONVERSATIONAL_IDEA_DESCRIPTION_MAX_CHARS = 3000
PLACEHOLDER_TITLE_MAX = 60
PROJECT_INSTRUCTION_LABEL_MAX_CHARS = 200


def derive_placeholder_title(description: str) -> str:
    first = next((ln.strip() for ln in (description or "").split("\n") if ln.strip()), "")
    if not first:
        return "-"
    if len(first) <= PLACEHOLDER_TITLE_MAX:
        return first
    return f"{first[: PLACEHOLDER_TITLE_MAX - 1]}\u2026"


def compose_conversational_idea_instruction(
    *,
    idea_uuid: str,
    project_uuid: str,
    project_name: str | None,
    description_text: str,
    mode: str,
    research_first: bool,
) -> str:
    name = js_trim(project_name or "")
    if name and len(name) > PROJECT_INSTRUCTION_LABEL_MAX_CHARS:
        name = f"{name[: PROJECT_INSTRUCTION_LABEL_MAX_CHARS - 1]}\u2026"
    label = f'"{name}" (projectUuid: {project_uuid})' if name else f"projectUuid: {project_uuid}"
    research = " ".join(
        [
            "The user explicitly requested lightweight research before clarification."
            if research_first
            else "Research is optional: use automatic judgment for a concrete, externally verifiable factual gap.",
            "An explicit request to skip research in the user's instructions takes precedence.",
            "Follow the shared research skill before the first formal elaboration: one bounded pass, approximately "
            "2\u20135 minutes, at most 5 deeply read relevant sources; reuse existing evidence.",
            "Save useful findings in the existing Idea content, preserving the user's meaning, and attach evidence "
            "with real ref:UUID citations. Do not create or claim this already-created Idea.",
            "If tools are unavailable, results are empty, or the budget is exhausted, record the limitation and "
            "continue the normal steps in this turn. Do not research user preferences; ask through the elaboration "
            "panel when needed.",
            "This initialization request applies once, not on every later wake or stage re-entry.",
        ]
    )
    reflex = (
        "Reference reflex: whenever an external link is evidence for {what} (a precedent issue/PR, a reference "
        "implementation, official docs, a paper/blog), attach it via references \u2014 prefer the inline references[] "
        "param at creation time over a post-hoc foundry_add_reference."
    )
    if mode == "decompose":
        lines = [
            f"[Foundry container-decompose entry] A new CONTAINER idea has been PRE-CREATED for project {label} "
            "from the user's description below, and it is already assigned to you "
            "(status: elaborating, isContainer: true).",
            f"  ideaUuid: {idea_uuid}",
            "",
            "This conversation IS that container idea's root session. The user wants help DECOMPOSING it into child "
            "ideas. Do the following, in order:",
            "1. Edit the container via foundry_edit_idea: derive a concise title from the description and polish the "
            "content (keep the user's meaning). The current title is a placeholder.",
            "2. Ensure it stays a container: it was pre-created with isContainer=true \u2014 do NOT clear that flag (a "
            "container groups its child ideas and MUST NOT get a proposal of its own).",
            f"Before step 3: {research}",
            "3. Run ONE lightweight elaboration round (foundry_pm_start_elaboration) to clarify the decomposition "
            "scope/dimension \u2014 how to slice the work into children. Keep it short; you may self-answer in "
            "headless or ask the user, then continue.",
            "4. Propose the candidate child ideas AS A STRUCTURED ELABORATION ROUND (foundry_pm_start_elaboration) for "
            "the user to review/edit/confirm \u2014 use ONE elaboration question PER proposed child (the child's title "
            "as the question text, a short rationale as its description), single-select. Elaboration questions are "
            "single-select and a round is capped at 15 questions, so propose at most 15 candidates per round and "
            "NEVER a single multi-select question; if you need more children, propose them across additional rounds. "
            "Do NOT create any child ideas yet \u2014 this round is the preview the user accepts/edits/declines "
            "per child.",
            "5. End the turn. The user's answers in the idea's elaboration panel will wake this same conversation "
            "(the existing elaboration-answered wake).",
            f"6. On that re-wake, create each ACCEPTED child via foundry_pm_create_idea with parentUuid={idea_uuid}. "
            'Each child starts in the "open" state \u2014 do NOT auto-elaborate them. '
            "The container's OWN status stays "
            '"elaborated"; creating children does not advance or alter it.',
            "",
            reflex.format(what="this work"),
            "",
            "--- User's idea description ---",
            description_text,
        ]
        return "\n".join(lines)
    return "\n".join(
        [
            f"[Foundry conversational idea entry] A new idea has been PRE-CREATED for project {label} from the user's "
            "description below, and it is already assigned to you (status: elaborating).",
            f"  ideaUuid: {idea_uuid}",
            "",
            "This conversation IS that idea's root session \u2014 its elaboration and lifecycle wakes will continue "
            "here. Do the following, in order:",
            "1. Edit the idea via foundry_edit_idea: derive a concise title from the description and polish the "
            "content (keep the user's meaning; you may restructure). The current title is a placeholder.",
            f"2. {research}",
            "3. After that optional step, start elaboration on the idea (foundry_pm_start_elaboration), following the "
            "idea skill \u2014 do NOT wait for another wake. Post a short summary of your questions in this "
            "conversation and direct the user to answer in the idea's elaboration panel.",
            "4. End the turn. The user's panel answers will wake this same conversation.",
            "",
            reflex.format(what="this idea"),
            "",
            "--- User's idea description ---",
            description_text,
        ]
    )


async def create_conversational_idea_session(
    session: AsyncSession,
    caller: Caller,
    *,
    project_uuid: str,
    agent_uuid: str,
    connection_uuid: str,
    description_text: str,
    mode: str = "elaborate",
    research_first: bool | None = None,
) -> dict[str, Any]:
    company = caller.company
    if not await _caller_owns_agent(session, caller, agent_uuid):
        raise ConnectionNotVisibleError
    project = (
        await session.execute(
            select(Project.uuid, Project.name).where(Project.uuid == project_uuid, Project.companyUuid == company)
        )
    ).first()
    if project is None:
        raise ProjectNotVisibleError
    if not await can_actor_access_project(session, company, caller.type, caller.actor, project.uuid, "editor"):
        raise ProjectNotVisibleError
    actor_user: str | None = caller.actor
    if caller.type != "user":
        actor_user = (
            await session.execute(
                select(Agent.ownerUuid).where(Agent.uuid == caller.actor, Agent.companyUuid == company)
            )
        ).scalar_one_or_none()
    if not actor_user:
        raise ConnectionNotVisibleError
    target = await resolve_project_agent_cwd_target(session, company, actor_user, project.uuid, agent_uuid)
    origin_connection = connection_uuid
    cwd_source = cwd_host = runtime_cwd = None
    if target["source"] == "project_fixed":
        if target["availability"] != "ready" or not target["connectionUuid"] or not target["agentInstanceUuid"]:
            raise ProjectCwdTargetUnavailableError("offline" if target["availability"] == "offline" else "invalid")
        origin_connection, instance_uuid = target["connectionUuid"], target["agentInstanceUuid"]
        cwd_source, cwd_host, runtime_cwd = "project_fixed", target["host"], target["cwd"]
    else:
        if not await connection_belongs_to_agent(session, company, agent_uuid, connection_uuid):
            raise ConnectionNotVisibleError
        if not await is_connection_live(session, company, connection_uuid):
            raise ConnectionOfflineError
        instance_uuid = (
            await session.execute(
                select(DaemonConnection.agentInstanceUuid).where(
                    DaemonConnection.uuid == connection_uuid, DaemonConnection.companyUuid == company
                )
            )
        ).scalar_one_or_none()
        if not instance_uuid:
            raise ConnectionInstanceMissingError
    text = validate_instruction_text(description_text, CONVERSATIONAL_IDEA_DESCRIPTION_MAX_CHARS)
    idea_uuid = str(uuid_lib.uuid4())
    prompt = compose_conversational_idea_instruction(
        idea_uuid=idea_uuid,
        project_uuid=project.uuid,
        project_name=project.name,
        description_text=text,
        mode=mode,
        research_first=bool(research_first),
    )
    dedicated = os.environ.get("FOUNDRY_DEDICATED_OPERATION_WRITES") != "false"
    payload = {
        "version": 1, "kind": "idea_creation", "ideaUuid": idea_uuid, "projectUuid": project.uuid, "mode": mode,
        "researchFirst": bool(research_first), "descriptionText": text,
    }  # fmt: skip
    now = utcnow_ms()
    actor_type = "agent" if caller.type == "agent" else "user"
    idea = Idea(
        uuid=idea_uuid,
        companyUuid=company,
        projectUuid=project.uuid,
        title=derive_placeholder_title(text),
        content=text,
        isContainer=mode == "decompose",
        status="elaborating",
        assigneeType="agent_instance",
        assigneeUuid=instance_uuid,
        cwdSource=cwd_source,
        cwdHost=cwd_host,
        runtimeCwd=runtime_cwd,
        assignedAt=now,
        assignedByType=actor_type,
        assignedByUuid=caller.actor,
        createdByUuid=caller.actor,
    )
    ds = DaemonSession(
        uuid=str(uuid_lib.uuid4()), companyUuid=company, agentUuid=agent_uuid, sessionId=idea_uuid,
        directIdeaUuid=idea_uuid, originConnectionUuid=origin_connection, runtimeCwd=runtime_cwd, status="active",
    )  # fmt: skip
    turn = DaemonSessionTurn(
        uuid=str(uuid_lib.uuid4()), sessionUuid=ds.uuid, seq=1,
        trigger="idea_creation_requested" if dedicated else "human_instruction",
        operationPayload=payload if dedicated else None, promptText=prompt, status="pending",
    )  # fmt: skip
    session.add_all([idea, ds])
    await session.flush()
    session.add(turn)
    await session.commit()
    await session.refresh(idea)
    await session.refresh(ds)
    await session.refresh(turn)
    session_json = session_view(ds, None)
    turn_json = turn_view(turn)
    daemon_turns.publish_transcript_event(company, ds.uuid, turn_json, trigger="turn_created")
    event_bus.emit_change(
        {"companyUuid": company, "projectUuid": project.uuid, "entityType": "idea", "entityUuid": idea_uuid}
        | {"action": "created"}
    )
    daemon_turns.deliver_turn_ping(target_connection_uuid=origin_connection, turn_uuid=turn.uuid)
    from app.core.response import to_iso

    return {
        "idea": {
            "uuid": idea.uuid,
            "title": idea.title,
            "content": idea.content,
            "status": idea.status,
            "projectUuid": idea.projectUuid,
            "createdAt": to_iso(idea.createdAt),
        },
        "session": session_json,
        "turn": turn_json,
    }
