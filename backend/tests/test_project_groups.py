"""Phase 5, project groups: create / members / visibility + move previews / update / delete / dashboard / listing.

Service-level tests against a throw-away Postgres (FOUNDRY_TEST_DATABASE_URL). HTTP behaviour (envelope, auth order,
permission matrix) is pinned by the e2e goldens 50-matrix-project-groups and 55-project-groups. All data synthetic.
"""

import datetime as dt
from collections.abc import Awaitable, Callable, Iterator
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.auth.context import AgentAuthContext, UserAuthContext
from app.core.errors import ApiError
from app.core.event_bus import event_bus
from app.models.schema import (
    AcceptanceCriterion,
    Activity,
    Comment,
    Company,
    Idea,
    Project,
    ProjectGroup,
    ProjectGroupMember,
    ProjectMember,
    Proposal,
    Task,
    TaskDependency,
    User,
)
from app.services import project_group_members as pgm
from app.services import project_groups as pg
from app.services.project_access import AccessScope
from app.services.project_group_preview import get_group_visibility_preview, get_project_group_move_preview
from tests.conftest import ADMIN_URL

pytestmark = pytest.mark.skipif(not ADMIN_URL, reason="FOUNDRY_TEST_DATABASE_URL not set")
SF = async_sessionmaker[AsyncSession]
STALE = "Access changed or confirmation is missing; review a fresh access preview"


async def _world(sf: SF) -> SimpleNamespace:
    w = SimpleNamespace()
    base = dt.datetime(2025, 1, 1)
    async with sf() as s, s.begin():
        c, d = Company(name="C"), Company(name="D")
        s.add_all([c, d])
        await s.flush()
        w.c, w.d = c.uuid, d.uuid
        users = [  # u1 is the oldest user => the "no Admin yet" fallback principal
            User(companyUuid=c.uuid, oidcSub=f"s{i}", email=f"u{i}@example.test", createdAt=base + dt.timedelta(days=i))
            for i in range(1, 6)
        ]
        later = base + dt.timedelta(days=9)
        disabled = User(companyUuid=c.uuid, oidcSub="dis", email="dis@example.test", status="disabled", createdAt=later)
        removed = User(companyUuid=c.uuid, oidcSub="rem", email="rem@example.test", deletedAt=base, createdAt=later)
        outsider = User(companyUuid=d.uuid, oidcSub="o", email="o@example.test", createdAt=base)
        s.add_all([*users, disabled, removed, outsider])
        await s.flush()
        w.u = [u.uuid for u in users]
        w.disabled, w.removed, w.outsider = disabled.uuid, removed.uuid, outsider.uuid
    return w


def U(w: SimpleNamespace, i: int) -> UserAuthContext:
    return UserAuthContext(company_uuid=w.c, actor_uuid=w.u[i])


def foreign(w: SimpleNamespace) -> UserAuthContext:
    return UserAuthContext(company_uuid=w.d, actor_uuid=w.outsider)


async def run[T](sf: SF, fn: Callable[..., Awaitable[T]], *args: Any, **kwargs: Any) -> T:
    async with sf() as s:
        return await fn(s, *args, **kwargs)


async def fails(
    sf: SF, status: int, message: str, fn: Callable[..., Awaitable[Any]], *args: Any, **kwargs: Any
) -> None:
    with pytest.raises(ApiError) as e:
        await run(sf, fn, *args, **kwargs)
    assert (e.value.status, e.value.message) == (status, message)


async def make_group(sf: SF, w: SimpleNamespace, who: int, name: str = "G", visibility: str = "private") -> str:
    out = await run(sf, pg.create_project_group, U(w, who), name=name, description=None, visibility=visibility)
    return str(out["uuid"])


async def add_project(
    sf: SF,
    w: SimpleNamespace,
    name: str,
    visibility: str,
    group: str | None = None,
    members: dict[int, str] | None = None,
) -> str:
    async with sf() as s, s.begin():
        p = Project(companyUuid=w.c, name=name, visibility=visibility, groupUuid=group)
        s.add(p)
        await s.flush()
        for i, role in (members or {}).items():
            s.add(ProjectMember(companyUuid=w.c, projectUuid=p.uuid, userUuid=w.u[i], role=role))
        return p.uuid


