"""Daemon conversation sessions: read side. Port of the read half of src/services/daemon-session.service.ts plus
`getVisibleSessions*WithOrigin` from daemon-instruction.service.ts and `getFirstInstructionBySessionUuid`.
Caller: app/api/daemon_sessions.py. Views: SessionView/TurnView/TranscriptMessageView (camelCase JSON as legacy).

Like legacy, list/page/detail reads first release lapsed CLI leases and settle orphaned running turns
(app/services/daemon_turns.py); the returned views come from the rows read before that convergence.
"""

import math
import os
import re
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

from sqlalchemy import and_, func, not_, or_, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.response import to_iso
from app.models.schema import (
    Agent,
    DaemonConnection,
    DaemonSession,
    DaemonSessionTurn,
    DaemonTranscriptMessage,
    Idea,
)
from app.services.daemon_connection import is_effectively_online

RESEARCH_INSTRUCTION_PREFIX = "[Foundry Tracker Research]"
OPERATION_TRIGGERS = ("idea_creation_requested", "research_requested")
CLI_SESSION_TRIGGER = "cli_session"
DEFAULT_SESSION_PAGE = 12
MAX_SESSION_PAGE = 100
DEFAULT_TRANSCRIPT_MESSAGE_PAGE = 20
WAKE_ERROR_KINDS = ("startup", "execution", "protocol")
WAKE_ERROR_SOURCES = ("claude", "codex", "trae", "pi", "kiro", "dsh", "openclaw", "hermes")
_WAKE_KEYS = {"kind", "source", "message", "details", "exitCode", "signal"}

_NUMBER = re.compile(r"^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$")


def js_number(raw: str | None) -> float | None:
    """`Number(raw)` for a query-string value, None when absent or NaN/Infinity."""
    if raw is None:
        return None
    text = raw.strip()
    if text == "":
        return 0.0
    if not _NUMBER.match(text):
        return None
    value = float(text)
    return value if math.isfinite(value) else None


def is_operation_trigger(trigger: str) -> bool:
    return trigger in OPERATION_TRIGGERS


def non_research_turn() -> Any:
    """SQL form of legacy NON_RESEARCH_TURN: not a research_requested turn and not a research-prefixed instruction."""
    t = DaemonSessionTurn
    research_text = and_(
        t.trigger == "human_instruction",
        t.promptText.is_not(None),
        t.promptText.startswith(RESEARCH_INSTRUCTION_PREFIX, autoescape=True),
    )
    return and_(t.trigger != "research_requested", not_(research_text))


def non_operation_turn() -> Any:
    """SQL form of legacy NON_OPERATION_TURN (not research, not an operation trigger)."""
    return and_(non_research_turn(), DaemonSessionTurn.trigger.not_in(OPERATION_TRIGGERS))


def sanitize_wake_error_text(text: str) -> str:
    cleaned = re.sub(r"\x1b\][^\x07]*(?:\x07|\x1b\\)", "", text)
    cleaned = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", cleaned)
    cleaned = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", cleaned)
    cleaned = re.sub(r"\bfnd_[A-Za-z0-9_-]+", "[redacted]", cleaned)
    cleaned = re.sub(r"\bBearer[ \t]+[A-Za-z0-9._~+/=-]+", "Bearer [redacted]", cleaned, flags=re.IGNORECASE)
    credential = os.environ.get("FOUNDRY_API_KEY")
    if credential:
        cleaned = cleaned.replace(credential, "[redacted]")
    return cleaned.strip()


def _int_or_none(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, bool):
        return False
    return isinstance(value, int) or (isinstance(value, float) and value.is_integer())


def normalize_wake_error(raw: Any) -> dict[str, Any] | None:
    """Strict re-validation of a stored wakeError JSON blob; anything malformed reads as null (legacy safeParse)."""
    if not isinstance(raw, dict) or set(raw) - _WAKE_KEYS:
        return None
    message, details, signal = raw.get("message"), raw.get("details"), raw.get("signal")
    ok = (
        raw.get("kind") in WAKE_ERROR_KINDS
        and raw.get("source") in WAKE_ERROR_SOURCES
        and isinstance(message, str)
        and len(message) <= 500
        and message.strip() != ""
        and (details is None or (isinstance(details, str) and len(details) <= 8000))
        and _int_or_none(raw.get("exitCode"))
        and (signal is None or (isinstance(signal, str) and len(signal) <= 50 and signal.strip() != ""))
    )
    if not ok:
        return None
    exit_code = raw.get("exitCode")
    return {
        "kind": raw["kind"],
        "source": raw["source"],
        "message": sanitize_wake_error_text(str(message))[:500] or "Agent wake failed",
        "details": (sanitize_wake_error_text(str(details))[:8000] or None) if details else None,
        "exitCode": None if exit_code is None else int(exit_code),
        "signal": (sanitize_wake_error_text(signal)[:50] or None) if signal else None,
    }


