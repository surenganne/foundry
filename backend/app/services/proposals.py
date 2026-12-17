"""Proposals, part 1: read side, validation and creation. Port of the first half of proposal.service.ts.

A proposal is a container: `documentDrafts` and `taskDrafts` are JSON arrays whose items carry their own `uuid`.
Part 2 (below the create section): draft editing under a row lock, content update, submit, reject, close, delete.
Part 3 (end of file): approve / revoke (materialize / undo documents, tasks, dependencies, criteria).
Not ported yet: the agent-team product-delegate arm of `check_ideas_assignee` and the team "submitted" activity
of `submit_proposal` (teams are not ported).
"""

import json
import uuid as uuidlib
from collections.abc import Mapping, Sequence
from typing import Any

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError
from app.core.event_bus import event_bus
from app.core.request import js_len, js_trim
from app.core.response import ErrorCode, to_iso
from app.models.hooks import utcnow_ms
from app.models.schema import (
    AcceptanceCriterion,
    Comment,
    Document,
    Idea,
    Project,
    Proposal,
    SessionTaskCheckin,
    Task,
    TaskDependency,
)
from app.services.actor_identity import (
    ActorIdentity,
    batch_resolve_actor_identities,
    format_created_by,
    format_review,
    resolve_assignee_agent_uuid,
)
from app.services.project_access import AccessScope, accessible_project_uuids

TASK_DRAFT_KINDS = ("implementation", "verification", "docs", "other")
CONTAINER_PROPOSAL_BLOCKED_MESSAGE = "Container ideas cannot create proposals — derive a child idea instead."

Draft = dict[str, Any]


def ensure_draft_uuid(draft: Mapping[str, Any]) -> Draft:
    """`{...draft, uuid: draft.uuid || randomUUID()}`: a missing or empty uuid is replaced."""
    return {**draft, "uuid": draft.get("uuid") or str(uuidlib.uuid4())}


def _drafts(value: object) -> list[Draft]:
    return [d for d in value if isinstance(d, dict)] if isinstance(value, list) else []


def _js(value: object) -> str:
    """Template-literal rendering of a JSON value (`${undefined}` / `${null}`)."""
    if value is None:
        return "undefined"
    return value if isinstance(value, str) else json.dumps(value)


# ---- formatting ----------------------------------------------------------------------------------------------------
async def format_proposal(
    session: AsyncSession,
    p: Proposal,
    identities: Mapping[str, ActorIdentity] | None = None,
    project: dict[str, str] | None = None,
) -> dict[str, Any]:
    creator_type = "user" if p.createdByType == "user" else "agent"
    out: dict[str, Any] = {
        "uuid": p.uuid,
        "title": p.title,
        "description": p.description,
        "inputType": p.inputType,
        "inputUuids": p.inputUuids,
        "documentDrafts": p.documentDrafts,
        "taskDrafts": p.taskDrafts,
        "status": p.status,
        "createdBy": await format_created_by(session, p.companyUuid, p.createdByUuid, creator_type, identities),
        "createdByType": p.createdByType,
        "review": await format_review(session, p.companyUuid, p.reviewedByUuid, p.reviewNote, p.reviewedAt, identities),
        "createdAt": to_iso(p.createdAt),
        "updatedAt": to_iso(p.updatedAt),
    }
    if project is not None:
        out["project"] = project
    return out


async def format_proposals(session: AsyncSession, company_uuid: str, rows: Sequence[Proposal]) -> list[dict[str, Any]]:
    actors: list[tuple[str, str]] = []
    for p in rows:
        actors.append(("user" if p.createdByType == "user" else "agent", p.createdByUuid))
        if p.reviewedByUuid:
            actors += [("user", p.reviewedByUuid), ("agent", p.reviewedByUuid)]
    identities = await batch_resolve_actor_identities(session, company_uuid, actors)
    return [await format_proposal(session, p, identities) for p in rows]


async def get_proposal_row(session: AsyncSession, company_uuid: str, uuid: str) -> Proposal | None:
    return (
        await session.execute(select(Proposal).where(Proposal.uuid == uuid, Proposal.companyUuid == company_uuid))
    ).scalar_one_or_none()


