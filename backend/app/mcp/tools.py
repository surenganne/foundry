"""MCP tool handlers (legacy src/mcp/tools/*). Each is registered by name with `server.tool`; the catalog supplies the
schema, `authorize` has already gated the project / entity, and the handler returns the text the legacy tool printed.

Callers: importing this module (app/mcp/__init__.py) fills `server.HANDLERS`.
"""

import contextlib
import json
from typing import Any

from sqlalchemy import select, update

from app.auth.permissions import compute_effective_permissions
from app.core.errors import ApiError
from app.core.response import to_iso
from app.mcp.access import McpToolError
from app.mcp.collection import (
    PREVIEW_TEXT_CODE_POINTS,
    build_bounded_collection,
    compact_collection_row,
    dumps,
    serialize_bounded_aggregate,
    truncate_code_points,
)
from app.mcp.server import McpContext, text_result, tool
from app.models.hooks import utcnow_ms
from app.models.schema import Agent, Idea, User
from app.services import (
    agent_sessions,
    assignment,
    comments,
    documents,
    elaboration,
    idea_move,
    idea_team,
    ideas,
    mentions,
    notifications,
    project_activity,
    project_group_members,
    project_group_preview,
    project_groups,
    projects,
    proposals,
    references,
    review_request,
    search,
    tasks,
)
from app.services.activity import ActivityParams, create_activity
from app.services.actor_identity import is_assignment_owned_by_actor, resolve_assignee_agent_uuid
from app.services.checkin import build_checkin_response
from app.services.idea_team import get_idea_team_context
from app.services.project_access import (
    AccessScope,
    ProjectNotFoundError,
    get_project_access,
    require_entity_access,
    require_project_access,
    resolve_entity_project_uuid,
)
from app.services.project_agent_cwd import resolve_project_agent_cwd_target
from app.services.project_agent_team import get_project_agent_team
from app.services.project_group_members import list_group_members
from app.services.project_group_mutation import group_auth
from app.services.proposals import ACCEPTANCE_CRITERIA_REQUIRED_MESSAGE, normalize_acceptance_criteria


def _fail(message: str) -> dict[str, Any]:
    return text_result(message, is_error=True)


def _paging(args: dict[str, Any]) -> tuple[int, int, int]:
    page, size = args.get("page") or 1, args.get("pageSize") or 20
    return page, size, (page - 1) * size


def _page(
    key: str,
    rows: list[Any],
    total: int,
    page: int,
    size: int,
    keys: list[str],
    extra: dict[str, Any] | None = None,
) -> str:
    compact = [compact_collection_row(r, keys) for r in rows]
    return dumps(
        build_bounded_collection(collection_key=key, rows=compact, total=total, page=page, page_size=size, extra=extra)
    )


def _authoritative(
    key: str, rows: list[Any], total: int, page: int, size: int, extra: dict[str, Any] | None = None
) -> str:
    return dumps(
        build_bounded_collection(collection_key=key, rows=rows, total=total, page=page, page_size=size, extra=extra)
    )


def _compact_tracker(
    tracker: dict[str, Any], item_key: str, keys: list[str], maximum_rows: int = 100
) -> dict[str, Any]:
    remaining, out = maximum_rows, {}
    for project_uuid, project in tracker.items():
        rows = [compact_collection_row(r, keys) for r in (project.get(item_key) or [])[:remaining]]
        remaining -= len(rows)
        out[project_uuid] = {"name": project["name"], item_key: rows}
    return out


async def _project_missing(ctx: McpContext, project_uuid: str) -> bool:
    return await projects.get_project_row(ctx.session, ctx.auth.company_uuid, project_uuid) is None


_PROJECT_NOT_FOUND = "Project not found"
_TASK_SUMMARY_KEYS = [
    "uuid", "title", "status", "priority", "projectUuid", "proposalUuid", "storyPoints", "createdAt", "updatedAt",
]  # fmt: skip


@tool("foundry_get_project")
async def get_project(ctx: McpContext, args: dict[str, Any]) -> Any:
    row = await projects.get_project_row(ctx.session, ctx.auth.company_uuid, args["projectUuid"])
    if row is None:
        return _fail(_PROJECT_NOT_FOUND)
    scope = AccessScope(ctx.session, group_auth(ctx.auth.company_uuid, ctx.auth))
    access = await get_project_access(scope, args["projectUuid"])
    if access.project is None or access.level == "none":
        return _fail(_PROJECT_NOT_FOUND)
    return {"uuid": row.uuid, "name": row.name, "visibility": access.project.visibility, "accessLevel": access.level}


@tool("foundry_get_project_team")
async def get_project_team(ctx: McpContext, args: dict[str, Any]) -> Any:
    return {"team": await get_project_agent_team(ctx.session, ctx.auth, args["projectUuid"])}


@tool("foundry_get_idea_team_context")
async def get_idea_team_context_tool(ctx: McpContext, args: dict[str, Any]) -> Any:
    return await get_idea_team_context(ctx.session, ctx.auth, args["ideaUuid"])


@tool("foundry_recommend_team_agent")
async def recommend_team_agent(ctx: McpContext, args: dict[str, Any]) -> Any:
    return await idea_team.recommend_role(
        ctx.session, ctx.auth, args["ideaUuid"], args["role"], args.get("taskUuid"), args.get("proposalUuid")
    )


@tool("foundry_delegate_team_product")
async def delegate_team_product(ctx: McpContext, args: dict[str, Any]) -> Any:
    return await idea_team.delegate_product(ctx.session, ctx.auth, args["ideaUuid"], args["agentUuid"])


@tool("foundry_get_ideas")
async def get_ideas(ctx: McpContext, args: dict[str, Any]) -> Any:
    if await _project_missing(ctx, args["projectUuid"]):
        return _fail(_PROJECT_NOT_FOUND)
    page, size, skip = _paging(args)
    rows, total = await ideas.list_ideas(
        ctx.session, ctx.auth.company_uuid, args["projectUuid"], skip, size, args.get("status")
    )
    keys = [
        "uuid",
        "title",
        "status",
        "derivedStatus",
        "projectUuid",
        "parentUuid",
        "reportCount",
        "createdAt",
        "updatedAt",
    ]
    return _page("ideas", rows, total, page, size, keys)


@tool("foundry_get_documents")
async def get_documents(ctx: McpContext, args: dict[str, Any]) -> Any:
    if await _project_missing(ctx, args["projectUuid"]):
        return _fail(_PROJECT_NOT_FOUND)
    page, size, skip = _paging(args)
    rows, total = await documents.list_documents(
        ctx.session, ctx.auth.company_uuid, args["projectUuid"], skip, size, args.get("type")
    )
    keys = ["uuid", "title", "type", "projectUuid", "proposalUuid", "createdAt", "updatedAt"]
    return _page("documents", rows, total, page, size, keys)


@tool("foundry_get_document")
async def get_document(ctx: McpContext, args: dict[str, Any]) -> Any:
    document = await documents.get_document(ctx.session, ctx.auth.company_uuid, args["documentUuid"])
    return document if document is not None else _fail("Document not found")


@tool("foundry_get_activity")
async def get_activity(ctx: McpContext, args: dict[str, Any]) -> Any:
    if await _project_missing(ctx, args["projectUuid"]):
        return _fail(_PROJECT_NOT_FOUND)
    page, size, skip = _paging(args)
    rows, total = await project_activity.list_activities(
        ctx.session, ctx.auth.company_uuid, args["projectUuid"], skip, size
    )
    data = [
        {
            "uuid": a.uuid, "targetType": a.targetType, "targetUuid": a.targetUuid, "actorType": a.actorType,
            "actorUuid": a.actorUuid, "action": a.action, "value": a.value, "sessionUuid": a.sessionUuid,
            "sessionName": a.sessionName, "createdAt": to_iso(a.createdAt),
        }
        for a in rows
    ]  # fmt: skip
    return _authoritative("activities", data, total, page, size)


@tool("foundry_checkin")
async def checkin(ctx: McpContext, args: dict[str, Any]) -> Any:
    return serialize_bounded_aggregate(await build_checkin_response(ctx.session, ctx.auth, ctx.project_uuids))


@tool("foundry_get_my_assignments")
async def get_my_assignments(ctx: McpContext, args: dict[str, Any]) -> Any:
    result = await assignment.get_my_assignments(ctx.session, ctx.auth, ctx.project_uuids)
    idea_tracker = _compact_tracker(
        result["ideaTracker"], "ideas", ["uuid", "title", "status", "parentUuid", "proposals", "tasks"]
    )
    task_tracker = _compact_tracker(
        result["taskTracker"], "tasks", ["uuid", "title", "status", "priority", "proposalUuid", "acceptanceSummary"]
    )
    return serialize_bounded_aggregate({"ideaTracker": idea_tracker, "taskTracker": task_tracker})


@tool("foundry_get_available_ideas")
async def get_available_ideas(ctx: McpContext, args: dict[str, Any]) -> Any:
    if await _project_missing(ctx, args["projectUuid"]):
        return _fail(_PROJECT_NOT_FOUND)
    items = await assignment.get_available_items(ctx.session, ctx.auth.company_uuid, args["projectUuid"], True, False)
    rows = items["ideas"]
    keys = ["uuid", "title", "status", "projectUuid", "parentUuid", "createdAt", "updatedAt"]
    return _page("ideas", rows[:100], len(rows), 1, 100, keys)


@tool("foundry_get_available_tasks")
async def get_available_tasks(ctx: McpContext, args: dict[str, Any]) -> Any:
    if await _project_missing(ctx, args["projectUuid"]):
        return _fail(_PROJECT_NOT_FOUND)
    items = await assignment.get_available_items(
        ctx.session, ctx.auth.company_uuid, args["projectUuid"], False, True, args.get("proposalUuids")
    )
    rows = items["tasks"]
    keys = [
        "uuid",
        "title",
        "status",
        "priority",
        "projectUuid",
        "proposalUuid",
        "storyPoints",
        "createdAt",
        "updatedAt",
    ]
    return _page("tasks", rows[:100], len(rows), 1, 100, keys)


