"""Research eligibility (B-45): research is allowed only until development starts or the idea completes.
Module under test: app/services/research_eligibility.py. Data is synthetic (random UUIDs, example titles).
"""

import uuid

from sqlalchemy import select

from app.models.schema import DaemonSession, DaemonSessionTurn
from app.services import daemon_turns
from app.services import research_eligibility as re_
from app.services.activity import ActivityParams, create_activity
from tests.test_ideas import mk
from tests.test_project_groups import SF, _world
from tests.test_projects import create
from tests.test_tasks import _task


async def _eligible(sf: SF, company: str, idea: str) -> tuple[bool, str | None]:
    async with sf() as s:
        return await re_.get_research_eligibility(s, company, idea)


async def test_unknown_idea_is_not_found(session_factory: SF) -> None:
    w = await _world(session_factory)
    assert await _eligible(session_factory, w.c, str(uuid.uuid4())) == (False, "idea_not_found")


async def test_executed_task_activity_or_turn_end_research(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    project = (await create(sf, w, 1, "P"))["uuid"]
    idea = (await mk(sf, w, project, "I"))["uuid"]
    assert await _eligible(sf, w.c, idea) == (True, None)

    task = _task(w, project, "T", ideaUuid=idea, status="assigned")
    async with sf() as s, s.begin():
        s.add(task)
    assert await _eligible(sf, w.c, idea) == (True, None)  # linked but not executed
    async with sf() as s, s.begin():
        row = await s.get(type(task), task.id)
        assert row is not None
        row.status = "in_progress"
    assert await _eligible(sf, w.c, idea) == (False, "development_started")


async def test_start_development_activity_and_turn_end_research(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    project = (await create(sf, w, 1, "P"))["uuid"]
    a = (await mk(sf, w, project, "A"))["uuid"]
    b = (await mk(sf, w, project, "B"))["uuid"]
    async with sf() as s:
        await create_activity(s, ActivityParams(w.c, project, "idea", a, "user", w.u[1], "start_development", {}))
    assert await _eligible(sf, w.c, a) == (False, "development_started")
    assert await _eligible(sf, w.c, b) == (True, None)  # another idea is unaffected

    session = DaemonSession(uuid=str(uuid.uuid4()), companyUuid=w.c, agentUuid=str(uuid.uuid4()), sessionId="x",
                            directIdeaUuid=b, originConnectionUuid=str(uuid.uuid4()))  # fmt: skip
    async with sf() as s, s.begin():
        s.add(session)
        s.add(DaemonSessionTurn(uuid=str(uuid.uuid4()), sessionUuid=session.uuid, seq=1, trigger="start_development"))
    assert await _eligible(sf, w.c, b) == (False, "development_started")


def test_proves_task_execution() -> None:
    assert re_.proves_task_execution("submitted", None)
    assert re_.proves_task_execution("status_changed", {"to": "in_progress"})
    assert not re_.proves_task_execution("status_changed", {"to": "assigned"})
    assert not re_.proves_task_execution("created", "in_progress")


async def test_research_turn_is_admitted_only_while_eligible(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    project = (await create(sf, w, 1, "P"))["uuid"]
    ok_idea = (await mk(sf, w, project, "ok"))["uuid"]
    late_idea = (await mk(sf, w, project, "late"))["uuid"]
    async with sf() as s, s.begin():
        s.add(_task(w, project, "T", ideaUuid=late_idea, status="in_progress"))
    turns: dict[str, str] = {}
    async with sf() as s, s.begin():
        for name, idea in (("ok", ok_idea), ("late", late_idea)):
            ds = DaemonSession(
                uuid=str(uuid.uuid4()), companyUuid=w.c, agentUuid=str(uuid.uuid4()), sessionId=name,
                directIdeaUuid=idea, originConnectionUuid=str(uuid.uuid4()),
            )  # fmt: skip
            s.add(ds)
            turn = DaemonSessionTurn(uuid=str(uuid.uuid4()), sessionUuid=ds.uuid, seq=1, trigger="research_requested")
            s.add(turn)
            turns[name] = turn.uuid
    async with sf() as s:
        admitted = await daemon_turns.advance_turn(s, turns["ok"], "running")
    assert admitted["ok"] and admitted["turn"]["status"] == "running"
    async with sf() as s:
        refused = await daemon_turns.advance_turn(s, turns["late"], "running")
    assert refused == {"ok": False, "reason": "invalid_transition", "from": "research_stage_changed", "to": "running"}
    async with sf() as s:
        row = await s.get(
            DaemonSessionTurn,
            (await s.execute(select(DaemonSessionTurn.id).where(DaemonSessionTurn.uuid == turns["late"]))).scalar_one(),
        )
    assert row is not None and (row.status, row.interruptedReason) == ("interrupted", "research_stage_changed")