async def count(sf: SF, stmt: Any) -> int:
    async with sf() as s:
        return int((await s.execute(stmt)).scalar_one())


async def group_row(sf: SF, uuid: str) -> ProjectGroup | None:
    async with sf() as s:
        return (await s.execute(select(ProjectGroup).where(ProjectGroup.uuid == uuid))).scalar_one_or_none()


async def version(sf: SF, uuid: str) -> int:
    row = await group_row(sf, uuid)
    assert row is not None
    return row.accessVersion


async def comments(sf: SF, group: str) -> list[str]:
    async with sf() as s:
        rows = await s.execute(
            select(Comment.content)
            .where(Comment.targetType == "project_group", Comment.targetUuid == group)
            .order_by(Comment.id)
        )
        return list(rows.scalars())


class Events:
    def __init__(self) -> None:
        self.seen: list[tuple[str, Any]] = []
        self._off = [event_bus.on(n, self._recorder(n)) for n in ("change", "project_access_changed")]

    def _recorder(self, name: str) -> Callable[[Any], None]:
        def record(payload: Any) -> None:
            self.seen.append((name, payload))

        return record

    def stop(self) -> None:
        for off in self._off:
            off()


@pytest.fixture
def events() -> Iterator[Events]:
    e = Events()
    yield e
    e.stop()


# ---- create ---------------------------------------------------------------------------
async def test_create_private_group_makes_creator_admin_and_audits(session_factory: SF, events: Events) -> None:
    w = await _world(session_factory)
    out = await run(
        session_factory, pg.create_project_group, U(w, 1), name="Team", description="d", visibility="private"
    )
    assert out["visibility"] == "private" and out["accessLevel"] == "admin" and out["explicitRole"] == "admin"
    assert out["canManage"] and out["canCreateProject"] and out["accessInitialized"] and not out["implicitAdmin"]
    assert out["projectCount"] == 0 and out["description"] == "d"
    g = await group_row(session_factory, out["uuid"])
    assert g and g.accessVersion == 1 and g.createdByUuid == w.u[1]
    async with session_factory() as s:
        m = (await s.execute(select(ProjectGroupMember).where(ProjectGroupMember.groupUuid == g.uuid))).scalars().all()
    assert [(x.userUuid, x.role, x.addedByUuid) for x in m] == [(w.u[1], "admin", w.u[1])]
    assert await comments(session_factory, g.uuid) == ['{"action":"group_created","visibility":"private"}']
    assert [n for n, _ in events.seen] == ["change"] and events.seen[0][1]["action"] == "created"


async def test_create_defaults_and_ownerless_agent(session_factory: SF) -> None:
    w = await _world(session_factory)
    agent = AgentAuthContext(company_uuid=w.c, actor_uuid="a1", agent_name="a")
    out = await run(session_factory, pg.create_project_group, agent, name="Pub", description=None, visibility=None)
    assert out["visibility"] == "public" and out["description"] == ""
    g = await group_row(session_factory, out["uuid"])
    assert g and g.accessVersion == 0 and g.createdByUuid is None
    args = {"name": "x", "description": None}
    await fails(
        session_factory,
        400,
        "A private group requires an owner",
        pg.create_project_group,
        agent,
        **args,
        visibility="private",
    )
    await fails(
        session_factory, 400, "Invalid visibility", pg.create_project_group, U(w, 0), **args, visibility="secret"
    )
    ghost = UserAuthContext(company_uuid=w.c, actor_uuid="no-such-user")
    await fails(
        session_factory,
        404,
        "Creator not found in this company",
        pg.create_project_group,
        ghost,
        **args,
        visibility="public",
    )
    assert await count(session_factory, select(func.count()).select_from(ProjectGroup)) == 1  # nothing half-created


