"""Human one-click stage-advance (verify elaboration, start development, yolo). Port of
src/services/stage-advance.service.ts, start-development.service.ts, yolo-request.service.ts and the
`elaboration_verified` definition in elaboration.service.ts.

Ordered pipeline; a failure at any step emits nothing: actor gate (humans only) -> company-scoped idea lookup ->
per-stage precondition -> resolve where the assignee agent would run -> offline policy -> optional transition ->
activity emit (this IS the wake signal; notification fan-out is the existing listener) + change event.
Callers: app/api/ideas.py (replaces the Next.js server actions). Failures raise `StageAdvanceError`, whose
`code`/`reason` map to the machine-readable `errorCode` the UI localises.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.event_bus import event_bus
from app.models.schema import ElaborationRound, Idea, Proposal, Task
from app.services.activity import ActivityParams, create_activity
from app.services.actor_identity import resolve_assignee_agent_uuid
from app.services.project_agent_cwd import resolve_project_agent_cwd_target

FINISHED_TASK_STATUSES = ("done", "closed")


class StageAdvanceError(Exception):
    def __init__(self, code: str, message: str, reason: str | None = None) -> None:
        super().__init__(message)
        self.code, self.message, self.reason = code, message, reason

    @property
    def error_code(self) -> str:
        """The lowercase machine code the UI maps to a message (legacy `toErrorCode`)."""
        if self.code == "PRECONDITION_FAILED":
            return self.reason or "unknown"
        return self.code.lower()


@dataclass
class StageContext:
    company: str
    idea_uuid: str
    actor_uuid: str
    actor_type: str
    idea: Idea


@dataclass
class StageDefinition:
    action: str
    precondition: Callable[[AsyncSession, StageContext], Awaitable[dict[str, Any]]]
    offline_policy: str  # "queue" (wake recovered by reconnect backfill) | "require_online"
    transition: Callable[[AsyncSession, StageContext], Awaitable[None]] | None = None


async def execute_stage_advance(
    session: AsyncSession,
    definition: StageDefinition,
    *,
    company: str,
    idea_uuid: str,
    actor_uuid: str,
    actor_type: str,
    temporary_cwd: dict[str, str] | None = None,
) -> None:
    if actor_type not in ("user", "super_admin"):
        raise StageAdvanceError("NOT_HUMAN", "Only users can perform a stage-advance action")
    idea = (
        await session.execute(select(Idea).where(Idea.uuid == idea_uuid, Idea.companyUuid == company))
    ).scalar_one_or_none()
    if idea is None:
        raise StageAdvanceError("IDEA_NOT_FOUND", "Idea not found")
    ctx = StageContext(company, idea_uuid, actor_uuid, actor_type, idea)
    value = await definition.precondition(session, ctx)

    assignee_type, assignee_uuid, project = idea.assigneeType, idea.assigneeUuid, idea.projectUuid
    agent = await resolve_assignee_agent_uuid(session, company, assignee_type, assignee_uuid)
    target: dict[str, Any] | None = None
    if agent:
        target = await resolve_project_agent_cwd_target(
            session, company, actor_uuid, project, agent,
            temporary_target=temporary_cwd,
            registered_instance_uuid=assignee_uuid if assignee_type == "agent_instance" else None,
            registered_source="project_fixed" if idea.cwdSource == "project_fixed" else None,
            registered_host=idea.cwdHost,
            registered_runtime_cwd=idea.runtimeCwd,
        )  # fmt: skip
    activity_value = dict(value)
    if target:
        activity_value |= {
            "resolvedCwdActorUserUuid": target["actorUserUuid"],
            "resolvedCwdSource": target["source"],
            "resolvedCwdHost": target["host"],
            "resolvedRuntimeCwd": target["cwd"],
            "resolvedCwdAvailability": target["availability"],
            "resolvedCwdPromptPolicy": target["promptPolicy"],
            "resolvedCwdAgentInstanceUuid": target["agentInstanceUuid"],
        }

    if definition.offline_policy == "require_online":
        if not agent:
            if assignee_type == "agent_instance":
                raise StageAdvanceError(
                    "INSTANCE_OFFLINE", "The Idea is pinned to a daemon instance that no longer exists"
                )
            raise StageAdvanceError(
                "ASSIGNEE_NOT_AGENT", "The Idea's assignee is not an agent — there is no daemon to wake"
            )
        source = target["source"] if target else None
        if source == "project_fixed" and target and target["availability"] != "ready":
            raise StageAdvanceError("FIXED_CWD_HOST_OFFLINE", "The project's fixed cwd target is unavailable")
        if source == "registered_instance" and target and target["availability"] != "ready":
            raise StageAdvanceError(
                "INSTANCE_OFFLINE", "The Idea is pinned to a daemon instance that has no online connection"
            )
        if source == "unconfigured" and target and not target["connectionUuid"]:
            raise StageAdvanceError("AGENT_OFFLINE", "The assigned agent has no online daemon connection")

    if definition.transition is not None:
        await definition.transition(session, ctx)
    await create_activity(
        session,
        ActivityParams(company, project, "idea", idea_uuid, actor_type, actor_uuid, definition.action, activity_value),
    )
    event_bus.emit_change(
        {"companyUuid": company, "projectUuid": project, "entityType": "idea", "entityUuid": idea_uuid}
        | {"action": "updated"}
    )


# ----- stage definitions -----
async def _verify_precondition(session: AsyncSession, ctx: StageContext) -> dict[str, Any]:
    r = ElaborationRound
    statuses = list(
        (await session.execute(select(r.status).where(r.ideaUuid == ctx.idea_uuid, r.companyUuid == ctx.company)))
        .scalars()
        .all()
    )
    if not statuses:
        raise StageAdvanceError(
            "PRECONDITION_FAILED", "Cannot resolve: the Idea has no elaboration rounds", "no_rounds"
        )
    unanswered = sum(1 for s in statuses if s == "pending_answers")
    if unanswered:
        raise StageAdvanceError(
            "PRECONDITION_FAILED",
            f"Cannot resolve: {unanswered} round(s) still have unanswered questions",
            "pending_answers",
        )
    return {"totalRounds": len(statuses)}


async def _verify_transition(session: AsyncSession, ctx: StageContext) -> None:
    await session.execute(
        update(Idea).where(Idea.uuid == ctx.idea_uuid).values(status="elaborated", elaborationStatus="resolved")
    )
    await session.commit()


async def _require_agent_assignee(ctx: StageContext) -> None:
    if ctx.idea.assigneeType not in ("agent", "agent_instance"):
        raise StageAdvanceError(
            "ASSIGNEE_NOT_AGENT", "The Idea's assignee is not an agent — there is no daemon to wake"
        )


async def _start_development_precondition(session: AsyncSession, ctx: StageContext) -> dict[str, Any]:
    await _require_agent_assignee(ctx)
    idea = ctx.idea
    proposal = (
        await session.execute(
            select(Proposal.uuid)
            .where(
                Proposal.companyUuid == ctx.company,
                Proposal.projectUuid == idea.projectUuid,
                Proposal.status == "approved",
                Proposal.inputUuids.contains([ctx.idea_uuid]),
            )
            .order_by(Proposal.createdAt.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if proposal is None:
        raise StageAdvanceError("PRECONDITION_FAILED", "The Idea has no approved proposal", "no_approved_proposal")
    remaining = (
        await session.execute(
            select(func.count())
            .select_from(Task)
            .where(
                Task.companyUuid == ctx.company,
                Task.proposalUuid == proposal,
                Task.status.not_in(FINISHED_TASK_STATUSES),
            )
        )
    ).scalar_one()
    if remaining == 0:
        raise StageAdvanceError(
            "PRECONDITION_FAILED", "All tasks of the approved proposal are finished", "no_unfinished_tasks"
        )
    return {"proposalUuid": proposal, "remainingTasks": remaining}


async def _yolo_precondition(session: AsyncSession, ctx: StageContext) -> dict[str, Any]:
    await _require_agent_assignee(ctx)
    return {}


VERIFY_ELABORATION = StageDefinition("elaboration_verified", _verify_precondition, "queue", _verify_transition)
START_DEVELOPMENT = StageDefinition("start_development", _start_development_precondition, "require_online")
YOLO_REQUESTED = StageDefinition("yolo_requested", _yolo_precondition, "require_online")
