"""Connectors, part 2: the sync engine (outbound enqueue + push, inbound apply, webhook handling, polling).

Outbound: an after-commit listener on the in-process event bus turns task changes into IntegrationOutbox rows (never
raising into the request); the worker (integration_worker) pushes them. What leaves Foundry is exactly
`build_snapshot`: title, description, status, priority, story points, acceptance criteria as a checklist and a
back-link. Never people.

Inbound: webhook deliveries and polled issues go through `apply_external_issue`, which changes tasks ONLY through the
task service (`tasks.update_task` / `tasks.create_task`), attributed to the connection's creator with a "via <provider>"
marker. Loop guard: an event is ignored when its timestamp is not newer than the last one we saw / pushed, and a
no-op (same title, same mapped status) never touches the task. Gate rule: Foundry's own rules win; a rejected status
change is recorded as an activity and the authoritative Foundry state is pushed back.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.core.event_bus import event_bus
from app.integrations import registry
from app.integrations.base import (
    FOUNDRY_PRIORITIES,
    FOUNDRY_STATUSES,
    Credentials,
    ExternalIssue,
    IssueDraft,
    IssuePatch,
)
from app.integrations.crypto import Crypto
from app.integrations.errors import ProviderError
from app.models.hooks import utcnow_ms
from app.models.schema import (
    AcceptanceCriterion,
    Comment,
    ExternalLink,
    IntegrationConnection,
    IntegrationInbound,
    IntegrationOutbox,
    IntegrationProjectLink,
    Task,
)
from app.services import integrations as svc
from app.services import tasks
from app.services.activity import ActivityParams, create_activity

log = logging.getLogger("foundry.integrations")
_background: set[asyncio.Task[None]] = set()
MAX_TITLE = 500
MAX_COMMENT_CHARS = 4000
MAX_POLL_ISSUES = 200
MAX_RESYNC_TASKS = 1000
COMMENT_LOOKBACK = timedelta(minutes=5)


# ---- what leaves Foundry ------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Snapshot:
    title: str
    description: str
    status: str
    priority: str
    story_points: float | None

    def digest(self) -> str:
        blob = json.dumps(self.__dict__, sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(blob.encode()).hexdigest()


def task_url(settings: Settings, task: Task) -> str:
    base = settings.public_base_url
    return f"{base}/projects/{task.projectUuid}/tasks/{task.uuid}" if base else f"Foundry task {task.uuid}"


async def build_snapshot(session: AsyncSession, settings: Settings, task: Task) -> Snapshot:
    """The ONLY projection of a task that is ever sent to a vendor (data minimisation)."""
    rows = (
        await session.execute(
            select(AcceptanceCriterion.description, AcceptanceCriterion.status)
            .where(AcceptanceCriterion.taskUuid == task.uuid)
            .order_by(AcceptanceCriterion.sortOrder, AcceptanceCriterion.id)
        )
    ).all()
    parts = [(task.description or "").strip()]
    if rows:
        parts.append(
            "**Acceptance criteria**\n"
            + "\n".join(f"- [{'x' if r.status == 'passed' else ' '}] {r.description}" for r in rows)
        )
    elif task.acceptanceCriteria:
        parts.append("**Acceptance criteria**\n" + task.acceptanceCriteria.strip())
    parts.append(f"---\nFoundry: {task_url(settings, task)}")
    priority = task.priority if task.priority in FOUNDRY_PRIORITIES else "medium"
    return Snapshot(task.title, "\n\n".join(p for p in parts if p), task.status, priority, task.storyPoints)


def _naive(dt: datetime | None) -> datetime | None:
    """Naive UTC truncated to milliseconds, exactly like the TIMESTAMP(3) columns it is compared with."""
    if dt is None:
        return None
    naive = dt.astimezone(UTC).replace(tzinfo=None) if dt.tzinfo is not None else dt
    return naive.replace(microsecond=naive.microsecond // 1000 * 1000)


# ---- outbound: enqueue --------------------------------------------------------------------------------------
async def _push_links(session: AsyncSession, company: str, project: str, *, comments: bool = False) -> list[Any]:
    stmt = (
        select(IntegrationProjectLink, IntegrationConnection)
        .join(IntegrationConnection, IntegrationConnection.uuid == IntegrationProjectLink.connectionUuid)
        .where(
            IntegrationProjectLink.companyUuid == company,
            IntegrationProjectLink.projectUuid == project,
            IntegrationProjectLink.enabled.is_(True),
            IntegrationProjectLink.pushEnabled.is_(True),
            IntegrationConnection.status == "active",
        )
    )
    if comments:
        stmt = stmt.where(IntegrationProjectLink.syncComments.is_(True))
    return list((await session.execute(stmt)).all())


async def enqueue(
    session: AsyncSession, company: str, connection: str, entity: str, op: str, payload: dict[str, Any] | None = None
) -> bool:
    """Add an outbox row unless an equivalent one is already waiting (the worker always pushes the CURRENT state)."""
    if op in ("create", "update"):
        waiting = (
            await session.execute(
                select(IntegrationOutbox.id)
                .where(
                    IntegrationOutbox.connectionUuid == connection,
                    IntegrationOutbox.entityUuid == entity,
                    IntegrationOutbox.op.in_(("create", "update")),
                    IntegrationOutbox.status == "pending",
                    IntegrationOutbox.attempts == 0,
                )
                .limit(1)
            )
        ).first()
        if waiting:
            return False
    session.add(
        IntegrationOutbox(
            companyUuid=company, connectionUuid=connection, entityType="task", entityUuid=entity, op=op,
            payload=payload or {},
        )
    )  # fmt: skip
    return True


async def handle_change(session: AsyncSession, settings: Settings, event: Mapping[str, Any]) -> int:
    """task created/updated -> outbox rows. Returns how many were added."""
    if event.get("entityType") != "task" or event.get("action") not in ("created", "updated"):
        return 0
    task = (
        await session.execute(
            select(Task).where(Task.uuid == event["entityUuid"], Task.companyUuid == event["companyUuid"])
        )
    ).scalar_one_or_none()
    if task is None:
        return 0
    added = 0
    for _link, conn in await _push_links(session, task.companyUuid, task.projectUuid):
        ext = (
            await session.execute(
                select(ExternalLink).where(
                    ExternalLink.connectionUuid == conn.uuid, ExternalLink.entityUuid == task.uuid
                )
            )
        ).scalar_one_or_none()
        if ext is not None and ext.lastPushedHash == (await build_snapshot(session, settings, task)).digest():
            continue  # nothing new for the vendor (also what an inbound apply produces)
        added += await enqueue(session, task.companyUuid, conn.uuid, task.uuid, "update" if ext else "create")
    await session.commit()
    return added


async def handle_activity(session: AsyncSession, event: Mapping[str, Any]) -> int:
    """task comment_added -> comment rows for links with syncComments (content is read at push time)."""
    if event.get("targetType") != "task" or event.get("action") != "comment_added":
        return 0
    task = (
        await session.execute(
            select(Task.uuid, Task.projectUuid, Task.companyUuid).where(
                Task.uuid == event["targetUuid"], Task.companyUuid == event["companyUuid"]
            )
        )
    ).first()
    if task is None:
        return 0
    recent = (
        await session.execute(
            select(Comment.uuid).where(
                Comment.companyUuid == task.companyUuid, Comment.targetType == "task", Comment.targetUuid == task.uuid,
                Comment.createdAt >= utcnow_ms() - COMMENT_LOOKBACK,
            )
        )
    ).scalars().all()  # fmt: skip
    added = 0
    for _link, conn in await _push_links(session, task.companyUuid, task.projectUuid, comments=True):
        queued = {
            r[0]
            for r in (
                await session.execute(
                    select(IntegrationOutbox.payload["commentUuid"].astext).where(
                        IntegrationOutbox.connectionUuid == conn.uuid,
                        IntegrationOutbox.entityUuid == task.uuid,
                        IntegrationOutbox.op == "comment",
                    )
                )
            ).all()
        }
        for comment_uuid in recent:
            if comment_uuid not in queued:
                added += await enqueue(
                    session, task.companyUuid, conn.uuid, task.uuid, "comment", {"commentUuid": comment_uuid}
                )
    await session.commit()
    return added


def install(sessions: async_sessionmaker[AsyncSession], settings: Settings) -> Callable[[], None]:
    """Subscribe to "change" and "activity"; errors are logged and swallowed. Returns the unsubscribe function."""

    async def run(handler: Callable[[AsyncSession], Any]) -> None:
        try:
            async with sessions() as session:
                await handler(session)
        except Exception:
            log.error("Connector enqueue failed", exc_info=False)

    def spawn(handler: Callable[[AsyncSession], Any]) -> None:
        task = asyncio.get_running_loop().create_task(run(handler))
        _background.add(task)
        task.add_done_callback(_background.discard)

    def on_change(event: dict[str, Any]) -> None:
        if event.get("entityType") == "task" and not event.get("_remote"):
            spawn(lambda s: handle_change(s, settings, event))

    def on_activity(event: dict[str, Any]) -> None:
        if event.get("action") == "comment_added" and event.get("targetType") == "task" and not event.get("_remote"):
            spawn(lambda s: handle_activity(s, event))

    off_change = event_bus.on("change", on_change)
    off_activity = event_bus.on("activity", on_activity)

    def off() -> None:
        off_change()
        off_activity()

    return off


# ---- outbound: push (called by the worker for one claimed row) ----------------------------------------------
async def _link_for(session: AsyncSession, conn: IntegrationConnection, project: str) -> IntegrationProjectLink | None:
    return (
        await session.execute(
            select(IntegrationProjectLink).where(
                IntegrationProjectLink.connectionUuid == conn.uuid,
                IntegrationProjectLink.projectUuid == project,
                IntegrationProjectLink.enabled.is_(True),
            )
        )
    ).scalar_one_or_none()


async def _ext(session: AsyncSession, conn_uuid: str, task_uuid: str) -> ExternalLink | None:
    return (
        await session.execute(
            select(ExternalLink).where(ExternalLink.connectionUuid == conn_uuid, ExternalLink.entityUuid == task_uuid)
        )
    ).scalar_one_or_none()


def _status_id(link: IntegrationProjectLink, status: str) -> str | None:
    mapping = link.statusMapping if isinstance(link.statusMapping, dict) else {}
    value = mapping.get(status)
    return value if isinstance(value, str) else None


async def push(
    session: AsyncSession, settings: Settings, conn: IntegrationConnection, creds: Credentials, row: IntegrationOutbox
) -> str:
    """Execute one outbox row. Returns "pushed" | "skipped". Raises ProviderError."""
    provider = registry.get(conn.provider)
    if provider is None:
        raise ProviderError("config", "Provider adapter is not available")
    task = (
        await session.execute(select(Task).where(Task.uuid == row.entityUuid, Task.companyUuid == row.companyUuid))
    ).scalar_one_or_none()
    if task is None:
        return "skipped"
    link = await _link_for(session, conn, task.projectUuid)
    if link is None or not link.pushEnabled:
        return "skipped"
    ext = await _ext(session, conn.uuid, task.uuid)

    if row.op == "comment":
        comment_uuid = str(cast(dict[str, Any], row.payload).get("commentUuid"))
        comment = (
            await session.execute(
                select(Comment.content).where(
                    Comment.uuid == comment_uuid,
                    Comment.companyUuid == row.companyUuid,
                )
            )
        ).scalar_one_or_none()
        if comment is None or not link.syncComments:
            return "skipped"
        if ext is None:
            raise ProviderError("transient", "The task is not synced yet; the comment will follow")
        await provider.add_comment(creds, ext.externalId, "Comment from Foundry:\n\n" + comment[:MAX_COMMENT_CHARS])
        return "pushed"

    snap = await build_snapshot(session, settings, task)
    digest = snap.digest()
    if ext is not None and ext.lastPushedHash == digest:
        return "skipped"  # loop guard: the vendor already has this state (e.g. we just applied it from there)
    status_id = _status_id(link, snap.status)
    if ext is None:
        issue = await provider.create_issue(
            creds, link.externalContainerId,
            IssueDraft(snap.title, snap.description, status_id, snap.priority, snap.story_points),  # type: ignore[arg-type]
        )  # fmt: skip
        ext = ExternalLink(
            companyUuid=task.companyUuid, connectionUuid=conn.uuid, entityType="task", entityUuid=task.uuid,
            externalId=issue.id,
        )  # fmt: skip
        session.add(ext)
    else:
        issue = await provider.update_issue(
            creds, ext.externalId,
            IssuePatch(snap.title, snap.description, status_id, snap.priority, snap.story_points),  # type: ignore[arg-type]
        )  # fmt: skip
    ext.externalKey, ext.externalUrl = issue.key, issue.url
    ext.lastPushedHash = digest
    ext.lastExternalUpdatedAt = _naive(issue.updated_at) or ext.lastExternalUpdatedAt
    conn.lastSyncAt = utcnow_ms()
    conn.lastError = None
    await session.commit()
    return "pushed"


# ---- inbound ------------------------------------------------------------------------------------------------
def external_to_foundry_status(mapping: Mapping[str, Any], external_status: str | None, current: str) -> str | None:
    if external_status is None:
        return None
    candidates = [s for s in FOUNDRY_STATUSES if mapping.get(s) == external_status]
    if not candidates:
        return None
    return current if current in candidates else candidates[0]


async def _gate(session: AsyncSession, task: Task, target: str) -> str | None:
    """Foundry's own rules for an external status change (the kanban board rules). None = allowed, else the reason."""
    if target == "in_progress":
        resolution = await tasks.check_dependencies_resolved(session, task.uuid)
        if not resolution["resolved"]:
            return "Dependencies are not resolved"
    if target == "done":
        if task.status != "to_verify":
            return "A task can only be done after it was submitted for verification"
        gate = await tasks.check_acceptance_criteria_gate(session, task.uuid)
        if not gate["allowed"]:
            return str(gate.get("reason") or "Not all required acceptance criteria are passed")
    return None


