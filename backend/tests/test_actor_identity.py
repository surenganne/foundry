"""Shared actor/assignee formatting used by ideas, tasks, proposals and documents (service level)."""

import datetime
from typing import Any

import pytest
from sqlalchemy import select

from app.auth.context import AgentAuthContext
from app.models.schema import Agent, AgentInstance, Idea
from app.services import actor_identity as ai
from tests.conftest import ADMIN_URL
from tests.test_project_groups import SF, U, _world
from tests.test_projects import create

pytestmark = pytest.mark.skipif(not ADMIN_URL, reason="FOUNDRY_TEST_DATABASE_URL not set")

AT = datetime.datetime(2025, 3, 4, 5, 6, 7, 89000)


async def _agents(sf: SF, w: Any) -> dict[str, str]:
    async with sf() as s, s.begin():
        a = Agent(name="bot", companyUuid=w.c, ownerUuid=w.u[1])
        b = Agent(name="other", companyUuid=w.c, ownerUuid=w.u[2])
        s.add_all([a, b])
        await s.flush()
        inst = AgentInstance(companyUuid=w.c, agentUuid=a.uuid, host="h1", cwd="/w")
        inst_b = AgentInstance(companyUuid=w.c, agentUuid=b.uuid, host="h2", cwd=None)
        s.add_all([inst, inst_b])
        await s.flush()
        return {"a": a.uuid, "b": b.uuid, "ia": inst.uuid, "ib": inst_b.uuid}


def agent_ctx(w: Any, ids: dict[str, str], key: str = "a", owner: int | None = 1) -> AgentAuthContext:
    return AgentAuthContext(
        company_uuid=w.c, actor_uuid=ids[key], agent_name="x", owner_uuid=w.u[owner] if owner is not None else None
    )


async def test_format_assignee_complete_variants(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    ids = await _agents(sf, w)
    async with sf() as s:
        none = await ai.format_assignee_complete(s, w.c, None, None, None, None)
        user = await ai.format_assignee_complete(s, w.c, "user", w.u[1], AT, w.u[2], "user")
        agent = await ai.format_assignee_complete(s, w.c, "agent", ids["a"], None, ids["b"], "agent")
        inst = await ai.format_assignee_complete(s, w.c, "agent_instance", ids["ia"], AT, None)
        unknown = await ai.format_assignee_complete(s, w.c, "user", w.outsider, AT, None)  # other company
    assert none is None and unknown is None
    assert user is not None and agent is not None and inst is not None
    assert user == {
        "type": "user",
        "uuid": w.u[1],
        "name": "u2@example.test",
        "avatarSeed": user["avatarSeed"],
        "assignedAt": "2025-03-04T05:06:07.089Z",
        "assignedBy": {
            "type": "user",
            "uuid": w.u[2],
            "name": "u3@example.test",
            "avatarSeed": user["assignedBy"]["avatarSeed"],
        },
    }
    assert agent == {
        "type": "agent",
        "uuid": ids["a"],
        "name": "bot",
        "assignedAt": None,
        "assignedBy": {"type": "agent", "uuid": ids["b"], "name": "other"},
    }
    assert inst["instance"] == {"agentUuid": ids["a"], "host": "h1", "cwd": "/w"} and inst["name"] == "bot"
    assert "avatarSeed" not in inst and inst["assignedBy"] is None


async def test_assigned_by_type_rules(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    ids = await _agents(sf, w)
    async with sf() as s:
        # legacy row without a type: user first, then agent
        assert (await ai.resolve_assignment_actor(s, w.c, None, ids["a"]))["type"] == "agent"  # type: ignore[index]
        assert (await ai.resolve_assignment_actor(s, w.c, None, w.u[1]))["type"] == "user"  # type: ignore[index]
        # an explicit "user" never falls through to the agent table
        assert await ai.resolve_assignment_actor(s, w.c, "user", ids["a"]) is None
        assert await ai.resolve_assignment_actor(s, w.c, "agent", w.u[1]) is None
        assert await ai.resolve_assignment_actor(s, w.c, None, None) is None
        assert await ai.resolve_assignment_actor(s, w.c, "user", w.outsider) is None


async def test_created_by_tries_user_then_agent(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    ids = await _agents(sf, w)
    async with sf() as s:
        assert (await ai.format_created_by(s, w.c, w.u[1]))["type"] == "user"  # type: ignore[index]
        assert (await ai.format_created_by(s, w.c, ids["a"]))["name"] == "bot"  # type: ignore[index]
        assert await ai.format_created_by(s, w.c, ids["a"], "user") is None
        assert await ai.format_created_by(s, w.c, "nobody") is None


async def test_ownership_arms(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    ids = await _agents(sf, w)
    me, no_owner = agent_ctx(w, ids), agent_ctx(w, ids, owner=None)
    async with sf() as s:
        owned = ai.is_assignment_owned_by_actor
        assert await owned(s, me, "agent", ids["a"]) and not await owned(s, me, "agent", ids["b"])
        assert await owned(s, me, "agent_instance", ids["ia"]) and not await owned(s, me, "agent_instance", ids["ib"])
        assert await owned(s, me, "user", w.u[1]) and not await owned(s, me, "user", w.u[2])  # owner-as-assignee
        assert not await owned(s, no_owner, "user", w.u[1])
        assert not await owned(s, me, "agent_instance", "gone") and not await owned(s, me, None, None)
        assert not await owned(s, me, "team", ids["a"])
        assert await ai.resolve_assignee_agent_uuid(s, w.d, "agent_instance", ids["ia"]) is None  # company scoped
        assert await ai.resolve_assignee_agent_uuid(s, w.c, "user", w.u[1]) is None
        assert not await owned(s, U(w, 1), "user", w.u[1])  # a user context has no owner


async def test_assignee_match_selects_owned_rows(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    ids = await _agents(sf, w)
    p = (await create(sf, w, 1, "P"))["uuid"]
    rows = [
        ("agent", ids["a"]),
        ("agent", ids["b"]),
        ("agent_instance", ids["ia"]),
        ("agent_instance", ids["ib"]),
        ("user", w.u[1]),
        ("user", w.u[2]),
        (None, None),
    ]
    async with sf() as s, s.begin():
        for i, (t, u) in enumerate(rows):
            s.add(
                Idea(
                    companyUuid=w.c, projectUuid=p, title=f"i{i}", createdByUuid=w.u[1], assigneeType=t, assigneeUuid=u
                )
            )

    async def titles(auth: Any) -> list[str]:
        async with sf() as s:
            clause = await ai.assignee_match(s, auth, Idea)
            return sorted((await s.execute(select(Idea.title).where(clause))).scalars().all())

    assert await titles(agent_ctx(w, ids)) == ["i0", "i2", "i4"]  # self, own instance, owner
    assert await titles(agent_ctx(w, ids, owner=None)) == ["i0", "i2"]
    assert await titles(U(w, 2)) == ["i5"]
    assert await titles(agent_ctx(w, ids, "b", owner=2)) == ["i1", "i3", "i5"]
