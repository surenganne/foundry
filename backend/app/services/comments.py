"""Comments on ideas / proposals / tasks / documents. Port of src/services/comment.service.ts.

Callers: app/api/comments.py (GET / POST /api/comments); `delete_comment` is service-only (legacy reaches it through a
server action). Data: Comment rows plus the target rows for existence / project lookup; Mention rows on delete.
@mentions in a new comment are processed after the commit (mentions.process_mentions); review anchors are not ported.
"""

from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError
from app.core.event_bus import event_bus
from app.core.response import ErrorCode, to_iso
from app.models.schema import Agent, Comment, Document, Idea, Mention, Proposal, Task, User
from app.services.actor_identity import batch_resolve_actor_identities
from app.services.mentions import process_mentions
from app.services.project_access import resolve_entity_project_uuid

TARGET_TYPES = ("idea", "proposal", "task", "document")
_TARGET_MODELS: dict[str, Any] = {"idea": Idea, "proposal": Proposal, "task": Task, "document": Document}
COMMENT_NOT_DELETABLE = "Comment cannot be deleted"


async def validate_target_exists(session: AsyncSession, target_type: str, target_uuid: str, company_uuid: str) -> bool:
    model = _TARGET_MODELS.get(target_type)
    if model is None:
        return False
    found = await session.execute(
        select(model.uuid).where(model.uuid == target_uuid, model.companyUuid == company_uuid)
    )
    return found.first() is not None


async def _responses(session: AsyncSession, rows: list[Comment], company_uuid: str) -> list[dict[str, Any]]:
    identities = await batch_resolve_actor_identities(
        session, company_uuid, [(c.authorType, c.authorUuid) for c in rows]
    )
    out: list[dict[str, Any]] = []
    for c in rows:
        found = identities.get(f"{c.authorType}:{c.authorUuid}")
        author: dict[str, Any] = {
            "type": c.authorType,
            "uuid": c.authorUuid,
            "name": found.name if found else "Unknown",
        }
        if c.authorType == "user":
            author["avatarSeed"] = found.avatar_seed if found else None
        out.append(
            {
                "uuid": c.uuid,
                "targetType": c.targetType,
                "targetUuid": c.targetUuid,
                "content": c.content,
                "author": author,
                "createdAt": to_iso(c.createdAt),
                "updatedAt": to_iso(c.updatedAt),
            }
        )
    return out


def _newest_first() -> tuple[Any, Any]:
    return Comment.createdAt.desc(), Comment.id.desc()


async def list_comments(
    session: AsyncSession,
    company_uuid: str,
    target_type: str,
    target_uuid: str,
    *,
    skip: int = 0,
    take: int = 20,
    cursor: str | None = None,
    limit: int | None = None,
) -> dict[str, Any]:
    """Offset mode returns {comments, total}; cursor mode (limit given) adds nextCursor / hasMore."""
    if not await validate_target_exists(session, target_type, target_uuid, company_uuid):
        empty: dict[str, Any] = {"comments": [], "total": 0}
        return empty | ({"nextCursor": None, "hasMore": False} if limit is not None else {})
    where = [Comment.companyUuid == company_uuid, Comment.targetType == target_type, Comment.targetUuid == target_uuid]
    total = (await session.execute(select(func.count()).select_from(Comment).where(*where))).scalar_one()
    query = select(Comment).where(*where).order_by(*_newest_first())
    if limit is None:
        rows = list((await session.execute(query.offset(skip).limit(take))).scalars().all())
        return {"comments": await _responses(session, rows, company_uuid), "total": total}
    if cursor:  # a cursor that is not a comment of this target degrades to the newest page
        anchor = (await session.execute(select(Comment).where(*where, Comment.uuid == cursor))).scalar_one_or_none()
        if anchor is not None:
            query = query.where(
                (Comment.createdAt < anchor.createdAt)
                | ((Comment.createdAt == anchor.createdAt) & (Comment.id < anchor.id))
            )
    rows = list((await session.execute(query.limit(limit + 1))).scalars().all())
    has_more = len(rows) > limit
    page = rows[:limit]
    return {
        "comments": await _responses(session, page, company_uuid),
        "total": total,
        "nextCursor": page[-1].uuid if has_more else None,
        "hasMore": has_more,
    }


