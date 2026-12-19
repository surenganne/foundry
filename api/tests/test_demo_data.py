"""Demo data: enable / disable / idempotency / admin gate / tenant isolation.

Service-level tests against a throw-away Postgres (FOUNDRY_TEST_DATABASE_URL). All data synthetic.
"""

from collections.abc import Awaitable, Callable
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.auth.context import UserAuthContext
from app.core.errors import ApiError
from app.models.schema import (
    Activity,
    Agent,
    AgentInstance,
    Company,
    DaemonConnection,
    Idea,
    Mention,
    Notification,
    Project,
    ProjectAgentCwdPreference,
    ProjectGroup,
    ProjectVisit,
    Proposal,
    Task,
    TaskDependency,
    TaskPullRequest,
    User,
)
from app.services import demo_data
from tests.conftest import ADMIN_URL

pytestmark = pytest.mark.skipif(not ADMIN_URL, reason="FOUNDRY_TEST_DATABASE_URL not set")
SF = async_sessionmaker[AsyncSession]
SNAPSHOT_MODELS = (
    Project, Idea, Task, Proposal, Activity, Notification, Agent, AgentInstance, ProjectAgentCwdPreference,
    DaemonConnection, TaskPullRequest, Mention, ProjectVisit,
)  # fmt: skip


def _user(company: str, n: str, *, admin: bool) -> User:
    return User(
        companyUuid=company,
        oidcSub=f"sub-{n}",
        username=f"user{n}",
        email=f"user{n}@example.test",
        localEmail=f"user{n}@example.test",
        authType="local",
        passwordHash="x",
        workspaceAdmin=admin,
    )


async def _world(sf: SF) -> SimpleNamespace:
    w = SimpleNamespace()
    async with sf() as s, s.begin():
        a, b = Company(name="A", localAuthEnabled=True), Company(name="B", localAuthEnabled=True)
        s.add_all([a, b])
        await s.flush()
        admin, member, other = (
            _user(a.uuid, "1", admin=True),
            _user(a.uuid, "2", admin=False),
            _user(b.uuid, "3", admin=True),
        )
        s.add_all([admin, member, other])
        await s.flush()
        # pre-existing, non-demo data in company A that must survive enable -> disable
        proj = Project(companyUuid=a.uuid, name="Real project")
        s.add(proj)
        await s.flush()
        s.add_all(
            [
                Idea(companyUuid=a.uuid, projectUuid=proj.uuid, title="Real idea", createdByUuid=admin.uuid),
                Task(companyUuid=a.uuid, projectUuid=proj.uuid, title="Real task", createdByUuid=admin.uuid),
            ]
        )
        w.a, w.b, w.proj = a.uuid, b.uuid, proj.uuid
        w.admin = UserAuthContext(company_uuid=a.uuid, actor_uuid=admin.uuid)
        w.member = UserAuthContext(company_uuid=a.uuid, actor_uuid=member.uuid)
        w.other = UserAuthContext(company_uuid=b.uuid, actor_uuid=other.uuid)
    return w


async def _call(sf: SF, fn: Callable[[AsyncSession, Any], Awaitable[dict[str, Any]]], auth: UserAuthContext) -> Any:
    async with sf() as s:
        return await fn(s, auth)


async def _count(sf: SF, model: Any, company: str) -> int:
    async with sf() as s:
        return int(
            (await s.execute(select(func.count()).select_from(model).where(model.companyUuid == company))).scalar_one()
        )


async def _snapshot(sf: SF, company: str) -> dict[str, int]:
    return {m.__name__: await _count(sf, m, company) for m in SNAPSHOT_MODELS}


async def test_enable_creates_every_kind(session_factory: SF) -> None:
    w = await _world(session_factory)
    result = await _call(session_factory, demo_data.enable, w.admin)
    assert result["enabled"] is True
    c = result["counts"]
    assert (c["projectGroups"], c["projects"]) == (2, 5)
    assert all(c[k] > 0 for k in c)
    assert await _count(session_factory, ProjectGroup, w.a) == 2
    assert await _count(session_factory, Project, w.a) == 6  # 5 demo + 1 real
    async with session_factory() as s:
        statuses = set((await s.scalars(select(Proposal.status).where(Proposal.companyUuid == w.a))).all())
        task_statuses = set((await s.scalars(select(Task.status).where(Task.companyUuid == w.a))).all())
        deps = (await s.execute(select(func.count()).select_from(TaskDependency))).scalar_one()
    assert statuses == {"draft", "pending", "approved", "rejected", "closed"}
    assert task_statuses == {"open", "assigned", "in_progress", "to_verify", "done", "closed"}
    assert deps > 0
    assert (await _call(session_factory, demo_data.get_status, w.admin))["enabled"] is True


async def test_enable_is_idempotent(session_factory: SF) -> None:
    w = await _world(session_factory)
    await _call(session_factory, demo_data.enable, w.admin)
    first = await _snapshot(session_factory, w.a)
    await _call(session_factory, demo_data.enable, w.admin)
    assert await _snapshot(session_factory, w.a) == first


async def test_disable_removes_only_demo_rows(session_factory: SF) -> None:
    w = await _world(session_factory)
    before_a, before_b = await _snapshot(session_factory, w.a), await _snapshot(session_factory, w.b)
    await _call(session_factory, demo_data.enable, w.admin)
    result = await _call(session_factory, demo_data.disable, w.admin)
    assert result["enabled"] is False
    assert await _snapshot(session_factory, w.a) == before_a  # the real project, idea and task are untouched
    assert await _snapshot(session_factory, w.b) == before_b
    assert (await _call(session_factory, demo_data.get_status, w.admin))["enabled"] is False
    async with session_factory() as s:
        assert (await s.execute(select(func.count()).select_from(TaskDependency))).scalar_one() == 0
    await _call(session_factory, demo_data.enable, w.admin)  # can be switched on again after removal
    assert (await _call(session_factory, demo_data.get_status, w.admin))["enabled"] is True


async def test_non_admin_is_forbidden(session_factory: SF) -> None:
    w = await _world(session_factory)
    for fn in (demo_data.get_status, demo_data.enable, demo_data.disable):
        with pytest.raises(ApiError) as exc:
            await _call(session_factory, fn, w.member)
        assert exc.value.status == 403
    assert await _count(session_factory, ProjectGroup, w.a) == 0


async def test_tenant_isolation(session_factory: SF) -> None:
    w = await _world(session_factory)
    await _call(session_factory, demo_data.enable, w.admin)
    assert await _count(session_factory, ProjectGroup, w.b) == 0
    assert (await _call(session_factory, demo_data.get_status, w.other))["enabled"] is False
    await _call(session_factory, demo_data.enable, w.other)  # same slugs, different company => different UUIDs
    await _call(session_factory, demo_data.disable, w.admin)
    assert await _count(session_factory, ProjectGroup, w.b) == 2
    assert await _count(session_factory, ProjectGroup, w.a) == 0


def test_uuids_are_deterministic_and_unique() -> None:
    from datetime import datetime

    rows = demo_data.build("c1", "u1", datetime(2026, 1, 1))
    ids = [r.uuid for r in rows if hasattr(r, "uuid")]
    assert len(ids) == len(set(ids))
    assert ids == [r.uuid for r in demo_data.build("c1", "u2", datetime(2027, 1, 1)) if hasattr(r, "uuid")]
    assert not set(ids) & {r.uuid for r in demo_data.build("c2", "u1", datetime(2026, 1, 1)) if hasattr(r, "uuid")}
