"""Projects API (core). Port of src/app/api/projects/route.ts, [uuid]/route.ts, members, access-preview and group.

Legacy-pinned order: 401 -> agent permission (403) -> operation access (404/403, where the route checks it before
reading the body) -> invalid JSON 400 -> field validation (422) -> service. Not ported yet (later slices):
agent-cwd-options, agent-cwds, available, resource-graph, tasks, team.
"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from app.auth.context import AgentAuthContext, AuthContext, UserAuthContext
from app.auth.dependencies import SessionDep, check_agent_permission, require_auth
from app.core.errors import ApiError
from app.core.request import js_trim, parse_json_body, parse_pagination
from app.core.response import ErrorCode, errors, paginated, success
from app.services import idea_status, ideas, projects
from app.services import project_activity as activity
from app.services import project_groups as groups
from app.services import project_members as members
from app.services.activity import _js_truthy
from app.services.project_access import (
    AccessScope,
    Actor,
    ProjectNotFoundError,
    is_project_member_role,
    is_project_visibility,
    membership_principal,
    require_entity_access,
    require_project_access,
    require_project_operation,
)
from app.services.project_agent_cwd import CwdServiceError, resolve_validated_preference
from app.services.project_group_mutation import group_auth
from app.services.project_group_preview import get_project_group_move_preview
from app.services.project_visibility_preview import get_project_visibility_preview

router = APIRouter(prefix="/projects")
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


@router.get("")
async def list_projects(request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    check_agent_permission(auth, "project:read")
    page, page_size = parse_pagination(request)
    data, total = await projects.list_projects(session, _actor(auth), page, page_size)
    return paginated(data, page, page_size, total)


@router.post("")
async def create_project(request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    _require_writer(auth, "Only users or permitted agents can create projects")
    actor = _actor(auth)
    body = await _body(request)
    if "visibility" in body and not is_project_visibility(body["visibility"]):
        return errors.validation_error({"visibility": "Must be 'public' or 'private'"})
    creator = membership_principal(actor)
    if body.get("visibility") == "private" and not creator:
        return errors.bad_request("An agent without an owner cannot create a private project")
    name = body.get("name")
    if not isinstance(name, str) or js_trim(name) == "":
        return errors.validation_error({"name": "Name is required"})
    description = body.get("description")
    if description is not None and not isinstance(description, str):
        return errors.validation_error({"description": "Description must be a string"})
    group_uuid = body.get("groupUuid") or None
    if group_uuid is not None and not isinstance(group_uuid, str):
        return errors.validation_error({"groupUuid": "Group UUID must be a string"})
    drafts = body.get("agentCwds") if body.get("agentCwds") is not None else []
    if (
        not isinstance(drafts, list)
        or any(
            not isinstance(d, dict)
            or not isinstance(d.get("agentUuid"), str)
            or not d["agentUuid"]
            or not isinstance(d.get("validationRequestUuid"), str)
            or not d["validationRequestUuid"]
            for d in drafts
        )
        or len({d["agentUuid"] for d in drafts}) != len(drafts)
    ):
        return errors.validation_error({"agentCwds": "Invalid or duplicate Agent cwd selection"})
    targets: list[dict[str, str]] = []
    for d in drafts:
        try:
            targets.append(
                await resolve_validated_preference(
                    session, actor.company_uuid, actor.actor_uuid, d["agentUuid"], d["validationRequestUuid"]
                )
            )
        except CwdServiceError as e:
            details = {"agentUuid": e.agent_uuid} if e.agent_uuid else None
            raise ApiError(ErrorCode.CONFLICT, e.message, 409, details) from None
    created = await projects.create_project(
        session,
        actor,
        name=js_trim(name),
        description=(js_trim(description) or None) if isinstance(description, str) else None,
        group_uuid=group_uuid,
        visibility=body.get("visibility"),
        created_by_uuid=creator,
        cwd_targets=targets,
    )
    return success(created)


@router.get("/{uuid}")
async def get_project(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    check_agent_permission(auth, "project:read")
    actor = _actor(auth)
    project, level = await require_project_access(AccessScope(session, actor), uuid, "viewer")
    counts = await projects.get_project_counts(session, actor.company_uuid, uuid)
    if counts is None:
        return errors.not_found("Project")
    return success({**projects.project_summary(project), "accessLevel": level, "counts": counts})


@router.patch("/{uuid}")
async def update_project(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    _require_writer(auth, "Only users or permitted agents can update projects")
    actor = _actor(auth)
    body = await _body(request)
    data: dict[str, Any] = {}
    if "name" in body:
        if not isinstance(body["name"], str) or js_trim(body["name"]) == "":
            return errors.validation_error({"name": "Name cannot be empty"})
        data["name"] = js_trim(body["name"])
    if "description" in body:
        raw = body["description"]
        if raw is not None and not isinstance(raw, str):
            return errors.validation_error({"description": "Description must be a string"})
        data["description"] = (js_trim(raw) or None) if isinstance(raw, str) else None
    if "visibility" in body and not is_project_visibility(body["visibility"]):
        return errors.validation_error({"visibility": "Visibility must be public or private"})
    scope = AccessScope(session, actor)
    current, _ = await require_project_access(scope, uuid, "viewer")
    change = (
        body["visibility"]
        if "visibility" in body and (body["visibility"] != current.visibility or "confirmationToken" in body)
        else None
    )
    await require_project_operation(scope, uuid, "manage_project" if change is None else "change_visibility")
    visibility = current.visibility
    if change is None:
        project = await projects.update_project(session, actor, uuid, data)
        if project is None:
            return errors.not_found("Project")
    else:
        result = await members.set_visibility(
            session, actor, uuid, change, body.get("confirmationToken", members.UNSET), data
        )
        visibility = result["visibility"]
        project = await projects.get_project_row(session, actor.company_uuid, uuid) or current
    summary = projects.project_summary(project)
    return success(
        {
            "uuid": summary["uuid"],
            "name": summary["name"],
            "description": summary["description"],
            "visibility": visibility,
            "createdAt": summary["createdAt"],
            "updatedAt": summary["updatedAt"],
        }
    )


@router.delete("/{uuid}")
async def delete_project(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    _require_writer(auth, "Only users or permitted agents can delete projects")
    actor = _actor(auth)
    await require_project_operation(AccessScope(session, actor), uuid, "manage_project")
    if not await projects.delete_project(session, actor, uuid):
        return errors.not_found("Project")
    return success({"deleted": True})


@router.get("/{uuid}/access-preview")
async def access_preview(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    check_agent_permission(auth, "project:read")
    values = request.query_params.getlist("visibility")
    visibility = values[0] if values else None
    if visibility is None or not is_project_visibility(visibility):
        return errors.validation_error({"visibility": "Visibility must be public or private"})
    scope = AccessScope(session, _actor(auth))
    await require_project_operation(scope, uuid, "change_visibility")
    return success(await get_project_visibility_preview(scope, uuid, visibility))


@router.patch("/{uuid}/group")
async def move_to_group(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    _require_writer(auth, "Only users or permitted agents can move projects between groups")
    actor = _actor(auth)
    await require_project_operation(AccessScope(session, actor), uuid, "manage_project")
    body = await _body(request)
    target = body.get("groupUuid", False)  # a missing key is invalid, like in legacy (undefined !== null)
    if target is not None and (not isinstance(target, str) or not target):
        return errors.validation_error({"groupUuid": "A group UUID or null is required"})
    result = await groups.move_project_to_group(
        session, actor, uuid, target, body.get("confirmationToken", groups.UNSET)
    )
    return success(result)


@router.get("/{uuid}/group/preview")
async def group_move_preview(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    check_agent_permission(auth, "project:read")
    values = request.query_params.getlist("groupUuid")
    value = values[0] if values else None
    target = None if not value or value == "null" else value
    return success(await get_project_group_move_preview(AccessScope(session, _actor(auth)), uuid, target))


@router.get("/{uuid}/members")
async def list_members(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    check_agent_permission(auth, "project:read")
    return success({"members": await members.list_members(session, _actor(auth), uuid)})


@router.post("/{uuid}/members")
async def add_member(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    _require_writer(auth, "Only users or permitted agents can manage project members")
    actor = _actor(auth)
    body = await _body(request)
    field_errors: dict[str, str] = {}
    user_uuid = body.get("userUuid")
    if not isinstance(user_uuid, str) or js_trim(user_uuid) == "":
        field_errors["userUuid"] = "userUuid is required"
    if not is_project_member_role(body.get("role")):
        field_errors["role"] = "Role must be viewer, editor, or admin"
    if field_errors:
        return errors.validation_error(field_errors)
    member = await members.add_member(session, actor, uuid, js_trim(str(user_uuid)), body["role"])
    return success({"uuid": member["uuid"], "userUuid": member["userUuid"], "role": member["role"]})


@router.patch("/{uuid}/members/{user_uuid}")
async def update_member(
    uuid: str, user_uuid: str, request: Request, session: SessionDep, auth: AuthDep
) -> JSONResponse:
    _require_writer(auth, "Only users or permitted agents can manage project members")
    actor = _actor(auth)
    body = await _body(request)
    if not is_project_member_role(body.get("role")):
        return errors.validation_error({"role": "Role must be viewer, editor, or admin"})
    member = await members.update_member_role(session, actor, uuid, user_uuid, body["role"])
    return success({"uuid": member["uuid"], "userUuid": member["userUuid"], "role": member["role"]})


@router.delete("/{uuid}/members/{user_uuid}")
async def remove_member(uuid: str, user_uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    _require_writer(auth, "Only users or permitted agents can manage project members")
    removed = await members.remove_member(session, _actor(auth), uuid, user_uuid)
    return success({"uuid": removed["uuid"], "userUuid": removed["userUuid"], "removed": True})


@router.get("/{uuid}/activity")
async def project_activity(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    check_agent_permission(auth, "project:read")
    actor = _actor(auth)
    page, page_size = parse_pagination(request)
    project, _ = await require_project_access(AccessScope(session, actor), uuid, "viewer")
    data, total = await activity.activity_stream(
        session, actor.company_uuid, project.uuid, (page - 1) * page_size, page_size
    )
    return paginated(data, page, page_size, total)


@router.get("/{uuid}/stats")
async def project_stats(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    check_agent_permission(auth, "project:read")
    actor = _actor(auth)
    await require_project_access(AccessScope(session, actor), uuid, "viewer")
    stats = await activity.get_project_stats(session, actor.company_uuid, uuid)
    recent = await activity.recent_activities_with_names(session, actor.company_uuid, uuid, 5)
    return success({"stats": stats, "recentActivities": recent})


@router.post("/{uuid}/ideas")
async def create_idea(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    _require_idea_writer(auth)
    actor = _actor(auth)
    scope = AccessScope(session, actor)
    await require_project_access(scope, uuid, "editor")
    body = await _body(request)
    title = body.get("title")
    if not _js_truthy(title):
        return errors.validation_error({"title": "Title is required"})
    if not isinstance(title, str):
        return errors.validation_error({"title": "Title must be a string"})
    if js_trim(title) == "":
        return errors.validation_error({"title": "Title is required"})
    content = body.get("content")
    if content is not None and not isinstance(content, str):
        return errors.validation_error({"content": "Content must be a string"})
    parent_uuid = body.get("parentUuid")
    if parent_uuid is not None and not isinstance(parent_uuid, str):
        return errors.validation_error({"parentUuid": "parentUuid must be a string or null"})
    is_container = body.get("isContainer")
    if is_container is not None and not isinstance(is_container, bool):
        return errors.validation_error({"isContainer": "isContainer must be a boolean"})
    if parent_uuid:
        try:
            await require_entity_access(scope, "idea", parent_uuid, "viewer")
        except ProjectNotFoundError:
            return errors.bad_request("Parent idea not found")
    idea = await ideas.create_idea(
        session,
        company_uuid=actor.company_uuid,
        project_uuid=uuid,
        title=js_trim(title),
        content=(js_trim(content) or None) if content is not None else None,
        attachments=body.get("attachments"),
        created_by_uuid=actor.actor_uuid,
        parent_uuid=parent_uuid or None,
        is_container=is_container,
    )
    return success(idea)


def _require_idea_writer(auth: AuthContext) -> None:
    if isinstance(auth, AgentAuthContext):
        if "idea:write" not in auth.permissions:
            raise ApiError(ErrorCode.FORBIDDEN, "Missing permission: idea:write", 403)
    elif not isinstance(auth, UserAuthContext):
        raise ApiError(ErrorCode.FORBIDDEN, "Only users or permitted agents can create ideas", 403)


@router.get("/{uuid}/ideas")
async def list_ideas(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    check_agent_permission(auth, "idea:read")
    actor = _actor(auth)
    page, page_size = parse_pagination(request)
    status = request.query_params.get("status") or None
    await require_project_access(AccessScope(session, actor), uuid, "viewer")
    data, total = await ideas.list_ideas(session, actor.company_uuid, uuid, (page - 1) * page_size, page_size, status)
    return paginated(data, page, page_size, total)


@router.get("/{uuid}/ideas/tracker")
async def idea_tracker(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    check_agent_permission(auth, "idea:read")
    actor = _actor(auth)
    await require_project_access(AccessScope(session, actor), uuid, "viewer")
    return success(await idea_status.get_tracker_groups(session, actor.company_uuid, uuid))
