"""Demo data content rules that need no database: one executing agent per project, valid client types, PR links."""

import uuid
from datetime import datetime

from app.models.schema import (
    Activity,
    Agent,
    Comment,
    DaemonConnection,
    Document,
    Idea,
    Mention,
    Project,
    ProjectAgentCwdPreference,
    Proposal,
    Task,
    TaskPullRequest,
)
from app.services import demo_data
from app.services.daemon_connection import DAEMON_CLIENT_TYPES

COMPANY, ADMIN = "c1", "u1"


def _rows() -> list[object]:
    return demo_data.build(COMPANY, ADMIN, datetime(2026, 1, 1))


def _uid(slug: str) -> str:
    return str(uuid.uuid5(demo_data.NAMESPACE, f"{COMPANY}:{slug}"))


def test_three_client_named_agents() -> None:
    names = sorted(r.name for r in _rows() if isinstance(r, Agent))
    assert names == ["Demo Claude Code agent", "Demo Cursor agent", "Demo Kiro agent"]


def test_every_project_is_run_by_exactly_its_own_agent() -> None:
    rows = _rows()
    project_of: dict[str, str] = {}  # entity uuid -> project uuid, to place comments
    agents_by_project: dict[str, set[str]] = {r.uuid: set() for r in rows if isinstance(r, Project)}
    for r in rows:
        if isinstance(r, Idea | Proposal | Task | Document):
            project_of[r.uuid] = r.projectUuid
    for r in rows:
        if isinstance(r, Idea) and r.assigneeType == "agent" and r.assigneeUuid:
            agents_by_project[r.projectUuid].add(r.assigneeUuid)
        elif isinstance(r, Proposal | Document):
            agents_by_project[r.projectUuid].add(r.createdByUuid)
        elif isinstance(r, Task):
            agents_by_project[r.projectUuid].add(r.createdByUuid)
            if r.assigneeType == "agent" and r.assigneeUuid:
                agents_by_project[r.projectUuid].add(r.assigneeUuid)
        elif isinstance(r, Activity) and r.actorType == "agent":
            agents_by_project[r.projectUuid].add(r.actorUuid)
        elif isinstance(r, Comment) and r.authorType == "agent":
            agents_by_project[project_of[r.targetUuid]].add(r.authorUuid)
        elif isinstance(r, ProjectAgentCwdPreference):
            agents_by_project[r.projectUuid].add(r.agentUuid)
    for slug, agent in demo_data.PROJECT_AGENT.items():
        assert agents_by_project[_uid(f"project:{slug}")] == {_uid(f"agent:{agent}")}, slug


def test_humans_only_review() -> None:
    tasks = [r for r in _rows() if isinstance(r, Task)]
    assert tasks and all(t.assigneeType in (None, "agent") for t in tasks)


def test_connections_use_supported_client_types_and_are_never_online() -> None:
    conns = [r for r in _rows() if isinstance(r, DaemonConnection)]
    assert {c.clientType for c in conns} == {"claude_code", "kiro"}  # Cursor has no daemon client type
    assert all(c.clientType in DAEMON_CLIENT_TYPES and c.status == "offline" for c in conns)


def test_pull_requests_point_at_real_tasks_and_synthetic_urls() -> None:
    rows = _rows()
    task_ids = {r.uuid for r in rows if isinstance(r, Task)}
    prs = [r for r in rows if isinstance(r, TaskPullRequest)]
    assert prs and all(p.taskUuid in task_ids for p in prs)
    assert all(p.url.startswith("https://example.invalid/") for p in prs)


def test_mentions_match_the_marker_in_their_comment() -> None:
    rows = _rows()
    comments = {r.uuid: r for r in rows if isinstance(r, Comment)}
    mentions = [r for r in rows if isinstance(r, Mention)]
    assert mentions
    for m in mentions:
        assert f"({m.mentionedType}:{m.mentionedUuid})" in comments[m.sourceUuid].content
    assert not any("@@" in c.content for c in comments.values())
