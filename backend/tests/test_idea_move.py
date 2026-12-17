"""Phase 5, ideas part 4: cross-project move cascade, blocked assignees and preview (HTTP pinned by golden 61)."""

from typing import Any

import pytest
from sqlalchemy import select

from app.core.errors import ApiError
from app.models.schema import Activity, Agent, Document, Idea, Proposal, Task
from app.services import idea_move as mv
from tests.conftest import ADMIN_URL
from tests.test_idea_claim import claim
from tests.test_ideas import acts, bad, mk, row
from tests.test_project_groups import SF, _world
from tests.test_projects import create

pytestmark = pytest.mark.skipif(not ADMIN_URL, reason="FOUNDRY_TEST_DATABASE_URL not set")


async def seed_cascade(sf: SF, w: Any, p: str, idea: str, child: str) -> dict[str, str]:
    """A proposal citing the child, its document and task, plus a Quick Task linked to the root, plus decoys."""
    async with sf() as s, s.begin():
        cites = Proposal(
            companyUuid=w.c, projectUuid=p, title="cites", inputType="idea", inputUuids=[child], createdByUuid=w.u[1]
        )
        elsewhere = Proposal(
            companyUuid=w.c, projectUuid="other", title="x", inputType="idea", inputUuids=[idea], createdByUuid=w.u[1]
        )
        wrong_type = Proposal(
            companyUuid=w.c, projectUuid=p, title="y", inputType="document", inputUuids=[idea], createdByUuid=w.u[1]
        )
        s.add_all([cites, elsewhere, wrong_type])
        await s.flush()
        doc = Document(
            companyUuid=w.c, projectUuid=p, proposalUuid=cites.uuid, type="prd", title="d", createdByUuid=w.u[1]
        )
        task = Task(companyUuid=w.c, projectUuid=p, title="t", createdByUuid=w.u[1], proposalUuid=cites.uuid)
        quick = Task(companyUuid=w.c, projectUuid=p, title="qt", createdByUuid=w.u[1], ideaUuid=idea)
        s.add_all([doc, task, quick])
        await s.flush()
        for kind, target in [("proposal", cites.uuid), ("document", doc.uuid), ("task", task.uuid)]:
            s.add(
                Activity(
                    companyUuid=w.c,
                    projectUuid=p,
                    targetType=kind,
                    targetUuid=target,
                    actorType="user",
                    actorUuid=w.u[1],
                    action="created",
                )
            )
        return {
            "cites": cites.uuid,
            "elsewhere": elsewhere.uuid,
            "wrong": wrong_type.uuid,
            "doc": doc.uuid,
            "task": task.uuid,
            "quick": quick.uuid,
        }


async def proj_of(sf: SF, model: Any, uuid: str) -> str:
    async with sf() as s:
        return str((await s.execute(select(model.projectUuid).where(model.uuid == uuid))).scalar_one())


