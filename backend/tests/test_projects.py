"""Phase 5, projects core: create / list / update / delete, membership rules and visibility changes.

Service-level tests against a throw-away Postgres (FOUNDRY_TEST_DATABASE_URL); the HTTP contract is pinned by the
e2e goldens 50-matrix-projects and 56-projects. All data is synthetic.
"""

from typing import Any

import pytest
from sqlalchemy import func, select, update

from app.auth.context import AgentAuthContext
from app.core.errors import ApiError
from app.models.schema import Activity, Idea, Project, ProjectMember, Task, User
from app.services import project_group_members as pgm
from app.services import project_members as pm
from app.services import projects as pr
from app.services.project_access import AccessScope
from app.services.project_visibility_preview import get_project_visibility_preview
from tests.conftest import ADMIN_URL
from tests.test_project_groups import (
    SF,
    STALE,
    Events,
    U,
    _world,
    add_project,
    count,
    events,  # noqa: F401 - fixture
    fails,
    foreign,
    make_group,
    run,
    version,
)

pytestmark = pytest.mark.skipif(not ADMIN_URL, reason="FOUNDRY_TEST_DATABASE_URL not set")


async def create(sf: SF, w: Any, who: int, name: str = "P", **kw: Any) -> dict[str, Any]:
    args = {"description": None, "group_uuid": None, "visibility": None, "created_by_uuid": w.u[who]} | kw
    return await run(sf, pr.create_project, U(w, who), name=name, **args)


async def members_of(sf: SF, project: str) -> dict[str, str]:
    async with sf() as s:
        rows = (await s.execute(select(ProjectMember).where(ProjectMember.projectUuid == project))).scalars()
        return {m.userUuid: m.role for m in rows}


async def activities(sf: SF, project: str) -> list[tuple[str, Any]]:
    async with sf() as s:
        rows = await s.execute(select(Activity).where(Activity.projectUuid == project).order_by(Activity.id))
        return [(a.action, a.value) for a in rows.scalars()]


# ---- create ---------------------------------------------------------------------------
async def test_create_makes_creator_admin_logs_activity_and_emits(session_factory: SF, events: Events) -> None:  # noqa: F811
    sf = session_factory
    w = await _world(sf)
    out = await create(sf, w, 1, "Alpha", description="d", visibility="private")
    assert out["visibility"] == "private" and out["name"] == "Alpha" and out["groupUuid"] is None
    assert await members_of(sf, out["uuid"]) == {w.u[1]: "admin"}
    assert await activities(sf, out["uuid"]) == [("created", {"visibility": "private"})]
    assert ("change", "created") in [(n, e["action"]) for n, e in events.seen]
    default = await create(sf, w, 2, "Beta")
    assert default["visibility"] == "public"


