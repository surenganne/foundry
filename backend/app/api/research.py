"""Research routes for an idea (replaces ideas/[ideaUuid]/research-actions.ts; Phase 7c, no legacy REST route).

GET  /ideas/{uuid}/research-eligibility -> {eligible, reason?}; a viewer or a non-user reads as ineligible.
POST /ideas/{uuid}/research             -> dispatch one bounded research turn to the idea's agent. Human, editor access.
Body (all optional): {"temporary": {agentUuid, validationRequestUuid}, "selection": {agentUuid, instanceUuid?}}.
A ResearchError becomes a failure envelope whose `details.errorCode` is the legacy code the UI maps to copy.
"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from app.auth.context import AuthContext, UserAuthContext
from app.auth.dependencies import SessionDep, require_auth
from app.core.errors import ApiError
from app.core.request import parse_json_body
from app.core.response import ErrorCode, errors, success
from app.services import research
from app.services.project_access import (
    AccessScope,
    ProjectAccessDeniedError,
    ProjectNotFoundError,
    require_entity_access,
)
from app.services.project_agent_cwd import CwdServiceError, resolve_temporary_runtime_cwd
from app.services.project_group_mutation import group_auth
from app.services.research_eligibility import get_research_eligibility

router = APIRouter()
AuthDep = Annotated[AuthContext, Depends(require_auth)]
_STATUS = {"permission_denied": 403, "idea_not_found": 404}
_CODE = {403: ErrorCode.FORBIDDEN, 404: ErrorCode.NOT_FOUND}


def _fail(code: str) -> ApiError:
    status = _STATUS.get(code, 409)
    return ApiError(_CODE.get(status, ErrorCode.CONFLICT), code, status, {"errorCode": code})


def _pair(raw: Any, first: str, second: str, *, second_optional: bool) -> dict[str, str] | JSONResponse | None:
    if raw is None:
        return None
    ok = isinstance(raw, dict) and isinstance(raw.get(first), str) and raw[first]
    if ok and raw.get(second) is not None and not isinstance(raw.get(second), str):
        ok = False
    if ok and not second_optional and not raw.get(second):
        ok = False
    if not ok:
        return errors.validation_error(
            {first: f"must be an object with {first}" + ("" if second_optional else f" and {second}")}
        )
    return {k: v for k, v in raw.items() if k in (first, second) and v}


@router.get("/ideas/{uuid}/research-eligibility")
async def research_eligibility(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    if not isinstance(auth, UserAuthContext):
        return success({"eligible": False, "reason": "unauthorized"})
    try:  # research dispatch is an editor operation; a viewer sees it as ineligible
        await require_entity_access(AccessScope(session, group_auth(auth.company_uuid, auth)), "idea", uuid, "editor")
    except ProjectNotFoundError:
        return success({"eligible": False, "reason": "idea_not_found"})
    except ProjectAccessDeniedError:
        return success({"eligible": False, "reason": "unauthorized"})
    eligible, reason = await get_research_eligibility(session, auth.company_uuid, uuid)
    return success({"eligible": True} if eligible else {"eligible": False, "reason": reason})


@router.post("/ideas/{uuid}/research")
async def request_research(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    if not isinstance(auth, UserAuthContext):
        return errors.forbidden("Only users can request research")
    await require_entity_access(AccessScope(session, group_auth(auth.company_uuid, auth)), "idea", uuid, "editor")
    raw = await parse_json_body(request) if await request.body() else {}
    if not isinstance(raw, dict):
        return errors.validation_error({"body": "Body must be an object"})
    temporary = _pair(raw.get("temporary"), "agentUuid", "validationRequestUuid", second_optional=False)
    selection = _pair(raw.get("selection"), "agentUuid", "instanceUuid", second_optional=True)
    if isinstance(temporary, JSONResponse):
        return temporary
    if isinstance(selection, JSONResponse):
        return selection
    try:
        temporary_cwd = (
            await resolve_temporary_runtime_cwd(
                session, auth.company_uuid, auth.actor_uuid, temporary["agentUuid"], temporary["validationRequestUuid"]
            )
            if temporary
            else None
        )
        result = await research.request_research(
            session,
            company=auth.company_uuid,
            actor_uuid=auth.actor_uuid,
            idea_uuid=uuid,
            temporary_cwd=temporary_cwd,
            temporary_agent_uuid=temporary["agentUuid"] if temporary else None,
            selection=selection or None,
        )
    except research.ResearchError as exc:
        raise _fail(exc.code) from exc
    except CwdServiceError as exc:
        status = {"VALIDATION_ERROR": 422, "FORBIDDEN": 403, "NOT_FOUND": 404}.get(exc.code, 409)
        raise ApiError(ErrorCode.CONFLICT, exc.message, status, {"errorCode": exc.code.lower()}) from exc
    return success(result)
