"""Reference artifacts (links attached to a proposal / task / idea). Port of src/services/reference-artifact.service.ts.
Callers: app/api/references.py (and later the MCP tools). Reads/writes the ReferenceArtifact table; create also emits a
change event and a best-effort "reference_added" activity. Plain-Error paths of legacy become 400/404 ApiError here.
"""

import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError
from app.core.event_bus import event_bus
from app.core.response import ErrorCode, to_iso
from app.models.schema import ReferenceArtifact
from app.services.activity import ActivityParams, create_activity
from app.services.actor_identity import format_created_by_unscoped
from app.services.project_access import resolve_entity_project_uuid

log = logging.getLogger(__name__)

REFERENCE_TYPES = ("docs", "repo", "issue_pr", "paper_blog")
REFERENCE_TARGET_TYPES = ("proposal", "task", "idea")


def _bad(message: str) -> ApiError:
    return ApiError(ErrorCode.BAD_REQUEST, message, 400)


def _check_type(value: Any) -> None:
    if value not in REFERENCE_TYPES:
        raise _bad(f"Invalid reference type: {value}")


def _check_url(value: Any) -> None:
    text = value.strip() if isinstance(value, str) else ""
    if not text or not text.lower().startswith(("http://", "https://")):
        raise _bad(f"Invalid reference url: {value}")


async def _format(session: AsyncSession, row: ReferenceArtifact) -> dict[str, Any]:
    kind = row.createdByType if row.createdByType in ("user", "agent") else None
    return {
        "uuid": row.uuid,
        "targetType": row.targetType,
        "targetUuid": row.targetUuid,
        "type": row.type,
        "url": row.url,
        "title": row.title,
        "notes": row.notes,
        "createdBy": await format_created_by_unscoped(session, row.createdByUuid, kind),
        "createdAt": to_iso(row.createdAt),
        "updatedAt": to_iso(row.updatedAt),
    }


async def list_references(
    session: AsyncSession, company: str, target_type: str, target_uuid: str
) -> list[dict[str, Any]]:
    stmt = (
        select(ReferenceArtifact)
        .where(
            ReferenceArtifact.companyUuid == company,
            ReferenceArtifact.targetType == target_type,
            ReferenceArtifact.targetUuid == target_uuid,
        )
        .order_by(ReferenceArtifact.createdAt.asc(), ReferenceArtifact.id.asc())
    )
    return [await _format(session, r) for r in (await session.execute(stmt)).scalars()]


async def _row(session: AsyncSession, company: str, uuid: str) -> ReferenceArtifact | None:
    stmt = select(ReferenceArtifact).where(ReferenceArtifact.uuid == uuid, ReferenceArtifact.companyUuid == company)
    return (await session.execute(stmt)).scalar_one_or_none()


async def get_reference(session: AsyncSession, company: str, uuid: str) -> dict[str, Any] | None:
    row = await _row(session, company, uuid)
    return await _format(session, row) if row else None


async def create_reference(
    session: AsyncSession,
    company: str,
    target_type: str,
    target_uuid: str,
    type_: str,
    url: str,
    title: str,
    notes: str | None,
    created_by_type: str,
    created_by_uuid: str,
) -> dict[str, Any]:
    _check_type(type_)
    _check_url(url)
    if target_type not in REFERENCE_TARGET_TYPES:
        raise _bad(f"Unsupported reference targetType: {target_type}")
    project_uuid = await resolve_entity_project_uuid(session, company, target_type, target_uuid)
    if not project_uuid:
        raise ApiError(ErrorCode.NOT_FOUND, f"Target {target_type} with UUID {target_uuid} not found", 404)
    row = ReferenceArtifact(
        companyUuid=company,
        targetType=target_type,
        targetUuid=target_uuid,
        type=type_,
        url=url,
        title=title,
        notes=notes,
        createdByType=created_by_type,
        createdByUuid=created_by_uuid,
    )
    session.add(row)
    await session.commit()
    await session.refresh(row)
    event_bus.emit_change(
        {"companyUuid": company, "projectUuid": project_uuid, "entityType": target_type}
        | {"entityUuid": target_uuid, "action": "updated", "actorUuid": created_by_uuid}
    )
    try:
        await create_activity(
            session,
            ActivityParams(
                company_uuid=company,
                project_uuid=project_uuid,
                target_type=target_type,
                target_uuid=target_uuid,
                actor_type=created_by_type,
                actor_uuid=created_by_uuid,
                action="reference_added",
                value={"referenceUuid": row.uuid, "type": row.type, "url": row.url, "title": row.title},
            ),
        )
    except Exception:  # legacy: activity is best effort and never fails the create
        await session.rollback()
        log.warning("Failed to record reference_added activity", exc_info=True)
    return await _format(session, row)


async def update_reference(session: AsyncSession, company: str, uuid: str, changes: dict[str, Any]) -> dict[str, Any]:
    """`changes` holds only the keys the caller sent (type/url/title/notes)."""
    if "type" in changes:
        _check_type(changes["type"])
    if "url" in changes:
        _check_url(changes["url"])
    row = await _row(session, company, uuid)
    if row is None:
        raise ApiError(ErrorCode.NOT_FOUND, "Reference not found", 404)
    for key, value in changes.items():
        setattr(row, key, value)
    await session.commit()
    await session.refresh(row)
    return await _format(session, row)


async def delete_reference(session: AsyncSession, company: str, uuid: str) -> None:
    row = await _row(session, company, uuid)
    if row is None:
        raise ApiError(ErrorCode.NOT_FOUND, "Reference not found", 404)
    await session.delete(row)
    await session.commit()


async def create_references(
    session: AsyncSession,
    company: str,
    target_type: str,
    target_uuid: str,
    items: list[dict[str, Any]] | None,
    created_by: tuple[str, str],
) -> dict[str, list[dict[str, Any]]]:
    """createReferences: best effort per item; failures are reported by index instead of aborting the batch."""
    created: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    for index, item in enumerate(items or []):
        try:
            created.append(
                await create_reference(
                    session,
                    company,
                    target_type,
                    target_uuid,
                    item.get("type") or "",
                    item.get("url") or "",
                    item.get("title") or "",
                    item.get("notes"),
                    created_by[0],
                    created_by[1],
                )
            )
        except ApiError as exc:
            await session.rollback()
            failed.append({"index": index, "url": item.get("url"), "title": item.get("title"), "error": exc.message})
    return {"created": created, "errors": failed}
