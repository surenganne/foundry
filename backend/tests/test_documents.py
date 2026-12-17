"""Phase 5, documents: list / create / update / delete and report side effects (HTTP pinned by golden 62)."""

from typing import Any

import pytest
from sqlalchemy import select

from app.models.schema import Activity, Document, Proposal
from app.services import documents as svc
from tests.conftest import ADMIN_URL
from tests.test_ideas import acts
from tests.test_project_groups import SF, _world
from tests.test_projects import create

pytestmark = pytest.mark.skipif(not ADMIN_URL, reason="FOUNDRY_TEST_DATABASE_URL not set")


async def mkdoc(sf: SF, w: Any, p: str, title: str = "Doc", doc_type: str = "prd", **kw: Any) -> dict[str, Any]:
    args: dict[str, Any] = {
        "company_uuid": w.c,
        "project_uuid": p,
        "doc_type": doc_type,
        "title": title,
        "content": "body",
        "created_by_uuid": w.u[1],
    } | kw
    async with sf() as s:
        return await svc.create_document(s, **args)


async def test_create_shape_list_filter_and_order(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    p = (await create(sf, w, 1, "P"))["uuid"]
    other = (await create(sf, w, 1, "Q"))["uuid"]
    a = await mkdoc(sf, w, p, "A")
    assert a["version"] == 1 and a["content"] == "body" and a["proposalUuid"] is None and "project" not in a
    assert a["createdBy"] is not None and a["createdBy"]["uuid"] == w.u[1]
    b = await mkdoc(sf, w, p, "B", "tech_design", content=None)
    assert b["content"] is None
    await mkdoc(sf, w, other, "elsewhere")
    async with sf() as s:
        rows, total = await svc.list_documents(s, w.c, p, 0, 20, None)
        assert total == 2 and [r["title"] for r in rows] == ["B", "A"]  # newest update first
        assert all("content" not in r for r in rows)
        only, n = await svc.list_documents(s, w.c, p, 0, 20, "prd")
        assert n == 1 and only[0]["uuid"] == a["uuid"]
        page, total = await svc.list_documents(s, w.c, p, 1, 1, None)
        assert total == 2 and [r["title"] for r in page] == ["A"]
        assert (await svc.list_documents(s, w.d, p, 0, 20, None))[1] == 0  # company scoped


async def test_get_update_delete(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    p = (await create(sf, w, 1, "Proj"))["uuid"]
    d = await mkdoc(sf, w, p, "Old")
    async with sf() as s:
        got = await svc.get_document(s, w.c, d["uuid"])
        assert got is not None and got["project"] == {"uuid": p, "name": "Proj"} and got["content"] == "body"
        assert await svc.get_document(s, w.d, d["uuid"]) is None
        row = await svc.get_document_row(s, w.c, d["uuid"])
        assert row is not None
        before = row.updatedAt
        same = await svc.update_document(s, row, title=None, content=None, set_content=False, increment_version=False)
        assert same["version"] == 1 and same["title"] == "Old" and same["content"] == "body"
        assert row.updatedAt > before  # an empty update still bumps updatedAt (Prisma @updatedAt)
        out = await svc.update_document(s, row, title="New", content=None, set_content=True, increment_version=True)
        assert (out["title"], out["content"], out["version"]) == ("New", None, 2)
        assert out["project"]["name"] == "Proj"
        await svc.delete_document(s, row)
        assert await svc.get_document(s, w.c, d["uuid"]) is None


async def test_report_side_effects_only_for_idea_rooted_proposals(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    p = (await create(sf, w, 1, "P"))["uuid"]
    async with sf() as s, s.begin():
        rooted = Proposal(
            companyUuid=w.c, projectUuid=p, title="r", inputType="idea", inputUuids=["idea-1", "idea-2"],
            createdByUuid=w.u[1],
        )  # fmt: skip
        doc_input = Proposal(
            companyUuid=w.c, projectUuid=p, title="d", inputType="document", inputUuids=["x"], createdByUuid=w.u[1]
        )
        s.add_all([rooted, doc_input])
        await s.flush()
        rooted_uuid, doc_uuid = rooted.uuid, doc_input.uuid
    rep = await mkdoc(sf, w, p, "Report", "report", proposal_uuid=rooted_uuid)
    assert await acts(sf, "idea-1") == [
        ("report_created", {"reportUuid": rep["uuid"], "proposalUuid": rooted_uuid, "reportTitle": "Report"})
    ]
    assert await acts(sf, "idea-2") == []  # only the first input idea is credited
    async with sf() as s:
        actor = (await s.execute(select(Activity).where(Activity.targetUuid == "idea-1"))).scalar_one()
        assert (actor.actorType, actor.actorUuid) == ("user", w.u[1])
    await mkdoc(sf, w, p, "r2", "report", proposal_uuid=doc_uuid)  # document-rooted: no idea to credit
    await mkdoc(sf, w, p, "r3", "report")  # no proposal
    await mkdoc(sf, w, p, "prd", "prd", proposal_uuid=rooted_uuid)  # not a report
    async with sf() as s:
        n = (await s.execute(select(Activity).where(Activity.action == "report_created"))).scalars().all()
        assert len(n) == 1


async def test_list_by_proposals_includes_content(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    p = (await create(sf, w, 1, "P"))["uuid"]
    async with sf() as s:
        assert await svc.list_documents_by_proposal_uuids(s, w.c, []) == []
    await mkdoc(sf, w, p, "x", proposal_uuid="pr-1")
    await mkdoc(sf, w, p, "y", "report", proposal_uuid="pr-2")
    await mkdoc(sf, w, p, "z", proposal_uuid="pr-3")
    async with sf() as s:
        both = await svc.list_documents_by_proposal_uuids(s, w.c, ["pr-1", "pr-2"])
        assert [d["title"] for d in both] == ["y", "x"] and both[0]["content"] == "body"
        rep = await svc.list_documents_by_proposal_uuids(s, w.c, ["pr-1", "pr-2"], "report")
        assert [d["title"] for d in rep] == ["y"]
        assert (await s.execute(select(Document).where(Document.proposalUuid == "pr-3"))).scalar_one()


async def test_user_created_document_records_activity(session_factory: SF) -> None:
    from app.auth.context import UserAuthContext
    from tests.test_ideas import acts
    from tests.test_notifications import _client

    sf = session_factory
    w = await _world(sf)
    project = (await create(sf, w, 1, "P"))["uuid"]
    c, _ = await _client(sf, UserAuthContext(company_uuid=w.c, actor_uuid=w.u[1]))
    made = await c.post(
        f"/api/projects/{project}/documents",
        json={"type": "prd", "title": "Spec", "content": "x"},
        headers={"X-Foundry-Client": "dashboard"},
    )
    assert made.status_code == 200, made.text
    assert [a for a, _ in await acts(sf, made.json()["data"]["uuid"])] == ["document_created"]
