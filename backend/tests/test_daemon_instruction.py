"""Instruction routes through the notification chokepoint. Modules under test: app/services/notification_create.py,
notification_turn.py, daemon_instruction.py, daemon_turn_create.py, app/api/daemon_sessions.py.
Data is synthetic (random UUIDs, example text)."""

import uuid
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import select

from app.auth.context import UserAuthContext
from app.core.event_bus import control_event_name, event_bus
from app.models.hooks import utcnow_ms
from app.models.schema import (
    Agent,
    AgentInstance,
    DaemonConnection,
    DaemonSession,
    DaemonSessionTurn,
    Notification,
    Project,
)
from app.services.project_access import ProjectAccessDeniedError
from tests.test_daemon_turns import World, _row, _seed
from tests.test_notifications import _client
from tests.test_project_groups import SF


async def _owner_client(sf: SF, world: World) -> tuple[Any, dict[str, Any]]:
    return await _client(sf, UserAuthContext(company_uuid=world.company, actor_uuid=world.owner))


async def _second_connection(sf: SF, world: World, **kw: Any) -> str:
    now = utcnow_ms()
    conn = DaemonConnection(
        uuid=str(uuid.uuid4()),
        companyUuid=world.company,
        agentUuid=world.agent,
        clientType="claude",
        host="h2",
        cwd="/w2",
        connectedAt=now,
        lastSeenAt=kw.pop("last_seen", now),
        **kw,
    )
    async with sf() as s, s.begin():
        s.add(conn)
    return conn.uuid


async def test_ad_hoc_instruction_lifecycle(session_factory: SF) -> None:
    sf = session_factory
    world, _ds = await _seed(sf)
    c, who = await _owner_client(sf, world)
    pings: list[dict[str, Any]] = []
    off = event_bus.on(control_event_name(world.conn), pings.append)
    try:
        async with c:
            url = "/api/daemon-sessions/ad-hoc"
            bad = await c.post(url, json={"agentUuid": "", "instructionText": 3})
            assert bad.status_code == 422
            assert set(bad.json()["error"]["details"]["fieldErrors"]) == {
                "agentUuid",
                "connectionUuid",
                "instructionText",
            }
            body = {"agentUuid": world.agent, "connectionUuid": world.conn}
            empty = await c.post(url, json={**body, "instructionText": "   "})
            assert empty.status_code == 400 and "must not be empty" in empty.text
            long = await c.post(url, json={**body, "instructionText": "x" * 4001})
            assert long.status_code == 400 and "4000" in long.text
            other = await c.post(url, json={**body, "connectionUuid": str(uuid.uuid4()), "instructionText": "hi"})
            assert other.status_code == 404

            res = await c.post(url, json={**body, "instructionText": "  run the tests  "})
            assert res.status_code == 200, res.text
            data = res.json()["data"]
            assert data["turn"]["trigger"] == "human_instruction" and data["turn"]["promptText"] == "run the tests"
            assert data["turn"]["status"] == "pending" and data["turn"]["seq"] == 1
            assert data["session"]["originConnectionUuid"] == world.conn and data["session"]["directIdeaUuid"] is None
            assert [p["command"] for p in pings] == ["deliver_turn"] and pings[0]["turnUuid"] == data["turn"]["uuid"]
            async with sf() as s:
                notes = (
                    await s.execute(select(Notification).where(Notification.recipientUuid == world.agent))
                ).scalars()
                (note,) = list(notes)
            assert (note.action, note.entityType, note.projectUuid, note.instructionText) == (
                "human_instruction",
                "daemon_session",
                "",
                "run the tests",
            )
            turn_row = await _row(sf, DaemonSessionTurn, data["turn"]["uuid"])
            assert turn_row.wakeNotificationUuid == note.uuid and turn_row.wakeContext["version"] == 1

            # a follow-up instruction on the same conversation
            follow = await c.post(
                f"/api/daemon-sessions/{data['session']['uuid']}/instruction", json={"instructionText": "and lint"}
            )
            assert follow.status_code == 200 and follow.json()["data"]["queued"] is False
            assert follow.json()["data"]["turn"]["seq"] == 2
            assert (
                await c.post(f"/api/daemon-sessions/{data['session']['uuid']}/instruction", json={})
            ).status_code == 400
            ghost = await c.post(f"/api/daemon-sessions/{uuid.uuid4()}/instruction", json={"instructionText": "x"})
            assert ghost.status_code == 404

            # an agent that is not the owner cannot target this agent's connection
            who["auth"] = UserAuthContext(company_uuid=world.company, actor_uuid=str(uuid.uuid4()))
            assert (await c.post(url, json={**body, "instructionText": "hi"})).status_code == 404
    finally:
        off()


async def test_instruction_to_offline_or_unbound_session(session_factory: SF) -> None:
    sf = session_factory
    world, ds = await _seed(sf, last_seen_age=timedelta(minutes=10))
    c, _ = await _owner_client(sf, world)
    async with c:
        body = {"agentUuid": world.agent, "connectionUuid": world.conn, "instructionText": "hi"}
        assert (await c.post("/api/daemon-sessions/ad-hoc", json=body)).status_code == 409  # origin offline
        read_only = await c.post(f"/api/daemon-sessions/{ds.uuid}/instruction", json={"instructionText": "hi"})
        assert read_only.status_code == 409 and "read-only" in read_only.text
        async with sf() as s, s.begin():
            row = (await s.execute(select(DaemonSession).where(DaemonSession.uuid == ds.uuid))).scalar_one()
            row.continuable = False
        locked = await c.post(f"/api/daemon-sessions/{ds.uuid}/instruction", json={"instructionText": "hi"})
        assert locked.status_code == 409 and locked.json()["error"]["details"] == {"reason": "session_not_continuable"}