def _token_usage_view(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict) or not isinstance(raw.get("source"), str) or not raw["source"]:
        return None

    def num(value: Any) -> Any:
        return value if isinstance(value, int | float) and not isinstance(value, bool) else None

    model = raw.get("model")
    return {
        "inputTokens": num(raw.get("inputTokens")),
        "outputTokens": num(raw.get("outputTokens")),
        "cacheCreationTokens": num(raw.get("cacheCreationTokens")),
        "cacheReadTokens": num(raw.get("cacheReadTokens")),
        "model": model if isinstance(model, str) else None,
        "source": raw["source"],
    }


def _cli_view(row: DaemonSession, now: datetime) -> dict[str, Any] | None:
    if row.cliHost is None and row.cliCwd is None and row.cliLeaseHolder is None:
        return None
    leased = row.cliLeaseHolder is not None and row.cliLeaseExpiresAt is not None and row.cliLeaseExpiresAt > now
    return {"leased": leased, "host": row.cliHost, "cwd": row.cliCwd}


def session_view(row: DaemonSession, current_backend: str | None, now: datetime | None = None) -> dict[str, Any]:
    clock = now or datetime.now(UTC).replace(tzinfo=None)
    return {
        "uuid": row.uuid,
        "agentUuid": row.agentUuid,
        "sessionId": row.sessionId,
        "backendSessionId": current_backend if current_backend is not None else row.backendSessionId,
        "directIdeaUuid": row.directIdeaUuid,
        "originConnectionUuid": row.originConnectionUuid,
        "runtimeCwd": row.runtimeCwd,
        "cli": _cli_view(row, clock),
        "originBound": row.originConnectionUuid is not None,
        "continuable": row.continuable,
        "status": row.status,
        "title": row.title,
        "lastTurnAt": to_iso(row.lastTurnAt),
        "totalInputTokens": row.totalInputTokens,
        "totalOutputTokens": row.totalOutputTokens,
        "totalCacheReadTokens": row.totalCacheReadTokens,
        "totalCacheCreationTokens": row.totalCacheCreationTokens,
        "createdAt": to_iso(row.createdAt),
        "updatedAt": to_iso(row.updatedAt),
    }


def turn_view(row: DaemonSessionTurn) -> dict[str, Any]:
    return {
        "uuid": row.uuid,
        "sessionUuid": row.sessionUuid,
        "backendSessionId": row.backendSessionId,
        "seq": row.seq,
        "trigger": row.trigger,
        "promptText": row.promptText,
        "operationPayload": row.operationPayload,
        "status": row.status,
        "interruptedReason": row.interruptedReason,
        "relayError": row.relayError,
        "wakeError": normalize_wake_error(row.wakeError),
        "usage": _token_usage_view(row.usage),
        "executionUuid": row.executionUuid,
        "startedAt": to_iso(row.startedAt) if row.startedAt else None,
        "endedAt": to_iso(row.endedAt) if row.endedAt else None,
        "createdAt": to_iso(row.createdAt),
    }


def message_view(row: DaemonTranscriptMessage) -> dict[str, Any]:
    return {
        "uuid": row.uuid,
        "turnUuid": row.turnUuid,
        "role": row.role,
        "text": row.text_,
        "seq": row.seq,
        "createdAt": to_iso(row.createdAt),
    }


