"""Research request routes (app/api/research.py, app/services/research.py). Replaces research-actions.ts.
Data is synthetic."""

import uuid
from typing import Any

from sqlalchemy import select

from app.auth.context import UserAuthContext
from app.models.hooks import utcnow_ms
from app.models.schema import Agent, DaemonConnection, DaemonSessionTurn, Idea, Notification
from tests.test_idea_team import _agent
from tests.test_ideas import mk
from tests.test_notifications import _client
from tests.test_project_groups import SF, _world
from tests.test_projects import create


async def _assign(sf: SF, w: Any, idea: str, owner: str, *, online: bool) -> str:
    agent = str(uuid.uuid4())
    now = utcnow_ms()
    async with sf() as s, s.begin():
        s.add(Agent(uuid=agent, companyUuid=w.c, name="Bot", ownerUuid=owner, roles=["admin_agent"], permissions=[]))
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


async def test_research_eligibility_and_dispatch(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    project = (await create(sf, w, 1, "P"))["uuid"]
    idea = (await mk(sf, w, project, "Idea"))["uuid"]
    c, _ = await _client(sf, UserAuthContext(company_uuid=w.c, actor_uuid=w.u[1]))

    assert (await c.get(f"/api/ideas/{idea}/research-eligibility")).json()["data"] == {"eligible": True}
    gone = await c.get(f"/api/ideas/{uuid.uuid4()}/research-eligibility")
    assert gone.json()["data"] == {"eligible": False, "reason": "idea_not_found"}

    unassigned = await c.post(f"/api/ideas/{idea}/research")
    assert unassigned.status_code == 409 and unassigned.json()["error"]["details"]["errorCode"] == "assignment_required"
    assert (await c.post(f"/api/ideas/{idea}/research", json={"selection": {}})).status_code == 422

    await _assign(sf, w, idea, w.u[1], online=False)
    offline = await c.post(f"/api/ideas/{idea}/research")
    assert offline.status_code == 409 and offline.json()["error"]["details"]["errorCode"] == "agent_offline"

    other = (await mk(sf, w, project, "Other"))["uuid"]
    await _assign(sf, w, other, w.u[2], online=True)  # someone else's agent
    denied = await c.post(f"/api/ideas/{other}/research")
    assert denied.status_code == 403 and denied.json()["error"]["details"]["errorCode"] == "permission_denied"

    mine = (await mk(sf, w, project, "Mine"))["uuid"]
    agent = await _assign(sf, w, mine, w.u[1], online=True)
    ok = await c.post(f"/api/ideas/{mine}/research")
    assert ok.status_code == 200, ok.text
    data = ok.json()["data"]
    assert data["agentUuid"] == agent
    async with sf() as s:
        turn = (
            await s.execute(select(DaemonSessionTurn).where(DaemonSessionTurn.sessionUuid == data["sessionUuid"]))
        ).scalar_one()
        assert (turn.trigger, turn.status, turn.uuid) == ("research_requested", "pending", data["turnUuid"])
        assert turn.operationPayload == {"version": 1, "kind": "research", "ideaUuid": mine}
        note = (await s.execute(select(Notification).where(Notification.entityUuid == mine))).scalar_one()
        assert (note.action, note.recipientUuid) == ("research_requested", agent)

    agent_client, _ = await _client(sf, await _agent(sf, w, w.u[1], "Caller"))
    assert (await agent_client.post(f"/api/ideas/{mine}/research")).status_code == 403  # humans only
    assert (await agent_client.get(f"/api/ideas/{mine}/research-eligibility")).json()["data"][
        "reason"
    ] == "unauthorized"
