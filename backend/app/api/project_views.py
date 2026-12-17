"""Project read views. Port of projects/[uuid]/available, projects/[uuid]/resource-graph and me/assignments routes.

Callers: app/main.py. Order: 401 -> agent permission (403) -> project access viewer (404) -> data.
`available` needs project:read (agents see ideas only with idea:write, tasks only with task:write; users see both);
`resource-graph` needs task:read for agents (task titles are the most sensitive node type).
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from app.auth.context import AgentAuthContext, AuthContext, UserAuthContext
from app.auth.dependencies import SessionDep, check_agent_permission, require_auth
from app.core.response import errors, success
from app.models.schema import Idea
from app.services import assignment, documents, ideas, project_activity, proposals, resource_graph, tasks
from app.services.actor_identity import assignee_match
from app.services.project_access import AccessScope, require_entity_access, require_project_access
from app.services.project_group_mutation import group_auth

router = APIRouter()
AuthDep = Annotated[AuthContext, Depends(require_auth)]


@router.get("/projects/{uuid}/available")
async def available(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    check_agent_permission(auth, "project:read")
    if not isinstance(auth, UserAuthContext | AgentAuthContext):
        return errors.forbidden("Authenticated company actor is required")
    project, _ = await require_project_access(AccessScope(session, group_auth(auth.company_uuid, auth)), uuid, "viewer")
    perms = auth.permissions if isinstance(auth, AgentAuthContext) else None  # None = user: everything
    items = await assignment.get_available_items(
        session,
        auth.company_uuid,
        uuid,
        perms is None or "idea:write" in perms,
        perms is None or "task:write" in perms,
    )
    return success({"project": {"uuid": project.uuid, "name": project.name}, **items})


@router.get("/projects/{uuid}/resource-graph")
async def project_resource_graph(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    check_agent_permission(auth, "task:read")
    if not isinstance(auth, UserAuthContext | AgentAuthContext):
        return errors.forbidden("Authenticated company actor is required")
    await require_project_access(AccessScope(session, group_auth(auth.company_uuid, auth)), uuid, "viewer")
    return success(await resource_graph.get_project_resource_graph(session, auth.company_uuid, uuid))


@router.get("/me/assignments")
async def my_assignments(request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    """Own claimed ideas + tasks; optional `projectUuids` (comma separated) narrows the projects."""
    if not isinstance(auth, UserAuthContext | AgentAuthContext):
        return errors.forbidden("Authenticated company actor is required")
    raw = request.query_params.get("projectUuids")
    only = [s for s in (p.strip() for p in raw.split(",")) if s] if raw else None
    return success(await assignment.get_my_assignments(session, auth, only))


async def _user_viewer(session: SessionDep, auth: AuthContext, uuid: str) -> AccessScope | JSONResponse:
    if not isinstance(auth, UserAuthContext):
        return errors.forbidden("Only users can load dashboard overviews")
    scope = AccessScope(session, group_auth(auth.company_uuid, auth))
    await require_project_access(scope, uuid, "viewer")
    return scope


@router.get("/projects/{uuid}/ideas/overview")
async def ideas_overview(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    """fetchIdeasAction: up to 1000 ideas with comment counts, which ideas an existing proposal already uses, and
    the proposal that uses each (SSE-driven refetch of the ideas tab)."""
    scope = await _user_viewer(session, auth, uuid)
    if isinstance(scope, JSONResponse):
        return scope
    rows, _ = await ideas.list_ideas(session, scope.auth.company_uuid, uuid, 0, 1000, None)
    uuids = [i["uuid"] for i in rows]
    used = (await proposals.check_ideas_availability(session, scope, uuids))["usedIdeas"] if uuids else []
    counts = await tasks.comment_counts(session, scope.auth.company_uuid, uuids, "idea")
    return success(
        {
            "ideas": [i | {"commentCount": counts.get(i["uuid"], 0)} for i in rows],
            "usedIdeaUuids": [u["uuid"] for u in used],
            "ideaProposalMap": {u["uuid"]: u["proposalUuid"] for u in used},
        }
    )


@router.get("/projects/{uuid}/ideas/assigned-to-me")
async def ideas_assigned_to_me(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    """New-proposal page: up to 100 ideas assigned to the caller (an agent also matches its owner and instances)."""
    scope = await _user_viewer(session, auth, uuid)
    if isinstance(scope, JSONResponse):
        return scope
    assert isinstance(auth, UserAuthContext)
    rows, _ = await ideas.list_ideas(
        session, auth.company_uuid, uuid, 0, 100, None, await assignee_match(session, auth, Idea)
    )
    return success(rows)


@router.get("/projects/{uuid}/documents/overview")
async def documents_overview(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    """Documents page: up to 1000 project documents (type filtering is client-side)."""
    scope = await _user_viewer(session, auth, uuid)
    if isinstance(scope, JSONResponse):
        return scope
    rows, _ = await documents.list_documents(session, scope.auth.company_uuid, uuid, 0, 1000, None)
    return success(rows)


@router.get("/projects/{uuid}/activity/feed")
async def activity_feed(uuid: str, session: SessionDep, auth: AuthDep, take: int = 100) -> JSONResponse:
    """Latest `take` (1-100, default 100) rows with resolved actor names / avatar seeds (REST /activity has none)."""
    if not 1 <= take <= 100:
        return errors.validation_error({"take": "take must be between 1 and 100"})
    scope = await _user_viewer(session, auth, uuid)
    if isinstance(scope, JSONResponse):
        return scope
    return success(await project_activity.recent_activities_with_names(session, scope.auth.company_uuid, uuid, take))


@router.get("/projects/{uuid}/proposals/overview")
async def proposals_overview(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    """fetchProposalsAction: up to 1000 proposals."""
    scope = await _user_viewer(session, auth, uuid)
    if isinstance(scope, JSONResponse):
        return scope
    rows, _ = await proposals.list_proposals(session, scope.auth.company_uuid, uuid, 0, 1000, None)
    return success(rows)


@router.get("/projects/{uuid}/tasks/overview")
async def tasks_overview(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    """fetchTasksAction: up to 1000 tasks."""
    scope = await _user_viewer(session, auth, uuid)
    if isinstance(scope, JSONResponse):
        return scope
    rows, _ = await tasks.list_tasks(session, scope.auth.company_uuid, uuid, skip=0, take=1000)
    return success(rows)


@router.get("/entity-access/{entity_type}/{uuid}")
async def entity_access(entity_type: str, uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    """Which project an entity belongs to and the caller's level there (page guards: is it viewable under this URL?).

    Hidden, missing and foreign entities are all 404, like the entity routes themselves.
    """
    if entity_type not in ("project", "idea", "proposal", "task", "document", "comment"):
        return errors.validation_error({"entityType": "Unknown entity type"})
    if not isinstance(auth, UserAuthContext):
        return errors.forbidden("Only users can resolve entity access")
    project_uuid, level = await require_entity_access(
        AccessScope(session, group_auth(auth.company_uuid, auth)), entity_type, uuid, "viewer"
    )
    return success({"projectUuid": project_uuid, "accessLevel": level})