@tool("foundry_get_idea")
async def get_idea(ctx: McpContext, args: dict[str, Any]) -> Any:
    idea = await ideas.get_idea_with_derived_status(ctx.session, ctx.auth.company_uuid, args["ideaUuid"])
    if idea is None:
        return _fail("Idea not found")
    refs = await references.list_references(ctx.session, ctx.auth.company_uuid, "idea", idea["uuid"])
    return {**idea, "references": refs}


@tool("foundry_get_comments")
async def get_comments(ctx: McpContext, args: dict[str, Any]) -> Any:
    page, size, skip = _paging(args)
    result = await comments.list_comments(
        ctx.session, ctx.auth.company_uuid, args["targetType"], args["targetUuid"], skip=skip, take=size
    )
    return _authoritative("comments", result["comments"], result["total"], page, size)


@tool("foundry_get_notifications")
async def get_notifications(ctx: McpContext, args: dict[str, Any]) -> Any:
    status = args.get("status") or "unread"
    limit = args.get("limit") or 20
    offset = args.get("offset") or 0
    result = await notifications.list_with_total(ctx.session, ctx.auth, status, offset, limit)
    if args.get("autoMarkRead", True) is not False and status == "unread":
        for n in result["notifications"]:
            if not n["readAt"]:
                with contextlib.suppress(Exception):  # legacy swallows per-notification failures
                    await notifications.mark_read(ctx.session, ctx.auth, n["uuid"])
    return _authoritative(
        "notifications", result["notifications"], result["total"], offset // limit + 1, limit,
        {"unreadCount": result["unreadCount"]},
    )  # fmt: skip


@tool("foundry_get_elaboration")
async def get_elaboration(ctx: McpContext, args: dict[str, Any]) -> Any:
    try:
        return await elaboration.get_elaboration(ctx.session, ctx.auth.company_uuid, args["ideaUuid"])
    except Exception as exc:
        return _fail(f"Failed to get elaboration: {getattr(exc, 'message', None) or str(exc) or 'Unknown error'}")


@tool("foundry_get_project_groups")
async def get_project_groups(ctx: McpContext, args: dict[str, Any]) -> Any:
    result = await project_groups.list_project_groups(ctx.session, group_auth(ctx.auth.company_uuid, ctx.auth))
    page, size, skip = _paging(args)
    keys = [
        "uuid", "name", "visibility", "accessLevel", "canManage", "canCreateProject", "accessInitialized",
        "projectCount", "createdAt", "updatedAt",
    ]  # fmt: skip
    return _page(
        "groups", result["groups"][skip : skip + size], result["total"], page, size, keys,
        {"ungroupedCount": result["ungroupedCount"]},
    )  # fmt: skip


@tool("foundry_get_project_group")
async def get_project_group(ctx: McpContext, args: dict[str, Any]) -> Any:
    actor = group_auth(ctx.auth.company_uuid, ctx.auth)
    group = await project_groups.get_project_group(ctx.session, actor, args["groupUuid"])
    if group is None:
        return _fail("Project group not found")
    if args.get("includeMembers"):
        return {**group, "members": await list_group_members(ctx.session, actor, args["groupUuid"])}
    return group


@tool("foundry_get_group_dashboard")
async def get_group_dashboard(ctx: McpContext, args: dict[str, Any]) -> Any:
    actor = group_auth(ctx.auth.company_uuid, ctx.auth)
    dashboard = await project_groups.get_group_dashboard(ctx.session, actor, args["groupUuid"])
    if dashboard is None:
        return _fail("Project group not found")
    return serialize_bounded_aggregate(dashboard)


@tool("foundry_list_projects")
async def list_projects(ctx: McpContext, args: dict[str, Any]) -> Any:
    page, size, _ = _paging(args)
    rows, total = await projects.list_projects(ctx.session, group_auth(ctx.auth.company_uuid, ctx.auth), page, size)
    legacy = [
        {
            "uuid": r["uuid"], "name": r["name"], "groupUuid": r["groupUuid"],
            "_count": {k: r["counts"][k] for k in ("ideas", "documents", "tasks", "proposals")},
            "createdAt": r["createdAt"], "updatedAt": r["updatedAt"],
        }
        for r in rows
    ]  # fmt: skip
    keys = ["uuid", "name", "status", "visibility", "groupUuid", "_count", "createdAt", "updatedAt"]
    return _page("projects", legacy, total, page, size, keys)


@tool("foundry_get_proposals")
async def get_proposals(ctx: McpContext, args: dict[str, Any]) -> Any:
    if await _project_missing(ctx, args["projectUuid"]):
        return _fail(_PROJECT_NOT_FOUND)
    page, size, skip = _paging(args)
    rows, total = await proposals.list_proposals(
        ctx.session, ctx.auth.company_uuid, args["projectUuid"], skip, size, args.get("status")
    )
    keys = ["uuid", "title", "status", "projectUuid", "ideaUuid", "createdAt", "updatedAt"]
    return _page("proposals", rows, total, page, size, keys)


@tool("foundry_get_proposal")
async def get_proposal(ctx: McpContext, args: dict[str, Any]) -> Any:
    proposal = await proposals.get_proposal_section(
        ctx.session, ctx.auth.company_uuid, args["proposalUuid"], args.get("section") or "basic"
    )
    if proposal is None:
        return _fail("Proposal not found")
    refs = await references.list_references(ctx.session, ctx.auth.company_uuid, "proposal", proposal["uuid"])
    return {**proposal, "references": refs}


@tool("foundry_get_task")
async def get_task(ctx: McpContext, args: dict[str, Any]) -> Any:
    task = await tasks.get_task(ctx.session, ctx.auth.company_uuid, args["taskUuid"])
    if task is None:
        return _fail("Task not found")
    refs = await references.list_references(ctx.session, ctx.auth.company_uuid, "task", task["uuid"])
    return {**task, "references": refs}


@tool("foundry_list_tasks")
async def list_tasks(ctx: McpContext, args: dict[str, Any]) -> Any:
    if await _project_missing(ctx, args["projectUuid"]):
        return _fail(_PROJECT_NOT_FOUND)
    page, size, skip = _paging(args)
    rows, total = await tasks.list_tasks(
        ctx.session, ctx.auth.company_uuid, args["projectUuid"], skip=skip, take=size, status=args.get("status"),
        priority=args.get("priority"), proposal_uuids=args.get("proposalUuids"), idea_uuid=args.get("ideaUuid"),
    )  # fmt: skip
    keys = [
        "uuid", "title", "status", "priority", "projectUuid", "proposalUuid", "assigneeUuid", "storyPoints",
        "createdAt", "updatedAt",
    ]  # fmt: skip
    return _page("tasks", rows, total, page, size, keys)


@tool("foundry_get_unblocked_tasks")
async def get_unblocked_tasks(ctx: McpContext, args: dict[str, Any]) -> Any:
    if await _project_missing(ctx, args["projectUuid"]):
        return _fail(_PROJECT_NOT_FOUND)
    page, size, skip = _paging(args)
    rows, total = await tasks.get_unblocked_tasks(
        ctx.session, ctx.auth.company_uuid, args["projectUuid"], args.get("proposalUuids"), skip, size
    )
    keys = [
        "uuid",
        "title",
        "status",
        "priority",
        "projectUuid",
        "proposalUuid",
        "storyPoints",
        "createdAt",
        "updatedAt",
    ]
    return _page("tasks", rows, total, page, size, keys)


@tool("foundry_mark_notification_read")
async def mark_notification_read(ctx: McpContext, args: dict[str, Any]) -> Any:
    if args.get("all"):
        await notifications.mark_all_read(ctx.session, ctx.auth, None)
        return {"success": True}
    if not args.get("notificationUuid"):
        return _fail(_compact({"error": "notificationUuid or all=true required"}))
    await notifications.mark_read(ctx.session, ctx.auth, args["notificationUuid"])
    return {"success": True}


@tool("foundry_search_mentionables")
async def search_mentionables(ctx: McpContext, args: dict[str, Any]) -> Any:
    limit = args.get("limit") or 10
    results = await mentions.search_mentionables(
        ctx.session, company=ctx.auth.company_uuid, query=args["query"], actor_type="agent",
        actor_uuid=ctx.auth.actor_uuid, owner_uuid=ctx.auth.owner_uuid, limit=limit,
        entity_type=args.get("entityType"), entity_uuid=args.get("entityUuid"),
    )  # fmt: skip
    keys = ["uuid", "name", "type", "online", "activeCount"]
    return _page("results", results[:limit], len(results), 1, limit, keys)


@tool("foundry_search")
async def search_tool(ctx: McpContext, args: dict[str, Any]) -> Any:
    types = args.get("entityTypes") or list(search.ALL_TYPES)
    permitted = [t for t in types if f"{'project' if t == 'project_group' else t}:read" in ctx.auth.permissions]
    if permitted:
        result = await search.search(
            ctx.session, ctx.auth, args["query"], args.get("scope") or "global", args.get("scopeUuid"), permitted, 50
        )
    else:
        result = {"results": [], "counts": search.empty_counts()}
    keys = ["entityType", "uuid", "title", "status", "projectUuid", "projectName", "updatedAt"]
    rows = []
    for row in result["results"]:
        compact = compact_collection_row(row, keys, ["title", "projectName"])
        snippet = row.get("snippet")
        if isinstance(snippet, str):
            snippet = truncate_code_points(snippet, PREVIEW_TEXT_CODE_POINTS)
        rows.append({**compact, "snippet": snippet})
    total = sum(result["counts"].values())
    return dumps(
        build_bounded_collection(
            collection_key="results", rows=rows, total=total, page=1, page_size=50, extra={"counts": result["counts"]}
        )
    )