# ---- reads ---------------------------------------------------------------------------------------------------------
async def list_proposals(
    session: AsyncSession, company_uuid: str, project_uuid: str, skip: int, take: int, status: str | None
) -> tuple[list[dict[str, Any]], int]:
    where = [Proposal.projectUuid == project_uuid, Proposal.companyUuid == company_uuid]
    if status:
        where.append(Proposal.status == status)
    total = (await session.execute(select(func.count()).select_from(Proposal).where(*where))).scalar_one()
    rows = (
        (
            await session.execute(
                select(Proposal)
                .where(*where)
                .order_by(Proposal.createdAt.desc(), Proposal.id.desc())
                .offset(skip)
                .limit(take)
            )
        )
        .scalars()
        .all()
    )
    return await format_proposals(session, company_uuid, rows), total


async def get_proposals_by_idea_uuid(
    session: AsyncSession, company_uuid: str, project_uuid: str, idea_uuid: str
) -> list[dict[str, Any]]:
    rows = (
        (
            await session.execute(
                select(Proposal)
                .where(Proposal.projectUuid == project_uuid, Proposal.companyUuid == company_uuid)
                .order_by(Proposal.createdAt.desc(), Proposal.id.desc())
            )
        )
        .scalars()
        .all()
    )
    matching = [p for p in rows if isinstance(p.inputUuids, list) and idea_uuid in p.inputUuids]
    return await format_proposals(session, company_uuid, matching)


async def get_proposal(session: AsyncSession, company_uuid: str, uuid: str) -> dict[str, Any] | None:
    p = await get_proposal_row(session, company_uuid, uuid)
    if p is None:
        return None
    row = (await session.execute(select(Project.uuid, Project.name).where(Project.uuid == p.projectUuid))).first()
    return await format_proposal(session, p, None, {"uuid": row.uuid, "name": row.name} if row else None)


def to_document_draft_index(d: Draft) -> dict[str, Any]:
    content = d.get("content")
    return {
        "uuid": d.get("uuid"),
        "type": d.get("type"),
        "title": d.get("title"),
        "contentLength": js_len(content) if isinstance(content, str) else 0,
    }


def to_task_draft_index(d: Draft) -> dict[str, Any]:
    items = d.get("acceptanceCriteriaItems")
    entry: dict[str, Any] = {
        "uuid": d.get("uuid"),
        "title": d.get("title"),
        "acceptanceCriteriaCount": len(items) if isinstance(items, list) else 0,
    }
    for key in ("priority", "kind", "storyPoints", "dependsOnDraftUuids"):
        if key in d:
            entry[key] = d[key]
    return entry


async def get_proposal_section(
    session: AsyncSession, company_uuid: str, uuid: str, section: str
) -> dict[str, Any] | None:
    """MCP view: one slice of a proposal (basic index / documents / tasks / full), derived in memory."""
    proposal = await get_proposal(session, company_uuid, uuid)
    if proposal is None:
        return None
    docs, tasks = proposal["documentDrafts"], proposal["taskDrafts"]
    meta = {k: v for k, v in proposal.items() if k not in ("documentDrafts", "taskDrafts")}
    if section == "documents":
        return {**meta, "section": "documents", "documentDrafts": docs}
    if section == "tasks":
        return {**meta, "section": "tasks", "taskDrafts": tasks}
    if section == "full":
        return {**proposal, "section": "full"}
    return {
        **meta,
        "section": "basic",
        "documentDraftCount": len(docs) if isinstance(docs, list) else 0,
        "taskDraftCount": len(tasks) if isinstance(tasks, list) else 0,
        "documentDraftIndex": [to_document_draft_index(d) for d in _drafts(docs)],
        "taskDraftIndex": [to_task_draft_index(d) for d in _drafts(tasks)],
    }


async def get_project_proposals(session: AsyncSession, company_uuid: str, project_uuid: str) -> list[dict[str, Any]]:
    """Approved proposals, oldest first, with their task counts (filter dropdown)."""
    rows = (
        await session.execute(
            select(Proposal.uuid, Proposal.title)
            .where(
                Proposal.companyUuid == company_uuid,
                Proposal.projectUuid == project_uuid,
                Proposal.status == "approved",
            )
            .order_by(Proposal.createdAt, Proposal.id)
        )
    ).all()
    counts: dict[str | None, int] = {}
    if rows:
        counted = await session.execute(
            select(Task.proposalUuid, func.count())
            .where(
                Task.companyUuid == company_uuid,
                Task.projectUuid == project_uuid,
                Task.proposalUuid.in_([r.uuid for r in rows]),
            )
            .group_by(Task.proposalUuid)
        )
        counts = dict(counted.all())
    return [
        {"uuid": r.uuid, "title": r.title, "sequenceNumber": i + 1, "taskCount": counts.get(r.uuid, 0)}
        for i, r in enumerate(rows)
    ]


