"""Agent working-directory preference routes. Port of src/app/api/projects/agent-cwd-options/route.ts and
src/app/api/projects/[uuid]/agent-cwds/route.ts. Caller: app/main.py (registered before the projects router so the
literal /projects/agent-cwd-options is never read as a project uuid). Users only; the saved path must come from a fresh
successful daemon "validate" request (the daemon side lands with slice 6b).
"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from app.auth.context import AuthContext, UserAuthContext
from app.auth.dependencies import SessionDep, require_auth
from app.core.request import js_trim, parse_json_body
from app.core.response import errors, success
from app.services import project_agent_cwd as cwd_service
from app.services import projects
from app.services.project_access import AccessScope, require_project_access, require_project_operation
from app.services.project_agent_cwd import CwdServiceError
from app.services.project_group_mutation import group_auth

router = APIRouter()
AuthDep = Annotated[AuthContext, Depends(require_auth)]


def cwd_error(error: CwdServiceError) -> JSONResponse:
    if error.code == "NOT_FOUND":
        return errors.not_found()
    status = 422 if error.code == "VALIDATION_ERROR" else 403 if error.code == "FORBIDDEN" else 409
    return JSONResponse({"success": False, "error": {"code": error.code, "message": error.message}}, status_code=status)


def _js_type(value: Any) -> str:
    """The word zod v4 prints for the received value."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int | float):
        return "number"
    return "array" if isinstance(value, list) else "string" if isinstance(value, str) else "object"


def _user(auth: AuthContext) -> UserAuthContext | None:
    return auth if isinstance(auth, UserAuthContext) else None


async def _body(request: Request, fields: tuple[str, ...]) -> dict[str, str] | JSONResponse:
    """zod `z.object({field: z.string().min(1)})`: bad JSON or a missing/blank field is a 422."""
    try:
        raw: Any = await request.json()
    except ValueError:
        raw = None
    if not isinstance(raw, dict):
        return errors.validation_error(
            {"formErrors": [f"Invalid input: expected object, received {_js_type(raw)}"], "fieldErrors": {}}
        )
    problems: dict[str, list[str]] = {}
    for f in fields:
        value = raw.get(f)
        if not isinstance(value, str):
            received = "undefined" if f not in raw else _js_type(value)
            problems[f] = [f"Invalid input: expected string, received {received}"]
        elif not value:
            problems[f] = ["Too small: expected string to have >=1 characters"]
    if problems:
        return errors.validation_error({"formErrors": [], "fieldErrors": problems})
    return {f: raw[f] for f in fields}


@router.get("/projects/agent-cwd-options")
async def agent_cwd_options(session: SessionDep, auth: AuthDep) -> JSONResponse:
    user = _user(auth)
    if user is None:
        return errors.forbidden("User session required")
    return success(
        {"agents": await cwd_service.list_available_agent_cwd_options(session, user.company_uuid, user.actor_uuid)}
    )


