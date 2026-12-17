"""Project activity stream and stats. Port of listActivities* (activity.service.ts) and getProjectStats."""

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.response import to_iso
from app.models.schema import Activity, Document, Idea, Proposal, Task
from app.services.actor_identity import batch_resolve_actor_identities


async def list_activities(
    session: AsyncSession,
    company_uuid: str,
    project_uuid: str,
    skip: int,
    take: int,
    target: tuple[str, str] | None = None,
) -> tuple[list[Activity], int]:
    where = [Activity.projectUuid == project_uuid, Activity.companyUuid == company_uuid]
    if target:
        where += [Activity.targetType == target[0], Activity.targetUuid == target[1]]
    rows = (
        (
            await session.execute(
                # `id desc` is a tie-break the legacy query lacks; ties were previously unordered.
                select(Activity)
                .where(*where)
                .order_by(Activity.createdAt.desc(), Activity.id.desc())
                .offset(skip)
                .limit(take)
            )
        )
        .scalars()
        .all()
    )
    total = (await session.execute(select(func.count()).select_from(Activity).where(*where))).scalar_one()
    return list(rows), total


async def activity_stream(
    session: AsyncSession, company_uuid: str, project_uuid: str, skip: int, take: int
) -> tuple[list[dict[str, Any]], int]:
    """GET /projects/{uuid}/activity rows (only user actors get an avatarSeed)."""
    rows, total = await list_activities(session, company_uuid, project_uuid, skip, take)
    ids = await batch_resolve_actor_identities(
        session, company_uuid, [(a.actorType, a.actorUuid) for a in rows if a.actorType == "user"]
    )
    data = []
    for a in rows:
        actor: dict[str, Any] = {"type": a.actorType, "uuid": a.actorUuid}
        if a.actorType == "user":
            ident = ids.get(f"user:{a.actorUuid}")
            actor["avatarSeed"] = ident.avatar_seed if ident else None
        data.append(
            {
                "uuid": a.uuid,
                "targetType": a.targetType,
                "targetUuid": a.targetUuid,
                "actor": actor,
                "action": a.action,
                "value": a.value,
                "createdAt": to_iso(a.createdAt),
            }
        )
    return data, total


async def recent_activities_with_names(
    session: AsyncSession, company_uuid: str, project_uuid: str, take: int
) -> list[dict[str, Any]]:
    return (await activities_with_names(session, company_uuid, project_uuid, take))[0]


async def activities_with_names(
    session: AsyncSession, company_uuid: str, project_uuid: str, take: int, target: tuple[str, str] | None = None
) -> tuple[list[dict[str, Any]], int]:
    """listActivitiesWithActorNames: newest first, optionally for one target entity."""
    rows, total = await list_activities(session, company_uuid, project_uuid, 0, take, target)
    ids = await batch_resolve_actor_identities(session, company_uuid, [(a.actorType, a.actorUuid) for a in rows])
    out = []
    for a in rows:
        ident = ids.get(f"{a.actorType}:{a.actorUuid}")
        item: dict[str, Any] = {
            "uuid": a.uuid,
            "targetType": a.targetType,
            "targetUuid": a.targetUuid,
            "action": a.action,
            "actorType": a.actorType,
            "actorName": (ident.name if ident else "") or "Unknown",
            "actorUuid": a.actorUuid,
        }
        if a.actorType == "user":
            item["actorAvatarSeed"] = ident.avatar_seed if ident else None
        item |= {
            "value": a.value,
            "sessionUuid": a.sessionUuid,
            "sessionName": a.sessionName,
            "createdAt": to_iso(a.createdAt),
        }
        out.append(item)
    return out, total


async def _by_status(session: AsyncSession, model: Any, company_uuid: str, project_uuid: str) -> dict[str, int]:
    rows = await session.execute(
        select(model.status, func.count())
        .where(model.projectUuid == project_uuid, model.companyUuid == company_uuid)
        .group_by(model.status)
    )
    return dict(rows.all())


async def get_project_stats(session: AsyncSession, company_uuid: str, project_uuid: str) -> dict[str, Any]:
    ideas = await _by_status(session, Idea, company_uuid, project_uuid)
    tasks = await _by_status(session, Task, company_uuid, project_uuid)
    proposals = await _by_status(session, Proposal, company_uuid, project_uuid)
    documents = (
        await session.execute(
            select(func.count())
            .select_from(Document)
            .where(Document.projectUuid == project_uuid, Document.companyUuid == company_uuid)
        )
    ).scalar_one()
    return {
        "ideas": {"total": sum(ideas.values()), "open": ideas.get("open", 0)},
        "tasks": {
            "total": sum(tasks.values()),
            "inProgress": tasks.get("in_progress", 0),
            "todo": tasks.get("open", 0) + tasks.get("assigned", 0),
            "toVerify": tasks.get("to_verify", 0),
            "done": tasks.get("done", 0) + tasks.get("closed", 0),
        },
        "proposals": {"total": sum(proposals.values()), "pending": proposals.get("pending", 0)},
        "documents": {"total": documents},
    }