# ---- writes shared by every role -------------------------------------------------------------------------------


def _agent_activity(
    ctx: McpContext, project_uuid: str, target_type: str, target_uuid: str, action: str, **extra: Any
) -> ActivityParams:
    return ActivityParams(
        ctx.auth.company_uuid, project_uuid, target_type, target_uuid, "agent", ctx.auth.actor_uuid, action, **extra
    )


@tool("foundry_request_review")
async def request_review(ctx: McpContext, args: dict[str, Any]) -> Any:
    try:
        return await review_request.request_review(
            ctx.session,
            company_uuid=ctx.auth.company_uuid,
            actor_uuid=ctx.auth.actor_uuid,
            target_type=args["targetType"],
            target_uuid=args["targetUuid"],
            reviewer_uuid=args["reviewerUuid"],
            round_=args["round"],
            note=args.get("note"),
        )
    except review_request.ReviewRequestError as exc:
        return _fail(f"Review request rejected: {exc}")


@tool("foundry_add_comment")
async def add_comment(ctx: McpContext, args: dict[str, Any]) -> Any:
    company, target_type, target_uuid = ctx.auth.company_uuid, args["targetType"], args["targetUuid"]
    try:
        comment = await comments.create_comment(
            ctx.session,
            company_uuid=company,
            target_type=target_type,
            target_uuid=target_uuid,
            content=args["content"],
            author_type="agent",
            author_uuid=ctx.auth.actor_uuid,
        )
    except ApiError as exc:
        if "not found" in exc.message:
            return _fail(f"{target_type} not found")
        raise
    project_uuid = await resolve_entity_project_uuid(ctx.session, company, target_type, target_uuid)
    if project_uuid:
        await create_activity(
            ctx.session, _agent_activity(ctx, project_uuid, target_type, target_uuid, "comment_added")
        )
    return {"uuid": comment["uuid"], "targetType": target_type, "targetUuid": target_uuid}


@tool("foundry_answer_elaboration")
async def answer_elaboration(ctx: McpContext, args: dict[str, Any]) -> Any:
    try:
        return await elaboration.answer_elaboration(
            ctx.session,
            company_uuid=ctx.auth.company_uuid,
            idea_uuid=args["ideaUuid"],
            round_uuid=args.get("roundUuid"),
            actor_uuid=ctx.auth.actor_uuid,
            actor_type="agent",
            answers=args["answers"],
        )
    except Exception as exc:
        await ctx.session.rollback()
        return _fail(f"Failed to answer elaboration: {getattr(exc, 'message', None) or str(exc) or 'Unknown error'}")


@tool("foundry_create_report")
async def create_report(ctx: McpContext, args: dict[str, Any]) -> Any:
    company = ctx.auth.company_uuid
    proposal = await proposals.get_proposal_row(ctx.session, company, args["proposalUuid"])
    if proposal is None:
        return _fail("Proposal not found")
    if proposal.status != "approved":
        return _fail(f"Proposal status must be 'approved' to author a completion report (got '{proposal.status}')")
    if args.get("force") is not True:
        existing = await documents.list_documents_by_proposal_uuids(
            ctx.session, company, [args["proposalUuid"]], "report"
        )
        if existing:
            return _fail(
                "A report already exists for this proposal. Pass force=true to add another report to the same proposal."
            )
    document = await documents.create_document(
        ctx.session, company_uuid=company, project_uuid=proposal.projectUuid, doc_type="report", title=args["title"],
        content=args["content"], created_by_uuid=ctx.auth.actor_uuid, proposal_uuid=args["proposalUuid"],
    )  # fmt: skip
    return {"documentUuid": document["uuid"], "projectUuid": proposal.projectUuid, "version": document["version"]}


@tool("foundry_create_tasks")
async def create_tasks(ctx: McpContext, args: dict[str, Any]) -> Any:
    company, project_uuid = ctx.auth.company_uuid, args["projectUuid"]
    if await _project_missing(ctx, project_uuid):
        return _fail(_PROJECT_NOT_FOUND)
    proposal_uuid, idea_uuid, batch = args.get("proposalUuid"), args.get("ideaUuid"), args["tasks"]
    if idea_uuid:
        try:
            await tasks.assert_valid_task_idea_link(ctx.session, company, project_uuid, proposal_uuid, idea_uuid)
        except ApiError as exc:
            return _fail(exc.message)
    if proposal_uuid and await proposals.get_proposal_row(ctx.session, company, proposal_uuid) is None:
        return _fail("Proposal not found")
    for task in batch:
        if not normalize_acceptance_criteria(task.get("acceptanceCriteriaItems")):
            return _fail(f'Task "{task["title"]}": {ACCEPTANCE_CRITERIA_REQUIRED_MESSAGE}')
    created = [
        await tasks.create_task(
            ctx.session,
            company_uuid=company,
            project_uuid=project_uuid,
            title=t["title"],
            description=t.get("description") or None,
            priority=t.get("priority") or "medium",
            story_points=t.get("storyPoints"),
            proposal_uuid=proposal_uuid or None,
            idea_uuid=idea_uuid or None,
            created_by_uuid=ctx.auth.actor_uuid,
        )
        for t in batch
    ]
    drafts = {t["draftUuid"]: created[i]["uuid"] for i, t in enumerate(batch) if t.get("draftUuid")}
    warnings: list[str] = []
    reference_errors: list[dict[str, Any]] = []

    async def link(title: str, label: str, task_uuid: str, dep_uuid: str) -> None:
        try:
            await tasks.add_task_dependency(ctx.session, company, task_uuid, dep_uuid)
        except ApiError as exc:
            await ctx.session.rollback()
            warnings.append(f'Task "{title}" -> {label}: {exc.message}')

    for i, task in enumerate(batch):
        real = created[i]["uuid"]
        for draft in task.get("dependsOnDraftUuids") or []:
            if draft not in drafts:
                warnings.append(f'Task "{task["title"]}": draftUuid "{draft}" not found in this batch')
            else:
                await link(task["title"], f'draftUuid "{draft}"', real, drafts[draft])
        for dep in task.get("dependsOnTaskUuids") or []:
            await link(task["title"], f'taskUuid "{dep}"', real, dep)
        try:
            await tasks.create_acceptance_criteria(
                ctx.session, real, normalize_acceptance_criteria(task.get("acceptanceCriteriaItems"))
            )
        except Exception as exc:
            await ctx.session.rollback()
            warnings.append(f'Task "{task["title"]}": failed to create acceptance criteria: {exc}')
        if task.get("references"):
            result = await references.create_references(
                ctx.session, company, "task", real, task["references"], ("agent", ctx.auth.actor_uuid)
            )
            reference_errors += [{"task": task["title"], **e} for e in result["errors"]]
    for row in created:
        value = {
            "title": row["title"],
            **(
                {"proposalUuid": proposal_uuid}
                if proposal_uuid
                else {"quickTask": True, **({"ideaUuid": idea_uuid} if idea_uuid else {})}
            ),
        }
        await create_activity(
            ctx.session, _agent_activity(ctx, project_uuid, "task", row["uuid"], "created", value=value)
        )
    out: dict[str, Any] = {"tasks": [{"uuid": r["uuid"], "title": r["title"]} for r in created]}
    if warnings:
        out["warnings"] = warnings
    if reference_errors:
        out["referenceErrors"] = reference_errors
    return out


