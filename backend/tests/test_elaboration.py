"""Phase 5, elaboration service: rounds, answers, resolve, skip (service level; no legacy REST route to golden)."""

from typing import Any

import pytest
from sqlalchemy import select

from app.models.schema import Agent, AgentInstance, Idea
from app.services import elaboration as el
from tests.conftest import ADMIN_URL
from tests.test_idea_claim import claim
from tests.test_ideas import acts, bad, mk, row
from tests.test_project_groups import SF, _world
from tests.test_projects import create

pytestmark = pytest.mark.skipif(not ADMIN_URL, reason="FOUNDRY_TEST_DATABASE_URL not set")


def q(qid: str, **kw: Any) -> dict[str, Any]:
    return {
        "id": qid,
        "text": f"Question {qid}?",
        "category": "scope",
        "options": [{"id": "a", "label": "A"}, {"id": "b", "label": "B"}],
    } | kw


async def setup(sf: SF) -> tuple[Any, str, str]:
    w = await _world(sf)
    p = (await create(sf, w, 1, "P"))["uuid"]
    i = (await mk(sf, w, p, "idea"))["uuid"]
    await claim(sf, w, i, "user", w.u[1])  # status -> elaborating, assignee u1
    return w, p, i


async def start(sf: SF, w: Any, idea: str, questions: list[dict[str, Any]], actor: str | None = None) -> dict[str, Any]:
    async with sf() as s:
        return await el.start_elaboration(
            s,
            company_uuid=w.c,
            idea_uuid=idea,
            actor_uuid=actor or w.u[1],
            actor_type="user",
            depth="standard",
            questions=questions,
        )


async def answer(sf: SF, w: Any, idea: str, answers: list[dict[str, Any]], rnd: str | None = None) -> dict[str, Any]:
    async with sf() as s:
        return await el.answer_elaboration(
            s,
            company_uuid=w.c,
            idea_uuid=idea,
            round_uuid=rnd,
            actor_uuid=w.u[1],
            actor_type="user",
            answers=answers,
        )


def pick(qid: str, opt: str = "a") -> dict[str, Any]:
    return {"questionId": qid, "selectedOptionId": opt, "customText": None}


def test_question_validation() -> None:
    v = el.validate_questions_format
    for qs, msg in [
        ([], "At least 1 question is required"),
        ([q(str(n)) for n in range(16)], "Maximum 15 questions per round"),
        ([q("x", text="  ")], "Question 'x' has empty text"),
        ([q("x", options=[{"id": "a", "label": "A"}])], "Question 'x' must have 2-5 options, got 1"),
        ([q("x", options=None)], "Question 'x' must have 2-5 options, got 0"),
        (
            [q("x", options=[{"id": "a", "label": "A"}, {"id": "b"}])],
            "Question 'x' has an option with missing id or label",
        ),
    ]:
        with pytest.raises(Exception) as e:
            v(qs)
        assert msg == str(getattr(e.value, "message", e.value)), msg
    v([q("ok", options=[{"id": str(n), "label": "L"} for n in range(5)])])


async def test_start_creates_round_and_moves_idea(session_factory: SF) -> None:
    sf = session_factory
    w, _, i = await setup(sf)
    out = await start(sf, w, i, [q("q1"), q("q2", required=False)])
    assert (out["roundNumber"], out["status"], out["isAppended"]) == (1, "pending_answers", False)
    assert [x["required"] for x in out["questions"]] == [True, False]
    assert out["createdBy"] == {"type": "user", "uuid": w.u[1]} and out["validatedAt"] is None
    idea = await row(sf, i)
    assert idea and (idea.status, idea.elaborationDepth, idea.elaborationStatus) == (
        "elaborating",
        "standard",
        "pending_answers",
    )
    assert (await acts(sf, i))[-1] == (
        "elaboration_started",
        {"depth": "standard", "questionCount": 2, "roundNumber": 1},
    )


async def test_start_guards(session_factory: SF) -> None:
    sf = session_factory
    w, p, i = await setup(sf)
    fresh = (await mk(sf, w, p, "fresh"))["uuid"]
    async with sf() as s:
        await bad(el.start_elaboration(s, company_uuid=w.c, idea_uuid="ghost", actor_uuid=w.u[1], actor_type="user",
                                       depth="standard", questions=[q("a")]), 404, "Idea not found")  # fmt: skip
    await bad(start(sf, w, i, [q("a")], actor=w.u[2]), 403, "Only the assigned agent can start elaboration")
    await bad(start(sf, w, fresh, [q("a")], actor=w.u[1]), 403, "Only the assigned agent")  # unassigned
    await claim(sf, w, fresh, "user", w.u[1])
    async with sf() as s, s.begin():
        (await s.execute(select(Idea).where(Idea.uuid == fresh))).scalar_one().status = "open"
    await bad(start(sf, w, fresh, [q("a")]), 400, "Cannot start elaboration from status 'open'")
    await bad(start(sf, w, i, []), 400, "At least 1 question is required")