async def _activity(session: AsyncSession, conn: IntegrationConnection, task: Task, action: str, value: Any) -> None:
    await create_activity(
        session,
        ActivityParams(
            company_uuid=task.companyUuid, project_uuid=task.projectUuid, target_type="task", target_uuid=task.uuid,
            actor_type="user", actor_uuid=conn.createdByUuid, action=action, value=value,
        ),
    )  # fmt: skip


async def apply_external_issue(
    session: AsyncSession,
    settings: Settings,
    conn: IntegrationConnection,
    link: IntegrationProjectLink,
    issue: ExternalIssue,
    *,
    allow_import: bool = True,
) -> str:
    """Apply one external issue state. Returns an outcome label (tests and logs): applied | noop | stale |
    foundry_newer | rejected | imported | ignored."""
    ts = _naive(issue.updated_at)
    ext = (
        await session.execute(
            select(ExternalLink).where(ExternalLink.connectionUuid == conn.uuid, ExternalLink.externalId == issue.id)
        )
    ).scalar_one_or_none()
    if ext is None:
        if not (allow_import and link.importNew and link.pullEnabled and link.enabled):
            return "ignored"
        if issue.container_id not in (None, link.externalContainerId):
            return "ignored"
        return await _import(session, settings, conn, link, issue, ts)

    task = (
        await session.execute(select(Task).where(Task.uuid == ext.entityUuid, Task.companyUuid == conn.companyUuid))
    ).scalar_one_or_none()
    if task is None or task.projectUuid != link.projectUuid:
        return "ignored"
    if ts is not None and ext.lastExternalUpdatedAt is not None and ts <= ext.lastExternalUpdatedAt:
        return "stale"  # echo of our own push or a duplicate / out-of-order delivery
    if ts is not None:
        ext.lastExternalUpdatedAt = ts
    if ts is not None and ts < task.updatedAt:
        await session.commit()
        return "foundry_newer"  # last write wins: Foundry changed after this external edit

    mapping = link.statusMapping if isinstance(link.statusMapping, dict) else {}
    changes: dict[str, Any] = {}
    title = (issue.title or "").strip()[:MAX_TITLE]
    if title and title != task.title:
        changes["title"] = title
    target = external_to_foundry_status(mapping, issue.status_id, task.status)
    rejected: str | None = None
    if target is not None and target != task.status:
        rejected = await _gate(session, task, target)
        if rejected is None:
            changes["status"] = target
    if changes:
        await tasks.update_task(session, task, changes, ("user", conn.createdByUuid))
        await _activity(
            session, conn,
            task, "status_changed" if "status" in changes else "integration_updated",
            {"status": changes["status"], "via": conn.provider}
            if "status" in changes
            else {"fields": sorted(changes), "via": conn.provider},
        )  # fmt: skip
        await session.refresh(task)
        ext.lastPushedHash = (await build_snapshot(session, settings, task)).digest()
    if rejected is not None:
        await _activity(
            session, conn, task, "integration_status_rejected",
            {"via": conn.provider, "attempted": target, "current": task.status, "reason": rejected},
        )  # fmt: skip
        ext.lastPushedHash = None  # force the authoritative Foundry state back to the vendor
        await enqueue(session, task.companyUuid, conn.uuid, task.uuid, "update")
    await session.commit()
    if rejected is not None:
        return "rejected"
    return "applied" if changes else "noop"


