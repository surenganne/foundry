"""Phase 5, ideas part 2: derived status, containers, task context, list / detail / tracker (service level)."""

import datetime
from typing import Any

import pytest
from sqlalchemy import select

from app.models.schema import Document, Idea, Proposal, ReferenceArtifact, Task
from app.services import idea_status as st
from app.services import ideas as svc
from app.services.idea_task_context import IdeaTaskContext, idea_task_statuses, load_idea_task_contexts
from tests.conftest import ADMIN_URL
from tests.test_ideas import mk
from tests.test_project_groups import SF, _world
from tests.test_projects import create

db = pytest.mark.skipif(not ADMIN_URL, reason="FOUNDRY_TEST_DATABASE_URL not set")


def ctx(**kw: Any) -> IdeaTaskContext:
    return IdeaTaskContext(**kw)


# ---- pure rules ------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("status", "elab", "c", "want"),
    [
        ("open", None, ctx(), ("todo", "open")),
        ("elaborating", None, ctx(), ("in_progress", "researching")),
        ("assigned", "pending_answers", ctx(), ("human_conduct_required", "answer_questions")),  # legacy value
        ("elaborating", "validating", ctx(), ("in_progress", "researching")),
        ("elaborated", None, ctx(), ("in_progress", "planning")),
        ("elaborated", None, ctx(has_pending_proposal=True), ("human_conduct_required", "review_proposal")),
        (
            "elaborated",
            None,
            ctx(has_pending_proposal=True, has_approved_proposal=True, proposal_task_statuses=["done"]),
            ("human_conduct_required", "review_proposal"),
        ),
        ("elaborated", None, ctx(has_approved_proposal=True), ("in_progress", "building")),  # approved, no tasks
        (
            "elaborated",
            None,
            ctx(has_approved_proposal=True, proposal_task_statuses=["done", "to_verify"]),
            ("human_conduct_required", "verify_work"),
        ),
        (
            "elaborated",
            None,
            ctx(has_approved_proposal=True, proposal_task_statuses=["done", "closed"]),
            ("done", "done"),
        ),
        (
            "elaborated",
            None,
            ctx(has_approved_proposal=True, proposal_task_statuses=["done", "open"]),
            ("in_progress", "building"),
        ),
        ("weird", None, ctx(), ("todo", "open")),
        # linked quick tasks override the native status
        ("open", None, ctx(linked_task_statuses=["open"]), ("in_progress", "building")),
        ("open", None, ctx(linked_task_statuses=["done"]), ("done", "done")),
        ("open", None, ctx(linked_task_statuses=["to_verify"]), ("human_conduct_required", "verify_work")),
        (
            "elaborating",
            "pending_answers",
            ctx(linked_task_statuses=["done"]),
            ("human_conduct_required", "answer_questions"),
        ),
        (
            "open",
            None,
            ctx(linked_task_statuses=["done"], has_pending_proposal=True),
            ("human_conduct_required", "review_proposal"),
        ),
        (
            "elaborated",
            None,
            ctx(linked_task_statuses=["done"], has_approved_proposal=True, proposal_task_statuses=["open"]),
            ("in_progress", "building"),
        ),
        (  # proposal tasks only count when the proposal is approved
            "elaborated",
            None,
            ctx(linked_task_statuses=["done"], proposal_task_statuses=["open"]),
            ("done", "done"),
        ),
    ],
)
def test_compute_derived_status(status: str, elab: str | None, c: IdeaTaskContext, want: tuple[str, str]) -> None:
    got = st.compute_derived_status(status, elab, c)
    assert (got.status, got.badge) == want


def test_missing_context_is_empty_and_task_union() -> None:
    assert st.compute_derived_status("elaborated", None, None).badge == "planning"
    c = ctx(has_approved_proposal=True, proposal_task_statuses=["a"], linked_task_statuses=["b"])
    assert idea_task_statuses(c) == ["a", "b"] and idea_task_statuses(None) == []
    assert idea_task_statuses(ctx(proposal_task_statuses=["a"], linked_task_statuses=["b"])) == ["b"]


def test_rollup() -> None:
    r = st.rollup_theme_derived_status
    assert r([])[0].status == "todo" and r([])[1] == {"done": 0, "total": 0}
    assert (r(["done", "done"])[0].status, r(["done", "done"])[0].badge) == ("done", "done")
    assert (r(["todo", "todo"])[0].status, r(["todo", "todo"])[0].badge) == ("todo", "open")
    got = r(["todo", "in_progress", "done"])
    assert (got[0].status, got[0].badge, got[1]) == ("in_progress", "building", {"done": 1, "total": 3})
    assert r(["todo", "human_conduct_required"])[0].status == "in_progress"


