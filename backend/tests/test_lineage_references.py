"""Root-idea lineage (+ redaction) and reference artifact routes."""

import uuid
from typing import Any

from sqlalchemy import select, update

from app.auth.context import UserAuthContext
from app.models.schema import Activity, Idea, Project
from tests.test_ideas import mk
from tests.test_notifications import _client
from tests.test_project_groups import SF, _world
from tests.test_projects import create

OK_URL = "https://x.test"


async def test_root_idea_walk_and_redaction(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    pub = (await create(sf, w, 1, "Public"))["uuid"]
    hidden = (await create(sf, w, 2, "Hidden"))["uuid"]
    async with sf() as s, s.begin():
        await s.execute(update(Project).where(Project.uuid == hidden).values(visibility="private"))
    root = await mk(sf, w, hidden, "Root")
    child = await mk(sf, w, pub, "Child")
    async with (
        sf() as s,
        s.begin(),
    ):  # cross-project parents cannot be created through the API; existing data may have them
        await s.execute(update(Idea).where(Idea.uuid == child["uuid"]).values(parentUuid=root["uuid"]))
    c, _ = await _client(sf, UserAuthContext(company_uuid=w.c, actor_uuid=w.u[1]))
    async with c:
        # u[1] is not a member of the private project: the root is redacted away, the child becomes the root.
        got = (await c.get(f"/api/entities/idea/{child['uuid']}/root-idea")).json()["data"]
        assert got["resolvedVia"] == "root_idea"
        assert got["rootIdeaUuid"] == child["uuid"] and got["directIdeaUuid"] == child["uuid"]
        assert [n["title"] for n in got["lineage"]] == ["Child"]
        # The owner sees the full chain.
        c2, _ = await _client(sf, UserAuthContext(company_uuid=w.c, actor_uuid=w.u[2]))
        async with c2:
            full = (await c2.get(f"/api/entities/idea/{child['uuid']}/root-idea")).json()["data"]
        assert [n["title"] for n in full["lineage"]] == ["Child", "Root"] and full["rootIdeaUuid"] == root["uuid"]

        bad = await c.get(f"/api/entities/widget/{child['uuid']}/root-idea")
        assert bad.status_code == 400 and "Invalid entity type" in bad.json()["error"]["message"]
        none = (await c.get(f"/api/entities/idea/{uuid.uuid4()}/root-idea")).json()["data"]
        assert none == {"rootIdeaUuid": None, "directIdeaUuid": None, "lineage": [], "resolvedVia": "not_found"}


async def test_reference_crud(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    p = (await create(sf, w, 1, "P"))["uuid"]
    idea = await mk(sf, w, p, "Idea")
    c, _ = await _client(sf, UserAuthContext(company_uuid=w.c, actor_uuid=w.u[1]))
    base: dict[str, Any] = {"targetType": "idea", "targetUuid": idea["uuid"], "type": "docs", "title": "Spec"}
    async with c:
        assert (await c.post("/api/references", json={**base, "url": "ftp://x"})).status_code == 400
        assert (await c.post("/api/references", json={**base, "url": OK_URL, "type": "nope"})).status_code == 400
        assert (await c.post("/api/references", json={**base, "url": "  "})).status_code == 422
        missing = await c.post("/api/references", json={**base, "url": OK_URL, "targetUuid": str(uuid.uuid4())})
        assert missing.status_code == 404

        made = await c.post("/api/references", json={**base, "url": "https://x.test/a", "notes": "n"})
        ref = made.json()["data"]
        assert made.status_code == 200 and ref["createdBy"]["uuid"] == w.u[1] and ref["notes"] == "n"
        async with sf() as s:
            actions = (await s.execute(select(Activity.action).where(Activity.targetUuid == idea["uuid"]))).scalars()
            assert "reference_added" in list(actions)

        listed = (await c.get(f"/api/references?targetType=idea&targetUuid={idea['uuid']}")).json()["data"]
        assert [r["uuid"] for r in listed["references"]] == [ref["uuid"]]
        assert (await c.get("/api/references?targetType=widget&targetUuid=x")).status_code == 422

        patched = await c.patch(f"/api/references/{ref['uuid']}", json={"title": "Spec v2", "notes": None})
        assert patched.json()["data"]["title"] == "Spec v2" and patched.json()["data"]["notes"] is None
        assert (await c.patch(f"/api/references/{ref['uuid']}", json={"url": "nope"})).status_code == 400

        assert (await c.delete(f"/api/references/{ref['uuid']}")).json()["data"] == {"deleted": True}
        assert (await c.get(f"/api/references/{ref['uuid']}")).status_code == 404
