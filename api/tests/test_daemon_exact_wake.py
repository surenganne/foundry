"""Exact wake recovery (admissionUuid + turnUuids). Module under test: app/services/daemon_wake.advance_exact_wake.
Data is synthetic (random UUIDs, example text).
"""

from typing import Any

from app.core.event_bus import event_bus
from app.models.schema import DaemonSessionTurn
from app.services import daemon_turns, daemon_wake
from tests.test_daemon_turns import _row, _seed, _turn, _uid
from tests.test_project_groups import SF


async def _exact(sf: SF, world: Any, **kw: Any) -> dict[str, Any]:
    args: dict[str, Any] = {
        "company": world.company, "agent": world.agent, "connection_uuid": world.conn, "session_id": "s",
        "status": "running", "turn_uuid": None, "admission_uuid": None, "turn_uuids": None,
    }  # fmt: skip
    async with sf() as s:
        return await daemon_wake.advance_exact_wake(s, **(args | kw))


async def test_admit_merge_replay_and_settle(session_factory: SF) -> None:
    sf = session_factory
    world, ds = await _seed(sf)
    t1, t2 = _turn(ds, 1), _turn(ds, 2)
    async with sf() as s, s.begin():
        s.add_all([t1, t2])
    activity: list[Any] = []
    off = event_bus.on(daemon_turns.SESSION_ACTIVITY_EVENT_NAME, activity.append)
    admission = _uid()
    members = [t1.uuid, t2.uuid]
    run = {"turn_uuid": t1.uuid, "admission_uuid": admission, "turn_uuids": members}

    first = await _exact(sf, world, **run)
    assert first["ok"] and first["turn"]["status"] == "running"
    primary = await _row(sf, DaemonSessionTurn, t1.uuid)
    assert (primary.admissionUuid, primary.admissionConnectionUuid) == (admission, world.conn)
    assert primary.admissionTurnUuids == members
    assert (await _row(sf, DaemonSessionTurn, t2.uuid)).status == "merged"
    assert [e["type"] for e in activity] == ["session_started"]

    assert (await _exact(sf, world, **run))["ok"]  # replay of the same admission is idempotent
    other = await _exact(sf, world, **(run | {"admission_uuid": _uid()}))
    assert other == {"ok": False, "reason": "invalid_transition", "from": "admission_conflict", "to": "running"}

    done = await _exact(sf, world, status="ended", turn_uuid=t1.uuid, admission_uuid=admission, turn_uuids=None)
    assert done["ok"] and done["turn"]["status"] == "ended"
    assert (await _exact(sf, world, status="ended", turn_uuid=t1.uuid, admission_uuid=admission))["ok"]
    assert [e["type"] for e in activity] == ["session_started", "session_ended"]
    off()


async def test_rejections(session_factory: SF) -> None:
    sf = session_factory
    world, ds = await _seed(sf)
    t1, t2 = _turn(ds, 1), _turn(ds, 2)
    async with sf() as s, s.begin():
        s.add_all([t1, t2])
    admission = _uid()
    run = {"turn_uuid": t1.uuid, "admission_uuid": admission, "turn_uuids": [t1.uuid, t2.uuid]}
    conflict = {"ok": False, "reason": "invalid_transition", "from": "admission_conflict", "to": "running"}

    assert await _exact(sf, world, **(run | {"turn_uuids": None})) == conflict  # running needs the members
    assert await _exact(sf, world, **(run | {"turn_uuids": [t2.uuid]})) == conflict  # must include the primary
    assert await _exact(sf, world, **(run | {"turn_uuids": [t1.uuid, t1.uuid]})) == conflict
    ghost = _uid()
    unknown = await _exact(sf, world, **(run | {"turn_uuid": ghost, "turn_uuids": [ghost]}))
    assert unknown["reason"] == "not_found"
    assert (await _exact(sf, world, **run | {"connection_uuid": _uid()}))["reason"] == "not_found"
    ended_first = await _exact(sf, world, status="ended", turn_uuid=t1.uuid, admission_uuid=admission)
    assert ended_first["reason"] == "invalid_transition"  # never admitted
    assert (await _row(sf, DaemonSessionTurn, t1.uuid)).status == "pending"