async def _import(
    session: AsyncSession, settings: Settings, conn: IntegrationConnection, link: IntegrationProjectLink,
    issue: ExternalIssue, ts: datetime | None,
) -> str:  # fmt: skip
    created = await tasks.create_task(
        session,
        company_uuid=conn.companyUuid, project_uuid=link.projectUuid,
        title=((issue.title or "").strip() or "Untitled")[:MAX_TITLE],
        description=(issue.description or "").strip()[:20000] or None,
        priority="medium", story_points=None, idea_uuid=None, created_by_uuid=conn.createdByUuid,
    )  # fmt: skip
    task = (await session.execute(select(Task).where(Task.uuid == created["uuid"]))).scalar_one()
    ext = ExternalLink(
        companyUuid=conn.companyUuid, connectionUuid=conn.uuid, entityType="task", entityUuid=task.uuid,
        externalId=issue.id, externalKey=issue.key, externalUrl=issue.url, lastExternalUpdatedAt=ts,
        lastPushedHash=(await build_snapshot(session, settings, task)).digest(),  # imported as-is: never pushed back
    )  # fmt: skip
    session.add(ext)
    try:
        await session.commit()
    except IntegrityError:  # webhook and poll raced on the same issue: keep the first task, drop ours
        await session.rollback()
        await tasks.delete_task(session, task)
        return "stale"
    await _activity(session, conn, task, "integration_imported", {"via": conn.provider, "externalKey": issue.key})
    return "imported"


