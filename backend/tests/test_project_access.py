"""Phase 5, project access engine (visibility x membership x groups x implicit Admin x agents).

Strategy: hand-pinned expectations for the rules that matter, plus *consistency properties* that tie every
independent implementation (per-project resolver, SQL list filter, member listing, recipient filter) to each other
over a world that exercises every branch. Needs FOUNDRY_TEST_DATABASE_URL except for the pure tests.
"""

import datetime as dt
import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.auth.context import AgentAuthContext, SuperAdminAuthContext, UserAuthContext
from app.models.schema import (
    Agent,
    Comment,
    Company,
    Document,
    Idea,
    Project,
    ProjectGroup,
    ProjectGroupMember,
    ProjectMember,
    Proposal,
    Task,
    User,
)
from app.services import project_access as pa
from tests.conftest import ADMIN_URL

needs_db = pytest.mark.skipif(not ADMIN_URL, reason="FOUNDRY_TEST_DATABASE_URL not set")


# ---- pure rules ----------------------------------------------------------------
@pytest.mark.parametrize(
    ("visibility", "role", "expected"),
    [
        ("private", None, "none"), ("private", "viewer", "viewer"), ("private", "admin", "admin"),
        ("private", "bogus", "none"),
        ("public", None, "editor"), ("public", "viewer", "editor"), ("public", "editor", "editor"),
        ("public", "admin", "admin"), ("weird", None, "editor"), ("weird", "viewer", "editor"),
    ],
)  # fmt: skip
def test_resolve_access_level(visibility: str, role: str | None, expected: str) -> None:
    assert pa.resolve_access_level(visibility, role) == expected


@pytest.mark.parametrize(
    ("visibility", "local", "group", "expected"),
    [
        ("private", None, None, "none"), ("private", "viewer", None, "viewer"), ("private", None, "editor", "editor"),
        ("private", "editor", "viewer", "editor"), ("private", "viewer", "admin", "admin"),
        ("public", None, "viewer", "editor"), ("public", "admin", "viewer", "admin"), ("private", "x", "y", "none"),
    ],
)  # fmt: skip
def test_resolve_inherited_access_level(visibility: str, local: str | None, group: str | None, expected: str) -> None:
    assert pa.resolve_inherited_access_level(visibility, local, group) == expected


def test_required_level_and_ordering() -> None:
    assert pa.required_level_for_operation("manage_project", "private") == "admin"
    assert pa.required_level_for_operation("manage_project", "public") == "editor"
    for op in ("change_visibility", "manage_members"):
        for vis in ("private", "public"):
            assert pa.required_level_for_operation(op, vis) == "admin"
    assert pa.level_at_least("admin", "editor") and not pa.level_at_least("viewer", "editor")
    assert pa.level_at_least("none", "none") and not pa.level_at_least("none", "viewer")


def test_membership_principal() -> None:
    assert pa.membership_principal(UserAuthContext(company_uuid="c", actor_uuid="u")) == "u"
    owned = AgentAuthContext(company_uuid="c", actor_uuid="a", agent_name="n", owner_uuid="o")
    assert pa.membership_principal(owned) == "o"
    assert pa.membership_principal(AgentAuthContext(company_uuid="c", actor_uuid="a", agent_name="n")) is None
    assert SuperAdminAuthContext(email="x").type == "super_admin"  # never reaches the engine; no membership


def test_errors() -> None:
    e = pa.ProjectNotFoundError("idea")
    assert (e.status, e.code, e.message) == (404, "NOT_FOUND", "Idea not found")
    assert pa.ProjectNotFoundError().message == "Project not found"
    denied = pa.ProjectAccessDeniedError()
    assert (denied.status, denied.message) == (403, "Insufficient project access")
    assert pa.GroupNotFoundError().message == "Project group not found"
    assert pa.PROJECT_MEMBER_ROLES == ("viewer", "editor", "admin") and pa.is_project_visibility("private")
    assert (
        not pa.is_project_visibility("x")
        and not pa.is_project_member_role(None)
        and pa.is_project_member_role("editor")
    )


# ---- world ----------------------------------------------------------------------
def _id() -> str:
    return str(uuid.uuid4())


