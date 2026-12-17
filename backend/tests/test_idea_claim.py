"""Phase 5, ideas part 3: assignee eligibility, claim and release (service level; HTTP pinned by golden 60)."""

from typing import Any

import pytest
from sqlalchemy import select

from app.core.errors import ApiError
from app.models.schema import Agent, AgentInstance, Idea, User
from app.services import assignee_access as aa
from app.services import ideas as svc
from app.services import project_members as pm
from tests.conftest import ADMIN_URL
from tests.test_ideas import bad, mk, row
from tests.test_project_groups import SF, U, _world, run
from tests.test_projects import create

pytestmark = pytest.mark.skipif(not ADMIN_URL, reason="FOUNDRY_TEST_DATABASE_URL not set")


async def agents(sf: SF, w: Any) -> dict[str, str]:
    async with sf() as s, s.begin():
        owned = Agent(name="owned", companyUuid=w.c, ownerUuid=w.u[2])
        ownerless = Agent(name="ownerless", companyUuid=w.c, ownerUuid=None)
        s.add_all([owned, ownerless])
        await s.flush()
        inst = AgentInstance(companyUuid=w.c, agentUuid=owned.uuid, host="h", cwd="/x")
        s.add(inst)
        await s.flush()
        return {"owned": owned.uuid, "ownerless": ownerless.uuid, "inst": inst.uuid}


async def claim(sf: SF, w: Any, idea: str, atype: str, auuid: str, **kw: Any) -> dict[str, Any]:
    args: dict[str, Any] = {
        "company_uuid": w.c,
        "idea_uuid": idea,
        "assignee_type": atype,
        "assignee_uuid": auuid,
        "assigned_by_type": None,
        "assigned_by_uuid": None,
        "instance_uuid": None,
    } | kw
    async with sf() as s:
        return await svc.claim_idea(s, **args)


