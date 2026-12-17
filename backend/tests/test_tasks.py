"""Phase 5, tasks part 1 (read paths): list / detail / dependency DAG. HTTP shape is pinned by golden 65 later.

Callers: pytest. Data: inserts synthetic Task / TaskDependency / AcceptanceCriterion / Comment rows directly (no write
path is ported yet) via the shared `_world` / `create` fixtures; all uuids are random, no PII.
"""

import uuid
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.hooks import utcnow_ms
from app.models.schema import AcceptanceCriterion, Activity, Comment, Task, TaskDependency
from app.services import tasks as svc
from tests.conftest import ADMIN_URL
from tests.test_ideas import acts, bad, mk
from tests.test_project_groups import SF, _world
from tests.test_projects import create

needs_db = pytest.mark.skipif(not ADMIN_URL, reason="FOUNDRY_TEST_DATABASE_URL not set")


def _task(w: Any, project: str, title: str, **kw: Any) -> Task:
    return Task(
        uuid=str(uuid.uuid4()),
        title=title,
        companyUuid=w.c,
        projectUuid=project,
        createdByUuid=w.u[1],
        updatedAt=utcnow_ms(),
        **kw,
    )


def test_acceptance_status_and_transitions() -> None:
    def c(required: bool, status: str) -> AcceptanceCriterion:
        return AcceptanceCriterion(required=required, status=status)

    assert svc.compute_acceptance_status([])[0] == "not_started"
    assert svc.compute_acceptance_status([c(True, "pending")])[0] == "not_started"
    assert svc.compute_acceptance_status([c(True, "passed"), c(False, "pending")])[0] == "passed"
    assert svc.compute_acceptance_status([c(True, "passed"), c(True, "pending")])[0] == "in_progress"
    status, summary = svc.compute_acceptance_status([c(True, "failed"), c(False, "passed")])
    assert status == "failed" and summary["requiredFailed"] == 1 and summary["passed"] == 1 and summary["total"] == 2
    assert svc.is_valid_task_status_transition("open", "assigned")
    assert not svc.is_valid_task_status_transition("open", "done")
    assert not svc.is_valid_task_status_transition("closed", "open")
    assert not svc.is_valid_task_status_transition("bogus", "open")


