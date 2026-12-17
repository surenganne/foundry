"""Project resource graph (idea / proposal / task / document nodes + lineage / derive / depends edges).

Port of src/services/resource-graph.service.ts. Callers: app/api/project_views.py. Reads Idea, Proposal, Task, Document,
TaskDependency rows scoped by (companyUuid, projectUuid); edges whose endpoints fall outside the project are dropped.
Rows are read in insertion order (`id`), which is what Postgres returns for the legacy un-ordered queries in practice.
"""

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.schema import Document, Idea, Proposal, Task, TaskDependency
from app.services.idea_status import compute_derived_status
from app.services.idea_task_context import IdeaTaskContext

STATUS_UNKNOWN = "unknown"  # graph/node-status.ts STATUS_UNKNOWN_SENTINEL


def _ids(proposal: Proposal) -> list[str]:
    raw = proposal.inputUuids
    return [u for u in raw if isinstance(u, str)] if isinstance(raw, list) else []


async def get_project_resource_graph(session: AsyncSession, company_uuid: str, project_uuid: str) -> dict[str, Any]:
    scope = (company_uuid, project_uuid)
    ideas = (
        await session.scalars(
            select(Idea).where(Idea.companyUuid == scope[0], Idea.projectUuid == scope[1]).order_by(Idea.id)
        )
    ).all()
    proposals = (
        await session.scalars(
            select(Proposal)
            .where(Proposal.companyUuid == scope[0], Proposal.projectUuid == scope[1])
            .order_by(Proposal.id)
        )
    ).all()
    tasks = (
        await session.scalars(
            select(Task).where(Task.companyUuid == scope[0], Task.projectUuid == scope[1]).order_by(Task.id)
        )
    ).all()
    documents = (
        await session.scalars(
            select(Document)
            .where(Document.companyUuid == scope[0], Document.projectUuid == scope[1])
            .order_by(Document.id)
        )
    ).all()
    task_uuids = {t.uuid for t in tasks}
    deps = (
        await session.execute(
            select(TaskDependency.taskUuid, TaskDependency.dependsOnUuid)
            .join(Task, Task.uuid == TaskDependency.taskUuid)
            .where(Task.companyUuid == scope[0], Task.projectUuid == scope[1])
            .order_by(TaskDependency.id)
        )
    ).all()
    idea_uuids = {i.uuid for i in ideas}
    proposal_uuids = {p.uuid for p in proposals}

    latest_approved: dict[str, Proposal] = {}
    pending_ideas: set[str] = set()
    for p in proposals:
        if p.inputType != "idea" or p.status not in ("pending", "approved"):
            continue
        for idea_uuid in _ids(p):
            if p.status == "pending":
                pending_ideas.add(idea_uuid)
            elif idea_uuid not in latest_approved or p.createdAt > latest_approved[idea_uuid].createdAt:
                latest_approved[idea_uuid] = p
    by_proposal: dict[str, list[str]] = {}
    linked: dict[str, list[str]] = {}
    for t in tasks:
        if t.proposalUuid:
            by_proposal.setdefault(t.proposalUuid, []).append(t.status)
        if t.ideaUuid:
            linked.setdefault(t.ideaUuid, []).append(t.status)

    nodes: list[dict[str, Any]] = []
    for i in ideas:
        approved = latest_approved.get(i.uuid)
        ctx = IdeaTaskContext(
            has_pending_proposal=i.uuid in pending_ideas,
            has_approved_proposal=approved is not None,
            proposal_task_statuses=by_proposal.get(approved.uuid, []) if approved else [],
            linked_task_statuses=linked.get(i.uuid, []),
        )
        derived = compute_derived_status(i.status, i.elaborationStatus, ctx)
        nodes.append(
            {
                "uuid": i.uuid,
                "type": "idea",
                "title": i.title,
                "status": derived.badge or STATUS_UNKNOWN,
                "parentIdeaUuid": i.parentUuid,
            }
        )
    for p in proposals:
        sources = [u for u in _ids(p) if u in idea_uuids] if p.inputType == "idea" else []
        nodes.append(
            {"uuid": p.uuid, "type": "proposal", "title": p.title, "status": p.status, "sourceIdeaUuids": sources}
        )
    for t in tasks:
        nodes.append(
            {
                "uuid": t.uuid,
                "type": "task",
                "title": t.title,
                "status": t.status,
                "proposalUuid": t.proposalUuid,
                "ideaUuid": t.ideaUuid,
            }
        )
    for d in documents:
        nodes.append(
            {"uuid": d.uuid, "type": "document", "title": d.title, "status": d.type, "proposalUuid": d.proposalUuid}
        )

    edges: list[dict[str, str]] = []

    def edge(frm: str, to: str, kind: str) -> None:
        edges.append({"from": frm, "to": to, "kind": kind})

    for i in ideas:
        if i.parentUuid and i.parentUuid in idea_uuids:
            edge(i.parentUuid, i.uuid, "lineage")
    for p in proposals:
        if p.inputType == "idea":
            for idea_uuid in _ids(p):
                if idea_uuid in idea_uuids:
                    edge(idea_uuid, p.uuid, "derive")

    local = [(a, b) for a, b in deps if a in task_uuids and b in task_uuids]

    def blocked(group_of: dict[str, str | None]) -> set[str]:
        """Tasks with a prerequisite inside the same non-null group: reached via `depends`, not a direct derive edge."""
        return {a for a, b in local if group_of.get(a) is not None and group_of.get(b) == group_of.get(a)}

    blocked_p = blocked({t.uuid: t.proposalUuid for t in tasks})
    blocked_i = blocked({t.uuid: t.ideaUuid for t in tasks})
    for t in tasks:
        if t.proposalUuid and t.proposalUuid in proposal_uuids and t.uuid not in blocked_p:
            edge(t.proposalUuid, t.uuid, "derive")
    for t in tasks:
        if t.ideaUuid and t.ideaUuid in idea_uuids and t.uuid not in blocked_i:
            edge(t.ideaUuid, t.uuid, "derive")
    for d in documents:
        if d.proposalUuid and d.proposalUuid in proposal_uuids:
            edge(d.proposalUuid, d.uuid, "derive")
    for a, b in local:
        edge(b, a, "depends")
    return {"nodes": nodes, "edges": edges}
