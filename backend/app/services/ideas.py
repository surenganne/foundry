"""Ideas: create / update / delete / lineage parent. Port of the write half of src/services/idea.service.ts.

Not ported yet (later slices): list, detail (needs derived status + reports), tracker, claim/assign/release, move,
and @mention processing. A content edit that introduces a brand-new @mention is refused with 501 before anything is
written, so the strangler router can keep sending it to legacy until the mention service is ported.
"""

from collections.abc import Mapping
from typing import Any

from sqlalchemy import ColumnElement, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError
from app.core.event_bus import event_bus
from app.core.response import ErrorCode, to_iso
from app.models.hooks import utcnow_ms
from app.models.schema import AgentInstance, Document, Idea, Project, Proposal, Task
from app.services.activity import ActivityParams, _js_truthy, create_activity_in_tx
from app.services.actor_identity import (
    ActorIdentity,
    batch_resolve_actor_identities,
    format_assignee_complete,
    format_created_by,
)
from app.services.assignee_access import assert_assignee_project_access
from app.services.idea_status import (
    child_counts_by_parent,
    compute_derived_status,
    get_ideas_with_derived_status,
    rollup_theme_derived_status,
)
from app.services.idea_task_context import load_idea_task_contexts
from app.services.mentions import process_mentions

IDEA_STATUS_TRANSITIONS: dict[str, list[str]] = {
    "open": ["elaborating"],
    "elaborating": ["elaborated"],
    "elaborated": [],
}
_LEGACY_STATUS = {
    "assigned": "elaborating",
    "in_progress": "elaborating",
    "proposal_created": "elaborated",
    "completed": "elaborated",
    "closed": "elaborated",
    "pending_review": "elaborated",
}


def normalize_idea_status(status: str) -> str:
    return _LEGACY_STATUS.get(status, status)


def is_valid_idea_status_transition(from_: str, to: str) -> bool:
    return to in IDEA_STATUS_TRANSITIONS.get(normalize_idea_status(from_), [])


def _bad(message: str) -> ApiError:
    return ApiError(ErrorCode.BAD_REQUEST, message, 400)


async def get_idea_row(session: AsyncSession, company_uuid: str, uuid: str) -> Idea | None:
    return (
        await session.execute(select(Idea).where(Idea.uuid == uuid, Idea.companyUuid == company_uuid))
    ).scalar_one_or_none()


async def format_idea_response(
    session: AsyncSession,
    idea: Idea,
    project: dict[str, str] | None = None,
    identities: Mapping[str, ActorIdentity] | None = None,
) -> dict[str, Any]:
    """formatIdeaResponse: `project` is only present when the caller loaded it (update / set-parent)."""
    cu = idea.companyUuid
    out: dict[str, Any] = {
        "uuid": idea.uuid,
        "title": idea.title,
        "content": idea.content,
        "attachments": idea.attachments,
        "status": normalize_idea_status(idea.status),
        "isContainer": idea.isContainer,
        "assignee": await format_assignee_complete(
            session,
            cu,
            idea.assigneeType,
            idea.assigneeUuid,
            idea.assignedAt,
            idea.assignedByUuid,
            idea.assignedByType,
            identities,
        ),
    }
    if project:
        out["project"] = project
    if idea.elaborationStatus is not None:
        out["elaborationStatus"] = idea.elaborationStatus
    if idea.elaborationDepth is not None:
        out["elaborationDepth"] = idea.elaborationDepth
    out["createdBy"] = await format_created_by(session, cu, idea.createdByUuid, None, identities)
    out["createdAt"] = to_iso(idea.createdAt)
    out["updatedAt"] = to_iso(idea.updatedAt)
    return out


async def _project_ref(session: AsyncSession, project_uuid: str) -> dict[str, str]:
    row = (await session.execute(select(Project.uuid, Project.name).where(Project.uuid == project_uuid))).one()
    return {"uuid": row.uuid, "name": row.name}


def _emit(idea: Idea, action: str) -> None:
    event_bus.emit_change(
        {
            "companyUuid": idea.companyUuid,
            "projectUuid": idea.projectUuid,
            "entityType": "idea",
            "entityUuid": idea.uuid,
            "action": action,
        }
    )


