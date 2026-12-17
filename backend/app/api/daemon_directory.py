"""Directory browsing for daemon-hosted working directories. Port of src/app/api/daemon-directory-requests/route.ts,
daemon-directory-requests/[uuid]/route.ts and daemon/directory-request/report/route.ts.
Caller: app/main.py router registration. Users create and poll requests; the agent's daemon reports the outcome with
its API key. Responses carry the request row without the serial id. Zod details are shaped like zod v4 flatten().
"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from app.api.project_agent_cwds import _js_type
from app.auth.context import AgentAuthContext, AuthContext, UserAuthContext
from app.auth.dependencies import SessionDep, require_auth
from app.core.response import errors, success
from app.services import project_agent_cwd as svc
from app.services.project_agent_cwd import CwdServiceError

router = APIRouter()
AuthDep = Annotated[AuthContext, Depends(require_auth)]


def _error(e: CwdServiceError, not_found: int = 404, validation: int = 422) -> JSONResponse:
    status = not_found if e.code == "NOT_FOUND" else validation if e.code == "VALIDATION_ERROR" else 409
    return JSONResponse({"success": False, "error": {"code": e.code, "message": e.message}}, status_code=status)


async def _json(request: Request) -> Any:
    try:
        return await request.json()
    except ValueError:
        return None


def _invalid(form: list[str], fields: dict[str, list[str]]) -> JSONResponse:
    return errors.validation_error({"formErrors": form, "fieldErrors": fields})


def _check(body: dict[str, Any], rules: dict[str, str], problems: dict[str, list[str]]) -> None:
    """rules: field -> 'str' (required, min 1) | 'str?' | 'int?' (positive, <= 100) | 'strnull?'"""
    for field, kind in rules.items():
        optional = kind.endswith("?")
        value = body.get(field)
        if field not in body and optional:
            continue
        base = kind.rstrip("?")
        if base == "strnull" and value is None and field in body:
            continue
        if base in ("str", "strnull"):
            if not isinstance(value, str):
                got = "undefined" if field not in body else _js_type(value)
                problems[field] = [f"Invalid input: expected string, received {got}"]
            elif base == "str" and not value and not optional:
                problems[field] = ["Too small: expected string to have >=1 characters"]
        elif base == "int":
            if not isinstance(value, int) or isinstance(value, bool):
                problems[field] = [f"Invalid input: expected number, received {_js_type(value)}"]
            elif value < 1:
                problems[field] = ["Too small: expected number to be >0"]
            elif value > 100:
                problems[field] = ["Too big: expected number to be <=100"]


_CREATE = {
    "roots": {"agentUuid": "str", "targetConnectionUuid": "str"},
    "list": {"agentUuid": "str", "targetConnectionUuid": "str", "prefix": "str", "cursor": "str?", "limit": "int?"},
    "validate": {"agentUuid": "str", "targetConnectionUuid": "str", "cwd": "str"},
}


@router.post("/daemon-directory-requests")
async def create_request(request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    if not isinstance(auth, UserAuthContext):
        return errors.forbidden("User session required")
    body = await _json(request)
    if not isinstance(body, dict):
        return _invalid([f"Invalid input: expected object, received {_js_type(body)}"], {})
    operation = body.get("operation")
    if operation not in _CREATE:
        message = "Invalid discriminator value. Expected 'roots' | 'list' | 'validate'"
        return _invalid([], {"operation": [message]})
    problems: dict[str, list[str]] = {}
    _check(body, _CREATE[operation], problems)
    if problems:
        return _invalid([], problems)
    try:
        created = await svc.create_directory_request(
            session,
            auth.company_uuid,
            auth.actor_uuid,
            body["agentUuid"],
            body["targetConnectionUuid"],
            operation,
            prefix=body.get("prefix"),
            cwd=body.get("cwd"),
            cursor=body.get("cursor"),
            limit=body.get("limit"),
        )
    except CwdServiceError as e:
        return _error(e)
    return success({"request": created})


@router.get("/daemon-directory-requests/{uuid}")
async def get_request(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    if not isinstance(auth, UserAuthContext):
        return errors.forbidden("User session required")
    try:
        found = await svc.get_directory_request(session, auth.company_uuid, auth.actor_uuid, uuid)
    except CwdServiceError as e:
        return _error(e)
    return success({"request": found})


@router.post("/daemon/directory-request/report")
async def report(request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    if not isinstance(auth, AgentAuthContext):
        return errors.forbidden("Agent API key required")
    body = await _json(request)
    if not isinstance(body, dict):
        return _invalid([f"Invalid input: expected object, received {_js_type(body)}"], {})
    status = body.get("status")
    problems: dict[str, list[str]] = {}
    if status == "succeeded":
        rules = {"requestUuid": "str", "connectionUuid": "str", "nextCursor": "strnull?", "normalizedPath": "str?"}
        _check(body, rules, problems)
        items = body.get("items")
        item_ok = isinstance(items, list) and all(
            isinstance(i, dict) and isinstance(i.get("name"), str) and isinstance(i.get("path"), str) for i in items
        )
        if "items" in body and not item_ok:
            problems["items"] = ["Invalid input"]
    elif status == "failed":
        _check(body, {"requestUuid": "str", "connectionUuid": "str"}, problems)
        if body.get("errorCode") not in svc.DIRECTORY_ERROR_CODES:
            problems["errorCode"] = ["Invalid option"]
    else:
        message = "Invalid discriminator value. Expected 'succeeded' | 'failed'"
        return _invalid([], {"status": [message]})
    if problems:
        return _invalid([], problems)
    args = (session, auth.company_uuid, auth.actor_uuid, body["connectionUuid"], body["requestUuid"])
    try:
        if status == "succeeded":
            result: dict[str, Any] = {"roots": body["roots"]} if "roots" in body else {}
            result |= {"items": body.get("items") or [], "nextCursor": body.get("nextCursor")}
            if body.get("normalizedPath") is not None:  # JS drops undefined keys when serialising
                result["normalizedPath"] = body["normalizedPath"]
            done = await svc.complete_directory_request(*args, "success", result)
        else:
            done = await svc.complete_directory_request(*args, "error", error_code=body["errorCode"])
    except CwdServiceError as e:
        return _error(e)
    return success({"request": done})