async def test_instance_pinned_assignee_owner_may_start(session_factory: SF) -> None:
    sf = session_factory
    w, p, _ = await setup(sf)
    async with sf() as s, s.begin():
        a = Agent(name="bot", companyUuid=w.c, ownerUuid=w.u[1])
        s.add(a)
        await s.flush()
        inst = AgentInstance(companyUuid=w.c, agentUuid=a.uuid, host="h", cwd="/x")
        s.add(inst)
        await s.flush()
        agent, instance = a.uuid, inst.uuid
    pinned = (await mk(sf, w, p, "pinned"))["uuid"]
    await claim(sf, w, pinned, "agent", agent, instance_uuid=instance)
    out = await start(sf, w, pinned, [q("a")], actor=agent)  # actor is the owning agent, assignee is the instance
    assert out["roundNumber"] == 1


async def test_round_cap_and_appended_round_keeps_resolved_state(session_factory: SF) -> None:
    sf = session_factory
    w, _, i = await setup(sf)
    for _ in range(10):
        await start(sf, w, i, [q("a")])
        await answer(sf, w, i, [pick("a")])
    await bad(start(sf, w, i, [q("a")]), 400, "Maximum 10 elaboration rounds per Idea")

    w2, _, i2 = await setup(sf)
    await start(sf, w2, i2, [q("a")])
    await answer(sf, w2, i2, [pick("a")])
    async with sf() as s:
        await el.resolve_elaboration(s, company_uuid=w2.c, idea_uuid=i2, actor_uuid=w2.u[1], actor_type="user")
    out = await start(sf, w2, i2, [q("z")])  # idea is `elaborated`: a supplement round
    assert out["isAppended"] is True and out["roundNumber"] == 2
    idea = await row(sf, i2)
    assert idea and (idea.status, idea.elaborationStatus) == ("elaborated", "resolved")
    await answer(sf, w2, i2, [pick("z")])  # answering must not flip a resolved idea back to validating
    idea = await row(sf, i2)
    assert idea and idea.elaborationStatus == "resolved"


async def test_answer_flow_and_validation(session_factory: SF) -> None:
    sf = session_factory
    w, _, i = await setup(sf)
    rnd = await start(sf, w, i, [q("q1"), q("q2"), q("q3", required=False)])
    await bad(answer(sf, w, i, [pick("nope")]), 400, "Question 'nope' not found in round")
    await bad(answer(sf, w, i, [pick("q1", "zzz")]), 400, "Invalid option 'zzz' for question 'q1'")
    await bad(
        answer(sf, w, i, [{"questionId": "q1", "selectedOptionId": None, "customText": "  "}]),
        400,
        "Question 'q1': custom text is required when no option is selected",
    )
    # one bad answer rolls back the good one before it (B-32)
    await bad(answer(sf, w, i, [pick("q1"), pick("q2", "zzz")]), 400, "Invalid option")
    async with sf() as s:
        assert (await el.get_elaboration(s, w.c, i))["summary"]["answeredQuestions"] == 0

    part = await answer(sf, w, i, [pick("q1")], rnd["uuid"])
    assert part["status"] == "pending_answers"
    done = await answer(sf, w, i, [{"questionId": "q2", "selectedOptionId": None, "customText": "my own"}])
    assert done["status"] == "answered"  # the optional q3 stays open
    ans = {x["questionId"]: x["answer"] for x in done["questions"]}
    assert ans["q3"] is None and ans["q2"]["customText"] == "my own" and ans["q1"]["selectedOptionId"] == "a"
    assert ans["q1"]["answeredBy"] == {"type": "user", "uuid": w.u[1]}
    idea = await row(sf, i)
    assert idea and idea.elaborationStatus == "validating"
    await bad(answer(sf, w, i, [pick("q1")], rnd["uuid"]), 400, "Round is 'answered', expected 'pending_answers'")
    await bad(answer(sf, w, i, [pick("q1")]), 400, "no active round to answer")
    await bad(answer(sf, w, i, [pick("q1")], "ghost"), 404, "Elaboration round not found")
    assert (await acts(sf, i))[-1][0] == "elaboration_answered"


async def test_two_active_rounds_need_an_explicit_round(session_factory: SF) -> None:
    sf = session_factory
    w, _, i = await setup(sf)
    await start(sf, w, i, [q("a")])
    await start(sf, w, i, [q("a")])  # legacy does not forbid a second open round
    await bad(answer(sf, w, i, [pick("a")]), 400, "multiple active rounds; specify roundUuid")


