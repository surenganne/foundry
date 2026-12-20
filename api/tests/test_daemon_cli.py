"""CLI lease routes. Modules under test: app/services/daemon_cli_sessions.py, app/api/daemon_sessions.py.
Data is synthetic (random UUIDs, example hosts/paths)."""

import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy import select

from app.auth.context import AgentAuthContext, UserAuthContext
from app.models.schema import DaemonSession, DaemonSessionTurn
from app.services.daemon_cli_sessions import path_contains
from tests.test_daemon_turns import _pending_client, _row, _seed
from tests.test_project_groups import SF


def test_path_contains() -> None:
    assert path_contains("/a/b", "/a/b") and path_contains("/a/b/", "/a/b/c") and path_contains("/", "/x")
    assert not path_contains("/a/b", "/a/bc") and not path_contains("", "/a")
    assert path_contains("C:\\w", "C:\\w\\x") and not path_contains("C:\\w", "C:\\wx")


async def test_cli_register_heartbeat_release(session_factory: SF) -> None:
    sf = session_factory
    world, _ds = await _seed(sf)
    c, who = await _pending_client(sf, world)
    base = "/api/daemon-sessions/cli"
    ok_body: dict[str, Any] = {"agentType": "claude", "host": "h", "cwd": "/w", "title": "T"}
    async with c:
        bad = await c.post(base, json={"agentType": "", "host": 3, "cwd": "x" * 5000, "continuable": "yes"})
        assert bad.status_code == 422
        assert bad.json()["error"]["details"]["fieldErrors"] == {
            "agentType": ["Too small: expected string to have >=1 characters"],
            "host": ["Invalid input: expected string, received number"],
            "cwd": ["Too big: expected string to have <=4096 characters"],
            "continuable": ["Invalid input: expected boolean, received string"],
        }
        missing = await c.post(base, json={})
        assert set(missing.json()["error"]["details"]["fieldErrors"]) == {"agentType", "host", "cwd"}
        ghost = await c.post(base, json={**ok_body, "ideaUuid": str(uuid.uuid4())})
        assert ghost.status_code == 400 and "ideaUuid" in ghost.text

        res = await c.post(base, json={**ok_body, "backendSessionId": "b1"})
        assert res.status_code == 200
        data = res.json()["data"]
        assert data["originBound"] is True and data["continuable"] is True
        assert (data["leaseTtlSec"], data["heartbeatIntervalSec"]) == (60, 15)
        row = await _row(sf, DaemonSession, data["sessionUuid"])
        assert (row.originConnectionUuid, row.runtimeCwd, row.title, row.cliCwd) == (world.conn, None, "T", "/w")
        turn = await _row(sf, DaemonSessionTurn, data["turnUuid"])
        assert (turn.trigger, turn.status, turn.backendSessionId) == ("cli_session", "running", "b1")

        beat_url = f"{base}/{data['sessionUuid']}/heartbeat"
        beat = await c.post(beat_url, json={"leaseHolder": data["leaseHolder"]})
        assert beat.status_code == 200 and beat.json()["data"]["originBound"] is True
        stolen = await c.post(beat_url, json={"leaseHolder": "someone-else"})
        assert stolen.status_code == 409
        assert (await c.post(f"{base}/{uuid.uuid4()}/heartbeat", json={"leaseHolder": "x"})).status_code == 404
        assert (await c.post(beat_url, json={"leaseHolder": ""})).status_code == 422

        release_url = f"{base}/{data['sessionUuid']}/release"
        assert (await c.post(release_url, json={"leaseHolder": data["leaseHolder"]})).status_code == 422
        rel = await c.post(
            release_url, json={"leaseHolder": data["leaseHolder"], "continuable": False, "reason": "bye"}
        )
        assert rel.status_code == 200
        assert rel.json()["data"] == {
            "released": True,
            "continuable": False,
            "originBound": True,
            "deliveredTurnUuids": [],
        }
        assert (await _row(sf, DaemonSessionTurn, data["turnUuid"])).status == "ended"
        again = await c.post(release_url, json={"leaseHolder": data["leaseHolder"], "continuable": True})
        assert again.status_code == 409  # lease already released

        who["auth"] = UserAuthContext(company_uuid=world.company, actor_uuid=world.owner)
        assert (await c.post(base, json=ok_body)).status_code == 401
        who["auth"] = AgentAuthContext(company_uuid=world.company, actor_uuid=str(uuid.uuid4()), agent_name="X")
        assert (await c.post(release_url, json={"leaseHolder": "h", "continuable": True})).status_code == 404


async def test_cli_register_unbound_without_serving_connection(session_factory: SF) -> None:
    sf = session_factory
    world, _ds = await _seed(sf, last_seen_age=timedelta(minutes=10))  # stale connection cannot serve
    c, _ = await _pending_client(sf, world)
    async with c:
        res = await c.post("/api/daemon-sessions/cli", json={"agentType": "claude", "host": "h", "cwd": "/w"})
    assert res.status_code == 200 and res.json()["data"]["originBound"] is False
    async with sf() as s:
        rows = (await s.execute(select(DaemonSession).where(DaemonSession.agentUuid == world.agent))).scalars().all()
    assert {r.originConnectionUuid for r in rows} == {world.conn, None}
