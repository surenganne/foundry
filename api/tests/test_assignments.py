"""Assignment / activity-list / picker routes (app/api/assignments.py). Replaces the server actions in
tasks/actions.ts, ideas/[ideaUuid]/actions.ts and the two activity-actions.ts. Data is synthetic."""

import uuid

from sqlalchemy import select

from app.auth.context import UserAuthContext
from app.models.schema import Idea, Task
from tests.test_idea_team import _agent
from tests.test_ideas import mk
from tests.test_notifications import _client
from tests.test_project_groups import SF, _world
from tests.test_projects import create
from tests.test_tasks import _task


async def test_assign_task_and_idea_and_lists(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    project = (await create(sf, w, 1, "P"))["uuid"]
    agent = await _agent(sf, w, w.u[1], "Dev")
    t = _task(w, project, "T")
    async with sf() as s, s.begin():
        s.add(t)
    tu = t.uuid
    idea = (await mk(sf, w, project, "Idea"))["uuid"]
    c, _ = await _client(sf, UserAuthContext(company_uuid=w.c, actor_uuid=w.u[1]))

    picker = (await c.get("/api/assignable-agents?permission=task:write")).json()["data"]
    assert [a["uuid"] for a in picker["agents"]] == [agent.actor_uuid]
    assert picker["currentUserUuid"] == w.u[1] and len(picker["users"]) >= 2
    assert (await c.get("/api/assignable-agents?permission=bogus")).status_code == 422
    inst = (await c.get(f"/api/agents/{agent.actor_uuid}/instances?projectUuid={project}")).json()["data"]
    assert inst["instances"] == [] and inst["resolvedTarget"]["source"] == "unconfigured"

    assert (await c.post(f"/api/tasks/{tu}/assign-agent", json={})).status_code == 422
    ok = await c.post(f"/api/tasks/{tu}/assign-agent", json={"agentUuid": agent.actor_uuid})
    assert ok.status_code == 200, ok.text
    assert ok.json()["data"]["status"] == "assigned"
    foreign = {"agentUuid": agent.actor_uuid, "instanceUuid": str(uuid.uuid4())}
    assert (await c.post(f"/api/tasks/{tu}/reassign-instance", json=foreign)).status_code == 400
    to_user = await c.post(f"/api/tasks/{tu}/assign-user", json={"userUuid": w.u[2]})  # replaces the agent assignee
    assert to_user.status_code == 200
    acts = (await c.get(f"/api/tasks/{tu}/activities")).json()["data"]
    assert acts["total"] == 2 and acts["activities"][0]["action"] == "assigned"
    assert acts["activities"][0]["value"]["assigneeUuid"] == w.u[2]
    async with sf() as s:
        row = (await s.execute(select(Task).where(Task.uuid == tu))).scalar_one()
        assert (row.assigneeType, row.assigneeUuid) == ("user", w.u[2])
    assert (await c.post(f"/api/tasks/{uuid.uuid4()}/assign-user", json={"userUuid": w.u[2]})).status_code == 404

    done = _task(w, project, "Done", status="done")
    async with sf() as s, s.begin():
        s.add(done)
    assert (await c.post(f"/api/tasks/{done.uuid}/assign-user", json={"userUuid": w.u[2]})).status_code == 400

    a = await c.post(f"/api/ideas/{idea}/assign-agent", json={"agentUuid": agent.actor_uuid})
    assert a.status_code == 200 and a.json()["data"]["status"] == "elaborating"
    b = await c.post(f"/api/ideas/{idea}/assign-user", json={"userUuid": w.u[2]})  # re-assign is allowed
    assert b.status_code == 200
    async with sf() as s:
        got = (await s.execute(select(Idea).where(Idea.uuid == idea))).scalar_one()
        assert (got.assigneeType, got.assigneeUuid, got.status) == ("user", w.u[2], "elaborating")
    ia = (await c.get(f"/api/ideas/{idea}/activities")).json()["data"]
    assert [x["action"] for x in ia["activities"]] == ["assigned"] and ia["total"] == 1  # user assign logs none
    mine = await c.post(f"/api/ideas/{idea}/assign-user", json={"userUuid": w.u[1]})  # self-claim logs one
    assert mine.status_code == 200
    assert (await c.get(f"/api/ideas/{idea}/activities")).json()["data"]["total"] == 2

    agent_client, _ = await _client(sf, agent)
    assert (await agent_client.post(f"/api/ideas/{idea}/assign-user", json={"userUuid": w.u[2]})).status_code == 403
    assert (await agent_client.get("/api/assignable-agents")).status_code == 403


async def test_dashboard_task_release_records_activity_but_plain_rest_does_not(session_factory: SF) -> None:
    from tests.test_ideas import acts

    sf = session_factory
    w = await _world(sf)
    project = (await create(sf, w, 1, "P"))["uuid"]
    t1, t2 = _task(w, project, "T1"), _task(w, project, "T2")
    async with sf() as s, s.begin():
        s.add_all([t1, t2])
    c, _ = await _client(sf, UserAuthContext(company_uuid=w.c, actor_uuid=w.u[1]))
    for t in (t1, t2):
        assert (await c.post(f"/api/tasks/{t.uuid}/assign-user", json={"userUuid": w.u[1]})).status_code == 200
    dash = await c.post(f"/api/tasks/{t1.uuid}/release", headers={"X-Foundry-Client": "dashboard"})
    assert dash.status_code == 200, dash.text
    assert (await c.post(f"/api/tasks/{t2.uuid}/release")).status_code == 200
    assert "released" in [a for a, _ in await acts(sf, t1.uuid)]
    assert "released" not in [a for a, _ in await acts(sf, t2.uuid)]