def _row(uuid: str, parent: str | None, container: bool, status: str = "todo") -> dict[str, Any]:
    return {
        "uuid": uuid,
        "parentUuid": parent,
        "isContainer": container,
        "derivedStatus": status,
        "badgeHint": "open",
        "childProgress": None,
    }


def test_container_resolution_leaves_first_and_cycles_keep_own_status() -> None:
    base = [
        _row("root", None, True, "in_progress"),
        _row("mid", "root", True),
        _row("leaf1", "mid", False, "done"),
        _row("leaf2", "mid", False, "done"),
        _row("lone", None, True, "in_progress"),  # childless container keeps its own status
        _row("a", None, True, "todo"),  # a <-> b cycle
        _row("b", "a", True, "done"),
    ]
    base[5]["parentUuid"] = "b"
    st._resolve_containers(base)
    by = {b["uuid"]: b for b in base}
    assert by["mid"]["derivedStatus"] == "done" and by["root"]["derivedStatus"] == "done"
    assert by["root"]["childProgress"] == {"done": 1, "total": 1}
    assert by["mid"]["childProgress"] == {"done": 2, "total": 2}
    assert by["lone"]["derivedStatus"] == "in_progress" and by["lone"]["childProgress"] is None
    assert (by["a"]["derivedStatus"], by["b"]["derivedStatus"]) == ("todo", "done")  # cycle members unchanged
    assert by["a"]["childProgress"] == {"done": 1, "total": 1}  # ring still reports direct children
    assert by["leaf1"]["childProgress"] is None


# ---- database --------------------------------------------------------------------------------------------------
async def proposal(sf: SF, w: Any, project: str, status: str, ideas: Any, age: int = 0, itype: str = "idea") -> str:
    async with sf() as s, s.begin():
        p = Proposal(
            companyUuid=w.c,
            projectUuid=project,
            title="pr",
            inputType=itype,
            inputUuids=ideas,
            status=status,
            createdByUuid=w.u[1],
            createdAt=datetime.datetime(2025, 1, 1) + datetime.timedelta(minutes=age),
        )
        s.add(p)
        await s.flush()
        return p.uuid


async def task(
    sf: SF, w: Any, project: str, status: str, proposal_uuid: str | None = None, idea: str | None = None
) -> None:
    async with sf() as s, s.begin():
        s.add(
            Task(
                companyUuid=w.c,
                projectUuid=project,
                title="t",
                status=status,
                createdByUuid=w.u[1],
                proposalUuid=proposal_uuid,
                ideaUuid=idea,
            )
        )


