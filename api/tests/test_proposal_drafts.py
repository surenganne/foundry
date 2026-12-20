"""Proposal submit / delete / draft routes (app/api/proposal_drafts.py). Replaces the server actions of
proposals/[proposalUuid]/actions.ts; no earlier test. Data is synthetic."""

import uuid

from sqlalchemy import select

from app.auth.context import UserAuthContext
from app.models.hooks import utcnow_ms
from app.models.schema import Idea, Proposal
from tests.test_ideas import mk
from tests.test_notifications import _client
from tests.test_project_groups import SF, _world
from tests.test_projects import create


async def test_draft_editing_submit_and_delete(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    project = (await create(sf, w, 1, "P"))["uuid"]
    idea = (await mk(sf, w, project, "Idea"))["uuid"]
    prop = str(uuid.uuid4())
    async with sf() as s, s.begin():
        s.add(
            Proposal(
                uuid=prop, title="Prop", inputType="idea", status="draft", companyUuid=w.c, createdByUuid=w.u[1],
                inputUuids=[idea], projectUuid=project, updatedAt=utcnow_ms(),
            )
        )  # fmt: skip
    async with sf() as s, s.begin():
        (await s.execute(select(Idea).where(Idea.uuid == idea))).scalar_one().elaborationStatus = "resolved"
    c, _ = await _client(sf, UserAuthContext(company_uuid=w.c, actor_uuid=w.u[1]))
    base = f"/api/proposals/{prop}"

    assert (await c.get(f"{base}/drafts")).json()["data"] == {"status": "draft", "documentDrafts": [], "taskDrafts": []}
    assert (await c.post(f"{base}/document-drafts", json={"type": "prd"})).status_code == 422
    doc = (
        await c.post(f"{base}/document-drafts", json={"type": "tech_design", "title": "D", "content": "c" * 120})
    ).json()["data"]
    doc_uuid = doc["documentDrafts"][0]["uuid"]
    upd = await c.patch(f"{base}/document-drafts/{doc_uuid}", json={"title": "D2"})
    assert upd.json()["data"]["documentDrafts"][0]["title"] == "D2"
    assert (await c.patch(f"{base}/document-drafts/{uuid.uuid4()}", json={"title": "x"})).status_code == 404

    no_ac = await c.post(f"{base}/task-drafts", json={"title": "T"})
    assert no_ac.status_code == 400  # acceptance criteria are required
    ok = await c.post(f"{base}/task-drafts", json={"title": "T", "acceptanceCriteriaItems": [{"description": "works"}]})
    assert ok.status_code == 200, ok.text
    task_uuid = ok.json()["data"]["taskDrafts"][0]["uuid"]

    submitted = await c.post(f"{base}/submit")
    assert submitted.status_code == 200, submitted.text
    assert submitted.json()["data"]["status"] == "pending"
    assert (await c.post(f"{base}/submit")).status_code == 400  # no longer a draft
    assert (await c.delete(f"{base}/task-drafts/{task_uuid}")).status_code == 400  # drafts are frozen once pending

    assert (await c.delete(base)).json()["data"] == {"deleted": True}
    async with sf() as s:
        assert (await s.execute(select(Proposal).where(Proposal.uuid == prop))).scalar_one_or_none() is None
    assert (await c.get(f"{base}/drafts")).status_code == 404