# ---- members --------------------------------------------------------------------------
async def test_member_lifecycle_and_rules(session_factory: SF, events: Events) -> None:
    sf = session_factory
    w = await _world(sf)
    g = await make_group(sf, w, 1)  # u2 is the only admin
    p = await add_project(sf, w, "p", "private", g)
    events.seen.clear()

    row = await run(sf, pgm.add_group_member, U(w, 1), g, w.u[2], "viewer")
    assert (row["role"], row["userUuid"], row["addedByUuid"], row["groupUuid"]) == ("viewer", w.u[2], w.u[1], g)
    assert await version(sf, g) == 2
    kinds = [(n, e.get("projectUuid"), e.get("userUuids")) for n, e in events.seen]
    assert ("project_access_changed", p, [w.u[2]]) in kinds
    expected = f'{{"action":"group_member_changed","userUuid":"{w.u[2]}","beforeRole":null,"role":"viewer"}}'
    assert (await comments(sf, g))[-1] == expected

    await fails(sf, 409, "Group member already exists", pgm.add_group_member, U(w, 1), g, w.u[2], "editor")
    await fails(sf, 403, "Insufficient project group access", pgm.add_group_member, U(w, 2), g, w.u[3], "viewer")
    await fails(sf, 404, "Project group not found", pgm.add_group_member, U(w, 4), g, w.u[3], "viewer")  # hidden
    await fails(sf, 400, "Invalid member role", pgm.add_group_member, U(w, 1), g, w.u[3], "owner")
    await fails(sf, 404, "User not found in this company", pgm.add_group_member, U(w, 1), g, w.outsider, "viewer")
    await fails(sf, 404, "User not found in this company", pgm.add_group_member, U(w, 1), g, w.disabled, "viewer")
    await fails(sf, 404, "User not found in this company", pgm.add_group_member, U(w, 1), g, w.removed, "viewer")
    await fails(sf, 404, "Group member not found", pgm.update_group_member, U(w, 1), g, w.u[3], "editor")
    last = "Cannot remove or demote the last group Admin"
    await fails(sf, 400, last, pgm.update_group_member, U(w, 1), g, w.u[1], "editor")
    await fails(sf, 400, last, pgm.remove_group_member, U(w, 1), g, w.u[1])

    up = await run(sf, pgm.update_group_member, U(w, 1), g, w.u[2], "editor")
    assert up["role"] == "editor" and up["uuid"] == row["uuid"]
    await run(sf, pgm.update_group_member, U(w, 1), g, w.u[2], "admin")  # a second admin makes the first removable
    assert await run(sf, pgm.remove_group_member, U(w, 2), g, w.u[1]) == {"removed": True}
    assert await version(sf, g) == 5
    await fails(sf, 404, "Project group not found", pgm.list_group_members, U(w, 1), g)  # u2 lost all access

    # a deactivated user may still be demoted or removed (only *granting* needs an active user)
    async with sf() as s, s.begin():
        await s.execute(update(User).where(User.uuid == w.u[2]).values(status="disabled"))
        s.add(ProjectGroupMember(companyUuid=w.c, groupUuid=g, userUuid=w.u[3], role="viewer"))
    assert await run(sf, pgm.remove_group_member, U(w, 2), g, w.u[3]) == {"removed": True}


async def test_failed_mutation_changes_nothing_and_emits_nothing(session_factory: SF, events: Events) -> None:
    sf = session_factory
    w = await _world(sf)
    g = await make_group(sf, w, 1)
    before = await comments(sf, g)
    events.seen.clear()
    await fails(sf, 400, "Cannot remove or demote the last group Admin", pgm.remove_group_member, U(w, 1), g, w.u[1])
    assert events.seen == [] and await comments(sf, g) == before
    assert await version(sf, g) == 1


