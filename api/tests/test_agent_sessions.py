"""Agent sessions routes: freshness filter, task check-ins, touch-on-read, close / reopen."""

import uuid
from datetime import timedelta

from sqlalchemy import select

from app.auth.context import UserAuthContext
from app.models.hooks import utcnow_ms
from app.models.schema import Agent, AgentSession, SessionTaskCheckin
from tests.test_notifications import _client
from tests.test_project_groups import SF, _world
from tests.test_projects import create
from tests.test_tasks import _task


async def test_sessions_lifecycle(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    project = (await create(sf, w, 1, "P"))["uuid"]
    agent, other = str(uuid.uuid4()), str(uuid.uuid4())
    task = _task(w, project, "Work")
    now = utcnow_ms()

    def mk(name: str, status: str = "active", age: timedelta = timedelta()) -> AgentSession:
        return AgentSession(
            uuid=str(uuid.uuid4()), companyUuid=w.c, agentUuid=agent, name=name, status=status, lastActiveAt=now - age
        )

    fresh, stale, closed = mk("fresh"), mk("stale", age=timedelta(hours=2)), mk("closed", status="closed")
    async with sf() as s, s.begin():
        s.add_all([Agent(uuid=agent, companyUuid=w.c, name="Bot", ownerUuid=w.u[1], roles=[], permissions=[])])
        s.add_all([task, fresh, stale, closed])
        await s.flush()
        s.add_all([SessionTaskCheckin(sessionUuid=fresh.uuid, taskUuid=task.uuid, checkinAt=now)])
        s.add(SessionTaskCheckin(sessionUuid=stale.uuid, taskUuid=task.uuid, checkinAt=now))
    c, _ = await _client(sf, UserAuthContext(company_uuid=w.c, actor_uuid=w.u[1]))
    async with c:
        listed = (await c.get(f"/api/agents/{agent}/sessions")).json()["data"]
        assert [x["name"] for x in listed] == ["fresh"] and listed[0]["checkins"][0]["taskUuid"] == task.uuid
        assert (await c.get(f"/api/agents/{other}/sessions")).status_code == 404

        on_task = (await c.get(f"/api/tasks/{task.uuid}/sessions")).json()["data"]
        assert [(x["sessionName"], x["agentName"]) for x in on_task] == [("fresh", "Bot")]

        got = await c.get(f"/api/sessions/{stale.uuid}")  # reading an open session touches it, so it turns fresh
        assert got.status_code == 200
        assert len((await c.get(f"/api/agents/{agent}/sessions")).json()["data"]) == 2
        assert (await c.get(f"/api/sessions/{uuid.uuid4()}")).status_code == 404

        assert (await c.patch(f"/api/sessions/{fresh.uuid}", json={"status": "bogus"})).status_code == 400
        shut = (await c.patch(f"/api/sessions/{fresh.uuid}", json={"status": "closed"})).json()["data"]
        assert shut["status"] == "closed" and shut["checkins"][0]["checkoutAt"] is not None
        assert (await c.get(f"/api/tasks/{task.uuid}/sessions")).json()["data"][0]["sessionName"] == "stale"
        assert (await c.patch(f"/api/sessions/{stale.uuid}", json={"status": "active"})).status_code == 400
        back = (await c.patch(f"/api/sessions/{closed.uuid}", json={"status": "active"})).json()["data"]
        assert back["status"] == "active"
        async with sf() as s:
            row = (await s.execute(select(AgentSession.status).where(AgentSession.uuid == fresh.uuid))).scalar_one()
            assert row == "closed"