async def test_move_cascades_to_the_whole_lineage(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    src = (await create(sf, w, 1, "Src"))["uuid"]
    dst = (await create(sf, w, 1, "Dst"))["uuid"]
    top = (await mk(sf, w, src, "top"))["uuid"]
    root = (await mk(sf, w, src, "root", parent_uuid=top))["uuid"]
    kid = (await mk(sf, w, src, "kid", parent_uuid=root))["uuid"]
    stay = (await mk(sf, w, src, "sibling", parent_uuid=top))["uuid"]
    ids = await seed_cascade(sf, w, src, root, kid)

    async with sf() as s:
        pre = await mv.move_idea_preview(s, w.c, root, dst)
    async with sf() as s:
        out = await mv.move_idea(s, w.c, root, dst, ("user", w.u[1]))

    assert pre["blockedAssignees"] == []
    assert out["moved"] == pre["moved"]
    assert out["moved"]["ideas"] == 2 and out["moved"]["proposals"] == 1
    assert out["moved"]["documents"] == 1 and out["moved"]["tasks"] == 2
    assert out["moved"]["activities"] == 3  # the seeded ones (idea creation logs none)
    assert out["project"]["uuid"] == dst

    assert [await proj_of(sf, Idea, u) for u in (root, kid)] == [dst, dst]
    assert await proj_of(sf, Idea, stay) == src and await proj_of(sf, Idea, top) == src
    moved_root, moved_kid = await row(sf, root), await row(sf, kid)
    assert moved_root is not None and moved_root.parentUuid is None  # detached from the staying ancestor
    assert moved_kid is not None and moved_kid.parentUuid == root  # internal edge preserved
    assert await proj_of(sf, Proposal, ids["cites"]) == dst
    assert await proj_of(sf, Proposal, ids["elsewhere"]) == "other"  # another project's proposal stays
    assert await proj_of(sf, Proposal, ids["wrong"]) == src  # only idea-input proposals follow
    assert await proj_of(sf, Document, ids["doc"]) == dst
    assert await proj_of(sf, Task, ids["task"]) == dst and await proj_of(sf, Task, ids["quick"]) == dst
    async with sf() as s:
        moved_acts = (
            await s.execute(
                select(Activity.targetUuid).where(Activity.projectUuid == dst, Activity.action == "created")
            )
        ).scalars()
        assert {ids["cites"], ids["doc"], ids["task"]} <= set(moved_acts)
    last = (await acts(sf, root))[-1]
    assert last[0] == "moved"
    assert last[1]["fromProjectUuid"] == src and last[1]["toProjectName"] == "Dst" and last[1]["moved"] == out["moved"]


async def test_move_guards(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    a = (await create(sf, w, 1, "A"))["uuid"]
    b = (await create(sf, w, 1, "B"))["uuid"]
    i = (await mk(sf, w, a, "i"))["uuid"]
    actor = ("user", w.u[1])
    async with sf() as s:
        await bad(mv.move_idea(s, w.c, i, a, actor), 400, "Idea is already in the target project")
        await bad(mv.move_idea(s, w.c, i, "ghost", actor), 404, "Target project not found")
        await bad(mv.move_idea(s, w.c, "ghost", b, actor), 404, "Idea not found")
        await bad(mv.move_idea(s, w.d, i, b, actor), 404, "Idea not found")  # other company
        await bad(mv.move_idea_preview(s, w.c, i, a), 400, "Idea is already in the target project")
        await bad(mv.move_idea_preview(s, w.c, i, "ghost"), 404, "Target project not found")


async def test_blocked_assignee_refuses_atomically_and_preview_agrees(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    src = (await create(sf, w, 1, "Src"))["uuid"]
    dst = (await create(sf, w, 1, "Dst", visibility="private"))["uuid"]
    one = (await mk(sf, w, src, "one"))["uuid"]
    two = (await mk(sf, w, src, "two", parent_uuid=one))["uuid"]
    ghost = (await mk(sf, w, src, "ghost", parent_uuid=one))["uuid"]
    await claim(sf, w, one, "user", w.u[2])  # u2 is not a member of the private target
    await claim(sf, w, two, "user", w.u[2])
    async with sf() as s, s.begin():
        s.add(
            Task(
                companyUuid=w.c,
                projectUuid=src,
                title="tk",
                createdByUuid=w.u[1],
                ideaUuid=one,
                assigneeType="user",
                assigneeUuid=w.u[2],
            )
        )
        g = (await s.execute(select(Idea).where(Idea.uuid == ghost))).scalar_one()
        g.assigneeType, g.assigneeUuid = "user", "deleted-user"  # dangling assignee counts as unassigned

    async with sf() as s:
        pre = await mv.move_idea_preview(s, w.c, one, dst)
    assert [b["assigneeUuid"] for b in pre["blockedAssignees"]] == [w.u[2]]
    assert [e["type"] for e in pre["blockedAssignees"][0]["entities"]] == ["idea", "idea", "task"]
    assert pre["moved"]["ideas"] == 3 and pre["moved"]["tasks"] == 1

    async with sf() as s:
        with pytest.raises(ApiError) as e:
            await mv.move_idea(s, w.c, one, dst, ("user", w.u[1]))
    err = e.value
    assert err.status == 403 and err.code == "FORBIDDEN"
    assert isinstance(err.details, dict) and err.details["blockedAssignees"] == pre["blockedAssignees"]
    assert str(err.message).startswith("Assignee does not have access to this project: ")
    assert str(err.message).endswith("(2 ideas + 1 task)")
    for u in (one, two, ghost):  # nothing written
        assert await proj_of(sf, Idea, u) == src
    assert [a for a, _ in await acts(sf, one) if a == "moved"] == []


def test_blocked_message_wording() -> None:
    def blk(name: str | None, kinds: list[str]) -> dict[str, Any]:
        return {"assigneeUuid": "u-1", "name": name, "entities": [{"type": k} for k in kinds]}

    msg = mv.format_blocked_assignees_message
    assert msg([blk("Bob", ["task", "task"]), blk("Leo", ["idea"])]).endswith(": Bob (2 tasks), Leo (1 idea)")
    assert msg([blk(None, ["idea", "task"])]).endswith(": u-1 (1 idea + 1 task)")  # name falls back to uuid


async def test_agent_assignee_without_target_access_is_blocked(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    src = (await create(sf, w, 1, "Src"))["uuid"]
    dst = (await create(sf, w, 1, "Dst", visibility="private"))["uuid"]
    i = (await mk(sf, w, src, "i"))["uuid"]
    async with sf() as s, s.begin():
        a = Agent(name="bot", companyUuid=w.c, ownerUuid=None)  # ownerless agents only reach public projects
        s.add(a)
        await s.flush()
        agent = a.uuid
    await claim(sf, w, i, "agent", agent)
    async with sf() as s:
        pre = await mv.move_idea_preview(s, w.c, i, dst)
    assert [(b["assigneeType"], b["name"]) for b in pre["blockedAssignees"]] == [("agent", "bot")]