@tool("foundry_update_task")
async def update_task(ctx: McpContext, args: dict[str, Any]) -> Any:
    company = ctx.auth.company_uuid
    task = await tasks.get_task_row(ctx.session, company, args["taskUuid"])
    if task is None:
        return _fail("Task not found")
    items = args.get("acceptanceCriteriaItems")
    if items is not None and not normalize_acceptance_criteria(items):
        return _fail(ACCEPTANCE_CRITERIA_REQUIRED_MESSAGE)
    status = args.get("status")
    if status:
        if not await is_assignment_owned_by_actor(ctx.session, ctx.auth, task.assigneeType, task.assigneeUuid):
            return _fail("Only the assignee can update task status")
        if not tasks.is_valid_task_status_transition(task.status, status):
            return _fail(f"Invalid status transition: {task.status} -> {status}")
        if status == "in_progress":
            check = await tasks.check_dependencies_resolved(ctx.session, task.uuid)
            if not check["resolved"]:
                lines = []
                for n, b in enumerate(check["blockers"], 1):
                    who = f"{b['assignee']['name']} [{b['assignee']['type']}]" if b["assignee"] else "none"
                    sess = (
                        f"session: {b['sessionCheckin']['sessionName']}" if b["sessionCheckin"] else "no active session"
                    )
                    lines.append(f'{n}. "{b["title"]}" (status: {b["status"]}, assignee: {who}, {sess})')
                head = f"Cannot move to in_progress: {len(check['blockers'])} dependencies not resolved."
                tip = "Tip: Use foundry_get_unblocked_tasks to find tasks you can start now."
                return _fail("\n".join([head, "", "Blockers:", *lines, "", tip]))
    task_uuid, project_uuid, current_status = task.uuid, task.projectUuid, task.status
    session_uuid, session_name = args.get("sessionUuid"), None
    if session_uuid:
        found = await agent_sessions.get_session(ctx.session, company, session_uuid)
        if found and found["agentUuid"] == ctx.auth.actor_uuid:
            session_name = found["name"]
            await agent_sessions.heartbeat_session(ctx.session, company, session_uuid)
    changes: dict[str, Any] = {k: args[k] for k in ("title", "description", "priority", "storyPoints") if k in args}
    if status:
        changes["status"] = status
    if "ideaUuid" in args:
        changes["ideaUuid"] = args["ideaUuid"] or None
    updated_status = current_status
    if changes:
        try:
            updated = await tasks.update_task(ctx.session, task, changes, ("agent", ctx.auth.actor_uuid))
        except ApiError as exc:
            return _fail(exc.message)
        updated_status = updated["status"]
    warnings: list[str] = []
    add_deps, remove_deps = args.get("addDependsOn"), args.get("removeDependsOn")
    for dep in add_deps or []:
        try:
            await tasks.add_task_dependency(ctx.session, company, task_uuid, dep)
        except ApiError as exc:
            await ctx.session.rollback()
            warnings.append(f'addDependsOn "{dep}": {exc.message}')
    for dep in remove_deps or []:
        try:
            fresh = await tasks.get_task_row(ctx.session, company, task_uuid)
            assert fresh is not None
            await tasks.remove_task_dependency(ctx.session, fresh, dep)
        except ApiError as exc:
            await ctx.session.rollback()
            warnings.append(f'removeDependsOn "{dep}": {exc.message}')
    if items is not None:
        await tasks.replace_acceptance_criteria(ctx.session, company, task_uuid, items)
    value: dict[str, Any] = {}
    if status:
        value["status"] = status
    if "title" in args:
        value["title"] = args["title"]
    if "description" in args:
        value["descriptionUpdated"] = True
    if "priority" in args:
        value["priority"] = args["priority"]
    if "storyPoints" in args:
        value["storyPoints"] = args["storyPoints"]
    if "ideaUuid" in args:
        value["ideaUuid"] = args["ideaUuid"] or None
    if items is not None:
        value["acceptanceCriteriaReplaced"] = True
    if add_deps is not None:
        value["addedDependencies"] = len(add_deps)
    if remove_deps is not None:
        value["removedDependencies"] = len(remove_deps)
    if status or changes or items is not None or add_deps is not None or remove_deps is not None:
        await create_activity(
            ctx.session,
            _agent_activity(
                ctx,
                project_uuid,
                "task",
                task_uuid,
                "status_changed" if status else "updated",
                value=value,
                session_uuid=session_uuid,
                session_name=session_name,
            ),
        )
    result: dict[str, Any] = {"uuid": task_uuid, "status": updated_status}
    if warnings:
        result["warnings"] = warnings
    return result


# ---- sessions --------------------------------------------------------------------------------------------------


async def _own_session(ctx: McpContext, uuid: str, denied: str) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    found = await agent_sessions.get_session(ctx.session, ctx.auth.company_uuid, uuid)
    if found is None:
        return None, _fail("Session not found")
    if found["agentUuid"] != ctx.auth.actor_uuid:
        return None, _fail(denied)
    return found, None


@tool("foundry_list_sessions")
async def list_sessions(ctx: McpContext, args: dict[str, Any]) -> Any:
    rows = await agent_sessions.list_agent_sessions(
        ctx.session, ctx.auth.company_uuid, ctx.auth.actor_uuid, args.get("status")
    )
    page, size, skip = _paging(args)
    keys = ["uuid", "name", "status", "agentUuid", "createdAt", "lastActiveAt", "closedAt"]
    return _page("sessions", rows[skip : skip + size], len(rows), page, size, keys)


@tool("foundry_get_session")
async def get_session(ctx: McpContext, args: dict[str, Any]) -> Any:
    found, error = await _own_session(ctx, args["sessionUuid"], "No permission to access this Session")
    return error or found


@tool("foundry_create_session")
async def create_session(ctx: McpContext, args: dict[str, Any]) -> Any:
    row = await agent_sessions.create_session(
        ctx.session, ctx.auth.company_uuid, ctx.auth.actor_uuid, args["name"], args.get("description")
    )
    return {"uuid": row["uuid"], "name": row["name"], "status": row["status"]}


@tool("foundry_close_session")
async def close_session(ctx: McpContext, args: dict[str, Any]) -> Any:
    _, error = await _own_session(ctx, args["sessionUuid"], "No permission to close this Session")
    if error:
        return error
    closed = await agent_sessions.close_session(ctx.session, ctx.auth.company_uuid, args["sessionUuid"])
    return {"uuid": closed["uuid"], "status": closed["status"]}


@tool("foundry_reopen_session")
async def reopen_session(ctx: McpContext, args: dict[str, Any]) -> Any:
    found, error = await _own_session(ctx, args["sessionUuid"], "No permission to reopen this Session")
    if error or found is None:
        return error
    if found["status"] != "closed":
        return _fail(f"Session is {found['status']}, only closed sessions can be reopened")
    reopened = await agent_sessions.reopen_session(ctx.session, ctx.auth.company_uuid, args["sessionUuid"])
    return {"uuid": reopened["uuid"], "status": reopened["status"]}


@tool("foundry_session_checkin_task")
async def session_checkin_task(ctx: McpContext, args: dict[str, Any]) -> Any:
    _, error = await _own_session(ctx, args["sessionUuid"], "No permission to operate this Session")
    if error:
        return error
    checkin = await agent_sessions.session_checkin_to_task(
        ctx.session, ctx.auth.company_uuid, args["sessionUuid"], args["taskUuid"]
    )
    return {"sessionUuid": args["sessionUuid"], "taskUuid": args["taskUuid"], "checkedInAt": checkin["checkinAt"]}


@tool("foundry_session_checkout_task")
async def session_checkout_task(ctx: McpContext, args: dict[str, Any]) -> Any:
    _, error = await _own_session(ctx, args["sessionUuid"], "No permission to operate this Session")
    if error:
        return error
    await agent_sessions.session_checkout_from_task(
        ctx.session, ctx.auth.company_uuid, args["sessionUuid"], args["taskUuid"]
    )
    return f"Successfully checked out from task {args['taskUuid']}"


@tool("foundry_session_heartbeat")
async def session_heartbeat(ctx: McpContext, args: dict[str, Any]) -> Any:
    _, error = await _own_session(ctx, args["sessionUuid"], "No permission to operate this Session")
    if error:
        return error
    await agent_sessions.heartbeat_session(ctx.session, ctx.auth.company_uuid, args["sessionUuid"])
    return f"Heartbeat successful: {to_iso(utcnow_ms())}"


# ---- developer ------------------------------------------------------------------------------------------------


async def _assigned_task(ctx: McpContext, task_uuid: str, denied: str) -> tuple[Any, dict[str, Any] | None]:
    task = await tasks.get_task_row(ctx.session, ctx.auth.company_uuid, task_uuid)
    if task is None:
        return None, _fail("Task not found")
    if not await is_assignment_owned_by_actor(ctx.session, ctx.auth, task.assigneeType, task.assigneeUuid):
        return None, _fail(denied)
    return task, None


@tool("foundry_claim_task")
async def claim_task(ctx: McpContext, args: dict[str, Any]) -> Any:
    company = ctx.auth.company_uuid
    task = await tasks.get_task_row(ctx.session, company, args["taskUuid"])
    if task is None:
        return _fail("Task not found")
    task_uuid, project_uuid = task.uuid, task.projectUuid
    try:
        await tasks.claim_task(
            ctx.session, task_uuid=task_uuid, company_uuid=company, assignee_type="agent",
            assignee_uuid=ctx.auth.actor_uuid,
        )  # fmt: skip
    except tasks.TaskAlreadyClaimedError:
        return _fail("Can only claim tasks with open status")
    value = {"assigneeType": "agent", "assigneeUuid": ctx.auth.actor_uuid}
    await create_activity(ctx.session, _agent_activity(ctx, project_uuid, "task", task_uuid, "assigned", value=value))
    full = await tasks.get_task(ctx.session, company, task_uuid) or {}
    return _claim_summary(
        full,
        "They must be verified to done by an admin or human before you can proceed.",
        "After you finish, an admin or human must verify this task to done to unblock them.",
    )


@tool("foundry_release_task")
async def release_task(ctx: McpContext, args: dict[str, Any]) -> Any:
    task, error = await _assigned_task(ctx, args["taskUuid"], "Only the assignee can release a task")
    if error:
        return error
    task_uuid, project_uuid = task.uuid, task.projectUuid
    try:
        updated = await tasks.release_task(ctx.session, task_uuid)
    except tasks.TaskNotClaimedError:
        return _fail("Can only release tasks with assigned status")
    await create_activity(ctx.session, _agent_activity(ctx, project_uuid, "task", task_uuid, "released"))
    return {"uuid": updated["uuid"], "status": updated["status"]}


@tool("foundry_submit_for_verify")
async def submit_for_verify(ctx: McpContext, args: dict[str, Any]) -> Any:
    task, error = await _assigned_task(ctx, args["taskUuid"], "Only the assignee can submit for verification")
    if error:
        return error
    if task.status != "in_progress":
        return _fail("Can only submit for verification from in_progress status")
    task_uuid, project_uuid = task.uuid, task.projectUuid
    updated = await tasks.update_task(ctx.session, task, {"status": "to_verify"}, ("agent", ctx.auth.actor_uuid))
    summary = args.get("summary")
    await create_activity(
        ctx.session,
        _agent_activity(
            ctx, project_uuid, "task", task_uuid, "submitted", value={"summary": summary} if summary else None
        ),
    )
    return {"uuid": updated["uuid"], "status": updated["status"]}


@tool("foundry_report_criteria_self_check")
async def report_criteria_self_check(ctx: McpContext, args: dict[str, Any]) -> Any:
    _, error = await _assigned_task(ctx, args["taskUuid"], "Only the assignee can self-check acceptance criteria")
    if error:
        return error
    return await tasks.report_criteria_self_check(
        ctx.session, ctx.auth.company_uuid, args["taskUuid"], args["criteria"], ("agent", ctx.auth.actor_uuid)
    )


