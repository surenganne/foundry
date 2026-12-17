"""Root-idea lineage resolver. Port of src/services/lineage.service.ts (resolveRootIdea) plus
project-access.service redactLineageByAccess. Callers: app/api/entities.py (and later MCP/daemon wake code).
Read-only; every lookup is company-scoped. Parent walk is bounded (MAX_PARENT_HOPS) and cycle safe.
"""

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.schema import Document, Idea, Proposal, Task
from app.services.project_access import AccessScope, filter_rows_by_project_access

MAX_PARENT_HOPS = 50
ENTITY_TYPES = ("task", "document", "proposal", "idea")

Lineage = list[dict[str, Any]]


def _node(kind: str, row: Any) -> dict[str, Any]:
    return {"type": kind, "uuid": row.uuid, "title": row.title}


def _uuid_array(value: object) -> list[str]:
    return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []


async def _idea(session: AsyncSession, company: str, uuid: str) -> Idea | None:
    return (
        await session.execute(select(Idea).where(Idea.uuid == uuid, Idea.companyUuid == company))
    ).scalar_one_or_none()


async def _proposal(session: AsyncSession, company: str, uuid: str) -> Proposal | None:
    stmt = select(Proposal).where(Proposal.uuid == uuid, Proposal.companyUuid == company)
    return (await session.execute(stmt)).scalar_one_or_none()


async def _walk_to_root(session: AsyncSession, company: str, start: str, lineage: Lineage | None = None) -> str | None:
    idea = await _idea(session, company, start)
    if idea is None:
        return None
    if lineage is not None:
        lineage.append(_node("idea", idea))
    visited = {idea.uuid}
    for _ in range(MAX_PARENT_HOPS):
        parent = idea.parentUuid
        if not parent or parent in visited:
            return idea.uuid  # root reached, or a cycle: stop at the current node
        visited.add(parent)
        parent_idea = await _idea(session, company, parent)
        if parent_idea is None:
            return idea.uuid  # parent outside this company
        if lineage is not None:
            lineage.append(_node("idea", parent_idea))
        idea = parent_idea
    return idea.uuid


def _result(root: str | None, lineage: Lineage, via: str, **extra: Any) -> dict[str, Any]:
    return {"rootIdeaUuid": root, "lineage": lineage, "resolvedVia": via, **extra}


async def _from_proposal(
    session: AsyncSession, company: str, proposal_uuid: str, success_via: str, head: dict[str, Any] | None = None
) -> dict[str, Any]:
    lineage: Lineage = [head] if head else []
    proposal = await _proposal(session, company, proposal_uuid)
    if proposal is None:
        return _result(None, lineage, "not_found")
    lineage.append(_node("proposal", proposal))
    inputs = _uuid_array(proposal.inputUuids)
    if proposal.inputType != "idea" or not inputs:
        return _result(None, lineage, "proposal_input_not_idea")
    primary = await _walk_to_root(session, company, inputs[0], lineage)
    if primary is None:
        return _result(None, lineage, "not_found")
    via = success_via if success_via in ("via_proposal", "via_document_proposal") else "root_idea"
    if len(inputs) == 1:
        return _result(primary, lineage, via)
    candidates = [primary]
    for uuid in inputs[1:]:
        root = await _walk_to_root(session, company, uuid)
        if root is not None:
            candidates.append(root)
    return _result(primary, lineage, via, ambiguous=True, candidates=candidates)