async def test_repoint_rescues_read_only_conversation(session_factory: SF) -> None:
    sf = session_factory
    world, ds = await _seed(sf, last_seen_age=timedelta(minutes=10))
    live = await _second_connection(sf, world)
    c, _ = await _owner_client(sf, world)
    pings: list[dict[str, Any]] = []
    off = event_bus.on(control_event_name(live), pings.append)
    try:
        async with c:
            url = f"/api/daemon-sessions/{ds.uuid}/repoint"
            assert (await c.post(url, json={"connectionUuid": "", "instructionText": "x"})).status_code == 422
            gone = await c.post(url, json={"connectionUuid": str(uuid.uuid4()), "instructionText": "x"})
            assert gone.status_code == 404
            res = await c.post(url, json={"connectionUuid": live, "instructionText": "carry on"})
            assert res.status_code == 200, res.text
            data = res.json()["data"]
            assert data["session"]["originConnectionUuid"] == live
            assert data["turn"]["promptText"] == "carry on"
            assert [p["command"] for p in pings] == ["deliver_turn"]
            # the origin is live now, so a second re-point is refused
            again = await c.post(url, json={"connectionUuid": world.conn, "instructionText": "x"})
            assert again.status_code == 409 and "still online" in again.text
    finally:
        off()
    assert (await _row(sf, DaemonSession, ds.uuid)).originConnectionUuid == live


async def test_notification_chokepoint_wakes_agent_once(session_factory: SF) -> None:
    from app.services.notification_create import NotificationParams, create_returning_turn

    sf = session_factory
    world, _ds = await _seed(sf)
    params = NotificationParams(
        companyUuid=world.company,
        projectUuid="",
        recipientType="agent",
        recipientUuid=world.agent,
        entityType="daemon_session",
        entityUuid=str(uuid.uuid4()),
        entityTitle="",
        projectName="",
        action="human_instruction",
        message="Human instruction",
        actorType="user",
        actorUuid=world.owner,
        actorName="",
        instructionText="same text",
    )
    events: list[dict[str, Any]] = []
    off = event_bus.on(f"notification:agent:{world.agent}", events.append)
    try:
        async with sf() as s:
            first = await create_returning_turn(s, params)
            second = await create_returning_turn(s, params)  # same entity + text: the pending turn is reused
    finally:
        off()
    assert first["turn"] is not None and second["turn"]["uuid"] == first["turn"]["uuid"]
    assert [e["type"] for e in events] == ["new_notification", "new_notification"]
    assert events[0]["turnUuid"] == first["turn"]["uuid"] and events[0]["unreadCount"] == 1
    # a user recipient gets a notification but never a turn
    user = NotificationParams(**{**params.__dict__, "recipientType": "user", "recipientUuid": world.owner})
    async with sf() as s:
        assert (await create_returning_turn(s, user))["turn"] is None
    # an agent without any online connection is notify-only
    loner = str(uuid.uuid4())
    async with sf() as s, s.begin():
        s.add(
            Agent(uuid=loner, companyUuid=world.company, name="Loner", ownerUuid=world.owner, roles=[], permissions=[])
        )
    lonely = NotificationParams(**{**params.__dict__, "recipientUuid": loner})
    async with sf() as s:
        assert (await create_returning_turn(s, lonely))["turn"] is None
        ghost = NotificationParams(**{**params.__dict__, "recipientUuid": str(uuid.uuid4())})
        with pytest.raises(ProjectAccessDeniedError):  # legacy rejects a recipient that does not exist
            await create_returning_turn(s, ghost)


async def test_conversational_idea_creation_and_wake_preview(session_factory: SF) -> None:
    sf = session_factory
    world, _ = await _seed(sf)
    instance, project = str(uuid.uuid4()), str(uuid.uuid4())
    async with sf() as s, s.begin():
        s.add(Project(uuid=project, companyUuid=world.company, name="Proj"))
        s.add(AgentInstance(uuid=instance, companyUuid=world.company, agentUuid=world.agent, host="h", cwd="/w"))
        conn = (await s.execute(select(DaemonConnection).where(DaemonConnection.uuid == world.conn))).scalar_one()
        conn.agentInstanceUuid = instance
    c, _who = await _owner_client(sf, world)
    body = {"projectUuid": project, "agentUuid": world.agent, "connectionUuid": world.conn}
    bad = await c.post("/api/ideas/conversational", json=body | {"descriptionText": "   "})
    assert bad.status_code == 400
    done = await c.post(
        "/api/ideas/conversational", json=body | {"descriptionText": "Build a thing\nmore", "decompose": True}
    )
    data = done.json()["data"]
    assert (
        done.status_code == 200 and data["idea"]["title"] == "Build a thing" and data["idea"]["status"] == "elaborating"
    )
    turn = data["turn"]
    assert turn["trigger"] == "idea_creation_requested" and turn["status"] == "pending" and turn["seq"] == 1
    assert "container-decompose entry" in turn["promptText"] and data["idea"]["uuid"] in turn["promptText"]
    assert data["session"]["directIdeaUuid"] == data["idea"]["uuid"]
    prev = (await c.get(f"/api/ideas/{data['idea']['uuid']}/wake-preview")).json()["data"]
    assert prev["outcome"] == "direct" and prev["assigneeAgentUuid"] == world.agent  # pinned to an instance
    assert [i["connectionUuid"] for i in prev["onlineInstances"]] == [world.conn]