# ---- availability / assignee checks (service level, used by the UI and MCP) -----------------------------------------
async def check_ideas_availability(session: AsyncSession, scope: AccessScope, idea_uuids: list[str]) -> dict[str, Any]:
    """Ideas already used by proposals the caller can see (a hidden project's proposal never surfaces)."""
    visible = await accessible_project_uuids(scope)
    rows = (
        await session.execute(
            select(Proposal.uuid, Proposal.title, Proposal.inputUuids)
            .where(
                Proposal.companyUuid == scope.auth.company_uuid,
                Proposal.inputType == "idea",
                Proposal.projectUuid.in_(visible),
            )
            .order_by(Proposal.id)
        )
    ).all()
    used = [
        {"uuid": idea, "proposalUuid": r.uuid, "proposalTitle": r.title}
        for r in rows
        for idea in idea_uuids
        if isinstance(r.inputUuids, list) and idea in r.inputUuids
    ]
    return {"available": not used, "usedIdeas": used}


async def check_ideas_assignee(
    session: AsyncSession, company_uuid: str, idea_uuids: list[str], actor_uuid: str, actor_type: str
) -> dict[str, Any]:
    """Which of the ideas are not assigned to the actor (an `agent_instance` belongs to its owning agent).

    Gap: legacy also accepts the agent-team product delegate; teams are not ported yet.
    """
    rows = (
        await session.execute(
            select(Idea.uuid, Idea.assigneeType, Idea.assigneeUuid)
            .where(Idea.uuid.in_(idea_uuids), Idea.companyUuid == company_uuid)
            .order_by(Idea.id)
        )
    ).all()
    unassigned: list[str] = []
    for r in rows:
        mine = r.assigneeType == actor_type and r.assigneeUuid == actor_uuid
        if not mine and actor_type == "agent" and r.assigneeType == "agent_instance":
            owner = await resolve_assignee_agent_uuid(session, company_uuid, r.assigneeType, r.assigneeUuid)
            mine = owner == actor_uuid
        if not mine:
            unassigned.append(r.uuid)
    return {"valid": not unassigned, "unassignedIdeas": unassigned}


# ---- validation ----------------------------------------------------------------------------------------------------
def find_dependency_cycles(task_drafts: list[Draft]) -> list[str]:
    """Dependency cycles rendered as "A -> B -> A"; deterministic DFS in draft order, each cycle reported once."""
    by_uuid = {d.get("uuid"): d for d in task_drafts}
    state: dict[Any, str] = {}
    seen: set[str] = set()
    cycles: list[str] = []

    def title_of(uuid: Any) -> str:
        found = by_uuid.get(uuid)
        title = found.get("title") if found else None
        return title if title is not None else str(uuid)

    def visit(uuid: Any, stack: list[Any]) -> None:
        if state.get(uuid) == "done":
            return
        if state.get(uuid) == "visiting":
            path = [*stack[stack.index(uuid) :], uuid]
            key = json.dumps(sorted(map(str, path)))
            if key not in seen:
                seen.add(key)
                cycles.append(" -> ".join(title_of(u) for u in path))
            return
        state[uuid] = "visiting"
        deps = (by_uuid.get(uuid) or {}).get("dependsOnDraftUuids") or []
        for dep in [d for d in deps if d != uuid and d in by_uuid]:
            visit(dep, [*stack, uuid])
        state[uuid] = "done"

    for draft in task_drafts:
        visit(draft.get("uuid"), [])
    return cycles


def _issue(
    id_: str, level: str, message: str, field: str | None = None, params: dict[str, str] | None = None
) -> dict[str, Any]:
    out: dict[str, Any] = {"id": id_, "level": level, "message": message}
    if field is not None:
        out["field"] = field
    if params is not None:
        out["params"] = params
    return out


