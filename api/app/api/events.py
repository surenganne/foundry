"""GET /api/events: the browser/daemon SSE stream.

Callers: the web UI (EventSource, cookie auth) and daemons (API key). Frames: `: connected`, `: heartbeat` (every 30 s),
`data: {json}` for change / presence / execution / transcript / session-activity events. Private-project isolation:
project-scoped events are delivered only while the project is in this subscriber's accessible set, which is revoked
synchronously on `project_access_changed` and recomputed behind it. Auth is re-validated through `SseGate`.
Daemon self-report query params register a DaemonConnection; its lifecycle (touch / offline / orphan-turn reconcile)
follows the stream.
"""

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import Response, StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.auth.context import AgentAuthContext, UserAuthContext
from app.auth.dependencies import resolve_auth
from app.core.event_bus import event_bus
from app.core.sse import SseGate
from app.services import daemon_connection, daemon_executions, daemon_sessions, daemon_turns
from app.services.project_access import (
    AccessScope,
    accessible_group_uuids,
    accessible_project_uuids,
    first_company_user,
    get_group_access,
    membership_principal,
    resolve_entity_project_uuid,
)
from app.services.project_group_mutation import group_auth

log = logging.getLogger("foundry.sse-events")
router = APIRouter()
Auth = UserAuthContext | AgentAuthContext
HEARTBEAT_S = 30.0
_background: set[asyncio.Task[Any]] = set()


def frame(payload: Any) -> str:
    return f"data: {json.dumps(payload, separators=(',', ':'), ensure_ascii=False)}\n\n"


def fire(coro: Awaitable[Any]) -> None:
    """Fire-and-forget that outlives the stream (disconnect bookkeeping); failures are logged, never raised."""
    task = asyncio.ensure_future(coro)
    _background.add(task)
    task.add_done_callback(_background.discard)


async def disconnected(
    sessions: async_sessionmaker[AsyncSession], company: str, conn: daemon_connection.ConnectionHandle
) -> None:
    """Primary offline signal: mark the row offline, end its executions, push the now-empty set to viewers; then
    (after the staleness window) settle its still-running turns unless the daemon came back."""
    try:
        async with sessions() as s:
            await daemon_connection.mark_disconnected(s, company, conn)
        async with sessions() as s:
            await daemon_executions.reconcile_offline(s, company, conn.uuid)
        async with sessions() as s:
            await daemon_executions.publish_execution_change(s, company, conn.uuid)
        await asyncio.sleep(daemon_connection.STALE_THRESHOLD_MS / 1000)
        async with sessions() as s:
            await daemon_turns.reconcile_orphan_turns(s, company, conn.uuid)
    except Exception:
        log.exception("Daemon disconnect reconcile failed")