async def create_idea(
    session: AsyncSession,
    *,
    company_uuid: str,
    project_uuid: str,
    title: str,
    content: str | None,
    attachments: Any,
    created_by_uuid: str,
    parent_uuid: str | None,
    is_container: bool | None,
) -> dict[str, Any]:
    if parent_uuid:
        parent = await get_idea_row(session, company_uuid, parent_uuid)
        if parent is None:
            raise _bad("Parent idea not found")
        if parent.projectUuid != project_uuid:
            raise _bad("Parent idea must be in the same project")
    idea = Idea(
        companyUuid=company_uuid,
        projectUuid=project_uuid,
        title=title,
        content=content,
        attachments=attachments if _js_truthy(attachments) else None,  # legacy `attachments || undefined`
        status="open",
        createdByUuid=created_by_uuid,
        parentUuid=parent_uuid or None,
        isContainer=False if is_container is None else is_container,
    )
    session.add(idea)
    await session.flush()
    await session.refresh(idea)  # server-side createdAt default
    await session.commit()
    _emit(idea, "created")
    return await format_idea_response(session, idea) | {"parentUuid": idea.parentUuid}


async def update_idea(
    session: AsyncSession,
    company_uuid: str,
    uuid: str,
    data: dict[str, Any],
    actor: tuple[str, str],
) -> dict[str, Any]:
    """`data` holds only the supplied fields among title, content, status, isContainer."""
    idea = await get_idea_row(session, company_uuid, uuid)
    if idea is None:
        raise ApiError(ErrorCode.NOT_FOUND, "Resource not found", 404)  # Prisma P2025
    old_content = idea.content
    for field, value in data.items():
        setattr(idea, field, value)
    idea.updatedAt = utcnow_ms()  # Prisma @updatedAt bumps even when nothing else changed
    changed = [f for f in ("title", "content") if f in data]
    publish = None
    if changed:
        _, publish = await create_activity_in_tx(
            session,
            ActivityParams(
                company_uuid,
                idea.projectUuid,
                "idea",
                idea.uuid,
                actor[0],
                actor[1],
                "edited",
                {"changedFields": changed},
            ),
        )
    await session.commit()
    _emit(idea, "updated")
    if publish:
        publish()
    if data.get("content"):
        await process_mentions(
            session,
            company=company_uuid,
            project_uuid=idea.projectUuid,
            source_type="idea",
            source_uuid=idea.uuid,
            target_type="idea",
            target_uuid=idea.uuid,
            entity_title=idea.title,
            content=data["content"],
            actor_type=actor[0],
            actor_uuid=actor[1],
            old_content=old_content,
        )
    return await format_idea_response(session, idea, await _project_ref(session, idea.projectUuid))


async def get_descendant_rows(session: AsyncSession, company_uuid: str, uuid: str) -> list[Any]:
    """Transitive children (title + assignee), breadth first, storage order like legacy; tolerates cycles."""
    seen: dict[str, Any] = {}
    frontier = [uuid]
    while frontier:
        rows = (
            await session.execute(
                select(Idea.uuid, Idea.title, Idea.assigneeType, Idea.assigneeUuid).where(
                    Idea.companyUuid == company_uuid, Idea.parentUuid.in_(frontier)
                )
            )
        ).all()
        frontier = []
        for child in rows:
            if child.uuid != uuid and child.uuid not in seen:  # defensive: skip self, tolerate cycles
                seen[child.uuid] = child
                frontier.append(child.uuid)
    return list(seen.values())


async def get_descendant_uuids(session: AsyncSession, company_uuid: str, uuid: str) -> list[str]:
    return [r.uuid for r in await get_descendant_rows(session, company_uuid, uuid)]


async def set_idea_parent(
    session: AsyncSession, company_uuid: str, uuid: str, parent_uuid: str | None, actor: tuple[str, str]
) -> dict[str, Any]:
    idea = await get_idea_row(session, company_uuid, uuid)
    if idea is None:
        raise _bad("Idea not found")
    previous = idea.parentUuid
    if parent_uuid:
        if parent_uuid == uuid:
            raise _bad("An idea cannot be its own parent")
        parent = await get_idea_row(session, company_uuid, parent_uuid)
        if parent is None:
            raise _bad("Parent idea not found")
        if parent.projectUuid != idea.projectUuid:
            raise _bad("Parent idea must be in the same project")
        seen: set[str] = set()
        cursor = parent.parentUuid
        while cursor:  # climb the prospective parent's ancestors; reaching `uuid` would close a loop
            if cursor == uuid:
                raise _bad("Cannot set parent: would create a cycle")
            if cursor in seen:
                break
            seen.add(cursor)
            cursor = (
                await session.execute(
                    select(Idea.parentUuid).where(Idea.uuid == cursor, Idea.companyUuid == company_uuid)
                )
            ).scalar_one_or_none()
    idea.parentUuid = parent_uuid or None
    idea.updatedAt = utcnow_ms()
    publish = None
    if idea.parentUuid != previous:
        _, publish = await create_activity_in_tx(
            session,
            ActivityParams(
                company_uuid,
                idea.projectUuid,
                "idea",
                idea.uuid,
                actor[0],
                actor[1],
                "reparented",
                {"fromParentUuid": previous, "toParentUuid": idea.parentUuid},
            ),
        )
    await session.commit()
    _emit(idea, "updated")
    if publish:
        publish()
    return await format_idea_response(session, idea, await _project_ref(session, idea.projectUuid)) | {
        "parentUuid": idea.parentUuid
    }