@tool("foundry_report_work")
async def report_work(ctx: McpContext, args: dict[str, Any]) -> Any:
    task, error = await _assigned_task(ctx, args["taskUuid"], "Only the assignee can report work")
    if error:
        return error
    company, task_uuid, project_uuid, current = ctx.auth.company_uuid, task.uuid, task.projectUuid, task.status
    session_uuid, session_name = args.get("sessionUuid"), None
    if session_uuid:
        found = await agent_sessions.get_session(ctx.session, company, session_uuid)
        if found and found["agentUuid"] == ctx.auth.actor_uuid:
            session_name = found["name"]
            await agent_sessions.heartbeat_session(ctx.session, company, session_uuid)
    status = args.get("status")
    if status and tasks.is_valid_task_status_transition(current, status):
        await tasks.update_task(ctx.session, task, {"status": status}, ("agent", ctx.auth.actor_uuid))
    await comments.create_comment(
        ctx.session, company_uuid=company, target_type="task", target_uuid=task_uuid, content=args["report"],
        author_type="agent", author_uuid=ctx.auth.actor_uuid,
    )  # fmt: skip
    await create_activity(
        ctx.session,
        _agent_activity(
            ctx, project_uuid, "task", task_uuid, "comment_added",
            value={"report": args["report"], "statusUpdated": status or None},
            session_uuid=session_uuid, session_name=session_name,
        ),
    )  # fmt: skip
    return f"Work report recorded: {args['report']}"


# ---- admin ----------------------------------------------------------------------------------------------------


def _compact(value: Any) -> str:
    """JSON.stringify(value) with no indentation, as several legacy admin tools print."""
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def _task_status(task_uuid: str, status: str) -> str:
    return _compact({"uuid": task_uuid, "status": status})


async def _task_in_status(ctx: McpContext, task_uuid: str, status: str, verb: str) -> tuple[Any, dict[str, Any] | None]:
    task = await tasks.get_task_row(ctx.session, ctx.auth.company_uuid, task_uuid)
    if task is None:
        return None, _fail("Task not found")
    if task.status != status:
        return None, _fail(f"Can only {verb} Tasks in {status} status, current status: {task.status}")
    return task, None


@tool("foundry_admin_create_project")
async def admin_create_project(ctx: McpContext, args: dict[str, Any]) -> Any:
    if args.get("visibility") == "private" and not ctx.auth.owner_uuid:
        return _fail("An agent without an owner cannot create a private project")
    project = await projects.create_project(
        ctx.session, ctx.auth, name=args["name"], description=args.get("description") or None,
        group_uuid=args.get("groupUuid") or None, visibility=args.get("visibility"),
        created_by_uuid=ctx.auth.owner_uuid,
    )  # fmt: skip
    return _compact({"uuid": project["uuid"], "name": project["name"], "groupUuid": project.get("groupUuid")})


@tool("foundry_admin_approve_proposal")
async def admin_approve_proposal(ctx: McpContext, args: dict[str, Any]) -> Any:
    company = ctx.auth.company_uuid
    proposal = await proposals.get_proposal_row(ctx.session, company, args["proposalUuid"])
    if proposal is None:
        return _fail("Proposal not found")
    if proposal.status != "pending":
        return _fail(f"Can only approve pending Proposals, current status: {proposal.status}")
    project_uuid, note = proposal.projectUuid, args.get("reviewNote") or None
    updated = await proposals.approve_proposal(ctx.session, company, args["proposalUuid"], ctx.auth.actor_uuid, note)
    value = {"reviewNote": note} if note else None
    await create_activity(
        ctx.session, _agent_activity(ctx, project_uuid, "proposal", args["proposalUuid"], "approved", value=value)
    )
    result: dict[str, Any] = {"uuid": updated["uuid"], "status": updated["status"]}
    for key in ("materializedTasks", "materializedDocuments"):
        if updated.get(key):
            result[key] = updated[key]
    return result


@tool("foundry_admin_close_proposal")
async def admin_close_proposal(ctx: McpContext, args: dict[str, Any]) -> Any:
    company = ctx.auth.company_uuid
    proposal = await proposals.get_proposal_row(ctx.session, company, args["proposalUuid"])
    if proposal is None:
        return _fail("Proposal not found")
    if proposal.status != "pending":
        return _fail(f"Can only close pending Proposals, current status: {proposal.status}")
    project_uuid = proposal.projectUuid
    updated = await proposals.close_proposal(
        ctx.session, company, args["proposalUuid"], ctx.auth.actor_uuid, args["reviewNote"]
    )
    value = {"reviewNote": args["reviewNote"]}
    await create_activity(
        ctx.session, _agent_activity(ctx, project_uuid, "proposal", args["proposalUuid"], "closed", value=value)
    )
    return _compact({"uuid": updated["uuid"], "status": updated["status"]})


@tool("foundry_admin_verify_task")
async def admin_verify_task(ctx: McpContext, args: dict[str, Any]) -> Any:
    task, error = await _task_in_status(ctx, args["taskUuid"], "to_verify", "verify")
    if error:
        return error
    task_uuid, project_uuid = task.uuid, task.projectUuid
    gate = await tasks.check_acceptance_criteria_gate(ctx.session, task_uuid)
    if not gate["allowed"]:
        return _fail(f"Cannot verify task: {gate['reason']}")
    updated = await tasks.update_task(ctx.session, task, {"status": "done"}, ("agent", ctx.auth.actor_uuid))
    await create_activity(ctx.session, _agent_activity(ctx, project_uuid, "task", task_uuid, "verified"))
    return _task_status(updated["uuid"], updated["status"])


@tool("foundry_admin_reopen_task")
async def admin_reopen_task(ctx: McpContext, args: dict[str, Any]) -> Any:
    task, error = await _task_in_status(ctx, args["taskUuid"], "to_verify", "reopen")
    if error:
        return error
    task_uuid, project_uuid, force = task.uuid, task.projectUuid, args.get("force") is True
    if not force:
        check = await tasks.check_dependencies_resolved(ctx.session, task_uuid)
        if not check["resolved"]:
            blockers = check["blockers"]
            message = f"Task is blocked by {len(blockers)} unresolved dependency(ies). Use force=true to bypass."
            return _fail(_compact({"error": "blocked_by_dependencies", "message": message, "blockers": blockers}))
    updated = await tasks.update_task(ctx.session, task, {"status": "in_progress"}, ("agent", ctx.auth.actor_uuid))
    if force:
        value = {"status": "in_progress", "force": True}
        await create_activity(
            ctx.session, _agent_activity(ctx, project_uuid, "task", task_uuid, "force_status_change", value=value)
        )
    await create_activity(ctx.session, _agent_activity(ctx, project_uuid, "task", task_uuid, "reopened"))
    return _task_status(updated["uuid"], updated["status"])


@tool("foundry_mark_acceptance_criteria")
async def mark_acceptance_criteria(ctx: McpContext, args: dict[str, Any]) -> Any:
    return await tasks.mark_acceptance_criteria(
        ctx.session, ctx.auth.company_uuid, args["taskUuid"], args["criteria"], ("agent", ctx.auth.actor_uuid)
    )


@tool("foundry_admin_close_task")
async def admin_close_task(ctx: McpContext, args: dict[str, Any]) -> Any:
    task = await tasks.get_task_row(ctx.session, ctx.auth.company_uuid, args["taskUuid"])
    if task is None:
        return _fail("Task not found")
    if task.status == "closed":
        return _fail("Task is already in closed status")
    task_uuid, project_uuid = task.uuid, task.projectUuid
    updated = await tasks.update_task(ctx.session, task, {"status": "closed"}, ("agent", ctx.auth.actor_uuid))
    await create_activity(ctx.session, _agent_activity(ctx, project_uuid, "task", task_uuid, "closed"))
    return _task_status(updated["uuid"], updated["status"])


@tool("foundry_admin_delete_idea")
async def admin_delete_idea(ctx: McpContext, args: dict[str, Any]) -> Any:
    if await ideas.get_idea_row(ctx.session, ctx.auth.company_uuid, args["ideaUuid"]) is None:
        return _fail("Idea not found")
    await ideas.delete_idea(ctx.session, ctx.auth.company_uuid, args["ideaUuid"])
    return f"Idea {args['ideaUuid']} deleted"


@tool("foundry_admin_delete_task")
async def admin_delete_task(ctx: McpContext, args: dict[str, Any]) -> Any:
    task = await tasks.get_task_row(ctx.session, ctx.auth.company_uuid, args["taskUuid"])
    if task is None:
        return _fail("Task not found")
    await tasks.delete_task(ctx.session, task)
    return f"Task {args['taskUuid']} deleted"


@tool("foundry_admin_delete_document")
async def admin_delete_document(ctx: McpContext, args: dict[str, Any]) -> Any:
    doc = await documents.get_document_row(ctx.session, ctx.auth.company_uuid, args["documentUuid"])
    if doc is None:
        return _fail("Document not found")
    await documents.delete_document(ctx.session, doc)
    return f"Document {args['documentUuid']} deleted"


@tool("foundry_admin_create_project_group")
async def admin_create_project_group(ctx: McpContext, args: dict[str, Any]) -> Any:
    return await project_groups.create_project_group(
        ctx.session, group_auth(ctx.auth.company_uuid, ctx.auth), name=args["name"],
        description=args.get("description") or None, visibility=args.get("visibility"),
    )  # fmt: skip