async def test_resolve_assignee_vs_gateway(session_factory: SF) -> None:
    sf = session_factory
    w, _, i = await setup(sf)

    async def resolve(actor: str, admin: bool = False) -> dict[str, Any]:
        async with sf() as s:
            return await el.resolve_elaboration(
                s, company_uuid=w.c, idea_uuid=i, actor_uuid=actor, actor_type="user", actor_is_idea_admin=admin
            )

    await bad(resolve(w.u[1]), 400, "Cannot resolve: the Idea has no elaboration rounds")
    await start(sf, w, i, [q("a")])
    await bad(resolve(w.u[1]), 400, "Cannot resolve: 1 round(s) still have unanswered questions")
    await answer(sf, w, i, [pick("a")])
    await bad(resolve(w.u[2]), 403, "Only the assigned agent or an idea:admin gateway can resolve elaboration")
    out = await resolve(w.u[2], admin=True)  # gateway, not the assignee
    assert (out["status"], out["depth"], out["summary"]["validatedRounds"]) == ("resolved", "standard", 1)
    idea = await row(sf, i)
    assert idea and idea.status == "elaborated"
    assert (await acts(sf, i))[-1] == ("elaboration_verified", {"totalRounds": 1})
    out = await resolve(w.u[1])  # re-resolving by the assignee is allowed and logs the self-validate action
    assert (await acts(sf, i))[-1][0] == "elaboration_resolved" and out["status"] == "resolved"


async def test_skip(session_factory: SF) -> None:
    sf = session_factory
    w, p, i = await setup(sf)

    async def skip(idea: str, actor: str, admin: bool = False) -> None:
        async with sf() as s:
            await el.skip_elaboration(
                s,
                company_uuid=w.c,
                idea_uuid=idea,
                actor_uuid=actor,
                actor_type="user",
                reason="obvious",
                actor_is_idea_admin=admin,
            )

    await bad(skip(i, w.u[2]), 403, "Only the assigned agent or an idea:admin gateway can skip elaboration")
    await skip(i, w.u[1])
    idea = await row(sf, i)
    assert idea and (idea.status, idea.elaborationDepth, idea.elaborationStatus) == (
        "elaborated",
        "minimal",
        "resolved",
    )
    assert (await acts(sf, i))[-1] == ("elaboration_skipped", {"reason": "obvious"})
    await bad(skip(i, w.u[1]), 400, "Cannot skip elaboration from status 'elaborated'")

    other = (await mk(sf, w, p, "o"))["uuid"]
    await claim(sf, w, other, "user", w.u[1])
    await skip(other, w.u[3], admin=True)
    assert (await acts(sf, other))[-1] == ("elaboration_verified", {"reason": "obvious", "viaSkip": True})
    await bad(skip("ghost", w.u[1]), 404, "Idea not found")


async def test_get_elaboration_empty_and_scoped(session_factory: SF) -> None:
    sf = session_factory
    w, _, i = await setup(sf)
    async with sf() as s:
        empty = await el.get_elaboration(s, w.c, i)
        assert empty == {
            "ideaUuid": i,
            "depth": None,
            "status": None,
            "rounds": [],
            "summary": {"totalQuestions": 0, "answeredQuestions": 0, "validatedRounds": 0, "pendingRound": None},
        }
        await bad(el.get_elaboration(s, w.d, i), 404, "Idea not found")  # other company
    await start(sf, w, i, [q("a")])
    async with sf() as s:
        got = await el.get_elaboration(s, w.c, i)
    assert got["summary"]["pendingRound"] == 1 and got["summary"]["totalQuestions"] == 1


async def test_http_routes_get_answers_skip(session_factory: SF) -> None:
    """Auth and session are overridden: this pins the route wiring (order, envelope, validation), not the login."""
    import httpx

    from app.auth.context import UserAuthContext
    from app.auth.dependencies import get_session, require_auth
    from tests.conftest import make_app

    sf = session_factory
    w, _, i = await setup(sf)
    await start(sf, w, i, [q("q1")])
    app = make_app()

    async def _session() -> Any:
        async with sf() as s:
            yield s

    app.dependency_overrides[get_session] = _session
    app.dependency_overrides[require_auth] = lambda: UserAuthContext(company_uuid=w.c, actor_uuid=w.u[1])
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        got = await c.get(f"/api/ideas/{i}/elaboration")
        assert got.status_code == 200 and got.json()["data"]["summary"]["pendingRound"] == 1
        bad_body = await c.post(f"/api/ideas/{i}/elaboration/answers", json={"answers": "x"})
        assert bad_body.status_code == 422
        wrong = await c.post(f"/api/ideas/{i}/elaboration/answers", json={"answers": [pick("q1", "zzz")]})
        assert wrong.status_code == 400 and "Invalid option" in wrong.json()["error"]["message"]
        ok = await c.post(f"/api/ideas/{i}/elaboration/answers", json={"answers": [pick("q1")]})
        assert ok.status_code == 200 and ok.json()["data"]["status"] == "answered"
        assert (await c.get("/api/ideas/ghost/elaboration")).status_code == 404
        assert (await c.post(f"/api/ideas/{i}/elaboration/skip", json={})).status_code == 422
        skipped = await c.post(f"/api/ideas/{i}/elaboration/skip", json={"reason": "r"})
        assert skipped.status_code == 200 and skipped.json()["data"] == {"skipped": True}
        again = await c.post(f"/api/ideas/{i}/elaboration/skip", json={"reason": "r"})
        assert again.status_code == 400  # now `elaborated`