async def _world(sf: async_sessionmaker[AsyncSession]) -> SimpleNamespace:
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
        outsider = User(companyUuid=d.uuid, oidcSub="o", email="o@example.test", createdAt=base)
        s.add_all([*users, outsider])
        await s.flush()
        w.u = [u.uuid for u in users]
        w.outsider = outsider.uuid
        g_pub = ProjectGroup(companyUuid=c.uuid, name="gpub", visibility="public")
        g_adm = ProjectGroup(companyUuid=c.uuid, name="gadm", visibility="private")
        g_none = ProjectGroup(companyUuid=c.uuid, name="gnone", visibility="private")
        s.add_all([g_pub, g_adm, g_none])
        await s.flush()
        w.g_pub, w.g_adm, w.g_none = g_pub.uuid, g_adm.uuid, g_none.uuid

        def gm(group: str, user: str, role: str) -> ProjectGroupMember:
            return ProjectGroupMember(companyUuid=c.uuid, groupUuid=group, userUuid=user, role=role)

        s.add_all([gm(w.g_pub, w.u[2], "viewer"), gm(w.g_adm, w.u[1], "admin"), gm(w.g_adm, w.u[3], "viewer")])

        def proj(name: str, vis: str, group: str | None = None, company: str = c.uuid) -> Project:
            return Project(companyUuid=company, name=name, visibility=vis, groupUuid=group)

        ps = {
            "pub": proj("pub", "public"),
            "noadmin": proj("noadmin", "private"),
            "admin": proj("admin", "private"),
            "gpub": proj("gpub", "private", w.g_pub),
            "gadm": proj("gadm", "private", w.g_adm),
            "gnone": proj("gnone", "private", w.g_none),
            "dangling": proj("dangling", "private", _id()),
            "over": proj("over", "private", w.g_adm),
            "other": proj("other", "public", company=d.uuid),
        }
        s.add_all(ps.values())
        await s.flush()
        w.p = {k: v.uuid for k, v in ps.items()}

        def pm(project: str, user: str, role: str) -> ProjectMember:
            return ProjectMember(companyUuid=c.uuid, projectUuid=project, userUuid=user, role=role)

        s.add_all(
            [
                pm(w.p["admin"], w.u[1], "admin"),
                pm(w.p["admin"], w.u[2], "viewer"),
                pm(w.p["over"], w.u[3], "editor"),
                pm(w.p["gadm"], w.u[4], "viewer"),
            ]
        )
        a2 = Agent(companyUuid=c.uuid, name="a2", ownerUuid=w.u[1])
        orphan = Agent(companyUuid=c.uuid, name="orphan")
        s.add_all([a2, orphan])
        await s.flush()
        w.a2, w.orphan = a2.uuid, orphan.uuid
    return w


def _user(w: SimpleNamespace, i: int) -> UserAuthContext:
    return UserAuthContext(company_uuid=w.c, actor_uuid=w.u[i])


def _actors(w: SimpleNamespace) -> dict[str, UserAuthContext | AgentAuthContext]:
    out: dict[str, UserAuthContext | AgentAuthContext] = {f"u{i + 1}": _user(w, i) for i in range(5)}
    out["agent-of-u2"] = AgentAuthContext(company_uuid=w.c, actor_uuid=w.a2, agent_name="a2", owner_uuid=w.u[1])
    out["orphan-agent"] = AgentAuthContext(company_uuid=w.c, actor_uuid=w.orphan, agent_name="o")
    return out


EXPECTED = {  # project -> {actor: level}; "*" is the default for unlisted actors, otherwise "none"
    "pub": {"*": "editor", "u1": "admin"},  # no Admin member and no group: the fallback applies to public projects too
    "noadmin": {"u1": "admin"},  # first user is the implicit Admin; nobody else sees it
    "admin": {"u2": "admin", "u3": "viewer", "agent-of-u2": "admin"},  # fallback is gone once a real Admin exists
    "gpub": {"u1": "admin", "u3": "viewer"},  # group has no Admin -> u1 implicit group admin; u3 inherits viewer
    "gadm": {
        "u2": "admin",
        "u4": "viewer",
        "agent-of-u2": "admin",
    },  # group Admin u2, group viewer u4, project viewer u5
    "gnone": {"u1": "admin"},
    "dangling": {"u1": "admin"},  # a missing group is treated as no group
    "over": {"u2": "admin", "u4": "editor", "agent-of-u2": "admin"},  # local editor beats inherited viewer
    "other": {},
}
EXPECTED["gadm"]["u5"] = "viewer"  # u5 is the project-level viewer on gadm


