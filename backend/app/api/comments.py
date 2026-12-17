"""Comments API. Port of src/app/api/comments/route.ts (GET list, POST create).

Callers: app/main.py registers the router. Legacy-pinned order: 401 -> query/body validation (422) -> entity access
(404/403). Unlike most routes there is no agent permission gate: access to the target's project is the only check.
"""

import re
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from app.auth.context import AgentAuthContext, AuthContext, UserAuthContext
from app.auth.dependencies import SessionDep, require_auth
from app.core.errors import ApiError
from app.core.request import from_dashboard, js_trim, parse_json_body, parse_pagination
from app.core.response import errors, paginated, success
from app.services import comments
from app.services.activity import ActivityParams, create_activity
from app.services.project_access import AccessScope, require_entity_access, resolve_entity_project_uuid
from app.services.project_group_mutation import group_auth

router = APIRouter()
AuthDep = Annotated[AuthContext, Depends(require_auth)]


@router.get("/comments")
async def list_comments(request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    if not isinstance(auth, UserAuthContext | AgentAuthContext):
        return errors.forbidden("Authenticated company actor is required")
    q = request.query_params
    target_type, target_uuid = q.get("targetType"), q.get("targetUuid")
    if not target_type or not target_uuid:
        return errors.validation_error({"targetType": "targetType is required", "targetUuid": "targetUuid is required"})
    if target_type not in comments.TARGET_TYPES:
        return errors.validation_error({"targetType": "Invalid target type"})
    scope = AccessScope(session, group_auth(auth.company_uuid, auth))
    await require_entity_access(scope, target_type, target_uuid, "viewer")
    if "cursor" in q or "limit" in q:  # cursor mode: opt-in, newest-first with continuation metadata
        raw_limit = q.get("limit")
        limit = 10 if raw_limit is None else int(raw_limit) if re.fullmatch(r"\d+", raw_limit) else 0
        if not 1 <= limit <= 100:
            return errors.validation_error({"limit": "limit must be an integer from 1 to 100"})
        result = await comments.list_comments(
            session, auth.company_uuid, target_type, target_uuid, cursor=q.get("cursor") or None, limit=limit
        )
        result["comments"] = await comments.resolve_agent_owners(session, result["comments"])
        response = success(result)
        response.headers["Cache-Control"] = "no-store"
        return response
    page, page_size = parse_pagination(request)
    result = await comments.list_comments(
        session, auth.company_uuid, target_type, target_uuid, skip=(page - 1) * page_size, take=page_size
    )
    return paginated(result["comments"], page, page_size, result["total"])


@router.post("/comments")
async def create_comment(request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    if not isinstance(auth, UserAuthContext | AgentAuthContext):
        return errors.forbidden("Authenticated company actor is required")
    raw = await parse_json_body(request)
    body: dict[str, Any] = raw if isinstance(raw, dict) else {}
    target_type, target_uuid, content = body.get("targetType"), body.get("targetUuid"), body.get("content")
    if not target_type or target_type not in comments.TARGET_TYPES:
        return errors.validation_error({"targetType": "Invalid target type"})
    if not target_uuid or not isinstance(target_uuid, str):
        return errors.validation_error({"targetUuid": "Target UUID is required"})
    if not content or not isinstance(content, str) or js_trim(content) == "":
        return errors.validation_error({"content": "Content is required"})
    scope = AccessScope(session, group_auth(auth.company_uuid, auth))
    await require_entity_access(scope, target_type, target_uuid, "editor")
    try:
        created = await comments.create_comment(
            session,
            company_uuid=auth.company_uuid,
            target_type=target_type,
            target_uuid=target_uuid,
            content=js_trim(content),
            author_type="user" if isinstance(auth, UserAuthContext) else "agent",
            author_uuid=auth.actor_uuid,
        )
    except ApiError as e:
        if e.status == 404:
            return errors.not_found(e.message)
        raise
    if isinstance(auth, UserAuthContext) and from_dashboard(request):  # createCommentAction also recorded this
        project_uuid = await resolve_entity_project_uuid(session, auth.company_uuid, target_type, target_uuid)
        if project_uuid:
            await create_activity(
                session,
                ActivityParams(
                    company_uuid=auth.company_uuid,
                    project_uuid=project_uuid,
                    target_type=target_type,
                    target_uuid=target_uuid,
                    actor_type="user",
                    actor_uuid=auth.actor_uuid,
                    action="comment_added",
                ),
            )
    return success(created)


@router.delete("/comments/{uuid}")
async def delete_comment(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    """deleteCommentAction: users only; the author, or the owner of an agent author, may delete (else 400)."""
    if not isinstance(auth, UserAuthContext):
        return errors.forbidden("Only users can delete comments")
    await require_entity_access(AccessScope(session, group_auth(auth.company_uuid, auth)), "comment", uuid, "editor")
    await comments.delete_comment(session, auth.company_uuid, uuid, auth.actor_uuid)
    return success({"deleted": True})
