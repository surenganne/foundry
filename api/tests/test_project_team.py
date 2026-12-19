"""Project agent team: save / read / freeze / delete, ownership, eligibility and validation."""

import uuid
from typing import Any

import pytest
from sqlalchemy import select, update

from app.auth.context import UserAuthContext
from app.config import get_settings
from app.models.schema import Activity, Agent, Idea
from app.services import agent_teams
from tests.test_ideas import mk
from tests.test_notifications import _client
from tests.test_project_groups import SF, _world
from tests.test_projects import create


async def _agent(sf: SF, w: Any, owner: str, name: str, roles: list[str]) -> str:
    a = str(uuid.uuid4())
    async with sf() as s, s.begin():
        s.add(Agent(uuid=a, companyUuid=w.c, name=name, ownerUuid=owner, roles=roles, permissions=[]))
    return a


async def test_project_team_lifecycle(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    project = (await create(sf, w, 1, "P"))["uuid"]
    dev = await _agent(sf, w, w.u[1], "Dev", ["developer_agent"])
    reviewer = await _agent(sf, w, w.u[1], "Rev", ["developer_agent"])
    foreign = await _agent(sf, w, w.u[2], "Theirs", ["developer_agent"])
    async with sf() as s:
        tmpl = await agent_teams.create_team(
            s, (w.c, w.u[1]), {"name": "Template", "members": [{"role": "development", "agentUuid": dev}]}
        )
    c, _ = await _client(sf, UserAuthContext(company_uuid=w.c, actor_uuid=w.u[1]))
    url = f"/api/projects/{project}/team"
    async with c:
        assert (await c.get(url)).json()["data"] == {"team": None}

        bad = await c.put(url, json={"templateUuid": tmpl["uuid"], "extra": 1})
        assert bad.status_code == 422 and bad.json()["error"]["message"] == "Invalid project team"
        assert (await c.put(url, json={"overrides": {}})).status_code == 422  # templateUuid is required
        assert (await c.put(url, content=b"nope")).status_code == 422
        stolen = await c.put(url, json={"templateUuid": tmpl["uuid"], "overrides": {"review": [foreign]}})
        assert stolen.status_code == 422 and stolen.json()["error"]["message"] == "Invalid team members"
        ghost = await c.put(url, json={"templateUuid": str(uuid.uuid4()), "overrides": {}})
        assert ghost.status_code == 404 and ghost.json()["error"]["message"] == "Template not found"
        assert (await c.put(url, json={"templateUuid": None, "overrides": {}})).json()["error"]["message"] == (
            "Choose a template"
        )

        first = (await c.put(url, json={"templateUuid": tmpl["uuid"], "overrides": {"review": [reviewer]}})).json()[
            "data"
        ]
        team = first["team"]
        assert team["revision"] == 1 and team["frozen"] is False and team["templateName"] == "Template"
        assert [m["agentUuid"] for m in team["roles"]["development"]] == [dev]
        assert [m["agentUuid"] for m in team["roles"]["review"]] == [reviewer]
        assert (
            team["roles"]["development"][0]["eligible"] is True and team["roles"]["development"][0]["online"] is False
        )
        assert team["myRoles"] == [] and team["handoffWarning"] is None

        again = (await c.put(url, json={"templateUuid": tmpl["uuid"], "overrides": {}})).json()["data"]["team"]
        assert again["revision"] == 2 and again["roles"]["review"] == []

        # Deleting the template freezes the team (agent_teams.delete_team); the snapshot keeps the roster.
        async with sf() as s:
            await agent_teams.delete_team(s, (w.c, w.u[1]), tmpl["uuid"])
        frozen = (await c.get(url)).json()["data"]["team"]
        assert frozen["frozen"] is True and frozen["templateUuid"] is None
        assert [m["agentUuid"] for m in frozen["roles"]["development"]] == [dev]
        as_lead = {"templateUuid": None, "overrides": {"lead": [reviewer]}}
        refused = await c.put(url, json=as_lead)
        assert refused.status_code == 422 and refused.json()["error"]["message"].startswith("Member is not eligible")
        details = refused.json()["error"]["details"]
        assert details["role"] == "lead" and "idea:admin" in details["missingPermissions"]
        as_review = {"templateUuid": None, "overrides": {"review": [reviewer]}}
        edit = (await c.put(url, json=as_review)).json()["data"]["team"]
        assert edit["revision"] == 4  # save, save, freeze on template delete, save
        assert [m["agentUuid"] for m in edit["roles"]["review"]] == [reviewer]

        # Another user has project access but their own (empty) team view.
        c2, _ = await _client(sf, UserAuthContext(company_uuid=w.c, actor_uuid=w.u[2]))
        async with c2:
            assert (await c2.get(url)).json()["data"] == {"team": None}
        assert (await c.delete(url)).json()["data"] == {"deleted": True}
        assert (await c.get(url)).json()["data"] == {"team": None}


async def test_handoff_preview_confirm(session_factory: SF, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NEXTAUTH_SECRET", "throwaway-test-secret-0123456789")  # synthetic, signs the preview token
    get_settings.cache_clear()
    try:
        await _handoff(session_factory)
    finally:
        get_settings.cache_clear()


async def _handoff(sf: SF) -> None:
    w = await _world(sf)
    project = (await create(sf, w, 1, "P"))["uuid"]
    lead = await _agent(sf, w, w.u[1], "Lead", ["admin_agent"])
    async with sf() as s:
        tmpl = await agent_teams.create_team(
            s, (w.c, w.u[1]), {"name": "T", "members": [{"role": "lead", "agentUuid": lead}]}
        )
    mine = (await mk(sf, w, project, "Mine"))["uuid"]
    theirs = (await mk(sf, w, project, "Theirs"))["uuid"]
    async with sf() as s, s.begin():
        await s.execute(update(Idea).where(Idea.uuid == mine).values(assigneeType="user", assigneeUuid=w.u[1]))
        await s.execute(update(Idea).where(Idea.uuid == theirs).values(assigneeType="user", assigneeUuid=w.u[2]))
    c, _ = await _client(sf, UserAuthContext(company_uuid=w.c, actor_uuid=w.u[1]))
    team_url, url = f"/api/projects/{project}/team", f"/api/projects/{project}/team/handoff"
    async with c:
        no_team = await c.post(url, json={"leadAgentUuid": lead, "preview": True})
        assert no_team.status_code == 404 and no_team.json()["error"]["message"] == "Project team not found"
        assert (await c.put(team_url, json={"templateUuid": tmpl["uuid"], "overrides": {}})).status_code == 200

        assert (await c.post(url, json={"leadAgentUuid": lead})).status_code == 422
        assert (await c.post(url, content=b"x")).json()["error"]["message"] == "Invalid JSON body"
        wrong = await c.post(url, json={"leadAgentUuid": str(uuid.uuid4()), "preview": True})
        assert wrong.status_code == 409

        preview = (await c.post(url, json={"leadAgentUuid": lead, "preview": True})).json()["data"]
        assert preview["count"] == 1 and preview["candidates"][0]["uuid"] == mine
        assert preview["candidates"][0]["derivedStatus"] == "todo"
        token = preview["confirmationToken"]

        tampered = await c.post(
            url, json={"leadAgentUuid": lead, "confirmationToken": token[:-1] + ("1" if token[-1] == "0" else "0")}
        )  # always differs from the real token
        assert tampered.status_code == 409
        done = await c.post(url, json={"leadAgentUuid": lead, "confirmationToken": token})
        assert done.json()["data"]["changedCount"] == 1
        async with sf() as s:
            row = (await s.execute(select(Idea).where(Idea.uuid == mine))).scalar_one()
            assert (row.assigneeType, row.assigneeUuid, row.status) == ("agent", lead, "elaborating")
            other = (await s.execute(select(Idea.assigneeUuid).where(Idea.uuid == theirs))).scalar_one()
            assert other == w.u[2]
            kinds = (await s.execute(select(Activity.action).where(Activity.targetUuid == mine))).scalars().all()
            assert "assigned" in kinds
        replay = await c.post(url, json={"leadAgentUuid": lead, "confirmationToken": token})
        assert replay.status_code == 409  # the team revision moved on, so the preview is stale
        assert (await c.get(team_url)).json()["data"]["team"]["revision"] == 2
