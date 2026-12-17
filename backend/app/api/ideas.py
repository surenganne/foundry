"""Ideas API: detail / update / delete / claim / release / set parent. Port of src/app/api/ideas/[uuid]/*.

Elaboration routes are new (legacy used server actions). Wake-preview and conversational creation too. The list and
tracker live in api/projects.py. Legacy-pinned order: 401 -> agent permission -> entity access -> body.
"""

import re
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.daemon_sessions import _instruction_failure, _non_empty, _zod_bool, _zod_string
from app.auth.context import AgentAuthContext, AuthContext, UserAuthContext
from app.auth.dependencies import SessionDep, check_agent_permission, require_auth
from app.auth.permissions import compute_effective_permissions
from app.core.errors import ApiError
from app.core.request import js_trim, parse_json_body
from app.core.response import ErrorCode, errors, success
from app.models.schema import Agent
from app.services import (
    daemon_instruction,
    documents,
    elaboration,
    idea_move,
    ideas,
    proposals,
    stage_advance,
    wake_preview,
)
from app.services.actor_identity import is_assignment_owned_by_actor
from app.services.project_access import (
    AccessScope,
    ProjectNotFoundError,
    require_entity_access,
    require_project_access,
)
from app.services.project_agent_cwd import CwdServiceError, resolve_temporary_runtime_cwd
from app.services.project_group_mutation import group_auth

_UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.IGNORECASE)
router = APIRouter(prefix="/ideas")
AuthDep = Annotated[AuthContext, Depends(require_auth)]


def company_actor(auth: AuthContext) -> UserAuthContext | AgentAuthContext:
    if not isinstance(auth, UserAuthContext | AgentAuthContext):
        raise ApiError(ErrorCode.FORBIDDEN, "Authenticated company actor is required", 403)
    return auth


async def body_dict(request: Request) -> dict[str, Any]:
    body = await parse_json_body(request)
    return body if isinstance(body, dict) else {}


def actor_pair(auth: UserAuthContext | AgentAuthContext) -> tuple[str, str]:
    return ("agent" if isinstance(auth, AgentAuthContext) else "user", auth.actor_uuid)