# ---- webhooks -----------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class WebhookResult:
    status: int
    body: dict[str, Any]
    headers: dict[str, str]


REJECTED = WebhookResult(401, {"success": False, "error": {"code": "UNAUTHORIZED", "message": "Invalid signature"}}, {})


async def handle_webhook(
    session: AsyncSession, settings: Settings, connection_uuid: str, headers: Mapping[str, str], body: bytes
) -> WebhookResult:
    """Unauthenticated entry: signature verification is the only gate. Unknown connection == bad signature."""
    crypto = Crypto.from_settings(settings)
    conn = (
        await session.execute(select(IntegrationConnection).where(IntegrationConnection.uuid == connection_uuid))
    ).scalar_one_or_none()
    provider = registry.get(conn.provider) if conn else None
    if crypto is None or conn is None or provider is None:
        await _decoy_verify(body)
        return REJECTED

    hs = provider.handshake(headers, body)
    if hs is not None:
        cfg = dict(conn.config) if isinstance(conn.config, dict) else {}
        if hs.new_secret is not None:
            if not cfg.get("handshakePending"):
                return REJECTED  # a vendor-chosen secret is only ever accepted during our own registration call
            known = svc.webhook_secrets(crypto, conn)
            if hs.new_secret not in known:
                svc._store_webhook_secrets(crypto, conn, [*known, hs.new_secret][-20:])
                await session.commit()
        return WebhookResult(hs.status_code, {"success": True, "data": hs.body}, dict(hs.headers))

    ok = False
    for secret in svc.webhook_secrets(crypto, conn) or [""]:
        ok = provider.verify_webhook(headers, body, secret) or ok  # evaluate all: no early exit on a match
    if not ok:
        return REJECTED

    try:
        events = provider.parse_webhook(headers, body)
    except Exception:
        return WebhookResult(
            400, {"success": False, "error": {"code": "BAD_REQUEST", "message": "Malformed payload"}}, {}
        )
    delivery = next((e.delivery_id for e in events if e.delivery_id), None) or hashlib.sha256(body).hexdigest()
    fresh = await session.execute(
        pg_insert(IntegrationInbound)
        .values(companyUuid=conn.companyUuid, connectionUuid=conn.uuid, deliveryId=delivery)
        .on_conflict_do_nothing()
        .returning(IntegrationInbound.id)
    )
    inbound_id = fresh.scalar_one_or_none()
    await session.commit()
    if inbound_id is None:
        return WebhookResult(200, {"success": True, "data": {"duplicate": True}}, {})
    if conn.status != "active":
        return WebhookResult(200, {"success": True, "data": {"ignored": True}}, {})
    try:
        outcomes = [await process_event(session, settings, crypto, conn, provider, ev) for ev in events]
    except Exception:
        await session.rollback()
        await session.execute(IntegrationInbound.__table__.delete().where(IntegrationInbound.id == inbound_id))  # type: ignore[attr-defined]
        await session.commit()  # let the vendor's retry through
        log.error(
            "Webhook processing failed", extra={"connection": conn.uuid, "provider": conn.provider}, exc_info=False
        )
        return WebhookResult(
            500, {"success": False, "error": {"code": "INTERNAL_ERROR", "message": "Processing failed"}}, {}
        )
    conn.lastSyncAt = utcnow_ms()
    await session.commit()
    return WebhookResult(200, {"success": True, "data": {"processed": len(outcomes)}}, {})