async def validate_proposal(session: AsyncSession, company_uuid: str, proposal_uuid: str) -> dict[str, Any]:
    p = await get_proposal_row(session, company_uuid, proposal_uuid)
    if p is None:
        raise ApiError(ErrorCode.NOT_FOUND, "Proposal not found", 404)
    issues: list[dict[str, Any]] = []
    docs, tasks = _drafts(p.documentDrafts), _drafts(p.taskDrafts)
    input_uuids = [u for u in p.inputUuids if isinstance(u, str)] if isinstance(p.inputUuids, list) else []

    if not docs:
        issues.append(_issue("E1", "error", "Proposal must contain at least one document draft"))
    for d in docs:
        content = d.get("content")
        if not content or not isinstance(content, str) or js_len(content) < 100:
            msg = f'Document draft "{_js(d.get("title"))}" must have content with at least 100 characters'
            issues.append(_issue("E2", "error", msg, d.get("title")))
    if not tasks:
        issues.append(_issue("E3", "error", "Proposal must contain at least one task draft"))
    if not input_uuids:
        issues.append(_issue("E4", "error", "Proposal must have at least one input (idea or other source)"))
    if p.inputType == "idea" and input_uuids:
        ideas = (
            await session.execute(
                select(Idea.title, Idea.elaborationStatus)
                .where(Idea.uuid.in_(input_uuids), Idea.companyUuid == company_uuid)
                .order_by(Idea.id)
            )
        ).all()
        for idea in ideas:
            if idea.elaborationStatus != "resolved":
                status = "null" if idea.elaborationStatus is None else idea.elaborationStatus
                msg = f'Input idea "{idea.title}" has unresolved elaboration (status: {status})'
                issues.append(_issue("E5", "error", msg, idea.title))

    if not any(d.get("type") == "tech_design" for d in docs):
        issues.append(_issue("W1", "warning", "Proposal should contain at least one tech design document draft"))
    for t in tasks:
        desc = t.get("description")
        if not desc or not isinstance(desc, str) or js_trim(desc) == "":
            msg = f'Task draft "{_js(t.get("title"))}" is missing a description'
            issues.append(_issue("W2", "warning", msg, t.get("title")))
    for t in tasks:
        if not t.get("acceptanceCriteriaItems"):
            msg = f'Task draft "{_js(t.get("title"))}" is missing acceptance criteria (structured items required)'
            issues.append(_issue("E-AC", "error", msg, t.get("title")))

    known = {t.get("uuid") for t in tasks}
    for t in tasks:
        for dep in t.get("dependsOnDraftUuids") or []:
            if dep == t.get("uuid"):
                msg = f'Task draft "{_js(t.get("title"))}" depends on itself'
                issues.append(_issue("E-DEP-SELF", "error", msg, t.get("title")))
            elif dep not in known:
                msg = (
                    f'Task draft "{_js(t.get("title"))}" depends on unknown draft UUID "{_js(dep)}" '
                    "(not in this proposal)"
                )
                issues.append(_issue("E-DEP-UNKNOWN", "error", msg, t.get("title")))
    for cycle in find_dependency_cycles(tasks):
        issues.append(
            _issue("E-DEP-CYCLE", "error", f"Task drafts form a dependency cycle: {cycle}", params={"cycle": cycle})
        )
    if len(tasks) >= 2 and not any(t.get("dependsOnDraftUuids") for t in tasks):
        issues.append(
            _issue("W4", "warning", "When there are multiple tasks, at least one should declare dependencies")
        )
    if not p.description or js_trim(p.description) == "":
        issues.append(_issue("W5", "warning", "Proposal description should not be empty"))

    if tasks:
        with_kind = [t for t in tasks if "kind" in t]
        if not with_kind:
            kinds = ", ".join(TASK_DRAFT_KINDS)
            issues.append(
                _issue(
                    "I-KIND",
                    "info",
                    "No task draft declares a kind; implementation coverage cannot be checked. "
                    f"Set kind to one of {kinds} on each task draft.",
                )
            )
        elif not any(t.get("kind") == "implementation" for t in with_kind):
            issues.append(
                _issue(
                    "W-IMPL",
                    "warning",
                    'No task draft is marked kind "implementation"; every task declares verification, docs or other '
                    "work. Confirm the implementation work is covered by an existing task before submitting.",
                )
            )
    for t in tasks:
        if not t.get("priority"):
            msg = f'Task draft "{_js(t.get("title"))}" does not have a priority set'
            issues.append(_issue("I1", "info", msg, t.get("title")))
    for t in tasks:
        if t.get("storyPoints") is None:
            msg = f'Task draft "{_js(t.get("title"))}" does not have story points set'
            issues.append(_issue("I2", "info", msg, t.get("title")))

    return {"valid": not any(i["level"] == "error" for i in issues), "issues": issues}


