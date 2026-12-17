"""GET /api/events/notifications: the per-user notification SSE stream (daemon wake channel). Port of
src/app/api/events/notifications/route.ts.

Callers: the web UI (cookie) and daemons (`Authorization: Bearer fnd_...`, their primary wake channel). The first data
frame tells a daemon how its registration resolved (`connection_registered` or `connection_conflict`; none for
browsers). Events for `notification:{type}:{uuid}` are forwarded; project-scoped ones only while the actor can still
view the project (checked at delivery, since creation-time filtering misses delayed or Redis-relayed events). With
`wakeRecoveryProtocol=1` a daemon gets freshly resolved wake deliveries and `control` `deliver_turn` pings are
re-validated per turn.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import Response, StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.events import HEARTBEAT_S, Auth, disconnected, fire, frame, same_identity
from app.auth.context import AgentAuthContext, UserAuthContext
from app.auth.dependencies import resolve_auth
from app.core.event_bus import control_event_name, event_bus
from app.core.response import to_iso
from app.core.sse import SseGate
from app.services import daemon_connection
from app.services.daemon_pending import can_agent_receive_turn, get_wake_recovery_delivery
from app.services.project_access import can_actor_access_project, membership_principal

log = logging.getLogger("foundry.sse-notifications")
router = APIRouter()


class NotificationStream:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        auth: Auth,
        conn: daemon_connection.ConnectionHandle | None,
        recovery: bool,
        ack_aware: bool,
    ) -> None:
        self.sessions, self.auth, self.conn = sessions, auth, conn
        self.company, self.recovery, self.ack_aware = auth.company_uuid, recovery, ack_aware
        self.revision = 0
        self.offs: list[Callable[[], None]] = []
        self.heartbeat: asyncio.Task[None] | None = None
        self.gate: SseGate

    def _unchanged(self, revision: int) -> Callable[[], bool]:
        return lambda: revision == self.revision

    def guarded(self, event: dict[str, Any], allowed: Callable[[], Awaitable[bool]]) -> None:
        """Deliver `event` (serialised after `allowed` runs, which may enrich it) unless access changed meanwhile."""

        async def step() -> None:
            for _ in range(3):
                if self.gate.closed:
                    return
                revision = self.revision
                can = await allowed()
                if revision != self.revision:
                    continue
                if can:
                    await self.gate.deliver(frame(event), allowed=self._unchanged(revision))
                return

        self.gate.enqueue(step)

    async def _viewer(self, project_uuid: str) -> bool:
        async with self.sessions() as s:
            return await can_actor_access_project(
                s, self.company, self.auth.type, self.auth.actor_uuid, project_uuid, "viewer"
            )

    def _recover(
        self, event: dict[str, Any], delivery: dict[str, Any], *, notification: bool
    ) -> Callable[[], Awaitable[bool]]:
        async def allowed() -> bool:
            assert self.conn is not None
            async with self.sessions() as s:
                recovered = await get_wake_recovery_delivery(
                    s, self.company, self.auth.actor_uuid, self.conn.uuid, event["turnUuid"]
                )
            if not recovered:
                return False
            delivery.update(recovered)
            if notification:
                delivery["suppressWake"] = event.get("suppressWake") is True or not recovered.get("wakeContext")
            return True

        return allowed

    def on_access_changed(self, event: dict[str, Any]) -> None:
        principal = membership_principal(self.auth)
        users = event.get("userUuids")
        if event.get("companyUuid") == self.company and (not users or (principal is not None and principal in users)):
            self.revision += 1

    def on_notification(self, event: dict[str, Any]) -> None:
        legacy = {k: v for k, v in event.items() if k not in ("wakeContext", "turnUuid", "wakeRecoveryOnly")}
        if event.get("wakeRecoveryOnly") and (self.conn is None or not self.recovery):
            return
        project = event.get("projectUuid")
        if self.conn is not None and self.recovery and event.get("type") == "new_notification":
            delivery = {**event, "wakeRecoveryProtocol": 1, "wakeContext": None, "suppressWake": True}
            if isinstance(event.get("turnUuid"), str):
                self.guarded(delivery, self._recover(event, delivery, notification=True))
            elif isinstance(project, str) and project:
                self.guarded(delivery, lambda: self._viewer(project))
            else:
                self.gate.send(frame(delivery))
            return
        if isinstance(project, str) and project:
            self.guarded(legacy, lambda: self._viewer(project))
        else:
            self.gate.send(frame(legacy))

    def on_control(self, event: dict[str, Any]) -> None:
        conn = self.conn
        assert conn is not None
        if event.get("command") != "deliver_turn":
            self.gate.send(frame(event))
            return
        turn = event.get("turnUuid")
        if not isinstance(turn, str):
            return
        if self.recovery:
            delivery = {**event, "wakeRecoveryProtocol": 1}
            self.guarded(delivery, self._recover(event, delivery, notification=False))
            return

        async def allowed() -> bool:
            async with self.sessions() as s:
                return await can_agent_receive_turn(s, self.company, self.auth.actor_uuid, turn, conn.uuid)

        self.guarded(event, allowed)

    async def _heartbeat_loop(self) -> None:
        while not self.gate.closed:
            await asyncio.sleep(HEARTBEAT_S)
            self.gate.send(": heartbeat\n\n", after=self._touch)

    def _touch(self) -> None:
        if self.conn is not None and not self.ack_aware:  # never maintain daemon liveness with revoked credentials
            fire(self._touch_now(self.conn))

    async def _touch_now(self, conn: daemon_connection.ConnectionHandle) -> None:
        async with self.sessions() as s:
            await daemon_connection.touch_connection(s, self.company, conn)

    def cleanup(self) -> None:
        for off in self.offs:
            off()
        self.offs.clear()
        if self.heartbeat is not None:
            self.heartbeat.cancel()
        if self.conn is not None:
            fire(disconnected(self.sessions, self.company, self.conn))

    def open(
        self, validate: Callable[[], Awaitable[bool]], conflict: daemon_connection.ConnectionConflict | None
    ) -> None:
        self.gate = SseGate(
            validate, self.cleanup, company_uuid=self.company, actor_uuid=self.auth.actor_uuid,
            owner_uuid=getattr(self.auth, "owner_uuid", None), is_agent=self.auth.type == "agent",
        )  # fmt: skip
        send = self.gate.send
        send(": connected\n\n")
        if conflict is not None:
            send(frame({"type": "connection_conflict", "host": conflict.host, "cwd": conflict.cwd}))
        elif self.conn is not None:
            registered: dict[str, Any] = {"type": "connection_registered", "connectionUuid": self.conn.uuid}
            if self.recovery:
                registered["wakeRecoveryProtocol"] = 1
            if self.ack_aware:
                registered["connectedAt"] = to_iso(self.conn.connected_at)
            send(frame(registered))
        self.offs.append(event_bus.on("project_access_changed", self.on_access_changed))
        self.offs.append(event_bus.on(f"notification:{self.auth.type}:{self.auth.actor_uuid}", self.on_notification))
        if self.conn is not None:
            self.offs.append(event_bus.on(control_event_name(self.conn.uuid), self.on_control))
        self.heartbeat = asyncio.get_running_loop().create_task(self._heartbeat_loop())


@router.get("/events/notifications")
async def notification_events(request: Request) -> Response:
    sessions: async_sessionmaker[AsyncSession] = request.app.state.db.sessions
    async with sessions() as s:
        auth = await resolve_auth(request, s)
    if not isinstance(auth, UserAuthContext | AgentAuthContext):
        return Response("Unauthorized", status_code=401)
    protocol = request.query_params.get("wakeRecoveryProtocol")
    if protocol is not None and protocol != "1":
        return Response("Unsupported wake recovery protocol", status_code=400)
    report = daemon_connection.parse_self_report(request.query_params)
    async with sessions() as s:
        registration = await daemon_connection.register_connection(s, auth.company_uuid, auth.actor_uuid, report)
    conflict = registration if isinstance(registration, daemon_connection.ConnectionConflict) else None
    conn = registration if isinstance(registration, daemon_connection.ConnectionHandle) else None
    stream = NotificationStream(sessions, auth, conn, protocol == "1", report.liveness_ack == "v1")

    async def validate() -> bool:
        async with sessions() as s:
            current = await resolve_auth(request, s, track_usage=False)
        return same_identity(auth, current)

    stream.open(validate, conflict)

    async def body() -> Any:
        try:
            while True:
                item = await stream.gate.out.get()
                if item is None:
                    return
                yield item
        finally:
            stream.gate.close()

    headers = {"Cache-Control": "no-cache", "Connection": "keep-alive"}
    return StreamingResponse(body(), media_type="text/event-stream", headers=headers)