@router.get("/projects/{uuid}/agent-cwds")
async def list_agent_cwds(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    user = _user(auth)
    if user is None:
        return errors.forbidden("User session required")
    await require_project_access(AccessScope(session, group_auth(user.company_uuid, user)), uuid, "viewer")
    try:
        agents = await cwd_service.list_project_agent_cwd_preferences(session, user.company_uuid, user.actor_uuid, uuid)
    except CwdServiceError as e:
        return cwd_error(e)
    return success({"agents": agents})


@router.put("/projects/{uuid}/agent-cwds")
async def save_agent_cwd(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    user = _user(auth)
    if user is None:
        return errors.forbidden("User session required")
    parsed = await _body(request, ("agentUuid", "validationRequestUuid"))
    if isinstance(parsed, JSONResponse):
        return parsed
    await require_project_access(AccessScope(session, group_auth(user.company_uuid, user)), uuid, "editor")
    try:
        preference = await cwd_service.save_project_agent_cwd_preference(
            session, user.company_uuid, user.actor_uuid, uuid, parsed["agentUuid"], parsed["validationRequestUuid"]
        )
    except CwdServiceError as e:
        return cwd_error(e)
    return success({"preference": preference})


@router.delete("/projects/{uuid}/agent-cwds")
async def clear_agent_cwd(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    user = _user(auth)
    if user is None:
        return errors.forbidden("User session required")
    parsed = await _body(request, ("agentUuid",))
    if isinstance(parsed, JSONResponse):
        return parsed
    await require_project_access(AccessScope(session, group_auth(user.company_uuid, user)), uuid, "editor")
    try:
        await cwd_service.clear_project_agent_cwd_preference(
            session, user.company_uuid, user.actor_uuid, uuid, parsed["agentUuid"]
        )
    except CwdServiceError as e:
        return cwd_error(e)
    return success({"cleared": True})


def _cwd_mutations(raw: Any) -> tuple[list[dict[str, str]], list[str]] | None:
    """`{upserts: [{agentUuid, validationRequestUuid}], clears: [agentUuid]}`; None when malformed or duplicated."""
    if not isinstance(raw, dict):
        return None
    upserts, clears = raw.get("upserts", []), raw.get("clears", [])
    if not isinstance(upserts, list) or not isinstance(clears, list):
        return None
    ok = all(
        isinstance(d, dict)
        and isinstance(d.get("agentUuid"), str)
        and d["agentUuid"]
        and isinstance(d.get("validationRequestUuid"), str)
        and d["validationRequestUuid"]
        for d in upserts
    )
    ids = [d["agentUuid"] for d in upserts] if ok else []
    if (
        not ok
        or len(set(ids)) != len(ids)
        or not all(isinstance(c, str) and c for c in clears)
        or set(ids) & set(clears)
    ):
        return None
    return upserts, clears


@router.put("/projects/{uuid}/settings")
async def save_project_settings(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    """updateProjectAction: name / description and the caller's agent cwd preferences, saved together or not at all.
    Cwd failures come back as `{error: {code, message, details: {agentUuid}}}` like the project-create route."""
    user = _user(auth)
    if user is None:
        return errors.forbidden("User session required")
    raw = await parse_json_body(request)
    body: dict[str, Any] = raw if isinstance(raw, dict) else {}
    data: dict[str, Any] = {}
    if "name" in body:
        if not isinstance(body["name"], str) or js_trim(body["name"]) == "":
            return errors.validation_error({"name": "Name cannot be empty"})
        data["name"] = js_trim(body["name"])
    if "description" in body:
        if body["description"] is not None and not isinstance(body["description"], str):
            return errors.validation_error({"description": "Description must be a string"})
        data["description"] = (js_trim(body["description"]) or None) if isinstance(body["description"], str) else None
    mutations = _cwd_mutations(body.get("agentCwds", {"upserts": [], "clears": []}))
    if mutations is None:
        return errors.validation_error({"agentCwds": "Invalid or duplicate Agent cwd selection"})
    drafts, clears = mutations
    scope = AccessScope(session, group_auth(user.company_uuid, user))
    await require_project_operation(scope, uuid, "manage_project")
    targets: list[dict[str, str]] = []
    try:
        for d in drafts:
            targets.append(
                await cwd_service.resolve_validated_preference(
                    session, user.company_uuid, user.actor_uuid, d["agentUuid"], d["validationRequestUuid"]
                )
            )
    except CwdServiceError as e:
        response = cwd_error(e)
        if e.agent_uuid and e.code != "NOT_FOUND":
            response = JSONResponse(
                {
                    "success": False,
                    "error": {"code": e.code, "message": e.message, "details": {"agentUuid": e.agent_uuid}},
                },
                status_code=response.status_code,
            )
        return response
    project = await projects.update_project_with_agent_cwds(session, user, uuid, data, targets, clears)
    if project is None:
        return errors.not_found("Project")
    return success(projects.project_summary(project))
