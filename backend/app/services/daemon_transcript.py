"""Daemon transcript append + legacy idea-turn resolution. Port of appendTranscriptMessages, filterPersistableMessages,
trimSessionTranscript, resolveLegacyIdeaTurn (src/services/daemon-session.service.ts), parseSessionAnchor
(src/lib/session-anchor.ts) and parseWakeContext (src/services/daemon-wake-context.ts).
Callers: app/api/daemon.py (POST /daemon/transcript) and, next, the turn-advance service.
Tables: DaemonSession, DaemonSessionTurn (read), DaemonTranscriptMessage (read/insert/trim); emits
`transcript:{session}` with trigger `transcript_appended`.
"""

import re
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.event_bus import event_bus
from app.models.schema import DaemonSession, DaemonSessionTurn, DaemonTranscriptMessage
from app.services.daemon_sessions import CLI_SESSION_TRIGGER, message_view, non_operation_turn, turn_view
from app.services.daemon_turns import transcript_event_name

TRANSCRIPT_ROLES = ("user", "assistant")
MAX_TRANSCRIPT_MESSAGES_PER_SESSION = 200

_TASK = re.compile(r"^task:([^:\s]+)$")
_REVIEW = re.compile(r"^review:(task|proposal|idea):([^:\s]+)$")
_NOTIFICATION_STRINGS = (
    "uuid",
    "action",
    "entityType",
    "entityUuid",
    "projectUuid",
    "recipientUuid",
    "message",
    "entityTitle",
    "projectName",
    "actorType",
    "actorUuid",
    "actorName",
)
_NON_EMPTY = ("uuid", "action", "entityType", "entityUuid", "recipientUuid")


def parse_session_anchor(session_id: str, direct_idea_uuid: str | None = None) -> dict[str, str]:
    if m := _TASK.match(session_id):
        return {"kind": "task", "sessionId": session_id, "entityType": "task", "entityUuid": m.group(1)}
    if m := _REVIEW.match(session_id):
        return {"kind": "review", "sessionId": session_id, "entityType": m.group(1), "entityUuid": m.group(2)}
    return {"kind": "idea" if session_id == direct_idea_uuid else "adhoc", "sessionId": session_id}


def parse_wake_context(value: Any) -> dict[str, Any] | None:
    """The stored wake context when it matches the strict v1 schema, else None (legacy zod safeParse)."""
    if not isinstance(value, dict) or value.get("version") != 1:
        return None
    note_uuid, note = value.get("notificationUuid"), value.get("notification")
    if not isinstance(note_uuid, str) or not note_uuid or not isinstance(note, dict):
        return None
    for key in _NOTIFICATION_STRINGS:
        item = note.get(key)
        if not isinstance(item, str) or (key in _NON_EMPTY and not item):
            return None
    instruction = note.get("instructionText")
    if note.get("recipientType") != "agent" or not (instruction is None or isinstance(instruction, str)):
        return None
    return value if note_uuid == note["uuid"] else None


def _is_scoped(anchor: dict[str, str]) -> bool:
    return anchor["kind"] in ("task", "review")


async def resolve_legacy_idea_turn(
    session: AsyncSession,
    *,
    company: str,
    agent: str,
    session_id: str,
    connection_uuid: str | None = None,
    status: str | None = None,
    entity_type: str | None = None,
    entity_uuid: str | None = None,
) -> tuple[bool, str | None]:
    """Sessions anchored on an idea uuid may hold task/review-scoped child sessions. Returns (handled, turnUuid)."""
    ds = DaemonSession
    rows = (
        await session.execute(
            select(ds.uuid, ds.sessionId).where(
                ds.companyUuid == company, ds.agentUuid == agent, ds.directIdeaUuid == session_id
            )
        )
    ).all()
    scoped = [r for r in rows if _is_scoped(parse_session_anchor(r[1] or ""))]
    if not scoped:
        return False, None
    scoped_uuids = {r[0] for r in scoped}
    candidates = [r for r in rows if r[1] == session_id or r[0] in scoped_uuids]
    t = DaemonSessionTurn
    conds: list[Any] = [t.sessionUuid.in_([r[0] for r in candidates]), t.trigger != CLI_SESSION_TRIGGER]
    if status:
        conds += [non_operation_turn(), t.status == ("pending" if status == "running" else "running")]
        if connection_uuid is not None:
            conds.append(t.wakeTargetConnectionUuid.is_(None) | (t.wakeTargetConnectionUuid == connection_uuid))
    else:
        conds.append(t.status.in_(["running", "ended", "interrupted"]))
    turns = (
        await session.execute(select(t.uuid, t.sessionUuid, t.status, t.wakeContext).where(*conds).order_by(t.seq))
    ).all()
    by_session = {r[0]: r[1] for r in candidates}
    matching = list(turns)
    if status:
        if not entity_type or not entity_uuid:
            return True, None
        picked = []
        for turn in turns:
            anchor = parse_session_anchor(by_session[turn[1]] or "", session_id)
            note = (parse_wake_context(turn[3]) or {}).get("notification")
            entity_matches = (
                note is not None and note["entityType"] == entity_type and note["entityUuid"] == entity_uuid
            )
            if _is_scoped(anchor):
                ok = anchor["entityType"] == entity_type and anchor["entityUuid"] == entity_uuid
                if ok and (note is None or entity_matches):
                    picked.append(turn)
            elif entity_matches or (note is None and entity_type == "idea" and entity_uuid == session_id):
                picked.append(turn)
        scoped_matches = [x for x in picked if x[1] in scoped_uuids]
        if not scoped_matches:
            if picked or (entity_type == "idea" and entity_uuid == session_id):
                return False, None
            return True, None
        matching = scoped_matches
    else:
        running = [x for x in turns if x[2] == "running"]
        matching = running or list(turns)
    if len({x[1] for x in matching}) != 1:
        return True, None
    first, last = matching[0], matching[-1]
    return True, first[0] if status or first[2] == "running" else last[0]