# ---- create --------------------------------------------------------------------------------------------------------
async def create_proposal(
    session: AsyncSession,
    *,
    company_uuid: str,
    project_uuid: str,
    title: str,
    description: str | None,
    input_type: str,
    input_uuids: list[str],
    document_drafts: list[Draft] | None,
    task_drafts: list[Draft] | None,
    created_by_uuid: str,
    created_by_type: str = "agent",
) -> dict[str, Any]:
    # A container idea may elaborate but never create a proposal; existing proposals are never touched.
    if input_type == "idea" and input_uuids:
        flags = (
            (
                await session.execute(
                    select(Idea.isContainer).where(Idea.uuid.in_(input_uuids), Idea.companyUuid == company_uuid)
                )
            )
            .scalars()
            .all()
        )
        if any(f is True for f in flags):
            raise ApiError(ErrorCode.BAD_REQUEST, CONTAINER_PROPOSAL_BLOCKED_MESSAGE, 400)
    p = Proposal(
        companyUuid=company_uuid,
        projectUuid=project_uuid,
        title=title,
        description=description,
        inputType=input_type,
        inputUuids=input_uuids,
        status="draft",
        createdByUuid=created_by_uuid,
        createdByType=created_by_type or "agent",
    )
    if document_drafts is not None:
        p.documentDrafts = [ensure_draft_uuid(d) for d in document_drafts]
    if task_drafts is not None:
        p.taskDrafts = [ensure_draft_uuid(d) for d in task_drafts]
    session.add(p)
    await session.commit()
    await session.refresh(p)
    event_bus.emit_change(
        {
            "companyUuid": company_uuid,
            "projectUuid": project_uuid,
            "entityType": "proposal",
            "entityUuid": p.uuid,
            "action": "created",
        }
    )
    return await format_proposal(session, p)


# ---- part 2: updates, lifecycle, draft editing ----------------------------------------------------------------------
ACCEPTANCE_CRITERIA_REQUIRED_MESSAGE = "At least one acceptance criterion with a non-empty description is required."


def normalize_acceptance_criteria(items: object) -> list[dict[str, Any]]:
    """Drop blank items, trim descriptions, default `required` to true (a non-object item counts as blank)."""
    if not isinstance(items, list):
        return []
    out: list[dict[str, Any]] = []
    for item in items:
        desc = item.get("description") if isinstance(item, dict) else None
        if isinstance(desc, str) and js_trim(desc) != "":
            required = item.get("required")
            out.append({"description": js_trim(desc), "required": True if required is None else required})
    return out


def _not_found_generic() -> ApiError:
    return ApiError(ErrorCode.NOT_FOUND, "Resource not found", 404)


async def _project_ref(session: AsyncSession, project_uuid: str) -> dict[str, str] | None:
    row = (await session.execute(select(Project.uuid, Project.name).where(Project.uuid == project_uuid))).first()
    return {"uuid": row.uuid, "name": row.name} if row else None


def _emit(p: Proposal, action: str = "updated") -> None:
    event_bus.emit_change(
        {
            "companyUuid": p.companyUuid,
            "projectUuid": p.projectUuid,
            "entityType": "proposal",
            "entityUuid": p.uuid,
            "action": action,
        }
    )


async def _commit_and_format(session: AsyncSession, p: Proposal) -> dict[str, Any]:
    p.updatedAt = utcnow_ms()  # Prisma bumps @updatedAt on every update
    await session.commit()
    await session.refresh(p)
    return await format_proposal(session, p, None, await _project_ref(session, p.projectUuid))


async def update_proposal_content(
    session: AsyncSession,
    company_uuid: str,
    proposal_uuid: str,
    *,
    title: str | None = None,
    description: str | None = None,
    set_description: bool = False,
    document_drafts: list[Draft] | None = None,
    set_document_drafts: bool = False,
    task_drafts: list[Draft] | None = None,
    set_task_drafts: bool = False,
) -> dict[str, Any]:
    """`set_*` flags mirror JS `!== undefined`: passing None with the flag stores an explicit null."""
    p = await get_proposal_row(session, company_uuid, proposal_uuid)
    if p is None:
        raise _not_found_generic()  # Prisma P2025
    if title:
        p.title = title
    if set_description:
        p.description = description
    if set_document_drafts:
        p.documentDrafts = document_drafts
    if set_task_drafts:
        p.taskDrafts = task_drafts
    result = await _commit_and_format(session, p)
    return result


async def reject_proposal(
    session: AsyncSession, company_uuid: str, proposal_uuid: str, reviewed_by_uuid: str, review_note: str
) -> dict[str, Any]:
    """Reject -> back to draft; the review fields stay as the revision reference."""
    p = await get_proposal_row(session, company_uuid, proposal_uuid)
    if p is None:
        raise _not_found_generic()
    p.status, p.reviewedByUuid, p.reviewNote, p.reviewedAt = "draft", reviewed_by_uuid, review_note, utcnow_ms()
    out = await _commit_and_format(session, p)
    _emit(p)
    return out


