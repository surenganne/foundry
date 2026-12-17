"""Turn creation. Port of createPendingTurn + createResumeTurn from src/services/daemon-session.service.ts.
plus resolveOrCreateSession, findReusablePendingInstructionTurn and assertContinuable.
Callers: app/api/daemon.py (POST /daemon/resume), app/services/notification_turn.py, app/services/daemon_instruction.py.
Tables: DaemonSession (read, upsert, lastTurnAt write), DaemonConnection, Idea (read), DaemonSessionTurn (write).
Emits `turn_created` / `turn_status_changed` transcript events. A turn with a wake context is inserted idempotently on
its notification uuid (a duplicate wake returns the existing turn).
"""

import uuid as uuid_lib
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.hooks import utcnow_ms
from app.models.schema import DaemonConnection, DaemonSession, DaemonSessionTurn, Idea
from app.services import daemon_turns
from app.services.daemon_connection import is_effectively_online
from app.services.daemon_pending import RESUME_TURN_PROMPT_TEXT
from app.services.daemon_sessions import is_operation_trigger, turn_view
from app.services.daemon_wake import MERGED_TURN_STATUS, validate_operation_payload

MAX_SEQ_ATTEMPTS = 5


async def create_pending_turn(
    session: AsyncSession,
    *,
    session_uuid: str,
    trigger: str,
    prompt_text: str | None = None,
    operation_payload: dict[str, Any] | None = None,
    execution_uuid: str | None = None,
    wake_context: dict[str, Any] | None = None,
    wake_target_connection_uuid: str | None = None,
    wake_runtime_cwd: str | None = None,
) -> dict[str, Any]:
    """Append the next pending turn (seq = last + 1, retried on a seq race) and publish `turn_created`."""
    ds = (
        await session.execute(
            select(DaemonSession.uuid, DaemonSession.companyUuid, DaemonSession.directIdeaUuid).where(
                DaemonSession.uuid == session_uuid
            )
        )
    ).first()
    if ds is None:
        raise ValueError(f"DaemonSession {session_uuid} not found")
    company, direct_idea = ds.companyUuid, ds.directIdeaUuid
    if is_operation_trigger(trigger):
        project = None
        if direct_idea:
            project = (
                await session.execute(
                    select(Idea.projectUuid).where(Idea.uuid == direct_idea, Idea.companyUuid == company)
                )
            ).scalar_one_or_none()
        if not validate_operation_payload(trigger, operation_payload, direct_idea, project):
            raise ValueError("Invalid operation payload")
    elif operation_payload is not None:
        raise ValueError("Only dedicated turns may carry an operation payload")

    t = DaemonSessionTurn
    row: DaemonSessionTurn | None = None
    for attempt in range(MAX_SEQ_ATTEMPTS):
        last = (
            await session.execute(select(t.seq).where(t.sessionUuid == session_uuid).order_by(t.seq.desc()).limit(1))
        ).scalar_one_or_none()
        values: dict[str, Any] = {
            "sessionUuid": session_uuid,
            "seq": (last or 0) + 1,
            "trigger": trigger,
            "promptText": prompt_text,
            "status": "pending",
            "executionUuid": execution_uuid,
        }
        if operation_payload is not None:
            values["operationPayload"] = operation_payload
        if wake_context is not None:
            values.update(wakeContext=wake_context, wakeNotificationUuid=wake_context["notificationUuid"])
        if wake_target_connection_uuid:
            values.update(wakeTargetConnectionUuid=wake_target_connection_uuid, wakeRuntimeCwd=wake_runtime_cwd)
        if wake_context is not None:
            inserted = await session.execute(
                pg_insert(t).values(uuid=str(uuid_lib.uuid4()), **values).on_conflict_do_nothing().returning(t.uuid)
            )
            new_uuid = inserted.scalar_one_or_none()
            if new_uuid is None:
                await session.rollback()
                existing = (
                    await session.execute(
                        select(t.uuid).where(t.wakeNotificationUuid == wake_context["notificationUuid"])
                    )
                ).scalar_one_or_none()
                if existing is not None:
                    dup = await daemon_turns._fresh_turn(session, existing)
                    if dup is not None:
                        return turn_view(dup)
                continue
            row = await daemon_turns._fresh_turn(session, new_uuid)
            break
        candidate = DaemonSessionTurn(**values)
        session.add(candidate)
        try:
            await session.flush()
        except IntegrityError:
            await session.rollback()
            if attempt == MAX_SEQ_ATTEMPTS - 1:
                raise
            continue
        row = candidate
        break
    if row is None:
        raise ValueError(f"could not allocate a unique seq for session {session_uuid}")
    await session.execute(
        update(DaemonSession).where(DaemonSession.uuid == session_uuid).values(lastTurnAt=utcnow_ms())
    )
    await session.commit()
    fresh = await daemon_turns._fresh_turn(session, row.uuid)
    if fresh is None:
        raise ValueError("created turn vanished")
    view = turn_view(fresh)
    daemon_turns.publish_transcript_event(company, session_uuid, view, trigger="turn_created")
    return view


