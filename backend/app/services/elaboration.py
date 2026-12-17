"""Elaboration (AI-DLC stage 3, requirements clarification). Port of elaboration.service.ts.

Legacy has no REST route for it: the UI reaches it through Next.js server actions and agents through MCP tools. This
port serves both (the REST routes in api/ideas.py are the server-action replacement; MCP wiring is Phase 6).

Not ported here, on purpose:
  * `verifyElaboration` (the human one-click "Verify Elaborate") rides on the stage-advance framework, which resolves
    the project agent cwd target (daemon, Phase 6). It lands with that slice.
  * The agent-team "product delegate" may start a round in legacy (`isIdeaTeamProductDelegate`); teams are not ported
    yet, so only the assignee may start one for now.
"""

from collections.abc import Mapping, Sequence
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError
from app.core.event_bus import event_bus
from app.core.request import js_trim
from app.core.response import ErrorCode, to_iso
from app.models.hooks import utcnow_ms
from app.models.schema import ElaborationQuestion, ElaborationRound, Idea
from app.services.activity import ActivityParams, create_activity_in_tx
from app.services.actor_identity import resolve_assignee_agent_uuid

MAX_ROUNDS = 10
MAX_QUESTIONS = 15


def _bad(message: str) -> ApiError:
    return ApiError(ErrorCode.BAD_REQUEST, message, 400)


def _not_found(message: str) -> ApiError:
    return ApiError(ErrorCode.NOT_FOUND, message, 404)


def _forbidden(message: str) -> ApiError:
    return ApiError(ErrorCode.FORBIDDEN, message, 403)


async def _idea(session: AsyncSession, company_uuid: str, idea_uuid: str) -> Idea:
    idea = (
        await session.execute(select(Idea).where(Idea.uuid == idea_uuid, Idea.companyUuid == company_uuid))
    ).scalar_one_or_none()
    if idea is None:
        raise _not_found("Idea not found")
    return idea


async def _is_assigned_to_actor(session: AsyncSession, company_uuid: str, idea: Idea, actor_uuid: str) -> bool:
    """Flat uuid match, or an `agent_instance` assignee whose owning agent is the actor."""
    if idea.assigneeUuid == actor_uuid:
        return True
    if idea.assigneeType == "agent_instance":
        owner = await resolve_assignee_agent_uuid(session, company_uuid, idea.assigneeType, idea.assigneeUuid)
        return owner is not None and owner == actor_uuid
    return False


def validate_questions_format(questions: Sequence[Mapping[str, Any]]) -> None:
    if len(questions) == 0:
        raise _bad("At least 1 question is required")
    if len(questions) > MAX_QUESTIONS:
        raise _bad(f"Maximum {MAX_QUESTIONS} questions per round")
    for q in questions:
        text = q.get("text")
        if not isinstance(text, str) or js_trim(text) == "":
            raise _bad(f"Question '{q.get('id')}' has empty text")
        options = q.get("options")
        if not isinstance(options, list) or not 2 <= len(options) <= 5:
            got = len(options) if isinstance(options, list) else 0
            raise _bad(f"Question '{q.get('id')}' must have 2-5 options, got {got}")
        for opt in options:
            if not isinstance(opt, dict) or not opt.get("id") or not opt.get("label"):
                raise _bad(f"Question '{q.get('id')}' has an option with missing id or label")


def format_question(q: ElaborationQuestion) -> dict[str, Any]:
    answered = q.answeredAt is not None
    return {
        "uuid": q.uuid,
        "questionId": q.questionId,
        "text": q.text_,
        "category": q.category,
        "options": q.options,
        "required": q.required,
        "answer": {
            "selectedOptionId": q.selectedOptionId,
            "customText": q.customText,
            "answeredAt": to_iso(q.answeredAt),
            "answeredBy": {"type": q.answeredByType, "uuid": q.answeredByUuid},
        }
        if answered and q.answeredAt is not None
        else None,
        "issue": {"type": q.issueType, "description": q.issueDescription or ""} if q.issueType else None,
    }