async def close_proposal(
    session: AsyncSession, company_uuid: str, proposal_uuid: str, closed_by_uuid: str, review_note: str
) -> dict[str, Any]:
    p = await get_proposal_row(session, company_uuid, proposal_uuid)
    if p is None:
        raise _not_found_generic()
    p.status, p.reviewedByUuid, p.reviewNote, p.reviewedAt = "closed", closed_by_uuid, review_note, utcnow_ms()
    out = await _commit_and_format(session, p)
    _emit(p)
    return out


async def delete_proposal(session: AsyncSession, company_uuid: str, proposal_uuid: str) -> None:
    """No status check here (legacy leaves "only draft or closed" to the callers)."""
    p = await get_proposal_row(session, company_uuid, proposal_uuid)
    if p is None:
        raise ApiError(ErrorCode.NOT_FOUND, "Proposal not found", 404)
    await session.delete(p)
    await session.commit()
    _emit(p, "deleted")


async def submit_proposal(session: AsyncSession, company_uuid: str, proposal_uuid: str) -> dict[str, Any]:
    p = await get_proposal_row(session, company_uuid, proposal_uuid)
    if p is None:
        raise ApiError(ErrorCode.NOT_FOUND, "Proposal not found", 404)
    if p.status != "draft":
        raise ApiError(ErrorCode.BAD_REQUEST, "Only draft proposals can be submitted for review", 400)
    validation = await validate_proposal(session, company_uuid, proposal_uuid)
    if not validation["valid"]:
        lines = "\n".join(f"[{i['level']}] {i['message']}" for i in validation["issues"])
        raise ApiError(ErrorCode.BAD_REQUEST, f"Proposal validation failed:\n{lines}", 400)
    p.status = "pending"
    out = await _commit_and_format(session, p)
    _emit(p)
    return out


async def _locked_draft_proposal(session: AsyncSession, company_uuid: str, proposal_uuid: str) -> Proposal:
    """SELECT ... FOR UPDATE: two concurrent edits of the whole-column JSON drafts must not lose each other's change."""
    p = (
        await session.execute(
            select(Proposal)
            .where(Proposal.uuid == proposal_uuid, Proposal.companyUuid == company_uuid, Proposal.status == "draft")
            .with_for_update()
        )
    ).scalar_one_or_none()
    if p is None:
        await session.rollback()
        raise ApiError(ErrorCode.BAD_REQUEST, "Proposal not found or not in draft status", 400)
    return p


async def _edit_drafts(
    session: AsyncSession, company_uuid: str, proposal_uuid: str, column: str, mutate: Any
) -> dict[str, Any]:
    p = await _locked_draft_proposal(session, company_uuid, proposal_uuid)
    try:
        existing = _drafts(getattr(p, column))
        setattr(p, column, mutate(existing, p))
    except ApiError:
        await session.rollback()
        raise
    out = await _commit_and_format(session, p)
    _emit(p)
    return out


async def add_document_draft(
    session: AsyncSession, company_uuid: str, proposal_uuid: str, draft: Mapping[str, Any]
) -> dict[str, Any]:
    return await _edit_drafts(
        session, company_uuid, proposal_uuid, "documentDrafts", lambda cur, _p: [*cur, ensure_draft_uuid(draft)]
    )


async def add_task_draft(
    session: AsyncSession, company_uuid: str, proposal_uuid: str, draft: Mapping[str, Any]
) -> dict[str, Any]:
    def mutate(cur: list[Draft], _p: Proposal) -> list[Draft]:
        items = normalize_acceptance_criteria(draft.get("acceptanceCriteriaItems"))
        if not items:
            raise ApiError(ErrorCode.BAD_REQUEST, ACCEPTANCE_CRITERIA_REQUIRED_MESSAGE, 400)
        return [*cur, ensure_draft_uuid({**draft, "acceptanceCriteriaItems": items})]

    return await _edit_drafts(session, company_uuid, proposal_uuid, "taskDrafts", mutate)


def _merge_draft(cur: list[Draft], draft_uuid: str, updates: Mapping[str, Any], label: str) -> list[Draft]:
    for i, d in enumerate(cur):
        if d.get("uuid") == draft_uuid:
            return [*cur[:i], {**d, **updates}, *cur[i + 1 :]]
    raise ApiError(ErrorCode.NOT_FOUND, f"{label} draft not found", 404)


