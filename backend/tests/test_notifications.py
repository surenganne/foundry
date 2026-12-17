"""Notification inbox: visibility, paging/counts, read/archive, preferences, agent entity-type gating."""

import uuid
from typing import Any

import httpx
from sqlalchemy import select

from app.auth.context import AgentAuthContext, UserAuthContext
from app.auth.dependencies import get_session, require_auth
from app.models.schema import Comment, Notification, NotificationPreference
from tests.conftest import make_app
from tests.test_project_groups import SF, _world
from tests.test_projects import create


def _n(w: Any, project: str, recipient: str, entity: str = "task", title: str = "T", **kw: Any) -> Notification:
    return Notification(
        companyUuid=w.c,
        projectUuid=project,
        recipientType=kw.pop("rtype", "user"),
        recipientUuid=recipient,
        entityType=entity,
        entityUuid=kw.pop("entity_uuid", str(uuid.uuid4())),
        entityTitle=title,
        projectName="P",
        action="task_assigned",
        message="m",
        actorType="user",
        actorUuid=w.u[2],
        actorName="Someone",
        **kw,
    )


async def _client(sf: SF, auth: Any) -> tuple[httpx.AsyncClient, dict[str, Any]]:
    app = make_app()

    async def _session() -> Any:
        async with sf() as s:
            yield s

    who: dict[str, Any] = {"auth": auth}
    app.dependency_overrides[get_session] = _session
    app.dependency_overrides[require_auth] = lambda: who["auth"]
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t"), who


async def test_inbox_lifecycle_and_visibility(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    visible = (await create(sf, w, 1, "Visible"))["uuid"]
    gone = str(uuid.uuid4())  # a project that does not exist (or was deleted): hidden
    async with sf() as s, s.begin():
        s.add_all(
            [
                _n(w, visible, w.u[1], title="a"),
                _n(w, visible, w.u[1], title="b"),
                _n(w, "", w.u[1], entity="system", title="own system message"),
                _n(w, gone, w.u[1], title="in a missing project"),
                _n(w, visible, w.u[2], title="someone else's"),
            ]
        )
    c, who = await _client(sf, UserAuthContext(company_uuid=w.c, actor_uuid=w.u[1]))
    async with c:
        body = (await c.get("/api/notifications")).json()["data"]
        assert sorted(n["entityTitle"] for n in body["notifications"]) == ["a", "b", "own system message"]
        assert body["unreadCount"] == 3
        assert (await c.get("/api/notifications/unread-count")).json()["data"] == {"count": 3}
        assert len((await c.get("/api/notifications?limit=1&offset=1")).json()["data"]["notifications"]) == 1
        assert len((await c.get("/api/notifications?limit=abc&offset=zzz")).json()["data"]["notifications"]) == 3

        first = body["notifications"][0]["uuid"]
        read = await c.patch(f"/api/notifications/{first}/read")
        assert read.status_code == 200 and read.json()["data"]["readAt"] is not None
        assert (await c.get("/api/notifications?unreadOnly=true")).json()["data"]["unreadCount"] == 2
        assert (await c.patch(f"/api/notifications/{first}/archive")).json()["data"]["archivedAt"] is not None
        assert len((await c.get("/api/notifications")).json()["data"]["notifications"]) == 2  # archived hidden
        assert (await c.patch(f"/api/notifications/{uuid.uuid4()}/read")).status_code == 404

        async with sf() as s:
            theirs = (
                await s.execute(select(Notification.uuid).where(Notification.recipientUuid == w.u[2]))
            ).scalar_one()
        assert (await c.patch(f"/api/notifications/{theirs}/read")).status_code == 404  # not the caller's

        all_read = await c.post("/api/notifications/read-all", content=b"not json")
        assert all_read.json()["data"] == {"count": 2}
        assert (await c.get("/api/notifications/unread-count")).json()["data"] == {"count": 0}

        who["auth"] = UserAuthContext(company_uuid=w.c, actor_uuid=w.u[2])
        assert (await c.post("/api/notifications/read-all", json={"projectUuid": visible})).json()["data"] == {
            "count": 1
        }


async def test_agent_sees_only_entity_types_it_can_read(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    project = (await create(sf, w, 1, "P"))["uuid"]
    agent = str(uuid.uuid4())
    task_comment, idea_comment = str(uuid.uuid4()), str(uuid.uuid4())
    async with sf() as s, s.begin():
        for comment_uuid, target in ((task_comment, "task"), (idea_comment, "idea")):
            s.add(
                Comment(
                    uuid=comment_uuid,
                    companyUuid=w.c,
                    targetType=target,
                    targetUuid=str(uuid.uuid4()),
                    content="x",
                    authorType="user",
                    authorUuid=w.u[1],
                )
            )
        for etype, euuid in (("task", None), ("idea", None), ("comment", task_comment), ("comment", idea_comment)):
            kw = {"entity_uuid": euuid} if euuid else {}
            s.add(_n(w, project, agent, entity=etype, title=etype, rtype="agent", **kw))
    perms = ["task:read", "project:read"]
    c, _ = await _client(
        sf,
        AgentAuthContext(company_uuid=w.c, actor_uuid=agent, agent_name="bot", permissions=perms, owner_uuid=w.u[1]),
    )
    async with c:
        got = (await c.get("/api/notifications")).json()["data"]
    # task notification + the comment on a task; idea (no idea:read) and the comment on an idea are hidden
    assert sorted(n["entityType"] for n in got["notifications"]) == ["comment", "task"]
    assert got["unreadCount"] == 2


async def test_preferences_defaults_update_and_validation(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    c, _ = await _client(sf, UserAuthContext(company_uuid=w.c, actor_uuid=w.u[1]))
    async with c:
        first = (await c.get("/api/notifications/preferences")).json()["data"]
        assert first["ownerType"] == "user" and first["ownerUuid"] == w.u[1] and first["mentioned"] is True
        again = (await c.get("/api/notifications/preferences")).json()["data"]
        assert again["uuid"] == first["uuid"]
        put = await c.put("/api/notifications/preferences", json={"mentioned": False, "taskAssigned": False})
        assert put.status_code == 200 and put.json()["data"]["mentioned"] is False
        assert put.json()["data"]["uuid"] == first["uuid"] and put.json()["data"]["commentAdded"] is True
        assert (await c.put("/api/notifications/preferences", json={"mentioned": "no"})).status_code == 422
        assert (await c.put("/api/notifications/preferences", json={"bogus": True})).status_code == 422
        assert (await c.put("/api/notifications/preferences", json=[1])).status_code == 422
        assert (await c.put("/api/notifications/preferences", content=b"{")).status_code == 400
    async with sf() as s:
        rows = (await s.execute(select(NotificationPreference).where(NotificationPreference.ownerUuid == w.u[1]))).all()
        assert len(rows) == 1