@tool("foundry_admin_update_project_group")
async def admin_update_project_group(ctx: McpContext, args: dict[str, Any]) -> Any:
    actor, group_uuid = group_auth(ctx.auth.company_uuid, ctx.auth), args["groupUuid"]
    action, user_uuid, role = args.get("memberAction"), args.get("userUuid"), args.get("role")
    settings = [k for k in ("name", "description", "visibility") if k in args]
    if action:
        if (
            not user_uuid
            or (action != "remove" and not role)
            or settings
            or args.get("preview")
            or "confirmationToken" in args
        ):
            return _fail(
                "Member changes require userUuid (and role for add/update) "
                "and must be submitted separately from group settings"
            )
        if action == "remove":
            return await project_group_members.remove_group_member(ctx.session, actor, group_uuid, user_uuid)
        change = (
            project_group_members.add_group_member if action == "add" else project_group_members.update_group_member
        )
        return await change(ctx.session, actor, group_uuid, user_uuid, role or "")
    if user_uuid is not None or role is not None:
        return _fail("memberAction is required for member changes")
    if args.get("preview"):
        if "visibility" not in args or "name" in args or "description" in args:
            return _fail("Preview requires visibility and must be separate from settings changes")
        scope = AccessScope(ctx.session, actor)
        return await project_group_preview.get_group_visibility_preview(scope, group_uuid, args["visibility"])
    unset = project_groups.UNSET
    group = await project_groups.update_project_group(
        ctx.session, actor, group_uuid, name=args.get("name", unset), description=args.get("description", unset),
        visibility=args.get("visibility", unset), confirmation_token=args.get("confirmationToken"),
    )  # fmt: skip
    return group if group is not None else _fail("Project group not found")


@tool("foundry_admin_delete_project_group")
async def admin_delete_project_group(ctx: McpContext, args: dict[str, Any]) -> Any:
    deleted = await project_groups.delete_project_group(
        ctx.session, group_auth(ctx.auth.company_uuid, ctx.auth), args["groupUuid"], bool(args.get("deleteProjects"))
    )
    return f"Project group {args['groupUuid']} deleted" if deleted else _fail("Project group not found")


@tool("foundry_admin_move_project_to_group")
async def admin_move_project_to_group(ctx: McpContext, args: dict[str, Any]) -> Any:
    actor, group_uuid = group_auth(ctx.auth.company_uuid, ctx.auth), args["groupUuid"]
    if args.get("preview"):
        scope = AccessScope(ctx.session, actor)
        return await project_group_preview.get_project_group_move_preview(scope, args["projectUuid"], group_uuid)
    try:
        return await project_groups.move_project_to_group(
            ctx.session, actor, args["projectUuid"], group_uuid, args.get("confirmationToken", project_groups.UNSET)
        )
    except ApiError as exc:
        if exc.status == 404:
            return _fail("Project or project group not found")
        raise


# ---- pm: ideas, proposals, documents, references ---------------------------------------------------------------


def _message(exc: BaseException) -> str:
    return getattr(exc, "message", None) or str(exc) or "Unknown error"


async def _failed(ctx: McpContext, prefix: str, work: Any) -> Any:
    """Await `work`; any failure becomes the legacy `<prefix>: <message>` error result."""
    try:
        return await work
    except Exception as exc:
        await ctx.session.rollback()
        raise McpToolError(f"{prefix}: {_message(exc)}") from exc


@tool("foundry_claim_idea")
async def claim_idea(ctx: McpContext, args: dict[str, Any]) -> Any:
    company = ctx.auth.company_uuid
    idea = await ideas.get_idea_row(ctx.session, company, args["ideaUuid"])
    if idea is None:
        return _fail("Idea not found")
    idea_uuid, project_uuid = idea.uuid, idea.projectUuid
    try:
        updated = await ideas.claim_idea(
            ctx.session, company_uuid=company, idea_uuid=idea_uuid, assignee_type="agent",
            assignee_uuid=ctx.auth.actor_uuid, assigned_by_type=None, assigned_by_uuid=None, instance_uuid=None,
        )  # fmt: skip
    except ApiError as exc:
        if exc.code == "ALREADY_CLAIMED":
            return _fail("Can only claim Ideas with open status")
        raise
    value = {"assigneeType": "agent", "assigneeUuid": ctx.auth.actor_uuid}
    await create_activity(ctx.session, _agent_activity(ctx, project_uuid, "idea", idea_uuid, "assigned", value=value))
    return {"uuid": updated["uuid"], "status": updated["status"]}


@tool("foundry_release_idea")
async def release_idea(ctx: McpContext, args: dict[str, Any]) -> Any:
    company = ctx.auth.company_uuid
    idea = await ideas.get_idea_row(ctx.session, company, args["ideaUuid"])
    if idea is None:
        return _fail("Idea not found")
    if not await is_assignment_owned_by_actor(ctx.session, ctx.auth, idea.assigneeType, idea.assigneeUuid):
        return _fail("Only the assignee can release a claimed Idea")
    idea_uuid, project_uuid = idea.uuid, idea.projectUuid
    try:
        updated = await ideas.release_idea(ctx.session, company, idea_uuid)
    except ApiError as exc:
        if exc.status == 400:
            return _fail("Can only release Ideas with assigned status")
        raise
    await create_activity(ctx.session, _agent_activity(ctx, project_uuid, "idea", idea_uuid, "released"))
    return {"uuid": updated["uuid"], "status": updated["status"]}


@tool("foundry_pm_create_proposal")
async def pm_create_proposal(ctx: McpContext, args: dict[str, Any]) -> Any:
    company, project_uuid, input_uuids = ctx.auth.company_uuid, args["projectUuid"], args["inputUuids"]
    if await _project_missing(ctx, project_uuid):
        return _fail(_PROJECT_NOT_FOUND)
    warning = ""
    if args["inputType"] == "idea":
        check = await proposals.check_ideas_assignee(ctx.session, company, input_uuids, ctx.auth.actor_uuid, "agent")
        if not check["valid"]:
            return _fail("Can only create Proposals based on Ideas you have claimed")
        scope = AccessScope(ctx.session, group_auth(company, ctx.auth))
        availability = await proposals.check_ideas_availability(ctx.session, scope, input_uuids)
        if not availability["available"]:
            titles = ", ".join(f'"{u["proposalTitle"]}"' for u in availability["usedIdeas"])
            warning = f"\nNote: Idea is also referenced by existing Proposal(s): {titles}"
    proposal = await proposals.create_proposal(
        ctx.session, company_uuid=company, project_uuid=project_uuid, title=args["title"],
        description=args.get("description"), input_type=args["inputType"], input_uuids=input_uuids,
        document_drafts=None, task_drafts=None, created_by_uuid=ctx.auth.actor_uuid, created_by_type="agent",
    )  # fmt: skip
    refs = await references.create_references(
        ctx.session, company, "proposal", proposal["uuid"], args.get("references"), ("agent", ctx.auth.actor_uuid)
    )
    payload: dict[str, Any] = {"uuid": proposal["uuid"], "title": proposal["title"], "status": proposal["status"]}
    if refs["errors"]:
        payload["referenceErrors"] = refs["errors"]
    return dumps(payload) + warning


@tool("foundry_pm_validate_proposal")
async def pm_validate_proposal(ctx: McpContext, args: dict[str, Any]) -> Any:
    return await _failed(
        ctx, "Failed to validate Proposal",
        proposals.validate_proposal(ctx.session, ctx.auth.company_uuid, args["proposalUuid"]),
    )  # fmt: skip


@tool("foundry_pm_submit_proposal")
async def pm_submit_proposal(ctx: McpContext, args: dict[str, Any]) -> Any:
    result = await _failed(
        ctx,
        "Failed to submit Proposal",
        proposals.submit_proposal(ctx.session, ctx.auth.company_uuid, args["proposalUuid"]),
    )
    return {"uuid": result["uuid"], "status": result["status"]}


@tool("foundry_pm_create_document")
async def pm_create_document(ctx: McpContext, args: dict[str, Any]) -> Any:
    company = ctx.auth.company_uuid
    if await _project_missing(ctx, args["projectUuid"]):
        return _fail(_PROJECT_NOT_FOUND)
    proposal_uuid = args.get("proposalUuid")
    if proposal_uuid and await proposals.get_proposal_row(ctx.session, company, proposal_uuid) is None:
        return _fail("Proposal not found")
    doc = await documents.create_document(
        ctx.session, company_uuid=company, project_uuid=args["projectUuid"], doc_type=args["type"],
        title=args["title"], content=args.get("content") or None, proposal_uuid=proposal_uuid or None,
        created_by_uuid=ctx.auth.actor_uuid,
    )  # fmt: skip
    return {"uuid": doc["uuid"], "title": doc["title"], "type": doc["type"]}


@tool("foundry_pm_update_document")
async def pm_update_document(ctx: McpContext, args: dict[str, Any]) -> Any:
    doc = await documents.get_document_row(ctx.session, ctx.auth.company_uuid, args["documentUuid"])
    if doc is None:
        return _fail("Document not found")
    updated = await documents.update_document(
        ctx.session, doc, title=args.get("title"), content=args.get("content"), set_content="content" in args,
        increment_version=True,
    )  # fmt: skip
    return {"uuid": updated["uuid"], "version": updated["version"]}


@tool("foundry_add_reference")
async def add_reference(ctx: McpContext, args: dict[str, Any]) -> Any:
    return await _failed(
        ctx, "Failed to add reference",
        references.create_reference(
            ctx.session, ctx.auth.company_uuid, args["targetType"], args["targetUuid"], args["type"], args["url"],
            args["title"], args.get("notes"), "agent", ctx.auth.actor_uuid,
        ),
    )  # fmt: skip