async def update_document_draft(
    session: AsyncSession, company_uuid: str, proposal_uuid: str, draft_uuid: str, updates: Mapping[str, Any]
) -> dict[str, Any]:
    return await _edit_drafts(
        session,
        company_uuid,
        proposal_uuid,
        "documentDrafts",
        lambda cur, _p: _merge_draft(cur, draft_uuid, updates, "Document"),
    )


async def update_task_draft(
    session: AsyncSession, company_uuid: str, proposal_uuid: str, draft_uuid: str, updates: Mapping[str, Any]
) -> dict[str, Any]:
    def mutate(cur: list[Draft], _p: Proposal) -> list[Draft]:
        applied = dict(updates)
        if "acceptanceCriteriaItems" in updates:
            items = normalize_acceptance_criteria(updates["acceptanceCriteriaItems"])
            if not items:  # the field can replace the criteria but never clear them
                raise ApiError(ErrorCode.BAD_REQUEST, ACCEPTANCE_CRITERIA_REQUIRED_MESSAGE, 400)
            applied["acceptanceCriteriaItems"] = items
        return _merge_draft(cur, draft_uuid, applied, "Task")

    return await _edit_drafts(session, company_uuid, proposal_uuid, "taskDrafts", mutate)


async def remove_document_draft(
    session: AsyncSession, company_uuid: str, proposal_uuid: str, draft_uuid: str
) -> dict[str, Any]:
    def mutate(cur: list[Draft], _p: Proposal) -> list[Draft] | None:
        kept = [d for d in cur if d.get("uuid") != draft_uuid]
        return kept or None  # an empty list is stored as JSON null

    return await _edit_drafts(session, company_uuid, proposal_uuid, "documentDrafts", mutate)


async def remove_task_draft(
    session: AsyncSession, company_uuid: str, proposal_uuid: str, draft_uuid: str
) -> dict[str, Any]:
    def mutate(cur: list[Draft], _p: Proposal) -> list[Draft] | None:
        kept: list[Draft] = []
        for d in cur:
            if d.get("uuid") == draft_uuid:
                continue
            deps = d.get("dependsOnDraftUuids")
            kept.append(
                {**d, "dependsOnDraftUuids": [u for u in deps if u != draft_uuid]} if isinstance(deps, list) else d
            )
        return kept or None  # the dependency edge to the removed draft goes with it

    return await _edit_drafts(session, company_uuid, proposal_uuid, "taskDrafts", mutate)


# ===== Approve / revoke =====


async def approve_proposal(
    session: AsyncSession, company_uuid: str, proposal_uuid: str, reviewed_by_uuid: str, review_note: str | None
) -> dict[str, Any]:
    """approveProposal: one transaction flips the status and materializes documents, tasks, dependencies, criteria."""
    p = await get_proposal_row(session, company_uuid, proposal_uuid)
    if p is None:
        raise ApiError(ErrorCode.NOT_FOUND, "Proposal not found", 404)
    doc_drafts, task_drafts = _drafts(p.documentDrafts), _drafts(p.taskDrafts)
    for d in task_drafts:  # a draft that has criteria must keep at least one non-blank one (legacy: plain Error, 500)
        items = d.get("acceptanceCriteriaItems")
        if isinstance(items, list) and items and not normalize_acceptance_criteria(items):
            raise ApiError(
                ErrorCode.BAD_REQUEST,
                f'Task draft "{d.get("title")}": acceptanceCriteriaItems has no non-empty description',
            )
    p.status, p.reviewedByUuid, p.reviewNote, p.reviewedAt = (
        "approved",
        reviewed_by_uuid,
        review_note or None,
        utcnow_ms(),
    )
    p.updatedAt = utcnow_ms()
    docs = [
        Document(
            companyUuid=p.companyUuid,
            projectUuid=p.projectUuid,
            type=d.get("type") or "prd",
            title=d.get("title"),
            content=d.get("content") or None,
            version=1,
            proposalUuid=p.uuid,
            createdByUuid=p.createdByUuid,
        )
        for d in doc_drafts
    ]
    tasks = [
        Task(
            companyUuid=p.companyUuid,
            projectUuid=p.projectUuid,
            title=d.get("title"),
            description=d.get("description") or None,
            status="open",
            priority=d.get("priority") or "medium",
            storyPoints=d.get("storyPoints") or None,
            acceptanceCriteria=d.get("acceptanceCriteria") or None,
            proposalUuid=p.uuid,
            createdByUuid=p.createdByUuid,
        )
        for d in task_drafts
    ]
    session.add_all([*docs, *tasks])
    await session.flush()
    for row in [*docs, *tasks]:
        await session.refresh(row)
    by_draft = {d.get("uuid"): t.uuid for d, t in zip(task_drafts, tasks, strict=True)}
    for d, t in zip(task_drafts, tasks, strict=True):
        for dep_draft in d.get("dependsOnDraftUuids") or []:
            if dep_task := by_draft.get(dep_draft):
                session.add(TaskDependency(taskUuid=t.uuid, dependsOnUuid=dep_task))
        for i, item in enumerate(normalize_acceptance_criteria(d.get("acceptanceCriteriaItems"))):
            session.add(
                AcceptanceCriterion(
                    taskUuid=t.uuid,
                    description=item["description"],
                    required=item["required"],
                    sortOrder=i,
                    updatedAt=utcnow_ms(),
                )
            )
    out = await _commit_and_format(session, p)
    _emit(p)
    if tasks:
        out["materializedTasks"] = [
            {"draftUuid": d.get("uuid"), "taskUuid": t.uuid, "title": t.title}
            for d, t in zip(task_drafts, tasks, strict=True)
        ]
    if docs:
        out["materializedDocuments"] = [
            {"draftUuid": d.get("uuid"), "documentUuid": doc.uuid, "title": doc.title}
            for d, doc in zip(doc_drafts, docs, strict=True)
        ]
    return out