async def _resolve(session: AsyncSession, company: str, entity_type: str, uuid: str) -> dict[str, Any]:
    if entity_type == "idea":
        lineage: Lineage = []
        root = await _walk_to_root(session, company, uuid, lineage)
        return _result(None, [], "not_found") if root is None else _result(root, lineage, "root_idea")
    if entity_type == "proposal":
        return await _from_proposal(session, company, uuid, "proposal")
    if entity_type == "task":
        task = (
            await session.execute(select(Task).where(Task.uuid == uuid, Task.companyUuid == company))
        ).scalar_one_or_none()
        if task is None:
            return _result(None, [], "not_found")
        head = _node("task", task)
        if task.ideaUuid:
            lineage = [head]
            root = await _walk_to_root(session, company, task.ideaUuid, lineage)
            return _result(root, lineage, "via_task_idea" if root else "not_found")
        if not task.proposalUuid:
            return _result(None, [head], "no_proposal")
        return await _from_proposal(session, company, task.proposalUuid, "via_proposal", head)
    if entity_type == "document":
        stmt = select(Document).where(Document.uuid == uuid, Document.companyUuid == company)
        doc = (await session.execute(stmt)).scalar_one_or_none()
        if doc is None:
            return _result(None, [], "not_found")
        head = _node("document", doc)
        if not doc.proposalUuid:
            return _result(None, [head], "standalone_document")
        return await _from_proposal(session, company, doc.proposalUuid, "via_document_proposal", head)
    return _result(None, [], "not_found")


async def resolve_root_idea(session: AsyncSession, company: str, entity_type: str, uuid: str) -> dict[str, Any]:
    result = await _resolve(session, company, entity_type, uuid)
    direct = next((n["uuid"] for n in result["lineage"] if n["type"] == "idea"), None)
    return {**result, "directIdeaUuid": direct}


async def redact_lineage_by_access(scope: AccessScope, result: dict[str, Any]) -> dict[str, Any]:
    """Drop idea nodes in projects the caller cannot see; recompute root/direct/candidates from what is left."""
    idea_uuids = {n["uuid"] for n in result["lineage"] if n["type"] == "idea"} | set(result.get("candidates") or [])
    if not idea_uuids:
        return result
    rows = (
        await scope.session.execute(
            select(Idea.uuid, Idea.projectUuid).where(
                Idea.companyUuid == scope.auth.company_uuid, Idea.uuid.in_(idea_uuids)
            )
        )
    ).all()
    visible = {r.uuid for r in await filter_rows_by_project_access(scope, rows, lambda r: r.projectUuid)}
    if idea_uuids <= visible:
        return result
    lineage = [n for n in result["lineage"] if n["type"] != "idea" or n["uuid"] in visible]
    ideas = [n for n in lineage if n["type"] == "idea"]
    root = ideas[-1]["uuid"] if ideas else None
    candidates = [u for u in (result.get("candidates") or []) if u in visible]
    rest = {k: v for k, v in result.items() if k not in ("ambiguous", "candidates")}
    out = {
        **rest,
        "lineage": lineage,
        "rootIdeaUuid": root,
        "directIdeaUuid": ideas[0]["uuid"] if ideas else None,
        "resolvedVia": result["resolvedVia"] if root else "proposal_input_not_idea",
    }
    if root and len(candidates) > 1:
        out.update(ambiguous=True, candidates=candidates)
    return out


async def resolve_direct_idea_uuid(
    session: AsyncSession, company: str, entity_type: str, entity_uuid: str
) -> str | None:
    """The idea an entity directly hangs off (idea itself, task.idea, or the idea a proposal was created from)."""

    async def of_proposal(proposal_uuid: str) -> str | None:
        proposal = await _proposal(session, company, proposal_uuid)
        if proposal is None or proposal.inputType != "idea":
            return None
        inputs = _uuid_array(proposal.inputUuids)
        idea = await _idea(session, company, inputs[0]) if inputs else None
        return idea.uuid if idea else None

    if entity_type == "idea":
        idea = await _idea(session, company, entity_uuid)
        return idea.uuid if idea else None
    if entity_type == "task":
        task = (
            await session.execute(select(Task).where(Task.uuid == entity_uuid, Task.companyUuid == company))
        ).scalar_one_or_none()
        if task is not None and task.ideaUuid:
            idea = await _idea(session, company, task.ideaUuid)
            return idea.uuid if idea else None
        return await of_proposal(task.proposalUuid) if task is not None and task.proposalUuid else None
    if entity_type == "document":
        doc = (
            await session.execute(select(Document).where(Document.uuid == entity_uuid, Document.companyUuid == company))
        ).scalar_one_or_none()
        return await of_proposal(doc.proposalUuid) if doc is not None and doc.proposalUuid else None
    if entity_type == "proposal":
        return await of_proposal(entity_uuid)
    return None