async def _decoy_verify(body: bytes) -> None:
    """Same CPU work for an unknown connection as for a bad signature (no timing oracle on connection ids)."""
    import hmac

    hmac.compare_digest(hashlib.sha256(body).hexdigest(), hashlib.sha256(b"decoy").hexdigest())


async def process_event(
    session: AsyncSession, settings: Settings, crypto: Crypto, conn: IntegrationConnection, provider: Any, ev: Any
) -> str:
    if ev.kind not in ("issue_created", "issue_updated"):
        return "ignored"  # deletions and comments are not synced inbound
    link = await _link_for_event(session, conn, ev.external_id, ev.container_id)
    if link is None:
        return "ignored"
    issue = ev.issue
    if issue is None or issue.updated_at is None:  # partial payload: ask the vendor for the real state
        creds = await svc.fresh_credentials(session, settings, crypto, conn)
        issue = await provider.get_issue(creds, ev.external_id)
    return await apply_external_issue(session, settings, conn, link, issue)


async def _link_for_event(
    session: AsyncSession, conn: IntegrationConnection, external_id: str, container_id: str | None
) -> IntegrationProjectLink | None:
    project = (
        await session.execute(
            select(Task.projectUuid)
            .join(ExternalLink, ExternalLink.entityUuid == Task.uuid)
            .where(ExternalLink.connectionUuid == conn.uuid, ExternalLink.externalId == external_id)
        )
    ).scalar_one_or_none()
    stmt = select(IntegrationProjectLink).where(
        IntegrationProjectLink.connectionUuid == conn.uuid, IntegrationProjectLink.enabled.is_(True),
        IntegrationProjectLink.pullEnabled.is_(True),
    )  # fmt: skip
    if project is not None:
        stmt = stmt.where(IntegrationProjectLink.projectUuid == project)
    elif container_id is not None:
        stmt = stmt.where(IntegrationProjectLink.externalContainerId == container_id)
    else:
        return None
    return (await session.execute(stmt.limit(1))).scalar_one_or_none()