async def revoke_proposal(
    session: AsyncSession, company_uuid: str, proposal_uuid: str, revoked_by_uuid: str, review_note: str | None
) -> dict[str, Any]:
    """revokeProposal (approved -> draft): close the materialized tasks, delete the documents, drop external edges."""
    p = await get_proposal_row(session, company_uuid, proposal_uuid)
    if p is None:
        raise ApiError(ErrorCode.NOT_FOUND, "Proposal not found", 404)
    if p.status != "approved":
        raise ApiError(ErrorCode.BAD_REQUEST, "Only approved proposals can be revoked", 400)
    tasks = (
        await session.execute(select(Task.uuid, Task.title).where(Task.proposalUuid == p.uuid, Task.status != "closed"))
    ).all()
    docs = (await session.execute(select(Document.uuid, Document.title).where(Document.proposalUuid == p.uuid))).all()
    task_uuids, doc_uuids = [t.uuid for t in tasks], [d.uuid for d in docs]
    if task_uuids:
        await session.execute(delete(SessionTaskCheckin).where(SessionTaskCheckin.taskUuid.in_(task_uuids)))
        # internal edges (both ends revoked) stay for history; edges from other tasks go
        await session.execute(
            delete(TaskDependency).where(
                TaskDependency.dependsOnUuid.in_(task_uuids), TaskDependency.taskUuid.not_in(task_uuids)
            )
        )
        await session.execute(
            update(Task).where(Task.proposalUuid == p.uuid).values(status="closed", updatedAt=utcnow_ms())
        )
    if doc_uuids:
        await session.execute(
            delete(Comment).where(Comment.targetType == "document", Comment.targetUuid.in_(doc_uuids))
        )
        await session.execute(delete(Document).where(Document.proposalUuid == p.uuid))
    p.status, p.reviewedByUuid, p.reviewedAt, p.reviewNote = "draft", revoked_by_uuid, utcnow_ms(), review_note or None
    p.updatedAt = utcnow_ms()
    await session.commit()
    _emit(p)
    return {
        "proposalUuid": proposal_uuid,
        "closedTasks": [{"uuid": t.uuid, "title": t.title} for t in tasks],
        "deletedDocuments": [{"uuid": d.uuid, "title": d.title} for d in docs],
    }


async def get_materialized_entities(session: AsyncSession, company_uuid: str, proposal_uuid: str) -> dict[str, Any]:
    """Open tasks and documents a proposal produced (the revoke dialog lists what it would close / delete)."""
    tasks = (
        await session.execute(
            select(Task.uuid, Task.title, Task.status)
            .where(Task.companyUuid == company_uuid, Task.proposalUuid == proposal_uuid, Task.status != "closed")
            .order_by(Task.createdAt, Task.id)
        )
    ).all()
    docs = (
        await session.execute(
            select(Document.uuid, Document.title)
            .where(Document.companyUuid == company_uuid, Document.proposalUuid == proposal_uuid)
            .order_by(Document.createdAt, Document.id)
        )
    ).all()
    return {
        "tasks": [{"uuid": t.uuid, "title": t.title, "status": t.status} for t in tasks],
        "documents": [{"uuid": d.uuid, "title": d.title} for d in docs],
    }
