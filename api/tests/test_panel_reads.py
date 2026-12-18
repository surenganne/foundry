"""Panel read routes: idea proposals / reports, project active sessions, batch worker counts.
Replaces getProposalsForIdeaAction, getReportsForIdeaAction, getProjectActiveSessionsAction and
getBatchWorkerCountsAction. Data is synthetic."""

import uuid
from datetime import timedelta

from app.auth.context import UserAuthContext
from app.models.hooks import utcnow_ms
from app.models.schema import Agent, AgentSession, Document, SessionTaskCheckin
from tests.test_idea_status import proposal
from tests.test_ideas import mk
from tests.test_notifications import _client
from tests.test_project_groups import SF, _world
from tests.test_projects import create
from tests.test_tasks import _task


async def test_idea_proposals_and_reports(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    project = (await create(sf, w, 1, "P"))["uuid"]
    idea = (await mk(sf, w, project, "Idea"))["uuid"]
    other = (await mk(sf, w, project, "Other"))["uuid"]
    approved = await proposal(sf, w, project, "approved", [idea], age=1)
    await proposal(sf, w, project, "pending", [idea], age=2)
    await proposal(sf, w, project, "approved", [other], age=3)
    async with sf() as s, s.begin():
        for kind, title in (("report", "R"), ("prd", "Spec")):
            s.add(
                Document(
                    companyUuid=w.c,
                    projectUuid=project,
                    proposalUuid=approved,
                    type=kind,
                    title=title,
                    content="x",
                    createdByUuid=w.u[1],
                    updatedAt=utcnow_ms(),
                )
            )
    c, _ = await _client(sf, UserAuthContext(company_uuid=w.c, actor_uuid=w.u[1]))

    got = (await c.get(f"/api/ideas/{idea}/proposals")).json()["data"]
    assert [p["status"] for p in got] == ["pending", "approved"]  # newest first, other idea's proposal excluded
    reports = (await c.get(f"/api/ideas/{idea}/reports")).json()["data"]
    assert [r["title"] for r in reports] == ["R"]  # only report documents of approved proposals
    assert (await c.get(f"/api/ideas/{other}/reports")).json()["data"] == []
    assert (await c.get(f"/api/ideas/{uuid.uuid4()}/proposals")).status_code == 404


async def test_active_sessions_and_worker_counts(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    project = (await create(sf, w, 1, "P"))["uuid"]
    elsewhere = (await create(sf, w, 1, "Q"))["uuid"]
    agent, direct = str(uuid.uuid4()), str(uuid.uuid4())
    t1, t2, t3 = _task(w, project, "T1"), _task(w, project, "T2"), _task(w, elsewhere, "Other")
    working = _task(w, project, "Direct", status="in_progress", assigneeType="agent", assigneeUuid=direct)
    now = utcnow_ms()
    fresh = AgentSession(
        uuid=str(uuid.uuid4()), companyUuid=w.c, agentUuid=agent, name="fresh", status="active", lastActiveAt=now
    )
    stale = AgentSession(
        uuid=str(uuid.uuid4()),
        companyUuid=w.c,
        agentUuid=agent,
        name="stale",
        status="active",
        lastActiveAt=now - timedelta(hours=2),
    )
    async with sf() as s, s.begin():
        s.add_all(
            [
                Agent(uuid=u, companyUuid=w.c, name=n, ownerUuid=w.u[1], roles=[], permissions=[])
                for u, n in ((agent, "Sub"), (direct, "Main"))
            ]
        )
        s.add_all([t1, t2, t3, working, fresh, stale])
    async with sf() as s, s.begin():
        s.add_all(
            [
                SessionTaskCheckin(sessionUuid=fresh.uuid, taskUuid=t1.uuid, checkinAt=now),
                SessionTaskCheckin(sessionUuid=fresh.uuid, taskUuid=t2.uuid, checkinAt=now),
                SessionTaskCheckin(sessionUuid=stale.uuid, taskUuid=t1.uuid, checkinAt=now),
                SessionTaskCheckin(sessionUuid=fresh.uuid, taskUuid=t3.uuid, checkinAt=now),
            ]
        )
    c, _ = await _client(sf, UserAuthContext(company_uuid=w.c, actor_uuid=w.u[1]))

    workers = (await c.get(f"/api/projects/{project}/active-sessions")).json()["data"]
    assert [(x["sessionName"], x["agentName"]) for x in workers] == [("fresh", "Sub"), ("Main", "Main")]
    assert workers[1]["sessionUuid"] == ""  # sessionless main agent

    ids = f"{t1.uuid},{t2.uuid},{t3.uuid},{uuid.uuid4()}"
    counts = (await c.get(f"/api/projects/{project}/worker-counts?taskUuids={ids}")).json()["data"]
    assert counts == {t1.uuid: 1, t2.uuid: 1}  # stale session ignored, other project's task dropped
    assert (await c.get(f"/api/projects/{project}/worker-counts")).json()["data"] == {}
    assert (await c.get(f"/api/projects/{uuid.uuid4()}/active-sessions")).status_code == 404


async def test_overviews(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    project = (await create(sf, w, 1, "P"))["uuid"]
    idea = (await mk(sf, w, project, "Used"))["uuid"]
    free = (await mk(sf, w, project, "Free"))["uuid"]
    used_by = await proposal(sf, w, project, "pending", [idea])
    task = _task(w, project, "T")
    async with sf() as s, s.begin():
        s.add(task)
    c, _ = await _client(sf, UserAuthContext(company_uuid=w.c, actor_uuid=w.u[1]))
    assert (
        await c.post("/api/comments", json={"targetType": "idea", "targetUuid": idea, "content": "hi"})
    ).status_code == 200

    got = (await c.get(f"/api/projects/{project}/ideas/overview")).json()["data"]
    assert {i["uuid"]: i["commentCount"] for i in got["ideas"]} == {idea: 1, free: 0}
    assert got["usedIdeaUuids"] == [idea] and got["ideaProposalMap"] == {idea: used_by}
    assert [p["uuid"] for p in (await c.get(f"/api/projects/{project}/proposals/overview")).json()["data"]] == [used_by]
    assert [t["uuid"] for t in (await c.get(f"/api/projects/{project}/tasks/overview")).json()["data"]] == [task.uuid]
    assert (await c.get(f"/api/projects/{uuid.uuid4()}/tasks/overview")).status_code == 404


async def test_idea_with_status_adds_derived_status(session_factory: SF) -> None:
    from app.auth.context import UserAuthContext
    from tests.test_ideas import mk
    from tests.test_notifications import _client

    sf = session_factory
    w = await _world(sf)
    project = (await create(sf, w, 1, "P"))["uuid"]
    idea = (await mk(sf, w, project, "Idea"))["uuid"]
    c, _ = await _client(sf, UserAuthContext(company_uuid=w.c, actor_uuid=w.u[1]))
    got = await c.get(f"/api/ideas/{idea}/with-status")
    assert got.status_code == 200, got.text
    assert {"derivedStatus", "badgeHint", "children"} <= got.json()["data"].keys()
    assert (await c.get("/api/ideas/00000000-0000-4000-8000-000000000000/with-status")).status_code == 404


async def test_entity_access_resolves_project_and_hides_foreign(session_factory: SF) -> None:
    from tests.test_ideas import mk
    from tests.test_notifications import _client

    sf = session_factory
    w = await _world(sf)
    project = (await create(sf, w, 1, "P"))["uuid"]
    idea = (await mk(sf, w, project, "Idea"))["uuid"]
    c, _ = await _client(sf, UserAuthContext(company_uuid=w.c, actor_uuid=w.u[1]))
    got = await c.get(f"/api/entity-access/idea/{idea}")
    assert got.status_code == 200 and got.json()["data"]["projectUuid"] == project
    assert (await c.get(f"/api/entity-access/idea/{uuid.uuid4()}")).status_code == 404
    assert (await c.get(f"/api/entity-access/bogus/{idea}")).status_code == 422


async def test_assigned_to_me_and_documents_overview(session_factory: SF) -> None:
    from tests.test_notifications import _client

    sf = session_factory
    w = await _world(sf)
    project = (await create(sf, w, 1, "P"))["uuid"]
    mine = (await mk(sf, w, project, "mine"))["uuid"]
    await mk(sf, w, project, "other")
    c, _ = await _client(sf, UserAuthContext(company_uuid=w.c, actor_uuid=w.u[1]))
    assert (await c.post(f"/api/ideas/{mine}/assign-user", json={"userUuid": w.u[1]})).status_code == 200
    got = await c.get(f"/api/projects/{project}/ideas/assigned-to-me")
    assert [i["uuid"] for i in got.json()["data"]] == [mine]
    docs = await c.get(f"/api/projects/{project}/documents/overview")
    assert docs.status_code == 200 and docs.json()["data"] == []


async def test_activity_feed_has_actor_names(session_factory: SF) -> None:
    from tests.test_notifications import _client

    sf = session_factory
    w = await _world(sf)
    project = (await create(sf, w, 1, "P"))["uuid"]
    idea = (await mk(sf, w, project, "Idea"))["uuid"]
    c, _ = await _client(sf, UserAuthContext(company_uuid=w.c, actor_uuid=w.u[1]))
    assert (await c.post(f"/api/ideas/{idea}/assign-user", json={"userUuid": w.u[1]})).status_code == 200
    feed = await c.get(f"/api/projects/{project}/activity/feed")
    assert feed.status_code == 200, feed.text
    rows = feed.json()["data"]
    assert rows and {"actorName", "actorType", "createdAt"} <= rows[0].keys()