async def delete_idea(session: AsyncSession, company_uuid: str, uuid: str) -> None:
    """Weak lineage: children become top-level and linked Quick Tasks are unlinked before the idea goes."""
    idea = await get_idea_row(session, company_uuid, uuid)
    if idea is None:
        raise ApiError(ErrorCode.NOT_FOUND, "Resource not found", 404)
    now = utcnow_ms()
    await session.execute(
        update(Idea)
        .where(Idea.companyUuid == company_uuid, Idea.parentUuid == uuid)
        .values(parentUuid=None, updatedAt=now)
        .execution_options(synchronize_session=False)
    )
    await session.execute(
        update(Task)
        .where(Task.companyUuid == company_uuid, Task.ideaUuid == uuid)
        .values(ideaUuid=None, updatedAt=now)
        .execution_options(synchronize_session=False)
    )
    await session.delete(idea)
    await session.commit()
    _emit(idea, "deleted")


REPORT_BEARING_PROPOSAL_STATUSES = ("approved", "closed")


async def _report_counts(
    session: AsyncSession, company_uuid: str, project_uuid: str, idea_uuids: list[str]
) -> dict[str, int]:
    """Completion-report Documents per idea, via the idea-rooted approved/closed proposals that cite it."""
    proposals = (
        await session.execute(
            select(Proposal.uuid, Proposal.inputUuids).where(
                Proposal.projectUuid == project_uuid,
                Proposal.companyUuid == company_uuid,
                Proposal.status.in_(REPORT_BEARING_PROPOSAL_STATUSES),
                Proposal.inputType == "idea",
            )
        )
    ).all()
    page = set(idea_uuids)
    by_proposal: dict[str, list[str]] = {}
    for p in proposals:
        if isinstance(p.inputUuids, list):
            matched = [u for u in p.inputUuids if u in page]
            if matched:
                by_proposal[p.uuid] = matched
    if not by_proposal:
        return {}
    grouped = await session.execute(
        select(Document.proposalUuid, func.count())
        .where(
            Document.companyUuid == company_uuid,
            Document.type == "report",
            Document.proposalUuid.in_(list(by_proposal)),
        )
        .group_by(Document.proposalUuid)
    )
    out: dict[str, int] = {}
    for proposal_uuid, n in grouped.all():
        for idea_uuid in by_proposal.get(proposal_uuid or "", []):
            out[idea_uuid] = out.get(idea_uuid, 0) + n
    return out


async def list_ideas(
    session: AsyncSession,
    company_uuid: str,
    project_uuid: str,
    skip: int,
    take: int,
    status: str | None,
    extra: ColumnElement[bool] | None = None,
) -> tuple[list[dict[str, Any]], int]:
    where = [Idea.projectUuid == project_uuid, Idea.companyUuid == company_uuid]
    if status:
        where.append(Idea.status == status)
    if extra is not None:
        where.append(extra)
    rows = (
        (
            await session.execute(
                select(Idea).where(*where).order_by(Idea.createdAt.desc(), Idea.id.desc()).offset(skip).limit(take)
            )
        )
        .scalars()
        .all()
    )
    total = (await session.execute(select(func.count()).select_from(Idea).where(*where))).scalar_one()
    actors: list[tuple[str, str]] = []
    for i in rows:
        actors += [("user", i.createdByUuid), ("agent", i.createdByUuid)]
        if i.assigneeType and i.assigneeUuid:
            actors.append((i.assigneeType, i.assigneeUuid))
            if i.assignedByUuid:
                actors += [
                    (t, i.assignedByUuid) for t in ([i.assignedByType] if i.assignedByType else ["user", "agent"])
                ]
    identities = await batch_resolve_actor_identities(session, company_uuid, actors)
    out = [await format_idea_response(session, r, None, identities) | {"parentUuid": r.parentUuid} for r in rows]
    if out:
        reports = await _report_counts(session, company_uuid, project_uuid, [o["uuid"] for o in out])
        children = await child_counts_by_parent(session, company_uuid, project_uuid)
        for o in out:
            o["reportCount"] = reports.get(o["uuid"], 0)
            o["childCount"] = children.get(o["uuid"], 0)
    return out, total


