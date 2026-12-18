"""Ideas: create / update / set parent / delete (service level; HTTP pinned by the e2e snapshots)."""

import asyncio
from typing import Any, cast

import pytest
from sqlalchemy import select

from app.core.errors import ApiError
from app.models.schema import Activity, Idea, Task
from app.services import ideas as svc
from tests.conftest import ADMIN_URL
from tests.test_project_groups import SF, _world
from tests.test_projects import create

pytestmark = pytest.mark.skipif(not ADMIN_URL, reason="FOUNDRY_TEST_DATABASE_URL not set")

MENTION = "hi @[Bob](user:6f1c2d3e-4a5b-4c6d-8e7f-0123456789ab)"


async def mk(sf: SF, w: Any, project: str, title: str = "T", **kw: Any) -> dict[str, Any]:
    args: dict[str, Any] = {
        "company_uuid": w.c,
        "project_uuid": project,
        "title": title,
        "content": None,
        "attachments": None,
        "created_by_uuid": w.u[1],
        "parent_uuid": None,
        "is_container": None,
    } | kw
    async with sf() as s:
        return await svc.create_idea(s, **args)


async def row(sf: SF, uuid: str) -> Idea | None:
    async with sf() as s:
        return (await s.execute(select(Idea).where(Idea.uuid == uuid))).scalar_one_or_none()


async def acts(sf: SF, uuid: str) -> list[tuple[str, Any]]:
    async with sf() as s:
        rows = await s.execute(select(Activity).where(Activity.targetUuid == uuid).order_by(Activity.id))
        return [(a.action, a.value) for a in rows.scalars()]


async def bad(coro: Any, status: int, message: str) -> None:
    with pytest.raises(ApiError) as e:
        await coro
    assert e.value.status == status and message in str(e.value.message)