@tool("foundry_update_reference")
async def update_reference(ctx: McpContext, args: dict[str, Any]) -> Any:
    changes: dict[str, Any] = {k: args[k] for k in ("type", "url", "title", "notes") if k in args}
    return await _failed(
        ctx,
        "Failed to update reference",
        references.update_reference(ctx.session, ctx.auth.company_uuid, args["uuid"], changes),
    )


@tool("foundry_remove_reference")
async def remove_reference(ctx: McpContext, args: dict[str, Any]) -> Any:
    await _failed(
        ctx, "Failed to remove reference", references.delete_reference(ctx.session, ctx.auth.company_uuid, args["uuid"])
    )
    return {"uuid": args["uuid"], "action": "reference_removed"}


def _draft_result(proposal: dict[str, Any], key: str, action: str) -> dict[str, Any]:
    drafts = proposal.get(key) or []
    new = drafts[-1] if drafts else None
    return {
        "proposalUuid": proposal["uuid"], "action": action,
        "draftUuid": new.get("uuid") if new else None, "draftTitle": new.get("title") if new else None,
    }  # fmt: skip


@tool("foundry_pm_add_document_draft")
async def pm_add_document_draft(ctx: McpContext, args: dict[str, Any]) -> Any:
    draft = {k: args[k] for k in ("type", "title", "content")}
    result = await _failed(
        ctx, "Failed to add document draft",
        proposals.add_document_draft(ctx.session, ctx.auth.company_uuid, args["proposalUuid"], draft),
    )  # fmt: skip
    return _draft_result(result, "documentDrafts", "document_draft_added")


_TASK_DRAFT_FIELDS = (
    "title", "description", "storyPoints", "priority", "acceptanceCriteriaItems", "dependsOnDraftUuids", "kind",
)  # fmt: skip


@tool("foundry_pm_add_task_draft")
async def pm_add_task_draft(ctx: McpContext, args: dict[str, Any]) -> Any:
    draft = {k: args[k] for k in _TASK_DRAFT_FIELDS if k in args}
    result = await _failed(
        ctx, "Failed to add task draft",
        proposals.add_task_draft(ctx.session, ctx.auth.company_uuid, args["proposalUuid"], draft),
    )  # fmt: skip
    return _draft_result(result, "taskDrafts", "task_draft_added")


@tool("foundry_pm_update_document_draft")
async def pm_update_document_draft(ctx: McpContext, args: dict[str, Any]) -> Any:
    updates: dict[str, Any] = {k: args[k] for k in ("type", "title", "content") if k in args}
    company, proposal_uuid, draft_uuid = ctx.auth.company_uuid, args["proposalUuid"], args["draftUuid"]
    proposal = await _failed(
        ctx, "Failed to update document draft",
        proposals.update_document_draft(ctx.session, company, proposal_uuid, draft_uuid, updates),
    )  # fmt: skip
    return {"proposalUuid": proposal["uuid"], "draftUuid": args["draftUuid"], "action": "document_draft_updated"}


@tool("foundry_pm_update_task_draft")
async def pm_update_task_draft(ctx: McpContext, args: dict[str, Any]) -> Any:
    updates: dict[str, Any] = {k: args[k] for k in _TASK_DRAFT_FIELDS if k in args}
    company, proposal_uuid, draft_uuid = ctx.auth.company_uuid, args["proposalUuid"], args["draftUuid"]
    proposal = await _failed(
        ctx, "Failed to update task draft",
        proposals.update_task_draft(ctx.session, company, proposal_uuid, draft_uuid, updates),
    )  # fmt: skip
    return {"proposalUuid": proposal["uuid"], "draftUuid": args["draftUuid"], "action": "task_draft_updated"}


@tool("foundry_pm_remove_document_draft")
async def pm_remove_document_draft(ctx: McpContext, args: dict[str, Any]) -> Any:
    proposal = await _failed(
        ctx, "Failed to remove document draft",
        proposals.remove_document_draft(ctx.session, ctx.auth.company_uuid, args["proposalUuid"], args["draftUuid"]),
    )  # fmt: skip
    return {"proposalUuid": proposal["uuid"], "draftUuid": args["draftUuid"], "action": "document_draft_removed"}


@tool("foundry_pm_remove_task_draft")
async def pm_remove_task_draft(ctx: McpContext, args: dict[str, Any]) -> Any:
    proposal = await _failed(
        ctx, "Failed to remove task draft",
        proposals.remove_task_draft(ctx.session, ctx.auth.company_uuid, args["proposalUuid"], args["draftUuid"]),
    )  # fmt: skip
    return {"proposalUuid": proposal["uuid"], "draftUuid": args["draftUuid"], "action": "task_draft_removed"}


def _claim_summary(full: dict[str, Any], blocked: str, waiting_text: str) -> dict[str, Any]:
    compact: dict[str, Any] = {k: full.get(k) for k in ("uuid", "title", "description", "status")}
    for key in ("acceptanceCriteriaItems", "dependsOn", "dependedBy"):
        if full.get(key):
            compact[key] = full[key]
    hints: list[str] = []
    unfinished = [d for d in full.get("dependsOn") or [] if d["status"] not in ("done", "closed")]
    if unfinished:
        names = ", ".join(f'"{d["title"]}" ({d["status"]})' for d in unfinished)
        hints.append(f"⚠ BLOCKED: This task depends on unfinished tasks: {names}. {blocked}")
    waiting = [d for d in full.get("dependedBy") or [] if d["status"] not in ("done", "closed")]
    if waiting:
        names = ", ".join(f'"{d["title"]}"' for d in waiting)
        hints.append(f"IMPORTANT: Downstream tasks are waiting on this one: {names}. {waiting_text}")
    if hints:
        compact["_hints"] = hints
    return compact


@tool("foundry_pm_assign_task")
async def pm_assign_task(ctx: McpContext, args: dict[str, Any]) -> Any:
    company, agent_uuid, instance_uuid = ctx.auth.company_uuid, args["agentUuid"], args.get("instanceUuid")
    task = await tasks.get_task_row(ctx.session, company, args["taskUuid"])
    if task is None:
        return _fail("Task not found")
    if task.status not in ("open", "assigned"):
        return _fail(f"Can only assign tasks with open or assigned status, current status: {task.status}")
    task_uuid, project_uuid = task.uuid, task.projectUuid
    agent = (
        await ctx.session.execute(select(Agent).where(Agent.uuid == agent_uuid, Agent.companyUuid == company))
    ).scalar_one_or_none()
    if agent is None:
        return _fail("Target Agent not found")
    if "task:write" not in compute_effective_permissions(agent.roles, agent.permissions):
        return _fail(f'Agent "{agent.name}" does not have task:write permission')
    agent_name = agent.name  # noqa: F841 - read before commits expire the row
    try:
        await tasks.claim_task(
            ctx.session, task_uuid=task_uuid, company_uuid=company, assignee_type="agent", assignee_uuid=agent_uuid,
            assigned_by_type="agent", assigned_by_uuid=ctx.auth.actor_uuid, instance_uuid=instance_uuid,
        )  # fmt: skip
    except tasks.TaskAlreadyClaimedError:
        return _fail("Task is already claimed and cannot be assigned")
    except ApiError as exc:
        if exc.message == "Agent instance not found":
            return _fail("Agent instance not found")
        raise
    has_instance = instance_uuid is not None
    value: dict[str, Any] = {
        "assigneeType": "agent_instance" if has_instance else "agent",
        "assigneeUuid": instance_uuid if has_instance else agent_uuid,
        "agentUuid": agent_uuid,
        "assignedBy": ctx.auth.actor_uuid,
    }
    if has_instance:
        value["instanceUuid"] = instance_uuid
    await create_activity(ctx.session, _agent_activity(ctx, project_uuid, "task", task_uuid, "assigned", value=value))
    full = await tasks.get_task(ctx.session, company, task_uuid) or {}
    return _claim_summary(
        full,
        "They must be verified to done by an admin or human before work can proceed.",
        "After completion, an admin or human must verify this task to done to unblock them.",
    )