def format_round(rnd: ElaborationRound, questions: Sequence[ElaborationQuestion]) -> dict[str, Any]:
    return {
        "uuid": rnd.uuid,
        "roundNumber": rnd.roundNumber,
        "status": rnd.status,
        "isAppended": rnd.isAppended,
        "createdBy": {"type": rnd.createdByType, "uuid": rnd.createdByUuid},
        "validatedAt": to_iso(rnd.validatedAt) if rnd.validatedAt else None,
        "createdAt": to_iso(rnd.createdAt),
        "questions": [format_question(q) for q in questions],
    }


async def _questions(session: AsyncSession, round_uuids: list[str]) -> dict[str, list[ElaborationQuestion]]:
    out: dict[str, list[ElaborationQuestion]] = {u: [] for u in round_uuids}
    if round_uuids:
        rows = await session.execute(
            select(ElaborationQuestion)
            .where(ElaborationQuestion.roundUuid.in_(round_uuids))
            .order_by(ElaborationQuestion.id)
        )
        for q in rows.scalars():
            out[q.roundUuid].append(q)
    return out


async def _round_response(session: AsyncSession, rnd: ElaborationRound) -> dict[str, Any]:
    await session.refresh(rnd)
    return format_round(rnd, (await _questions(session, [rnd.uuid]))[rnd.uuid])


def _changed(company_uuid: str, project_uuid: str, idea_uuid: str) -> None:
    event_bus.emit_change(
        {
            "companyUuid": company_uuid,
            "projectUuid": project_uuid,
            "entityType": "idea",
            "entityUuid": idea_uuid,
            "action": "updated",
        }
    )


async def start_elaboration(
    session: AsyncSession,
    *,
    company_uuid: str,
    idea_uuid: str,
    actor_uuid: str,
    actor_type: str,
    depth: str,
    questions: Sequence[Mapping[str, Any]],
    project_uuid: str | None = None,
) -> dict[str, Any]:
    validate_questions_format(questions)
    idea = await _idea(session, company_uuid, idea_uuid)
    if not await _is_assigned_to_actor(session, company_uuid, idea, actor_uuid):
        raise _forbidden("Only the assigned agent can start elaboration")
    if idea.status not in ("elaborating", "elaborated"):
        raise _bad(
            f"Cannot start elaboration from status '{idea.status}'. "
            "Idea must be in 'elaborating' or 'elaborated' status (claim it first)."
        )
    # An appended round is a pure supplement: it must not regress an already-resolved Idea.
    is_appended = idea.status == "elaborated"
    count = (
        await session.execute(
            select(func.count())
            .select_from(ElaborationRound)
            .where(ElaborationRound.ideaUuid == idea_uuid, ElaborationRound.companyUuid == company_uuid)
        )
    ).scalar_one()
    round_number = count + 1
    if round_number > MAX_ROUNDS:
        raise _bad(f"Maximum {MAX_ROUNDS} elaboration rounds per Idea")

    rnd = ElaborationRound(
        companyUuid=company_uuid,
        ideaUuid=idea_uuid,
        roundNumber=round_number,
        status="pending_answers",
        isAppended=is_appended,
        createdByType=actor_type,
        createdByUuid=actor_uuid,
    )
    session.add(rnd)
    await session.flush()
    for q in questions:
        required = q.get("required")
        session.add(
            ElaborationQuestion(
                roundUuid=rnd.uuid,
                questionId=q["id"],
                text_=q["text"],
                category=q["category"],
                options=q["options"],
                required=True if required is None else bool(required),
            )
        )
    idea.elaborationDepth = depth
    if not is_appended:
        idea.status = "elaborating"
        idea.elaborationStatus = "pending_answers"
    idea.updatedAt = utcnow_ms()
    resolved_project = project_uuid or idea.projectUuid
    _, publish = await create_activity_in_tx(
        session,
        ActivityParams(
            company_uuid,
            resolved_project,
            "idea",
            idea_uuid,
            actor_type,
            actor_uuid,
            "elaboration_started",
            {"depth": depth, "questionCount": len(questions), "roundNumber": round_number},
        ),
    )
    await session.commit()
    publish()
    _changed(company_uuid, resolved_project, idea_uuid)
    return await _round_response(session, rnd)