async def resolve_agent_owners(session: AsyncSession, comments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Attach `author.owner` {uuid, name} to agent-authored comments (two queries at most)."""
    agent_uuids = sorted({c["author"]["uuid"] for c in comments if c["author"]["type"] == "agent"})
    owner_of: dict[str, str] = {}
    names: dict[str, str] = {}
    if agent_uuids:
        for a in (await session.execute(select(Agent.uuid, Agent.ownerUuid).where(Agent.uuid.in_(agent_uuids)))).all():
            if a.ownerUuid:
                owner_of[a.uuid] = a.ownerUuid
        if owner_of:
            for u in (
                await session.execute(
                    select(User.uuid, User.name, User.email).where(User.uuid.in_(sorted(set(owner_of.values()))))
                )
            ).all():
                names[u.uuid] = u.name or u.email or "Unknown"
    out = []
    for c in comments:
        author = dict(c["author"])
        owner = owner_of.get(author["uuid"]) if author["type"] == "agent" else None
        if owner and owner in names:
            author["owner"] = {"uuid": owner, "name": names[owner]}
        out.append(c | {"author": author})
    return out


async def create_comment(
    session: AsyncSession,
    *,
    company_uuid: str,
    target_type: str,
    target_uuid: str,
    content: str,
    author_type: str,
    author_uuid: str,
    review_anchor: dict[str, str] | None = None,
) -> dict[str, Any]:
    """`review_anchor` ({agentUuid, sessionAnchorHint}) is the structured review dispatch (foundry_request_review):
    the response then carries `reviewDispatch` ({turnUuid, sessionId} of the named reviewer's wake, else None)."""
    if not await validate_target_exists(session, target_type, target_uuid, company_uuid):
        raise ApiError(ErrorCode.NOT_FOUND, f"Target {target_type} with UUID {target_uuid} not found", 404)
    row = Comment(
        companyUuid=company_uuid,
        targetType=target_type,
        targetUuid=target_uuid,
        content=content,
        authorType=author_type,
        authorUuid=author_uuid,
    )
    session.add(row)
    await session.commit()
    await session.refresh(row)
    response = (await _responses(session, [row], company_uuid))[0]
    await _emit_target_updated(session, company_uuid, target_type, target_uuid, author_uuid)
    project_uuid = await resolve_entity_project_uuid(session, company_uuid, target_type, target_uuid)
    delivered: list[dict[str, Any]] = []
    if project_uuid:
        delivered = await process_mentions(
            session,
            company=company_uuid,
            project_uuid=project_uuid,
            source_type="comment",
            source_uuid=response["uuid"],
            target_type=target_type,
            target_uuid=target_uuid,
            entity_title=await _entity_title(session, target_type, target_uuid),
            content=content,
            actor_type=author_type,
            actor_uuid=author_uuid,
            review_anchor=review_anchor,
        )
    if review_anchor:
        hit = next((d for d in delivered if d["recipientUuid"] == review_anchor["agentUuid"]), None)
        response = response | {
            "reviewDispatch": {"turnUuid": hit["turnUuid"], "sessionId": hit["sessionId"]} if hit else None
        }
    return response


async def _entity_title(session: AsyncSession, target_type: str, target_uuid: str) -> str:
    model = _TARGET_MODELS[target_type]
    title = (await session.execute(select(model.title).where(model.uuid == target_uuid))).scalar_one_or_none()
    return title or f"Unknown {target_type.capitalize()}"


async def _emit_target_updated(
    session: AsyncSession, company_uuid: str, target_type: str, target_uuid: str, actor_uuid: str
) -> None:
    project_uuid = await resolve_entity_project_uuid(session, company_uuid, target_type, target_uuid)
    if project_uuid:
        event_bus.emit_change(
            {"companyUuid": company_uuid, "projectUuid": project_uuid, "entityType": target_type}
            | {"entityUuid": target_uuid, "action": "updated", "actorUuid": actor_uuid}
        )


async def delete_comment(session: AsyncSession, company_uuid: str, comment_uuid: str, acting_user_uuid: str) -> None:
    """Only the author, or the owner of an agent author, may delete; every failure is the same error (no leak)."""
    comment = (
        await session.execute(select(Comment).where(Comment.uuid == comment_uuid, Comment.companyUuid == company_uuid))
    ).scalar_one_or_none()
    refused = ApiError(ErrorCode.BAD_REQUEST, COMMENT_NOT_DELETABLE, 400)
    if comment is None:
        raise refused
    can_delete = comment.authorType == "user" and comment.authorUuid == acting_user_uuid
    if not can_delete and comment.authorType == "agent":
        owned = await session.execute(
            select(Agent.uuid).where(
                Agent.uuid == comment.authorUuid, Agent.companyUuid == company_uuid, Agent.ownerUuid == acting_user_uuid
            )
        )
        can_delete = owned.first() is not None
    if not can_delete:
        raise refused
    project_uuid = await resolve_entity_project_uuid(session, company_uuid, comment.targetType, comment.targetUuid)
    if not project_uuid:
        raise refused
    target_type, target_uuid = comment.targetType, comment.targetUuid
    await session.execute(
        delete(Mention).where(
            Mention.companyUuid == company_uuid, Mention.sourceType == "comment", Mention.sourceUuid == comment.uuid
        )
    )
    await session.delete(comment)
    await session.commit()
    event_bus.emit_change(
        {"companyUuid": company_uuid, "projectUuid": project_uuid, "entityType": target_type}
        | {"entityUuid": target_uuid, "action": "updated", "actorUuid": acting_user_uuid}
    )