# ---- polling + manual resync --------------------------------------------------------------------------------
async def poll_link(
    session: AsyncSession, settings: Settings, crypto: Crypto, conn: IntegrationConnection, link: IntegrationProjectLink
) -> int:
    provider = registry.get(conn.provider)
    if provider is None:
        raise ProviderError("config", "Provider adapter is not available")
    creds = await svc.fresh_credentials(session, settings, crypto, conn)
    first = link.cursor is None  # first pass only records a baseline: importNew never drags in the whole backlog
    issues, cursor = await provider.list_changed(creds, link.externalContainerId, link.cursor)
    applied = 0
    for issue in issues[:MAX_POLL_ISSUES]:
        outcome = await apply_external_issue(session, settings, conn, link, issue, allow_import=not first)
        applied += outcome in ("applied", "imported", "rejected")
    link.cursor = cursor
    link.lastPolledAt = utcnow_ms()
    conn.lastSyncAt = utcnow_ms()
    conn.lastError = None
    await session.commit()
    return applied


async def claim_due_links(
    session: AsyncSession, interval_seconds: int, limit: int = 20
) -> list[IntegrationProjectLink]:
    """Atomically stamp lastPolledAt so that only one replica polls a link per interval."""
    now = utcnow_ms()
    due = (
        select(IntegrationProjectLink.id)
        .join(IntegrationConnection, IntegrationConnection.uuid == IntegrationProjectLink.connectionUuid)
        .where(
            IntegrationProjectLink.enabled.is_(True), IntegrationProjectLink.pullEnabled.is_(True),
            IntegrationConnection.status == "active",
            (IntegrationProjectLink.lastPolledAt.is_(None))
            | (IntegrationProjectLink.lastPolledAt <= now - timedelta(seconds=interval_seconds)),
        )
        .order_by(IntegrationProjectLink.lastPolledAt.asc().nulls_first())
        .limit(limit)
        .with_for_update(skip_locked=True, of=IntegrationProjectLink)
    )  # fmt: skip
    ids = list((await session.execute(due)).scalars())
    if not ids:
        await session.commit()
        return []
    await session.execute(
        update(IntegrationProjectLink).where(IntegrationProjectLink.id.in_(ids)).values(lastPolledAt=now)
    )
    rows = list(
        (await session.execute(select(IntegrationProjectLink).where(IntegrationProjectLink.id.in_(ids)))).scalars()
    )
    await session.commit()
    return rows


