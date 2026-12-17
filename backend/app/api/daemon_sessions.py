"""Daemon session read routes. Port of src/app/api/daemon-sessions/route.ts and [sessionUuid]/route.ts (GET).
Caller: app/main.py router registration. Users see sessions of agents they own; an agent sees its own sessions.
CLI lease routes (cli, heartbeat, release) and the instruction routes (ad-hoc, instruction, repoint) live here too.
"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from app.api.project_agent_cwds import _js_type
from app.auth.context import AgentAuthContext, AuthContext, UserAuthContext
from app.auth.dependencies import SessionDep, require_auth
from app.core.request import parse_json_body
from app.core.response import ErrorCode, error, errors, success
from app.services import daemon_cli_sessions as cli
from app.services import daemon_instruction as instruction
from app.services import daemon_sessions as svc
from app.services import daemon_turn_create

router = APIRouter()
AuthDep = Annotated[AuthContext, Depends(require_auth)]


def _caller(auth: AuthContext) -> tuple[str, str, str] | None:
    if isinstance(auth, UserAuthContext | AgentAuthContext):
        return auth.company_uuid, auth.type, auth.actor_uuid
    return None


@router.get("/daemon-sessions")
async def list_daemon_sessions(request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    caller = _caller(auth)
    if caller is None:
        return errors.forbidden("Not available to this account type")
    company, auth_type, actor = caller
    params = request.query_params
    if params.get("view") == "agents":
        return success({"agents": await svc.get_visible_agent_index(session, company, auth_type, actor)})
    agent_uuid = params.get("agentUuid")
    if agent_uuid:
        page = await svc.get_visible_sessions_page_with_origin(
            session,
            company,
            auth_type,
            actor,
            agent_uuid,
            svc.js_number(params.get("limit")),
            params.get("before") or None,
        )
        return success(page)
    return success({"sessions": await svc.get_visible_sessions_with_origin(session, company, auth_type, actor)})


@router.get("/daemon-sessions/{session_uuid}")
async def get_daemon_session(session_uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    caller = _caller(auth)
    if caller is None:
        return errors.forbidden("Not available to this account type")
    company, auth_type, actor = caller
    params = request.query_params
    detail = await svc.get_session_detail(
        session,
        company,
        auth_type,
        actor,
        session_uuid,
        limit=svc.js_number(params.get("limit")),
        before_turn_seq=svc.js_number(params.get("beforeTurnSeq")),
        before_msg_seq=svc.js_number(params.get("beforeMsgSeq")),
    )
    return errors.not_found("Session") if detail is None else success(detail)


def _utf16(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def _zod_string(
    body: dict[str, Any],
    field: str,
    problems: dict[str, list[str]],
    *,
    minimum: int = 0,
    maximum: int,
    nullish: bool = False,
) -> None:
    """zod v4 messages for `z.string().min(minimum).max(maximum)` (optionally `.nullish()`)."""
    if field not in body or body[field] is None:
        if field not in body and not nullish:
            problems[field] = ["Invalid input: expected string, received undefined"]
        elif body.get(field) is None and field in body and not nullish:
            problems[field] = ["Invalid input: expected string, received null"]
        return
    value = body[field]
    if not isinstance(value, str):
        problems[field] = [f"Invalid input: expected string, received {_js_type(value)}"]
    elif _utf16(value) < minimum:
        problems[field] = [f"Too small: expected string to have >={minimum} characters"]
    elif _utf16(value) > maximum:
        problems[field] = [f"Too big: expected string to have <={maximum} characters"]


def _zod_bool(body: dict[str, Any], field: str, problems: dict[str, list[str]], *, optional: bool) -> None:
    if field not in body:
        if not optional:
            problems[field] = ["Invalid input: expected boolean, received undefined"]
    elif not isinstance(body[field], bool):
        problems[field] = [f"Invalid input: expected boolean, received {_js_type(body[field])}"]


async def _agent_body(request: Request, auth: AuthContext) -> tuple[AgentAuthContext, dict[str, Any]] | JSONResponse:
    if not isinstance(auth, AgentAuthContext):
        return errors.unauthorized()
    raw = await parse_json_body(request)
    return auth, raw if isinstance(raw, dict) else {}


def _lease_failure(exc: Exception) -> JSONResponse:
    if isinstance(exc, cli.CliSessionNotFoundError):
        return errors.not_found("Daemon session")
    return errors.conflict(cli.CliLeaseConflictError.message)


@router.post("/daemon-sessions/cli")
async def register_cli(request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    parsed = await _agent_body(request, auth)
    if isinstance(parsed, JSONResponse):
        return parsed
    agent, body = parsed
    problems: dict[str, list[str]] = {}
    _zod_string(body, "agentType", problems, minimum=1, maximum=64)
    _zod_string(body, "host", problems, maximum=255)
    _zod_string(body, "cwd", problems, minimum=1, maximum=4096)
    _zod_string(body, "ideaUuid", problems, minimum=1, maximum=64, nullish=True)
    _zod_string(body, "backendSessionId", problems, minimum=1, maximum=255, nullish=True)
    _zod_string(body, "title", problems, maximum=200, nullish=True)
    _zod_bool(body, "continuable", problems, optional=True)
    if problems:
        return errors.validation_error({"formErrors": [], "fieldErrors": problems})
    try:
        return success(await cli.register_cli_session(session, agent.company_uuid, agent.actor_uuid, body))
    except cli.CliInvalidIdeaError:
        return errors.bad_request(cli.CliInvalidIdeaError.message)


@router.post("/daemon-sessions/cli/{session_uuid}/heartbeat")
async def heartbeat_cli(session_uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    parsed = await _agent_body(request, auth)
    if isinstance(parsed, JSONResponse):
        return parsed
    agent, body = parsed
    problems: dict[str, list[str]] = {}
    _zod_string(body, "leaseHolder", problems, minimum=1, maximum=128)
    _zod_string(body, "backendSessionId", problems, minimum=1, maximum=255, nullish=True)
    if problems:
        return errors.validation_error({"formErrors": [], "fieldErrors": problems})
    try:
        return success(
            await cli.heartbeat_cli_session(session, agent.company_uuid, agent.actor_uuid, session_uuid, body)
        )
    except (cli.CliSessionNotFoundError, cli.CliLeaseConflictError) as exc:
        return _lease_failure(exc)


@router.post("/daemon-sessions/cli/{session_uuid}/release")
async def release_cli(session_uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    parsed = await _agent_body(request, auth)
    if isinstance(parsed, JSONResponse):
        return parsed
    agent, body = parsed
    problems: dict[str, list[str]] = {}
    _zod_string(body, "leaseHolder", problems, minimum=1, maximum=128)
    _zod_bool(body, "continuable", problems, optional=False)
    _zod_string(body, "reason", problems, maximum=500, nullish=True)
    if problems:
        return errors.validation_error({"formErrors": [], "fieldErrors": problems})
    try:
        return success(await cli.release_cli_session(session, agent.company_uuid, agent.actor_uuid, session_uuid, body))
    except (cli.CliSessionNotFoundError, cli.CliLeaseConflictError) as exc:
        return _lease_failure(exc)


def _instruction_caller(auth: AuthContext) -> instruction.Caller | None:
    if isinstance(auth, UserAuthContext | AgentAuthContext):
        return instruction.Caller(auth.type, auth.company_uuid, auth.actor_uuid)
    return None


def _non_empty(body: dict[str, Any], field: str, problems: dict[str, list[str]]) -> None:
    _zod_string(body, field, problems, minimum=1, maximum=1_000_000_000)


def _instruction_failure(exc: Exception, *, repoint: bool = False) -> JSONResponse:
    if isinstance(exc, instruction.SessionNotVisibleError):
        return errors.not_found("Daemon session")
    if isinstance(exc, instruction.ConnectionNotVisibleError):
        return errors.not_found("Daemon session" if repoint else "Connection")
    if isinstance(exc, daemon_turn_create.SessionReadOnlyError):
        return errors.conflict(exc.message)
    if isinstance(exc, daemon_turn_create.SessionUnboundError | daemon_turn_create.SessionNotContinuableError):
        return error(ErrorCode.CONFLICT, exc.message, {"reason": exc.code})
    if isinstance(exc, instruction.RepointOriginLiveError | instruction.ConnectionOfflineError):
        return errors.conflict(exc.message)
    if isinstance(exc, instruction.InstructionTextError):
        return errors.bad_request(exc.message)
    if isinstance(exc, instruction.ProjectNotVisibleError):
        return errors.not_found("Project")
    if isinstance(exc, instruction.ConnectionInstanceMissingError | instruction.ProjectCwdTargetUnavailableError):
        return errors.conflict(exc.message)
    raise exc


@router.post("/daemon-sessions/ad-hoc")
async def create_ad_hoc(request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    caller = _instruction_caller(auth)
    if caller is None:
        return errors.unauthorized()
    raw = await parse_json_body(request)
    body: dict[str, Any] = raw if isinstance(raw, dict) else {}
    problems: dict[str, list[str]] = {}
    _non_empty(body, "agentUuid", problems)
    _non_empty(body, "connectionUuid", problems)
    _zod_string(body, "instructionText", problems, maximum=2**31)
    if problems:
        return errors.validation_error({"formErrors": [], "fieldErrors": problems})
    try:
        result = await instruction.create_ad_hoc_session_with_instruction(
            session, caller, body["agentUuid"], body["connectionUuid"], body["instructionText"]
        )
    except instruction.INSTRUCTION_ERRORS as exc:
        return _instruction_failure(exc)
    return success(result)


@router.post("/daemon-sessions/{session_uuid}/instruction")
async def send_session_instruction(
    session_uuid: str, request: Request, session: SessionDep, auth: AuthDep
) -> JSONResponse:
    caller = _instruction_caller(auth)
    if caller is None:
        return errors.unauthorized()
    raw = await parse_json_body(request)
    text = raw.get("instructionText") if isinstance(raw, dict) else None
    if not isinstance(text, str):
        return errors.bad_request("instructionText (string) is required")
    try:
        result = await instruction.send_instruction(session, caller, session_uuid, text)
    except instruction.INSTRUCTION_ERRORS as exc:
        return _instruction_failure(exc)
    return success(result)


@router.post("/daemon-sessions/{session_uuid}/repoint")
async def repoint_session(session_uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    caller = _instruction_caller(auth)
    if caller is None:
        return errors.unauthorized()
    raw = await parse_json_body(request)
    body: dict[str, Any] = raw if isinstance(raw, dict) else {}
    problems: dict[str, list[str]] = {}
    _non_empty(body, "connectionUuid", problems)
    _zod_string(body, "instructionText", problems, maximum=2**31)
    if problems:
        return errors.validation_error({"formErrors": [], "fieldErrors": problems})
    try:
        result = await instruction.repoint_session_origin_and_send(
            session, caller, session_uuid, body["connectionUuid"], body["instructionText"]
        )
    except instruction.INSTRUCTION_ERRORS as exc:
        return _instruction_failure(exc, repoint=True)
    return success(result)