async def get_idea(session: AsyncSession, company_uuid: str, uuid: str) -> dict[str, Any] | None:
    idea = await get_idea_row(session, company_uuid, uuid)
    if idea is None:
        return None
    out = await format_idea_response(session, idea, await _project_ref(session, idea.projectUuid))
    out["parentUuid"] = idea.parentUuid
    parent = None
    if idea.parentUuid:
        parent = (
            await session.execute(select(Idea.uuid, Idea.title, Idea.status).where(Idea.uuid == idea.parentUuid))
        ).first()
    out["parent"] = (
        {"uuid": parent.uuid, "title": parent.title, "status": normalize_idea_status(parent.status)} if parent else None
    )
    kids = (
        await session.execute(
            select(Idea.uuid, Idea.title, Idea.status)
            .where(Idea.parentUuid == uuid)
            .order_by(Idea.createdAt.asc(), Idea.id.asc())
        )
    ).all()
    derived: dict[str, str] = {}
    if kids:
        derived = {
            i["uuid"]: i["derivedStatus"]
            for i in await get_ideas_with_derived_status(session, company_uuid, idea.projectUuid)
        }
    out["children"] = [
        {
            "uuid": k.uuid,
            "title": k.title,
            "status": normalize_idea_status(k.status),
            "derivedStatus": derived.get(k.uuid, "todo"),
        }
        for k in kids
    ]
    out["descendantUuids"] = await get_descendant_uuids(session, company_uuid, uuid)
    out["reports"] = await _reports(session, company_uuid, idea.projectUuid, uuid)
    return out


async def get_idea_with_derived_status(session: AsyncSession, company_uuid: str, uuid: str) -> dict[str, Any] | None:
    """`get_idea` plus derivedStatus / badgeHint (themes with children roll up and add childProgress)."""
    out = await get_idea(session, company_uuid, uuid)
    row = await get_idea_row(session, company_uuid, uuid)
    if out is None or row is None:
        return None
    if out["isContainer"] and out["children"]:
        derived, progress = rollup_theme_derived_status([c["derivedStatus"] for c in out["children"]])
        return {**out, "derivedStatus": derived.status, "badgeHint": derived.badge, "childProgress": progress}
    ctx = (await load_idea_task_contexts(session, company_uuid, [(uuid, row.projectUuid)]))[uuid]
    derived = compute_derived_status(row.status, row.elaborationStatus, ctx)
    return {**out, "derivedStatus": derived.status, "badgeHint": derived.badge}


async def _reports(session: AsyncSession, company_uuid: str, project_uuid: str, idea_uuid: str) -> list[dict[str, Any]]:
    proposals = (
        await session.execute(
            select(Proposal.uuid, Proposal.status, Proposal.inputUuids).where(
                Proposal.projectUuid == project_uuid, Proposal.companyUuid == company_uuid
            )
        )
    ).all()
    bearing = [
        p.uuid
        for p in proposals
        if isinstance(p.inputUuids, list) and idea_uuid in p.inputUuids and p.status in REPORT_BEARING_PROPOSAL_STATUSES
    ]
    if not bearing:
        return []
    docs = (
        (
            await session.execute(
                select(Document)
                .where(
                    Document.companyUuid == company_uuid,
                    Document.proposalUuid.in_(bearing),
                    Document.type == "report",
                )
                .order_by(Document.createdAt.desc(), Document.id.desc())
            )
        )
        .scalars()
        .all()
    )
    out = []
    for d in docs:
        creator = await format_created_by(session, company_uuid, d.createdByUuid)
        if creator:
            creator.pop("avatarSeed", None)  # the document payload carries {type, uuid, name} only
        out.append(
            {
                "uuid": d.uuid,
                "type": d.type,
                "title": d.title,
                "version": d.version,
                "proposalUuid": d.proposalUuid,
                "createdBy": creator,
                "createdAt": to_iso(d.createdAt),
                "updatedAt": to_iso(d.updatedAt),
                "content": d.content,
            }
        )
    return out


async def _resolve_assignee_fields(
    session: AsyncSession, company_uuid: str, assignee_type: str, assignee_uuid: str, instance_uuid: str | None
) -> tuple[str, str, tuple[str, str]]:
    """Apply an optional durable AgentInstance pin: -> (stored type, stored uuid, access actor)."""
    if not instance_uuid:
        return assignee_type, assignee_uuid, (assignee_type, assignee_uuid)
    instance = (
        await session.execute(
            select(AgentInstance.uuid, AgentInstance.agentUuid).where(
                AgentInstance.uuid == instance_uuid, AgentInstance.companyUuid == company_uuid
            )
        )
    ).first()
    if instance is None:
        raise _bad("Agent instance not found")  # also covers a foreign-company instance
    return "agent_instance", instance.uuid, ("agent", instance.agentUuid)


