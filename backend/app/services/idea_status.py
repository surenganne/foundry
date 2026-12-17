"""Derived idea status, container (theme) rollup and the tracker board. Port of the status half of idea.service.ts."""

from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.response import to_iso
from app.models.schema import Idea, ReferenceArtifact
from app.services.idea_task_context import IdeaTaskContext, idea_task_statuses, load_idea_task_contexts

TRACKER_STATUSES = ("todo", "in_progress", "human_conduct_required", "done")
_LEGACY_STATUS = {
    "assigned": "elaborating",
    "in_progress": "elaborating",
    "proposal_created": "elaborated",
    "completed": "elaborated",
    "closed": "elaborated",
    "pending_review": "elaborated",
}


@dataclass
class Derived:
    status: str
    badge: str | None


def _norm(status: str) -> str:
    return _LEGACY_STATUS.get(status, status)


def _finished(statuses: list[str]) -> bool:
    return all(s in ("done", "closed") for s in statuses)


def compute_derived_status(
    idea_status: str,
    elaboration_status: str | None,
    ctx: IdeaTaskContext | None,
) -> Derived:
    c = ctx or IdeaTaskContext()
    normalized = _norm(idea_status)
    linked = c.linked_task_statuses
    if linked:  # directly linked tasks drive the status regardless of the native idea status
        if normalized == "elaborating" and elaboration_status == "pending_answers":
            return Derived("human_conduct_required", "answer_questions")
        if c.has_pending_proposal:
            return Derived("human_conduct_required", "review_proposal")
        every = [*(c.proposal_task_statuses if c.has_approved_proposal else []), *linked]
        if "to_verify" in every:
            return Derived("human_conduct_required", "verify_work")
        if _finished(every):
            return Derived("done", "done")
        return Derived("in_progress", "building")
    if normalized == "open":
        return Derived("todo", "open")
    if normalized == "elaborating":
        if elaboration_status == "pending_answers":
            return Derived("human_conduct_required", "answer_questions")
        return Derived("in_progress", "researching")
    if normalized == "elaborated":
        if c.has_pending_proposal:
            return Derived("human_conduct_required", "review_proposal")
        if c.has_approved_proposal:
            if "to_verify" in c.proposal_task_statuses:
                return Derived("human_conduct_required", "verify_work")
            if c.proposal_task_statuses and _finished(c.proposal_task_statuses):
                return Derived("done", "done")
            return Derived("in_progress", "building")
        return Derived("in_progress", "planning")
    return Derived("todo", "open")


def rollup_theme_derived_status(children: list[str]) -> tuple[Derived, dict[str, int]]:
    """A container's status from its direct children's derived statuses, plus the x/y ring."""
    total = len(children)
    done = sum(1 for s in children if s == "done")
    progress = {"done": done, "total": total}
    if total == 0:
        return Derived("todo", "open"), progress
    if done == total:
        return Derived("done", "done"), progress
    if any(s != "todo" for s in children):
        return Derived("in_progress", "building"), progress
    return Derived("todo", "open"), progress


async def child_counts_by_parent(session: AsyncSession, company_uuid: str, project_uuid: str) -> dict[str, int]:
    """Direct children per parent across the whole project (one groupBy, no N+1)."""
    rows = await session.execute(
        select(Idea.parentUuid, func.count())
        .where(Idea.companyUuid == company_uuid, Idea.projectUuid == project_uuid, Idea.parentUuid.is_not(None))
        .group_by(Idea.parentUuid)
    )
    return {p: n for p, n in rows.all() if p}


