"""Documents API: project list/create and detail/update/delete. Port of src/app/api/documents/[uuid]/route.ts and
src/app/api/projects/[uuid]/documents/route.ts.

Legacy-pinned order: 401 -> permission (403) -> project/entity access (404/403) -> body (400) -> validation (422).
Wrong-typed body fields are a 422 here where legacy threw a 500 (B-29).
"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from app.auth.context import AgentAuthContext, AuthContext, UserAuthContext
from app.auth.dependencies import SessionDep, check_agent_permission, require_auth
from app.core.request import from_dashboard, js_trim, parse_json_body, parse_pagination
from app.core.response import errors, paginated, success
from app.services import documents
from app.services.activity import ActivityParams, _js_truthy, create_activity
from app.services.project_access import AccessScope, require_entity_access, require_project_access
from app.services.project_group_mutation import group_auth

router = APIRouter()
AuthDep = Annotated[AuthContext, Depends(require_auth)]


def _writer(auth: AuthContext, denied: str) -> UserAuthContext | AgentAuthContext | JSONResponse:
    if isinstance(auth, AgentAuthContext):
        if "document:write" not in auth.permissions:
            return errors.forbidden("Missing permission: document:write")
        return auth
    if not isinstance(auth, UserAuthContext):
        return errors.forbidden(denied)
    return auth


async def _body(request: Request) -> dict[str, Any]:
    body = await parse_json_body(request)
    return body if isinstance(body, dict) else {}


@router.get("/projects/{uuid}/documents")
async def list_documents(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    check_agent_permission(auth, "document:read")
    if not isinstance(auth, UserAuthContext | AgentAuthContext):
        return errors.forbidden("Authenticated company actor is required")
    page, page_size = parse_pagination(request)
    doc_type = request.query_params.get("type") or None
    await require_project_access(AccessScope(session, group_auth(auth.company_uuid, auth)), uuid, "viewer")
    data, total = await documents.list_documents(
        session, auth.company_uuid, uuid, (page - 1) * page_size, page_size, doc_type
    )
    return paginated(data, page, page_size, total)


@router.post("/projects/{uuid}/documents")
async def create_document(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    actor = _writer(auth, "Only users or permitted agents can create documents")
    if isinstance(actor, JSONResponse):
        return actor
    await require_project_access(AccessScope(session, group_auth(actor.company_uuid, actor)), uuid, "editor")
    body = await _body(request)
    doc_type, title, content = body.get("type"), body.get("title"), body.get("content")
    if not doc_type or (isinstance(doc_type, str) and js_trim(doc_type) == ""):
        return errors.validation_error({"type": "Type is required"})
    if not isinstance(doc_type, str):
        return errors.validation_error({"type": "Type must be a string"})
    if not title or (isinstance(title, str) and js_trim(title) == ""):
        return errors.validation_error({"title": "Title is required"})
    if not isinstance(title, str):
        return errors.validation_error({"title": "Title must be a string"})
    if content is not None and not isinstance(content, str):
        return errors.validation_error({"content": "Content must be a string"})
    created = await documents.create_document(
        session,
        company_uuid=actor.company_uuid,
        project_uuid=uuid,
        doc_type=js_trim(doc_type),
        title=js_trim(title),
        content=(js_trim(content) or None) if content is not None else None,
        created_by_uuid=actor.actor_uuid,
    )
    if isinstance(actor, UserAuthContext) and from_dashboard(request):  # createDocumentAction also recorded this
        params = ActivityParams(
            company_uuid=actor.company_uuid,
            project_uuid=uuid,
            target_type="document",
            target_uuid=created["uuid"],
            actor_type="user",
            actor_uuid=actor.actor_uuid,
            action="document_created",
        )
        await create_activity(session, params)
    return success(created)


@router.get("/documents/{uuid}")
async def get_document(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    check_agent_permission(auth, "document:read")
    if not isinstance(auth, UserAuthContext | AgentAuthContext):
        return errors.forbidden("Authenticated company actor is required")
    await require_entity_access(AccessScope(session, group_auth(auth.company_uuid, auth)), "document", uuid, "viewer")
    doc = await documents.get_document(session, auth.company_uuid, uuid)
    return success(doc) if doc else errors.not_found("Document")


@router.patch("/documents/{uuid}")
async def update_document(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    actor = _writer(auth, "Only users or permitted agents can update documents")
    if isinstance(actor, JSONResponse):
        return actor
    await require_entity_access(AccessScope(session, group_auth(actor.company_uuid, actor)), "document", uuid, "editor")
    doc = await documents.get_document_row(session, actor.company_uuid, uuid)
    if doc is None:
        return errors.not_found("Document")
    body = await _body(request)
    title, content = body.get("title"), body.get("content")
    if "title" in body:
        if not isinstance(title, str):
            return errors.validation_error({"title": "Title must be a string"})
        if js_trim(title) == "":
            return errors.validation_error({"title": "Title cannot be empty"})
    if "content" in body and not isinstance(content, str):
        return errors.validation_error({"content": "Content must be a string"})
    return success(
        await documents.update_document(
            session,
            doc,
            title=js_trim(title) if isinstance(title, str) else None,
            content=(js_trim(content) or None) if isinstance(content, str) else None,
            set_content="content" in body,
            increment_version=_js_truthy(body.get("incrementVersion")),
        )
    )


@router.delete("/documents/{uuid}")
async def delete_document(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    actor = _writer(auth, "Only users or permitted agents can delete documents")
    if isinstance(actor, JSONResponse):
        return actor
    await require_entity_access(AccessScope(session, group_auth(actor.company_uuid, actor)), "document", uuid, "editor")
    doc = await documents.get_document_row(session, actor.company_uuid, uuid)
    if doc is None:
        return errors.not_found("Document")
    await documents.delete_document(session, doc)
    return success({"deleted": True})