class EventsStream:
    def __init__(
        self,
        request: Request,
        sessions: async_sessionmaker[AsyncSession],
        auth: Auth,
        project_uuid: str | None,
        conn: daemon_connection.ConnectionHandle | None,
        conflict: daemon_connection.ConnectionConflict | None,
        visible_connections: list[str],
        transcript_channel: str | None,
    ) -> None:
        self.request, self.sessions, self.auth = request, sessions, auth
        self.project_uuid, self.conn, self.conflict = project_uuid, conn, conflict
        self.company = auth.company_uuid
        self.principal = membership_principal(auth)
        self.notification_channel = None if conn or conflict else f"notification:{auth.type}:{auth.actor_uuid}"
        self.execution_channels = [daemon_executions.execution_event_name(u) for u in visible_connections]
        self.transcript_channel = transcript_channel
        self.accessible: set[str] = set()
        self.known_groups: set[str] = set()
        self.first_user: str | None = None
        self.first_user_failed = False
        self.access_closed = False
        self.access_revision = 0
        self.group_revision = 0
        self.refresh_scheduled = False
        self.refresh_projects: set[str] = set()
        self.bootstrapping = True
        self.buffered_activity: list[dict[str, Any]] = []
        self.missed_access: set[str] = set()
        self.missed_groups: list[dict[str, Any]] = []
        self.offs: list[Callable[[], None]] = []
        self.heartbeat: asyncio.Task[None] | None = None
        self.gate: SseGate  # set by `open`

    # ----- access state -----
    def affects_me(self, event: dict[str, Any]) -> bool:
        if event.get("companyUuid") != self.company:
            return False
        users = event.get("userUuids")
        users = users if isinstance(users, list) else []
        return not users or (self.principal is not None and self.principal in users)

    async def _compute(self) -> tuple[set[str], set[str], str | None]:
        async with self.sessions() as s:
            scope = AccessScope(s, group_auth(self.company, self.auth))
            return (
                set(await accessible_project_uuids(scope)),
                set(await accessible_group_uuids(scope)),
                await first_company_user(s, self.company),
            )

    def _unchanged(self, revision: int) -> Callable[[], bool]:
        return lambda: revision == self.access_revision

    def _group_unchanged(self, revision: tuple[int, int]) -> Callable[[], bool]:
        return lambda: revision == (self.access_revision, self.group_revision)

    def is_project_scoped(self, event: dict[str, Any]) -> bool:
        return bool(event.get("projectUuid")) and event.get("entityType") != "project_group"

    def close_project_access(self) -> None:
        self.first_user_failed = True
        self.access_closed = True
        self.access_revision += 1
        self.group_revision += 1
        self.accessible.clear()

    def recompute_access(self, trigger: str | None) -> None:
        self.access_revision += 1
        if trigger:
            self.accessible.discard(trigger)  # fail closed now, before the refresh runs
            self.refresh_projects.add(trigger)
        if self.refresh_scheduled:
            return
        self.refresh_scheduled = True
        self.gate.enqueue(lambda: self._refresh_access(trigger))

    async def _refresh_access(self, trigger: str | None) -> None:
        try:
            while not self.gate.closed:
                if self.access_closed:
                    return
                revision = self.access_revision
                async with self.sessions() as s:
                    refreshed = set(await accessible_project_uuids(AccessScope(s, group_auth(self.company, self.auth))))
                if self.access_closed or self.gate.closed:
                    return
                if revision != self.access_revision:
                    continue
                self.accessible = refreshed
                return
        except Exception:
            self.first_user_failed = True
            log.exception("SSE accessible-project recompute failed")
            if not trigger:
                self.close_project_access()
            for uuid in self.refresh_projects:
                self.accessible.discard(uuid)
        finally:
            self.refresh_projects.clear()
            self.refresh_scheduled = False

    def gate_deliver(self, event: dict[str, Any], deliver: Callable[[Callable[[], bool]], None]) -> None:
        """Decide delivery on the serial worker, against the current accessible set (or fresh group access)."""
        if event.get("entityType") == "project_group":
            self.gate.enqueue(lambda: self._decide_group(event, deliver))
            return
        project = event.get("projectUuid")

        async def decide() -> None:
            scoped = self.is_project_scoped(event)
            if scoped and (self.access_closed or project not in self.accessible):
                return
            deliver(lambda: not scoped or (not self.access_closed and project in self.accessible))

        self.gate.enqueue(decide)

    async def _decide_group(self, event: dict[str, Any], deliver: Callable[[Callable[[], bool]], None]) -> None:
        group = event.get("entityUuid")
        if not group or self.gate.closed:
            return
        for _ in range(3):
            revision = (self.access_revision, self.group_revision)
            async with self.sessions() as s:
                found = (await get_group_access(AccessScope(s, group_auth(self.company, self.auth)), group)).group
            if revision != (self.access_revision, self.group_revision):
                continue
            if self.gate.closed:
                return
            if found is not None:
                self.known_groups.add(group)
                deliver(self._group_unchanged(revision))
            elif group in self.known_groups:
                self.known_groups.discard(group)
                deliver(self._group_unchanged(revision))
            return

    async def can_see_idea(self, idea_uuid: str | None, memo: dict[str, str | None] | None = None) -> bool:
        if not idea_uuid:
            return True
        if self.access_closed:
            return False
        memo = memo if memo is not None else {}
        if idea_uuid not in memo:
            async with self.sessions() as s:
                memo[idea_uuid] = await resolve_entity_project_uuid(s, self.company, "idea", idea_uuid)
        project = memo[idea_uuid]
        return not self.access_closed and bool(project) and project in self.accessible

    # ----- event handlers (sync: called from the bus, they only enqueue) -----
    def on_change(self, event: dict[str, Any]) -> None:
        if event.get("companyUuid") != self.company:
            return
        if event.get("entityType") == "project_group":
            self.group_revision += 1
        if self.project_uuid and event.get("projectUuid") != self.project_uuid:
            return
        project = event.get("projectUuid")
        if (
            event.get("entityType") == "project"
            and event.get("action") == "created"
            and project
            and project not in self.accessible
        ):
            self.recompute_access(None)  # a project created after connect is not in the set yet
        payload = (
            {
                "companyUuid": self.company,
                "projectUuid": "",
                "entityType": "project_group",
                "entityUuid": event.get("entityUuid"),
                "action": event.get("action"),
            }
            if event.get("entityType") == "project_group"
            else event
        )
        self.gate_deliver(event, lambda allowed: self.gate.send(frame(payload), allowed=allowed))

    def on_presence(self, event: dict[str, Any]) -> None:
        if event.get("companyUuid") != self.company:
            return
        if self.project_uuid and event.get("projectUuid") != self.project_uuid:
            return
        self.gate_deliver(event, lambda allowed: self.gate.send(frame({"type": "presence", **event}), allowed=allowed))

    def on_access_changed(self, event: dict[str, Any]) -> None:
        if self.affects_me(event):
            self.recompute_access(event.get("projectUuid"))

    def on_notification(self, event: dict[str, Any]) -> None:
        project = event.get("projectUuid")
        scoped = {"projectUuid": project if isinstance(project, str) else None}
        self.gate_deliver(scoped, lambda allowed: self.gate.send(frame(event), allowed=allowed))

    def on_execution(self, event: dict[str, Any]) -> None:
        if event.get("companyUuid") != self.company:
            return
        self.gate.enqueue(lambda: self._send_execution(event))

    async def _send_execution(self, event: dict[str, Any]) -> None:
        for _ in range(3):
            revision = self.access_revision
            async with self.sessions() as s:
                executions = await daemon_executions.filter_execution_views_by_access(
                    s, self.auth, event.get("executions") or []
                )
            if revision != self.access_revision:
                continue
            if not self.gate.closed:
                await self.gate.deliver(
                    frame({"type": "execution", **event, "executions": executions}),
                    allowed=self._unchanged(revision),
                )
            return

    def project_activity(self, event: dict[str, Any]) -> dict[str, Any] | None:
        if event.get("companyUuid") != self.company:
            return None
        if self.auth.type == "agent" and event.get("agentUuid") != self.auth.actor_uuid:
            return None
        owner = event.get("agentOwnerUuid")
        activity = {k: v for k, v in event.items() if k != "agentOwnerUuid"}
        can_open = (
            event.get("agentUuid") == self.auth.actor_uuid
            if self.auth.type == "agent"
            else owner == self.auth.actor_uuid
        )
        return activity | {"canOpen": can_open}

    def on_session_activity(self, event: dict[str, Any]) -> None:
        projected = self.project_activity(event)
        if projected is None:
            return
        self.gate.enqueue(lambda: self._activity(projected))

    async def _activity(self, projected: dict[str, Any]) -> None:
        try:
            visible = await self.can_see_idea(projected.get("directIdeaUuid"))
        except Exception:
            visible = False
        if not visible:
            return
        if self.bootstrapping:
            self.buffered_activity.append(projected)
            return
        revision = self.access_revision
        await self.gate.deliver(frame(projected), allowed=self._unchanged(revision))

    def on_transcript(self, event: dict[str, Any]) -> None:
        if event.get("companyUuid") == self.company:
            self.gate.send(frame({"type": "transcript", **event}))

    # ----- liveness -----
    async def _heartbeat_loop(self) -> None:
        while not self.gate.closed:
            await asyncio.sleep(HEARTBEAT_S)
            self.gate.send(": heartbeat\n\n", after=self.refresh_liveness)

    def refresh_liveness(self) -> None:
        fire(self._liveness())

    async def _liveness(self) -> None:
        try:
            async with self.sessions() as s:
                current = await first_company_user(s, self.company)
            if self.gate.closed or (current == self.first_user and not self.first_user_failed):
                return
            self.first_user_failed = False
            self.access_closed = False
            self.first_user = current
            self.accessible.clear()
            self.group_revision += 1
            self.recompute_access(None)
            if not self.project_uuid:
                self.gate.enqueue(self._refresh_groups)
        except Exception:
            self.close_project_access()
            log.exception("SSE automatic Admin refresh failed")
        if self.conn is not None:
            async with self.sessions() as s:
                await daemon_connection.touch_connection(s, self.company, self.conn)

    async def _refresh_groups(self) -> None:
        try:
            while not self.gate.closed:
                revision = (self.access_revision, self.group_revision)
                async with self.sessions() as s:
                    refreshed = set(await accessible_group_uuids(AccessScope(s, group_auth(self.company, self.auth))))
                if revision != (self.access_revision, self.group_revision):
                    continue
                changed = self.known_groups | refreshed
                self.known_groups = refreshed
                for group in changed:
                    payload = {
                        "companyUuid": self.company, "projectUuid": "",
                        "entityType": "project_group", "entityUuid": group, "action": "updated",
                    }  # fmt: skip
                    await self.gate.deliver(frame(payload))
                return
        except Exception:
            self.close_project_access()
            log.exception("SSE automatic Admin group refresh failed")

    # ----- lifecycle -----
    def cleanup(self) -> None:
        self.close_project_access()
        self.buffered_activity.clear()
        for off in self.offs:
            off()
        self.offs.clear()
        if self.heartbeat is not None:
            self.heartbeat.cancel()
        if self.conn is not None:
            fire(disconnected(self.sessions, self.company, self.conn))

    async def open(self, validate: Callable[[], Awaitable[bool]]) -> None:
        """Called after the initial access sets are computed; attaches every listener, then replays running work."""
        self.gate = SseGate(
            validate, self.cleanup, company_uuid=self.company, actor_uuid=self.auth.actor_uuid,
            owner_uuid=getattr(self.auth, "owner_uuid", None), is_agent=self.auth.type == "agent",
        )  # fmt: skip
        gate = self.gate
        gate.send(": connected\n\n")
        if self.conflict is not None:
            conflict = {"type": "connection_conflict", "host": self.conflict.host, "cwd": self.conflict.cwd}
            gate.send(frame(conflict))
        offs = self.offs
        offs.append(event_bus.on("change", self.on_change))
        for group_event in self.missed_groups:
            self.on_change(group_event)
        offs.append(event_bus.on("presence", self.on_presence))
        offs.append(event_bus.on("project_access_changed", self.on_access_changed))
        for missed in self.missed_access:
            self.recompute_access(missed)
        if self.notification_channel:
            offs.append(event_bus.on(self.notification_channel, self.on_notification))
        for channel in self.execution_channels:
            offs.append(event_bus.on(channel, self.on_execution))
        offs.append(event_bus.on(daemon_turns.SESSION_ACTIVITY_EVENT_NAME, self.on_session_activity))
        if self.transcript_channel:
            offs.append(event_bus.on(self.transcript_channel, self.on_transcript))
        self.heartbeat = asyncio.get_running_loop().create_task(self._heartbeat_loop())
        gate.enqueue(self._replay)

    async def _replay(self) -> None:
        """Running-turn snapshot, judged on the gate after live events queued during the query (those were buffered)."""
        try:
            async with self.sessions() as s:
                running = await daemon_sessions.list_visible_running_session_activities(
                    s, self.auth.type, self.company, self.auth.actor_uuid
                )
        except Exception:
            self.gate.close()
            raise
        try:
            memo: dict[str, str | None] = {}
            for event in running:
                if await self._safe_can_see(event.get("directIdeaUuid"), memo):
                    revision = self.access_revision
                    await self.gate.deliver(frame(event), allowed=self._unchanged(revision))
        finally:
            self.bootstrapping = False  # live activity must never stay buffered
            flush_memo: dict[str, str | None] = {}
            for event in self.buffered_activity:
                if await self._safe_can_see(event.get("directIdeaUuid"), flush_memo):
                    revision = self.access_revision
                    await self.gate.deliver(frame(event), allowed=self._unchanged(revision))
            self.buffered_activity.clear()

    async def _safe_can_see(self, idea_uuid: str | None, memo: dict[str, str | None]) -> bool:
        try:
            return await self.can_see_idea(idea_uuid, memo)
        except Exception:
            return False  # a failed lookup hides the row (fail closed)


