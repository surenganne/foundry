"""Documents (PRD / tech design / report ...). Port of document.service.ts.

Only `report` documents have side effects (document/idea change events and a `report_created` Activity); they are
best-effort, exactly like legacy: the insert is the source of truth and a failed side effect is logged and swallowed.
"""

import logging
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.event_bus import event_bus
from app.core.response import to_iso
from app.models.hooks import utcnow_ms
from app.models.schema import Document, Project, Proposal
from app.services.activity import ActivityParams, create_activity
from app.services.actor_identity import format_created_by_unscoped

log = logging.getLogger(__name__)


async def format_document(
    session: AsyncSession, doc: Document, *, include_content: bool, project: dict[str, str] | None = None
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "uuid": doc.uuid,
        "type": doc.type,
        "title": doc.title,
        "version": doc.version,
        "proposalUuid": doc.proposalUuid,
        "createdBy": await format_created_by_unscoped(session, doc.createdByUuid),
        "createdAt": to_iso(doc.createdAt),
        "updatedAt": to_iso(doc.updatedAt),
    }
    if include_content:
        out["content"] = doc.content
    if project is not None:
        out["project"] = project
    return out


async def get_document_row(session: AsyncSession, company_uuid: str, uuid: str) -> Document | None:
    return (
        await session.execute(select(Document).where(Document.uuid == uuid, Document.companyUuid == company_uuid))
    ).scalar_one_or_none()


async def list_documents(
    session: AsyncSession, company_uuid: str, project_uuid: str, skip: int, take: int, doc_type: str | None
) -> tuple[list[dict[str, Any]], int]:
    where = [Document.projectUuid == project_uuid, Document.companyUuid == company_uuid]
    if doc_type:
        where.append(Document.type == doc_type)
    total = (await session.execute(select(func.count()).select_from(Document).where(*where))).scalar_one()
    rows = (
        (
            await session.execute(
                select(Document)
                .where(*where)
                .order_by(Document.updatedAt.desc(), Document.id.desc())
                .offset(skip)
                .limit(take)
            )
        )
        .scalars()
        .all()
    )
    return [await format_document(session, d, include_content=False) for d in rows], total


async def list_documents_by_proposal_uuids(
    session: AsyncSession, company_uuid: str, proposal_uuids: list[str], doc_type: str | None = None
) -> list[dict[str, Any]]:
    """Documents of the given proposals, newest first, with content (reports across an idea's proposals)."""
    if not proposal_uuids:
        return []
    where = [Document.companyUuid == company_uuid, Document.proposalUuid.in_(proposal_uuids)]
    if doc_type:
        where.append(Document.type == doc_type)
    rows = (
        (await session.execute(select(Document).where(*where).order_by(Document.createdAt.desc(), Document.id.desc())))
        .scalars()
        .all()
    )
    return [await format_document(session, d, include_content=True) for d in rows]


async def _project_ref(session: AsyncSession, project_uuid: str) -> dict[str, str] | None:
    row = (await session.execute(select(Project.uuid, Project.name).where(Project.uuid == project_uuid))).first()
    return {"uuid": row.uuid, "name": row.name} if row else None


async def get_document(session: AsyncSession, company_uuid: str, uuid: str) -> dict[str, Any] | None:
    doc = await get_document_row(session, company_uuid, uuid)
    if doc is None:
        return None
    project = await _project_ref(session, doc.projectUuid)
    return await format_document(session, doc, include_content=True, project=project)


async def create_document(
    session: AsyncSession,
    *,
    company_uuid: str,
    project_uuid: str,
    doc_type: str,
    title: str,
    content: str | None,
    created_by_uuid: str,
    proposal_uuid: str | None = None,
) -> dict[str, Any]:
    doc = Document(
        companyUuid=company_uuid,
        projectUuid=project_uuid,
        type=doc_type,
        title=title,
        content=content,
        version=1,
        proposalUuid=proposal_uuid,
        createdByUuid=created_by_uuid,
    )
    session.add(doc)
    await session.commit()
    await session.refresh(doc)
    if doc_type == "report":
        await _report_side_effects(session, doc)
    return await format_document(session, doc, include_content=True)


async def _report_side_effects(session: AsyncSession, doc: Document) -> None:
    """document/created, then (idea-rooted proposals only) idea/updated and a `report_created` activity."""
    base = {"companyUuid": doc.companyUuid, "projectUuid": doc.projectUuid, "actorUuid": doc.createdByUuid}
    try:
        event_bus.emit_change({**base, "entityType": "document", "entityUuid": doc.uuid, "action": "created"})
    except Exception:
        log.warning("Failed to emit document/created event for report %s", doc.uuid, exc_info=True)
    if not doc.proposalUuid:
        return
    try:
        proposal = (
            await session.execute(
                select(Proposal.inputType, Proposal.inputUuids).where(
                    Proposal.uuid == doc.proposalUuid, Proposal.companyUuid == doc.companyUuid
                )
            )
        ).first()
    except Exception:
        log.warning("Failed to resolve parent Idea for report %s", doc.uuid, exc_info=True)
        return
    uuids = proposal.inputUuids if proposal and proposal.inputType == "idea" else None
    first = uuids[0] if isinstance(uuids, list) and uuids else None
    if not isinstance(first, str) or not first:
        return
    try:
        event_bus.emit_change({**base, "entityType": "idea", "entityUuid": first, "action": "updated"})
    except Exception:
        log.warning("Failed to emit idea/updated event for report %s", doc.uuid, exc_info=True)
    try:
        actor = await format_created_by_unscoped(session, doc.createdByUuid)
        await create_activity(
            session,
            ActivityParams(
                doc.companyUuid,
                doc.projectUuid,
                "idea",
                first,
                actor["type"] if actor else "agent",
                doc.createdByUuid,
                "report_created",
                {"reportUuid": doc.uuid, "proposalUuid": doc.proposalUuid, "reportTitle": doc.title},
            ),
        )
    except Exception:
        await session.rollback()
        log.warning("Failed to record report_created Activity for %s", doc.uuid, exc_info=True)


async def update_document(
    session: AsyncSession,
    doc: Document,
    *,
    title: str | None,
    content: str | None,
    set_content: bool,
    increment_version: bool,
) -> dict[str, Any]:
    if title is not None:
        doc.title = title
    if set_content:
        doc.content = content
    if increment_version:
        doc.version = doc.version + 1
    doc.updatedAt = utcnow_ms()  # Prisma bumps @updatedAt even when nothing else changed
    await session.commit()
    await session.refresh(doc)
    project = await _project_ref(session, doc.projectUuid)
    return await format_document(session, doc, include_content=True, project=project)


async def delete_document(session: AsyncSession, doc: Document) -> None:
    await session.delete(doc)
    await session.commit()
