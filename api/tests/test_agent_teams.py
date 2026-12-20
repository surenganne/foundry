"""Agent teams: eligibility, validation, ownership scoping, preset creation, template detach on delete."""

import uuid
from typing import Any

import httpx
from sqlalchemy import select

from app.auth.context import AgentAuthContext, UserAuthContext
from app.auth.dependencies import get_session, require_auth
from app.models.schema import Agent, AgentTeam, AgentTeamMember, ProjectAgentTeam
from tests.conftest import make_app
from tests.test_project_groups import SF, _world


async def _client(sf: SF, auth: Any) -> tuple[httpx.AsyncClient, dict[str, Any]]:
    app = make_app()

    async def _session() -> Any:
        async with sf() as s:
            yield s

    who: dict[str, Any] = {"auth": auth}
    app.dependency_overrides[get_session] = _session
    app.dependency_overrides[require_auth] = lambda: who["auth"]
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t"), who


async def test_team_lifecycle_and_scoping(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    admin, dev, foreign = (str(uuid.uuid4()) for _ in range(3))
    async with sf() as s, s.begin():
        s.add(Agent(uuid=admin, companyUuid=w.c, name="Boss", ownerUuid=w.u[1], roles=["admin_agent"], permissions=[]))
        s.add(Agent(uuid=dev, companyUuid=w.c, name="Dev", ownerUuid=w.u[1], roles=["developer_agent"], permissions=[]))
        s.add(Agent(uuid=foreign, companyUuid=w.c, name="Theirs", ownerUuid=w.u[2], roles=["admin_agent"]))
    c, who = await _client(sf, UserAuthContext(company_uuid=w.c, actor_uuid=w.u[1]))
    async with c:
        cands = (await c.get("/api/agent-teams/candidates")).json()["data"]
        assert [x["name"] for x in cands] == ["Boss", "Dev"]  # the other owner's agent is invisible

        bad_role = await c.post(
            "/api/agent-teams", json={"name": "T", "members": [{"role": "lead", "agentUuid": dev.upper()}]}
        )
        err = bad_role.json()["error"]
        assert bad_role.status_code == 422 and err["message"] == "Members lack required permissions"
        missing = err["details"]["members"][0]["missingPermissions"]
        assert "idea:admin" in missing and "task:admin" in missing
        foreign_member = {"name": "T", "members": [{"role": "lead", "agentUuid": foreign}]}
        assert (await c.post("/api/agent-teams", json=foreign_member)).json()["error"]["message"] == (
            "Invalid team members"
        )
        assert (await c.post("/api/agent-teams", json={"name": "  ", "x": 1})).status_code == 422
        assert (await c.post("/api/agent-teams", content=b"{nope")).json()["error"]["message"] == "Invalid JSON body"
        dup = [{"role": "review", "agentUuid": dev}] * 2
        assert (await c.post("/api/agent-teams", json={"name": "T", "members": dup})).status_code == 422

        roster = [{"role": "lead", "agentUuid": admin}, {"role": "development", "agentUuid": dev}]
        made = await c.post("/api/agent-teams", json={"name": " Squad ", "members": roster})
        team = made.json()["data"]
        assert made.status_code == 200 and team["name"] == "Squad" and team["description"] == ""
        assert [(m["role"], m["agentName"], m["eligible"]) for m in team["members"]] == [
            ("development", "Dev", True),
            ("lead", "Boss", True),
        ]
        assert [t["uuid"] for t in (await c.get("/api/agent-teams")).json()["data"]] == [team["uuid"]]

        # a project that follows the team keeps its roster as a frozen snapshot after the team is deleted
        async with sf() as s, s.begin():
            s.add(
                ProjectAgentTeam(
                    companyUuid=w.c,
                    projectUuid=str(uuid.uuid4()),
                    ownerUuid=w.u[1],
                    templateUuid=team["uuid"],
                    templateName="Squad",
                    overrides={"review": [dev]},
                    snapshot={},
                )
            )

        assert (await c.patch(f"/api/agent-teams/{team['uuid']}", json={})).status_code == 422
        patch = {"description": "d", "members": [{"role": "review", "agentUuid": dev}]}
        upd = await c.patch(f"/api/agent-teams/{team['uuid']}", json=patch)
        assert upd.status_code == 200 and upd.json()["data"]["description"] == "d"
        assert [m["role"] for m in upd.json()["data"]["members"]] == ["review"]

        who["auth"] = UserAuthContext(company_uuid=w.c, actor_uuid=w.u[2])
        assert (await c.get(f"/api/agent-teams/{team['uuid']}")).status_code == 404
        assert (await c.patch(f"/api/agent-teams/{team['uuid']}", content=b"{")).status_code == 404  # 404 before body
        who["auth"] = AgentAuthContext(
            company_uuid=w.c, actor_uuid=admin, agent_name="Boss", permissions=[], owner_uuid=w.u[1]
        )
        assert (await c.get("/api/agent-teams")).status_code == 403

        who["auth"] = UserAuthContext(company_uuid=w.c, actor_uuid=w.u[1])
        assert (await c.patch(f"/api/agent-teams/{team['uuid']}", content=b"{")).status_code == 422
        assert (await c.delete(f"/api/agent-teams/{team['uuid']}")).json()["data"] == {"deleted": True}
        assert (await c.delete(f"/api/agent-teams/{team['uuid']}")).status_code == 404
    async with sf() as s:
        cfg = (await s.execute(select(ProjectAgentTeam).where(ProjectAgentTeam.ownerUuid == w.u[1]))).scalar_one()
        assert cfg.templateUuid is None and cfg.revision == 2
        assert cfg.snapshot == {"product": [], "development": [], "review": [dev], "lead": []}
        left = (await s.execute(select(AgentTeamMember).where(AgentTeamMember.teamUuid == team["uuid"]))).all()
        assert left == [] and (await s.get(AgentTeam, team["uuid"])) is None


async def test_preset_creates_agents_and_team(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    c, _ = await _client(sf, UserAuthContext(company_uuid=w.c, actor_uuid=w.u[1]))
    async with c:
        assert (await c.post("/api/agent-teams/presets", json={"presetId": "nope"})).status_code == 404
        assert (await c.post("/api/agent-teams/presets", json={})).status_code == 422
        out = await c.post("/api/agent-teams/presets", json={"presetId": "ecc-enterprise"})
    data = out.json()["data"]
    assert out.status_code == 200 and len(data["createdAgents"]) == 5 and len(data["team"]["members"]) == 5
    assert all(m["eligible"] for m in data["team"]["members"])
    async with sf() as s:
        rows = (await s.execute(select(Agent).where(Agent.ownerUuid == w.u[1]))).scalars().all()
        assert len(rows) == 5 and {a.name for a in rows} >= {"Principal Architect", "Code Quality Reviewer"}
