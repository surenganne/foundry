"""Review queue: pending proposals + to_verify tasks, oldest first, limited to projects the caller can see."""

import uuid
from typing import Any

from app.auth.context import UserAuthContext
from app.models.schema import Proposal, Task
from tests.test_notifications import _client
from tests.test_project_groups import SF, _world
from tests.test_projects import create


def _task(w: Any, project: str, title: str, status: str) -> Task:
    return Task(companyUuid=w.c, projectUuid=project, title=title, status=status, createdByUuid=w.u[1], priority="low")


def _proposal(w: Any, project: str, title: str, status: str) -> Proposal:
    return Proposal(
        companyUuid=w.c,
        projectUuid=project,
        title=title,
        status=status,
        inputType="idea",
        inputUuids=[],
        createdByUuid=w.u[1],
        createdByType="user",
    )


async def test_queue_lists_waiting_items_and_respects_visibility(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    mine = (await create(sf, w, 1, "Mine", visibility="private"))["uuid"]
    other = (await create(sf, w, 2, "Other", visibility="private"))["uuid"]  # u1 is not a member
    async with sf() as s, s.begin():
        s.add_all(
            [
                _task(w, mine, "verify me", "to_verify"),
                _task(w, mine, "still running", "in_progress"),
                _task(w, other, "hidden verify", "to_verify"),
                _proposal(w, mine, "review me", "pending"),
                _proposal(w, mine, "already decided", "approved"),
                _proposal(w, other, "hidden proposal", "pending"),
            ]
        )
    c, _ = await _client(sf, UserAuthContext(company_uuid=w.c, actor_uuid=w.u[1]))
    async with c:
        data = (await c.get("/api/review-queue")).json()["data"]
        assert [t["title"] for t in data["tasks"]] == ["verify me"]
        assert [p["title"] for p in data["proposals"]] == ["review me"]
        assert data["tasks"][0]["projectName"] == "Mine" and data["counts"] == {"proposals": 1, "tasks": 1}
        assert data["tasks"][0]["pullRequests"] == {"count": 0, "merged": False, "checks": "none"}
        assert (await c.get("/api/review-queue?limit=abc")).status_code == 200
        assert uuid.UUID(data["tasks"][0]["uuid"])
