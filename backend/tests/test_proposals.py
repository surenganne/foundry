"""Phase 5, proposals part 1: reads, validation, creation (HTTP pinned by golden 63)."""

from typing import Any

import pytest
from sqlalchemy import select

from app.core.errors import ApiError
from app.models.schema import Idea, Proposal, Task
from app.services import proposals as svc
from app.services.project_access import AccessScope
from app.services.project_group_mutation import group_auth
from tests.conftest import ADMIN_URL
from tests.test_idea_claim import claim
from tests.test_ideas import bad, mk
from tests.test_project_groups import SF, U, _world
from tests.test_projects import create

pytestmark = pytest.mark.skipif(not ADMIN_URL, reason="FOUNDRY_TEST_DATABASE_URL not set")

LONG = "x" * 100


def task(uuid: str, title: str, **kw: Any) -> dict[str, Any]:
    return {
        "uuid": uuid,
        "title": title,
        "description": "d",
        "priority": "high",
        "storyPoints": 1,
        "acceptanceCriteriaItems": [{"description": "ok"}],
    } | kw


async def mkprop(sf: SF, w: Any, p: str, **kw: Any) -> dict[str, Any]:
    args: dict[str, Any] = {
        "company_uuid": w.c,
        "project_uuid": p,
        "title": "Prop",
        "description": "desc",
        "input_type": "idea",
        "input_uuids": [],
        "document_drafts": None,
        "task_drafts": None,
        "created_by_uuid": w.u[1],
        "created_by_type": "user",
    } | kw
    async with sf() as s:
        return await svc.create_proposal(s, **args)


async def issues(sf: SF, w: Any, proposal: str) -> dict[str, list[dict[str, Any]]]:
    async with sf() as s:
        out = (await svc.validate_proposal(s, w.c, proposal))["issues"]
    grouped: dict[str, list[dict[str, Any]]] = {}
    for i in out:
        grouped.setdefault(i["id"], []).append(i)
    return grouped


def test_dependency_cycles() -> None:
    a, b, c = task("a", "A", dependsOnDraftUuids=["b"]), task("b", "B", dependsOnDraftUuids=["c"]), task("c", "C")
    assert svc.find_dependency_cycles([a, b, c]) == []
    c["dependsOnDraftUuids"] = ["a"]
    assert svc.find_dependency_cycles([a, b, c]) == ["A -> B -> C -> A"]
    c["dependsOnDraftUuids"] = ["c", "ghost"]  # self and unknown edges are ignored by the cycle search
    assert svc.find_dependency_cycles([a, b, c]) == []
    two = [task("x", "X", dependsOnDraftUuids=["y"]), task("y", "Y", dependsOnDraftUuids=["x"])]
    assert svc.find_dependency_cycles(two) == ["X -> Y -> X"]