@tool("foundry_pm_assign_idea")
async def pm_assign_idea(ctx: McpContext, args: dict[str, Any]) -> Any:
    company, idea_uuid = ctx.auth.company_uuid, args["ideaUuid"]
    assignee_type, assignee_uuid, instance_uuid = args["assigneeType"], args["assigneeUuid"], args.get("instanceUuid")
    idea = await ideas.get_idea_row(ctx.session, company, idea_uuid)
    if idea is None:
        return _fail("Idea not found")
    project_uuid, current_type, current_uuid = idea.projectUuid, idea.assigneeType, idea.assigneeUuid
    if assignee_type == "agent":
        agent = (
            await ctx.session.execute(select(Agent).where(Agent.uuid == assignee_uuid, Agent.companyUuid == company))
        ).scalar_one_or_none()
        if agent is None:
            return _fail("Target Agent not found")
        if "idea:write" not in compute_effective_permissions(agent.roles, agent.permissions):
            return _fail(f'Agent "{agent.name}" does not have idea:write permission')
    else:
        if instance_uuid is not None:
            return _fail('instanceUuid is only valid when assigneeType is "agent"')
        user_company = await ctx.session.scalar(select(User.companyUuid).where(User.uuid == assignee_uuid))
        if user_company != company:
            return _fail("Target User not found")
    fixed: dict[str, Any] | None = None
    if assignee_type == "agent" and ctx.auth.owner_uuid:
        resolved = await resolve_project_agent_cwd_target(
            ctx.session, company, ctx.auth.owner_uuid, project_uuid, assignee_uuid
        )
        fixed = resolved if resolved["source"] == "project_fixed" else None
    effective_instance = (fixed["agentInstanceUuid"] if fixed else instance_uuid) if assignee_type == "agent" else None
    current_agent = (
        await resolve_assignee_agent_uuid(ctx.session, company, current_type, current_uuid)
        if assignee_type == "agent"
        else None
    )
    emit_assigned = assignee_type != "agent" or current_agent != assignee_uuid
    try:
        updated = await ideas.claim_idea(
            ctx.session, company_uuid=company, idea_uuid=idea_uuid, assignee_type=assignee_type,
            assignee_uuid=assignee_uuid, assigned_by_type="agent", assigned_by_uuid=ctx.auth.actor_uuid,
            instance_uuid=effective_instance,
        )  # fmt: skip
    except ApiError as exc:
        if exc.message == "Agent instance not found":
            return _fail("Agent instance not found")
        raise
    if fixed:
        await ctx.session.execute(
            update(Idea)
            .where(Idea.uuid == idea_uuid)
            .values(cwdSource=fixed["source"], cwdHost=fixed["host"], runtimeCwd=fixed["cwd"])
        )
        await ctx.session.commit()
    if emit_assigned:
        value: dict[str, Any] = {"assigneeType": assignee_type, "assigneeUuid": assignee_uuid}
        if effective_instance is not None:
            value["instanceUuid"] = effective_instance
        if fixed:
            value |= {
                "resolvedCwdSource": fixed["source"], "resolvedCwdHost": fixed["host"],
                "resolvedRuntimeCwd": fixed["cwd"],
            }  # fmt: skip
        await create_activity(
            ctx.session, _agent_activity(ctx, project_uuid, "idea", idea_uuid, "assigned", value=value)
        )
    assignee = updated.get("assignee")
    target = (
        {
            "instanceUuid": effective_instance,
            "resolvedCwdSource": fixed["source"] if fixed else None,
            "resolvedCwdHost": fixed["host"] if fixed else None,
            "resolvedRuntimeCwd": fixed["cwd"] if fixed else None,
        }
        if assignee_type == "agent"
        else None
    )
    return {
        "uuid": updated["uuid"],
        "status": updated["status"],
        "assignee": {"type": assignee["type"], "uuid": assignee["uuid"]} if assignee else None,
        "wakeRequested": assignee_type == "agent" and emit_assigned,
        "target": target,
    }


@tool("foundry_pm_start_elaboration")
async def pm_start_elaboration(ctx: McpContext, args: dict[str, Any]) -> Any:
    return await _failed(
        ctx, "Failed to start elaboration",
        elaboration.start_elaboration(
            ctx.session, company_uuid=ctx.auth.company_uuid, idea_uuid=args["ideaUuid"],
            actor_uuid=ctx.auth.actor_uuid, actor_type="agent", depth=args["depth"], questions=args["questions"],
        ),
    )  # fmt: skip


@tool("foundry_pm_validate_elaboration")
async def pm_validate_elaboration(ctx: McpContext, args: dict[str, Any]) -> Any:
    admin = "idea:admin" in ctx.auth.permissions
    return await _failed(
        ctx, "Failed to resolve elaboration",
        elaboration.resolve_elaboration(
            ctx.session, company_uuid=ctx.auth.company_uuid, idea_uuid=args["ideaUuid"],
            actor_uuid=ctx.auth.actor_uuid, actor_type="agent", actor_is_idea_admin=admin,
        ),
    )  # fmt: skip


@tool("foundry_pm_skip_elaboration")
async def pm_skip_elaboration(ctx: McpContext, args: dict[str, Any]) -> Any:
    admin = "idea:admin" in ctx.auth.permissions
    await _failed(
        ctx, "Failed to skip elaboration",
        elaboration.skip_elaboration(
            ctx.session, company_uuid=ctx.auth.company_uuid, idea_uuid=args["ideaUuid"],
            actor_uuid=ctx.auth.actor_uuid, actor_type="agent", reason=args["reason"], actor_is_idea_admin=admin,
        ),
    )  # fmt: skip
    return {"ideaUuid": args["ideaUuid"], "action": "elaboration_skipped", "reason": args["reason"]}


@tool("foundry_move_idea")
async def move_idea(ctx: McpContext, args: dict[str, Any]) -> Any:
    company, actor = ctx.auth.company_uuid, group_auth(ctx.auth.company_uuid, ctx.auth)
    scope = AccessScope(ctx.session, actor)
    try:
        await require_entity_access(scope, "idea", args["ideaUuid"], "editor")
        try:
            await require_project_access(scope, args["targetProjectUuid"], "editor")
        except ProjectNotFoundError:
            return _fail("Target project not found")
        updated = await idea_move.move_idea(
            ctx.session, company, args["ideaUuid"], args["targetProjectUuid"], ("agent", ctx.auth.actor_uuid)
        )
    except Exception as exc:
        await ctx.session.rollback()
        blocked = (getattr(exc, "details", None) or {}).get("blockedAssignees") if hasattr(exc, "details") else None
        text = idea_move.format_blocked_assignees_message(blocked) if blocked else _message(exc)
        return _fail(f"Failed to move Idea: {text}")
    return {"uuid": updated["uuid"], "project": updated["project"], "moved": updated["moved"]}


async def _own_or_admin_proposal(
    ctx: McpContext, proposal_uuid: str, verb: str, status: str
) -> tuple[Any, dict[str, Any] | None]:
    proposal = await proposals.get_proposal_row(ctx.session, ctx.auth.company_uuid, proposal_uuid)
    if proposal is None:
        return None, _fail("Proposal not found")
    if "proposal:admin" not in ctx.auth.permissions and proposal.createdByUuid != ctx.auth.actor_uuid:
        return None, _fail(f"You can only {verb} your own proposals")
    if proposal.status != status:
        return None, _fail(f"Can only {verb} {status} Proposals, current status: {proposal.status}")
    return proposal, None


@tool("foundry_pm_reject_proposal")
async def pm_reject_proposal(ctx: McpContext, args: dict[str, Any]) -> Any:
    proposal, error = await _own_or_admin_proposal(ctx, args["proposalUuid"], "reject", "pending")
    if error:
        return error
    project_uuid = proposal.projectUuid
    updated = await proposals.reject_proposal(
        ctx.session, ctx.auth.company_uuid, args["proposalUuid"], ctx.auth.actor_uuid, args["reviewNote"]
    )
    value = {"reviewNote": args["reviewNote"]}
    await create_activity(
        ctx.session,
        _agent_activity(ctx, project_uuid, "proposal", args["proposalUuid"], "rejected_to_draft", value=value),
    )
    return _compact({"uuid": updated["uuid"], "status": updated["status"]})


@tool("foundry_pm_revoke_proposal")
async def pm_revoke_proposal(ctx: McpContext, args: dict[str, Any]) -> Any:
    proposal, error = await _own_or_admin_proposal(ctx, args["proposalUuid"], "revoke", "approved")
    if error:
        return error
    project_uuid, note = proposal.projectUuid, args.get("reviewNote")
    result = await proposals.revoke_proposal(
        ctx.session, ctx.auth.company_uuid, args["proposalUuid"], ctx.auth.actor_uuid, note
    )
    value = {
        "reviewNote": note,
        "closedTaskCount": len(result["closedTasks"]),
        "deletedDocumentCount": len(result["deletedDocuments"]),
    }
    await create_activity(
        ctx.session, _agent_activity(ctx, project_uuid, "proposal", args["proposalUuid"], "revoked", value=value)
    )
    return {
        "uuid": result["proposalUuid"], "status": "draft", "closedTasks": result["closedTasks"],
        "deletedDocuments": result["deletedDocuments"],
    }  # fmt: skip


@tool("foundry_pm_create_idea")
async def pm_create_idea(ctx: McpContext, args: dict[str, Any]) -> Any:
    company = ctx.auth.company_uuid
    if await _project_missing(ctx, args["projectUuid"]):
        return _fail(_PROJECT_NOT_FOUND)
    idea = await _failed(
        ctx, "Failed to create Idea",
        ideas.create_idea(
            ctx.session, company_uuid=company, project_uuid=args["projectUuid"], title=args["title"],
            content=args.get("content") or None, attachments=None, created_by_uuid=ctx.auth.actor_uuid,
            parent_uuid=args.get("parentUuid"), is_container=args.get("isContainer"),
        ),
    )  # fmt: skip
    refs = await references.create_references(
        ctx.session, company, "idea", idea["uuid"], args.get("references"), ("agent", ctx.auth.actor_uuid)
    )
    payload: dict[str, Any] = {"uuid": idea["uuid"], "title": idea["title"], "parentUuid": idea.get("parentUuid")}
    if refs["errors"]:
        payload["referenceErrors"] = refs["errors"]
    return _compact(payload)


@tool("foundry_edit_idea")
async def edit_idea(ctx: McpContext, args: dict[str, Any]) -> Any:
    fields = ("title", "content", "parentUuid", "isContainer")
    if not any(k in args for k in fields):
        return _fail("Provide at least one of title, content, parentUuid, or isContainer to edit.")
    company = ctx.auth.company_uuid
    existing = await ideas.get_idea_row(ctx.session, company, args["ideaUuid"])
    if existing is None:
        return _fail("Idea not found")
    title, parent = existing.title, existing.parentUuid
    actor = ("agent", ctx.auth.actor_uuid)
    try:
        if "parentUuid" in args:
            reparented = await ideas.set_idea_parent(ctx.session, company, args["ideaUuid"], args["parentUuid"], actor)
            parent = reparented.get("parentUuid")
        data: dict[str, Any] = {k: args[k] for k in ("title", "isContainer") if k in args}
        if "content" in args:
            data["content"] = args["content"] or None
        if data:
            title = (await ideas.update_idea(ctx.session, company, args["ideaUuid"], data, actor))["title"]
    except Exception as exc:
        await ctx.session.rollback()
        return _fail(f"Failed to edit Idea: {_message(exc)}")
    return _compact({"uuid": args["ideaUuid"], "title": title, "parentUuid": parent})