def filter_persistable_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        m
        for m in messages
        if m.get("role") in TRANSCRIPT_ROLES and isinstance(m.get("text"), str) and m["text"].strip() != ""
    ]


async def trim_session_transcript(session: AsyncSession, session_uuid: str) -> None:
    m = DaemonTranscriptMessage
    mine = m.turnUuid.in_(select(DaemonSessionTurn.uuid).where(DaemonSessionTurn.sessionUuid == session_uuid))
    total = (await session.execute(select(func.count()).select_from(m).where(mine))).scalar_one()
    overflow = total - MAX_TRANSCRIPT_MESSAGES_PER_SESSION
    if overflow <= 0:
        return
    oldest = (await session.execute(select(m.uuid).where(mine).order_by(m.createdAt, m.id).limit(overflow))).scalars()
    uuids = list(oldest)
    if uuids:
        await session.execute(delete(m).where(m.uuid.in_(uuids)))


async def append_transcript_messages(
    session: AsyncSession,
    *,
    company: str,
    agent: str,
    turn_uuid: str | None,
    session_id: str | None,
    messages: list[dict[str, Any]],
) -> dict[str, Any]:
    """Append chat messages to a turn (or the session's running/latest daemon-owned turn). Non-disclosing 404."""
    if not turn_uuid and session_id:
        handled, resolved = await resolve_legacy_idea_turn(session, company=company, agent=agent, session_id=session_id)
        if handled:
            if not resolved:
                return {"ok": False, "reason": "not_found"}
            return await append_transcript_messages(
                session, company=company, agent=agent, turn_uuid=resolved, session_id=session_id, messages=messages
            )
    t, ds = DaemonSessionTurn, DaemonSession
    turn: Any = None
    if turn_uuid:
        owned = select(ds.uuid).where(ds.agentUuid == agent, ds.companyUuid == company)
        turn = (
            await session.execute(select(t.uuid, t.sessionUuid).where(t.uuid == turn_uuid, t.sessionUuid.in_(owned)))
        ).first()
    elif session_id:
        found = (
            await session.execute(
                select(ds.uuid).where(ds.agentUuid == agent, ds.companyUuid == company, ds.sessionId == session_id)
            )
        ).first()
        if found:
            base = [t.sessionUuid == found[0], t.trigger != CLI_SESSION_TRIGGER]
            turn = (
                await session.execute(
                    select(t.uuid, t.sessionUuid).where(*base, t.status == "running").order_by(t.seq).limit(1)
                )
            ).first() or (
                await session.execute(select(t.uuid, t.sessionUuid).where(*base).order_by(t.seq.desc()).limit(1))
            ).first()
    if turn is None:
        return {"ok": False, "reason": "not_found"}
    this_turn, session_uuid = turn[0], turn[1]
    persistable = filter_persistable_messages(messages)
    views: list[dict[str, Any]] = []
    if persistable:
        m = DaemonTranscriptMessage
        last = (await session.execute(select(func.max(m.seq)).where(m.turnUuid == this_turn))).scalar_one()
        rows = [
            DaemonTranscriptMessage(turnUuid=this_turn, role=x["role"], text_=x["text"], seq=(last or 0) + i + 1)
            for i, x in enumerate(persistable)
        ]
        session.add_all(rows)
        await session.flush()
        for row in rows:
            await session.refresh(row)  # server-default createdAt
        views = [message_view(r) for r in rows]
        await trim_session_transcript(session, session_uuid)
    await session.commit()
    stored = (
        await session.execute(
            select(func.count())
            .select_from(DaemonTranscriptMessage)
            .where(
                DaemonTranscriptMessage.turnUuid.in_(select(t.uuid).where(t.sessionUuid == session_uuid)),
            )
        )
    ).scalar_one()
    if views:
        turn_row = (
            await session.execute(select(t).where(t.uuid == this_turn).execution_options(populate_existing=True))
        ).scalar_one_or_none()
        if turn_row is not None:
            event_bus.emit(
                transcript_event_name(session_uuid),
                {
                    "companyUuid": company,
                    "sessionUuid": session_uuid,
                    "trigger": "transcript_appended",
                    "turn": turn_view(turn_row),
                    "messages": views,
                },
            )
    return {"ok": True, "appended": len(views), "stored": stored, "messages": views}