async def test_automatic_admin_is_listed_and_protected(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    ownerless = AgentAuthContext(company_uuid=w.c, actor_uuid="a", agent_name="a")
    out = await run(sf, pg.create_project_group, ownerless, name="adminless", description=None, visibility="public")
    g = out["uuid"]
    rows = await run(sf, pgm.list_group_members, U(w, 0), g)  # u1 (oldest user) is the automatic Admin
    assert len(rows) == 1
    assert isinstance(rows[0]["avatarSeed"], str) and rows[0]["avatarSeed"]  # generated per user by the database
    assert rows[0] | {"createdAt": 0, "updatedAt": 0, "avatarSeed": None} == {
        "uuid": f"implicit:{g}:{w.u[0]}", "userUuid": w.u[0], "role": "admin", "name": None, "email": "u1@example.test",
        "avatarSeed": None, "addedByUuid": None, "createdAt": 0, "updatedAt": 0, "implicit": True,
        "automaticAdmin": True, "directRole": None, "effectiveRole": "admin",
    }  # fmt: skip
    await fails(sf, 403, "Insufficient project group access", pgm.list_group_members, U(w, 1), g)  # no explicit role
    await fails(
        sf, 400, "Cannot remove or demote the automatic group Admin", pgm.add_group_member, U(w, 0), g, w.u[0], "viewer"
    )
    added = await run(sf, pgm.add_group_member, U(w, 0), g, w.u[1], "admin")
    assert added["role"] == "admin"
    rows = await run(sf, pgm.list_group_members, U(w, 1), g)  # a real admin exists now: no implicit row any more
    assert [r["userUuid"] for r in rows] == [w.u[1]] and "implicit" not in rows[0]


# ---- visibility preview + update ---------------------------------------------------------
async def test_visibility_change_requires_a_fresh_confirmation_token(session_factory: SF, events: Events) -> None:
    sf = session_factory
    w = await _world(sf)
    g = await make_group(sf, w, 1, visibility="public")
    pub = await add_project(sf, w, "pub-child", "public", g)
    prv = await add_project(sf, w, "prv-child", "private", g, {1: "admin"})

    async def preview(vis: str, who: int = 1) -> dict[str, Any]:
        async with sf() as s:
            return await get_group_visibility_preview(AccessScope(s, U(w, who)), g, vis)

    pv = await preview("private")
    assert pv["companyAccess"] == "closed" and pv["fromVisibility"] == "public"
    by_project = {p["projectUuid"]: p for p in pv["projects"]}
    assert by_project[pub]["visibility"] == "private" and by_project[pub]["companyAccess"] == "closed"
    assert by_project[prv]["companyAccess"] == "unchanged"
    # everyone but the creator (u2) loses the editor floor on the formerly public child
    lost = {c["userUuid"] for c in by_project[pub]["changes"] if c["afterRole"] == "none"}
    assert lost == {u for u in w.u if u != w.u[1]} | {w.disabled, w.removed}
    assert pv["summary"]["lostAccessCount"] == len(lost) and pv["summary"]["affectedProjectCount"] == 1

    update_args = (U(w, 1), g)
    await fails(sf, 409, STALE, pg.update_project_group, *update_args, visibility="private")
    await fails(
        sf, 409, STALE, pg.update_project_group, *update_args, visibility="private", confirmation_token="0" * 64
    )
    upper = pv["confirmationToken"].upper()
    await fails(sf, 409, STALE, pg.update_project_group, *update_args, visibility="private", confirmation_token=upper)
    row = await group_row(sf, g)
    assert row is not None and row.visibility == "public"

    # a membership edit between preview and confirm invalidates the token
    await run(sf, pgm.add_group_member, U(w, 1), g, w.u[2], "viewer")
    stale = pv["confirmationToken"]
    await fails(sf, 409, STALE, pg.update_project_group, *update_args, visibility="private", confirmation_token=stale)

    pv = await preview("private")
    events.seen.clear()
    out = await run(
        sf,
        pg.update_project_group,
        *update_args,
        visibility="private",
        confirmation_token=pv["confirmationToken"],
        name="Renamed",
    )
    assert out is not None and out["visibility"] == "private" and out["name"] == "Renamed"
    assert await version(sf, g) == 3  # create=1, member add=2, visibility=3
    async with sf() as s:
        vis = {r.uuid: r.visibility for r in (await s.execute(select(Project.uuid, Project.visibility))).all()}
    assert vis[pub] == "private" and vis[prv] == "private"
    assert {e["projectUuid"] for n, e in events.seen if n == "project_access_changed"} == {pub, prv}
    expected = '{"action":"group_updated","beforeVisibility":"public","visibility":"private","name":"Renamed"}'
    assert (await comments(sf, g))[-1] == expected
    async with sf() as s:
        acts = (await s.execute(select(Activity).where(Activity.action == "group_updated"))).scalars().all()
    assert {a.projectUuid for a in acts} == {pub, prv}
    assert all(a.value == {"beforeVisibility": "public", "visibility": "private", "name": "Renamed"} for a in acts)


async def test_update_without_visibility_and_authorisation(session_factory: SF, events: Events) -> None:
    sf = session_factory
    w = await _world(sf)
    g = await make_group(sf, w, 1)
    await run(sf, pgm.add_group_member, U(w, 1), g, w.u[2], "editor")
    events.seen.clear()
    out = await run(sf, pg.update_project_group, U(w, 1), g, description="new text")
    assert out and out["description"] == "new text" and out["name"] == "G"
    assert [(n, e["action"]) for n, e in events.seen] == [("change", "updated")]  # no access change => no access event
    assert await version(sf, g) == 2
    # private group: an editor may not manage it, an outsider cannot even see it (null => route 404)
    await fails(sf, 403, "Insufficient project group access", pg.update_project_group, U(w, 2), g, name="x")
    assert await run(sf, pg.update_project_group, U(w, 4), g, name="x") is None
    assert await run(sf, pg.update_project_group, foreign(w), g, name="x") is None
    await fails(sf, 400, "Invalid visibility", pg.update_project_group, U(w, 1), g, visibility="secret")
    # the visibility change itself needs a group Admin, even when the group is editable by everyone
    pub = await make_group(sf, w, 1, name="pub", visibility="public")
    await fails(
        sf, 403, "Insufficient project group access", pg.update_project_group, U(w, 3), pub,
        visibility="private", confirmation_token="0" * 64,
    )  # fmt: skip


# ---- delete -----------------------------------------------------------------------------
async def test_delete_group_detaches_projects_and_keeps_their_access(session_factory: SF, events: Events) -> None:
    sf = session_factory
    w = await _world(sf)
    g = await make_group(sf, w, 1)
    await run(sf, pgm.add_group_member, U(w, 1), g, w.u[2], "editor")
    p = await add_project(sf, w, "child", "private", g)  # reachable only through the group
    events.seen.clear()
    assert await run(sf, pg.delete_project_group, U(w, 1), g) is True
    assert await group_row(sf, g) is None
    assert (
        await count(sf, select(func.count()).select_from(ProjectGroupMember).where(ProjectGroupMember.groupUuid == g))
        == 0
    )
    async with sf() as s:
        project = (await s.execute(select(Project).where(Project.uuid == p))).scalar_one()
        rows = (await s.execute(select(ProjectMember).where(ProjectMember.projectUuid == p))).scalars()
        members = {m.userUuid: m.role for m in rows}
    assert project.groupUuid is None and project.visibility == "private"
    assert members == {w.u[1]: "admin", w.u[2]: "editor"}  # the group's grants were copied onto the project
    assert ("change", "deleted") in [(n, e.get("action")) for n, e in events.seen]
    assert await run(sf, pg.delete_project_group, U(w, 1), g) is False  # already gone: route answers 404


async def test_delete_group_is_refused_without_authority(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    g = await make_group(sf, w, 1)
    await run(sf, pgm.add_group_member, U(w, 1), g, w.u[2], "editor")
    await fails(sf, 403, "Insufficient project group access", pg.delete_project_group, U(w, 2), g)
    assert await run(sf, pg.delete_project_group, U(w, 4), g) is False  # hidden == absent
    assert await run(sf, pg.delete_project_group, foreign(w), g) is False
    assert await group_row(sf, g) is not None
    # a public group is editable by everyone, but deleting it still takes an explicit group Admin
    pub = await make_group(sf, w, 1, name="pub", visibility="public")
    await fails(sf, 403, "Insufficient project group access", pg.delete_project_group, U(w, 3), pub)


async def test_delete_adminless_group_promotes_the_automatic_admin_onto_children(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    ownerless = AgentAuthContext(company_uuid=w.c, actor_uuid="a", agent_name="a")
    out = await run(sf, pg.create_project_group, ownerless, name="adminless", description=None, visibility="public")
    g = out["uuid"]
    p = await add_project(sf, w, "child", "private", g)
    # u1 is the automatic Admin of the (admin-less) group, so detaching keeps *someone* as project Admin
    assert await run(sf, pg.delete_project_group, U(w, 0), g) is True
    async with sf() as s:
        rows = (await s.execute(select(ProjectMember).where(ProjectMember.projectUuid == p))).scalars().all()
    assert [(m.userUuid, m.role) for m in rows] == [(w.u[0], "admin")]


async def test_delete_group_with_projects_cascades_like_prisma_did(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    g = await make_group(sf, w, 1, visibility="public")
    keep = await add_project(sf, w, "keep", "public")
    doomed = await add_project(sf, w, "doomed", "public", g, {1: "admin"})
    async with sf() as s, s.begin():
        t1 = Task(companyUuid=w.c, projectUuid=doomed, title="t1", createdByUuid=w.u[0])
        t2 = Task(companyUuid=w.c, projectUuid=doomed, title="t2", createdByUuid=w.u[0])
        parent = Idea(companyUuid=w.c, projectUuid=doomed, title="parent", createdByUuid=w.u[0])
        s.add_all([t1, t2, parent])
        await s.flush()
        child = Idea(companyUuid=w.c, projectUuid=keep, title="child", createdByUuid=w.u[0], parentUuid=parent.uuid)
        s.add_all([
            child,
            TaskDependency(taskUuid=t1.uuid, dependsOnUuid=t2.uuid),
            AcceptanceCriterion(taskUuid=t1.uuid, description="ac"),
            Proposal(companyUuid=w.c, projectUuid=doomed, title="pr", inputType="idea", inputUuids=[],
                     createdByUuid=w.u[0]),
            Activity(companyUuid=w.c, projectUuid=doomed, targetType="task", targetUuid=t1.uuid, actorType="user",
                     actorUuid=w.u[0], action="created"),
        ])  # fmt: skip
        await s.flush()
        child_uuid, t1_uuid = child.uuid, t1.uuid
    assert await run(sf, pg.delete_project_group, U(w, 1), g, True) is True
    for model in (Task, Idea, Proposal, Activity, ProjectMember):
        n = await count(sf, select(func.count()).select_from(model).where(model.projectUuid == doomed))
        assert n == 0, model
    assert (
        await count(sf, select(func.count()).select_from(TaskDependency).where(TaskDependency.taskUuid == t1_uuid)) == 0
    )
    assert (
        await count(
            sf, select(func.count()).select_from(AcceptanceCriterion).where(AcceptanceCriterion.taskUuid == t1_uuid)
        )
        == 0
    )
    assert await count(sf, select(func.count()).select_from(Project).where(Project.uuid == doomed)) == 0
    assert await count(sf, select(func.count()).select_from(Project).where(Project.uuid == keep)) == 1
    # the surviving child idea was orphaned rather than blocking the delete (parent link is a Restrict in Prisma)
    assert (
        await count(
            sf, select(func.count()).select_from(Idea).where(Idea.uuid == child_uuid, Idea.parentUuid.is_(None))
        )
        == 1
    )
    assert (await comments(sf, g))[-1] == '{"action":"group_deleted","deleteProjects":true}'


# ---- move -------------------------------------------------------------------------------
async def test_move_requires_confirmation_and_known_targets(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    src = await make_group(sf, w, 1, name="src", visibility="public")
    dst = await make_group(sf, w, 1, name="dst", visibility="private")
    p = await add_project(sf, w, "mv", "public", src, {1: "admin"})
    async with sf() as s:
        pv = await get_project_group_move_preview(AccessScope(s, U(w, 1)), p, dst)
    assert pv["visibility"] == "private" and pv["requiresConfirmation"] and pv["companyAccess"] == "closed"
    await fails(sf, 409, STALE, pg.move_project_to_group, U(w, 1), p, dst)
    await fails(sf, 409, STALE, pg.move_project_to_group, U(w, 1), p, dst, "f" * 64)
    await fails(sf, 404, "Project group not found", pg.move_project_to_group, U(w, 1), p, "missing-group")
    await fails(sf, 404, "Project not found", pg.move_project_to_group, foreign(w), p, dst)
    await fails(sf, 404, "Project not found", pg.move_project_to_group, U(w, 1), "missing-project", dst)
    async with sf() as s:
        assert (await s.execute(select(Project.groupUuid).where(Project.uuid == p))).scalar_one() == src


async def test_move_updates_group_versions_visibility_and_audits(session_factory: SF, events: Events) -> None:
    sf = session_factory
    w = await _world(sf)
    src = await make_group(sf, w, 1, name="src", visibility="public")
    dst = await make_group(sf, w, 1, name="dst", visibility="private")
    p = await add_project(sf, w, "mv", "public", src, {1: "admin"})
    async with sf() as s:
        pv = await get_project_group_move_preview(AccessScope(s, U(w, 1)), p, dst)
    events.seen.clear()
    out = await run(sf, pg.move_project_to_group, U(w, 1), p, dst, pv["confirmationToken"])
    assert out == {"uuid": p, "name": "mv", "groupUuid": dst, "visibility": "private"}
    assert await version(sf, src) == 2 and await version(sf, dst) == 2
    assert (await comments(sf, dst))[-1].startswith(f'{{"action":"project_moved","projectUuid":"{p}"')
    async with sf() as s:
        act = (await s.execute(select(Activity).where(Activity.action == "project_group_changed"))).scalar_one()
    assert act.value == {"groupUuid": dst, "visibility": "private"} and act.projectUuid == p
    assert any(n == "project_access_changed" and e["projectUuid"] == p for n, e in events.seen)
    # moving to where it already is needs no token and does not touch versions
    again = await run(sf, pg.move_project_to_group, U(w, 1), p, dst)
    assert again["groupUuid"] == dst and await version(sf, dst) == 2
    # leaving the group materialises its grants onto the project, then ungroups it (still private)
    async with sf() as s:
        pv = await get_project_group_move_preview(AccessScope(s, U(w, 1)), p, None)
    out = await run(sf, pg.move_project_to_group, U(w, 1), p, None, pv["confirmationToken"])
    assert out["groupUuid"] is None and out["visibility"] == "private"


async def test_move_preview_is_refused_across_a_private_boundary_without_admin(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    dst = await make_group(sf, w, 1, name="dst", visibility="private")
    src = await make_group(sf, w, 1, name="src", visibility="public")
    await run(sf, pgm.add_group_member, U(w, 1), dst, w.u[2], "editor")
    loose = await add_project(sf, w, "loose", "public", None, {2: "editor"})
    grouped = await add_project(sf, w, "grouped", "public", src, {2: "editor"})

    async def preview(project: str) -> None:
        async with sf() as s:
            await get_project_group_move_preview(AccessScope(s, U(w, 2)), project, dst)

    with pytest.raises(ApiError) as e:  # no source group: the project's own Admin role is required
        await preview(loose)
    assert (e.value.status, e.value.message) == (403, "Insufficient project access")
    with pytest.raises(ApiError) as e:  # source group: its Admin must approve a visibility boundary crossing
        await preview(grouped)
    assert (e.value.status, e.value.message) == (403, "Insufficient project group access")


# ---- dashboard / get / list ---------------------------------------------------------------
async def test_dashboard_counts_and_rounding(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    g = await make_group(sf, w, 1, visibility="public")
    empty = await run(sf, pg.get_group_dashboard, U(w, 1), g)
    assert empty is not None and empty["stats"] == {
        "projectCount": 0, "totalTasks": 0, "completedTasks": 0, "completionRate": 0,
        "openIdeas": 0, "activeProposals": 0,
    }  # fmt: skip
    a = await add_project(sf, w, "a", "public", g)
    b = await add_project(sf, w, "b", "public", g)
    me = w.u[0]
    async with sf() as s, s.begin():
        # 8 tasks, 1 done => 12.5% rounds half UP to 13 (Math.round), not to 12 (banker's)
        s.add_all(
            Task(companyUuid=w.c, projectUuid=a, title=f"t{i}", createdByUuid=me, status="done" if i == 0 else "open")
            for i in range(8)
        )
        s.add_all(
            Idea(companyUuid=w.c, projectUuid=b, title=t, createdByUuid=me, status=st)
            for t, st in (("i1", "open"), ("i2", "elaborating"), ("i3", "done"))
        )
        s.add(
            Proposal(
                companyUuid=w.c,
                projectUuid=b,
                title="p",
                inputType="idea",
                inputUuids=[],
                createdByUuid=me,
                status="pending",
            )
        )
        s.add(
            Activity(
                companyUuid=w.c,
                projectUuid=a,
                targetType="task",
                targetUuid="t",
                actorType="user",
                actorUuid=me,
                action="created",
            )
        )
        s.add(
            Activity(
                companyUuid=w.c,
                projectUuid=a,
                targetType="task",
                targetUuid="t",
                actorType="agent",
                actorUuid="ag",
                action="updated",
            )
        )
    d = await run(sf, pg.get_group_dashboard, U(w, 3), g)
    assert d is not None
    assert d["stats"] == {
        "projectCount": 2, "totalTasks": 8, "completedTasks": 1, "completionRate": 13,
        "openIdeas": 2, "activeProposals": 1,
    }  # fmt: skip
    assert {p["name"]: (p["taskCount"], p["completionRate"]) for p in d["projects"]} == {"a": (8, 13), "b": (0, 0)}
    by_action = {r["action"]: r for r in d["recentActivity"]}
    assert set(by_action) == {"created", "updated"}
    assert by_action["created"]["projectName"] == "a" and isinstance(by_action["created"]["actorAvatarSeed"], str)
    assert "actorAvatarSeed" not in by_action["updated"]
    assert d["group"]["visibility"] == "public" and d["group"]["canManage"] is True
    assert await run(sf, pg.get_group_dashboard, U(w, 1), "missing") is None
    assert await run(sf, pg.get_group_dashboard, foreign(w), g) is None


async def test_get_and_list_respect_visibility(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    pub = await make_group(sf, w, 1, name="pub", visibility="public")
    prv = await make_group(sf, w, 1, name="prv", visibility="private")
    shared = await add_project(
        sf, w, "shared-pub", "public", prv
    )  # a public child makes the private group discoverable
    await add_project(sf, w, "hidden", "private", prv)
    await add_project(sf, w, "loose", "public")
    await add_project(sf, w, "loose-private", "private")

    creator = await run(sf, pg.list_project_groups, U(w, 1))
    assert [g["name"] for g in creator["groups"]] == ["pub", "prv"] and creator["total"] == 2
    assert {g["name"]: g["projectCount"] for g in creator["groups"]} == {"pub": 0, "prv": 2}
    assert creator["ungroupedCount"] == 1  # "loose-private" has no member, so only the fallback Admin (u1) sees it
    other = await run(sf, pg.list_project_groups, U(w, 3))
    by = {g["name"]: g for g in other["groups"]}
    assert by["prv"]["projectCount"] == 1 and by["prv"]["accessLevel"] == "viewer" and by["prv"]["canManage"] is False
    assert by["pub"]["canManage"] is True and by["pub"]["accessLevel"] == "editor"
    assert other["ungroupedCount"] == 1
    got = await run(sf, pg.get_project_group, U(w, 3), prv)
    assert got and [p["uuid"] for p in got["projects"]] == [shared] and got["projectCount"] == 1
    full = await run(sf, pg.get_project_group, U(w, 1), prv)
    assert full is not None and full["projectCount"] == 2
    # a private group with no discoverable child is invisible
    lonely = await make_group(sf, w, 1, name="lonely", visibility="private")
    assert lonely not in [g["uuid"] for g in (await run(sf, pg.list_project_groups, U(w, 3)))["groups"]]
    assert await run(sf, pg.get_project_group, U(w, 3), lonely) is None
    assert pub in [g["uuid"] for g in (await run(sf, pg.list_project_groups, U(w, 3)))["groups"]]
    # tenant isolation
    assert (await run(sf, pg.list_project_groups, foreign(w)))["groups"] == []
    assert await run(sf, pg.get_project_group, foreign(w), pub) is None


async def test_token_goes_stale_when_a_project_membership_changes(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    g = await make_group(sf, w, 1, visibility="public")
    child = await add_project(sf, w, "child", "public", g)
    async with sf() as s:
        pv = await get_group_visibility_preview(AccessScope(s, U(w, 1)), g, "private")
    async with sf() as s, s.begin():  # a direct grant on a child changes who keeps access after the flip
        s.add(ProjectMember(companyUuid=w.c, projectUuid=child, userUuid=w.u[3], role="viewer"))
    await fails(
        sf,
        409,
        STALE,
        pg.update_project_group,
        U(w, 1),
        g,
        visibility="private",
        confirmation_token=pv["confirmationToken"],
    )
