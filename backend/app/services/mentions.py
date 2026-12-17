"""@mention parsing, recording and search. Port of src/services/mention.service.ts and decodePinSuffix
(src/lib/mention-format.ts). Callers: app/api/mentionables.py now; comment / idea / task services next (they refuse a
new @mention with 501 until wired to create_mentions).
Tables: Mention (insert, read), User, Agent, Project, Idea, ProjectAgentCwdPreference, DaemonConnection,
DaemonExecution (read); notifications via notification_create (a `mentioned` wake per recipient).

Shortcuts: name ordering uses casefold + lowercase-first tie-break instead of ICU localeCompare; search patterns are
not wildcard-escaped (legacy parity, backlog B-39).
"""

import logging
import re
from typing import Any
from urllib.parse import parse_qsl

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.response import to_iso
from app.models.schema import (
    Agent,
    AgentInstance,
    Comment,
    DaemonConnection,
    DaemonExecution,
    Idea,
    Mention,
    Project,
    ProjectAgentCwdPreference,
    User,
)
from app.services import notifications as notification_inbox
from app.services.activity import ActivityParams, create_activity
from app.services.actor_identity import get_actor_name, resolve_assignee_agent_uuid
from app.services.daemon_connection import (
    ACTIVE_EXECUTION_STATUSES,
    is_effectively_online,
    list_connections_for_agent,
)
from app.services.lineage import resolve_root_idea
from app.services.notification_create import NotificationParams, create_batch, create_batch_with_turns, recipient_auth
from app.services.project_access import (
    filter_recipients_by_project_access,
    private_project_member_uuids,
    resolve_entity_project_uuid,
)
from app.services.project_agent_cwd import resolve_project_agent_cwd_target

log = logging.getLogger(__name__)
MAX_MENTIONS_PER_CONTENT = 10
DEFAULT_EMPTY_QUERY_LIMIT = 5
LINEAGE_TYPES = ("idea", "task", "proposal", "document")
MENTION_REGEX = re.compile(
    r"@\[([^\]]+)\]\((user|agent):([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})(?:\?([^)]*))?\)",
    re.IGNORECASE,
)


def decode_pin_suffix(suffix: str | None) -> dict[str, Any]:
    """`{pinnedHost, pinnedCwd, runtimeCwd?}` from the `?cwd=..&host=..&runtime=1` part of a mention marker."""
    none: dict[str, Any] = {"pinnedHost": None, "pinnedCwd": None}
    if not suffix:
        return none
    params: dict[str, str] = {}
    for key, value in parse_qsl(suffix, keep_blank_values=True):
        params.setdefault(key, value)
    has_cwd, has_host = "cwd" in params, "host" in params
    if not has_cwd and not has_host:
        return none
    raw_cwd = params.get("cwd", "")
    decoded: dict[str, Any] = {
        "pinnedCwd": raw_cwd if has_cwd and raw_cwd != "" else None,
        "pinnedHost": params.get("host", "") if has_host else None,
    }
    if params.get("runtime") == "1":
        decoded["runtimeCwd"] = True
    return decoded


def parse_mentions(content: str) -> list[dict[str, Any]]:
    """Distinct `type:uuid` mentions in order, at most MAX_MENTIONS_PER_CONTENT, pins decoded from the marker."""
    mentions: list[dict[str, Any]] = []
    seen: set[str] = set()
    for match in MENTION_REGEX.finditer(content):
        if len(mentions) >= MAX_MENTIONS_PER_CONTENT:
            break
        kind, uuid_ = match.group(2).lower(), match.group(3).lower()
        key = f"{kind}:{uuid_}"
        if key in seen:
            continue
        seen.add(key)
        ref: dict[str, Any] = {"type": kind, "uuid": uuid_, "displayName": match.group(1)}
        pin = decode_pin_suffix(match.group(4))
        if pin["pinnedHost"] is not None or pin["pinnedCwd"] is not None:
            ref["pinnedHost"], ref["pinnedCwd"] = pin["pinnedHost"], pin["pinnedCwd"]
            if pin.get("runtimeCwd"):
                ref["runtimeCwd"] = True
        mentions.append(ref)
    return mentions