async def get_ideas_with_derived_status(
    session: AsyncSession, company_uuid: str, project_uuid: str
) -> list[dict[str, Any]]:
    ideas = (
        await session.execute(
            select(
                Idea.uuid,
                Idea.title,
                Idea.status,
                Idea.elaborationStatus,
                Idea.parentUuid,
                Idea.isContainer,
                Idea.createdAt,
                Idea.updatedAt,
            )
            .where(Idea.companyUuid == company_uuid, Idea.projectUuid == project_uuid)
            .order_by(Idea.createdAt.desc(), Idea.id.desc())
        )
    ).all()
    child_counts = await child_counts_by_parent(session, company_uuid, project_uuid)
    refs: dict[str, int] = {}
    if ideas:
        ref_rows = await session.execute(
            select(ReferenceArtifact.targetUuid, func.count())
            .where(
                ReferenceArtifact.companyUuid == company_uuid,
                ReferenceArtifact.targetType == "idea",
                ReferenceArtifact.targetUuid.in_([i.uuid for i in ideas]),
            )
            .group_by(ReferenceArtifact.targetUuid)
        )
        refs = dict(ref_rows.all())
    contexts = await load_idea_task_contexts(session, company_uuid, [(i.uuid, project_uuid) for i in ideas])

    base: list[dict[str, Any]] = []
    for i in ideas:
        ctx = contexts.get(i.uuid)
        d = compute_derived_status(i.status, i.elaborationStatus, ctx)
        base.append(
            {
                "uuid": i.uuid,
                "title": i.title,
                "status": i.status,
                "derivedStatus": d.status,
                "badgeHint": d.badge,
                "createdAt": i.createdAt,
                "updatedAt": i.updatedAt,
                "projectUuid": project_uuid,
                "proposalCount": ctx.proposal_count if ctx else 0,
                "taskCount": len(idea_task_statuses(ctx)),
                "parentUuid": i.parentUuid,
                "childCount": child_counts.get(i.uuid, 0),
                "isContainer": i.isContainer,
                "childProgress": None,
                "referenceCount": refs.get(i.uuid, 0),
            }
        )
    _resolve_containers(base)
    return base


def _resolve_containers(base: list[dict[str, Any]]) -> None:
    """Pass 2: containers take their status from their children, leaves first; cycle members keep their own."""
    by_uuid = {b["uuid"]: b for b in base}
    base_status = {b["uuid"]: Derived(b["derivedStatus"], b["badgeHint"]) for b in base}
    children: dict[str, list[str]] = {}
    for b in base:
        if b["parentUuid"] and b["parentUuid"] in by_uuid:
            children.setdefault(b["parentUuid"], []).append(b["uuid"])

    # Each idea has at most one parent, so walking parent chains finds every cycle member deterministically.
    cyclic: set[str] = set()
    scanned: set[str] = set()
    for b in base:
        if b["uuid"] in scanned:
            continue
        path: list[str] = []
        index: dict[str, int] = {}
        cur: str | None = b["uuid"]
        while cur and cur in by_uuid and cur not in scanned:
            if cur in index:
                cyclic.update(path[index[cur] :])
                break
            index[cur] = len(path)
            path.append(cur)
            cur = by_uuid[cur]["parentUuid"]
        scanned.update(path)

    resolved: dict[str, Derived] = {}
    for b in base:
        kids = children.get(b["uuid"], [])
        if not b["isContainer"] or not kids or b["uuid"] in cyclic:
            resolved[b["uuid"]] = base_status[b["uuid"]]

    pending: dict[str, int] = {}
    ready: list[str] = []
    for b in base:
        if b["uuid"] in resolved:
            continue
        unresolved = sum(1 for c in children.get(b["uuid"], []) if c not in resolved)
        pending[b["uuid"]] = unresolved
        if unresolved == 0:
            ready.append(b["uuid"])
    for uuid in ready:  # `ready` grows while we iterate: parents are appended once their last child resolves
        rolled, _ = rollup_theme_derived_status([resolved[c].status for c in children.get(uuid, [])])
        resolved[uuid] = rolled
        parent = by_uuid[uuid]["parentUuid"]
        if not parent or parent not in pending:
            continue
        pending[parent] -= 1
        if pending[parent] == 0:
            ready.append(parent)

    for b in base:
        if (r := resolved.get(b["uuid"])) is not None:
            b["derivedStatus"], b["badgeHint"] = r.status, r.badge
        kids = children.get(b["uuid"], [])
        if not b["isContainer"] or not kids:
            continue
        statuses = [(resolved.get(c) or base_status[c]).status for c in kids]
        b["childProgress"] = rollup_theme_derived_status(statuses)[1]


async def get_tracker_groups(session: AsyncSession, company_uuid: str, project_uuid: str) -> dict[str, Any]:
    groups: dict[str, list[dict[str, Any]]] = {s: [] for s in TRACKER_STATUSES}
    counts = dict.fromkeys(TRACKER_STATUSES, 0)
    for i in await get_ideas_with_derived_status(session, company_uuid, project_uuid):
        ds = i["derivedStatus"]
        if ds not in groups:
            continue
        groups[ds].append(
            {
                "uuid": i["uuid"],
                "title": i["title"],
                "status": i["status"],
                "derivedStatus": ds,
                "badgeHint": i["badgeHint"],
                "createdAt": to_iso(i["createdAt"]),
                "parentUuid": i["parentUuid"],
                "childCount": i["childCount"],
                "isContainer": i["isContainer"],
                "childProgress": i["childProgress"],
                "referenceCount": i["referenceCount"],
            }
        )
        counts[ds] += 1
    return {"groups": groups, "counts": counts}
