"""MCP tool handlers end to end through `handle_message` (the e2e golden pins the read shapes against legacy).

Callers: pytest. Data: a synthetic company, one owner user, one admin agent and one project created through the real
services; every uuid is random, no PII. Exercises the task lifecycle (create, claim, start, submit, mark, verify),
sessions, comments, check-in and the error texts.
"""

import json
from types import SimpleNamespace
from typing import Any

import pytest

from app.auth.context import AgentAuthContext
from app.auth.permissions import ALL_PERMISSIONS
from app.mcp import tools  # noqa: F401  (registers the handlers)
from app.mcp.server import McpContext, handle_message
from app.models.schema import Agent
from tests.conftest import ADMIN_URL
from tests.test_project_groups import SF, _world
from tests.test_projects import create

needs_db = pytest.mark.skipif(not ADMIN_URL, reason="FOUNDRY_TEST_DATABASE_URL not set")


async def _agent(sf: SF, w: Any) -> AgentAuthContext:
    async with sf() as s, s.begin():
        row = Agent(companyUuid=w.c, name="mcp-admin", roles=["admin_agent"], ownerUuid=w.u[1])
        s.add(row)
        await s.flush()
        return AgentAuthContext(w.c, row.uuid, "mcp-admin", ["admin_agent"], list(ALL_PERMISSIONS), w.u[1])


async def call(sf: SF, auth: AgentAuthContext, tool: str, /, **args: Any) -> tuple[Any, bool]:
    """(parsed JSON or raw text, isError)."""
    async with sf() as s:
        out = await handle_message(
            McpContext(s, auth),
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": args}},
        )
    assert out is not None
    result = out["result"]
    text = result["content"][0]["text"]
    try:
        return json.loads(text), bool(result.get("isError"))
    except ValueError:
        return text, bool(result.get("isError"))


async def _world_with_project(sf: SF) -> tuple[SimpleNamespace, AgentAuthContext, str]:
    w = await _world(sf)
    project = (await create(sf, w, 1, "Proj"))["uuid"]
    return w, await _agent(sf, w), project


@needs_db
async def test_task_lifecycle_through_mcp(session_factory: SF) -> None:
    sf = session_factory
    _, agent, project = await _world_with_project(sf)
    items = [{"description": "works"}]
    created, err = await call(sf, agent, "foundry_create_tasks", projectUuid=project, tasks=[
        {"title": "T1", "acceptanceCriteriaItems": items, "draftUuid": "d1"},
        {"title": "T2", "acceptanceCriteriaItems": items, "dependsOnDraftUuids": ["d1", "nope"]},
    ])  # fmt: skip
    assert not err and [t["title"] for t in created["tasks"]] == ["T1", "T2"]
    assert created["warnings"] == ['Task "T2": draftUuid "nope" not found in this batch']
    t1, t2 = (t["uuid"] for t in created["tasks"])

    unblocked, _ = await call(sf, agent, "foundry_get_unblocked_tasks", projectUuid=project)
    assert [t["uuid"] for t in unblocked["tasks"]] == [t1]  # T2 waits on T1
    text, err = await call(sf, agent, "foundry_create_tasks", projectUuid=project, tasks=[{"title": "no ac"}])
    assert err and "At least one acceptance criterion" in text

    claimed, err = await call(sf, agent, "foundry_claim_task", taskUuid=t1)
    assert not err and claimed["status"] == "assigned" and claimed["acceptanceCriteriaItems"]
    started, _ = await call(sf, agent, "foundry_update_task", taskUuid=t1, status="in_progress", title="T1b")
    assert started == {"uuid": t1, "status": "in_progress"}
    text, err = await call(sf, agent, "foundry_claim_task", taskUuid=t1)
    assert err and text == "Can only claim tasks with open status"
    text, err = await call(sf, agent, "foundry_update_task", taskUuid=t1, status="done")
    assert err and text.startswith("MCP error -32602: Input validation error")

    submitted, _ = await call(sf, agent, "foundry_submit_for_verify", taskUuid=t1, summary="done")
    assert submitted["status"] == "to_verify"
    task, _ = await call(sf, agent, "foundry_get_task", taskUuid=t1)
    criterion = task["acceptanceCriteriaItems"][0]["uuid"]
    text, err = await call(sf, agent, "foundry_admin_verify_task", taskUuid=t1)
    assert err and text.startswith("Cannot verify task:")
    await call(
        sf, agent, "foundry_mark_acceptance_criteria", taskUuid=t1, criteria=[{"uuid": criterion, "status": "passed"}]
    )
    text, err = await call(sf, agent, "foundry_admin_verify_task", taskUuid=t1)
    assert not err and text == {"uuid": t1, "status": "done"}
    unblocked, _ = await call(sf, agent, "foundry_get_unblocked_tasks", projectUuid=project)
    assert [t["uuid"] for t in unblocked["tasks"]] == [t2]
    closed, _ = await call(sf, agent, "foundry_admin_close_task", taskUuid=t2)
    assert closed == {"uuid": t2, "status": "closed"}


