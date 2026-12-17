"""Structured Team review requests (foundry_request_review); port of src/services/review-request.service.ts.

The only route that wakes a reviewer into a purpose-scoped `review:<type>:<uuid>` session: the server validates the
request, posts the human-readable envelope as an ordinary comment, and threads the review anchor to the named
reviewer's wake alone. Callers: the MCP handler. Failures raise `ReviewRequestError` (message shown as
"Review request rejected: ...").
"""

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.schema import Agent, Idea, Proposal, Task
from app.services.activity import ActivityParams, create_activity
from app.services.actor_identity import resolve_assignee_agent_uuid
from app.services.comments import create_comment
from app.services.idea_team import resolve_state
from app.services.lineage import resolve_direct_idea_uuid
from app.services.project_access import filter_recipients_by_project_access

_KIND = {"task": "task", "proposal": "proposal", "idea": "code"}


class ReviewRequestError(Exception):
    pass


async def _agent_name(session: AsyncSession, company: str, uuid: str | None) -> str:
    if not uuid:
        return "unknown"
    name = (
        await session.execute(select(Agent.name).where(Agent.uuid == uuid, Agent.companyUuid == company))
    ).scalar_one_or_none()
    return name or "unknown"


async def _target(session: AsyncSession, company: str, target_type: str, uuid: str) -> dict[str, Any] | None:
    model: Any = {"task": Task, "proposal": Proposal, "idea": Idea}[target_type]
    cols = [model.projectUuid, model.title]
    if target_type == "task":
        cols += [Task.assigneeType, Task.assigneeUuid]
    row = (await session.execute(select(*cols).where(model.uuid == uuid, model.companyUuid == company))).first()
    return dict(row._mapping) if row else None


async def request_review(
    session: AsyncSession,
    *,
    company_uuid: str,
    actor_uuid: str,
    target_type: str,
    target_uuid: str,
    reviewer_uuid: str,
    round_: int,
    note: str | None = None,
) -> dict[str, Any]:
    if not 1 <= round_ <= 3:
        raise ReviewRequestError("round must be an integer from 1 to 3")
    if reviewer_uuid == actor_uuid:
        raise ReviewRequestError(
            "reviewer must be a different agent; review your own work in a fresh sub-agent instead"
        )
    target = await _target(session, company_uuid, target_type, target_uuid)
    if target is None:
        raise ReviewRequestError(f"{target_type} {target_uuid} not found")
    project_uuid, title = target["projectUuid"], target["title"]
    idea_uuid = await resolve_direct_idea_uuid(session, company_uuid, target_type, target_uuid)
    if not idea_uuid:
        raise ReviewRequestError(f"{target_type} {target_uuid} has no direct Idea; review requests need Idea lineage")
    reviewer = (
        await session.execute(
            select(Agent.uuid, Agent.name).where(Agent.uuid == reviewer_uuid, Agent.companyUuid == company_uuid)
        )
    ).first()
    if reviewer is None:
        raise ReviewRequestError(f"reviewer agent {reviewer_uuid} not found")
    reviewer_id, reviewer_name = reviewer.uuid, reviewer.name
    allowed = await filter_recipients_by_project_access(
        session, company_uuid, project_uuid, [("agent", reviewer_id)], key=lambda r: r
    )
    if not allowed:
        raise ReviewRequestError(f"reviewer {reviewer_name} has no access to this project")

    # Recipients come from authoritative assignments; unresolved ones are a repair problem for the caller.
    idea = (
        await session.execute(
            select(Idea.assigneeType, Idea.assigneeUuid).where(Idea.uuid == idea_uuid, Idea.companyUuid == company_uuid)
        )
    ).first()
    orchestrator = await resolve_assignee_agent_uuid(
        session, company_uuid, idea.assigneeType if idea else None, idea.assigneeUuid if idea else None
    )
    if not orchestrator:
        raise ReviewRequestError(
            f"Idea {idea_uuid} has no agent orchestrator to receive the verdict; assign the Idea first"
        )
    fail_uuid, fail_role = orchestrator, "the orchestrator"
    if target_type == "task":
        developer = await resolve_assignee_agent_uuid(
            session, company_uuid, target.get("assigneeType"), target.get("assigneeUuid")
        )
        if not developer:
            raise ReviewRequestError(
                f"task {target_uuid} has no agent developer to receive a FAIL; assign the task first"
            )
        fail_uuid, fail_role = developer, "the task developer"
    elif target_type == "proposal":
        state = await resolve_state(session, company_uuid, idea_uuid)
        if state and state.active and state.product_agent_uuid:
            fail_uuid, fail_role = state.product_agent_uuid, "the product delegate"

    kind = _KIND[target_type]
    lines = [
        f"Team review request — {kind}, round {round_}",
        f"Target: {target_type} {target_uuid} ({title})",
        f"Reviewer protocol: load your host's installed {kind}-reviewer instructions",
        f"Reviewer: @[{reviewer_name}](agent:{reviewer_id})",
        f"Expected recipient on PASS / PASS WITH NOTES: {await _agent_name(session, company_uuid, orchestrator)}"
        f" (agent {orchestrator}), the orchestrator",
        f"Expected recipient on FAIL: {await _agent_name(session, company_uuid, fail_uuid)}"
        f" (agent {fail_uuid}), {fail_role}",
    ]
    if note and note.strip():
        lines += ["", note.strip()]
    session_id = f"review:{target_type}:{target_uuid}"
    comment = await create_comment(
        session,
        company_uuid=company_uuid,
        target_type=target_type,
        target_uuid=target_uuid,
        content="\n".join(lines),
        author_type="agent",
        author_uuid=actor_uuid,
        review_anchor={"agentUuid": reviewer_id, "sessionAnchorHint": session_id},
    )
    dispatch = comment.get("reviewDispatch")
    if not dispatch:
        raise ReviewRequestError(
            f"request comment {comment['uuid']} was posted but reviewer {reviewer_name} could not be notified;"
            " no review was dispatched"
        )
    if not dispatch["turnUuid"] or dispatch["sessionId"] != session_id:
        raise ReviewRequestError(
            f"request comment {comment['uuid']} was posted but no review wake was queued for {reviewer_name}"
            " (reviewer offline, notify-only, or wake creation failed); no review was dispatched"
            " — retry when the reviewer is online"
        )
    value = {
        "kind": kind, "round": round_, "reviewerUuid": reviewer_id, "commentUuid": comment["uuid"],
        "sessionId": session_id, "turnUuid": dispatch["turnUuid"],
    }  # fmt: skip
    await create_activity(
        session,
        ActivityParams(
            company_uuid, project_uuid, target_type, target_uuid, "agent", actor_uuid, "review_requested", value
        ),
    )
    return {
        "commentUuid": comment["uuid"], "targetType": target_type, "targetUuid": target_uuid,
        "reviewerUuid": reviewer_id, "round": round_, "sessionId": session_id, "turnUuid": dispatch["turnUuid"],
    }  # fmt: skip