@needs_db
async def test_levels_match_the_pinned_table(session_factory: async_sessionmaker[AsyncSession]) -> None:
    w = await _world(session_factory)
    async with session_factory() as s:
        for name, expected in EXPECTED.items():
            for actor_name, actor in _actors(w).items():
                got = (await pa.compute_project_access(s, actor, w.p[name])).level
                want = expected.get(actor_name, expected.get("*", "none"))
                assert got == want, (name, actor_name, got, want)


@needs_db
async def test_list_filter_matches_per_project_resolver(session_factory: async_sessionmaker[AsyncSession]) -> None:
    w = await _world(session_factory)
    async with session_factory() as s:
        for actor_name, actor in _actors(w).items():
            scope = pa.AccessScope(s, actor)
            listed = set(await pa.accessible_project_uuids(scope))
            resolved = {uid for uid in w.p.values() if (await pa.compute_project_access(s, actor, uid)).level != "none"}
            assert listed == resolved, actor_name
            assert w.p["other"] not in listed  # another tenant is never listed


@needs_db
async def test_member_listing_and_recipient_filter_match_the_resolver(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    w = await _world(session_factory)
    async with session_factory() as s:
        for name, project_uuid in w.p.items():
            if name == "other":
                continue
            members = await pa.private_project_member_uuids(s, w.c, project_uuid)
            if name == "pub":
                assert members is None
                continue
            visible_users = {
                u
                for i, u in enumerate(w.u)
                if (await pa.compute_project_access(s, _user(w, i), project_uuid)).level != "none"
            }
            assert set(members or []) == visible_users, name
            recipients = [("user", u) for u in w.u] + [("agent", w.a2), ("agent", w.orphan), ("user", w.outsider)]
            kept = await pa.filter_recipients_by_project_access(s, w.c, project_uuid, recipients, key=lambda r: r)
            expected = [("user", u) for u in w.u if u in visible_users]
            if w.u[1] in visible_users:
                expected.append(("agent", w.a2))  # agents ride on their owner's access
            assert sorted(kept) == sorted(expected), name
        # public project: any user / agent passes; unknown types never do
        probe = [("user", "x"), ("agent", "y"), ("team", "z")]
        kept = await pa.filter_recipients_by_project_access(s, w.c, w.p["pub"], probe, key=lambda r: r)
        assert kept == [("user", "x"), ("agent", "y")]
        other = await pa.filter_recipients_by_project_access(s, w.c, w.p["other"], [("user", w.u[0])], key=lambda r: r)
        assert other == []


@needs_db
async def test_third_party_check_agrees_with_direct_resolution(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    w = await _world(session_factory)
    async with session_factory() as s:
        assert await pa.can_actor_access_project(s, w.c, "user", w.u[0], w.p["noadmin"], "admin")
        assert not await pa.can_actor_access_project(s, w.c, "user", w.u[1], w.p["noadmin"], "viewer")
        assert await pa.can_actor_access_project(s, w.c, "agent", w.a2, w.p["admin"], "admin")
        assert not await pa.can_actor_access_project(s, w.c, "agent", w.orphan, w.p["admin"], "viewer")
        assert await pa.can_actor_access_project(s, w.c, "agent", w.orphan, w.p["pub"], "editor")
        assert not await pa.can_actor_access_project(s, w.c, "agent", w.orphan, w.p["pub"], "admin")
        assert not await pa.can_actor_access_project(s, w.c, "agent", "missing", w.p["pub"], "viewer")
        assert not await pa.can_actor_access_project(s, w.c, "team", w.u[0], w.p["pub"], "viewer")
        assert not await pa.can_actor_access_project(s, w.d, "user", w.outsider, w.p["pub"], "viewer")  # wrong tenant


@needs_db
async def test_require_helpers_raise_404_for_hidden_and_403_for_insufficient(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    w = await _world(session_factory)
    async with session_factory() as s:
        stranger = pa.AccessScope(s, _user(w, 3))  # u4
        with pytest.raises(pa.ProjectNotFoundError):  # hidden == nonexistent, same message
            await pa.require_project_access(stranger, w.p["noadmin"], "viewer")
        with pytest.raises(pa.ProjectNotFoundError) as missing:
            await pa.require_project_access(stranger, _id(), "viewer")
        assert missing.value.message == "Project not found"
        viewer = pa.AccessScope(s, _user(w, 2))  # u3: viewer of "admin"
        project, level = await pa.require_project_access(viewer, w.p["admin"], "viewer")
        assert (project.uuid, level) == (w.p["admin"], "viewer")
        with pytest.raises(pa.ProjectAccessDeniedError):
            await pa.require_project_access(viewer, w.p["admin"], "editor")
        # operations: private manage needs admin; public manage needs editor; members/visibility always admin
        with pytest.raises(pa.ProjectAccessDeniedError, match="Only project admins can manage this project"):
            await pa.require_project_operation(viewer, w.p["admin"], "manage_project")
        await pa.require_project_operation(stranger, w.p["pub"], "manage_project")
        for op in ("manage_members", "change_visibility"):
            with pytest.raises(pa.ProjectAccessDeniedError, match="Only project admins can perform this action"):
                await pa.require_project_operation(stranger, w.p["pub"], op)
        admin = pa.AccessScope(s, _user(w, 1))  # u2
        await pa.require_project_operation(admin, w.p["admin"], "manage_members")
        with pytest.raises(pa.ProjectNotFoundError):  # cross-tenant project
            await pa.require_project_access(admin, w.p["other"], "viewer")


@needs_db
async def test_scope_memoises_until_invalidated(session_factory: async_sessionmaker[AsyncSession]) -> None:
    w = await _world(session_factory)
    async with session_factory() as s:
        scope = pa.AccessScope(s, _user(w, 3))  # u4: no access to the private "admin" project
        assert (await pa.get_project_access(scope, w.p["admin"])).level == "none"
        s.add(ProjectMember(companyUuid=w.c, projectUuid=w.p["admin"], userUuid=w.u[3], role="editor"))
        await s.flush()
        assert (await pa.get_project_access(scope, w.p["admin"])).level == "none"  # stale on purpose
        scope.invalidate(w.p["admin"])
        assert (await pa.get_project_access(scope, w.p["admin"])).level == "editor"
        await s.rollback()


@needs_db
async def test_implicit_admin_helpers(session_factory: async_sessionmaker[AsyncSession]) -> None:
    w = await _world(session_factory)
    async with session_factory() as s:
        assert await pa.first_company_user(s, w.c) == w.u[0]
        assert await pa.first_company_user(s, w.d) == w.outsider
        assert await pa.first_company_user(s, _id()) is None
        assert await pa.implicit_project_admin(s, w.c, w.p["admin"]) is None  # a real Admin exists
        assert await pa.implicit_project_admin(s, w.c, w.p["noadmin"]) == w.u[0]
        assert await pa.implicit_project_admin(s, w.c, w.p["gadm"]) is None  # live group supplies its own Admin
        assert await pa.implicit_project_admin(s, w.c, w.p["dangling"]) == w.u[0]
        assert await pa.implicit_project_admin(s, w.d, w.p["noadmin"]) is None  # tenant-scoped
        assert await pa.implicit_group_admin(s, w.c, w.g_adm) is None
        assert await pa.implicit_group_admin(s, w.c, w.g_none) == w.u[0]
        assert await pa.implicit_group_admin(s, w.c, _id()) is None
        # projects with a live group never need a project-level fallback; "admin" has a real Admin
        assert set(await pa.implicit_project_admin_uuids(s, w.c)) == {w.p[k] for k in ("pub", "noadmin", "dangling")}


# ---- groups --------------------------------------------------------------------------------------------------
# group -> actor -> (explicit_role, can_manage, can_create_project); an actor with no entry is hidden or role-less
GROUP_EXPECTED: dict[str, dict[str, tuple[str | None, bool, bool]]] = {
    "g_pub": {"*": (None, True, True), "u1": ("admin", True, True), "u3": ("viewer", True, True)},
    "g_adm": {"u2": ("admin", True, True), "u4": ("viewer", False, False), "agent-of-u2": ("admin", True, True)},
    "g_none": {"u1": ("admin", True, True)},
}


@needs_db
async def test_group_access_matches_pinned_table_and_discovery_filter(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    w = await _world(session_factory)
    groups = {"g_pub": w.g_pub, "g_adm": w.g_adm, "g_none": w.g_none}
    async with session_factory() as s:
        for gname, guuid in groups.items():
            for actor_name, actor in _actors(w).items():
                access = await pa.get_group_access(pa.AccessScope(s, actor), guuid)
                expect = GROUP_EXPECTED[gname]
                want = expect.get(actor_name, expect.get("*"))
                if want is None:
                    # no grant: either hidden, or visible only through a child project WITHOUT any authority
                    assert (access.explicit_role is None and not access.can_manage) or access.group is None, (
                        gname,
                        actor_name,
                    )
                    continue
                assert access.group is not None, (gname, actor_name)
                got = (access.explicit_role, access.can_manage, access.can_create_project)
                assert got == want, (gname, actor_name)
        for actor_name, actor in _actors(w).items():  # consistency: SQL discovery filter == "not hidden"
            scope = pa.AccessScope(s, actor)
            listed = set(await pa.accessible_group_uuids(scope))
            visible = {g for g in groups.values() if (await pa.get_group_access(scope, g)).group is not None}
            assert listed == visible, actor_name


@needs_db
async def test_group_operations_gate(session_factory: async_sessionmaker[AsyncSession]) -> None:
    w = await _world(session_factory)
    every = ("manage_group", "create_project", "manage_members", "change_visibility", "delete_group", "read_members")
    async with session_factory() as s:
        viewer = pa.AccessScope(s, _user(w, 3))  # u4: viewer of private g_adm
        assert (await pa.require_group_operation(viewer, w.g_adm, "read_members")).explicit_role == "viewer"
        for op in every[:-1]:
            with pytest.raises(pa.ProjectAccessDeniedError, match="Insufficient project group access"):
                await pa.require_group_operation(viewer, w.g_adm, op)  # type: ignore[arg-type]
        outsider_user = pa.AccessScope(s, _user(w, 4))  # u5: no group membership; public group => manage/create only
        await pa.require_group_operation(outsider_user, w.g_pub, "manage_group")
        await pa.require_group_operation(outsider_user, w.g_pub, "create_project")
        for op in ("manage_members", "change_visibility", "delete_group", "read_members"):
            with pytest.raises(pa.ProjectAccessDeniedError):
                await pa.require_group_operation(outsider_user, w.g_pub, op)  # type: ignore[arg-type]
        with pytest.raises(pa.GroupNotFoundError):
            await pa.require_group_operation(outsider_user, w.g_none, "read_members")  # hidden private group
        with pytest.raises(pa.GroupNotFoundError):
            await pa.require_group_operation(outsider_user, _id(), "read_members")
        admin = pa.AccessScope(s, _user(w, 1))
        for op in every:
            await pa.require_group_operation(admin, w.g_adm, op)  # type: ignore[arg-type]
        info = await pa.get_group_access(pa.AccessScope(s, _user(w, 0)), w.g_none)
        assert (info.implicit_admin, info.access_initialized, info.level) == (True, True, "admin")
        foreign = pa.AccessScope(s, AgentAuthContext(company_uuid=w.d, actor_uuid=w.a2, agent_name="x"))
        assert (await pa.get_group_access(foreign, w.g_pub)).group is None  # cross-tenant


# ---- entities ------------------------------------------------------------------------------------------------
@needs_db
async def test_entity_resolution_and_access(session_factory: async_sessionmaker[AsyncSession]) -> None:
    w = await _world(session_factory)
    priv, pub = w.p["admin"], w.p["pub"]
    async with session_factory() as s, s.begin():
        owner = w.u[1]
        idea = Idea(companyUuid=w.c, projectUuid=priv, title="i", createdByUuid=owner)
        pub_idea = Idea(companyUuid=w.c, projectUuid=pub, title="pi", createdByUuid=owner)
        task = Task(companyUuid=w.c, projectUuid=priv, title="t", createdByUuid=owner)
        doc = Document(companyUuid=w.c, projectUuid=priv, type="prd", title="d", createdByUuid=owner)
        s.add_all([idea, pub_idea, task, doc])
        await s.flush()

        def comment(target_type: str, target: str) -> Comment:
            return Comment(
                companyUuid=w.c,
                targetType=target_type,
                targetUuid=target,
                content="x",
                authorType="user",
                authorUuid=owner,
            )

        c1 = comment("task", task.uuid)
        s.add(c1)
        await s.flush()
        c2, orphan_c = comment("comment", c1.uuid), comment("idea", _id())
        prop = Proposal(
            companyUuid=w.c, projectUuid=pub, title="p", inputType="idea", createdByUuid=owner,
            inputUuids=[idea.uuid, pub_idea.uuid, 7],
        )  # fmt: skip
        doc_prop = Proposal(
            companyUuid=w.c, projectUuid=pub, title="dp", inputType="document", createdByUuid=owner,
            inputUuids=[doc.uuid],
        )  # fmt: skip
        s.add_all([c2, orphan_c, prop, doc_prop])
        await s.flush()
        ids = {
            "idea": idea.uuid, "task": task.uuid, "doc": doc.uuid, "c1": c1.uuid, "c2": c2.uuid,
            "orphan": orphan_c.uuid, "prop": prop.uuid, "doc_prop": doc_prop.uuid,
        }  # fmt: skip
    async with session_factory() as s:

        async def resolve(kind: str, uid: str, company: str = w.c) -> str | None:
            return await pa.resolve_entity_project_uuid(s, company, kind, uid)

        assert await resolve("project", priv) == priv and await resolve("project", priv, w.d) is None
        assert await resolve("idea", ids["idea"]) == priv and await resolve("task", ids["task"]) == priv
        assert await resolve("document", ids["doc"]) == priv and await resolve("proposal", ids["prop"]) == pub
        assert await resolve("comment", ids["c1"]) == priv  # comment -> its task's project
        assert await resolve("comment", ids["c2"]) is None  # comment on a comment is not resolvable (legacy)
        assert await resolve("comment", ids["orphan"]) is None and await resolve("idea", ids["idea"], w.d) is None
        assert await resolve("bogus", ids["idea"]) is None
        member, outsider = pa.AccessScope(s, _user(w, 1)), pa.AccessScope(s, _user(w, 4))
        assert await pa.require_entity_access(member, "idea", ids["idea"], "editor") == (priv, "admin")
        for kind, key in (("idea", "idea"), ("task", "task"), ("document", "doc"), ("comment", "c1")):
            with pytest.raises(pa.ProjectNotFoundError) as hidden:
                await pa.require_entity_access(outsider, kind, ids[key], "viewer")
            assert hidden.value.message == f"{kind.title()} not found"  # label follows the entity type
        with pytest.raises(pa.ProjectNotFoundError, match="Task not found"):
            await pa.require_entity_access(member, "task", _id(), "viewer")
        viewer = pa.AccessScope(s, _user(w, 2))
        with pytest.raises(pa.ProjectAccessDeniedError):
            await pa.require_entity_access(viewer, "task", ids["task"], "editor")
        # a proposal's stored inputs must all stay readable
        await pa.require_proposal_inputs_access(member, ids["prop"])
        with pytest.raises(pa.ProjectNotFoundError, match="Idea not found"):
            await pa.require_proposal_inputs_access(outsider, ids["prop"])  # one input lives in a private project
        with pytest.raises(pa.ProjectNotFoundError, match="Document not found"):
            await pa.require_proposal_inputs_access(outsider, ids["doc_prop"])
        with pytest.raises(pa.ProjectNotFoundError, match="Proposal not found"):
            await pa.require_proposal_inputs_access(member, _id())
        rows = [SimpleNamespace(p=priv), SimpleNamespace(p=pub), SimpleNamespace(p=None), SimpleNamespace(p=_id())]
        kept = await pa.filter_rows_by_project_access(outsider, rows, lambda x: x.p)
        assert [x.p for x in kept] == [pub]  # hidden, missing-project and unknown-project rows are dropped
        assert await pa.filter_rows_by_project_access(outsider, [], lambda x: x) == []