async def manual_sync(session: AsyncSession, settings: Settings, link: IntegrationProjectLink) -> dict[str, int]:
    """Enqueue every task of the project and make the next worker pass poll this link."""
    rows = (
        await session.execute(
            select(Task.uuid).where(Task.companyUuid == link.companyUuid, Task.projectUuid == link.projectUuid)
            .order_by(Task.id).limit(MAX_RESYNC_TASKS)
        )
    ).scalars().all()  # fmt: skip
    queued = 0
    if link.pushEnabled and link.enabled:
        for task_uuid in rows:
            ext = await _ext(session, link.connectionUuid, task_uuid)
            if ext is not None:
                ext.lastPushedHash = None  # a resync is an explicit request to re-send
            queued += await enqueue(
                session, link.companyUuid, link.connectionUuid, task_uuid, "update" if ext else "create"
            )
    link.lastPolledAt = None
    await session.commit()
    return {"queued": queued, "tasks": len(rows)}


async def external_links_for_task(session: AsyncSession, company_uuid: str, task_uuid: str) -> list[dict[str, Any]]:
    rows = (
        await session.execute(
            select(ExternalLink, IntegrationConnection.provider, IntegrationConnection.displayName)
            .join(IntegrationConnection, IntegrationConnection.uuid == ExternalLink.connectionUuid)
            .where(ExternalLink.companyUuid == company_uuid, ExternalLink.entityUuid == task_uuid)
            .order_by(ExternalLink.id)
        )
    ).all()
    return [
        {"connectionUuid": e.connectionUuid, "provider": p, "connectionName": n, "externalId": e.externalId,
         "externalKey": e.externalKey, "externalUrl": e.externalUrl}
        for e, p, n in rows
    ]  # fmt: skip


async def count_pending(session: AsyncSession, connection_uuid: str) -> int:
    return int(
        (
            await session.execute(
                select(func.count())
                .select_from(IntegrationOutbox)
                .where(IntegrationOutbox.connectionUuid == connection_uuid, IntegrationOutbox.status == "pending")
            )
        ).scalar_one()
    )
