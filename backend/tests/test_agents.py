"""Phase 5, agents: delete releases unfinished work and cascades (HTTP shape pinned by golden 68)."""

import uuid
from typing import Any

import pytest
from sqlalchemy import select

from app.models.hooks import utcnow_ms
from app.models.schema import Agent, AgentInstance, AgentSession, ApiKey, Idea, SessionTaskCheckin, Task
from app.services import agents as svc
from tests.conftest import ADMIN_URL
from tests.test_ideas import acts, mk
from tests.test_project_groups import SF, _world
from tests.test_projects import create

pytestmark = pytest.mark.skipif(not ADMIN_URL, reason="FOUNDRY_TEST_DATABASE_URL not set")


def _task(w: Any, project: str, title: str, status: str, assignee: tuple[str, str]) -> Task:
    return Task(
        uuid=str(uuid.uuid4()), title=title, companyUuid=w.c, projectUuid=project, createdByUuid=w.u[1],
        status=status, assigneeType=assignee[0], assigneeUuid=assignee[1], assignedByType="user",
        assignedByUuid=w.u[1], updatedAt=utcnow_ms(),
    )  # fmt: skip


async def test_delete_releases_unfinished_work_and_cascades(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    p = (await create(sf, w, 1, "P"))["uuid"]
    agent_uuid, other_uuid, instance_uuid, session_uuid = (str(uuid.uuid4()) for _ in range(4))
    open_idea = (await mk(sf, w, p, "Open idea"))["uuid"]
    elaborated_idea = (await mk(sf, w, p, "Elaborated"))["uuid"]
    async with sf() as s, s.begin():
        s.add_all(
            [
                Agent(uuid=agent_uuid, companyUuid=w.c, name="Doomed", ownerUuid=w.u[1]),
                Agent(uuid=other_uuid, companyUuid=w.c, name="Bystander", ownerUuid=w.u[1]),
            ]
        )
        await s.flush()
        s.add_all(
            [
                AgentInstance(
                    uuid=instance_uuid, companyUuid=w.c, agentUuid=agent_uuid, host="h", updatedAt=utcnow_ms()
                ),
                ApiKey(uuid=str(uuid.uuid4()), companyUuid=w.c, agentUuid=agent_uuid, keyHash="h", keyPrefix="fnd_x"),
                AgentSession(uuid=session_uuid, companyUuid=w.c, agentUuid=agent_uuid, name="s"),
            ]
        )
        await s.flush()
        s.add(SessionTaskCheckin(sessionUuid=session_uuid, taskUuid="t"))
    held = _task(w, p, "held", "in_progress", ("agent", agent_uuid))
    pinned = _task(w, p, "pinned", "assigned", ("agent_instance", instance_uuid))
    finished = _task(w, p, "finished", "to_verify", ("agent", agent_uuid))
    bystander = _task(w, p, "theirs", "assigned", ("agent", other_uuid))
    async with sf() as s, s.begin():
        s.add_all([held, pinned, finished, bystander])
        for idea_uuid, status in ((open_idea, "elaborating"), (elaborated_idea, "elaborated")):
            row = (await s.execute(select(Idea).where(Idea.uuid == idea_uuid))).scalar_one()
            row.status, row.assigneeType, row.assigneeUuid = status, "agent", agent_uuid
            row.elaborationStatus = "pending_answers"
            row.elaborationDepth = "1"

    async with sf() as s:
        assert await svc.delete_agent(s, w.c, str(uuid.uuid4()), w.u[1]) is False
        assert await svc.delete_agent(s, w.d, agent_uuid, w.u[1]) is False  # another company's agent is invisible
        assert await svc.delete_agent(s, w.c, agent_uuid, w.u[1]) is True

    async with sf() as s:
        rows = {t.title: t for t in (await s.execute(select(Task))).scalars()}
        assert (rows["held"].status, rows["held"].assigneeUuid, rows["held"].assignedByUuid) == ("open", None, None)
        assert (rows["pinned"].status, rows["pinned"].assigneeType) == ("open", None)
        assert (rows["finished"].status, rows["finished"].assigneeUuid) == ("to_verify", agent_uuid)  # history kept
        assert (rows["theirs"].status, rows["theirs"].assigneeUuid) == ("assigned", other_uuid)
        ideas = {i.uuid: i for i in (await s.execute(select(Idea))).scalars()}
        o, e = ideas[open_idea], ideas[elaborated_idea]
        assert (o.status, o.assigneeUuid, o.elaborationStatus, o.elaborationDepth) == ("open", None, None, None)
        assert (e.status, e.assigneeUuid, e.elaborationStatus, e.elaborationDepth) == (
            "elaborated",
            None,
            "pending_answers",
            "1",
        )
        assert (await s.execute(select(Agent).where(Agent.uuid == agent_uuid))).first() is None
        assert (await s.execute(select(Agent).where(Agent.uuid == other_uuid))).first() is not None
        for model in (ApiKey, AgentInstance, AgentSession, SessionTaskCheckin):
            assert (await s.execute(select(model))).first() is None
    assert [a for a, _ in await acts(sf, held.uuid)] == ["released"]
    assert [a for a, _ in await acts(sf, open_idea)] == ["released"]
    assert await acts(sf, finished.uuid) == []


async def test_create_key_stores_only_the_hash(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    agent_uuid = str(uuid.uuid4())
    async with sf() as s, s.begin():
        s.add(Agent(uuid=agent_uuid, companyUuid=w.c, name="Keyed", ownerUuid=w.u[1]))
    async with sf() as s:
        agent = await svc.get_agent_row(s, w.c, agent_uuid)
        assert agent is not None
        out = await svc.create_api_key(s, w.c, agent, "k", None)
        assert out["key"].startswith("fnd_") and out["prefix"].startswith("fnd_") and "..." in out["prefix"]
        row = await svc.get_api_key_row(s, w.c, out["uuid"])
        assert row is not None and row.keyHash != out["key"] and len(row.keyHash) == 64
        assert out["key"] not in repr(row.__dict__)
        await svc.revoke_api_key(s, row)
        listed, total = await svc.list_api_keys(s, w.c, 0, 20)
        assert total == 0 and listed == []


async def test_settings_page_routes(session_factory: SF) -> None:
    from app.auth.context import UserAuthContext
    from tests.test_notifications import _client

    sf = session_factory
    w = await _world(sf)
    mine, _ = await _client(sf, UserAuthContext(company_uuid=w.c, actor_uuid=w.u[1]))
    theirs, _ = await _client(sf, UserAuthContext(company_uuid=w.c, actor_uuid=w.u[2]))

    bad = await mine.post("/api/agents/with-key", json={"name": "A", "roles": ["root"]})
    assert bad.status_code == 422
    assert (
        await mine.post("/api/agents/with-key", json={"name": "A", "permissions": ["nope:nope"]})
    ).status_code == 400
    made = await mine.post("/api/agents/with-key", json={"name": " Builder ", "roles": ["pm_agent"], "persona": "calm"})
    assert made.status_code == 200, made.text
    out = made.json()["data"]
    assert out["key"].startswith("fnd_")

    listed = (await mine.get("/api/me/api-keys")).json()["data"]
    assert len(listed) == 1 and listed[0]["agentUuid"] == out["agentUuid"]
    assert (
        listed[0]["name"] == "Builder"
        and listed[0]["persona"] == "calm"
        and "proposal:write" in listed[0]["effectivePermissions"]
    )
    assert "key" not in listed[0] and out["key"] not in str(listed)
    assert (await theirs.get("/api/me/api-keys")).json()["data"] == []  # owner-filtered

    renamed = await mine.patch(
        f"/api/agents/{out['agentUuid']}", json={"name": "Renamed"}, headers={"X-Foundry-Client": "dashboard"}
    )
    assert renamed.status_code == 200
    assert (await mine.get("/api/me/api-keys")).json()["data"][0]["name"] == "Renamed"
    async with sf() as s:
        key = (await s.execute(select(ApiKey).where(ApiKey.agentUuid == out["agentUuid"]))).scalar_one()
        assert key.name == "Renamed"  # synced

    assert (await theirs.delete(f"/api/me/api-keys/{listed[0]['uuid']}")).status_code == 404  # not their agent
    assert (await mine.delete(f"/api/me/api-keys/{listed[0]['uuid']}")).status_code == 200
    assert (await mine.get("/api/me/api-keys")).json()["data"] == []
    async with sf() as s:
        assert (await s.execute(select(Agent).where(Agent.uuid == out["agentUuid"]))).scalar_one_or_none() is None