async def create_resume_turn(
    session: AsyncSession, *, session_uuid: str, execution_uuid: str, resumed_from: str
) -> dict[str, Any]:
    """The `resume` continuation turn; older pending resume turns of the session are settled as `merged`."""
    t = DaemonSessionTurn
    superseded = list(
        (
            await session.execute(
                select(t.uuid).where(t.sessionUuid == session_uuid, t.trigger == "resume", t.status == "pending")
            )
        )
        .scalars()
        .all()
    )
    company = (
        await session.execute(select(DaemonSession.companyUuid).where(DaemonSession.uuid == session_uuid))
    ).scalar_one_or_none()
    if superseded:
        await session.execute(
            update(t).where(t.uuid.in_(superseded), t.status == "pending").values(status=MERGED_TURN_STATUS)
        )
        await session.commit()
        if company:
            for uuid_ in superseded:
                merged = await daemon_turns._fresh_turn(session, uuid_)
                if merged is not None:
                    daemon_turns.publish_transcript_event(company, session_uuid, turn_view(merged))
    return await create_pending_turn(
        session_uuid=session_uuid,
        session=session,
        trigger="resume",
        execution_uuid=execution_uuid,
        prompt_text=RESUME_TURN_PROMPT_TEXT[resumed_from],
    )


class SessionUnboundError(Exception):
    code = "session_unbound"
    message = (
        "This conversation is not yet bound to a daemon: no Foundry daemon is running for this "
        "agent on its origin machine and directory. Start a daemon there to continue it."
    )


class SessionNotContinuableError(Exception):
    code = "session_not_continuable"
    message = (
        "This conversation cannot be continued from Foundry: its agent backend session could "
        "not be identified when it was started from the terminal."
    )


class SessionReadOnlyError(Exception):
    """The session's origin connection is offline, so the conversation is read-only."""

    def __init__(self, origin_connection_uuid: str) -> None:
        super().__init__(origin_connection_uuid)
        self.origin_connection_uuid = origin_connection_uuid
        self.message = (
            "This conversation is read-only: its origin daemon connection is offline. "
            "Reconnect it (or re-point the conversation to an online connection) to continue."
        )


async def assert_continuable(session: AsyncSession, company: str, session_uuid: str) -> str:
    """The origin connection uuid when the session can take a new instruction; otherwise a typed error."""
    ds = DaemonSession
    row = (
        await session.execute(
            select(ds.originConnectionUuid, ds.continuable).where(ds.uuid == session_uuid, ds.companyUuid == company)
        )
    ).first()
    if row is None:
        raise ValueError(f"DaemonSession {session_uuid} not found")
    if row.continuable is False:
        raise SessionNotContinuableError
    if row.originConnectionUuid is None:
        raise SessionUnboundError
    conn = (
        await session.execute(
            select(DaemonConnection.status, DaemonConnection.lastSeenAt).where(
                DaemonConnection.uuid == row.originConnectionUuid, DaemonConnection.companyUuid == company
            )
        )
    ).first()
    if conn is None or not is_effectively_online(conn.status, conn.lastSeenAt):
        raise SessionReadOnlyError(row.originConnectionUuid)
    return str(row.originConnectionUuid)


async def find_reusable_pending_instruction_turn(
    session: AsyncSession, session_uuid: str, prompt_text: str
) -> dict[str, Any] | None:
    t = DaemonSessionTurn
    uuid_ = (
        await session.execute(
            select(t.uuid)
            .where(
                t.sessionUuid == session_uuid,
                t.status == "pending",
                t.trigger == "human_instruction",
                t.promptText == prompt_text,
            )
            .order_by(t.seq)
            .limit(1)
        )
    ).scalar_one_or_none()
    if uuid_ is None:
        return None
    row = await daemon_turns._fresh_turn(session, uuid_)
    return turn_view(row) if row is not None else None


async def resolve_or_create_session(
    session: AsyncSession,
    *,
    company: str,
    agent: str,
    session_id: str,
    origin_connection_uuid: str,
    direct_idea_uuid: str | None = None,
    runtime_cwd: Any = None,
    title: str | None = None,
) -> DaemonSession:
    """Upsert on (agentUuid, sessionId). On conflict only companyUuid (and, when given, runtimeCwd) is rewritten;
    the origin of an existing session is never changed here."""
    now = utcnow_ms()
    stmt = pg_insert(DaemonSession).values(
        uuid=str(uuid_lib.uuid4()),
        companyUuid=company,
        agentUuid=agent,
        sessionId=session_id,
        directIdeaUuid=direct_idea_uuid,
        originConnectionUuid=origin_connection_uuid,
        runtimeCwd=runtime_cwd,
        status="active",
        updatedAt=now,
        **({"title": title} if title else {}),
    )
    update_set: dict[str, Any] = {"companyUuid": company, "updatedAt": now}
    if runtime_cwd is not None:
        update_set["runtimeCwd"] = runtime_cwd
    stmt = stmt.on_conflict_do_update(
        index_elements=[DaemonSession.agentUuid, DaemonSession.sessionId], set_=update_set
    )
    await session.execute(stmt.returning(DaemonSession.uuid))
    await session.commit()
    row = (
        await session.execute(
            select(DaemonSession)
            .where(DaemonSession.agentUuid == agent, DaemonSession.sessionId == session_id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    return row
