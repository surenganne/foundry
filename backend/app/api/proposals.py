"""Proposals API, part 1: list / create / detail / summary / validate.

Port of src/app/api/projects/[uuid]/proposals/{route,summary,[proposalUuid]/validate}.ts and proposals/[uuid]/route.ts.
Also reject and close. Not ported yet: approve and revoke. Delete, submit and draft editing have no legacy REST route
(server actions / MCP), so they are service-only until the UI integration.
Legacy-pinned order: 401 -> permission (403) -> project/entity access (404/403) -> body (400) -> validation (422).
A container idea as input is a 400 here where legacy threw a 500 (B-33); wrong-typed fields are 422 (B-29).
"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from app.auth.context import AgentAuthContext, AuthContext, UserAuthContext
from app.auth.dependencies import SessionDep, check_agent_permission, require_auth
from app.core.request import from_dashboard, js_trim, parse_json_body, parse_pagination
from app.core.response import errors, paginated, success
from app.services import proposals
from app.services.activity import ActivityParams, _js_truthy, create_activity
from app.services.project_access import (
    AccessScope,
    require_entity_access,
    require_project_access,
    require_proposal_inputs_access,
    resolve_entity_project_uuid,
)
from app.services.project_group_mutation import group_auth

router = APIRouter()
AuthDep = Annotated[AuthContext, Depends(require_auth)]


def _actor(auth: AuthContext) -> UserAuthContext | AgentAuthContext | JSONResponse:
    if not isinstance(auth, UserAuthContext | AgentAuthContext):
        return errors.forbidden("Authenticated company actor is required")
    return auth


def _scope(session: Any, actor: UserAuthContext | AgentAuthContext) -> AccessScope:
    return AccessScope(session, group_auth(actor.company_uuid, actor))


def _drafts(body: dict[str, Any], key: str) -> list[dict[str, Any]] | JSONResponse | None:
    value = body.get(key)
    if value is None:
        return None
    if not isinstance(value, list) or not all(isinstance(d, dict) for d in value):
        return errors.validation_error({key: f"{key} must be an array of objects"})
    return value


@router.get("/projects/{uuid}/proposals")
async def list_proposals(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    check_agent_permission(auth, "proposal:read")
    actor = _actor(auth)
    if isinstance(actor, JSONResponse):
        return actor
    page, page_size = parse_pagination(request)
    status = request.query_params.get("status") or None
    await require_project_access(_scope(session, actor), uuid, "viewer")
    data, total = await proposals.list_proposals(
        session, actor.company_uuid, uuid, (page - 1) * page_size, page_size, status
    )
    return paginated(data, page, page_size, total)


@router.post("/projects/{uuid}/proposals")
async def create_proposal(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    if isinstance(auth, AgentAuthContext):
        if "proposal:write" not in auth.permissions:
            return errors.forbidden("Missing permission: proposal:write")
    elif not isinstance(auth, UserAuthContext):
        return errors.forbidden("Only users or permitted agents can create proposals")
    scope = _scope(session, auth)
    await require_project_access(scope, uuid, "editor")
    raw = await parse_json_body(request)
    body: dict[str, Any] = raw if isinstance(raw, dict) else {}
    title, description = body.get("title"), body.get("description")
    input_type, input_uuids = body.get("inputType"), body.get("inputUuids")
    if not title or (isinstance(title, str) and js_trim(title) == ""):
        return errors.validation_error({"title": "Title is required"})
    if not isinstance(title, str):
        return errors.validation_error({"title": "Title must be a string"})
    if input_type not in ("idea", "document"):
        return errors.validation_error({"inputType": "Invalid input type"})
    if not isinstance(input_uuids, list) or not input_uuids:
        return errors.validation_error({"inputUuids": "Input UUIDs are required"})
    if not all(isinstance(u, str) for u in input_uuids):
        return errors.validation_error({"inputUuids": "Input UUIDs must be strings"})
    if description is not None and not isinstance(description, str):
        return errors.validation_error({"description": "Description must be a string"})
    document_drafts, task_drafts = _drafts(body, "documentDrafts"), _drafts(body, "taskDrafts")
    if isinstance(document_drafts, JSONResponse):
        return document_drafts
    if isinstance(task_drafts, JSONResponse):
        return task_drafts
    # Inputs are client-supplied references: each must be readable by the caller (hidden == missing).
    for input_uuid in input_uuids:
        await require_entity_access(scope, input_type, input_uuid, "viewer")
    if input_type == "idea" and from_dashboard(request):
        # Legacy dashboard rule (REST callers keep the legacy permissive behaviour).
        actor_type = "user" if isinstance(auth, UserAuthContext) else "agent"
        check = await proposals.check_ideas_assignee(
            session, auth.company_uuid, input_uuids, auth.actor_uuid, actor_type
        )
        if not check["valid"]:
            return errors.bad_request("You can only create proposals from ideas assigned to you")
    return success(
        await proposals.create_proposal(
            session,
            company_uuid=auth.company_uuid,
            project_uuid=uuid,
            title=js_trim(title),
            description=(js_trim(description) or None) if description is not None else None,
            input_type=input_type,
            input_uuids=input_uuids,
            document_drafts=document_drafts,
            task_drafts=task_drafts,
            created_by_uuid=auth.actor_uuid,
            created_by_type="user" if isinstance(auth, UserAuthContext) else "agent",
        )
    )


@router.get("/projects/{uuid}/proposals/summary")
async def proposal_summary(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    check_agent_permission(auth, "proposal:read")
    actor = _actor(auth)
    if isinstance(actor, JSONResponse):
        return actor
    await require_project_access(_scope(session, actor), uuid, "viewer")
    return success(await proposals.get_project_proposals(session, actor.company_uuid, uuid))


@router.get("/projects/{uuid}/proposals/{proposal_uuid}/validate")
async def validate_proposal(uuid: str, proposal_uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    check_agent_permission(auth, "proposal:read")
    actor = _actor(auth)
    if isinstance(actor, JSONResponse):
        return actor
    scope = _scope(session, actor)
    await require_project_access(scope, uuid, "viewer")
    # the proposal must belong to the path project: never validate one from elsewhere
    if await resolve_entity_project_uuid(session, actor.company_uuid, "proposal", proposal_uuid) != uuid:
        return errors.not_found("Proposal")
    # stored inputs are re-checked on every read: one hidden since creation must not leak through E5
    await require_proposal_inputs_access(scope, proposal_uuid)
    return success(await proposals.validate_proposal(session, actor.company_uuid, proposal_uuid))


@router.get("/proposals/{uuid}")
async def get_proposal(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    check_agent_permission(auth, "proposal:read")
    actor = _actor(auth)
    if isinstance(actor, JSONResponse):
        return actor
    await require_entity_access(_scope(session, actor), "proposal", uuid, "viewer")
    proposal = await proposals.get_proposal(session, actor.company_uuid, uuid)
    return success(proposal) if proposal else errors.not_found("Proposal")


@router.get("/proposals/{uuid}/materialized")
async def get_materialized(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    check_agent_permission(auth, "proposal:read")
    actor = _actor(auth)
    if isinstance(actor, JSONResponse):
        return actor
    await require_entity_access(_scope(session, actor), "proposal", uuid, "viewer")
    return success(await proposals.get_materialized_entities(session, actor.company_uuid, uuid))


_GERUND = {"reject": "rejecting", "close": "closing"}


async def _review(
    uuid: str, request: Request, session: SessionDep, auth: AuthContext, *, perm: str, denied: str, verb: str
) -> tuple[UserAuthContext | AgentAuthContext, Any, str] | JSONResponse:
    """Shared front half of reject / close: permission, editor access, pending-only, then the required note."""
    if isinstance(auth, AgentAuthContext):
        if perm not in auth.permissions:
            return errors.forbidden(f"Missing permission: {perm}")
    elif not isinstance(auth, UserAuthContext):
        return errors.forbidden(denied)
    await require_entity_access(_scope(session, auth), "proposal", uuid, "editor")
    proposal = await proposals.get_proposal_row(session, auth.company_uuid, uuid)
    if proposal is None:
        return errors.not_found("Proposal")
    if proposal.status != "pending":
        return errors.bad_request(f"Can only {verb} pending proposals")
    raw = await parse_json_body(request)
    note = raw.get("reviewNote") if isinstance(raw, dict) else None
    if not _js_truthy(note) or (isinstance(note, str) and js_trim(note) == ""):
        return errors.validation_error({"reviewNote": f"Review note is required when {_GERUND[verb]}"})
    if not isinstance(note, str):
        return errors.validation_error({"reviewNote": "reviewNote must be a string"})
    return auth, proposal, js_trim(note)


@router.post("/proposals/{uuid}/reject")
async def reject_proposal(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    got = await _review(
        uuid,
        request,
        session,
        auth,
        perm="proposal:write",
        denied="Only users or permitted agents can reject proposals",
        verb="reject",
    )
    if isinstance(got, JSONResponse):
        return got
    actor, proposal, note = got
    updated = await proposals.reject_proposal(session, actor.company_uuid, proposal.uuid, actor.actor_uuid, note)
    await create_activity(
        session,
        ActivityParams(
            actor.company_uuid,
            proposal.projectUuid,
            "proposal",
            proposal.uuid,
            actor.type,
            actor.actor_uuid,
            "rejected_to_draft",
            {"reviewNote": note},
        ),
    )
    return success(updated)


@router.post("/proposals/{uuid}/close")
async def close_proposal(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    got = await _review(
        uuid,
        request,
        session,
        auth,
        perm="proposal:admin",
        denied="Only users or admin agents can close proposals",
        verb="close",
    )
    if isinstance(got, JSONResponse):
        return got
    actor, proposal, note = got
    return success(await proposals.close_proposal(session, actor.company_uuid, proposal.uuid, actor.actor_uuid, note))


async def _approval_actor(
    uuid: str,
    request: Request,
    session: SessionDep,
    auth: AuthContext,
    *,
    perm: str,
    denied: str,
    verb: str,
    status: str,
) -> tuple[UserAuthContext | AgentAuthContext, Any, str | None] | JSONResponse:
    """Shared front half of approve / revoke: permission, editor access, status guard, optional note."""
    if isinstance(auth, AgentAuthContext):
        if perm not in auth.permissions:
            return errors.forbidden(f"Missing permission: {perm}")
    elif not isinstance(auth, UserAuthContext):
        return errors.forbidden(denied)
    await require_entity_access(_scope(session, auth), "proposal", uuid, "editor")
    proposal = await proposals.get_proposal_row(session, auth.company_uuid, uuid)
    if proposal is None:
        return errors.not_found("Proposal")
    if proposal.status != status:
        return errors.bad_request(f"Can only {verb} {status} proposals")
    raw = await parse_json_body(request)
    note = raw.get("reviewNote") if isinstance(raw, dict) else None
    if note is not None and not isinstance(note, str):
        return errors.validation_error({"reviewNote": "reviewNote must be a string"})
    return auth, proposal, note


@router.post("/proposals/{uuid}/approve")
async def approve_proposal(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    got = await _approval_actor(
        uuid,
        request,
        session,
        auth,
        perm="proposal:admin",
        status="pending",
        verb="approve",
        denied="Only users or admin agents can approve proposals",
    )
    if isinstance(got, JSONResponse):
        return got
    actor, proposal, note = got
    project_uuid = proposal.projectUuid
    updated = await proposals.approve_proposal(session, actor.company_uuid, proposal.uuid, actor.actor_uuid, note)
    await create_activity(
        session,
        ActivityParams(
            actor.company_uuid,
            project_uuid,
            "proposal",
            proposal.uuid,
            actor.type,
            actor.actor_uuid,
            "approved",
            {"reviewNote": note} if note else None,
        ),
    )
    return success(updated)


@router.post("/proposals/{uuid}/revoke")
async def revoke_proposal(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    got = await _approval_actor(
        uuid,
        request,
        session,
        auth,
        perm="proposal:write",
        status="approved",
        verb="revoke",
        denied="Only users or permitted agents can revoke proposals",
    )
    if isinstance(got, JSONResponse):
        return got
    actor, proposal, note = got
    project_uuid = proposal.projectUuid
    result = await proposals.revoke_proposal(session, actor.company_uuid, proposal.uuid, actor.actor_uuid, note)
    await create_activity(
        session,
        ActivityParams(
            actor.company_uuid,
            project_uuid,
            "proposal",
            proposal.uuid,
            actor.type,
            actor.actor_uuid,
            "revoked",
            {
                "reviewNote": note,
                "closedTaskCount": len(result["closedTasks"]),
                "deletedDocumentCount": len(result["deletedDocuments"]),
            },
        ),
    )
    return success(result)