async def _converge(session: AsyncSession, company_uuid: str, rows: list[DaemonSession]) -> None:
    """Read-time side effects of legacy getVisibleSessions & co. Plain snapshots: the commits expire ORM rows."""
    from app.services import daemon_turns  # lazy: daemon_turns imports this module's view helpers

    snap = [
        SimpleNamespace(
            uuid=r.uuid,
            originConnectionUuid=r.originConnectionUuid,
            cliLeaseHolder=r.cliLeaseHolder,
            cliLeaseExpiresAt=r.cliLeaseExpiresAt,
        )
        for r in rows
    ]
    await daemon_turns.drain_expired_cli_leases(session, company_uuid, snap)
    await daemon_turns.reconcile_orphan_turns_for_sessions(session, company_uuid, snap)


def _owner_scope(auth_type: str, actor_uuid: str) -> Any:
    if auth_type == "agent":
        return DaemonSession.agentUuid == actor_uuid
    return DaemonSession.agentUuid.in_(select(Agent.uuid).where(Agent.ownerUuid == actor_uuid))


async def _current_backend_ids(session: AsyncSession, session_uuids: list[str]) -> dict[str, str]:
    """Latest non-operation turn's backendSessionId per session (legacy CURRENT_BACKEND_INCLUDE)."""
    if not session_uuids:
        return {}
    t = DaemonSessionTurn
    stmt = (
        select(t.sessionUuid, t.backendSessionId)
        .where(t.sessionUuid.in_(session_uuids), non_operation_turn(), t.backendSessionId.is_not(None))
        .distinct(t.sessionUuid)
        .order_by(t.sessionUuid, t.seq.desc())
    )
    return {u: b for u, b in (await session.execute(stmt)).all() if b is not None}


async def _views(session: AsyncSession, rows: list[DaemonSession]) -> list[dict[str, Any]]:
    backend = await _current_backend_ids(session, [r.uuid for r in rows])
    return [session_view(r, backend.get(r.uuid)) for r in rows]


async def get_visible_agent_index(session: AsyncSession, company_uuid: str, auth_type: str, actor: str) -> list[Any]:
    last = func.max(DaemonSession.lastTurnAt)
    stmt = (
        select(DaemonSession.agentUuid, func.count(), last)
        .where(DaemonSession.companyUuid == company_uuid, _owner_scope(auth_type, actor))
        .group_by(DaemonSession.agentUuid)
        .order_by(last.desc(), DaemonSession.agentUuid)
    )
    return [
        {"agentUuid": a, "lastTurnAt": to_iso(m), "sessionCount": c} for a, c, m in (await session.execute(stmt)).all()
    ]


async def first_instructions(session: AsyncSession, session_uuids: list[str]) -> dict[str, str]:
    if not session_uuids:
        return {}
    t = DaemonSessionTurn
    turns = (
        await session.execute(
            select(t.uuid, t.sessionUuid, t.promptText, t.trigger)
            .where(
                t.sessionUuid.in_(session_uuids),
                or_(
                    and_(t.trigger == "human_instruction", t.promptText.is_not(None)),
                    t.trigger == CLI_SESSION_TRIGGER,
                ),
            )
            .order_by(t.sessionUuid, t.seq)
        )
    ).all()
    cli_turns = [u for u, _s, _p, trig in turns if trig == CLI_SESSION_TRIGGER]
    first_user: dict[str, str] = {}
    if cli_turns:
        m = DaemonTranscriptMessage
        msgs = await session.execute(
            select(m.turnUuid, m.text_).where(m.turnUuid.in_(cli_turns), m.role == "user").order_by(m.turnUuid, m.seq)
        )
        for turn_uuid, body in msgs.all():
            first_user.setdefault(turn_uuid, body)
    found: dict[str, str] = {}
    for turn_uuid, sess, prompt, trig in turns:
        if sess in found:
            continue
        text: str | None = first_user.get(turn_uuid, "").strip() if trig == CLI_SESSION_TRIGGER else prompt
        if text:
            found[sess] = text
    return found


