"""Idea Team routing through the MCP tools: managed-state resolution, product delegation, role recommendation.
Modules under test: app/services/idea_team.py (+ the MCP handlers). Existing coverage: only the unmanaged context in
tests/test_mcp_tools.py. Data is synthetic (random uuids, example names)."""

import uuid
from typing import Any

from sqlalchemy import select

from app.auth.context import AgentAuthContext, UserAuthContext
from app.auth.permissions import ALL_PERMISSIONS
from app.models.hooks import utcnow_ms
from app.models.schema import Activity, Agent, Idea
from app.services import agent_teams
from tests.test_ideas import mk
from tests.test_mcp_tools import call
from tests.test_notifications import _client
from tests.test_project_groups import SF, _world
from tests.test_projects import create


async def _agent(sf: SF, w: Any, owner: str, name: str) -> AgentAuthContext:
    async with sf() as s, s.begin():
        row = Agent(companyUuid=w.c, name=name, roles=["admin_agent"], ownerUuid=owner)
        s.add(row)
        await s.flush()
        return AgentAuthContext(w.c, row.uuid, name, ["admin_agent"], list(ALL_PERMISSIONS), owner)


async def test_managed_team_delegate_and_recommend(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    project = (await create(sf, w, 1, "P"))["uuid"]
    boss, prod = await _agent(sf, w, w.u[1], "Boss"), await _agent(sf, w, w.u[1], "Prod")
    outsider = await _agent(sf, w, w.u[2], "Outsider")
    idea = (await mk(sf, w, project, "Idea"))["uuid"]

    async with sf() as s:
        tmpl = await agent_teams.create_team(
            s, (w.c, w.u[1]),
            {"name": "T", "members": [{"role": "product", "agentUuid": prod.actor_uuid},
                                      {"role": "review", "agentUuid": prod.actor_uuid}]},
        )  # fmt: skip
    client, _ = await _client(sf, UserAuthContext(company_uuid=w.c, actor_uuid=w.u[1]))
    put = await client.put(f"/api/projects/{project}/team", json={"templateUuid": tmpl["uuid"], "overrides": {}})
    assert put.status_code == 200, put.text

    # Unassigned idea: manual routing, no delegation.
    rec, err = await call(sf, boss, "foundry_recommend_team_agent", ideaUuid=idea, role="product")
    assert not err and rec["decision"] == "manual"
    text, err = await call(sf, boss, "foundry_delegate_team_product", ideaUuid=idea, agentUuid=prod.actor_uuid)
    assert err and "not Team-managed" in text

    # Owner assigns the idea to the orchestrator after the team was bound: now managed.
    async with sf() as s, s.begin():
        row = (await s.execute(select(Idea).where(Idea.uuid == idea))).scalar_one()
        row.assigneeType, row.assigneeUuid = "agent", boss.actor_uuid
        row.assignedByType, row.assignedByUuid, row.assignedAt = "user", w.u[1], utcnow_ms()
    ctx, err = await call(sf, boss, "foundry_get_idea_team_context", ideaUuid=idea)
    assert not err and ctx["state"] == "active" and ctx["managed"] is True, ctx

    # Refusals: self delegation, non-member, foreign owner (cannot even read), both task and proposal.
    text, err = await call(sf, boss, "foundry_delegate_team_product", ideaUuid=idea, agentUuid=boss.actor_uuid)
    assert err and "orchestrator does product work itself" in text
    text, err = await call(sf, boss, "foundry_delegate_team_product", ideaUuid=idea, agentUuid=str(uuid.uuid4()))
    assert err and "eligible product member" in text
    _, err = await call(sf, outsider, "foundry_recommend_team_agent", ideaUuid=idea, role="product")
    assert err
    _, err = await call(
        sf, boss, "foundry_recommend_team_agent", ideaUuid=idea, role="product",
        taskUuid=str(uuid.uuid4()), proposalUuid=str(uuid.uuid4()),
    )  # fmt: skip
    assert err

    # Delegation records one activity + comment and is idempotent.
    for _ in range(2):
        ctx, err = await call(sf, boss, "foundry_delegate_team_product", ideaUuid=idea, agentUuid=prod.actor_uuid)
        assert not err, ctx
    async with sf() as s:
        n = (
            (
                await s.execute(
                    select(Activity).where(Activity.targetUuid == idea, Activity.action == "product_delegated")
                )
            )
            .scalars()
            .all()
        )
    assert len(n) == 1 and n[0].value == {"agentUuid": prod.actor_uuid}

    rec, err = await call(sf, boss, "foundry_recommend_team_agent", ideaUuid=idea, role="product")
    assert not err and (rec["decision"], rec["reason"]) == ("manual", "role_offline"), rec  # delegate has no daemon


async def test_handoff_notification_wakes_orchestrator(session_factory: SF) -> None:
    from app.models.schema import Notification, Proposal
    from app.services import notification_listener as nl

    sf = session_factory
    w = await _world(sf)
    project = (await create(sf, w, 1, "P"))["uuid"]
    boss = await _agent(sf, w, w.u[1], "Boss")
    idea = (await mk(sf, w, project, "Idea"))["uuid"]
    async with sf() as s:
        tmpl = await agent_teams.create_team(s, (w.c, w.u[1]), {"name": "T", "members": []})
    client, _ = await _client(sf, UserAuthContext(company_uuid=w.c, actor_uuid=w.u[1]))
    assert (
        await client.put(f"/api/projects/{project}/team", json={"templateUuid": tmpl["uuid"], "overrides": {}})
    ).status_code == 200
    proposal = str(uuid.uuid4())
    async with sf() as s, s.begin():
        row = (await s.execute(select(Idea).where(Idea.uuid == idea))).scalar_one()
        row.assigneeType, row.assigneeUuid = "agent", boss.actor_uuid
        row.assignedByType, row.assignedByUuid, row.assignedAt = "user", w.u[1], utcnow_ms()
        s.add(
            Proposal(
                uuid=proposal, title="Prop", inputType="idea", status="pending", companyUuid=w.c,
                createdByUuid=w.u[1], inputUuids=[idea], projectUuid=project, updatedAt=utcnow_ms(),
            )
        )  # fmt: skip

    def ev(actor_type: str, actor: str) -> dict[str, Any]:
        return {
            "companyUuid": w.c, "projectUuid": project, "targetType": "proposal", "targetUuid": proposal,
            "actorType": actor_type, "actorUuid": actor, "action": "submitted", "value": None,
        }  # fmt: skip

    async def mine() -> list[Notification]:
        async with sf() as s:
            rows = await s.execute(select(Notification).where(Notification.recipientUuid == boss.actor_uuid))
            return list(rows.scalars())

    async with sf() as s:  # the orchestrator's own submission does not wake itself
        await nl.handle_activity(s, ev("agent", boss.actor_uuid))
    assert await mine() == []
    async with sf() as s:
        await nl.handle_activity(s, ev("user", w.u[1]))
    got = await mine()
    assert len(got) == 1 and got[0].action == "mentioned"
    assert "Idea Team handoff" in got[0].message and f"proposalUuid:'{proposal}'" in got[0].message
    assert idea in got[0].message


async def test_request_review_dispatches_a_wake_to_an_online_reviewer(session_factory: SF) -> None:
    from app.models.schema import DaemonConnection, DaemonSessionTurn

    sf = session_factory
    w = await _world(sf)
    project = (await create(sf, w, 1, "P"))["uuid"]
    boss, reviewer = await _agent(sf, w, w.u[1], "Boss"), await _agent(sf, w, w.u[1], "Reviewer")
    idea = (await mk(sf, w, project, "Idea"))["uuid"]
    now = utcnow_ms()
    async with sf() as s, s.begin():
        row = (await s.execute(select(Idea).where(Idea.uuid == idea))).scalar_one()
        row.assigneeType, row.assigneeUuid = "agent", boss.actor_uuid
        s.add(
            DaemonConnection(
                uuid=str(uuid.uuid4()), companyUuid=w.c, agentUuid=reviewer.actor_uuid, clientType="claude",
                host="h", cwd="/w", connectedAt=now, lastSeenAt=now,
            )
        )  # fmt: skip
    args = {"targetType": "idea", "targetUuid": idea, "round": 1, "reviewerUuid": reviewer.actor_uuid}
    out, err = await call(sf, boss, "foundry_request_review", **args)
    assert not err, out
    assert out["sessionId"] == f"review:idea:{idea}" and out["turnUuid"]
    async with sf() as s:
        turn = (
            await s.execute(select(DaemonSessionTurn).where(DaemonSessionTurn.uuid == out["turnUuid"]))
        ).scalar_one()
        acts = (
            (
                await s.execute(
                    select(Activity.action).where(Activity.targetUuid == idea, Activity.actorUuid == boss.actor_uuid)
                )
            )
            .scalars()
            .all()
        )
    assert turn.status == "pending" and "review_requested" in acts


async def test_mcp_calls_emit_presence_for_authorized_resources(session_factory: SF) -> None:
    from app.core.event_bus import event_bus

    sf = session_factory
    w = await _world(sf)
    project = (await create(sf, w, 1, "P"))["uuid"]
    boss = await _agent(sf, w, w.u[1], "Boss")
    idea = (await mk(sf, w, project, "Idea"))["uuid"]
    seen: list[dict[str, Any]] = []
    off = event_bus.on("presence", seen.append)
    try:
        _, err = await call(sf, boss, "foundry_get_idea", ideaUuid=idea)
        assert not err
        _, err = await call(sf, boss, "foundry_get_idea", ideaUuid=str(uuid.uuid4()))  # unauthorized: no presence
        assert err
    finally:
        off()
    mine = [e for e in seen if e["entityUuid"] == idea]
    assert len(mine) == 1
    assert mine[0] | {"timestamp": 0} == {
        "companyUuid": w.c, "projectUuid": project, "entityType": "idea", "entityUuid": idea,
        "agentUuid": boss.actor_uuid, "agentName": "Boss", "action": "view", "timestamp": 0,
    }  # fmt: skip
    assert len(seen) == 1