async def test_create_assigns_draft_uuids_and_shapes_response(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    p = (await create(sf, w, 1, "P"))["uuid"]
    out = await mkprop(
        sf,
        w,
        p,
        document_drafts=[
            {"type": "prd", "title": "d", "content": "c"},
            {"uuid": "keep", "type": "prd", "title": "e", "content": ""},
        ],
        task_drafts=[{"title": "t", "uuid": ""}],
    )
    uuids = [d["uuid"] for d in out["documentDrafts"]]
    assert len(uuids[0]) == 36 and uuids[1] == "keep" and len(out["taskDrafts"][0]["uuid"]) == 36  # "" is replaced
    assert (out["status"], out["createdByType"], out["review"]) == ("draft", "user", None)
    assert out["createdBy"] is not None and out["createdBy"]["uuid"] == w.u[1]
    bare = await mkprop(sf, w, p, title="bare")
    assert bare["documentDrafts"] is None and bare["taskDrafts"] is None


async def test_container_idea_cannot_create_a_proposal(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    p = (await create(sf, w, 1, "P"))["uuid"]
    plain = (await mk(sf, w, p, "plain"))["uuid"]
    box = (await mk(sf, w, p, "box", is_container=True))["uuid"]
    await mkprop(sf, w, p, input_uuids=[plain])
    async with sf() as s:
        await bad(
            svc.create_proposal(
                s,
                company_uuid=w.c,
                project_uuid=p,
                title="t",
                description=None,
                input_type="idea",
                input_uuids=[plain, box],
                document_drafts=None,
                task_drafts=None,
                created_by_uuid=w.u[1],
            ),
            400,
            svc.CONTAINER_PROPOSAL_BLOCKED_MESSAGE,
        )
        rows = (await s.execute(select(Proposal))).scalars().all()
        assert [x.title for x in rows if x.companyUuid == w.c] == ["Prop"]  # nothing written for the refused one


async def test_validate_reports_every_rule(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    p = (await create(sf, w, 1, "P"))["uuid"]
    unresolved = (await mk(sf, w, p, "Raw"))["uuid"]
    empty = await mkprop(sf, w, p, title="empty", description=" ")
    got = await issues(sf, w, empty["uuid"])
    assert set(got) == {"E1", "E3", "E4", "W1", "W5"}  # no drafts and no inputs
    assert got["E4"][0]["message"] == "Proposal must have at least one input (idea or other source)"

    drafts = [
        task("t1", "One", dependsOnDraftUuids=["t2", "ghost"], kind="verification"),
        task("t2", "Two", dependsOnDraftUuids=["t1", "t2"]),
        {"uuid": "t3", "title": "Three"},
    ]
    full = await mkprop(
        sf,
        w,
        p,
        input_uuids=[unresolved],
        document_drafts=[
            {"type": "prd", "title": "short", "content": "tiny"},
            {"type": "tech_design", "title": "ok", "content": LONG},
        ],
        task_drafts=drafts,
    )
    got = await issues(sf, w, full["uuid"])
    assert [i["field"] for i in got["E2"]] == ["short"]
    assert got["E5"][0]["message"] == 'Input idea "Raw" has unresolved elaboration (status: null)'
    assert "W1" not in got and "W5" not in got
    assert [i["field"] for i in got["W2"]] == ["Three"] and [i["field"] for i in got["E-AC"]] == ["Three"]
    assert got["E-DEP-SELF"][0]["message"] == 'Task draft "Two" depends on itself'
    assert 'unknown draft UUID "ghost"' in got["E-DEP-UNKNOWN"][0]["message"]
    assert got["E-DEP-CYCLE"][0]["params"] == {"cycle": "One -> Two -> One"}
    assert "W4" not in got  # some draft declares dependencies
    assert "I-KIND" not in got and got["W-IMPL"][0]["level"] == "warning"  # kinds declared, none implementation
    assert [i["field"] for i in got["I1"]] == ["Three"] and [i["field"] for i in got["I2"]] == ["Three"]
    async with sf() as s:
        assert (await svc.validate_proposal(s, w.c, full["uuid"]))["valid"] is False
        await bad(svc.validate_proposal(s, w.c, "ghost"), 404, "Proposal not found")
        await bad(svc.validate_proposal(s, w.d, full["uuid"]), 404, "Proposal not found")


async def test_validate_clean_proposal_and_kind_hints(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    p = (await create(sf, w, 1, "P"))["uuid"]
    idea = (await mk(sf, w, p, "Ready"))["uuid"]
    async with sf() as s, s.begin():
        (await s.execute(select(Idea).where(Idea.uuid == idea))).scalar_one().elaborationStatus = "resolved"
    docs = [{"type": "tech_design", "title": "d", "content": LONG}]
    good = await mkprop(
        sf,
        w,
        p,
        input_uuids=[idea],
        document_drafts=docs,
        task_drafts=[task("a", "A", kind="implementation"), task("b", "B", dependsOnDraftUuids=["a"])],
    )
    async with sf() as s:
        out = await svc.validate_proposal(s, w.c, good["uuid"])
    assert out["valid"] is True and [i["id"] for i in out["issues"]] == []
    nokind = await mkprop(sf, w, p, input_uuids=[idea], document_drafts=docs, task_drafts=[task("a", "A")])
    got = await issues(sf, w, nokind["uuid"])
    assert list(got) == ["I-KIND"] and "implementation, verification, docs, other" in got["I-KIND"][0]["message"]


async def test_list_filter_idea_lookup_section_and_summary(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    p = (await create(sf, w, 1, "P"))["uuid"]
    other = (await create(sf, w, 1, "Q"))["uuid"]
    a = await mkprop(
        sf,
        w,
        p,
        title="A",
        input_uuids=["idea-1"],
        document_drafts=[{"type": "prd", "title": "d", "content": "abc"}],
        task_drafts=[task("t", "T", dependsOnDraftUuids=["x"])],
    )
    b = await mkprop(sf, w, p, title="B", input_uuids=["idea-2"])
    await mkprop(sf, w, other, title="elsewhere", input_uuids=["idea-1"])
    async with sf() as s, s.begin():
        row = (await s.execute(select(Proposal).where(Proposal.uuid == b["uuid"]))).scalar_one()
        row.status, row.reviewedByUuid, row.reviewNote = "approved", w.u[2], "good"
        s.add(Task(companyUuid=w.c, projectUuid=p, title="t1", createdByUuid=w.u[1], proposalUuid=b["uuid"]))
        s.add(Task(companyUuid=w.c, projectUuid=p, title="t2", createdByUuid=w.u[1], proposalUuid=b["uuid"]))
    async with sf() as s:
        rows, total = await svc.list_proposals(s, w.c, p, 0, 20, None)
        assert total == 2 and [r["title"] for r in rows] == ["B", "A"]  # newest first
        assert rows[0]["review"]["reviewedBy"]["uuid"] == w.u[2] and rows[0]["review"]["reviewNote"] == "good"
        assert [r["title"] for r in (await svc.list_proposals(s, w.c, p, 0, 20, "approved"))[0]] == ["B"]
        assert [r["title"] for r in await svc.get_proposals_by_idea_uuid(s, w.c, p, "idea-1")] == ["A"]
        assert await svc.get_project_proposals(s, w.c, p) == [
            {"uuid": b["uuid"], "title": "B", "sequenceNumber": 1, "taskCount": 2}
        ]
        detail = await svc.get_proposal(s, w.c, a["uuid"])
        assert detail is not None and detail["project"] == {"uuid": p, "name": "P"}
        assert await svc.get_proposal(s, w.d, a["uuid"]) is None
        basic = await svc.get_proposal_section(s, w.c, a["uuid"], "basic")
        assert basic is not None and basic["section"] == "basic" and "documentDrafts" not in basic
        assert basic["documentDraftIndex"][0]["contentLength"] == 3 and basic["taskDraftCount"] == 1
        assert basic["taskDraftIndex"][0]["acceptanceCriteriaCount"] == 1
        assert basic["taskDraftIndex"][0]["dependsOnDraftUuids"] == ["x"] and "kind" not in basic["taskDraftIndex"][0]
        docs = await svc.get_proposal_section(s, w.c, a["uuid"], "documents")
        assert docs is not None and "taskDrafts" not in docs and docs["documentDrafts"][0]["content"] == "abc"
        full = await svc.get_proposal_section(s, w.c, a["uuid"], "full")
        assert full is not None and full["section"] == "full" and full["taskDrafts"] is not None
        assert await svc.get_proposal_section(s, w.c, "ghost", "basic") is None


async def test_availability_and_assignee_checks(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    pub = (await create(sf, w, 1, "Pub"))["uuid"]
    hidden = (await create(sf, w, 2, "Hidden", visibility="private"))["uuid"]
    one = (await mk(sf, w, pub, "one"))["uuid"]
    two = (await mk(sf, w, pub, "two"))["uuid"]
    await mkprop(sf, w, pub, title="visible", input_uuids=[one])
    await mkprop(sf, w, hidden, title="secret", input_uuids=[two], created_by_uuid=w.u[2])
    async with sf() as s:
        scope = AccessScope(s, group_auth(w.c, U(w, 3)))  # u3 sees the public project only
        got = await svc.check_ideas_availability(s, scope, [one, two])
    assert got["available"] is False
    assert [(x["uuid"], x["proposalTitle"]) for x in got["usedIdeas"]] == [(one, "visible")]
    async with sf() as s:
        free = await svc.check_ideas_availability(s, AccessScope(s, group_auth(w.c, U(w, 3))), ["free"])
        assert free == {"available": True, "usedIdeas": []}
    await claim(sf, w, one, "user", w.u[1])
    async with sf() as s:
        ok = await svc.check_ideas_assignee(s, w.c, [one], w.u[1], "user")
        assert ok == {"valid": True, "unassignedIdeas": []}
        no = await svc.check_ideas_assignee(s, w.c, [one, two], w.u[1], "user")
        assert no == {"valid": False, "unassignedIdeas": [two]}  # `two` has no assignee
        assert (await svc.check_ideas_assignee(s, w.c, [one], w.u[1], "agent"))["valid"] is False  # type must match
        with pytest.raises(ApiError):
            await svc.validate_proposal(s, w.c, "nope")


# ---- part 2 ----------------------------------------------------------------------------------------------------------
async def prop_row(sf: SF, uuid: str) -> Proposal:
    async with sf() as s:
        return (await s.execute(select(Proposal).where(Proposal.uuid == uuid))).scalar_one()


def test_acceptance_criteria_normalisation() -> None:
    n = svc.normalize_acceptance_criteria
    assert n(None) == [] and n([]) == [] and n("x") == []
    assert n([{"description": "  a  "}, {"description": "   "}, {"description": "b", "required": False}, 5, {}]) == [
        {"description": "a", "required": True},
        {"description": "b", "required": False},
    ]


async def test_update_content_flags_and_missing(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    p = (await create(sf, w, 1, "P"))["uuid"]
    pr = await mkprop(
        sf, w, p, title="T", description="d", document_drafts=[{"type": "prd", "title": "x", "content": "y"}]
    )
    async with sf() as s:
        same = await svc.update_proposal_content(s, w.c, pr["uuid"], title="")  # empty title is ignored (JS truthiness)
        assert same["title"] == "T" and same["description"] == "d" and same["project"]["name"] == "P"
        out = await svc.update_proposal_content(
            s, w.c, pr["uuid"], title="New", description=None, set_description=True, set_document_drafts=True
        )
        assert (out["title"], out["description"], out["documentDrafts"]) == ("New", None, None)
        with pytest.raises(ApiError) as e:
            await svc.update_proposal_content(s, w.d, pr["uuid"], title="x")
        assert e.value.status == 404


async def test_lifecycle_submit_reject_close_delete(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    p = (await create(sf, w, 1, "P"))["uuid"]
    idea = (await mk(sf, w, p, "Ready"))["uuid"]
    async with sf() as s, s.begin():
        (await s.execute(select(Idea).where(Idea.uuid == idea))).scalar_one().elaborationStatus = "resolved"
    docs = [{"type": "tech_design", "title": "d", "content": LONG}]
    bad_one = await mkprop(sf, w, p, input_uuids=[idea])
    async with sf() as s:
        with pytest.raises(ApiError) as e:
            await svc.submit_proposal(s, w.c, bad_one["uuid"])
    assert e.value.status == 400 and str(e.value.message).startswith(
        "Proposal validation failed:\n[error] Proposal must"
    )
    good = await mkprop(
        sf, w, p, input_uuids=[idea], document_drafts=docs, task_drafts=[task("a", "A", kind="implementation")]
    )
    async with sf() as s:
        sub = await svc.submit_proposal(s, w.c, good["uuid"])
        assert sub["status"] == "pending"
        await bad(svc.submit_proposal(s, w.c, good["uuid"]), 400, "Only draft proposals can be submitted for review")
        await bad(svc.submit_proposal(s, w.c, "ghost"), 404, "Proposal not found")
        rej = await svc.reject_proposal(s, w.c, good["uuid"], w.u[2], "needs work")
        assert rej["status"] == "draft" and rej["review"]["reviewNote"] == "needs work"
        assert rej["review"]["reviewedBy"]["uuid"] == w.u[2] and rej["review"]["reviewedAt"] is not None
        closed = await svc.close_proposal(s, w.c, good["uuid"], w.u[1], "dup")
        assert closed["status"] == "closed" and closed["review"]["reviewNote"] == "dup"
        await svc.delete_proposal(s, w.c, good["uuid"])
        await bad(svc.delete_proposal(s, w.c, good["uuid"]), 404, "Proposal not found")
        with pytest.raises(ApiError):
            await svc.reject_proposal(s, w.d, bad_one["uuid"], w.u[1], "x")  # company scoped


async def test_draft_editing(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    p = (await create(sf, w, 1, "P"))["uuid"]
    pr = (await mkprop(sf, w, p))["uuid"]
    async with sf() as s:
        d1 = await svc.add_document_draft(s, w.c, pr, {"type": "prd", "title": "d1", "content": "c"})
        doc_uuid = d1["documentDrafts"][0]["uuid"]
        upd = await svc.update_document_draft(s, w.c, pr, doc_uuid, {"title": "d1b"})
        assert upd["documentDrafts"][0] == {"type": "prd", "title": "d1b", "content": "c", "uuid": doc_uuid}
        await bad(svc.update_document_draft(s, w.c, pr, "ghost", {}), 404, "Document draft not found")
        gone = await svc.remove_document_draft(s, w.c, pr, doc_uuid)
        assert gone["documentDrafts"] is None  # empty list is stored as JSON null

        await bad(svc.add_task_draft(s, w.c, pr, {"title": "t"}), 400, svc.ACCEPTANCE_CRITERIA_REQUIRED_MESSAGE)
        await bad(
            svc.add_task_draft(s, w.c, pr, {"title": "t", "acceptanceCriteriaItems": [{"description": " "}]}),
            400,
            svc.ACCEPTANCE_CRITERIA_REQUIRED_MESSAGE,
        )
        a = await svc.add_task_draft(s, w.c, pr, {"title": "A", "acceptanceCriteriaItems": [{"description": " ok "}]})
        a_uuid = a["taskDrafts"][0]["uuid"]
        assert a["taskDrafts"][0]["acceptanceCriteriaItems"] == [{"description": "ok", "required": True}]
        b = await svc.add_task_draft(
            s,
            w.c,
            pr,
            {"title": "B", "acceptanceCriteriaItems": [{"description": "x"}], "dependsOnDraftUuids": [a_uuid, "keep"]},
        )
        b_uuid = b["taskDrafts"][1]["uuid"]
        kept = await svc.update_task_draft(s, w.c, pr, b_uuid, {"priority": "low"})  # AC omitted: unchanged
        assert kept["taskDrafts"][1]["acceptanceCriteriaItems"] == [{"description": "x", "required": True}]
        await bad(
            svc.update_task_draft(s, w.c, pr, b_uuid, {"acceptanceCriteriaItems": []}),
            400,
            svc.ACCEPTANCE_CRITERIA_REQUIRED_MESSAGE,
        )
        await bad(svc.update_task_draft(s, w.c, pr, "ghost", {"title": "x"}), 404, "Task draft not found")
        left = await svc.remove_task_draft(s, w.c, pr, a_uuid)
        assert [t["title"] for t in left["taskDrafts"]] == ["B"]
        assert left["taskDrafts"][0]["dependsOnDraftUuids"] == ["keep"]  # the edge to A is gone
        empty = await svc.remove_task_draft(s, w.c, pr, b_uuid)
        assert empty["taskDrafts"] is None


async def test_draft_edits_need_a_draft_proposal(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    p = (await create(sf, w, 1, "P"))["uuid"]
    pr = (await mkprop(sf, w, p))["uuid"]
    async with sf() as s, s.begin():
        (await s.execute(select(Proposal).where(Proposal.uuid == pr))).scalar_one().status = "pending"
    async with sf() as s:
        await bad(svc.add_document_draft(s, w.c, pr, {"title": "x"}), 400, "Proposal not found or not in draft status")
    async with sf() as s:
        await bad(svc.add_document_draft(s, w.d, "ghost", {"title": "x"}), 400, "not in draft status")
    assert (await prop_row(sf, pr)).documentDrafts is None


async def test_http_reject_and_close(session_factory: SF) -> None:
    """Auth/session overridden: pins route order, permissions and the reject activity."""
    import httpx

    from app.auth.context import AgentAuthContext, UserAuthContext
    from app.auth.dependencies import get_session, require_auth
    from tests.conftest import make_app
    from tests.test_ideas import acts

    sf = session_factory
    w = await _world(sf)
    p = (await create(sf, w, 1, "P"))["uuid"]
    pr = (await mkprop(sf, w, p))["uuid"]
    app = make_app()

    async def _session() -> Any:
        async with sf() as s:
            yield s

    def agent(perms: list[str]) -> AgentAuthContext:
        return AgentAuthContext(
            company_uuid=w.c, actor_uuid="agent-1", agent_name="bot", permissions=perms, owner_uuid=w.u[1]
        )

    who: dict[str, Any] = {"auth": UserAuthContext(company_uuid=w.c, actor_uuid=w.u[1])}
    app.dependency_overrides[get_session] = _session
    app.dependency_overrides[require_auth] = lambda: who["auth"]
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        r = await c.post(f"/api/proposals/{pr}/reject", json={"reviewNote": "x"})
        assert r.status_code == 400 and r.json()["error"]["message"] == "Can only reject pending proposals"
        async with sf() as s, s.begin():
            (await s.execute(select(Proposal).where(Proposal.uuid == pr))).scalar_one().status = "pending"
        blank = await c.post(f"/api/proposals/{pr}/reject", json={"reviewNote": "  "})
        assert blank.status_code == 422 and blank.json()["error"]["details"] == {
            "reviewNote": "Review note is required when rejecting"
        }
        assert (await c.post(f"/api/proposals/{pr}/close", json={})).status_code == 422
        ok = await c.post(f"/api/proposals/{pr}/reject", json={"reviewNote": " redo "})
        assert ok.status_code == 200 and ok.json()["data"]["status"] == "draft"
        assert (await acts(sf, pr))[-1] == ("rejected_to_draft", {"reviewNote": "redo"})
        async with sf() as s, s.begin():
            (await s.execute(select(Proposal).where(Proposal.uuid == pr))).scalar_one().status = "pending"
        who["auth"] = AgentAuthContext(
            company_uuid=w.c, actor_uuid="agent-1", agent_name="bot", permissions=["proposal:write"], owner_uuid=w.u[1]
        )
        denied = await c.post(f"/api/proposals/{pr}/close", json={"reviewNote": "n"})
        assert denied.status_code == 403 and denied.json()["error"]["message"] == "Missing permission: proposal:admin"
        who["auth"] = AgentAuthContext(
            company_uuid=w.c, actor_uuid="agent-1", agent_name="bot", permissions=["proposal:admin"], owner_uuid=w.u[1]
        )
        closed = await c.post(f"/api/proposals/{pr}/close", json={"reviewNote": "n"})
        assert closed.status_code == 200 and closed.json()["data"]["status"] == "closed"
        assert (await c.post("/api/proposals/ghost/close", json={"reviewNote": "n"})).status_code == 404


async def test_approve_materializes_and_revoke_undoes(session_factory: SF) -> None:
    from app.models.schema import AcceptanceCriterion, Document, TaskDependency

    sf = session_factory
    w = await _world(sf)
    p = (await create(sf, w, 1, "P"))["uuid"]
    pr = await mkprop(
        sf,
        w,
        p,
        document_drafts=[{"uuid": "d1", "type": "prd", "title": "Doc", "content": "c"}],
        task_drafts=[
            task(
                "t1",
                "One",
                acceptanceCriteriaItems=[
                    {"description": "a"},
                    {"description": "  "},
                    {"description": "b", "required": False},
                ],
            ),
            task("t2", "Two", dependsOnDraftUuids=["t1", "ghost"]),
        ],
    )
    async with sf() as s:
        await bad(svc.revoke_proposal(s, w.c, pr["uuid"], w.u[1], None), 400, "Only approved")
    async with sf() as s, s.begin():
        (await s.execute(select(Proposal).where(Proposal.uuid == pr["uuid"]))).scalar_one().status = "pending"
    async with sf() as s:
        out = await svc.approve_proposal(s, w.c, pr["uuid"], w.u[1], "ship it")
        assert out["status"] == "approved" and out["review"]["reviewNote"] == "ship it"
        assert [m["draftUuid"] for m in out["materializedTasks"]] == ["t1", "t2"]
        assert [m["title"] for m in out["materializedDocuments"]] == ["Doc"]
    async with sf() as s:
        t1, t2 = [m["taskUuid"] for m in out["materializedTasks"]]
        deps = (await s.execute(select(TaskDependency))).scalars().all()
        assert [(d.taskUuid, d.dependsOnUuid) for d in deps] == [(t2, t1)]  # unknown draft uuids are skipped
        crit = (
            (
                await s.execute(
                    select(AcceptanceCriterion)
                    .where(AcceptanceCriterion.taskUuid == t1)
                    .order_by(AcceptanceCriterion.sortOrder)
                )
            )
            .scalars()
            .all()
        )
        assert [(c.description, c.required, c.sortOrder) for c in crit] == [("a", True, 0), ("b", False, 1)]
        doc = (await s.execute(select(Document).where(Document.proposalUuid == pr["uuid"]))).scalar_one()
        assert doc.version == 1 and doc.content == "c"
        task_row = (await s.execute(select(Task).where(Task.uuid == t1))).scalar_one()
        assert task_row.status == "open" and task_row.priority == "high" and task_row.proposalUuid == pr["uuid"]
    async with sf() as s:
        res = await svc.revoke_proposal(s, w.c, pr["uuid"], w.u[2], "undo")
        assert res["proposalUuid"] == pr["uuid"] and len(res["closedTasks"]) == 2 and len(res["deletedDocuments"]) == 1
    async with sf() as s:
        assert {t.status for t in (await s.execute(select(Task).where(Task.proposalUuid == pr["uuid"]))).scalars()} == {
            "closed"
        }
        assert (await s.execute(select(Document))).first() is None
        assert len((await s.execute(select(TaskDependency))).scalars().all()) == 1  # internal edge kept for history
        back = await prop_row(sf, pr["uuid"])
        assert back.status == "draft" and back.reviewNote == "undo" and back.reviewedByUuid == w.u[2]
        await bad(svc.revoke_proposal(s, w.c, pr["uuid"], w.u[1], None), 400, "Only approved")


async def test_approve_rejects_draft_with_only_blank_criteria(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    p = (await create(sf, w, 1, "P"))["uuid"]
    pr = await mkprop(sf, w, p, task_drafts=[task("t1", "Bad", acceptanceCriteriaItems=[{"description": " "}])])
    async with sf() as s:
        await bad(svc.approve_proposal(s, w.c, pr["uuid"], w.u[1], None), 400, 'Task draft "Bad"')
    async with sf() as s:
        assert (await s.execute(select(Task))).first() is None
        assert (await prop_row(sf, pr["uuid"])).status != "approved"


async def test_http_approve_and_revoke(session_factory: SF) -> None:
    import httpx

    from app.auth.context import AgentAuthContext, UserAuthContext
    from app.auth.dependencies import get_session, require_auth
    from tests.conftest import make_app
    from tests.test_ideas import acts

    sf = session_factory
    w = await _world(sf)
    p = (await create(sf, w, 1, "P"))["uuid"]
    pr = (await mkprop(sf, w, p, task_drafts=[task("t1", "One")]))["uuid"]
    app = make_app()

    async def _session() -> Any:
        async with sf() as s:
            yield s

    who: dict[str, Any] = {"auth": UserAuthContext(company_uuid=w.c, actor_uuid=w.u[1])}
    app.dependency_overrides[get_session] = _session
    app.dependency_overrides[require_auth] = lambda: who["auth"]
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        early = await c.post(f"/api/proposals/{pr}/approve", json={})
        assert early.status_code == 400 and early.json()["error"]["message"] == "Can only approve pending proposals"
        assert (await c.post(f"/api/proposals/{pr}/revoke", json={})).json()["error"]["message"] == (
            "Can only revoke approved proposals"
        )
        async with sf() as s, s.begin():
            (await s.execute(select(Proposal).where(Proposal.uuid == pr))).scalar_one().status = "pending"
        who["auth"] = AgentAuthContext(
            company_uuid=w.c, actor_uuid="agent-1", agent_name="bot", permissions=["proposal:write"], owner_uuid=w.u[1]
        )
        assert (await c.post(f"/api/proposals/{pr}/approve", json={})).status_code == 403
        who["auth"] = UserAuthContext(company_uuid=w.c, actor_uuid=w.u[1])
        bad_note = await c.post(f"/api/proposals/{pr}/approve", json={"reviewNote": 5})
        assert bad_note.status_code == 422
        ok = await c.post(f"/api/proposals/{pr}/approve", json={"reviewNote": "go"})
        body = ok.json()["data"]
        assert ok.status_code == 200 and body["status"] == "approved" and len(body["materializedTasks"]) == 1
        assert "materializedDocuments" not in body
        assert (await acts(sf, pr))[-1] == ("approved", {"reviewNote": "go"})
        out = await c.post(f"/api/proposals/{pr}/revoke", json={"reviewNote": "no"})
        assert out.status_code == 200 and len(out.json()["data"]["closedTasks"]) == 1
        assert (await acts(sf, pr))[-1] == (
            "revoked",
            {"reviewNote": "no", "closedTaskCount": 1, "deletedDocumentCount": 0},
        )


async def test_dashboard_proposal_requires_assigned_ideas_but_rest_does_not(session_factory: SF) -> None:
    from app.auth.context import UserAuthContext
    from tests.test_notifications import _client

    sf = session_factory
    w = await _world(sf)
    p = (await create(sf, w, 1, "P"))["uuid"]
    idea = (await mk(sf, w, p, "unassigned"))["uuid"]
    c, _ = await _client(sf, UserAuthContext(company_uuid=w.c, actor_uuid=w.u[1]))
    body = {"title": "T", "inputType": "idea", "inputUuids": [idea]}
    denied = await c.post(f"/api/projects/{p}/proposals", json=body, headers={"X-Foundry-Client": "dashboard"})
    assert denied.status_code == 400 and "assigned to you" in denied.text
    assert (await c.post(f"/api/projects/{p}/proposals", json=body)).status_code == 200  # plain REST: legacy behaviour


async def test_materialized_endpoint_lists_open_tasks_and_documents(session_factory: SF) -> None:
    from app.auth.context import UserAuthContext
    from tests.test_notifications import _client

    sf = session_factory
    w = await _world(sf)
    p = (await create(sf, w, 1, "P"))["uuid"]
    prop = await mkprop(sf, w, p, title="bare")
    c, _ = await _client(sf, UserAuthContext(company_uuid=w.c, actor_uuid=w.u[1]))
    got = await c.get(f"/api/proposals/{prop['uuid']}/materialized")
    assert got.status_code == 200 and got.json()["data"] == {"tasks": [], "documents": []}