def same_identity(initial: Auth, current: Any) -> bool:
    if current is None or current.type != initial.type or current.company_uuid != initial.company_uuid:
        return False
    if current.actor_uuid != initial.actor_uuid:
        return False
    if isinstance(initial, AgentAuthContext):
        return (
            isinstance(current, AgentAuthContext)
            and current.owner_uuid == initial.owner_uuid
            and set(initial.permissions) <= set(current.permissions)
        )
    return True


@router.get("/events")
async def events(request: Request) -> Response:
    db = request.app.state.db
    sessions: async_sessionmaker[AsyncSession] = db.sessions
    async with sessions() as s:
        auth = await resolve_auth(request, s)
    if not isinstance(auth, UserAuthContext | AgentAuthContext):
        return Response("Unauthorized", status_code=401)
    params = request.query_params
    report = daemon_connection.parse_self_report(params)
    async with sessions() as s:
        registration = await daemon_connection.register_connection(s, auth.company_uuid, auth.actor_uuid, report)
    conflict = registration if isinstance(registration, daemon_connection.ConnectionConflict) else None
    conn = registration if isinstance(registration, daemon_connection.ConnectionHandle) else None
    async with sessions() as s:
        visible = await daemon_executions.list_visible_connection_uuids(s, auth)
        requested = params.get("sessionUuid")
        transcript = (
            daemon_turns.transcript_event_name(requested)
            if requested
            and await daemon_sessions.is_session_visible_to_caller(
                s, auth.type, auth.company_uuid, auth.actor_uuid, requested
            )
            else None
        )
    stream = EventsStream(request, sessions, auth, params.get("projectUuid"), conn, conflict, visible, transcript)

    # Changes landing while the initial sets are computed would be missed: record them, replay once attached.
    def missed_access(event: dict[str, Any]) -> None:
        if stream.affects_me(event):
            stream.missed_access.add(event["projectUuid"])

    def missed_group(event: dict[str, Any]) -> None:
        if event.get("companyUuid") == auth.company_uuid and event.get("entityType") == "project_group":
            stream.missed_groups.append(event)

    early = [event_bus.on("project_access_changed", missed_access), event_bus.on("change", missed_group)]
    try:
        stream.accessible, stream.known_groups, stream.first_user = await stream._compute()
    finally:
        for off in early:
            off()

    async def validate() -> bool:
        async with sessions() as s:
            current = await resolve_auth(request, s, track_usage=False)
        return same_identity(auth, current)

    await stream.open(validate)

    async def body() -> Any:
        try:
            while True:
                item = await stream.gate.out.get()
                if item is None:
                    return
                yield item
        finally:
            stream.gate.close()

    headers = {"Cache-Control": "no-cache, no-transform", "Connection": "keep-alive", "X-Accel-Buffering": "no"}
    return StreamingResponse(body(), media_type="text/event-stream", headers=headers)