def build_context_snippet(content: str) -> str:
    cleaned = MENTION_REGEX.sub(lambda m: f"@{m.group(1)}", content)
    units = cleaned.encode("utf-16-le")
    if len(units) // 2 <= 120:
        return cleaned
    return units[: 117 * 2].decode("utf-16-le", errors="ignore") + "..."


async def _validate_target(session: AsyncSession, company: str, kind: str, uuid_: str) -> bool:
    model: Any = User if kind == "user" else Agent
    found = await session.execute(select(model.uuid).where(model.uuid == uuid_, model.companyUuid == company))
    return found.first() is not None


async def _actor_user_uuid(session: AsyncSession, company: str, actor_type: str, actor_uuid: str) -> str | None:
    if actor_type == "user":
        return actor_uuid
    owner = await session.execute(select(Agent.ownerUuid).where(Agent.uuid == actor_uuid, Agent.companyUuid == company))
    return owner.scalar_one_or_none()


async def _resolve_mention_target(
    session: AsyncSession,
    *,
    company: str,
    actor_type: str,
    actor_uuid: str,
    project_uuid: str,
    agent_uuid: str,
    entity_type: str | None,
    entity_uuid: str | None,
) -> dict[str, Any] | None:
    actor_user = await _actor_user_uuid(session, company, actor_type, actor_uuid)
    if not actor_user:
        return None
    instance_uuid: str | None = None
    source: str | None = None
    host: str | None = None
    runtime_cwd: str | None = None
    if entity_type and entity_uuid:
        direct = (await resolve_root_idea(session, company, entity_type, entity_uuid)).get("directIdeaUuid")
        if direct:
            idea = (
                await session.execute(
                    select(Idea.assigneeType, Idea.assigneeUuid, Idea.cwdSource, Idea.cwdHost, Idea.runtimeCwd).where(
                        Idea.uuid == direct, Idea.companyUuid == company
                    )
                )
            ).first()
            assignee_agent = (
                await resolve_assignee_agent_uuid(session, company, idea.assigneeType, idea.assigneeUuid)
                if idea
                else None
            )
            if idea and idea.assigneeType == "agent_instance" and idea.assigneeUuid and assignee_agent == agent_uuid:
                instance_uuid = idea.assigneeUuid
                source = "project_fixed" if idea.cwdSource == "project_fixed" else "registered_instance"
                host, runtime_cwd = idea.cwdHost, idea.runtimeCwd
    return await resolve_project_agent_cwd_target(
        session,
        company,
        actor_user,
        project_uuid,
        agent_uuid,
        registered_instance_uuid=instance_uuid,
        registered_source=source,
        registered_host=host,
        registered_runtime_cwd=runtime_cwd,
    )


