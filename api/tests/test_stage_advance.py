"""Human stage-advance routes (verify-elaboration, start-development, request-yolo). Modules under test:
app/services/stage_advance.py, the three routes in app/api/ideas.py. Data is synthetic."""

import uuid
from typing import Any

from sqlalchemy import select

from app.auth.context import AgentAuthContext, UserAuthContext
from app.models.hooks import utcnow_ms
from app.models.schema import Activity, Agent, DaemonConnection, ElaborationRound, Idea, Proposal
from tests.test_ideas import mk
from tests.test_notifications import _client
from tests.test_project_groups import SF, _world
from tests.test_projects import create
from tests.test_tasks import _task


async def _setup(sf: SF) -> tuple[Any, str, str, UserAuthContext]:
    w = await _world(sf)
    project = (await create(sf, w, 1, "P"))["uuid"]
    idea = (await mk(sf, w, project, "Idea"))["uuid"]
    return w, project, idea, UserAuthContext(company_uuid=w.c, actor_uuid=w.u[1])


async def _acts(sf: SF, idea: str) -> list[str]:
    async with sf() as s:
        rows = await s.execute(select(Activity.action).where(Activity.targetUuid == idea).order_by(Activity.id))
        return list(rows.scalars())


async def _assign_agent(sf: SF, w: Any, idea: str, *, online: bool) -> str:
    agent = str(uuid.uuid4())
    now = utcnow_ms()
    async with sf() as s, s.begin():
        s.add(Agent(uuid=agent, companyUuid=w.c, name="Bot", ownerUuid=w.u[1], roles=[], permissions=[]))
        if online:
            s.add(
                DaemonConnection(
                    uuid=str(uuid.uuid4()), companyUuid=w.c, agentUuid=agent, clientType="claude",
                    host="h", cwd="/w", connectedAt=now, lastSeenAt=now,
                )
            )  # fmt: skip
        row = (await s.execute(select(Idea).where(Idea.uuid == idea))).scalar_one()
        row.assigneeType, row.assigneeUuid = "agent", agent
    return agent


def _proposal(w: Any, project: str, idea: str, proposal: str) -> Proposal:
    return Proposal(
        uuid=proposal, title="Prop", inputType="idea", status="approved", companyUuid=w.c,
        createdByUuid=w.u[1], inputUuids=[idea], projectUuid=project, updatedAt=utcnow_ms(),
    )  # fmt: skip


async def test_verify_elaboration(session_factory: SF) -> None:
    sf = session_factory
    w, _, idea, auth = await _setup(sf)
    client, _ = await _client(sf, auth)
    url = f"/api/ideas/{idea}/verify-elaboration"

    r = await client.post(url)
    assert r.status_code == 409 and r.json()["error"]["details"]["errorCode"] == "no_rounds"

    round_ = ElaborationRound(
        uuid=str(uuid.uuid4()), companyUuid=w.c, ideaUuid=idea, roundNumber=1, status="pending_answers",
        createdByType="user", createdByUuid=w.u[1], updatedAt=utcnow_ms(),
    )  # fmt: skip
    async with sf() as s, s.begin():
        s.add(round_)
    r = await client.post(url)
    assert r.status_code == 409 and r.json()["error"]["details"]["errorCode"] == "pending_answers"

    async with sf() as s, s.begin():
        row = (await s.execute(select(ElaborationRound).where(ElaborationRound.ideaUuid == idea))).scalar_one()
        row.status = "validated"
    r = await client.post(url)
    assert r.status_code == 200, r.text
    async with sf() as s:
        idea_row = (await s.execute(select(Idea).where(Idea.uuid == idea))).scalar_one()
        assert (idea_row.status, idea_row.elaborationStatus) == ("elaborated", "resolved")
    assert "elaboration_verified" in await _acts(sf, idea)


async def test_agent_actor_and_unknown_idea_are_rejected(session_factory: SF) -> None:
    sf = session_factory
    w, _, idea, auth = await _setup(sf)
    agent = AgentAuthContext(company_uuid=w.c, actor_uuid=str(uuid.uuid4()), agent_name="Bot")
    client, who = await _client(sf, agent)
    assert (await client.post(f"/api/ideas/{idea}/request-yolo")).status_code == 403
    who["auth"] = auth
    assert (await client.post(f"/api/ideas/{uuid.uuid4()}/request-yolo")).status_code == 404


async def test_start_development_gates(session_factory: SF) -> None:
    sf = session_factory
    w, project, idea, auth = await _setup(sf)
    client, _ = await _client(sf, auth)
    url = f"/api/ideas/{idea}/start-development"

    r = await client.post(url)  # unassigned: not an agent
    assert r.status_code == 409 and r.json()["error"]["details"]["errorCode"] == "assignee_not_agent"

    await _assign_agent(sf, w, idea, online=False)
    r = await client.post(url)
    assert r.json()["error"]["details"]["errorCode"] == "no_approved_proposal"

    proposal = str(uuid.uuid4())
    async with sf() as s, s.begin():
        s.add(_proposal(w, project, idea, proposal))
        s.add(_task(w, project, "done one", proposalUuid=proposal, status="done"))
    r = await client.post(url)
    assert r.json()["error"]["details"]["errorCode"] == "no_unfinished_tasks"

    async with sf() as s, s.begin():
        s.add(_task(w, project, "open one", proposalUuid=proposal))
    r = await client.post(url)  # agent has no online daemon connection
    assert r.status_code == 409 and r.json()["error"]["details"]["errorCode"] == "agent_offline"
    assert "start_development" not in await _acts(sf, idea)


async def test_start_development_and_yolo_with_online_agent(session_factory: SF) -> None:
    sf = session_factory
    w, project, idea, auth = await _setup(sf)
    await _assign_agent(sf, w, idea, online=True)
    proposal = str(uuid.uuid4())
    async with sf() as s, s.begin():
        s.add(_proposal(w, project, idea, proposal))
        s.add(_task(w, project, "open one", proposalUuid=proposal))
    client, _ = await _client(sf, auth)

    r = await client.post(f"/api/ideas/{idea}/start-development")
    assert r.status_code == 200, r.text
    assert r.json()["data"] == {"started": True}
    r = await client.post(f"/api/ideas/{idea}/request-yolo")
    assert r.status_code == 200 and r.json()["data"] == {"requested": True}
    acts = await _acts(sf, idea)
    assert "start_development" in acts and "yolo_requested" in acts