async def answer_elaboration(
    session: AsyncSession,
    *,
    company_uuid: str,
    idea_uuid: str,
    round_uuid: str | None,
    actor_uuid: str,
    actor_type: str,
    answers: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    if not round_uuid:
        active = list(
            (
                await session.execute(
                    select(ElaborationRound.uuid).where(
                        ElaborationRound.ideaUuid == idea_uuid,
                        ElaborationRound.companyUuid == company_uuid,
                        ElaborationRound.status == "pending_answers",
                    )
                )
            )
            .scalars()
            .all()
        )
        if not active:
            raise _bad("no active round to answer")
        if len(active) > 1:
            raise _bad("multiple active rounds; specify roundUuid")
        round_uuid = active[0]
    rnd = (
        await session.execute(
            select(ElaborationRound).where(
                ElaborationRound.uuid == round_uuid,
                ElaborationRound.ideaUuid == idea_uuid,
                ElaborationRound.companyUuid == company_uuid,
            )
        )
    ).scalar_one_or_none()
    if rnd is None:
        raise _not_found("Elaboration round not found")
    if rnd.status != "pending_answers":
        raise _bad(f"Round is '{rnd.status}', expected 'pending_answers'")

    by_id = {q.questionId: q for q in (await _questions(session, [rnd.uuid]))[rnd.uuid]}
    now = utcnow_ms()
    # Unlike legacy (row-by-row, so a bad later answer left the earlier ones saved) everything is validated and
    # written in one transaction: either all answers land or none do (B-32).
    for a in answers:
        qid = a.get("questionId")
        question = by_id.get(qid) if isinstance(qid, str) else None
        if question is None:
            raise _bad(f"Question '{qid}' not found in round")
        selected = a.get("selectedOptionId")
        custom = a.get("customText")
        if selected is not None:
            if not any(isinstance(o, dict) and o.get("id") == selected for o in _as_list(question.options)):
                raise _bad(f"Invalid option '{selected}' for question '{qid}'")
        elif not isinstance(custom, str) or js_trim(custom) == "":
            raise _bad(f"Question '{qid}': custom text is required when no option is selected")
        question.selectedOptionId = selected
        question.customText = custom
        question.answeredAt = now
        question.answeredByType = actor_type
        question.answeredByUuid = actor_uuid

    if all(q.answeredAt is not None for q in by_id.values() if q.required):
        rnd.status = "answered"
        rnd.updatedAt = now
    idea = await _idea(session, company_uuid, idea_uuid)
    # A resolved Idea is never flipped back to `validating` (appended rounds keep it resolved).
    if rnd.status == "answered" and idea.elaborationStatus != "resolved":
        idea.elaborationStatus = "validating"
        idea.updatedAt = now
    _, publish = await create_activity_in_tx(
        session,
        ActivityParams(
            company_uuid,
            idea.projectUuid,
            "idea",
            idea_uuid,
            actor_type,
            actor_uuid,
            "elaboration_answered",
            {"roundNumber": rnd.roundNumber, "answeredCount": len(answers)},
        ),
    )
    await session.commit()
    publish()
    _changed(company_uuid, idea.projectUuid, idea_uuid)
    return await _round_response(session, rnd)


def _as_list(value: object) -> list[Any]:
    return value if isinstance(value, list) else []


async def _resolvable_rounds(session: AsyncSession, company_uuid: str, idea_uuid: str) -> int:
    """Rounds of the Idea, once every one has left `pending_answers` (legacy `validated` counts as answered)."""
    statuses = list(
        (
            await session.execute(
                select(ElaborationRound.status).where(
                    ElaborationRound.ideaUuid == idea_uuid, ElaborationRound.companyUuid == company_uuid
                )
            )
        )
        .scalars()
        .all()
    )
    if not statuses:
        raise _bad("Cannot resolve: the Idea has no elaboration rounds")
    pending = sum(1 for s in statuses if s == "pending_answers")
    if pending:
        raise _bad(f"Cannot resolve: {pending} round(s) still have unanswered questions")
    return len(statuses)


async def resolve_elaboration(
    session: AsyncSession,
    *,
    company_uuid: str,
    idea_uuid: str,
    actor_uuid: str,
    actor_type: str,
    actor_is_idea_admin: bool = False,
) -> dict[str, Any]:
    idea = await _idea(session, company_uuid, idea_uuid)
    is_assignee = await _is_assigned_to_actor(session, company_uuid, idea, actor_uuid)
    if not is_assignee and not actor_is_idea_admin:
        raise _forbidden("Only the assigned agent or an idea:admin gateway can resolve elaboration")
    total = await _resolvable_rounds(session, company_uuid, idea_uuid)
    idea.status = "elaborated"
    idea.elaborationStatus = "resolved"
    idea.updatedAt = utcnow_ms()
    # An idea:admin gateway that is not the assignee emits `elaboration_verified`, which wakes the assignee agent.
    _, publish = await create_activity_in_tx(
        session,
        ActivityParams(
            company_uuid,
            idea.projectUuid,
            "idea",
            idea_uuid,
            actor_type,
            actor_uuid,
            "elaboration_resolved" if is_assignee else "elaboration_verified",
            {"totalRounds": total},
        ),
    )
    await session.commit()
    publish()
    _changed(company_uuid, idea.projectUuid, idea_uuid)
    return await get_elaboration(session, company_uuid, idea_uuid)


async def skip_elaboration(
    session: AsyncSession,
    *,
    company_uuid: str,
    idea_uuid: str,
    actor_uuid: str,
    actor_type: str,
    reason: str,
    actor_is_idea_admin: bool = False,
) -> None:
    idea = await _idea(session, company_uuid, idea_uuid)
    is_assignee = await _is_assigned_to_actor(session, company_uuid, idea, actor_uuid)
    if not is_assignee and not actor_is_idea_admin:
        raise _forbidden("Only the assigned agent or an idea:admin gateway can skip elaboration")
    if idea.status != "elaborating":
        raise _bad(f"Cannot skip elaboration from status '{idea.status}'")
    idea.status = "elaborated"
    idea.elaborationDepth = "minimal"
    idea.elaborationStatus = "resolved"
    idea.updatedAt = utcnow_ms()
    _, publish = await create_activity_in_tx(
        session,
        ActivityParams(
            company_uuid,
            idea.projectUuid,
            "idea",
            idea_uuid,
            actor_type,
            actor_uuid,
            "elaboration_skipped" if is_assignee else "elaboration_verified",
            {"reason": reason} if is_assignee else {"reason": reason, "viaSkip": True},
        ),
    )
    await session.commit()
    publish()
    _changed(company_uuid, idea.projectUuid, idea_uuid)


async def get_elaboration(session: AsyncSession, company_uuid: str, idea_uuid: str) -> dict[str, Any]:
    idea = await _idea(session, company_uuid, idea_uuid)
    await session.refresh(idea)
    rounds = list(
        (
            await session.execute(
                select(ElaborationRound)
                .where(ElaborationRound.ideaUuid == idea_uuid, ElaborationRound.companyUuid == company_uuid)
                .order_by(ElaborationRound.roundNumber)
            )
        )
        .scalars()
        .all()
    )
    for r in rounds:
        await session.refresh(r)
    qs = await _questions(session, [r.uuid for r in rounds])
    all_q = [q for r in rounds for q in qs[r.uuid]]
    pending = next((r for r in rounds if r.status == "pending_answers"), None)
    return {
        "ideaUuid": idea_uuid,
        "depth": idea.elaborationDepth,
        "status": idea.elaborationStatus,
        "rounds": [format_round(r, qs[r.uuid]) for r in rounds],
        "summary": {
            "totalQuestions": len(all_q),
            "answeredQuestions": sum(1 for q in all_q if q.answeredAt is not None),
            "validatedRounds": sum(1 for r in rounds if r.status != "pending_answers"),
            "pendingRound": (pending.roundNumber or None) if pending else None,
        },
    }
