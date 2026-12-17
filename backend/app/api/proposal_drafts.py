"""Proposal submit / delete / draft editing. No legacy REST route (the UI used the server actions in
proposals/[proposalUuid]/actions.ts), so these are new for Phase 7 with the same gates: editor access to the proposal,
and for submit a re-check that every stored input is still readable. Humans and agents holding `proposal:write` may call
them; draft edits require a draft proposal (service-enforced, 400 otherwise).
"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from app.auth.context import AgentAuthContext, AuthContext, UserAuthContext
from app.auth.dependencies import SessionDep, check_agent_permission, require_auth
from app.core.request import parse_json_body
from app.core.response import errors, success
from app.services import proposals
from app.services.project_access import AccessScope, require_entity_access, require_proposal_inputs_access
from app.services.project_group_mutation import group_auth

router = APIRouter()
AuthDep = Annotated[AuthContext, Depends(require_auth)]


async def _editor(uuid: str, session: SessionDep, auth: AuthContext) -> AccessScope | JSONResponse:
    check_agent_permission(auth, "proposal:write")
    if not isinstance(auth, UserAuthContext | AgentAuthContext):
        return errors.forbidden("Authenticated company actor is required")
    scope = AccessScope(session, group_auth(auth.company_uuid, auth))
    await require_entity_access(scope, "proposal", uuid, "editor")
    return scope


async def _object(request: Request) -> dict[str, Any] | JSONResponse:
    raw = await parse_json_body(request)
    if not isinstance(raw, dict):
        return errors.validation_error({"body": "Body must be an object"})
    return raw


@router.post("/proposals/{uuid}/submit")
async def submit_proposal(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    scope = await _editor(uuid, session, auth)
    if isinstance(scope, JSONResponse):
        return scope
    proposal = await proposals.get_proposal_row(session, scope.auth.company_uuid, uuid)
    if proposal is None:
        return errors.not_found("Proposal")
    if proposal.status != "draft":
        return errors.bad_request("Proposal is not in draft status")
    await require_proposal_inputs_access(scope, uuid)  # an input hidden since creation blocks submission
    return success(await proposals.submit_proposal(session, scope.auth.company_uuid, uuid))


@router.delete("/proposals/{uuid}")
async def delete_proposal(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    scope = await _editor(uuid, session, auth)
    if isinstance(scope, JSONResponse):
        return scope
    await proposals.delete_proposal(session, scope.auth.company_uuid, uuid)
    return success({"deleted": True})


@router.get("/proposals/{uuid}/drafts")
async def get_drafts(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    check_agent_permission(auth, "proposal:read")
    if not isinstance(auth, UserAuthContext | AgentAuthContext):
        return errors.forbidden("Authenticated company actor is required")
    await require_entity_access(AccessScope(session, group_auth(auth.company_uuid, auth)), "proposal", uuid, "viewer")
    row = await proposals.get_proposal_row(session, auth.company_uuid, uuid)
    if row is None:
        return errors.not_found("Proposal")
    return success(
        {
            "status": row.status,
            "documentDrafts": row.documentDrafts if isinstance(row.documentDrafts, list) else [],
            "taskDrafts": row.taskDrafts if isinstance(row.taskDrafts, list) else [],
        }
    )


@router.post("/proposals/{uuid}/document-drafts")
async def add_document_draft(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    scope = await _editor(uuid, session, auth)
    if isinstance(scope, JSONResponse):
        return scope
    body = await _object(request)
    if isinstance(body, JSONResponse):
        return body
    if not isinstance(body.get("title"), str) or not body["title"].strip():
        return errors.validation_error({"title": "Title is required"})
    return success(await proposals.add_document_draft(session, scope.auth.company_uuid, uuid, body))


@router.post("/proposals/{uuid}/task-drafts")
async def add_task_draft(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    scope = await _editor(uuid, session, auth)
    if isinstance(scope, JSONResponse):
        return scope
    body = await _object(request)
    if isinstance(body, JSONResponse):
        return body
    if not isinstance(body.get("title"), str) or not body["title"].strip():
        return errors.validation_error({"title": "Title is required"})
    return success(await proposals.add_task_draft(session, scope.auth.company_uuid, uuid, body))


@router.patch("/proposals/{uuid}/document-drafts/{draft_uuid}")
async def update_document_draft(
    uuid: str, draft_uuid: str, request: Request, session: SessionDep, auth: AuthDep
) -> JSONResponse:
    scope = await _editor(uuid, session, auth)
    if isinstance(scope, JSONResponse):
        return scope
    body = await _object(request)
    if isinstance(body, JSONResponse):
        return body
    return success(await proposals.update_document_draft(session, scope.auth.company_uuid, uuid, draft_uuid, body))


@router.patch("/proposals/{uuid}/task-drafts/{draft_uuid}")
async def update_task_draft(
    uuid: str, draft_uuid: str, request: Request, session: SessionDep, auth: AuthDep
) -> JSONResponse:
    scope = await _editor(uuid, session, auth)
    if isinstance(scope, JSONResponse):
        return scope
    body = await _object(request)
    if isinstance(body, JSONResponse):
        return body
    return success(await proposals.update_task_draft(session, scope.auth.company_uuid, uuid, draft_uuid, body))


@router.delete("/proposals/{uuid}/document-drafts/{draft_uuid}")
async def remove_document_draft(uuid: str, draft_uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    scope = await _editor(uuid, session, auth)
    if isinstance(scope, JSONResponse):
        return scope
    return success(await proposals.remove_document_draft(session, scope.auth.company_uuid, uuid, draft_uuid))


@router.delete("/proposals/{uuid}/task-drafts/{draft_uuid}")
async def remove_task_draft(uuid: str, draft_uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    scope = await _editor(uuid, session, auth)
    if isinstance(scope, JSONResponse):
        return scope
    return success(await proposals.remove_task_draft(session, scope.auth.company_uuid, uuid, draft_uuid))
