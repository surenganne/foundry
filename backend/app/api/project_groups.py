"""Project groups API. Port of src/app/api/project-groups/**/route.ts.

Legacy-pinned order: 401 -> agent permission (403) -> invalid JSON 400 -> field validation (422-style
`VALIDATION_ERROR`) -> service (403 / 404 / 409). Reads need `project:read`, writes `project:write` (users pass).
"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from app.auth.context import AgentAuthContext, AuthContext, UserAuthContext
from app.auth.dependencies import SessionDep, check_agent_permission, require_auth
from app.core.errors import ApiError
from app.core.request import js_trim, parse_json_body
from app.core.response import ErrorCode, errors, success
from app.services import project_group_members as members
from app.services import project_groups as groups
from app.services.project_access import AccessScope, Actor, is_project_member_role, is_project_visibility
from app.services.project_group_mutation import group_auth
from app.services.project_group_preview import get_group_visibility_preview

router = APIRouter(prefix="/project-groups")
AuthDep = Annotated[AuthContext, Depends(require_auth)]


def _actor(auth: AuthContext) -> Actor:
    if not isinstance(auth, UserAuthContext | AgentAuthContext):
        raise ApiError(ErrorCode.FORBIDDEN, "Authenticated company actor is required", 403)
    return group_auth(auth.company_uuid, auth)


def _require_writer(auth: AuthContext, denied: str) -> None:
    if isinstance(auth, AgentAuthContext):
        if "project:write" not in auth.permissions:
            raise ApiError(ErrorCode.FORBIDDEN, "Missing permission: project:write", 403)
    elif not isinstance(auth, UserAuthContext):
        raise ApiError(ErrorCode.FORBIDDEN, denied, 403)


async def _body(request: Request) -> dict[str, Any]:
    body = await parse_json_body(request)
    return body if isinstance(body, dict) else {}


def _text(value: Any) -> str | None:
    """`value?.trim() || null` for an optional free-text field; anything but a string is rejected by the caller."""
    return js_trim(value) or None if isinstance(value, str) else None


@router.get("")
async def list_groups(session: SessionDep, auth: AuthDep) -> JSONResponse:
    check_agent_permission(auth, "project:read")
    return success(await groups.list_project_groups(session, _actor(auth)))


@router.post("")
async def create_group(request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    _require_writer(auth, "Only users or permitted agents can create project groups")
    body = await _body(request)
    visibility = body.get("visibility")
    if "visibility" in body and not is_project_visibility(visibility):
        return errors.validation_error({"visibility": "Invalid visibility"})
    name = body.get("name")
    if not isinstance(name, str) or js_trim(name) == "":
        return errors.validation_error({"name": "Name is required"})
    description = body.get("description")
    if description is not None and not isinstance(description, str):
        return errors.validation_error({"description": "Description must be a string"})
    result = await groups.create_project_group(
        session, _actor(auth), name=js_trim(name), description=_text(description), visibility=visibility
    )
    return success(result)


@router.get("/{uuid}")
async def get_group(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    check_agent_permission(auth, "project:read")
    group = await groups.get_project_group(session, _actor(auth), uuid)
    return success(group) if group else errors.not_found("Project group")


@router.patch("/{uuid}")
async def update_group(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    _require_writer(auth, "Only users or permitted agents can update project groups")
    body = await _body(request)
    if "visibility" in body and not is_project_visibility(body["visibility"]):
        return errors.validation_error({"visibility": "Invalid visibility"})
    if "initializeAccess" in body:
        return errors.validation_error(
            {"initializeAccess": "Legacy group Admins are assigned automatically; manual initialization is unsupported"}
        )
    if "name" in body and (not isinstance(body["name"], str) or not js_trim(body["name"])):
        return errors.validation_error({"name": "Name is required"})
    changes: dict[str, Any] = {}
    if "name" in body:
        changes["name"] = js_trim(body["name"])
    description = body.get("description")
    if isinstance(description, str):  # `null?.trim()` is undefined: null leaves the description untouched
        changes["description"] = js_trim(description)
    elif description is not None:
        return errors.validation_error({"description": "Description must be a string"})
    if "visibility" in body:
        changes["visibility"] = body["visibility"]
    group = await groups.update_project_group(
        session, _actor(auth), uuid, confirmation_token=body.get("confirmationToken"), **changes
    )
    return success(group) if group else errors.not_found("Project group")


@router.delete("/{uuid}")
async def delete_group(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    _require_writer(auth, "Only users or permitted agents can delete project groups")
    values = request.query_params.getlist("deleteProjects")
    deleted = await groups.delete_project_group(session, _actor(auth), uuid, bool(values) and values[0] == "true")
    return success({"deleted": True}) if deleted else errors.not_found("Project group")


@router.get("/{uuid}/dashboard")
async def group_dashboard(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    check_agent_permission(auth, "project:read")
    dashboard = await groups.get_group_dashboard(session, _actor(auth), uuid)
    return success(dashboard) if dashboard else errors.not_found("Project group")


@router.get("/{uuid}/access-preview")
async def group_access_preview(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    check_agent_permission(auth, "project:read")
    values = request.query_params.getlist("visibility")
    visibility = values[0] if values else None
    if not is_project_visibility(visibility):
        return errors.validation_error({"visibility": "Invalid visibility"})
    actor = _actor(auth)
    assert visibility is not None
    return success(await get_group_visibility_preview(AccessScope(session, actor), uuid, visibility))


@router.get("/{uuid}/members")
async def list_members(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    check_agent_permission(auth, "project:read")
    return success({"members": await members.list_group_members(session, _actor(auth), uuid)})


@router.post("/{uuid}/members")
async def add_member(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    check_agent_permission(auth, "project:write")
    body = await _body(request)
    user_uuid = body.get("userUuid")
    if not isinstance(user_uuid, str) or not user_uuid or not is_project_member_role(body.get("role")):
        return errors.validation_error({"member": "User UUID and valid role required"})
    return success(await members.add_group_member(session, _actor(auth), uuid, user_uuid, body["role"]))


@router.patch("/{uuid}/members/{user_uuid}")
async def update_member(
    uuid: str, user_uuid: str, request: Request, session: SessionDep, auth: AuthDep
) -> JSONResponse:
    check_agent_permission(auth, "project:write")
    body = await _body(request)
    if not is_project_member_role(body.get("role")):
        return errors.validation_error({"role": "Invalid role"})
    return success(await members.update_group_member(session, _actor(auth), uuid, user_uuid, body["role"]))


@router.delete("/{uuid}/members/{user_uuid}")
async def remove_member(uuid: str, user_uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    check_agent_permission(auth, "project:write")
    return success(await members.remove_group_member(session, _actor(auth), uuid, user_uuid))