@needs_db
async def test_list_filters_order_detail_and_dag(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    p = (await create(sf, w, 1, "Proj"))["uuid"]
    other = (await create(sf, w, 1, "Other"))["uuid"]
    low, med, high = (
        _task(w, p, "low", priority="low"),
        _task(w, p, "med", priority="medium"),
        _task(w, p, "high", priority="high", status="in_progress", proposalUuid="prop-1"),
    )
    foreign = _task(w, other, "elsewhere")
    async with sf() as s, s.begin():
        s.add_all([low, med, high, foreign])
        await s.flush()
        s.add(TaskDependency(taskUuid=high.uuid, dependsOnUuid=low.uuid))
        s.add(
            AcceptanceCriterion(
                uuid=str(uuid.uuid4()), taskUuid=high.uuid, description="ok", required=True, updatedAt=utcnow_ms()
            )
        )
        s.add(
            Comment(
                uuid=str(uuid.uuid4()),
                targetType="task",
                targetUuid=high.uuid,
                content="c",
                authorType="user",
                authorUuid=w.u[1],
                companyUuid=w.c,
                updatedAt=utcnow_ms(),
            )
        )
    async with sf() as s:
        rows, total = await svc.list_tasks(s, w.c, p, skip=0, take=20)
        assert total == 3 and [r["title"] for r in rows] == ["med", "low", "high"]  # priority text desc
        assert (await svc.list_tasks(s, w.c, p, skip=0, take=20, status="in_progress"))[1] == 1
        assert (await svc.list_tasks(s, w.c, p, skip=0, take=20, priority="low"))[0][0]["uuid"] == low.uuid
        assert (await svc.list_tasks(s, w.c, p, skip=0, take=20, proposal_uuids=["prop-1"]))[1] == 1
        assert (await svc.list_tasks(s, w.c, p, skip=1, take=1))[0][0]["title"] == "low"
        assert (await svc.list_tasks(s, w.d, p, skip=0, take=20))[1] == 0  # company scoped
        h = next(r for r in rows if r["uuid"] == high.uuid)
        assert (
            h["commentCount"] == 1 and h["acceptanceStatus"] == "not_started" and h["acceptanceSummary"]["total"] == 1
        )
        assert h["dependsOn"] == [{"uuid": low.uuid, "title": "low", "status": "open"}] and "project" not in h
        assert h["createdBy"] is not None and h["createdBy"]["uuid"] == w.u[1] and h["assignee"] is None

        d = await svc.get_task(s, w.c, low.uuid)
        assert d is not None and d["project"] == {"uuid": p, "name": "Proj"}
        assert d["dependedBy"] == [{"uuid": high.uuid, "title": "high", "status": "in_progress"}]
        assert await svc.get_task(s, w.d, low.uuid) is None

        dag = await svc.get_project_task_dependencies(s, w.c, p)
        assert {n["uuid"] for n in dag["nodes"]} == {low.uuid, med.uuid, high.uuid}
        assert dag["edges"] == [{"from": high.uuid, "to": low.uuid}]


async def _create(sf: SF, w: Any, project: str, title: str = "T", **kw: Any) -> dict[str, Any]:
    args: dict[str, Any] = {
        "company_uuid": w.c,
        "project_uuid": project,
        "title": title,
        "description": None,
        "priority": "medium",
        "story_points": None,
        "idea_uuid": None,
        "created_by_uuid": w.u[1],
    } | kw
    async with sf() as s:
        return await svc.create_task(s, **args)


async def _row(s: AsyncSession, uuid_: str) -> Task:
    return (await s.execute(select(Task).where(Task.uuid == uuid_))).scalar_one()


@needs_db
async def test_create_is_bare_and_guards_idea_link(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    p = (await create(sf, w, 1, "P"))["uuid"]
    other = (await create(sf, w, 1, "Q"))["uuid"]
    idea = (await mk(sf, w, p, "Idea"))["uuid"]
    theme = (await mk(sf, w, p, "Theme", is_container=True))["uuid"]
    foreign_idea = (await mk(sf, w, other, "Elsewhere"))["uuid"]
    t = await _create(sf, w, p, "Quick", idea_uuid=idea, story_points=3)
    assert t["status"] == "open" and t["ideaUuid"] == idea and t["storyPoints"] == 3
    assert t["dependsOn"] == [] and t["acceptanceCriteriaItems"] == [] and t["commentCount"] == 0
    assert t["acceptanceStatus"] == "not_started" and "project" not in t and t["createdBy"]["uuid"] == w.u[1]
    async with sf() as s:
        await bad(svc.create_task(s, **_args(w, p, idea_uuid=theme)), 400, svc.TASK_IDEA_LINK_CONTAINER_MESSAGE)
        await bad(
            svc.create_task(s, **_args(w, p, idea_uuid=foreign_idea)), 400, svc.TASK_IDEA_LINK_CROSS_PROJECT_MESSAGE
        )
        await bad(svc.create_task(s, **_args(w, p, idea_uuid=str(uuid.uuid4()))), 404, "Idea not found")
        await bad(
            svc.create_task(s, **_args(w, p, idea_uuid=idea, proposal_uuid="pr")),
            400,
            svc.TASK_IDEA_LINK_PROPOSAL_CONFLICT_MESSAGE,
        )


def _args(w: Any, project: str, **kw: Any) -> dict[str, Any]:
    return {
        "company_uuid": w.c,
        "project_uuid": project,
        "title": "T",
        "description": None,
        "priority": "medium",
        "story_points": None,
        "idea_uuid": None,
        "created_by_uuid": w.u[1],
    } | kw


@needs_db
async def test_update_records_execution_resets_criteria_and_tolerates_mentions(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    p = (await create(sf, w, 1, "P"))["uuid"]
    idea = (await mk(sf, w, p, "Idea"))["uuid"]
    t = await _create(sf, w, p, "Work", idea_uuid=idea)
    async with sf() as s, s.begin():
        s.add(
            AcceptanceCriterion(
                uuid=str(uuid.uuid4()),
                taskUuid=t["uuid"],
                description="d",
                status="passed",
                devStatus="passed",
                evidence="e",
                updatedAt=utcnow_ms(),
            )
        )
        (await s.execute(select(Task).where(Task.uuid == t["uuid"]))).scalar_one().status = "to_verify"
    actor = ("user", w.u[1])
    async with sf() as s:
        row = await _row(s, t["uuid"])
        before = row.updatedAt
        out = await svc.update_task(s, row, {"status": "in_progress", "title": "Renamed"}, actor)
        assert out["status"] == "in_progress" and out["title"] == "Renamed" and out["project"]["name"] == "P"
        assert out["acceptanceCriteriaItems"] == []  # bare shape, like legacy
        assert row.updatedAt > before
    async with sf() as s:
        crit = (await s.execute(select(AcceptanceCriterion))).scalars().one()
        assert (crit.status, crit.devStatus, crit.evidence) == ("pending", "pending", None)
    assert await acts(sf, t["uuid"]) == [("execution_started", {"from": "to_verify", "to": "in_progress"})]
    idea_acts = await acts(sf, idea)
    assert ("execution_started", {"taskUuid": t["uuid"], "ideaUuid": idea}) in idea_acts
    async with sf() as s:
        row = await _row(s, t["uuid"])
        done = await svc.update_task(s, row, {"description": f"hi @[Someone](user:{uuid.uuid4()})"}, actor)
        assert done["description"].startswith("hi @[Someone]")  # unknown mention target: saved, nobody notified
        cleared = await svc.update_task(s, row, {"ideaUuid": None, "storyPoints": None}, actor)
        assert cleared["ideaUuid"] is None
        await bad(svc.update_task(s, row, {"ideaUuid": str(uuid.uuid4())}, actor), 404, "Idea not found")


@needs_db
async def test_delete_cascades_and_keeps_execution_history(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    p = (await create(sf, w, 1, "P"))["uuid"]
    idea = (await mk(sf, w, p, "Idea"))["uuid"]
    a = await _create(sf, w, p, "A", idea_uuid=idea)
    b = await _create(sf, w, p, "B")
    async with sf() as s, s.begin():
        s.add(TaskDependency(taskUuid=b["uuid"], dependsOnUuid=a["uuid"]))
        s.add(AcceptanceCriterion(uuid=str(uuid.uuid4()), taskUuid=a["uuid"], description="d", updatedAt=utcnow_ms()))
        s.add(
            Activity(
                companyUuid=w.c,
                projectUuid=p,
                targetType="task",
                targetUuid=a["uuid"],
                action="submitted",
                actorType="user",
                actorUuid=w.u[1],
            )
        )
    async with sf() as s:
        await svc.delete_task(s, await _row(s, a["uuid"]))
        assert (await s.execute(select(TaskDependency))).first() is None
        assert (await s.execute(select(AcceptanceCriterion))).first() is None
        assert await svc.get_task(s, w.c, a["uuid"]) is None
    assert ("execution_started", {"taskUuid": a["uuid"], "ideaUuid": idea}) in await acts(sf, idea)
    async with sf() as s:
        await svc.delete_task(s, await _row(s, b["uuid"]))
    assert ("execution_started", {"taskUuid": b["uuid"], "ideaUuid": None}) not in await acts(sf, idea)


@needs_db
async def test_dependency_blockers(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    p = (await create(sf, w, 1, "P"))["uuid"]
    dep = await _create(sf, w, p, "Dep")
    done = await _create(sf, w, p, "Done")
    main = await _create(sf, w, p, "Main")
    async with sf() as s, s.begin():
        s.add_all(
            [
                TaskDependency(taskUuid=main["uuid"], dependsOnUuid=dep["uuid"]),
                TaskDependency(taskUuid=main["uuid"], dependsOnUuid=done["uuid"]),
            ]
        )
        (await s.execute(select(Task).where(Task.uuid == done["uuid"]))).scalar_one().status = "done"
        (await s.execute(select(Task).where(Task.uuid == dep["uuid"]))).scalar_one().assigneeType = "user"
        (await s.execute(select(Task).where(Task.uuid == dep["uuid"]))).scalar_one().assigneeUuid = w.u[1]
    async with sf() as s:
        res = await svc.check_dependencies_resolved(s, main["uuid"])
        assert res["resolved"] is False and [b["uuid"] for b in res["blockers"]] == [dep["uuid"]]
        assert res["blockers"][0]["assignee"]["uuid"] == w.u[1] and res["blockers"][0]["sessionCheckin"] is None
        assert (await svc.check_dependencies_resolved(s, dep["uuid"])) == {"resolved": True, "blockers": []}


@needs_db
async def test_dependency_add_remove_rules(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    p = (await create(sf, w, 1, "P"))["uuid"]
    q = (await create(sf, w, 1, "Q"))["uuid"]
    a, b, c = [await _create(sf, w, p, n) for n in "abc"]
    far = await _create(sf, w, q, "far")
    async with sf() as s:
        dep = await svc.add_task_dependency(s, w.c, b["uuid"], a["uuid"])
        assert dep["taskUuid"] == b["uuid"] and dep["dependsOnUuid"] == a["uuid"] and dep["createdAt"].endswith("Z")
        await svc.add_task_dependency(s, w.c, c["uuid"], b["uuid"])
        await bad(svc.add_task_dependency(s, w.c, a["uuid"], c["uuid"]), 409, "cycle")
        await bad(svc.add_task_dependency(s, w.c, a["uuid"], a["uuid"]), 400, "cannot depend on itself")
        await bad(svc.add_task_dependency(s, w.c, a["uuid"], far["uuid"]), 400, "same project")
        await bad(svc.add_task_dependency(s, w.c, a["uuid"], str(uuid.uuid4())), 400, "Dependency task not found")
        await bad(svc.add_task_dependency(s, w.d, a["uuid"], b["uuid"]), 400, "Task not found")
        row = await _row(s, b["uuid"])
        got = await svc.get_task_dependencies(s, row)
        assert [d["uuid"] for d in got["dependsOn"]] == [a["uuid"]] and [d["uuid"] for d in got["dependedBy"]] == [
            c["uuid"]
        ]
        await svc.remove_task_dependency(s, row, a["uuid"])
        await svc.remove_task_dependency(s, row, a["uuid"])
        assert (await svc.get_task_dependencies(s, row))["dependsOn"] == []


@needs_db
async def test_claim_release_rules(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    p = (await create(sf, w, 1, "P"))["uuid"]
    t = await _create(sf, w, p, "Claimable")
    async with sf() as s:
        out = await svc.claim_task(
            s,
            task_uuid=t["uuid"],
            company_uuid=w.c,
            assignee_type="user",
            assignee_uuid=w.u[1],
            assigned_by_type="user",
            assigned_by_uuid=w.u[1],
        )
        assert out["status"] == "assigned" and out["assignee"]["uuid"] == w.u[1] and out["project"]["name"] == "P"
        assert out["assignee"]["assignedBy"]["uuid"] == w.u[1] and out["dependsOn"] == []
        again = await svc.claim_task(  # an assigned task may be re-assigned
            s,
            task_uuid=t["uuid"],
            company_uuid=w.c,
            assignee_type="user",
            assignee_uuid=w.u[2],
            assigned_by_type="user",
            assigned_by_uuid=w.u[1],
        )
        assert again["assignee"]["uuid"] == w.u[2]
        with pytest.raises(svc.TaskAlreadyClaimedError):
            await svc.claim_task(s, task_uuid=t["uuid"], company_uuid=w.d, assignee_type="user", assignee_uuid=w.u[1])
        await bad(
            svc.claim_task(
                s,
                task_uuid=t["uuid"],
                company_uuid=w.c,
                assignee_type="user",
                assignee_uuid=w.u[1],
                instance_uuid=str(uuid.uuid4()),
            ),
            400,
            "Agent instance not found",
        )
        await bad(
            svc.claim_task(
                s,
                task_uuid=t["uuid"],
                company_uuid=w.c,
                assignee_type="user",
                assignee_uuid=w.u[1],
                assigned_by_type="user",
            ),
            400,
            "provided together",
        )
        released = await svc.release_task(s, t["uuid"])
        assert released["status"] == "open" and released["assignee"] is None
        with pytest.raises(svc.TaskNotClaimedError):
            await svc.release_task(s, t["uuid"])


@needs_db
async def test_acceptance_criteria_service(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    p = (await create(sf, w, 1, "P"))["uuid"]
    t = (await _create(sf, w, p, "T"))["uuid"]
    actor = ("user", w.u[1])
    async with sf() as s:
        assert (await svc.check_acceptance_criteria_gate(s, t)) == {"allowed": True}
        await bad(svc.replace_acceptance_criteria(s, w.c, t, [{"description": " "}]), 400, "acceptance criterion")
        await bad(svc.replace_acceptance_criteria(s, w.d, t, [{"description": "x"}]), 404, "Task not found")
        made = await svc.replace_acceptance_criteria(
            s, w.c, t, [{"description": " a "}, {"description": "b", "required": False}]
        )
        assert [(c["description"], c["required"], c["sortOrder"]) for c in made] == [("a", True, 0), ("b", False, 1)]
        a_uuid, b_uuid = made[0]["uuid"], made[1]["uuid"]
        gate = await svc.check_acceptance_criteria_gate(s, t)
        assert gate["allowed"] is False and "Required: 1, Passed: 0, Failed: 0, Pending: 1" in gate["reason"]
        assert [c["uuid"] for c in gate["unresolvedCriteria"]] == [a_uuid]
        await bad(
            svc.mark_acceptance_criteria(s, w.c, t, [{"uuid": "nope", "status": "passed"}], actor),
            400,
            "does not belong",
        )
        dev = await svc.report_criteria_self_check(
            s, w.c, t, [{"uuid": a_uuid, "devStatus": "passed", "devEvidence": "ran"}], actor
        )
        assert (
            dev["items"][0]["devStatus"] == "passed"
            and dev["items"][0]["devMarkedBy"] == w.u[1]
            and dev["status"] == "not_started"
        )
        marked = await svc.mark_acceptance_criteria(
            s, w.c, t, [{"uuid": a_uuid, "status": "passed", "evidence": "ok"}], actor
        )
        assert marked["status"] == "passed" and marked["summary"]["requiredPassed"] == 1
        assert (await svc.check_acceptance_criteria_gate(s, t)) == {"allowed": True}
        await svc.reset_acceptance_criterion(s, w.c, t, a_uuid)
        again = await svc.get_acceptance_status(s, w.c, t)
        assert again["items"][0]["status"] == "pending" and again["items"][0]["evidence"] is None
        assert again["items"][0]["devStatus"] == "passed"  # reset clears only the admin mark
        await bad(svc.reset_acceptance_criterion(s, w.c, t, str(uuid.uuid4())), 404, "Criterion not found")
        extra = await svc.create_acceptance_criteria(s, t, [{"description": "c"}])
        assert extra[0]["sortOrder"] == 0 and extra[0]["required"] is True
        assert b_uuid
