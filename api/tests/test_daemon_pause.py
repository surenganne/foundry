"""Daemon launchMode + pause/resume. Modules under test: app/services/daemon_connection.py (self-report, view),
app/services/daemon_turns.py (dispatch_control), app/api/daemon.py (heartbeat `paused`, /daemon/control pause|unpause).
DB-free unit tests first; the route tests need the Postgres-backed `session_factory`. Synthetic data only.
"""

import datetime
from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import pytest

from app.auth.context import AgentAuthContext, UserAuthContext
from app.core.event_bus import control_event_name, event_bus
from app.models.schema import DaemonConnection
from app.services import daemon_connection, daemon_turns
from tests.test_daemon_turns import _row, _seed, _uid
from tests.test_notifications import _client
from tests.test_project_groups import SF


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("foreground", "foreground"), ("background", "background"), ("service", "service"), ("bogus", None), ("", None)],
)
def test_parse_self_report_launch_mode(raw: str, expected: str | None) -> None:
    report = daemon_connection.parse_self_report({"clientType": "cursor", "launchMode": raw})
    assert report.launch_mode == expected
    assert daemon_connection.parse_self_report({"clientType": "cursor"}).launch_mode is None


def test_view_exposes_launch_mode_and_paused() -> None:
    now = datetime.datetime(2030, 1, 1)
    row = SimpleNamespace(
        uuid="c",
        agentUuid="a",
        clientType="cursor",
        clientVersion=None,
        host="h",
        cwd=None,
        startedAt=None,
        status="offline",
        connectedAt=now,
        lastSeenAt=now,
        disconnectedAt=None,
        agentInstanceUuid=None,
        launchMode="service",
        paused=True,
    )
    view = daemon_connection._view(row, "Bot", "owner")  # type: ignore[arg-type]
    assert (view["launchMode"], view["paused"]) == ("service", True)
    row.launchMode, row.paused = None, False
    view = daemon_connection._view(row, "Bot", "owner")  # type: ignore[arg-type]
    assert (view["launchMode"], view["paused"]) == (None, False)


@pytest.mark.parametrize("command", ["pause", "unpause"])
def test_dispatch_control_pause_event_shape(command: str) -> None:
    seen: list[dict[str, Any]] = []
    off = event_bus.on(control_event_name("conn-1"), seen.append)
    try:
        daemon_turns.dispatch_control(target_connection_uuid="conn-1", command=command)
    finally:
        off()
    assert seen == [{"type": "control", "command": command, "targetConnectionUuid": "conn-1"}]


async def test_heartbeat_persists_paused(session_factory: SF) -> None:
    sf = session_factory
    world, _ds = await _seed(sf)
    conn = await _row(sf, DaemonConnection, world.conn)
    stamp = conn.connectedAt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{conn.connectedAt.microsecond // 1000:03d}Z"
    c, _who = await _client(sf, AgentAuthContext(company_uuid=world.company, actor_uuid=world.agent, agent_name="Bot"))
    url = "/api/daemon/connection-heartbeat"
    base = {"connectionUuid": world.conn, "connectedAt": stamp}
    async with c:
        assert (await c.post(url, json={**base, "paused": True})).status_code == 200
        assert (await _row(sf, DaemonConnection, world.conn)).paused is True
        assert (await c.post(url, json=base)).status_code == 200  # absent leaves it untouched
        assert (await _row(sf, DaemonConnection, world.conn)).paused is True
        assert (await c.post(url, json={**base, "paused": False})).status_code == 200
        assert (await _row(sf, DaemonConnection, world.conn)).paused is False
        bad = await c.post(url, json={**base, "paused": "yes"})
        assert bad.status_code == 422
        assert bad.json()["error"]["details"]["fieldErrors"] == {
            "paused": ["Invalid input: expected boolean, received string"]
        }


async def test_register_resets_paused_and_stores_launch_mode(session_factory: SF) -> None:
    sf = session_factory
    world, _ds = await _seed(sf)
    async with sf() as s, s.begin():
        row = await s.get(DaemonConnection, (await _row(sf, DaemonConnection, world.conn)).id)
        assert row is not None
        row.paused = True
    report = daemon_connection.SelfReport(client_type="claude_code", host="h", cwd="/w", launch_mode="service")
    async with sf() as s:
        handle = await daemon_connection.register_connection(s, world.company, world.agent, report)
    assert isinstance(handle, daemon_connection.ConnectionHandle)
    after = await _row(sf, DaemonConnection, handle.uuid)
    assert (after.launchMode, after.paused) == ("service", False)


async def test_control_pause_unpause(session_factory: SF) -> None:
    sf = session_factory
    world, _ds = await _seed(sf)
    c, who = await _client(sf, UserAuthContext(company_uuid=world.company, actor_uuid=world.owner))
    url = "/api/daemon/control"
    pings: list[dict[str, Any]] = []
    off = event_bus.on(control_event_name(world.conn), pings.append)
    try:
        async with c:
            ok = await c.post(url, json={"command": "pause", "targetConnectionUuid": world.conn})
            assert ok.status_code == 200 and ok.json()["data"] == {"dispatched": True, "paused": True}
            assert (await _row(sf, DaemonConnection, world.conn)).paused is True
            back = await c.post(url, json={"command": "unpause", "targetConnectionUuid": world.conn})
            assert back.json()["data"] == {"dispatched": True, "paused": False}
            assert (await _row(sf, DaemonConnection, world.conn)).paused is False
            assert pings == [
                {"type": "control", "command": c_, "targetConnectionUuid": world.conn} for c_ in ("pause", "unpause")
            ]
            missing = await c.post(url, json={"command": "pause"})
            assert missing.status_code == 422
            assert set(missing.json()["error"]["details"]["fieldErrors"]) == {"targetConnectionUuid"}
            assert (await c.post(url, json={"command": "pause", "targetConnectionUuid": _uid()})).status_code == 404
            who["auth"] = UserAuthContext(company_uuid=world.company, actor_uuid=_uid())
            forbidden = await c.post(url, json={"command": "pause", "targetConnectionUuid": world.conn})
            assert forbidden.status_code == 403
    finally:
        off()


async def test_control_pause_offline_conflict(session_factory: SF) -> None:
    sf = session_factory
    world, _ds = await _seed(sf, last_seen_age=timedelta(seconds=daemon_connection.STALE_THRESHOLD_MS // 1000 + 60))
    c, _who = await _client(sf, UserAuthContext(company_uuid=world.company, actor_uuid=world.owner))
    async with c:
        res = await c.post("/api/daemon/control", json={"command": "pause", "targetConnectionUuid": world.conn})
    assert res.status_code == 409
    assert "offline" in res.json()["error"]["message"]
    assert (await _row(sf, DaemonConnection, world.conn)).paused is False


async def test_list_agent_connections_fields(session_factory: SF) -> None:
    sf = session_factory
    world, _ds = await _seed(sf)
    async with sf() as s, s.begin():
        row = await s.get(DaemonConnection, (await _row(sf, DaemonConnection, world.conn)).id)
        assert row is not None
        row.launchMode, row.paused = "background", True
    c, _who = await _client(sf, UserAuthContext(company_uuid=world.company, actor_uuid=world.owner))
    async with c:
        items = (await c.get("/api/agent-connections")).json()["data"]["connections"]
    mine = next(i for i in items if i["uuid"] == world.conn)
    assert (mine["launchMode"], mine["paused"]) == ("background", True)
