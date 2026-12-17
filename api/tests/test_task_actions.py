"""Task action routes (app/api/task_actions.py): status, verify, kanban move / force-move, criteria marks, idea
options. Replaces the server actions in tasks/actions.ts, [taskUuid]/actions.ts and criteria-actions.ts. Data is
synthetic."""

import uuid

from sqlalchemy import select

from app.auth.context import UserAuthContext
from app.models.hooks import utcnow_ms
from app.models.schema import AcceptanceCriterion, Activity, Task, TaskDependency
from tests.test_ideas import mk
from tests.test_notifications import _client
from tests.test_project_groups import SF, _world
from tests.test_projects import create
from tests.test_tasks import _task


async def _actions(sf: SF, task: str) -> list[str]:
    async with sf() as s:
        rows = await s.execute(select(Activity.action).where(Activity.targetUuid == task).order_by(Activity.id))
        return [r[0] for r in rows]


async def test_status_verify_move_and_force_move(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    project = (await create(sf, w, 1, "P"))["uuid"]
    t, blocker = _task(w, project, "T"), _task(w, project, "Blocker")
    crit = str(uuid.uuid4())
    async with sf() as s, s.begin():
        s.add_all([t, blocker])
        await s.flush()
        s.add(TaskDependency(taskUuid=t.uuid, dependsOnUuid=blocker.uuid))
        s.add(
            AcceptanceCriterion(uuid=crit, taskUuid=t.uuid, description="works", required=True, updatedAt=utcnow_ms())
        )
    tu = t.uuid
    c, _ = await _client(sf, UserAuthContext(company_uuid=w.c, actor_uuid=w.u[1]))

    assert (await c.post(f"/api/tasks/{tu}/status", json={"status": "banana"})).status_code == 422
    ok = await c.post(f"/api/tasks/{tu}/status", json={"status": "assigned"})
    assert ok.status_code == 200 and ok.json()["data"]["status"] == "assigned"
    assert "status_changed" in await _actions(sf, tu)

    assert (await c.post(f"/api/tasks/{tu}/move", json={"columnId": "nope"})).status_code == 400
    blocked = await c.post(f"/api/tasks/{tu}/move", json={"columnId": "in_progress"})
    assert blocked.status_code == 409 and blocked.json()["blocked"] is True
    forced = await c.post(f"/api/tasks/{tu}/force-move", json={"status": "in_progress"})
    assert forced.json()["data"]["status"] == "in_progress"
    assert "force_status_change" in await _actions(sf, tu)

    # "done" is only reachable through to_verify; dragging from in_progress lands in to_verify instead
    assert (await c.post(f"/api/tasks/{tu}/move", json={"columnId": "done"})).json()["data"]["status"] == "to_verify"
    gated = await c.post(f"/api/tasks/{tu}/move", json={"columnId": "done"})
    assert gated.status_code == 400 and gated.json()["error"]["details"]["gateBlocked"] is True
    assert (await c.post(f"/api/tasks/{tu}/verify")).status_code == 400  # same gate

    # criteria: mark validates input, then verify passes the gate
    assert (await c.post(f"/api/tasks/{tu}/acceptance-criteria/mark", json={"criteria": []})).status_code == 422
    foreign = await c.post(
        f"/api/tasks/{tu}/acceptance-criteria/mark",
        json={"criteria": [{"uuid": str(uuid.uuid4()), "status": "passed"}]},
    )
    assert foreign.status_code == 400
    marked = await c.post(
        f"/api/tasks/{tu}/acceptance-criteria/mark",
        json={"criteria": [{"uuid": crit, "status": "passed", "evidence": "e"}]},
    )
    assert marked.json()["data"]["status"] == "passed"
    assert (await c.get(f"/api/tasks/{tu}/acceptance-criteria")).json()["data"]["items"][0]["evidence"] == "e"
    selfcheck = await c.post(
        f"/api/tasks/{tu}/acceptance-criteria/self-check",
        json={"criteria": [{"uuid": crit, "devStatus": "passed", "devEvidence": "mine"}]},
    )
    assert selfcheck.json()["data"]["items"][0]["devStatus"] == "passed"
    reset = await c.post(f"/api/tasks/{tu}/acceptance-criteria/{crit}/reset")
    assert reset.json()["data"] == {"reset": True}
    assert (await c.post(f"/api/tasks/{tu}/acceptance-criteria/{uuid.uuid4()}/reset")).status_code == 404
    await c.post(f"/api/tasks/{tu}/acceptance-criteria/mark", json={"criteria": [{"uuid": crit, "status": "passed"}]})
    done = await c.post(f"/api/tasks/{tu}/verify")
    assert done.status_code == 200 and done.json()["data"]["status"] == "done"
    assert (await c.post(f"/api/tasks/{tu}/verify")).status_code == 400  # no longer to_verify
    assert (await c.post(f"/api/tasks/{uuid.uuid4()}/status", json={"status": "open"})).status_code == 404
    async with sf() as s:
        assert (await s.execute(select(Task.status).where(Task.uuid == tu))).scalar_one() == "done"


async def test_idea_options_exclude_themes(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    project = (await create(sf, w, 1, "P"))["uuid"]
    plain = await mk(sf, w, project, "Plain")
    theme = await mk(sf, w, project, "Theme")
    c, _ = await _client(sf, UserAuthContext(company_uuid=w.c, actor_uuid=w.u[1]))
    assert (await c.patch(f"/api/ideas/{theme['uuid']}", json={"isContainer": True})).status_code == 200
    out = (await c.get(f"/api/projects/{project}/task-idea-options")).json()["data"]
    assert out == {"options": [{"uuid": plain["uuid"], "title": "Plain"}], "hasMore": False}
    assert (await c.get(f"/api/projects/{uuid.uuid4()}/task-idea-options")).status_code == 404
    picker = (await c.get(f"/api/projects/{project}/idea-picker")).json()
    assert {i["title"] for i in picker["data"]} == {"Plain", "Theme"}  # containers stay valid parents
    assert picker["meta"] == {"total": 2, "hasMore": False}
    options = (await c.get(f"/api/projects/{project}/task-options")).json()["data"]
    assert options == []  # no tasks in this project yet
    assert (await c.get(f"/api/projects/{uuid.uuid4()}/task-options")).status_code == 404


async def test_task_create_and_edit_routes_match_the_dashboard_actions(session_factory: SF) -> None:
    from tests.test_ideas import acts

    sf = session_factory
    w = await _world(sf)
    project = (await create(sf, w, 1, "P"))["uuid"]
    c, _ = await _client(sf, UserAuthContext(company_uuid=w.c, actor_uuid=w.u[1]))
    made = await c.post(
        f"/api/projects/{project}/tasks",
        json={"title": "T", "acceptanceCriteria": "works"},
        headers={"X-Foundry-Client": "dashboard"},
    )
    assert made.status_code == 200, made.text
    task = made.json()["data"]
    assert task["acceptanceCriteria"] == "works"
    assert [a for a, _ in await acts(sf, task["uuid"])] == ["task_created"]

    edited = await c.patch(
        f"/api/tasks/{task['uuid']}",
        json={"title": "T2", "acceptanceCriteria": "better", "acceptanceCriteriaItems": [{"description": "a"}]},
    )
    assert edited.status_code == 200, edited.text
    got = (await c.get(f"/api/tasks/{task['uuid']}")).json()["data"]
    assert got["title"] == "T2" and got["acceptanceCriteria"] == "better"
    assert [i["description"] for i in got["acceptanceCriteriaItems"]] == ["a"]
    empty = await c.patch(f"/api/tasks/{task['uuid']}", json={"acceptanceCriteriaItems": []})
    assert empty.status_code == 400