async def test_create_shape_defaults_and_falsy_attachments(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    p = (await create(sf, w, 1, "P"))["uuid"]
    out = await mk(sf, w, p, "Idea", content="c", attachments=[{"type": "file"}], is_container=True)
    assert out["status"] == "open" and out["isContainer"] is True and out["assignee"] is None
    assert out["createdBy"]["uuid"] == w.u[1] and out["createdBy"]["type"] == "user"
    assert out["attachments"] == [{"type": "file"}] and out["parentUuid"] is None and "project" not in out
    plain = await mk(sf, w, p, attachments=0)  # JS `0 || undefined` => no attachments stored
    assert plain["attachments"] is None and plain["isContainer"] is False and plain["content"] is None
    keep = await mk(sf, w, p, attachments={})  # {} is truthy in JS
    assert keep["attachments"] == {}


async def test_create_parent_rules(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    p1 = (await create(sf, w, 1, "P1"))["uuid"]
    p2 = (await create(sf, w, 1, "P2"))["uuid"]
    parent = await mk(sf, w, p1)
    child = await mk(sf, w, p1, parent_uuid=parent["uuid"])
    assert child["parentUuid"] == parent["uuid"]
    await bad(mk(sf, w, p2, parent_uuid=parent["uuid"]), 400, "Parent idea must be in the same project")
    await bad(mk(sf, w, p1, parent_uuid="nope"), 400, "Parent idea not found")


async def test_update_fields_activity_and_noop_bumps_updated_at(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    p = (await create(sf, w, 1, "P"))["uuid"]
    i = await mk(sf, w, p, "Old", content="a")
    async with sf() as s:
        out = await svc.update_idea(s, w.c, i["uuid"], {"title": "New", "content": None}, ("user", w.u[2]))
    assert out["title"] == "New" and out["content"] is None and out["project"]["uuid"] == p
    assert await acts(sf, i["uuid"]) == [("edited", {"changedFields": ["title", "content"]})]
    before = (await row(sf, i["uuid"])).updatedAt  # type: ignore[union-attr]
    async with sf() as s:
        await svc.update_idea(s, w.c, i["uuid"], {"isContainer": True, "status": "elaborating"}, ("agent", "a"))
    after = await row(sf, i["uuid"])
    assert after and after.isContainer and after.status == "elaborating" and after.updatedAt > before
    assert len(await acts(sf, i["uuid"])) == 1  # status / container edits are not "edited" activity
    await asyncio.sleep(0.01)
    async with sf() as s:
        await svc.update_idea(s, w.c, i["uuid"], {}, ("user", w.u[1]))  # empty body is legal and still touches the row
    assert (await row(sf, i["uuid"])).updatedAt > after.updatedAt  # type: ignore[union-attr]
    async with sf() as s:
        await bad(svc.update_idea(s, w.d, i["uuid"], {"title": "x"}, ("user", "z")), 404, "Resource not found")


async def test_update_with_mentions_saves_and_records_mentioned_activity(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    p = (await create(sf, w, 1, "P"))["uuid"]
    i = await mk(sf, w, p, content=MENTION)
    new = "@[X](agent:6f1c2d3e-4a5b-4c6d-8e7f-0123456789ac)"
    async with sf() as s:
        await svc.update_idea(s, w.c, i["uuid"], {"content": MENTION + " more"}, ("user", w.u[1]))  # nothing new
        await svc.update_idea(s, w.c, i["uuid"], {"content": MENTION + new}, ("user", w.u[1]))
    got = await row(sf, i["uuid"])
    assert got and got.content == MENTION + new
    async with sf() as s:
        values = (await s.execute(select(Activity.value).where(Activity.action == "mentioned"))).scalars().all()
    names = [cast(dict[str, Any], v)["mentionedName"] for v in values]
    assert names == ["X"]  # only the brand-new mention is logged


async def test_set_parent_rules_and_activity(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    p = (await create(sf, w, 1, "P"))["uuid"]
    other = (await create(sf, w, 1, "Q"))["uuid"]
    a = (await mk(sf, w, p, "a"))["uuid"]
    b = (await mk(sf, w, p, "b"))["uuid"]
    c = (await mk(sf, w, p, "c"))["uuid"]
    stranger = (await mk(sf, w, other))["uuid"]
    actor = ("user", w.u[1])

    async def setp(idea: str, parent: str | None) -> dict[str, Any]:
        async with sf() as s:
            return await svc.set_idea_parent(s, w.c, idea, parent, actor)

    out = await setp(b, a)
    assert out["parentUuid"] == a and out["project"]["uuid"] == p
    await setp(c, b)
    assert await acts(sf, b) == [("reparented", {"fromParentUuid": None, "toParentUuid": a})]
    await setp(c, b)  # unchanged => no second activity
    assert len(await acts(sf, c)) == 1
    await bad(setp(a, a), 400, "its own parent")
    await bad(setp(a, c), 400, "would create a cycle")  # a -> b -> c, so c under a's chain closes a loop
    await bad(setp(a, stranger), 400, "same project")
    await bad(setp(a, "nope"), 400, "Parent idea not found")
    await bad(setp("nope", a), 400, "Idea not found")
    async with sf() as s:
        assert await svc.get_descendant_uuids(s, w.c, a) == [b, c]
        assert await svc.get_descendant_uuids(s, w.c, c) == []
    detached = await setp(b, None)
    assert detached["parentUuid"] is None
    assert (await acts(sf, b))[-1] == ("reparented", {"fromParentUuid": a, "toParentUuid": None})


async def test_descendants_tolerate_preexisting_cycles(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    p = (await create(sf, w, 1, "P"))["uuid"]
    a = (await mk(sf, w, p, "a"))["uuid"]
    b = (await mk(sf, w, p, "b", parent_uuid=a))["uuid"]
    async with sf() as s, s.begin():
        (await s.execute(select(Idea).where(Idea.uuid == a))).scalar_one().parentUuid = b  # corrupt data: a <-> b
    async with sf() as s:
        assert await svc.get_descendant_uuids(s, w.c, a) == [b]


async def test_delete_orphans_children_and_unlinks_tasks(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    p = (await create(sf, w, 1, "P"))["uuid"]
    parent = (await mk(sf, w, p, "parent"))["uuid"]
    child = (await mk(sf, w, p, "child", parent_uuid=parent))["uuid"]
    async with sf() as s, s.begin():
        s.add(Task(companyUuid=w.c, projectUuid=p, title="qt", createdByUuid=w.u[1], ideaUuid=parent))
        s.add(Task(companyUuid=w.c, projectUuid=p, title="keep", createdByUuid=w.u[1], ideaUuid=child))
    async with sf() as s:
        await svc.delete_idea(s, w.c, parent)
    assert await row(sf, parent) is None
    kid = await row(sf, child)
    assert kid and kid.parentUuid is None
    async with sf() as s:
        links = {t.title: t.ideaUuid for t in (await s.execute(select(Task))).scalars() if t.projectUuid == p}
    assert links == {"qt": None, "keep": child}
    async with sf() as s:
        await bad(svc.delete_idea(s, w.c, parent), 404, "Resource not found")


def test_status_rules() -> None:
    assert svc.normalize_idea_status("in_progress") == "elaborating" and svc.normalize_idea_status("x") == "x"
    assert svc.normalize_idea_status("closed") == "elaborated"
    assert svc.is_valid_idea_status_transition("assigned", "elaborated")  # the old status value normalises first
    assert not svc.is_valid_idea_status_transition("open", "elaborated")
    assert not svc.is_valid_idea_status_transition("elaborated", "open")