async def test_assignee_access_by_actor_kind(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    ag = await agents(sf, w)
    private = (await create(sf, w, 1, "Priv", visibility="private"))["uuid"]
    public = (await create(sf, w, 1, "Pub"))["uuid"]
    await run(sf, pm.add_member, U(w, 1), private, w.u[2], "editor")  # owner of the agent
    await run(sf, pm.add_member, U(w, 1), private, w.u[3], "viewer")
    async with sf() as s:
        ok = aa.assert_assignee_project_access
        await ok(s, w.c, "user", w.u[2], private)  # editor member
        await ok(s, w.c, "agent", ag["owned"], private)  # via owner's membership
        await ok(s, w.c, "agent_instance", ag["inst"], private)  # via its agent
        await ok(s, w.c, "agent", ag["ownerless"], public)  # ownerless only on public
        for kind, who, project in [
            ("user", w.u[3], private),  # viewer
            ("user", w.u[4], private),  # not a member
            ("user", w.disabled, public),  # inactive user is not eligible even on public
            ("user", w.removed, public),
            ("user", w.outsider, public),  # other company
            ("agent", ag["ownerless"], private),
            ("agent", "ghost", public),
            ("agent_instance", "ghost", public),
            ("team", w.u[1], public),
        ]:
            with pytest.raises(ApiError) as e:
                await ok(s, w.c, kind, who, project)
            assert e.value.status == 403 and e.value.message == aa.ASSIGNEE_ACCESS_DENIED_MESSAGE, (kind, who)


async def test_instance_of_another_company_is_not_eligible(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    p = (await create(sf, w, 1, "P"))["uuid"]
    async with sf() as s, s.begin():
        d_agent = Agent(name="d", companyUuid=w.d)
        s.add(d_agent)
        await s.flush()
        inst = AgentInstance(companyUuid=w.d, agentUuid=d_agent.uuid, host="", cwd=None)
        s.add(inst)
        await s.flush()
        foreign = inst.uuid
    async with sf() as s:
        with pytest.raises(ApiError) as e:
            await aa.assert_assignee_project_access(s, w.c, "agent_instance", foreign, p)
    assert e.value.status == 403


async def test_claim_without_provenance_keeps_stale_assigned_by(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    p = (await create(sf, w, 1, "P"))["uuid"]
    i = (await mk(sf, w, p, "i"))["uuid"]
    async with sf() as s, s.begin():
        idea = (await s.execute(select(Idea).where(Idea.uuid == i))).scalar_one()
        idea.assignedByType, idea.assignedByUuid = "user", w.u[3]  # leftover from an out-of-band unassign
    await claim(sf, w, i, "user", w.u[1])  # no provenance supplied: legacy leaves the columns untouched
    got = await row(sf, i)
    assert got and (got.assignedByType, got.assignedByUuid) == ("user", w.u[3])


async def test_resolve_live_assignee(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    ag = await agents(sf, w)
    async with sf() as s:
        user = await aa.resolve_live_assignee(s, w.c, "user", w.u[1])
        assert user is not None and (user.type, user.uuid) == ("user", w.u[1])
        inst = await aa.resolve_live_assignee(s, w.c, "agent_instance", ag["inst"])
        assert inst is not None and (inst.type, inst.uuid, inst.name) == ("agent", ag["owned"], "owned")
        assert (await aa.resolve_live_assignee(s, w.c, "agent", ag["ownerless"])) is not None
        assert await aa.resolve_live_assignee(s, w.d, "agent", ag["owned"]) is None  # company scoped
        assert await aa.resolve_live_assignee(s, w.c, "agent_instance", "ghost") is None
        assert await aa.resolve_live_assignee(s, w.c, "weird", "x") is None
        assert (await aa.resolve_live_assignee(s, w.c, "user", w.removed)) is not None  # historical rows still resolve


async def test_claim_by_user_agent_and_pinned_instance(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    ag = await agents(sf, w)
    p = (await create(sf, w, 1, "P"))["uuid"]
    a, b, c = [(await mk(sf, w, p, n))["uuid"] for n in "abc"]
    out = await claim(sf, w, a, "user", w.u[1], assigned_by_type="user", assigned_by_uuid=w.u[1])
    assert out["status"] == "elaborating" and out["assignee"]["uuid"] == w.u[1] and out["project"]["uuid"] == p
    assert out["assignee"]["assignedBy"]["uuid"] == w.u[1] and out["assignee"]["assignedAt"]
    plain = await claim(sf, w, b, "agent", ag["owned"])  # agent self-claim: no provenance
    assert plain["assignee"]["type"] == "agent" and plain["assignee"]["assignedBy"] is None
    pinned = await claim(
        sf, w, c, "agent", ag["owned"], instance_uuid=ag["inst"], assigned_by_type="user", assigned_by_uuid=w.u[1]
    )
    assert pinned["assignee"]["type"] == "agent_instance" and pinned["assignee"]["uuid"] == ag["inst"]
    assert pinned["assignee"]["instance"] == {"agentUuid": ag["owned"], "host": "h", "cwd": "/x"}


async def test_claim_rules(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    ag = await agents(sf, w)
    p = (await create(sf, w, 1, "P", visibility="private"))["uuid"]
    idea = (await mk(sf, w, p, "i"))["uuid"]
    await bad(claim(sf, w, idea, "user", w.u[4]), 403, "Assignee does not have access")  # non-member
    await bad(claim(sf, w, idea, "agent", ag["owned"], instance_uuid="ghost"), 400, "Agent instance not found")
    await bad(
        claim(sf, w, idea, "agent", ag["owned"], instance_uuid=""), 403, "Assignee does not have access"
    )  # "" = no pin
    assert (await row(sf, idea)).status == "open"  # type: ignore[union-attr]
    await claim(sf, w, idea, "user", w.u[1])
    await bad(claim(sf, w, idea, "user", w.u[1]), 409, "already claimed")
    await bad(claim(sf, w, "nope", "user", w.u[1]), 409, "already claimed")
    done = (await mk(sf, w, p, "done"))["uuid"]
    async with sf() as s, s.begin():
        (await s.execute(select(Idea).where(Idea.uuid == done))).scalar_one().status = "completed"  # legacy value
    await bad(claim(sf, w, done, "user", w.u[1]), 400, "elaborated")
    other = (await create(sf, w, 4, "Other"))["uuid"]
    foreign_inst = (await mk(sf, w, other, "f"))["uuid"]
    async with sf() as s, s.begin():
        s.add(User(companyUuid=w.d, oidcSub="zz", email="zz@example.test"))
        d_agent = Agent(name="d", companyUuid=w.d)
        s.add(d_agent)
        await s.flush()
        s.add(AgentInstance(companyUuid=w.d, agentUuid=d_agent.uuid, host="", cwd=None))
        await s.flush()
        d_inst = (await s.execute(select(AgentInstance.uuid).where(AgentInstance.companyUuid == w.d))).scalar_one()
    await bad(claim(sf, w, foreign_inst, "agent", ag["owned"], instance_uuid=d_inst), 400, "Agent instance not found")


async def test_release_resets_unless_elaborated(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    p = (await create(sf, w, 1, "P"))["uuid"]
    a = (await mk(sf, w, p, "a"))["uuid"]
    b = (await mk(sf, w, p, "b"))["uuid"]
    await claim(sf, w, a, "user", w.u[1], assigned_by_type="user", assigned_by_uuid=w.u[1])
    await claim(sf, w, b, "user", w.u[1], assigned_by_type="user", assigned_by_uuid=w.u[1])
    async with sf() as s, s.begin():
        for uuid, status in ((a, "elaborating"), (b, "elaborated")):
            idea = (await s.execute(select(Idea).where(Idea.uuid == uuid))).scalar_one()
            idea.status, idea.elaborationDepth, idea.elaborationStatus = status, "standard", "validating"
            idea.cwdHost, idea.runtimeCwd, idea.cwdSource = "h", "/w", "x"
    async with sf() as s:
        out = await svc.release_idea(s, w.c, a)
        kept = await svc.release_idea(s, w.c, b)
    assert out["status"] == "open" and out["assignee"] is None and "elaborationStatus" not in out
    ra, rb = await row(sf, a), await row(sf, b)
    assert (
        ra and (ra.elaborationDepth, ra.elaborationStatus, ra.assignedByUuid, ra.cwdHost, ra.runtimeCwd) == (None,) * 5
    )
    assert (
        rb and rb.assigneeUuid is None and rb.assignedAt is None and rb.assignedByType is None and rb.cwdSource is None
    )
    assert kept["status"] == "elaborated" and kept["elaborationStatus"] == "validating"  # lifecycle preserved
    assert rb.elaborationDepth == "standard"
    async with sf() as s:
        await bad(svc.release_idea(s, w.c, "nope"), 400, "Idea not found")