@needs_db
async def test_sessions_comments_and_checkin(session_factory: SF) -> None:
    sf = session_factory
    w, agent, project = await _world_with_project(sf)
    created, _ = await call(sf, agent, "foundry_create_tasks", projectUuid=project, tasks=[
        {"title": "S", "acceptanceCriteriaItems": [{"description": "x"}]}
    ])  # fmt: skip
    task = created["tasks"][0]["uuid"]

    opened, _ = await call(sf, agent, "foundry_create_session", name="worker")
    assert opened["status"] == "active"
    sid = opened["uuid"]
    checked, err = await call(sf, agent, "foundry_session_checkin_task", sessionUuid=sid, taskUuid=task)
    assert not err and checked["taskUuid"] == task
    detail, _ = await call(sf, agent, "foundry_get_session", sessionUuid=sid)
    assert [c["taskUuid"] for c in detail["checkins"]] == [task]
    claimed, _ = await call(sf, agent, "foundry_get_task", taskUuid=task)
    assert claimed["status"] == "assigned"  # check-in claims an unassigned task for the session's agent
    text, err = await call(sf, agent, "foundry_session_checkout_task", sessionUuid=sid, taskUuid=task)
    assert not err and text == f"Successfully checked out from task {task}"
    text, _ = await call(sf, agent, "foundry_session_heartbeat", sessionUuid=sid)
    assert text.startswith("Heartbeat successful: ")
    closed, _ = await call(sf, agent, "foundry_close_session", sessionUuid=sid)
    assert closed == {"uuid": sid, "status": "closed"}
    text, err = await call(sf, agent, "foundry_reopen_session", sessionUuid=sid)
    assert not err
    listed, _ = await call(sf, agent, "foundry_list_sessions", status="active")
    assert listed["total"] == 1
    other = AgentAuthContext(w.c, "00000000-0000-4000-8000-0000000000aa", "other", [], list(ALL_PERMISSIONS), None)
    text, err = await call(sf, other, "foundry_get_session", sessionUuid=sid)
    assert err and text == "No permission to access this Session"

    commented, err = await call(sf, agent, "foundry_add_comment", targetType="task", targetUuid=task, content="hi")
    assert not err and commented["targetType"] == "task"
    page, _ = await call(sf, agent, "foundry_get_comments", targetType="task", targetUuid=task)
    assert page["total"] == 1 and page["comments"][0]["content"] == "hi"

    hello, _ = await call(sf, agent, "foundry_checkin")
    assert hello["agent"]["name"] == "mcp-admin" and hello["agent"]["owner"]["uuid"] == w.u[1]
    assert set(hello["notifications"]) == {"unread", "recent"}
    marked, _ = await call(sf, agent, "foundry_mark_notification_read", all=True)
    assert marked == {"success": True}