@db
async def test_task_context_rules(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    p = (await create(sf, w, 1, "P"))["uuid"]
    other = (await create(sf, w, 1, "Q"))["uuid"]
    a, b, c, d = [(await mk(sf, w, p, n))["uuid"] for n in "abcd"]
    old = await proposal(sf, w, p, "approved", [a, a, 5, "ghost"], age=1)  # dup + junk entries are ignored
    new = await proposal(sf, w, p, "approved", [a, b], age=2)
    await proposal(sf, w, p, "pending", [b])
    await proposal(sf, w, p, "rejected", [c])
    await proposal(sf, w, other, "approved", [d])  # cites an idea of another project: not honoured
    await proposal(sf, w, p, "approved", {"not": "a list"})
    await task(sf, w, p, "done", old)
    await task(sf, w, p, "open", new)
    await task(sf, w, p, "to_verify", new)
    await task(sf, w, p, "assigned", None, a)  # quick task linked to a
    await task(sf, w, p, "open", new, a)  # counted through the proposal already, not double counted
    async with sf() as s:
        got = await load_idea_task_contexts(s, w.c, [(a, p), (b, p), (c, p), (d, p)])
        assert await load_idea_task_contexts(s, w.c, []) == {}
    assert got[a].latest_approved_proposal_uuid == new and got[a].proposal_count == 2
    assert sorted(got[a].proposal_task_statuses) == ["open", "open", "to_verify"]
    assert got[a].linked_task_statuses == ["assigned"]
    assert got[b].has_pending_proposal and got[b].has_approved_proposal and got[b].proposal_count == 2
    assert got[c] == IdeaTaskContext() and got[d] == IdeaTaskContext()


@db
async def test_task_context_ignores_proposals_from_another_project_in_one_batch(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    p = (await create(sf, w, 1, "P"))["uuid"]
    other = (await create(sf, w, 1, "Q"))["uuid"]
    a = (await mk(sf, w, p, "a"))["uuid"]
    b = (await mk(sf, w, other, "b"))["uuid"]
    await proposal(sf, w, other, "pending", [a, b])  # lives in `other`, so it may only count for b
    async with sf() as s:
        got = await load_idea_task_contexts(s, w.c, [(a, p), (b, other)])
    assert got[a] == IdeaTaskContext() and got[b].has_pending_proposal and got[b].proposal_count == 1


@db
async def test_ideas_with_derived_status_counts_and_order(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    p = (await create(sf, w, 1, "P"))["uuid"]
    theme = (await mk(sf, w, p, "theme", is_container=True))["uuid"]
    k1 = (await mk(sf, w, p, "k1", parent_uuid=theme))["uuid"]
    k2 = (await mk(sf, w, p, "k2", parent_uuid=theme))["uuid"]
    solo = (await mk(sf, w, p, "solo"))["uuid"]
    async with sf() as s, s.begin():
        for n in (k1, k2):
            (await s.execute(select(Idea).where(Idea.uuid == n))).scalar_one().status = "elaborated"
        s.add(
            ReferenceArtifact(
                companyUuid=w.c,
                targetType="idea",
                targetUuid=solo,
                type="link",
                url="u",
                title="t",
                createdByType="user",
                createdByUuid=w.u[1],
            )
        )
        s.add(
            ReferenceArtifact(
                companyUuid=w.c,
                targetType="idea",
                targetUuid=solo,
                type="link",
                url="u",
                title="t",
                createdByType="user",
                createdByUuid=w.u[1],
            )
        )
        s.add(
            ReferenceArtifact(
                companyUuid=w.c,
                targetType="task",
                targetUuid=solo,
                type="link",
                url="u",
                title="t",
                createdByType="user",
                createdByUuid=w.u[1],
            )
        )
    prop = await proposal(sf, w, p, "approved", [k1], age=5)
    await task(sf, w, p, "done", prop)
    await task(sf, w, p, "open", None, solo)
    async with sf() as s:
        rows = {r["title"]: r for r in await st.get_ideas_with_derived_status(s, w.c, p)}
    assert rows["k1"]["derivedStatus"] == "done" and rows["k2"]["derivedStatus"] == "in_progress"
    assert rows["theme"]["derivedStatus"] == "in_progress" and rows["theme"]["childProgress"] == {"done": 1, "total": 2}
    assert rows["theme"]["childCount"] == 2 and rows["solo"]["childCount"] == 0
    assert rows["solo"]["referenceCount"] == 2 and rows["k1"]["referenceCount"] == 0
    assert rows["k1"]["proposalCount"] == 1 and rows["k1"]["taskCount"] == 1 and rows["solo"]["taskCount"] == 1
    assert rows["solo"]["derivedStatus"] == "in_progress"  # linked open task
    async with sf() as s:
        titles = [r["title"] for r in await st.get_ideas_with_derived_status(s, w.c, p)]
        tracker = await st.get_tracker_groups(s, w.c, p)
    assert titles == ["solo", "k2", "k1", "theme"]  # newest first
    assert tracker["counts"] == {"todo": 0, "in_progress": 3, "human_conduct_required": 0, "done": 1}
    assert [i["title"] for i in tracker["groups"]["done"]] == ["k1"]
    assert (
        tracker["groups"]["done"][0]["createdAt"].endswith("Z")
        and tracker["groups"]["done"][0]["childProgress"] is None
    )


@db
async def test_list_ideas_rows_filter_and_counts(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    p = (await create(sf, w, 1, "P"))["uuid"]
    parent = (await mk(sf, w, p, "parent"))["uuid"]
    child = (await mk(sf, w, p, "child", parent_uuid=parent))["uuid"]
    await mk(sf, w, p, "third")
    prop = await proposal(sf, w, p, "approved", [parent, child])
    closed = await proposal(sf, w, p, "closed", [parent])
    skipped = await proposal(sf, w, p, "approved", [parent], itype="other")  # not idea-rooted
    async with sf() as s, s.begin():
        for pr_uuid, n in ((prop, 2), (closed, 1), (skipped, 5)):
            for _ in range(n):
                s.add(
                    Document(
                        companyUuid=w.c,
                        projectUuid=p,
                        type="report",
                        title="r",
                        createdByUuid=w.u[1],
                        proposalUuid=pr_uuid,
                    )
                )
        s.add(Document(companyUuid=w.c, projectUuid=p, type="prd", title="x", createdByUuid=w.u[1], proposalUuid=prop))
        (await s.execute(select(Idea).where(Idea.uuid == child))).scalar_one().status = "elaborating"
    async with sf() as s:
        rows, total = await svc.list_ideas(s, w.c, p, 0, 2, None)
        elaborating, n_elab = await svc.list_ideas(s, w.c, p, 0, 10, "elaborating")
        empty, n_empty = await svc.list_ideas(s, w.c, p, 0, 10, "elaborated")
        foreign, n_foreign = await svc.list_ideas(s, w.d, p, 0, 10, None)
    assert total == 3 and [r["title"] for r in rows] == ["third", "child"]
    assert (n_elab, [r["title"] for r in elaborating]) == (1, ["child"]) and elaborating[0]["status"] == "elaborating"
    assert (empty, n_empty, foreign, n_foreign) == ([], 0, [], 0)
    full, _ = await _all(sf, w, p)
    by = {r["title"]: r for r in full}
    assert by["parent"]["reportCount"] == 3 and by["child"]["reportCount"] == 2 and by["third"]["reportCount"] == 0
    assert by["parent"]["childCount"] == 1 and by["child"]["parentUuid"] == parent and "project" not in by["parent"]
    assert by["parent"]["createdBy"]["uuid"] == w.u[1]


async def _all(sf: SF, w: Any, p: str) -> tuple[list[dict[str, Any]], int]:
    async with sf() as s:
        return await svc.list_ideas(s, w.c, p, 0, 10, None)


@db
async def test_get_idea_lineage_children_and_reports(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    p = (await create(sf, w, 1, "P"))["uuid"]
    root = (await mk(sf, w, p, "root"))["uuid"]
    kid = (await mk(sf, w, p, "kid", parent_uuid=root))["uuid"]
    grand = (await mk(sf, w, p, "grand", parent_uuid=kid))["uuid"]
    second = (await mk(sf, w, p, "second", parent_uuid=root))["uuid"]
    prop = await proposal(sf, w, p, "approved", [root])
    pending = await proposal(sf, w, p, "pending", [root])
    async with sf() as s, s.begin():
        s.add(
            Document(
                companyUuid=w.c,
                projectUuid=p,
                type="report",
                title="old",
                content="c1",
                createdByUuid=w.u[2],
                proposalUuid=prop,
                createdAt=datetime.datetime(2025, 1, 1),
            )
        )
        s.add(
            Document(
                companyUuid=w.c,
                projectUuid=p,
                type="report",
                title="new",
                content=None,
                createdByUuid=w.u[1],
                proposalUuid=prop,
                createdAt=datetime.datetime(2025, 2, 1),
            )
        )
        s.add(
            Document(
                companyUuid=w.c,
                projectUuid=p,
                type="report",
                title="hidden",
                createdByUuid=w.u[1],
                proposalUuid=pending,
            )
        )
        (await s.execute(select(Idea).where(Idea.uuid == second))).scalar_one().status = "elaborating"
    async with sf() as s:
        out = await svc.get_idea(s, w.c, root)
        leaf = await svc.get_idea(s, w.c, grand)
        none = await svc.get_idea(s, w.c, "nope")
        foreign = await svc.get_idea(s, w.d, root)
    assert none is None and foreign is None and out is not None and leaf is not None
    assert out["project"]["uuid"] == p and out["parent"] is None and out["parentUuid"] is None
    assert [c["title"] for c in out["children"]] == ["kid", "second"]
    assert [(c["status"], c["derivedStatus"]) for c in out["children"]] == [
        ("open", "todo"),
        ("elaborating", "in_progress"),
    ]
    assert out["descendantUuids"] == [kid, second, grand]
    assert [r["title"] for r in out["reports"]] == ["new", "old"]  # newest first; pending proposal's report hidden
    assert out["reports"][0]["content"] is None and out["reports"][1]["content"] == "c1"
    assert out["reports"][1]["createdBy"] == {"type": "user", "uuid": w.u[2], "name": "u3@example.test"}
    assert set(out["reports"][0]) == {
        "uuid",
        "type",
        "title",
        "version",
        "proposalUuid",
        "createdBy",
        "createdAt",
        "updatedAt",
        "content",
    }
    assert leaf["parent"] == {"uuid": kid, "title": "kid", "status": "open"} and leaf["children"] == []
    assert leaf["descendantUuids"] == [] and leaf["reports"] == []