async def test_create_guards(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    base: dict[str, Any] = {"name": "x", "description": None, "group_uuid": None, "visibility": None}
    ownerless = AgentAuthContext(company_uuid=w.c, actor_uuid="ag", agent_name="a")
    private_no_creator = base | {"visibility": "private", "created_by_uuid": None}
    await fails(sf, 400, "A private project requires a creator", pr.create_project, ownerless, **private_no_creator)
    pub = await run(sf, pr.create_project, ownerless, **base | {"created_by_uuid": None})
    assert await members_of(sf, pub["uuid"]) == {}  # no creator => no membership row

    g = await make_group(sf, w, 1, "G", "private")
    public_in_private = base | {"group_uuid": g, "visibility": "public", "created_by_uuid": w.u[1]}
    await fails(
        sf, 400, "A private group cannot contain public projects", pr.create_project, U(w, 1), **public_in_private
    )
    inherited = await create(sf, w, 1, "in-group", group_uuid=g)
    assert inherited["visibility"] == "private" and inherited["groupUuid"] == g
    not_member = base | {"group_uuid": g, "created_by_uuid": w.u[3]}
    await fails(sf, 404, "Project group not found", pr.create_project, U(w, 3), **not_member)  # hidden group
    missing = base | {"group_uuid": "missing", "created_by_uuid": w.u[1]}
    await fails(sf, 404, "Project group not found", pr.create_project, U(w, 1), **missing)
    await fails(
        sf,
        404,
        "Project group not found",
        pr.create_project,
        foreign(w),
        **base | {"group_uuid": g, "created_by_uuid": None},
    )
    await run(sf, pgm.add_group_member, U(w, 1), g, w.u[3], "viewer")
    await fails(sf, 403, "Insufficient project group access", pr.create_project, U(w, 3), **not_member)  # viewer


# ---- list ---------------------------------------------------------------------------
async def test_list_filters_by_access_and_counts(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    a = await add_project(sf, w, "a-public", "public")
    await add_project(sf, w, "b-private-mine", "private", None, {2: "admin"})
    await add_project(sf, w, "c-private-other", "private", None, {3: "admin"})
    async with sf() as s, s.begin():
        s.add_all(
            Task(companyUuid=w.c, projectUuid=a, title=f"t{i}", createdByUuid=w.u[0], status=st)
            for i, st in enumerate(["done", "closed", "open"])
        )
        s.add(Idea(companyUuid=w.c, projectUuid=a, title="i", createdByUuid=w.u[0]))
    data, total = await run(sf, pr.list_projects, U(w, 2), 1, 20)
    assert total == 2 and {p["name"] for p in data} == {"a-public", "b-private-mine"}
    pa = next(p for p in data if p["uuid"] == a)
    assert pa["counts"] == {"ideas": 1, "documents": 0, "tasks": 3, "doneTasks": 2, "proposals": 0}
    page, total = await run(sf, pr.list_projects, U(w, 2), 2, 1)
    assert total == 2 and len(page) == 1
    assert (await run(sf, pr.list_projects, foreign(w), 1, 20))[1] == 0


# ---- update / delete -----------------------------------------------------------------------
async def test_update_and_delete_authority(session_factory: SF, events: Events) -> None:  # noqa: F811
    sf = session_factory
    w = await _world(sf)
    g = await make_group(sf, w, 1, "G", "private")
    p = await create(sf, w, 1, "mine", group_uuid=g)
    priv = await add_project(sf, w, "solo", "private", None, {1: "admin", 2: "editor"})
    pub = await add_project(sf, w, "pub", "public")

    updated = await run(sf, pr.update_project, U(w, 1), p["uuid"], {"name": "renamed", "description": None})
    assert updated is not None and updated.name == "renamed" and updated.description is None
    assert await run(sf, pr.update_project, U(w, 1), "missing", {"name": "x"}) is None
    # an editor on a private project may not manage it; any company member may manage a public one
    denied = "Only project Admins can manage this private project"
    await fails(sf, 403, denied, pr.update_project, U(w, 2), priv, {"name": "x"})
    by_anyone = await run(sf, pr.update_project, U(w, 4), pub, {"name": "by-anyone"})
    assert by_anyone is not None and by_anyone.name == "by-anyone"
    assert await run(sf, pr.update_project, foreign(w), pub, {"name": "x"}) is None

    before = await version(sf, g)
    events.seen.clear()
    assert await run(sf, pr.delete_project, U(w, 1), p["uuid"]) is True
    assert await count(sf, select(func.count()).select_from(Project).where(Project.uuid == p["uuid"])) == 0
    left = select(func.count()).select_from(ProjectMember).where(ProjectMember.projectUuid == p["uuid"])
    assert await count(sf, left) == 0
    assert await version(sf, g) == before + 1  # group access preview tokens go stale
    assert ("change", "deleted") in [(n, e["action"]) for n, e in events.seen]
    assert await run(sf, pr.delete_project, U(w, 1), p["uuid"]) is False
    await fails(sf, 403, denied, pr.delete_project, U(w, 2), priv)


# ---- members -------------------------------------------------------------------------------
async def test_member_rules_and_activity(session_factory: SF, events: Events) -> None:  # noqa: F811
    sf = session_factory
    w = await _world(sf)
    p = (await create(sf, w, 1, "m", visibility="private"))["uuid"]
    events.seen.clear()
    added = await run(sf, pm.add_member, U(w, 1), p, w.u[2], "viewer")
    assert (added["userUuid"], added["role"]) == (w.u[2], "viewer")
    assert [e["userUuids"] for n, e in events.seen if n == "project_access_changed"] == [[w.u[2]]]
    assert (await activities(sf, p))[-1] == ("project_member_added", {"userUuid": w.u[2], "role": "viewer"})

    await fails(sf, 409, "User is already a member of this project", pm.add_member, U(w, 1), p, w.u[2], "editor")
    await fails(sf, 400, "User not found in this company", pm.add_member, U(w, 1), p, w.disabled, "viewer")
    await fails(sf, 400, "User not found in this company", pm.add_member, U(w, 1), p, w.outsider, "viewer")
    await fails(sf, 400, "Invalid role: owner", pm.add_member, U(w, 1), p, w.u[3], "owner")
    await fails(sf, 403, "Only project admins can perform this action", pm.add_member, U(w, 2), p, w.u[3], "viewer")
    await fails(sf, 404, "Project not found", pm.add_member, U(w, 4), p, w.u[3], "viewer")
    await fails(sf, 404, "Member not found", pm.update_member_role, U(w, 1), p, w.u[3], "editor")
    last = "A project must keep at least one admin"
    await fails(sf, 400, last, pm.update_member_role, U(w, 1), p, w.u[1], "editor")
    await fails(sf, 400, last, pm.remove_member, U(w, 1), p, w.u[1])
    assert await members_of(sf, p) == {w.u[1]: "admin", w.u[2]: "viewer"}  # failed mutations rolled back

    same = await run(sf, pm.update_member_role, U(w, 1), p, w.u[2], "viewer")
    assert same["role"] == "viewer" and len(await activities(sf, p)) == 2  # no-op: no activity
    up = await run(sf, pm.update_member_role, U(w, 1), p, w.u[2], "admin")
    assert up["role"] == "admin" and (await activities(sf, p))[-1][0] == "project_member_role_changed"
    removed = await run(sf, pm.remove_member, U(w, 2), p, w.u[1])
    assert removed["userUuid"] == w.u[1]
    assert await members_of(sf, p) == {w.u[2]: "admin"}
    assert (await activities(sf, p))[-1] == ("project_member_removed", {"userUuid": w.u[1], "role": "admin"})


async def test_demoting_a_deactivated_user_is_allowed_but_promoting_is_not(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    p = (await create(sf, w, 1, "m", visibility="private"))["uuid"]
    await run(sf, pm.add_member, U(w, 1), p, w.u[2], "editor")
    async with sf() as s, s.begin():
        await s.execute(update(User).where(User.uuid == w.u[2]).values(status="disabled"))
    await fails(sf, 400, "User not found in this company", pm.update_member_role, U(w, 1), p, w.u[2], "admin")
    assert (await run(sf, pm.update_member_role, U(w, 1), p, w.u[2], "viewer"))["role"] == "viewer"


async def test_automatic_admin_is_protected_and_listed(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    p = await add_project(sf, w, "adminless", "private", None, {2: "viewer"})  # no Admin: u1 (oldest) is automatic
    rows = await run(sf, pm.list_members, U(w, 0), p)
    assert {r["userUuid"] for r in rows} == {w.u[0], w.u[2]}
    auto = next(r for r in rows if r["userUuid"] == w.u[0])
    assert auto["uuid"] == f"implicit:{p}:{w.u[0]}" and auto["role"] == "admin"
    assert auto["implicit"] and auto["automaticAdmin"]
    protected = "Cannot remove or demote the automatic project Admin"
    await fails(sf, 400, protected, pm.add_member, U(w, 0), p, w.u[0], "viewer")
    await fails(sf, 400, protected, pm.remove_member, U(w, 0), p, w.u[0])
    await run(sf, pm.add_member, U(w, 0), p, w.u[1], "admin")  # a real Admin ends the fallback
    assert [r for r in await run(sf, pm.list_members, U(w, 1), p) if r.get("implicit")] == []


async def test_member_listing_merges_group_roles(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    g = await make_group(sf, w, 1, "G", "private")
    await run(sf, pgm.add_group_member, U(w, 1), g, w.u[2], "editor")
    await run(sf, pgm.add_group_member, U(w, 1), g, w.u[3], "viewer")
    p = (await create(sf, w, 1, "in-group", group_uuid=g))["uuid"]
    await run(sf, pm.add_member, U(w, 1), p, w.u[3], "admin")  # direct admin beats inherited viewer
    rows = {r["userUuid"]: r for r in await run(sf, pm.list_members, U(w, 1), p)}
    assert rows[w.u[2]]["source"] == "group" and rows[w.u[2]]["effectiveRole"] == "editor"
    assert rows[w.u[2]]["uuid"].startswith("inherited:") and rows[w.u[2]]["directRole"] is None
    assert rows[w.u[3]]["source"] == "both" and rows[w.u[3]]["role"] == "admin"
    assert rows[w.u[3]]["inheritedRole"] == "viewer"
    assert rows[w.u[1]]["source"] == "both" and rows[w.u[1]]["effectiveRole"] == "admin"


# ---- visibility -------------------------------------------------------------------------------
async def test_visibility_change_needs_the_current_token(session_factory: SF, events: Events) -> None:  # noqa: F811
    sf = session_factory
    w = await _world(sf)
    p = (await create(sf, w, 1, "v", visibility="public"))["uuid"]
    async with sf() as s:
        pv = await get_project_visibility_preview(AccessScope(s, U(w, 1)), p, "private")
    assert pv["companyAccess"] == "closed" and pv["summary"]["lostAccessCount"] == len(w.u) - 1 + 2
    await fails(sf, 409, STALE, pm.set_visibility, U(w, 1), p, "private")
    await fails(sf, 409, STALE, pm.set_visibility, U(w, 1), p, "private", "0" * 64)
    await run(sf, pm.add_member, U(w, 1), p, w.u[2], "viewer")  # stales the token
    await fails(sf, 409, STALE, pm.set_visibility, U(w, 1), p, "private", pv["confirmationToken"])
    async with sf() as s:
        pv = await get_project_visibility_preview(AccessScope(s, U(w, 1)), p, "private")
    events.seen.clear()
    out = await run(sf, pm.set_visibility, U(w, 1), p, "private", pv["confirmationToken"], {"name": "renamed"})
    assert out == {"uuid": p, "visibility": "private"}
    async with sf() as s:
        row = (await s.execute(select(Project).where(Project.uuid == p))).scalar_one()
    assert (row.visibility, row.name) == ("private", "renamed")
    changed = ("project_visibility_changed", {"fromVisibility": "public", "toVisibility": "private"})
    assert (await activities(sf, p))[-1] == changed
    assert any(n == "project_access_changed" and e["userUuids"] == [] for n, e in events.seen)
    # unchanged visibility with no token and no settings is a no-op that needs no confirmation
    assert await run(sf, pm.set_visibility, U(w, 1), p, "private") == {"uuid": p, "visibility": "private"}
    await fails(sf, 400, "Invalid visibility: secret", pm.set_visibility, U(w, 1), p, "secret")
    ownerless = AgentAuthContext(company_uuid=w.c, actor_uuid="ag", agent_name="a")
    no_owner = "An agent without an owner cannot make a project private"
    await fails(sf, 400, no_owner, pm.set_visibility, ownerless, p, "private")


async def test_going_private_adds_the_actor_as_admin_only_when_needed(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    p = await add_project(sf, w, "legacy-public", "public")  # no members: u1 is the automatic Admin
    async with sf() as s:
        pv = await get_project_visibility_preview(AccessScope(s, U(w, 0)), p, "private")
    await run(sf, pm.set_visibility, U(w, 0), p, "private", pv["confirmationToken"])
    assert await members_of(sf, p) == {}  # the automatic Admin already covers it: no extra row
    q = await add_project(sf, w, "viewer-only", "public", None, {2: "viewer"})
    async with sf() as s:
        pv = await get_project_visibility_preview(AccessScope(s, U(w, 0)), q, "private")
    await run(sf, pm.set_visibility, U(w, 0), q, "private", pv["confirmationToken"])
    assert await members_of(sf, q) == {w.u[2]: "viewer"}


async def test_project_in_private_group_cannot_go_public(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    g = await make_group(sf, w, 1, "G", "private")
    p = (await create(sf, w, 1, "child", group_uuid=g))["uuid"]
    async with sf() as s:
        with pytest.raises(ApiError) as e:
            await get_project_visibility_preview(AccessScope(s, U(w, 1)), p, "public")
    assert (e.value.status, e.value.message) == (400, "A private group cannot contain public projects")
