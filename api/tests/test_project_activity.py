"""Project activity stream and stats (service level; HTTP contract pinned by the e2e snapshot 57-project-activity)."""

import datetime
from typing import Any

import pytest

from app.models.schema import Activity, Agent, Idea, Task
from app.services import project_activity as pa
from tests.conftest import ADMIN_URL
from tests.test_project_groups import SF, _world
from tests.test_projects import create

pytestmark = pytest.mark.skipif(not ADMIN_URL, reason="FOUNDRY_TEST_DATABASE_URL not set")


async def _seed(sf: SF, w: Any, project: str, n: int, actor_type: str = "user", actor: str | None = None) -> None:
    base = datetime.datetime(2025, 1, 1)
    async with sf() as s, s.begin():
        for i in range(n):
            s.add(
                Activity(
                    uuid=f"a{i}-{project}-{actor_type}-{actor}",
                    companyUuid=w.c,
                    projectUuid=project,
                    targetType="idea",
                    targetUuid="t",
                    actorType=actor_type,
                    actorUuid=actor or w.u[1],
                    action=f"act{i}",
                    createdAt=base + datetime.timedelta(minutes=i),
                )
            )


async def test_stream_newest_first_paged_and_scoped_to_project(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    p = (await create(sf, w, 1, "A"))["uuid"]
    other = (await create(sf, w, 1, "B"))["uuid"]
    await _seed(sf, w, p, 3)
    await _seed(sf, w, other, 2)
    async with sf() as s:
        rows, total = await pa.activity_stream(s, w.c, p, 0, 2)
        rest, _ = await pa.activity_stream(s, w.c, p, 2, 10)
        foreign, ftotal = await pa.activity_stream(s, w.d, p, 0, 10)
    assert total == 4  # 3 seeded + the "created" row written by create_project (2026 > 2025 seeds, so it is first)
    assert [r["action"] for r in rows] == ["created", "act2"]
    assert [r["action"] for r in rest] == ["act1", "act0"]
    assert (foreign, ftotal) == ([], 0)  # other company sees nothing
    assert rows[1]["actor"].keys() == {"type", "uuid", "avatarSeed"}
    assert rows[1]["createdAt"] == "2025-01-01T00:02:00.000Z"


async def test_stream_avatar_only_for_users_and_null_for_unknown(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    p = (await create(sf, w, 1, "A"))["uuid"]
    await _seed(sf, w, p, 1, "user", "00000000-0000-4000-8000-0000000000aa")  # unknown user
    await _seed(sf, w, p, 1, "super_admin", "sa")
    async with sf() as s:
        rows, _ = await pa.activity_stream(s, w.c, p, 0, 10)
    by_type = {r["actor"]["type"]: r["actor"] for r in rows if r["action"] == "act0"}
    assert by_type["user"]["avatarSeed"] is None
    assert "avatarSeed" not in by_type["super_admin"]


async def test_recent_activities_resolve_names(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    p = (await create(sf, w, 1, "A"))["uuid"]
    async with sf() as s, s.begin():
        agent = Agent(name="bot", companyUuid=w.c, ownerUuid=w.u[1])
        s.add(agent)
        await s.flush()
        agent_uuid = agent.uuid
    await _seed(sf, w, p, 1, "agent", agent_uuid)
    await _seed(sf, w, p, 1, "agent", "missing")
    await _seed(sf, w, p, 1, "super_admin", "sa")
    async with sf() as s:
        rows = await pa.recent_activities_with_names(s, w.c, p, 10)
    names = {(r["actorType"], r["actorUuid"]): r["actorName"] for r in rows}
    assert names[("agent", agent_uuid)] == "bot"
    assert names[("agent", "missing")] == "Unknown"
    assert names[("super_admin", "sa")] == "Admin"
    assert names[("user", w.u[1])] == "u2@example.test"  # no name => email
    assert all("actorAvatarSeed" in r for r in rows if r["actorType"] == "user")
    assert all("actorAvatarSeed" not in r for r in rows if r["actorType"] != "user")
    assert len(await _take(sf, w, p, 2)) == 2


async def _take(sf: SF, w: Any, p: str, n: int) -> list[dict[str, Any]]:
    async with sf() as s:
        return await pa.recent_activities_with_names(s, w.c, p, n)


async def test_stats_buckets(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    p = (await create(sf, w, 1, "A"))["uuid"]
    other = (await create(sf, w, 1, "B"))["uuid"]
    async with sf() as s, s.begin():
        for proj, status in [(p, "open"), (p, "open"), (p, "elaborating"), (other, "open")]:
            s.add(Idea(companyUuid=w.c, projectUuid=proj, title="i", status=status, createdByUuid=w.u[1]))
        for status in ["open", "assigned", "in_progress", "to_verify", "done", "closed", "done"]:
            s.add(Task(companyUuid=w.c, projectUuid=p, title="t", status=status, createdByUuid=w.u[1]))
    async with sf() as s:
        stats = await pa.get_project_stats(s, w.c, p)
        empty = await pa.get_project_stats(s, w.c, other)
    assert stats["ideas"] == {"total": 3, "open": 2}
    assert stats["tasks"] == {"total": 7, "inProgress": 1, "todo": 2, "toVerify": 1, "done": 3}
    assert stats["proposals"] == {"total": 0, "pending": 0} and stats["documents"] == {"total": 0}
    assert empty["tasks"]["total"] == 0 and empty["ideas"] == {"total": 1, "open": 1}