@needs_db
async def test_idea_pm_flow_and_tracker(session_factory: SF) -> None:
    sf = session_factory
    _, agent, project = await _world_with_project(sf)
    idea, err = await call(sf, agent, "foundry_pm_create_idea", projectUuid=project, title="Idea", content="c")
    assert not err
    iid = idea["uuid"]
    text, err = await call(sf, agent, "foundry_edit_idea", ideaUuid=iid)
    assert err and text.startswith("Provide at least one of")
    edited, _ = await call(sf, agent, "foundry_edit_idea", ideaUuid=iid, title="Idea 2")
    assert edited["title"] == "Idea 2"
    claimed, err = await call(sf, agent, "foundry_claim_idea", ideaUuid=iid)
    assert not err and claimed["status"] == "elaborating"
    text, err = await call(sf, agent, "foundry_claim_idea", ideaUuid=iid)
    assert err and text == "Can only claim Ideas with open status"
    mine, _ = await call(sf, agent, "foundry_get_my_assignments")
    assert [i["uuid"] for p in mine["ideaTracker"].values() for i in p["ideas"]] == [iid]
    context, _ = await call(sf, agent, "foundry_get_idea_team_context", ideaUuid=iid)
    assert context["state"] == "unmanaged"
    released, _ = await call(sf, agent, "foundry_release_idea", ideaUuid=iid)
    assert released["status"] == "open"
    text, err = await call(sf, agent, "foundry_admin_delete_idea", ideaUuid=iid)
    assert not err and text == f"Idea {iid} deleted"
    text, err = await call(sf, agent, "foundry_get_idea", ideaUuid=iid)
    assert err and text == "Idea not found"


@needs_db
async def test_proposal_flow_through_mcp(session_factory: SF) -> None:
    sf = session_factory
    _, agent, project = await _world_with_project(sf)
    idea, _ = await call(sf, agent, "foundry_pm_create_idea", projectUuid=project, title="I", content="c")
    text, err = await call(
        sf, agent, "foundry_pm_create_proposal",
        projectUuid=project, title="P", inputType="idea", inputUuids=[idea["uuid"]],
    )  # fmt: skip
    assert err and text == "Can only create Proposals based on Ideas you have claimed"
    await call(sf, agent, "foundry_claim_idea", ideaUuid=idea["uuid"])
    made, err = await call(
        sf, agent, "foundry_pm_create_proposal",
        projectUuid=project, title="P", inputType="idea", inputUuids=[idea["uuid"]],
    )  # fmt: skip
    assert not err, made
    pid = made["uuid"]
    _, err = await call(
        sf, agent, "foundry_pm_add_document_draft", proposalUuid=pid, type="prd", title="D", content="x"
    )
    assert not err
    _, err = await call(
        sf, agent, "foundry_pm_add_task_draft",
        proposalUuid=pid, title="T", acceptanceCriteriaItems=[{"description": "ok"}],
    )  # fmt: skip
    assert not err
    checked, _ = await call(sf, agent, "foundry_pm_validate_proposal", proposalUuid=pid)
    assert checked["valid"] is False
    assert {"E2", "E5"} <= {i["id"] for i in checked["issues"]}  # short doc, unresolved elaboration
    text, err = await call(sf, agent, "foundry_pm_submit_proposal", proposalUuid=pid)
    assert err and text.startswith("Failed to submit Proposal: Proposal validation failed")
    text, err = await call(sf, agent, "foundry_admin_approve_proposal", proposalUuid=pid)
    assert err and text == "Can only approve pending Proposals, current status: draft"


@needs_db
async def test_project_group_admin_through_mcp(session_factory: SF) -> None:
    sf = session_factory
    _, agent, project = await _world_with_project(sf)
    group, err = await call(sf, agent, "foundry_admin_create_project_group", name="G")
    assert not err
    gid = group["uuid"]
    moved, err = await call(sf, agent, "foundry_admin_move_project_to_group", projectUuid=project, groupUuid=gid)
    assert not err and moved["groupUuid"] == gid
    dash, _ = await call(sf, agent, "foundry_get_group_dashboard", groupUuid=gid)
    assert dash["stats"]["projectCount"] == 1
    gone, err = await call(sf, agent, "foundry_admin_delete_project_group", groupUuid=gid)
    assert not err and gone == f"Project group {gid} deleted"


@needs_db
async def test_request_review_rejections(session_factory: SF) -> None:
    sf = session_factory
    _, agent, project = await _world_with_project(sf)
    idea, _ = await call(sf, agent, "foundry_pm_create_idea", projectUuid=project, title="I", content="c")
    args = {"targetType": "idea", "targetUuid": idea["uuid"], "round": 1}
    text, err = await call(sf, agent, "foundry_request_review", reviewerUuid=agent.actor_uuid, **args)
    assert err and text.startswith("Review request rejected: reviewer must be a different agent")
    stranger = "00000000-0000-4000-8000-0000000000bb"
    text, err = await call(sf, agent, "foundry_request_review", reviewerUuid=stranger, **args)
    assert err and text == f"Review request rejected: reviewer agent {stranger} not found"