async def create_mentions(
    session: AsyncSession,
    *,
    company: str,
    source_type: str,
    source_uuid: str,
    content: str,
    actor_type: str,
    actor_uuid: str,
    project_uuid: str,
    entity_title: str,
    exclude_mentions: list[dict[str, str]] | None = None,
    review_anchor: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Record the @mentions of a piece of content and notify (wake) the mentioned users and agents."""
    mentions = parse_mentions(content)
    excluded = {f"{m['type']}:{m['uuid']}" for m in exclude_mentions or []}
    wanted = [
        m
        for m in mentions
        if not (m["type"] == actor_type and m["uuid"] == actor_uuid) and f"{m['type']}:{m['uuid']}" not in excluded
    ]
    existing = [m for m in wanted if await _validate_target(session, company, m["type"], m["uuid"])]
    if not existing:
        return []
    valid = await filter_recipients_by_project_access(
        session, company, project_uuid, existing, lambda m: (m["type"], m["uuid"])
    )
    if not valid:
        return []
    session.add_all(
        Mention(
            companyUuid=company,
            sourceType=source_type,
            sourceUuid=source_uuid,
            mentionedType=m["type"],
            mentionedUuid=m["uuid"],
            actorType=actor_type,
            actorUuid=actor_uuid,
        )
        for m in valid
    )
    await session.commit()
    actor_name = await get_actor_name(session, actor_type, actor_uuid) or "Someone"
    project_name = (
        await session.execute(select(Project.name).where(Project.uuid == project_uuid))
    ).scalar_one_or_none()
    snippet = build_context_snippet(content)
    notif_type, notif_uuid = source_type, source_uuid
    if source_type == "comment":
        target = (
            await session.execute(select(Comment.targetType, Comment.targetUuid).where(Comment.uuid == source_uuid))
        ).first()
        if target is not None:
            notif_type, notif_uuid = target.targetType, target.targetUuid
    params: list[NotificationParams] = []
    for m in valid:
        prefs = await notification_inbox.get_preferences(
            session, await recipient_auth(session, company, m["type"], m["uuid"])
        )
        named_reviewer = m["type"] == "agent" and review_anchor is not None and review_anchor["agentUuid"] == m["uuid"]
        if not prefs["mentioned"] and not named_reviewer:
            continue
        explicit_pin = "pinnedHost" in m or "pinnedCwd" in m
        runtime_pin = m.get("runtimeCwd") is True
        resolved = None
        if m["type"] == "agent" and (not explicit_pin or runtime_pin):
            resolved = await _resolve_mention_target(
                session,
                company=company,
                actor_type=actor_type,
                actor_uuid=actor_uuid,
                project_uuid=project_uuid,
                agent_uuid=m["uuid"],
                entity_type=None if runtime_pin else (notif_type if notif_type in LINEAGE_TYPES else None),
                entity_uuid=None if runtime_pin else notif_uuid,
            )
        extra: dict[str, Any] = {"pinnedHost": m.get("pinnedHost"), "pinnedCwd": m.get("pinnedCwd")}
        if review_anchor is not None and m["type"] == "agent" and m["uuid"] == review_anchor["agentUuid"]:
            extra["sessionAnchorHint"] = review_anchor["sessionAnchorHint"]
        if resolved and resolved["source"] == "project_fixed":
            extra.update(
                resolvedCwdSource=resolved["source"],
                resolvedCwdHost=resolved["host"],
                resolvedRuntimeCwd=resolved["cwd"],
                resolvedCwdAvailability=resolved["availability"],
            )
        elif resolved and resolved["source"] == "registered_instance":
            extra.update(pinnedHost=resolved["host"], pinnedCwd=resolved["cwd"])
        params.append(
            NotificationParams(
                companyUuid=company,
                projectUuid=project_uuid,
                recipientType=m["type"],
                recipientUuid=m["uuid"],
                entityType=notif_type,
                entityUuid=notif_uuid,
                entityTitle=entity_title,
                projectName=project_name or "Unknown Project",
                action="mentioned",
                message=f'{actor_name} mentioned you: "{snippet}"',
                actorType=actor_type,
                actorUuid=actor_uuid,
                actorName=actor_name,
                extra=extra,
            )
        )
    if not params:
        return []
    if review_anchor is not None:
        delivered = await create_batch_with_turns(session, params)
        return [
            {
                "recipientUuid": d["notification"]["recipientUuid"],
                "turnUuid": d["turnUuid"],
                "sessionId": d["sessionId"],
            }
            for d in delivered
        ]
    created = await create_batch(session, params)
    return [{"recipientUuid": n["recipientUuid"], "turnUuid": None, "sessionId": None} for n in created]


async def resolve_user_mentions(
    session: AsyncSession, *, company: str, user_uuids: list[str], entity_type: str, entity_uuid: str
) -> list[dict[str, str]]:
    """Display names for user mention uuids the caller may see (private projects only reveal their members)."""
    if not user_uuids:
        return []
    project = await resolve_entity_project_uuid(session, company, entity_type, entity_uuid)
    if not project:
        return []
    members = await private_project_member_uuids(session, company, project)
    allowed = set(members) if members is not None else None
    visible = [u for u in dict.fromkeys(user_uuids) if allowed is None or u in allowed]
    if not visible:
        return []
    rows = (
        await session.execute(
            select(User.uuid, User.name, User.email).where(
                User.companyUuid == company, User.uuid.in_(visible), User.status == "active", User.deletedAt.is_(None)
            )
        )
    ).all()
    out: list[dict[str, str]] = []
    for row in rows:
        name = (row.name or "").strip() or (row.email or "").strip()
        if name:
            out.append({"uuid": row.uuid, "name": name})
    return out


def _name_key(name: str) -> tuple[str, str]:
    return name.casefold(), name.swapcase()  # approximates localeCompare: case-insensitive, lowercase first on ties


def _sort_key(m: dict[str, Any]) -> tuple[int, int, tuple[str, str]]:
    rank = (0 if m.get("online") else 1) if m["type"] == "agent" else 2
    if rank == 0:
        return 0, m.get("activeCount") or 0, _name_key(m["name"])
    return rank, 0, ("", "")


async def enrich_agent_liveness(session: AsyncSession, company: str, results: list[dict[str, Any]]) -> None:
    agent_uuids = [r["uuid"] for r in results if r["type"] == "agent"]
    if not agent_uuids:
        return
    rows = (
        await session.execute(
            select(DaemonConnection.agentUuid, DaemonConnection.status, DaemonConnection.lastSeenAt).where(
                DaemonConnection.companyUuid == company, DaemonConnection.agentUuid.in_(agent_uuids)
            )
        )
    ).all()
    online = {r.agentUuid for r in rows if is_effectively_online(r.status, r.lastSeenAt)}
    counted = await session.execute(
        select(DaemonExecution.agentUuid, func.count())
        .where(
            DaemonExecution.companyUuid == company,
            DaemonExecution.agentUuid.in_(agent_uuids),
            DaemonExecution.status.in_(ACTIVE_EXECUTION_STATUSES),
        )
        .group_by(DaemonExecution.agentUuid)
    )
    counts = dict(counted.all())
    for r in results:
        if r["type"] == "agent":
            is_online = r["uuid"] in online
            r["online"] = is_online
            r["activeCount"] = counts.get(r["uuid"], 0) if is_online else 0


async def enrich_agent_instances(session: AsyncSession, company: str, results: list[dict[str, Any]]) -> None:
    for r in results:
        if r["type"] == "agent":
            connections = await list_connections_for_agent(session, company, r["uuid"])
            r["instances"] = [
                {
                    "connectionUuid": c["uuid"],
                    "host": c["host"],
                    "cwd": c["cwd"],
                    "effectiveStatus": c["effectiveStatus"],
                }
                for c in connections
            ]


async def enrich_idea_context(
    session: AsyncSession, company: str, results: list[dict[str, Any]], entity_type: str, entity_uuid: str
) -> None:
    if not any(r["type"] == "agent" for r in results):
        return
    direct = (await resolve_root_idea(session, company, entity_type, entity_uuid)).get("directIdeaUuid")
    if not direct:
        return
    idea = (
        await session.execute(
            select(Idea.assigneeType, Idea.assigneeUuid).where(Idea.uuid == direct, Idea.companyUuid == company)
        )
    ).first()
    if idea is None:
        return
    assignee_agent = await resolve_assignee_agent_uuid(session, company, idea.assigneeType, idea.assigneeUuid)
    pin = None
    if idea.assigneeType == "agent_instance" and idea.assigneeUuid:
        pin = (
            await session.execute(
                select(AgentInstance.host, AgentInstance.cwd).where(AgentInstance.uuid == idea.assigneeUuid)
            )
        ).first()
    for r in results:
        if r["type"] != "agent":
            continue
        is_assignee = assignee_agent is not None and r["uuid"] == assignee_agent
        r["isIdeaAssignee"] = is_assignee
        if is_assignee and pin is not None and idea.assigneeUuid:
            r["ideaPin"] = {"host": pin.host, "cwd": pin.cwd, "agentInstanceUuid": idea.assigneeUuid}


async def enrich_project_fixed_cwds(
    session: AsyncSession,
    *,
    company: str,
    actor_type: str,
    actor_uuid: str,
    owner_uuid: str | None,
    results: list[dict[str, Any]],
    project_uuid: str | None,
) -> None:
    agents = [r for r in results if r["type"] == "agent"]
    actor_user = actor_uuid if actor_type == "user" else owner_uuid
    if not agents or not actor_user or not project_uuid:
        return
    p = ProjectAgentCwdPreference
    prefs = {
        row.agentUuid: row
        for row in (
            await session.execute(
                select(p.agentUuid, p.host, p.cwd).where(
                    p.companyUuid == company,
                    p.userUuid == actor_user,
                    p.projectUuid == project_uuid,
                    p.agentUuid.in_([a["uuid"] for a in agents]),
                )
            )
        ).all()
    }
    for r in agents:
        pref = prefs.get(r["uuid"])
        if pref is None:
            continue
        ready = any(i["host"] == pref.host and i["effectiveStatus"] == "online" for i in r.get("instances", []))
        availability = "invalid" if not pref.host or not pref.cwd else ("ready" if ready else "offline")
        r["projectFixedCwd"] = {"host": pref.host, "cwd": pref.cwd, "availability": availability}


def _contains(column: Any, query: str) -> Any:
    return column.ilike(f"%{query}%")


async def search_mentionables(
    session: AsyncSession,
    *,
    company: str,
    query: str,
    actor_type: str,
    actor_uuid: str,
    owner_uuid: str | None = None,
    limit: int = 10,
    with_instances: bool = False,
    entity_type: str | None = None,
    entity_uuid: str | None = None,
) -> list[dict[str, Any]]:
    effective_limit = min(limit, 50)
    project = (
        await resolve_entity_project_uuid(session, company, entity_type, entity_uuid)
        if entity_type and entity_uuid
        else None
    )
    members = await private_project_member_uuids(session, company, project) if project else None
    agent_owner = actor_uuid if actor_type == "user" else (owner_uuid if actor_type == "agent" and owner_uuid else None)
    results: list[dict[str, Any]] = []
    active_owner = select(User.uuid).where(
        User.companyUuid == company, User.status == "active", User.deletedAt.is_(None)
    )
    if not query:
        if agent_owner and (members is None or agent_owner in members):
            rows = (
                await session.execute(
                    select(Agent.uuid, Agent.name, Agent.roles)
                    .where(
                        Agent.companyUuid == company, Agent.ownerUuid == agent_owner, Agent.ownerUuid.in_(active_owner)
                    )
                    .order_by(Agent.createdAt.desc())
                    .limit(effective_limit)
                )
            ).all()
            results = [{"type": "agent", "uuid": r.uuid, "name": r.name, "roles": r.roles} for r in rows]
        cap = min(DEFAULT_EMPTY_QUERY_LIMIT, effective_limit)
    else:
        user_stmt = select(User.uuid, User.name, User.email, User.avatarUrl, User.avatarSeed).where(
            User.companyUuid == company,
            User.status == "active",
            User.deletedAt.is_(None),
            or_(_contains(User.name, query), _contains(User.email, query)),
        )
        if members is not None:
            user_stmt = user_stmt.where(User.uuid.in_(members))
        for u in (await session.execute(user_stmt.limit(effective_limit))).all():
            results.append(
                {
                    "type": "user",
                    "uuid": u.uuid,
                    "name": u.name or u.email or "Unknown",
                    "email": u.email,
                    "avatarUrl": u.avatarUrl,
                    "avatarSeed": u.avatarSeed,
                }
            )
        agent_stmt = select(Agent.uuid, Agent.name, Agent.roles).where(
            Agent.companyUuid == company,
            _contains(Agent.name, query),
            or_(Agent.ownerUuid.is_(None), Agent.ownerUuid.in_(active_owner)),
        )
        if agent_owner:
            if members is not None and agent_owner not in members:
                agent_stmt = agent_stmt.where(Agent.uuid.is_(None))
            else:
                agent_stmt = agent_stmt.where(Agent.ownerUuid == agent_owner)
        elif members is not None:
            agent_stmt = agent_stmt.where(Agent.ownerUuid.in_(members))
        for a in (await session.execute(agent_stmt.limit(effective_limit))).all():
            results.append({"type": "agent", "uuid": a.uuid, "name": a.name, "roles": a.roles})
        cap = effective_limit
    if project:
        results = await filter_recipients_by_project_access(
            session, company, project, results, lambda m: (m["type"], m["uuid"])
        )
    await enrich_agent_liveness(session, company, results)
    results.sort(key=_sort_key)
    sliced = results[:cap]
    if with_instances:
        await enrich_agent_instances(session, company, sliced)
    if entity_type and entity_uuid:
        await enrich_idea_context(session, company, sliced, entity_type, entity_uuid)
        await enrich_project_fixed_cwds(
            session,
            company=company,
            actor_type=actor_type,
            actor_uuid=actor_uuid,
            owner_uuid=owner_uuid,
            results=sliced,
            project_uuid=project,
        )
    return sliced


async def get_mentions_by_source(
    session: AsyncSession, company: str, source_type: str, source_uuid: str
) -> list[dict[str, Any]]:
    rows = (
        await session.execute(
            select(Mention)
            .where(Mention.companyUuid == company, Mention.sourceType == source_type, Mention.sourceUuid == source_uuid)
            .order_by(Mention.createdAt)
        )
    ).scalars()
    return [
        {
            "uuid": m.uuid,
            "mentionedType": m.mentionedType,
            "mentionedUuid": m.mentionedUuid,
            "actorType": m.actorType,
            "actorUuid": m.actorUuid,
            "createdAt": to_iso(m.createdAt),
        }
        for m in rows
    ]


async def process_mentions(
    session: AsyncSession,
    *,
    company: str,
    project_uuid: str,
    source_type: str,
    source_uuid: str,
    target_type: str,
    target_uuid: str,
    entity_title: str,
    content: str,
    actor_type: str,
    actor_uuid: str,
    old_content: str | None = None,
    exclude_old: bool = False,
    review_anchor: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Legacy processNewMentions / processCommentMentions: with `old_content`, only mentions that content did not
    already carry count (append-only); then one `mentioned` activity per mention on the target. Failures are logged,
    never raised (legacy runs this fire-and-forget)."""
    try:
        old = parse_mentions(old_content) if old_content else []
        old_keys = {f"{m['type']}:{m['uuid']}" for m in old}
        fresh = [m for m in parse_mentions(content) if f"{m['type']}:{m['uuid']}" not in old_keys]
        if not fresh:
            return []
        delivered = await create_mentions(
            session,
            company=company,
            source_type=source_type,
            source_uuid=source_uuid,
            content=content,
            actor_type=actor_type,
            actor_uuid=actor_uuid,
            project_uuid=project_uuid,
            entity_title=entity_title,
            exclude_mentions=old if exclude_old else None,
            review_anchor=review_anchor,
        )
        for m in fresh:
            if m["type"] == actor_type and m["uuid"] == actor_uuid:
                continue
            value = {"mentionedType": m["type"], "mentionedUuid": m["uuid"], "mentionedName": m["displayName"]}
            await create_activity(
                session,
                ActivityParams(
                    company, project_uuid, target_type, target_uuid, actor_type, actor_uuid, "mentioned",
                    value | {"sourceType": source_type, "sourceUuid": source_uuid},
                ),
            )  # fmt: skip
        return delivered
    except Exception:
        log.exception("Failed to process %s mentions", source_type)
        await session.rollback()
        return []