async def claim_idea(
    session: AsyncSession,
    *,
    company_uuid: str,
    idea_uuid: str,
    assignee_type: str,
    assignee_uuid: str,
    assigned_by_type: str | None,
    assigned_by_uuid: str | None,
    instance_uuid: str | None,
) -> dict[str, Any]:
    """Self-claim / assign-to-agent: only while unassigned and not yet elaborated."""
    idea = await get_idea_row(session, company_uuid, idea_uuid)
    if idea is None or idea.assigneeUuid:
        raise ApiError(ErrorCode.ALREADY_CLAIMED, "Resource is already claimed", 409)
    if normalize_idea_status(idea.status) == "elaborated":
        raise _bad("Cannot claim an elaborated Idea")  # legacy: unhandled Error => 500 (B-30)
    stored_type, stored_uuid, access_actor = await _resolve_assignee_fields(
        session, company_uuid, assignee_type, assignee_uuid, instance_uuid
    )
    await assert_assignee_project_access(session, company_uuid, access_actor[0], access_actor[1], idea.projectUuid)
    idea.status = "elaborating"
    idea.assigneeType, idea.assigneeUuid = stored_type, stored_uuid
    idea.cwdSource = idea.cwdHost = idea.runtimeCwd = None
    idea.assignedAt = utcnow_ms()
    if assigned_by_type and assigned_by_uuid:
        idea.assignedByType, idea.assignedByUuid = assigned_by_type, assigned_by_uuid
    idea.updatedAt = utcnow_ms()
    await session.commit()
    _emit(idea, "updated")
    return await format_idea_response(session, idea, await _project_ref(session, idea.projectUuid))


async def assign_idea(
    session: AsyncSession,
    *,
    company_uuid: str,
    idea_uuid: str,
    assignee_type: str,
    assignee_uuid: str,
    assigned_by_type: str | None,
    assigned_by_uuid: str | None,
    instance_uuid: str | None = None,
    cwd_source: str | None = None,
    cwd_host: str | None = None,
    runtime_cwd: str | None = None,
) -> dict[str, Any]:
    """assignIdea (UI assign / re-assign): unlike claim_idea it may replace an existing assignee. An open idea moves
    to elaborating, any other status is kept; omitting `instance_uuid` reverts an instance pin to a plain agent."""
    idea = await get_idea_row(session, company_uuid, idea_uuid)
    if idea is None:
        raise _bad("Idea not found")
    stored_type, stored_uuid, access_actor = await _resolve_assignee_fields(
        session, company_uuid, assignee_type, assignee_uuid, instance_uuid
    )
    await assert_assignee_project_access(session, company_uuid, access_actor[0], access_actor[1], idea.projectUuid)
    if idea.status == "open":
        idea.status = "elaborating"
    idea.assigneeType, idea.assigneeUuid = stored_type, stored_uuid
    idea.cwdSource = cwd_source if runtime_cwd and cwd_source and cwd_source.strip() else None
    idea.cwdHost = cwd_host if runtime_cwd else None
    idea.runtimeCwd = runtime_cwd or None
    idea.assignedAt = utcnow_ms()
    if assigned_by_type and assigned_by_uuid:
        idea.assignedByType, idea.assignedByUuid = assigned_by_type, assigned_by_uuid
    idea.updatedAt = utcnow_ms()
    await session.commit()
    _emit(idea, "updated")
    return await format_idea_response(session, idea, await _project_ref(session, idea.projectUuid))


async def release_idea(session: AsyncSession, company_uuid: str, uuid: str) -> dict[str, Any]:
    """Drop the assignment. An elaborated idea keeps its lifecycle and elaboration state; others return to open."""
    idea = await get_idea_row(session, company_uuid, uuid)
    if idea is None:
        raise _bad("Idea not found")
    if normalize_idea_status(idea.status) != "elaborated":
        idea.status = "open"
        idea.elaborationDepth = idea.elaborationStatus = None
    idea.assigneeType = idea.assigneeUuid = None
    idea.cwdSource = idea.cwdHost = idea.runtimeCwd = None
    idea.assignedAt = None
    idea.assignedByType = idea.assignedByUuid = None
    idea.updatedAt = utcnow_ms()
    await session.commit()
    _emit(idea, "updated")
    return await format_idea_response(session, idea, await _project_ref(session, idea.projectUuid))