async def _enrich(session: AsyncSession, company_uuid: str, views: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not views:
        return []
    conn_uuids = {v["originConnectionUuid"] for v in views if v["originConnectionUuid"]}
    online: set[str] = set()
    if conn_uuids:
        conns = await session.execute(
            select(DaemonConnection.uuid, DaemonConnection.status, DaemonConnection.lastSeenAt).where(
                DaemonConnection.companyUuid == company_uuid, DaemonConnection.uuid.in_(conn_uuids)
            )
        )
        online = {u for u, st, seen in conns.all() if is_effectively_online(st, seen)}
    idea_uuids = {v["directIdeaUuid"] for v in views if v["directIdeaUuid"]}
    titles: dict[str, str] = {}
    if idea_uuids:
        rows = await session.execute(
            select(Idea.uuid, Idea.title).where(Idea.companyUuid == company_uuid, Idea.uuid.in_(idea_uuids))
        )
        titles = dict(rows.tuples().all())
    first = await first_instructions(session, [v["uuid"] for v in views])
    return [
        {
            **v,
            "originOnline": v["originConnectionUuid"] is not None and v["originConnectionUuid"] in online,
            "firstInstruction": first.get(v["uuid"]),
            "ideaTitle": titles.get(v["directIdeaUuid"]) if v["directIdeaUuid"] else None,
        }
        for v in views
    ]


async def get_visible_sessions_with_origin(
    session: AsyncSession, company_uuid: str, auth_type: str, actor: str
) -> list[dict[str, Any]]:
    stmt = (
        select(DaemonSession)
        .where(DaemonSession.companyUuid == company_uuid, _owner_scope(auth_type, actor))
        .order_by(DaemonSession.lastTurnAt.desc(), DaemonSession.uuid.desc())
    )
    rows = list((await session.execute(stmt)).scalars().all())
    views = await _views(session, rows)
    await _converge(session, company_uuid, rows)
    return await _enrich(session, company_uuid, views)


def _clamp_page_limit(limit: float | None) -> int:
    if limit is None:
        return DEFAULT_SESSION_PAGE
    return min(MAX_SESSION_PAGE, max(1, math.floor(limit)))


async def _caller_owns_agent(session: AsyncSession, company_uuid: str, auth_type: str, actor: str, agent: str) -> bool:
    if auth_type == "agent":
        return agent == actor
    found = await session.execute(
        select(Agent.uuid).where(Agent.uuid == agent, Agent.companyUuid == company_uuid, Agent.ownerUuid == actor)
    )
    return found.first() is not None


async def get_visible_sessions_page_with_origin(
    session: AsyncSession,
    company_uuid: str,
    auth_type: str,
    actor: str,
    agent_uuid: str,
    limit: float | None,
    before: str | None,
) -> dict[str, Any]:
    empty: dict[str, Any] = {"sessions": [], "nextCursor": None, "hasMore": False}
    if not await _caller_owns_agent(session, company_uuid, auth_type, actor, agent_uuid):
        return empty
    size = _clamp_page_limit(limit)
    ds = DaemonSession
    cond = [ds.companyUuid == company_uuid, _owner_scope(auth_type, actor), ds.agentUuid == agent_uuid]
    if before:
        cursor = (await session.execute(select(ds.lastTurnAt, ds.uuid).where(*cond, ds.uuid == before))).first()
        if cursor is None:  # Prisma returns an empty page for a cursor outside the filtered set
            return empty
        cond.append(tuple_(ds.lastTurnAt, ds.uuid) < tuple_(cursor[0], cursor[1]))
    stmt = select(ds).where(*cond).order_by(ds.lastTurnAt.desc(), ds.uuid.desc()).limit(size + 1)
    rows = list((await session.execute(stmt)).scalars().all())
    has_more = len(rows) > size
    page = rows[:size] if has_more else rows
    views = await _views(session, page)
    await _converge(session, company_uuid, page)
    sessions = await _enrich(session, company_uuid, views)
    return {"sessions": sessions, "nextCursor": page[-1].uuid if has_more else None, "hasMore": has_more}


async def get_session_detail(
    session: AsyncSession,
    company_uuid: str,
    auth_type: str,
    actor: str,
    session_uuid: str,
    limit: float | None = None,
    before_turn_seq: float | None = None,
    before_msg_seq: float | None = None,
) -> dict[str, Any] | None:
    row = (
        await session.execute(
            select(DaemonSession).where(
                DaemonSession.uuid == session_uuid,
                DaemonSession.companyUuid == company_uuid,
                _owner_scope(auth_type, actor),
            )
        )
    ).scalar_one_or_none()
    if row is None:
        return None
    backend = await _current_backend_ids(session, [row.uuid])
    head = session_view(row, backend.get(row.uuid))
    await _converge(session, company_uuid, [row])
    size = min(max(1, math.floor(DEFAULT_TRANSCRIPT_MESSAGE_PAGE if limit is None else limit)), 200)
    t = DaemonSessionTurn
    turn_stmt = select(t).where(t.sessionUuid == session_uuid)
    if before_turn_seq is not None:
        turn_stmt = turn_stmt.where(t.seq <= before_turn_seq)
    turns = list((await session.execute(turn_stmt.order_by(t.seq.desc()).limit(size + 2))).scalars().all())
    by_turn: dict[str, list[dict[str, Any]]] = {}
    if turns:
        m = DaemonTranscriptMessage
        msgs = await session.execute(
            select(m).where(m.turnUuid.in_([x.uuid for x in turns])).order_by(m.turnUuid, m.seq)
        )
        for msg in msgs.scalars().all():
            by_turn.setdefault(msg.turnUuid, []).append(message_view(msg))
    stream: list[tuple[int, int, dict[str, Any] | None]] = []
    for turn in turns:
        for real in reversed(by_turn.get(turn.uuid, [])):
            stream.append((turn.seq, real["seq"], real))
        prompt = turn.promptText
        has_prompt = not is_operation_trigger(turn.trigger) and isinstance(prompt, str) and len(prompt) > 0
        synthetic = (
            {
                "uuid": f"synthetic:{turn.uuid}",
                "turnUuid": turn.uuid,
                "role": "user",
                "text": prompt,
                "seq": 0,
                "createdAt": to_iso(turn.createdAt),
            }
            if has_prompt
            else None
        )
        stream.append((turn.seq, 0, synthetic))
    if before_turn_seq is not None:
        floor_msg = before_msg_seq or 0
        stream = [e for e in stream if e[0] < before_turn_seq or (e[0] == before_turn_seq and e[1] < floor_msg)]
    has_more = len(stream) > size
    page_desc = stream[:size] if has_more else stream
    page_asc = list(reversed(page_desc))
    oldest = page_desc[-1] if page_desc else None
    rendered: dict[int, list[dict[str, Any]]] = {}
    for turn_seq, _msg_seq, msg in page_asc:
        bucket = rendered.setdefault(turn_seq, [])
        if msg is not None:
            bucket.append(msg)
    meta = {x.seq: x for x in turns}
    return {
        "session": head,
        "turns": [{**turn_view(meta[seq]), "messages": msgs_} for seq, msgs_ in rendered.items()],
        "hasMore": has_more,
        "oldestTurnSeq": oldest[0] if oldest else None,
        "oldestMsgSeq": oldest[1] if oldest else None,
    }


async def is_session_visible_to_caller(
    session: AsyncSession, auth_type: str, company: str, actor: str, uuid: str
) -> bool:
    """Owner/self + company fence of the SSE transcript subscription (same verdict for absent and foreign)."""
    stmt = select(DaemonSession.uuid).where(
        DaemonSession.uuid == uuid, DaemonSession.companyUuid == company, _owner_scope(auth_type, actor)
    )
    return (await session.execute(stmt)).first() is not None


async def list_visible_running_session_activities(
    session: AsyncSession, auth_type: str, company: str, actor: str
) -> list[dict[str, Any]]:
    """`session_started` replay for the SSE bootstrap: every running turn the caller's company/agent can see."""
    t, s = DaemonSessionTurn, DaemonSession
    stmt = (
        select(
            t.uuid, t.sessionUuid, s.companyUuid, s.directIdeaUuid, s.agentUuid, s.originConnectionUuid, Agent.ownerUuid
        )
        .join(s, s.uuid == t.sessionUuid)
        .join(Agent, Agent.uuid == s.agentUuid)
        .where(t.status == "running", s.companyUuid == company)
        .order_by(t.sessionUuid, t.uuid)
    )
    if auth_type == "agent":
        stmt = stmt.where(s.agentUuid == actor)
    return [
        {
            "type": "session_started",
            "companyUuid": r.companyUuid,
            "sessionUuid": r.sessionUuid,
            "activityUuid": r.uuid,
            "directIdeaUuid": r.directIdeaUuid,
            "agentUuid": r.agentUuid,
            "originConnectionUuid": r.originConnectionUuid,
            "canOpen": r.agentUuid == actor if auth_type == "agent" else r.ownerUuid == actor,
        }
        for r in (await session.execute(stmt)).all()
    ]