@router.get("/{uuid}")
async def get_idea(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    check_agent_permission(auth, "idea:read")
    actor = company_actor(auth)
    await require_entity_access(AccessScope(session, group_auth(actor.company_uuid, actor)), "idea", uuid, "viewer")
    idea = await ideas.get_idea(session, actor.company_uuid, uuid)
    return success(idea) if idea else errors.not_found("Idea")


@router.get("/{uuid}/with-status")
async def get_idea_with_status(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    """Idea detail plus derivedStatus / badgeHint (the dashboard idea panel; REST detail has no derived status)."""
    check_agent_permission(auth, "idea:read")
    actor = company_actor(auth)
    await require_entity_access(AccessScope(session, group_auth(actor.company_uuid, actor)), "idea", uuid, "viewer")
    idea = await ideas.get_idea_with_derived_status(session, actor.company_uuid, uuid)
    return success(idea) if idea else errors.not_found("Idea")


@router.patch("/{uuid}")
async def update_idea(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    check_agent_permission(auth, "idea:write")
    actor = company_actor(auth)
    scope = AccessScope(session, group_auth(actor.company_uuid, actor))
    await require_entity_access(scope, "idea", uuid, "editor")
    idea = await ideas.get_idea_row(session, actor.company_uuid, uuid)
    if idea is None:
        return errors.not_found("Idea")
    body = await body_dict(request)
    data: dict[str, Any] = {}
    if "title" in body:
        if not isinstance(body["title"], str):
            return errors.validation_error({"title": "Title must be a string"})
        if js_trim(body["title"]) == "":
            return errors.validation_error({"title": "Title cannot be empty"})
        data["title"] = js_trim(body["title"])
    if "content" in body:
        if not isinstance(body["content"], str):
            return errors.validation_error({"content": "Content must be a string"})
        data["content"] = js_trim(body["content"]) or None
    if "status" in body:
        status = body["status"]
        if not isinstance(status, str):
            return errors.validation_error({"status": "Status must be a string"})
        if not ideas.is_valid_idea_status_transition(idea.status, status):
            return errors.invalid_status_transition(idea.status, status)
        if not isinstance(actor, UserAuthContext) and not await is_assignment_owned_by_actor(
            session, actor, idea.assigneeType, idea.assigneeUuid
        ):
            return errors.permission_denied("Only assignee can update status")
        data["status"] = status
    if "isContainer" in body:
        if not isinstance(body["isContainer"], bool):
            return errors.validation_error({"isContainer": "isContainer must be a boolean"})
        data["isContainer"] = body["isContainer"]
    return success(await ideas.update_idea(session, actor.company_uuid, idea.uuid, data, actor_pair(actor)))


@router.delete("/{uuid}")
async def delete_idea(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    if not isinstance(auth, UserAuthContext):
        return errors.forbidden("Only users can delete ideas")
    scope = AccessScope(session, group_auth(auth.company_uuid, auth))
    await require_entity_access(scope, "idea", uuid, "editor")
    idea = await ideas.get_idea_row(session, auth.company_uuid, uuid)
    if idea is None:
        return errors.not_found("Idea")
    await ideas.delete_idea(session, auth.company_uuid, idea.uuid)
    return success({"deleted": True})


@router.post("/{uuid}/claim")
async def claim_idea(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    actor = company_actor(auth)
    await require_entity_access(AccessScope(session, group_auth(actor.company_uuid, actor)), "idea", uuid, "editor")
    idea = await ideas.get_idea_row(session, actor.company_uuid, uuid)
    if idea is None:
        return errors.not_found("Idea")
    assigned_by: tuple[str, str] | None = None
    instance_uuid: str | None = None
    if isinstance(actor, AgentAuthContext):
        if "idea:write" not in actor.permissions:
            return errors.forbidden("Missing permission: idea:write")
        assignee = ("agent", actor.actor_uuid)
    else:
        body = await body_dict(request)
        agent_uuid = body.get("agentUuid")
        if agent_uuid and not isinstance(agent_uuid, str):
            return errors.validation_error({"agentUuid": "agentUuid must be a string"})
        raw_instance = body.get("instanceUuid")
        if raw_instance is not None and not isinstance(raw_instance, str):
            return errors.validation_error({"instanceUuid": "instanceUuid must be a string or null"})
        if agent_uuid:
            row = (
                await session.execute(
                    select(Agent.uuid, Agent.roles, Agent.permissions).where(
                        Agent.uuid == agent_uuid, Agent.companyUuid == actor.company_uuid
                    )
                )
            ).first()
            if row is None:
                return errors.not_found("Agent")
            if "idea:write" not in compute_effective_permissions(row.roles, row.permissions):
                return errors.forbidden("Selected agent does not have idea:write permission")
            assignee = ("agent", row.uuid)
            instance_uuid = raw_instance
        else:
            assignee = ("user", actor.actor_uuid)
        assigned_by = ("user", actor.actor_uuid)
    return success(
        await ideas.claim_idea(
            session,
            company_uuid=actor.company_uuid,
            idea_uuid=idea.uuid,
            assignee_type=assignee[0],
            assignee_uuid=assignee[1],
            assigned_by_type=assigned_by[0] if assigned_by else None,
            assigned_by_uuid=assigned_by[1] if assigned_by else None,
            instance_uuid=instance_uuid,
        )
    )


@router.post("/{uuid}/release")
async def release_idea(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    check_agent_permission(auth, "idea:write")
    actor = company_actor(auth)
    await require_entity_access(AccessScope(session, group_auth(actor.company_uuid, actor)), "idea", uuid, "editor")
    idea = await ideas.get_idea_row(session, actor.company_uuid, uuid)
    if idea is None:
        return errors.not_found("Idea")
    if not isinstance(actor, UserAuthContext) and not await is_assignment_owned_by_actor(
        session, actor, idea.assigneeType, idea.assigneeUuid
    ):
        return errors.permission_denied("Only assignee can release this idea")
    return success(await ideas.release_idea(session, actor.company_uuid, idea.uuid))


@router.patch("/{uuid}/parent")
async def set_parent(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    check_agent_permission(auth, "idea:write")
    actor = company_actor(auth)
    body = await body_dict(request)
    if "parentUuid" not in body:
        return errors.bad_request("parentUuid is required (use null to detach)")
    parent_uuid = body["parentUuid"]
    if parent_uuid is not None and not isinstance(parent_uuid, str):
        return errors.validation_error({"parentUuid": "parentUuid must be a string or null"})
    scope = AccessScope(session, group_auth(actor.company_uuid, actor))
    try:
        await require_entity_access(scope, "idea", uuid, "editor")
    except ProjectNotFoundError:
        return errors.bad_request("Idea not found")
    if parent_uuid:
        try:
            await require_entity_access(scope, "idea", parent_uuid, "editor")
        except ProjectNotFoundError:
            return errors.bad_request("Parent idea not found")
    return success(
        await ideas.set_idea_parent(session, actor.company_uuid, uuid, parent_uuid or None, actor_pair(actor))
    )


async def _require_target(scope: AccessScope, target_uuid: str, minimum: Any) -> None:
    try:
        await require_project_access(scope, target_uuid, minimum)
    except ProjectNotFoundError:
        raise ApiError(ErrorCode.NOT_FOUND, "Target project not found", 404) from None


@router.patch("/{uuid}/move")
async def move_idea(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    check_agent_permission(auth, "idea:write")
    actor = company_actor(auth)
    body = await body_dict(request)
    target = body.get("targetProjectUuid")
    if not target:
        return errors.bad_request("targetProjectUuid is required")
    if not isinstance(target, str):  # legacy 500s here; a 422 is deliberate (B-31)
        return errors.validation_error({"targetProjectUuid": "targetProjectUuid must be a string"})
    scope = AccessScope(session, group_auth(actor.company_uuid, actor))
    await require_entity_access(scope, "idea", uuid, "editor")
    await _require_target(scope, target, "editor")
    return success(await idea_move.move_idea(session, actor.company_uuid, uuid, target, actor_pair(actor)))


@router.get("/{uuid}/move/preview")
async def move_idea_preview(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    check_agent_permission(auth, "idea:write")
    actor = company_actor(auth)
    target = request.query_params.get("targetProjectUuid")
    if not target:
        return errors.bad_request("targetProjectUuid is required")
    if not _UUID_RE.match(target):
        return errors.bad_request("targetProjectUuid must be a valid UUID")
    scope = AccessScope(session, group_auth(actor.company_uuid, actor))
    await require_entity_access(scope, "idea", uuid, "viewer")
    idea = await ideas.get_idea_row(session, actor.company_uuid, uuid)
    if idea is None:
        return errors.not_found("Idea")
    if idea.projectUuid == target:
        return errors.bad_request("Idea is already in the target project")
    await _require_target(scope, target, "viewer")
    return success(await idea_move.move_idea_preview(session, actor.company_uuid, uuid, target))


@router.get("/{uuid}/proposals")
async def idea_proposals(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    """Proposals whose inputs include this idea, newest first (idea panel)."""
    check_agent_permission(auth, "proposal:read")
    actor = company_actor(auth)
    project_uuid, _ = await require_entity_access(
        AccessScope(session, group_auth(actor.company_uuid, actor)), "idea", uuid, "viewer"
    )
    return success(await proposals.get_proposals_by_idea_uuid(session, actor.company_uuid, project_uuid, uuid))


@router.get("/{uuid}/reports")
async def idea_reports(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    """`report` documents across the idea's approved proposals, newest first."""
    check_agent_permission(auth, "document:read")
    actor = company_actor(auth)
    project_uuid, _ = await require_entity_access(
        AccessScope(session, group_auth(actor.company_uuid, actor)), "idea", uuid, "viewer"
    )
    found = await proposals.get_proposals_by_idea_uuid(session, actor.company_uuid, project_uuid, uuid)
    approved = [p["uuid"] for p in found if p["status"] == "approved"]
    return success(await documents.list_documents_by_proposal_uuids(session, actor.company_uuid, approved, "report"))


@router.get("/{uuid}/elaboration")
async def get_elaboration(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    check_agent_permission(auth, "idea:read")
    actor = company_actor(auth)
    await require_entity_access(AccessScope(session, group_auth(actor.company_uuid, actor)), "idea", uuid, "viewer")
    return success(await elaboration.get_elaboration(session, actor.company_uuid, uuid))


@router.post("/{uuid}/elaboration/answers")
async def answer_elaboration(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    check_agent_permission(auth, "idea:write")
    actor = company_actor(auth)
    await require_entity_access(AccessScope(session, group_auth(actor.company_uuid, actor)), "idea", uuid, "editor")
    body = await body_dict(request)
    answers, round_uuid = body.get("answers"), body.get("roundUuid")
    if not isinstance(answers, list) or not all(isinstance(a, dict) for a in answers):
        return errors.validation_error({"answers": "answers must be an array of objects"})
    if round_uuid is not None and not isinstance(round_uuid, str):
        return errors.validation_error({"roundUuid": "roundUuid must be a string"})
    kind, actor_uuid = actor_pair(actor)
    return success(
        await elaboration.answer_elaboration(
            session,
            company_uuid=actor.company_uuid,
            idea_uuid=uuid,
            round_uuid=round_uuid,
            actor_uuid=actor_uuid,
            actor_type=kind,
            answers=answers,
        )
    )


@router.post("/{uuid}/elaboration/skip")
async def skip_elaboration(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    check_agent_permission(auth, "idea:write")
    actor = company_actor(auth)
    await require_entity_access(AccessScope(session, group_auth(actor.company_uuid, actor)), "idea", uuid, "editor")
    reason = (await body_dict(request)).get("reason")
    if not isinstance(reason, str):
        return errors.validation_error({"reason": "reason must be a string"})
    kind, actor_uuid = actor_pair(actor)
    await elaboration.skip_elaboration(
        session,
        company_uuid=actor.company_uuid,
        idea_uuid=uuid,
        actor_uuid=actor_uuid,
        actor_type=kind,
        reason=reason,
        actor_is_idea_admin=isinstance(actor, AgentAuthContext) and "idea:admin" in actor.permissions,
    )
    return success({"skipped": True})


_STAGE_STATUS = {"NOT_HUMAN": 403, "IDEA_NOT_FOUND": 404}


async def _stage_advance(
    uuid: str,
    request: Request,
    session: AsyncSession,
    auth: AuthContext,
    definition: stage_advance.StageDefinition,
    *,
    with_temporary: bool,
) -> None:
    """Shared body of the human stage-advance routes (replaces the Next.js server actions)."""
    if not isinstance(auth, UserAuthContext):
        raise ApiError(
            ErrorCode.FORBIDDEN, "Only users can perform a stage-advance action", 403, {"errorCode": "not_human"}
        )
    scope = AccessScope(session, group_auth(auth.company_uuid, auth))
    await require_entity_access(scope, "idea", uuid, "editor")
    temporary: dict[str, str] | None = None
    if with_temporary:
        # the body is optional: a bare POST (no temporary cwd target) is the common case
        raw = (await body_dict(request)).get("temporary") if await request.body() else None
        if raw is not None:
            if not (
                isinstance(raw, dict)
                and isinstance(raw.get("agentUuid"), str)
                and isinstance(raw.get("validationRequestUuid"), str)
            ):
                raise ApiError(
                    ErrorCode.VALIDATION_ERROR, "temporary must carry agentUuid and validationRequestUuid", 422
                )
            try:
                temporary = await resolve_temporary_runtime_cwd(
                    session, auth.company_uuid, auth.actor_uuid, raw["agentUuid"], raw["validationRequestUuid"]
                )
            except CwdServiceError as exc:
                status = {"VALIDATION_ERROR": 422, "FORBIDDEN": 403, "NOT_FOUND": 404}.get(exc.code, 409)
                raise ApiError(ErrorCode.CONFLICT, exc.message, status, {"errorCode": exc.code.lower()}) from exc
    try:
        await stage_advance.execute_stage_advance(
            session, definition, company=auth.company_uuid, idea_uuid=uuid, actor_uuid=auth.actor_uuid,
            actor_type="user", temporary_cwd=temporary,
        )  # fmt: skip
    except stage_advance.StageAdvanceError as exc:
        status = _STAGE_STATUS.get(exc.code, 409)
        code = {403: ErrorCode.FORBIDDEN, 404: ErrorCode.NOT_FOUND}.get(status, ErrorCode.CONFLICT)
        raise ApiError(code, exc.message, status, {"errorCode": exc.error_code}) from exc


@router.post("/{uuid}/verify-elaboration")
async def verify_elaboration(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    await _stage_advance(uuid, request, session, auth, stage_advance.VERIFY_ELABORATION, with_temporary=False)
    company = company_actor(auth).company_uuid
    return success(await elaboration.get_elaboration(session, company, uuid))


@router.post("/{uuid}/start-development")
async def start_development(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    await _stage_advance(uuid, request, session, auth, stage_advance.START_DEVELOPMENT, with_temporary=True)
    return success({"started": True})


@router.post("/{uuid}/request-yolo")
async def request_yolo(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    await _stage_advance(uuid, request, session, auth, stage_advance.YOLO_REQUESTED, with_temporary=True)
    return success({"requested": True})


@router.get("/{uuid}/wake-preview")
async def get_wake_preview(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    if not isinstance(auth, UserAuthContext | AgentAuthContext):
        return errors.forbidden("Only users can preview the wake target")  # super admin has no company scope
    if auth.type != "user":
        return errors.forbidden("Only users can preview the wake target")
    await require_entity_access(AccessScope(session, group_auth(auth.company_uuid, auth)), "idea", uuid, "viewer")
    preview = await wake_preview.preview_idea_wake_target(session, auth.company_uuid, uuid, auth.actor_uuid)
    if preview is None:
        return errors.not_found("Idea")
    return success(preview)


@router.post("/conversational")
async def create_conversational(request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    if not isinstance(auth, UserAuthContext | AgentAuthContext):
        return errors.unauthorized()
    raw = await parse_json_body(request)
    body: dict[str, Any] = raw if isinstance(raw, dict) else {}
    problems: dict[str, list[str]] = {}
    for field in ("projectUuid", "agentUuid", "connectionUuid"):
        _non_empty(body, field, problems)
    _zod_string(body, "descriptionText", problems, maximum=2**31)
    _zod_bool(body, "decompose", problems, optional=True)
    _zod_bool(body, "researchFirst", problems, optional=True)
    if problems:
        return errors.validation_error({"formErrors": [], "fieldErrors": problems})
    try:
        result = await daemon_instruction.create_conversational_idea_session(
            session,
            daemon_instruction.Caller(auth.type, auth.company_uuid, auth.actor_uuid),
            project_uuid=body["projectUuid"],
            agent_uuid=body["agentUuid"],
            connection_uuid=body["connectionUuid"],
            description_text=body["descriptionText"],
            mode="decompose" if body.get("decompose") else "elaborate",
            research_first=body.get("researchFirst"),
        )
    except daemon_instruction.INSTRUCTION_ERRORS as exc:
        return _instruction_failure(exc)
    return success(result)
