"""Phase 5, comments: create / list (offset + cursor) / owners / delete (HTTP pinned by golden 67)."""

import uuid
from typing import Any

import pytest
from sqlalchemy import select

from app.models.schema import Agent, Comment, Mention
from app.services import comments as svc
from tests.conftest import ADMIN_URL
from tests.test_ideas import bad, mk
from tests.test_project_groups import SF, _world
from tests.test_projects import create

pytestmark = pytest.mark.skipif(not ADMIN_URL, reason="FOUNDRY_TEST_DATABASE_URL not set")


async def add(sf: SF, w: Any, target: str, content: str, **kw: Any) -> dict[str, Any]:
    args: dict[str, Any] = {
        "company_uuid": w.c,
        "target_type": "idea",
        "target_uuid": target,
        "content": content,
        "author_type": "user",
        "author_uuid": w.u[1],
    } | kw
    async with sf() as s:
        return await svc.create_comment(s, **args)


async def test_create_shape_and_missing_target(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    p = (await create(sf, w, 1, "P"))["uuid"]
    idea = (await mk(sf, w, p, "I"))["uuid"]
    c = await add(sf, w, idea, "hello")
    assert c["content"] == "hello" and c["targetType"] == "idea" and c["targetUuid"] == idea
    assert c["author"]["uuid"] == w.u[1] and c["author"]["type"] == "user" and "avatarSeed" in c["author"]
    async with sf() as s:
        missing = str(uuid.uuid4())
        await bad(
            svc.create_comment(
                s,
                company_uuid=w.c,
                target_type="idea",
                target_uuid=missing,
                content="x",
                author_type="user",
                author_uuid=w.u[1],
            ),
            404,
            "not found",
        )
        await bad(
            svc.create_comment(
                s,
                company_uuid=w.d,
                target_type="idea",
                target_uuid=idea,
                content="x",
                author_type="user",
                author_uuid=w.u[1],
            ),
            404,
            "not found",
        )
        made = await svc.create_comment(
            s,
            company_uuid=w.c,
            target_type="idea",
            target_uuid=idea,
            content=f"hi @[Someone](user:{uuid.uuid4()})",  # unknown target: comment saved, nobody notified
            author_type="user",
            author_uuid=w.u[1],
        )
        assert made["content"].startswith("hi @[Someone]")


async def test_list_offset_cursor_and_owner(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    p = (await create(sf, w, 1, "P"))["uuid"]
    idea = (await mk(sf, w, p, "I"))["uuid"]
    agent_uuid = str(uuid.uuid4())
    async with sf() as s, s.begin():
        s.add(Agent(uuid=agent_uuid, companyUuid=w.c, name="Bot", ownerUuid=w.u[1]))
    made = [await add(sf, w, idea, f"c{i}") for i in range(4)]
    made.append(await add(sf, w, idea, "by agent", author_type="agent", author_uuid=agent_uuid))
    async with sf() as s:
        page = await svc.list_comments(s, w.c, "idea", idea, skip=0, take=2)
        assert page["total"] == 5 and [c["content"] for c in page["comments"]] == ["by agent", "c3"]
        assert set(page) == {"comments", "total"}
        first = await svc.list_comments(s, w.c, "idea", idea, limit=2)
        assert first["hasMore"] is True and [c["content"] for c in first["comments"]] == ["by agent", "c3"]
        assert first["nextCursor"] == first["comments"][-1]["uuid"]
        second = await svc.list_comments(s, w.c, "idea", idea, limit=2, cursor=first["nextCursor"])
        assert [c["content"] for c in second["comments"]] == ["c2", "c1"] and second["hasMore"] is True
        last = await svc.list_comments(s, w.c, "idea", idea, limit=2, cursor=second["nextCursor"])
        assert (
            [c["content"] for c in last["comments"]] == ["c0"]
            and last["hasMore"] is False
            and last["nextCursor"] is None
        )
        stale = await svc.list_comments(s, w.c, "idea", idea, limit=1, cursor=str(uuid.uuid4()))
        assert stale["comments"][0]["content"] == "by agent"  # unknown cursor -> newest page
        gone = await svc.list_comments(s, w.c, "idea", str(uuid.uuid4()), limit=5)
        assert gone == {"comments": [], "total": 0, "nextCursor": None, "hasMore": False}
        owned = await svc.resolve_agent_owners(s, first["comments"])
        assert owned[0]["author"]["owner"]["uuid"] == w.u[1] and "owner" not in owned[1]["author"]


async def test_delete_rules(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    p = (await create(sf, w, 1, "P"))["uuid"]
    idea = (await mk(sf, w, p, "I"))["uuid"]
    agent_uuid = str(uuid.uuid4())
    async with sf() as s, s.begin():
        s.add(Agent(uuid=agent_uuid, companyUuid=w.c, name="Bot", ownerUuid=w.u[2]))
    mine = await add(sf, w, idea, "mine")
    bots = await add(sf, w, idea, "bot", author_type="agent", author_uuid=agent_uuid)
    async with sf() as s, s.begin():
        s.add(
            Mention(
                companyUuid=w.c,
                sourceType="comment",
                sourceUuid=mine["uuid"],
                mentionedType="user",
                mentionedUuid=w.u[2],
                actorType="user",
                actorUuid=w.u[1],
            )
        )
    async with sf() as s:
        await bad(svc.delete_comment(s, w.c, mine["uuid"], w.u[2]), 400, svc.COMMENT_NOT_DELETABLE)
        await bad(svc.delete_comment(s, w.d, mine["uuid"], w.u[1]), 400, svc.COMMENT_NOT_DELETABLE)
        await bad(svc.delete_comment(s, w.c, bots["uuid"], w.u[1]), 400, svc.COMMENT_NOT_DELETABLE)
        await svc.delete_comment(s, w.c, mine["uuid"], w.u[1])
        await svc.delete_comment(s, w.c, bots["uuid"], w.u[2])  # the agent's owner may delete its comment
        assert (await s.execute(select(Comment))).first() is None
        assert (await s.execute(select(Mention))).first() is None


async def test_comment_routes_record_activity_and_delete(session_factory: SF) -> None:
    from app.auth.context import UserAuthContext
    from tests.test_ideas import acts
    from tests.test_notifications import _client

    sf = session_factory
    w = await _world(sf)
    project = (await create(sf, w, 1, "P"))["uuid"]
    idea = (await mk(sf, w, project, "Idea"))["uuid"]
    mine, _ = await _client(sf, UserAuthContext(company_uuid=w.c, actor_uuid=w.u[1]))
    theirs, _ = await _client(sf, UserAuthContext(company_uuid=w.c, actor_uuid=w.u[2]))

    made = await mine.post(
        "/api/comments",
        json={"targetType": "idea", "targetUuid": idea, "content": "hi"},
        headers={"X-Foundry-Client": "dashboard"},
    )
    assert made.status_code == 200, made.text
    comment = made.json()["data"]["uuid"]
    assert [a for a, _ in await acts(sf, idea)].count("comment_added") == 1

    assert (await theirs.delete(f"/api/comments/{comment}")).status_code == 400  # not the author
    assert (await mine.delete(f"/api/comments/{comment}")).status_code == 200
    assert (await mine.delete(f"/api/comments/{comment}")).status_code == 404  # gone: entity access fails first
    async with sf() as s:
        assert (await s.execute(select(Comment).where(Comment.uuid == comment))).scalar_one_or_none() is None


async def test_plain_rest_comment_records_no_activity(session_factory: SF) -> None:
    from app.auth.context import UserAuthContext
    from tests.test_ideas import acts
    from tests.test_notifications import _client

    sf = session_factory
    w = await _world(sf)
    project = (await create(sf, w, 1, "P"))["uuid"]
    idea = (await mk(sf, w, project, "Idea"))["uuid"]
    c, _ = await _client(sf, UserAuthContext(company_uuid=w.c, actor_uuid=w.u[1]))
    assert (
        await c.post("/api/comments", json={"targetType": "idea", "targetUuid": idea, "content": "x"})
    ).status_code == 200
    assert "comment_added" not in [a for a, _ in await acts(sf, idea)]  # the REST contract has no such activity
