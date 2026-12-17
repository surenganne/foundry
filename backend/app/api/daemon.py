"""Daemon-facing routes (API-key agents). Port of src/app/api/daemon/connection-heartbeat/route.ts.
Caller: app/main.py router registration. More /daemon/* routes (control, execution-state, pending-turns, transcript,
turn-advance, resume, report-interrupt, executions) land with their services.
"""

import logging
import re
import uuid as uuid_lib
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.project_agent_cwds import _js_type
from app.auth.context import AgentAuthContext, AuthContext, UserAuthContext
from app.auth.dependencies import SessionDep, require_auth
from app.core.request import parse_json_body
from app.core.response import errors, success
from app.models.schema import Agent, DaemonConnection, DaemonExecution, DaemonSession
from app.services import (
    daemon_connection,
    daemon_executions,
    daemon_pending,
    daemon_sessions,
    daemon_transcript,
    daemon_turn_create,
    daemon_turns,
    daemon_wake,
)
from app.services.notifications import resolve_resource_orchestrator

router = APIRouter()
AuthDep = Annotated[AuthContext, Depends(require_auth)]

RESUME_TURN_CLIENT_TYPES = frozenset({"hermes"})
_ISO_OFFSET = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})$")


def _parse_iso_offset(value: str) -> datetime | None:
    if not _ISO_OFFSET.match(value):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    naive = parsed.astimezone(UTC).replace(tzinfo=None)
    return naive.replace(microsecond=naive.microsecond // 1000 * 1000)  # database stores milliseconds


def _not_string(body: dict[str, Any], field: str) -> list[str]:
    got = "undefined" if field not in body else _js_type(body[field])
    return [f"Invalid input: expected string, received {got}"]


@router.post("/daemon/connection-heartbeat")
async def connection_heartbeat(request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    if not isinstance(auth, AgentAuthContext):
        return errors.unauthorized()
    raw = await parse_json_body(request)
    body: dict[str, Any] = raw if isinstance(raw, dict) else {}
    problems: dict[str, list[str]] = {}
    conn_uuid, connected = body.get("connectionUuid"), body.get("connectedAt")
    if not isinstance(conn_uuid, str):
        problems["connectionUuid"] = _not_string(body, "connectionUuid")
    elif not conn_uuid:
        problems["connectionUuid"] = ["Too small: expected string to have >=1 characters"]
    connected_at: datetime | None = None
    if not isinstance(connected, str):
        problems["connectedAt"] = _not_string(body, "connectedAt")
    else:
        connected_at = _parse_iso_offset(connected)
        if connected_at is None:
            problems["connectedAt"] = ["Invalid ISO datetime"]
    if problems or not isinstance(conn_uuid, str) or connected_at is None:
        return errors.validation_error({"formErrors": [], "fieldErrors": problems})
    handle = daemon_connection.ConnectionHandle(uuid=conn_uuid, connected_at=connected_at)
    if not await daemon_connection.touch_connection(session, auth.company_uuid, handle, auth.actor_uuid):
        return errors.not_found("Connection")
    await daemon_turns.sweep_expired_cli_leases_for_connection(session, auth.company_uuid, conn_uuid)
    return success({"acknowledged": True})


def _optional_nonempty_string(body: dict[str, Any], field: str, problems: dict[str, list[str]]) -> None:
    if field not in body:
        return
    value = body[field]
    if not isinstance(value, str):
        problems[field] = [f"Invalid input: expected string, received {_js_type(value)}"]
    elif not value:
        problems[field] = ["Too small: expected string to have >=1 characters"]


@router.post("/daemon/transcript")
async def append_transcript(request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    if not isinstance(auth, AgentAuthContext | UserAuthContext):
        return errors.unauthorized()
    raw = await parse_json_body(request)
    if not isinstance(raw, dict):
        return errors.validation_error(
            {"formErrors": [f"Invalid input: expected object, received {_js_type(raw)}"], "fieldErrors": {}}
        )
    problems: dict[str, list[str]] = {}
    _optional_nonempty_string(raw, "turnUuid", problems)
    _optional_nonempty_string(raw, "sessionId", problems)
    messages = raw.get("messages")
    if not isinstance(messages, list):
        got = "undefined" if "messages" not in raw else _js_type(messages)
        problems["messages"] = [f"Invalid input: expected array, received {got}"]
    else:
        for item in messages:
            if not isinstance(item, dict):
                problems.setdefault("messages", [f"Invalid input: expected object, received {_js_type(item)}"])
            elif item.get("role") not in daemon_transcript.TRANSCRIPT_ROLES:
                problems.setdefault("messages", ['Invalid option: expected one of "user"|"assistant"'])
            elif not isinstance(item.get("text"), str):
                got = "undefined" if "text" not in item else _js_type(item["text"])
                problems.setdefault("messages", [f"Invalid input: expected string, received {got}"])
    if problems:
        return errors.validation_error({"formErrors": [], "fieldErrors": problems})
    turn_uuid, session_id = raw.get("turnUuid"), raw.get("sessionId")
    if bool(turn_uuid) == bool(session_id):
        return errors.validation_error(
            {"formErrors": ["Provide exactly one of turnUuid or sessionId"], "fieldErrors": {}}
        )
    result = await daemon_transcript.append_transcript_messages(
        session,
        company=auth.company_uuid,
        agent=auth.actor_uuid,
        turn_uuid=turn_uuid or None,
        session_id=session_id or None,
        messages=messages if isinstance(messages, list) else [],
    )
    if not result["ok"]:
        return errors.not_found("Turn")
    return success({"appended": result["appended"], "stored": result["stored"], "messages": result["messages"]})


TURN_STATUSES = ("pending", "running", "ended", "interrupted")
EXECUTION_ENTITY_TYPES = ("task", "idea", "proposal", "document", "daemon_session")
REPORTABLE_INTERRUPT_REASONS = ("user", "crash", "shutdown", "invalid_path")
_USAGE_KEYS = {"inputTokens", "outputTokens", "cacheCreationTokens", "cacheReadTokens", "model", "source"}


def _coerce_date(value: Any) -> tuple[bool, datetime | None]:
    """zod `z.coerce.date().nullish()`: (valid, value). Strings are ISO, numbers are epoch milliseconds."""
    if value is None:
        return True, None
    try:
        if isinstance(value, bool):
            return False, None
        if isinstance(value, int | float):
            return True, datetime.fromtimestamp(value / 1000, UTC).replace(tzinfo=None)
        if isinstance(value, str):
            parsed = datetime.fromisoformat(value)
            if parsed.tzinfo is not None:
                parsed = parsed.astimezone(UTC).replace(tzinfo=None)
            return True, parsed.replace(microsecond=parsed.microsecond // 1000 * 1000)
    except (ValueError, OverflowError, OSError):
        pass
    return False, None


def _str_field(
    body: dict[str, Any],
    field: str,
    problems: dict[str, list[str]],
    *,
    maximum: int | None = None,
    nullable: bool = False,
    optional: bool = False,
    trim: bool = False,
) -> str | None:
    if field not in body:
        if not optional and not nullable:
            problems[field] = ["Invalid input: expected string, received undefined"]
        return None
    value = body[field]
    if value is None and nullable:
        return None
    if not isinstance(value, str):
        problems[field] = [f"Invalid input: expected string, received {_js_type(value)}"]
        return None
    checked = value.strip() if trim else value
    if not checked:
        problems[field] = ["Too small: expected string to have >=1 characters"]
    elif maximum is not None and len(value) > maximum:
        problems[field] = [f"Too big: expected string to have <={maximum} characters"]
    return value


def _parse_usage(raw: Any, problems: dict[str, list[str]]) -> dict[str, Any] | None:
    if raw is None:
        return None
    if not isinstance(raw, dict) or set(raw) - _USAGE_KEYS:
        problems["usage"] = ["Invalid input"]
        return None
    out: dict[str, Any] = {}
    for key in ("inputTokens", "outputTokens", "cacheCreationTokens", "cacheReadTokens"):
        value = raw.get(key)
        if value is not None and (isinstance(value, bool) or not isinstance(value, int) or value < 0):
            problems["usage"] = ["Invalid input"]
            return None
        out[key] = value
    model, source = raw.get("model"), raw.get("source")
    if not (model is None or (isinstance(model, str) and len(model) <= 200)) or not (
        isinstance(source, str) and 1 <= len(source) <= 60
    ):
        problems["usage"] = ["Invalid input"]
        return None
    return {**out, "model": model, "source": source}


@router.post("/daemon/turn-advance")
async def turn_advance(request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    if not isinstance(auth, AgentAuthContext | UserAuthContext):
        return errors.unauthorized()
    raw = await parse_json_body(request)
    if not isinstance(raw, dict):
        return errors.validation_error(
            {"formErrors": [f"Invalid input: expected object, received {_js_type(raw)}"], "fieldErrors": {}}
        )
    p: dict[str, list[str]] = {}
    conn = _str_field(raw, "connectionUuid", p)
    session_id = _str_field(raw, "sessionId", p)
    turn_uuid = _str_field(raw, "turnUuid", p, maximum=100, nullable=True, optional=True)
    backend = _str_field(raw, "backendSessionId", p, maximum=200, nullable=True, optional=True, trim=True)
    entity_uuid = _str_field(raw, "entityUuid", p, optional=True)
    relay = _str_field(raw, "transcriptRelayError", p, maximum=500, nullable=True, optional=True)
    admission = _str_field(raw, "admissionUuid", p, optional=True)
    if admission is not None and "admissionUuid" not in p:
        try:
            uuid_lib.UUID(admission)
        except ValueError:
            p["admissionUuid"] = ["Invalid UUID"]
    status = raw.get("status")
    if status not in TURN_STATUSES:
        p["status"] = ['Invalid option: expected one of "pending"|"running"|"ended"|"interrupted"']
    count = raw.get("coalescedCount", 1)
    if isinstance(count, bool) or not isinstance(count, int) or count < 1:
        p["coalescedCount"] = (
            ["Too small: expected number to be >=1"]
            if isinstance(count, int)
            else [f"Invalid input: expected number, received {_js_type(count)}"]
        )
    entity_type = raw.get("entityType")
    if entity_type is not None and entity_type not in EXECUTION_ENTITY_TYPES:
        p["entityType"] = ['Invalid option: expected one of "task"|"idea"|"proposal"|"document"|"daemon_session"']
    reason = raw.get("interruptedReason")
    if reason is not None and reason not in REPORTABLE_INTERRUPT_REASONS:
        p["interruptedReason"] = ['Invalid option: expected one of "user"|"crash"|"shutdown"|"invalid_path"']
    if "wakeRecoveryProtocol" in raw and raw["wakeRecoveryProtocol"] != 1:
        p["wakeRecoveryProtocol"] = ["Invalid input: expected 1"]
    turn_uuids = raw.get("turnUuids")
    if turn_uuids is not None and not (
        isinstance(turn_uuids, list)
        and turn_uuids
        and all(isinstance(u, str) and 1 <= len(u) <= 100 for u in turn_uuids)
    ):
        p["turnUuids"] = ["Invalid input"]
    dates: dict[str, datetime | None] = {}
    for field in ("startedAt", "endedAt"):
        valid, value = _coerce_date(raw.get(field))
        if valid:
            dates[field] = value
        else:
            p[field] = ["Invalid input: expected date, received Date"]
    wake_error = raw.get("wakeError")
    wake_normalized = None
    if wake_error is not None:
        wake_normalized = daemon_sessions.normalize_wake_error(wake_error)
        if wake_normalized is None:
            p["wakeError"] = ["Invalid input"]
    usage = _parse_usage(raw.get("usage"), p)
    if p:
        return errors.validation_error({"formErrors": [], "fieldErrors": p})
    form: list[str] = []
    if status == "interrupted" and reason is None:
        p["interruptedReason"] = ["interruptedReason is required with status=interrupted"]
    elif status != "interrupted" and reason is not None:
        p["interruptedReason"] = ["interruptedReason is only valid with status=interrupted"]
    exact = raw.get("wakeRecoveryProtocol") == 1
    if exact and not (turn_uuid and admission and (status != "running" or turn_uuids)):
        form.append("Exact wake recovery requires turnUuid, admissionUuid and running turnUuids")
    if turn_uuids and not (exact and len(set(turn_uuids)) == len(turn_uuids) and (turn_uuid or "") in turn_uuids):
        form.append("Exact members must be unique and include the primary turn")
    if admission and not exact:
        form.append("admissionUuid requires wakeRecoveryProtocol=1")
    if p or form:
        return errors.validation_error({"formErrors": form, "fieldErrors": p})
    assert conn is not None and session_id is not None
    if not await daemon_wake.connection_belongs_to_agent(session, auth.company_uuid, auth.actor_uuid, conn):
        return errors.not_found("Connection")
    params = request.query_params
    opts: dict[str, Any] = {}
    if dates.get("startedAt") is not None:
        opts["started_at"] = dates["startedAt"]
    if dates.get("endedAt") is not None:
        opts["ended_at"] = dates["endedAt"]
    if reason is not None:
        opts["interrupted_reason"] = reason
    if relay is not None:
        opts["relay_error"] = relay
    if wake_normalized is not None:
        opts["wake_error"] = wake_normalized
    if usage is not None:
        opts["usage"] = usage
    if exact:
        result = await daemon_wake.advance_exact_wake(
            session,
            company=auth.company_uuid,
            agent=auth.actor_uuid,
            connection_uuid=conn,
            session_id=session_id,
            status=str(status),
            turn_uuid=turn_uuid,
            admission_uuid=admission,
            turn_uuids=turn_uuids,
            backend_session_id=backend.strip() if backend else None,
            entity_type=entity_type,
            entity_uuid=entity_uuid,
            **opts,
        )
    else:
        result = await daemon_wake.advance_turn_for_wake(
            session,
            company=auth.company_uuid,
            agent=auth.actor_uuid,
            connection_uuid=conn,
            session_id=session_id,
            status=str(status),
            turn_uuid=turn_uuid,
            operation_protocol=params.get("operationProtocol") == "1",
            research_mode="isolated" if params.get("researchProtocol") == "1" else "legacy",
            backend_session_id=backend.strip() if backend else None,
            entity_type=entity_type,
            entity_uuid=entity_uuid,
            coalesced_count=count,
            **opts,
        )
    if result["ok"]:
        return success({"turn": result["turn"]})
    if result["reason"] == "invalid_operation_payload":
        return errors.conflict("Invalid or unsupported operation payload; turn remains pending")
    if result["reason"] == "backend_session_conflict":
        return errors.conflict("Backend session ID conflicts with the persisted value")
    if result["reason"] == "invalid_transition":
        return errors.conflict(f"Invalid turn transition {result.get('from')} \u2192 {result.get('to')}")
    return errors.not_found("Turn")


def _caller(auth: AuthContext) -> AgentAuthContext | UserAuthContext | None:
    return auth if isinstance(auth, AgentAuthContext | UserAuthContext) else None


@router.get("/daemon/executions")
async def list_executions(session: SessionDep, auth: AuthDep) -> JSONResponse:
    caller = _caller(auth)
    if caller is None:
        return errors.unauthorized()
    views = await daemon_executions.get_visible_executions(session, caller)
    return success({"executions": await daemon_executions.filter_execution_views_by_access(session, caller, views)})


@router.get("/daemon/pending-turns")
async def pending_turns(request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    caller = _caller(auth)
    if caller is None:
        return errors.unauthorized()
    params = request.query_params
    connection_uuid = params.get("connectionUuid")
    recovery = params.get("wakeRecoveryProtocol")
    if recovery is not None and recovery != "1":
        return errors.bad_request("Unsupported wake recovery protocol")
    if not connection_uuid:
        return errors.bad_request("connectionUuid is required")
    if not await daemon_wake.connection_belongs_to_agent(
        session, caller.company_uuid, caller.actor_uuid, connection_uuid
    ):
        return errors.not_found("Connection")
    turns = await daemon_pending.get_pending_turns_for_connection(
        session,
        company=caller.company_uuid,
        agent=caller.actor_uuid,
        connection_uuid=connection_uuid,
        operation_protocol=params.get("operationProtocol") == "1",
        wake_recovery_protocol=recovery == "1",
    )
    return success({"turns": turns, **({"wakeRecoveryProtocol": 1} if recovery == "1" else {})})


def _snapshot_entries(raw: Any, problems: dict[str, list[str]]) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        got = "undefined" if raw is None else _js_type(raw)
        problems["executions"] = [f"Invalid input: expected array, received {got}"]
        return []
    entries: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            problems.setdefault("executions", [f"Invalid input: expected object, received {_js_type(item)}"])
            continue
        entry_problems: dict[str, list[str]] = {}
        if item.get("entityType") not in daemon_executions.EXECUTION_ENTITY_TYPES:
            entry_problems["entityType"] = ["Invalid option"]
        if not isinstance(item.get("entityUuid"), str) or not item["entityUuid"]:
            entry_problems["entityUuid"] = ["Invalid input"]
        if "sessionId" in item and not isinstance(item["sessionId"], str):
            entry_problems["sessionId"] = ["Invalid input"]
        for field in ("rootIdeaUuid", "directIdeaUuid"):
            value = item.get(field)
            if value is not None and (not isinstance(value, str) or not value):
                entry_problems[field] = ["Invalid input"]
        if item.get("status") not in daemon_connection.ACTIVE_EXECUTION_STATUSES:
            entry_problems["status"] = ["Invalid option"]
        valid, started = _coerce_date(item.get("startedAt"))
        if not valid:
            entry_problems["startedAt"] = ["Invalid input"]
        if entry_problems:
            problems.setdefault("executions", [next(iter(entry_problems.values()))[0]])
            continue
        entries.append({**item, "startedAt": started})
    return entries


@router.post("/daemon/execution-state")
async def post_execution_state(request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    caller = _caller(auth)
    if caller is None:
        return errors.unauthorized()
    raw = await parse_json_body(request)
    body: dict[str, Any] = raw if isinstance(raw, dict) else {}
    problems: dict[str, list[str]] = {}
    conn = body.get("connectionUuid")
    if not isinstance(conn, str):
        problems["connectionUuid"] = _not_string(body, "connectionUuid")
    elif not conn:
        problems["connectionUuid"] = ["Too small: expected string to have >=1 characters"]
    entries = _snapshot_entries(body.get("executions"), problems)
    if problems or not isinstance(conn, str):
        return errors.validation_error({"formErrors": [], "fieldErrors": problems})
    if not await daemon_wake.connection_belongs_to_agent(session, caller.company_uuid, caller.actor_uuid, conn):
        return errors.not_found("Connection")
    valid = await daemon_executions.filter_valid_execution_entities(session, caller.company_uuid, entries)
    reconciled = await daemon_executions.reconcile_snapshot(
        session, caller.company_uuid, caller.actor_uuid, conn, valid
    )
    await daemon_executions.publish_execution_change(session, caller.company_uuid, conn)
    return success({"reconciled": reconciled})


@router.get("/daemon/execution-state")
async def get_execution_state(request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    caller = _caller(auth)
    if caller is None:
        return errors.unauthorized()
    conn = request.query_params.get("connectionUuid")
    if not conn:
        return errors.bad_request("connectionUuid is required")
    if not await daemon_executions.connection_visible_to_caller(session, caller, conn):
        return errors.not_found("Connection")
    views = await daemon_executions.get_executions_for_connection(session, caller.company_uuid, conn)
    return success({"executions": await daemon_executions.filter_execution_views_by_access(session, caller, views)})


@router.post("/daemon/control")
async def daemon_control(request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    caller = _caller(auth)
    if caller is None:
        return errors.unauthorized()
    raw = await parse_json_body(request)
    body: dict[str, Any] = raw if isinstance(raw, dict) else {}
    problems: dict[str, list[str]] = {}
    if body.get("command") not in ("interrupt", "resume"):
        problems["command"] = ['Invalid option: expected one of "interrupt"|"resume"']
    for field in ("targetConnectionUuid", "entityUuid"):
        value = body.get(field)
        if not isinstance(value, str):
            problems[field] = _not_string(body, field)
        elif not value:
            problems[field] = ["Too small: expected string to have >=1 characters"]
    if body.get("entityType") not in daemon_executions.EXECUTION_ENTITY_TYPES:
        problems["entityType"] = [
            'Invalid option: expected one of "task"|"idea"|"proposal"|"document"|"daemon_session"'
        ]
    if "sessionId" in body and not isinstance(body["sessionId"], str):
        problems["sessionId"] = _not_string(body, "sessionId")
    if problems:
        return errors.validation_error({"formErrors": [], "fieldErrors": problems})
    command, target_uuid, entity_type, entity_uuid = (
        body["command"],
        body["targetConnectionUuid"],
        body["entityType"],
        body["entityUuid"],
    )
    session_id = body.get("sessionId")
    row = (
        await session.execute(
            select(DaemonConnection.agentUuid, Agent.ownerUuid)
            .join(Agent, Agent.uuid == DaemonConnection.agentUuid, isouter=True)
            .where(DaemonConnection.uuid == target_uuid, DaemonConnection.companyUuid == caller.company_uuid)
        )
    ).first()
    if row is None:
        return errors.not_found("Connection")
    target_agent, owner = row
    is_owner = owner is not None and caller.actor_uuid == owner
    is_admin = isinstance(caller, AgentAuthContext) and "task:admin" in caller.permissions
    if not is_owner and not is_admin:
        return errors.forbidden("Not authorized to control this connection")
    daemon_turns.dispatch_control(
        target_connection_uuid=target_uuid,
        command=command,
        entity_type=entity_type,
        entity_uuid=entity_uuid,
        session_id=session_id,
        orchestrator=None,
    )
    settled = False
    if command == "interrupt":
        try:
            company = caller.company_uuid
            live = await daemon_executions.is_connection_live(session, company, target_uuid)
            running = live and await daemon_executions.has_running_execution(
                session, company, target_uuid, entity_type, entity_uuid, session_id or ""
            )
            if not running:
                resolved, _ambiguous = await daemon_executions.resolve_control_session_id(
                    session,
                    company=company,
                    agent=target_agent,
                    connection_uuid=target_uuid,
                    entity_uuid=entity_uuid,
                    session_id=session_id,
                )
                if not resolved:
                    return success({"dispatched": True, "settled": False})
                result = await daemon_wake.advance_turn_for_wake(
                    session,
                    company=company,
                    agent=target_agent,
                    connection_uuid=target_uuid,
                    session_id=resolved,
                    status="interrupted",
                    interrupted_reason="user",
                    entity_type=entity_type,
                    entity_uuid=entity_uuid,
                )
                settled = bool(result["ok"])
        except Exception:
            logging.getLogger(__name__).exception("daemon control interrupt: failed to settle the running turn")
    return success({"dispatched": True, "settled": settled})


_ENTITY_ENUM = 'Invalid option: expected one of "task"|"idea"|"proposal"|"document"|"daemon_session"'


def _control_body(body: dict[str, Any], *, with_reason: bool) -> dict[str, list[str]]:
    """zod flatten fieldErrors shared by report-interrupt and resume."""
    problems: dict[str, list[str]] = {}
    for field in ("connectionUuid", "entityUuid"):
        value = body.get(field)
        if not isinstance(value, str):
            problems[field] = _not_string(body, field)
        elif not value:
            problems[field] = ["Too small: expected string to have >=1 characters"]
    if body.get("entityType") not in daemon_executions.EXECUTION_ENTITY_TYPES:
        problems["entityType"] = [_ENTITY_ENUM]
    if "sessionId" in body and not isinstance(body["sessionId"], str):
        problems["sessionId"] = _not_string(body, "sessionId")
    if with_reason and body.get("reason") not in daemon_executions.INTERRUPT_REASONS:
        problems["reason"] = ['Invalid option: expected one of "user"|"crash"']
    return problems


async def _authorize_connection_control(
    session: AsyncSession, caller: AgentAuthContext | UserAuthContext, connection_uuid: str
) -> tuple[str | None, JSONResponse | None, bool]:
    """(target agent, error response, forbidden). Owner of the connection's agent or a `task:admin` agent."""
    row = (
        await session.execute(
            select(DaemonConnection.agentUuid, Agent.ownerUuid)
            .join(Agent, Agent.uuid == DaemonConnection.agentUuid, isouter=True)
            .where(DaemonConnection.uuid == connection_uuid, DaemonConnection.companyUuid == caller.company_uuid)
        )
    ).first()
    if row is None:
        return None, errors.not_found("Connection"), False
    is_owner = row.ownerUuid is not None and caller.actor_uuid == row.ownerUuid
    is_admin = isinstance(caller, AgentAuthContext) and "task:admin" in caller.permissions
    return row.agentUuid, None, not is_owner and not is_admin


@router.post("/daemon/report-interrupt")
async def report_interrupt(request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    caller = _caller(auth)
    if caller is None:
        return errors.unauthorized()
    raw = await parse_json_body(request)
    body: dict[str, Any] = raw if isinstance(raw, dict) else {}
    if problems := _control_body(body, with_reason=True):
        return errors.validation_error({"formErrors": [], "fieldErrors": problems})
    conn = body["connectionUuid"]
    _, failure, forbidden = await _authorize_connection_control(session, caller, conn)
    if failure is not None:
        return failure
    if forbidden:
        return errors.forbidden("Not authorized to report for this connection")
    company = caller.company_uuid
    updated = await daemon_executions.report_execution_interrupt(
        session, company, conn, body["entityType"], body["entityUuid"], body["reason"], body.get("sessionId", "")
    )
    if not updated:
        return errors.not_found("Execution")
    await daemon_executions.publish_execution_change(session, company, conn)
    return success({"recorded": True})


@router.post("/daemon/resume")
async def resume(request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    caller = _caller(auth)
    if caller is None:
        return errors.unauthorized()
    raw = await parse_json_body(request)
    body: dict[str, Any] = raw if isinstance(raw, dict) else {}
    if problems := _control_body(body, with_reason=False):
        return errors.validation_error({"formErrors": [], "fieldErrors": problems})
    conn, entity_type, entity_uuid = body["connectionUuid"], body["entityType"], body["entityUuid"]
    session_id: str = body.get("sessionId", "")
    target_agent, failure, forbidden = await _authorize_connection_control(session, caller, conn)
    if failure is not None:
        return failure
    if forbidden:
        return errors.forbidden("Not authorized to resume for this connection")
    company = caller.company_uuid
    if not await daemon_executions.is_connection_live(session, company, conn):
        return errors.bad_request("The daemon for this connection is offline; reconnect it before resuming.")
    orchestrator = await resolve_resource_orchestrator(session, company, entity_type, entity_uuid)
    result = await daemon_executions.resume_execution(session, company, conn, entity_type, entity_uuid, session_id)
    if not result["ok"]:
        if result["reason"] == "not_found":
            return errors.not_found("Execution")
        return errors.bad_request(
            f"Execution is not resumable (status={result['status']}, reason={result['interruptedReason'] or 'none'})"
        )
    resumed_from = result["resumedFrom"]
    e, ds = DaemonExecution, DaemonSession
    execution = (
        await session.execute(
            select(e.uuid, e.directIdeaUuid, e.sessionId)
            .where(
                e.companyUuid == company,
                e.connectionUuid == conn,
                e.entityType == entity_type,
                e.entityUuid == entity_uuid,
                e.sessionId == session_id,
            )
            .limit(1)
        )
    ).first()
    anchor = ((execution.sessionId or execution.directIdeaUuid) if execution else None) or entity_uuid
    resume_session = (
        await session.execute(
            select(ds.uuid, ds.runtimeCwd)
            .where(
                ds.companyUuid == company,
                ds.agentUuid == target_agent,
                ds.sessionId == anchor,
            )
            .limit(1)
        )
    ).first()
    resume_turn_uuid: str | None = None
    client_type = (
        await session.execute(
            select(DaemonConnection.clientType).where(
                DaemonConnection.companyUuid == company, DaemonConnection.uuid == conn
            )
        )
    ).scalar_one_or_none()
    if client_type in RESUME_TURN_CLIENT_TYPES:
        try:
            if resume_session is None or execution is None:
                raise ValueError("no session to resume")
            turn = await daemon_turn_create.create_resume_turn(
                session, session_uuid=resume_session.uuid, execution_uuid=execution.uuid, resumed_from=resumed_from
            )
            resume_turn_uuid = turn["uuid"]
        except Exception:
            await session.rollback()
            await daemon_executions.restore_interrupted_execution(
                session, company, conn, entity_type, entity_uuid, resumed_from, session_id
            )
            await daemon_executions.publish_execution_change(session, company, conn)
            return errors.conflict("Could not prepare the resumed run; the execution is still interrupted — try again.")
    daemon_turns.dispatch_control(
        target_connection_uuid=conn,
        command="resume",
        entity_type=entity_type,
        entity_uuid=entity_uuid,
        session_id=(execution.sessionId if execution else None) or "",
        resume_reason=resumed_from,
        orchestrator=orchestrator,
        turn_uuid=resume_turn_uuid,
        runtime_cwd=resume_session.runtimeCwd if resume_session else None,
    )
    await daemon_executions.publish_execution_change(session, company, conn)
    return success({"resumed": True})
