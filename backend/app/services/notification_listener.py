"""Activity -> notification fan-out. Port of src/services/notification-listener.ts (handleActivity).

Callers: `install(db.sessions)` from the app lifespan (app/main.py) subscribes to the in-process "activity" event; tests
call `handle_activity` directly. No existing Python equivalent. Reads Task / Idea / Proposal / Document / Agent / User /
Project and notification preferences; writes notifications via notification_create.create_batch.

The Idea Team handoff (`notify_idea_team_handoff`) wakes the orchestrator of Team-managed Ideas as a `mentioned`
notification.
Events relayed from other instances (`_remote`) are skipped: the originating instance already notified. Runs
fire-and-forget like legacy.
"""

import asyncio
import logging
from collections.abc import Callable
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.event_bus import event_bus
from app.models.schema import Agent, Document, Idea, Project, Proposal, Task, User
from app.services import notifications as notification_inbox
from app.services.actor_identity import resolve_assignee_agent_uuid
from app.services.idea_team import get_idea_team_orchestrators
from app.services.notification_create import NotificationParams, create_batch, recipient_auth
from app.services.project_access import filter_recipients_by_project_access

log = logging.getLogger(__name__)
Recipient = tuple[str, str]
_background: set[asyncio.Task[None]] = set()

TYPE_BY_ACTION = {
    "task:assigned": "task_assigned",
    "task:status_changed": "task_status_changed",
    "task:submitted": "task_submitted_for_verify",
    "task:verified": "task_verified",
    "task:reopened": "task_reopened",
    "idea:assigned": "idea_claimed",
    "proposal:approved": "proposal_approved",
    "proposal:rejected_to_draft": "proposal_rejected",
    "task:comment_added": "comment_added",
    "idea:comment_added": "comment_added",
    "proposal:comment_added": "comment_added",
    "document:comment_added": "comment_added",
    "idea:elaboration_started": "elaboration_requested",
    "idea:elaboration_answered": "elaboration_answered",
    "idea:elaboration_verified": "elaboration_verified",
    "idea:start_development": "start_development",
    "idea:yolo_requested": "yolo_requested",
    "idea:elaboration_followup": "elaboration_requested",
    "idea:elaboration_resolved": "elaboration_answered",
    "idea:elaboration_skipped": "elaboration_answered",
    "idea:report_created": "report_created",
}
PREF_FIELD = {
    "task_assigned": "taskAssigned",
    "task_status_changed": "taskStatusChanged",
    "task_submitted_for_verify": "taskVerified",
    "task_verified": "taskVerified",
    "task_reopened": "taskReopened",
    "proposal_submitted": "proposalSubmitted",
    "proposal_approved": "proposalApproved",
    "proposal_rejected": "proposalRejected",
    "idea_claimed": "ideaClaimed",
    "comment_added": "commentAdded",
    "elaboration_requested": "elaborationRequested",
    "elaboration_answered": "elaborationAnswered",
    "mentioned": "mentioned",
}
_MODELS: dict[str, Any] = {"task": Task, "idea": Idea, "proposal": Proposal, "document": Document}
_PASS_THROUGH = ("temporaryHost", "temporaryRuntimeCwd", "resolvedCwdSource", "resolvedCwdHost", "resolvedRuntimeCwd")


def resolve_notification_type(action: str, target_type: str) -> str | None:
    return TYPE_BY_ACTION.get(f"{target_type}:{action}")


async def _title(session: AsyncSession, target_type: str, target_uuid: str) -> str:
    model = _MODELS.get(target_type)
    if model is None:
        return "Unknown"
    found = (await session.execute(select(model.title).where(model.uuid == target_uuid))).scalar_one_or_none()
    return found or f"Unknown {target_type.capitalize()}"


async def _actor_name(session: AsyncSession, actor_type: str, actor_uuid: str) -> str:
    if actor_type == "user":
        row = (await session.execute(select(User.name, User.email).where(User.uuid == actor_uuid))).first()
        return (row.name or row.email or "Unknown User") if row else "Unknown User"
    if actor_type == "agent":
        name = (await session.execute(select(Agent.name).where(Agent.uuid == actor_uuid))).scalar_one_or_none()
        return name if name is not None else "Unknown Agent"
    return "Unknown"


async def _creator(session: AsyncSession, uuid: str | None) -> Recipient | None:
    if not uuid:
        return None
    if (await session.execute(select(User.uuid).where(User.uuid == uuid))).first():
        return ("user", uuid)
    if (await session.execute(select(Agent.uuid).where(Agent.uuid == uuid))).first():
        return ("agent", uuid)
    return None


async def _agent_owner(session: AsyncSession, actor_type: str, actor_uuid: str) -> Recipient | None:
    if actor_type == "user":
        return ("user", actor_uuid)
    if actor_type == "agent":
        owner = (await session.execute(select(Agent.ownerUuid).where(Agent.uuid == actor_uuid))).scalar_one_or_none()
        return ("user", owner) if owner else None
    return None


async def _assignee(session: AsyncSession, company: str, kind: str | None, uuid: str | None) -> Recipient | None:
    if not kind or not uuid:
        return None
    if kind == "agent_instance":
        agent = await resolve_assignee_agent_uuid(session, company, kind, uuid)
        return ("agent", agent) if agent else None
    return (kind, uuid)


async def _row(session: AsyncSession, model: Any, uuid: str, *columns: Any) -> Any:
    return (await session.execute(select(*columns).where(model.uuid == uuid))).first()


async def _comment_recipients(
    session: AsyncSession, company: str, target_type: str, target_uuid: str
) -> list[Recipient | None]:
    if target_type == "task":
        t = await _row(session, Task, target_uuid, Task.assigneeType, Task.assigneeUuid, Task.createdByUuid)
        if t:
            assignee = await _assignee(session, company, t.assigneeType, t.assigneeUuid)
            return [assignee, await _creator(session, t.createdByUuid)]
    elif target_type == "idea":
        i = await _row(session, Idea, target_uuid, Idea.assigneeType, Idea.assigneeUuid, Idea.createdByUuid)
        if i:
            return [await _assignee(session, company, i.assigneeType, i.assigneeUuid), ("user", i.createdByUuid)]
    elif target_type == "proposal":
        p = await _row(session, Proposal, target_uuid, Proposal.createdByType, Proposal.createdByUuid)
        if p:
            return [(p.createdByType, p.createdByUuid)]
    elif target_type == "document":
        d = await _row(session, Document, target_uuid, Document.createdByUuid)
        if d:
            return [await _creator(session, d.createdByUuid)]
    return []


async def resolve_recipients(
    session: AsyncSession,
    ntype: str,
    target_type: str,
    target_uuid: str,
    company: str,
    actor_type: str,
    actor_uuid: str,
) -> list[Recipient]:
    out: list[Recipient | None] = []
    if ntype in ("task_assigned", "task_verified", "task_reopened"):
        t = await _row(session, Task, target_uuid, Task.assigneeType, Task.assigneeUuid)
        out.append(await _assignee(session, company, t.assigneeType, t.assigneeUuid) if t else None)
    elif ntype == "task_status_changed":
        t = await _row(session, Task, target_uuid, Task.assigneeType, Task.assigneeUuid, Task.createdByUuid)
        if t:
            out.append(await _assignee(session, company, t.assigneeType, t.assigneeUuid))
            out.append(await _creator(session, t.createdByUuid))
    elif ntype == "task_submitted_for_verify":
        out.append(await _agent_owner(session, actor_type, actor_uuid))
        t = await _row(session, Task, target_uuid, Task.createdByUuid)
        if t:
            out.append(await _creator(session, t.createdByUuid))
    elif ntype in ("proposal_approved", "proposal_rejected"):
        p = await _row(session, Proposal, target_uuid, Proposal.createdByType, Proposal.createdByUuid)
        if p:
            out.append((p.createdByType, p.createdByUuid))
    elif ntype == "idea_claimed":
        i = await _row(session, Idea, target_uuid, Idea.createdByUuid, Idea.assigneeType, Idea.assigneeUuid)
        if i:
            out.append(("user", i.createdByUuid))
            out.append(await _assignee(session, company, i.assigneeType, i.assigneeUuid))
    elif ntype == "elaboration_requested":
        i = await _row(session, Idea, target_uuid, Idea.createdByUuid)
        if i:
            out.append(("user", i.createdByUuid))
            out.append(await _agent_owner(session, actor_type, actor_uuid))
    elif ntype == "report_created":
        i = await _row(session, Idea, target_uuid, Idea.createdByUuid, Idea.assigneeType, Idea.assigneeUuid)
        if i:
            creator = await _creator(session, i.createdByUuid)
            out.append(creator)
            if creator and creator[0] == "agent":
                out.append(await _agent_owner(session, "agent", creator[1]))
            assignee = await _assignee(session, company, i.assigneeType, i.assigneeUuid)
            out.append(assignee)
            if assignee and assignee[0] == "agent":
                out.append(await _agent_owner(session, "agent", assignee[1]))
    elif ntype == "elaboration_answered":
        i = await _row(session, Idea, target_uuid, Idea.assigneeType, Idea.assigneeUuid, Idea.createdByUuid)
        if i:
            out.append(await _assignee(session, company, i.assigneeType, i.assigneeUuid))
            out.append(("user", i.createdByUuid))
    elif ntype in ("elaboration_verified", "start_development", "yolo_requested"):
        i = await _row(session, Idea, target_uuid, Idea.assigneeType, Idea.assigneeUuid)
        agent = await _assignee(session, company, i.assigneeType, i.assigneeUuid) if i else None
        out.append(agent if agent and agent[0] == "agent" else None)
    elif ntype == "comment_added":
        out += await _comment_recipients(session, company, target_type, target_uuid)
        return [r for r in out if r and r[1] != actor_uuid]
    return [r for r in out if r]


_MESSAGES: dict[str, str] = {
    "task_assigned": '{a} assigned you to task "{t}"',
    "task_status_changed": '{a} changed the status of task "{t}"',
    "task_submitted_for_verify": '{a} submitted task "{t}" for verification',
    "task_verified": 'Task "{t}" has been verified',
    "task_reopened": 'Task "{t}" has been reopened',
    "proposal_submitted": '{a} submitted proposal "{t}" for review',
    "idea_claimed": '{a} claimed idea "{t}"',
    "comment_added": '{a} commented on "{t}"',
    "elaboration_requested": '{a} requested elaboration on idea "{t}"',
    "elaboration_answered": '{a} answered elaboration questions for idea "{t}"',
    "elaboration_verified": '{a} verified elaboration for idea "{t}" — write the proposal',
    "start_development": '{a} started development for idea "{t}" — claim and execute the remaining tasks',
    "yolo_requested": '{a} requested a Yolo run for idea "{t}" — drive it to done via the yolo skill',
    "report_created": '{a} generated a new report on idea "{t}"',
}


def build_message(ntype: str, actor: str, title: str, value: Any = None) -> str:
    note = value.get("reviewNote") if isinstance(value, dict) else None
    note = note.strip() if isinstance(note, str) else ""
    if ntype == "proposal_approved":
        return f'Proposal "{title}" has been approved' + (f". Note: {note}" if note else "")
    if ntype == "proposal_rejected":
        return f'Proposal "{title}" has been rejected' + (f". Reason: {note}" if note else "")
    return _MESSAGES.get(ntype, '{a} performed an action on "{t}"').format(a=actor, t=title)


TEAM_HANDOFF_LABELS = {
    "proposal:submitted": "a proposal was submitted for review",
    "proposal:approved": "a proposal was approved; assign development",
    "task:submitted": "a task was submitted for verification",
    "last_task_submitted": (
        "also start the whole-Idea code review via foundry_recommend_team_agent({ideaUuid, role:'review'}) "
        "without a taskUuid or proposalUuid target"
    ),
}


async def _idea_source_proposal_uuids(session: AsyncSession, company: str, idea_uuid: str) -> list[str]:
    """Proposals whose inputs lead back to the idea, following document inputs (incl. review fix proposals)."""
    found = set(
        (
            await session.execute(
                select(Proposal.uuid).where(
                    Proposal.companyUuid == company,
                    Proposal.inputType == "idea",
                    Proposal.inputUuids.contains([idea_uuid]),
                )
            )
        ).scalars()
    )
    pending = list(found)
    while pending:
        docs = list(
            (
                await session.execute(
                    select(Document.uuid).where(Document.companyUuid == company, Document.proposalUuid.in_(pending))
                )
            ).scalars()
        )
        if not docs:
            break
        rows = (
            await session.execute(
                select(Proposal.uuid).where(
                    Proposal.companyUuid == company,
                    Proposal.inputType == "document",
                    or_(*(Proposal.inputUuids.contains([d]) for d in docs)),
                )
            )
        ).scalars()
        pending = [u for u in rows if u not in found]
        found.update(pending)
    return list(found)


async def notify_idea_team_handoff(session: AsyncSession, event: dict[str, Any]) -> None:
    target_type, action = event["targetType"], event["action"]
    key = f"{target_type}:{action}"
    raw = event.get("value")
    value: dict[str, Any] = raw if isinstance(raw, dict) else {}
    label = TEAM_HANDOFF_LABELS.get(key)
    if label is None and key == "task:status_changed" and "to_verify" in (value.get("status"), value.get("to")):
        label = TEAM_HANDOFF_LABELS["task:submitted"]
    if label is None:
        return
    company, project = event["companyUuid"], event["projectUuid"]
    actor_type, actor_uuid, target = event["actorType"], event["actorUuid"], event["targetUuid"]
    try:
        orchestrators = [
            o
            for o in await get_idea_team_orchestrators(session, company, target_type, target)
            if not (actor_type == "agent" and o["agentUuid"] == actor_uuid)
        ]
        agent_uuids = list(dict.fromkeys(o["agentUuid"] for o in orchestrators))
        if not agent_uuids:
            return
        title = await _title(session, target_type, target)
        actor_name = await _actor_name(session, actor_type, actor_uuid)
        project_name = (
            await session.execute(select(Project.name).where(Project.uuid == project, Project.companyUuid == company))
        ).scalar_one_or_none() or "Unknown Project"
        recipients = await filter_recipients_by_project_access(
            session, company, project, [("agent", u) for u in agent_uuids], lambda r: r
        )
        if not recipients:
            return
        guidance = ""
        if key == "proposal:submitted":
            guidance = (
                f" Route the proposal review via foundry_recommend_team_agent({{ideaUuid, role:'review', "
                f"proposalUuid:'{target}'}}). A human approves; only under human-requested YOLO for this Idea may "
                "you approve after a current-round PASS or PASS WITH NOTES VERDICT."
            )
        elif target_type == "task":
            guidance = (
                f" Route the task review via foundry_recommend_team_agent({{ideaUuid, role:'review', "
                f"taskUuid:'{target}'}}); verify only after a current-round PASS or PASS WITH NOTES VERDICT."
            )
        last_task_ideas: list[str] = []
        if target_type == "task":
            for o in orchestrators:
                proposals = await _idea_source_proposal_uuids(session, company, o["ideaUuid"])
                remaining = await session.scalar(
                    select(func.count())
                    .select_from(Task)
                    .where(
                        Task.companyUuid == company,
                        Task.uuid != target,
                        Task.status.not_in(["to_verify", "done", "closed"]),
                        or_(Task.proposalUuid.in_(proposals), Task.ideaUuid == o["ideaUuid"]),
                    )
                )
                if remaining == 0:
                    last_task_ideas.append(o["ideaUuid"])
        batch = []
        for kind, uuid in recipients:
            ideas = [o["ideaUuid"] for o in orchestrators if o["agentUuid"] == uuid]
            last = [i for i in last_task_ideas if i in ideas]
            message = (
                f"Idea Team handoff — {label} by {actor_name}. You are the assignee of Team-managed Idea(s) "
                f"{', '.join(ideas)}: call foundry_get_idea_team_context and route the next step to the Team "
                "(product delegation, or development via foundry_recommend_team_agent + task assignment). Approval "
                "follows the normal workflow (a human, unless a human requested YOLO)."
                + guidance
                + (
                    f" For Idea(s) {', '.join(last)}, {TEAM_HANDOFF_LABELS['last_task_submitted']}; run it in "
                    "parallel with task reviews. Its PASS gates the completion report and PR, not individual task "
                    "verification."
                    if last
                    else ""
                )
            )
            batch.append(
                NotificationParams(
                    companyUuid=company,
                    projectUuid=project,
                    recipientType=kind,
                    recipientUuid=uuid,
                    entityType=target_type,
                    entityUuid=target,
                    entityTitle=title,
                    projectName=project_name,
                    action="mentioned",
                    message=message,
                    actorType=actor_type,
                    actorUuid=actor_uuid,
                    actorName=actor_name,
                    extra={"sessionAnchorHint": "idea"},
                )
            )
        await create_batch(session, batch)
    except Exception:
        log.exception("Failed to process Idea Team handoff")
        await session.rollback()


async def handle_activity(session: AsyncSession, event: dict[str, Any]) -> None:
    await notify_idea_team_handoff(session, event)
    ntype = resolve_notification_type(event["action"], event["targetType"])
    if ntype is None:
        return
    company, project = event["companyUuid"], event["projectUuid"]
    actor_type, actor_uuid = event["actorType"], event["actorUuid"]
    try:
        title = await _title(session, event["targetType"], event["targetUuid"])
        actor_name = await _actor_name(session, actor_type, actor_uuid)
        project_name = (
            await session.execute(select(Project.name).where(Project.uuid == project, Project.companyUuid == company))
        ).scalar_one_or_none() or "Unknown Project"
        resolved = await resolve_recipients(
            session, ntype, event["targetType"], event["targetUuid"], company, actor_type, actor_uuid
        )
        allowed = await filter_recipients_by_project_access(session, company, project, resolved, lambda r: r)
        unique = [r for r in dict.fromkeys(allowed) if r != (actor_type, actor_uuid)]
        pref_field = PREF_FIELD.get(ntype)
        eligible: list[Recipient] = []
        for kind, uuid in unique:
            if pref_field:
                auth = await recipient_auth(session, company, kind, uuid)
                if not (await notification_inbox.get_preferences(session, auth))[pref_field]:
                    continue
            eligible.append((kind, uuid))
        if not eligible:
            return
        raw = event.get("value")
        value: dict[str, Any] = raw if isinstance(raw, dict) else {}
        extra = {k: value[k] for k in _PASS_THROUGH if isinstance(value.get(k), str)}
        message = build_message(ntype, actor_name, title, raw)
        await create_batch(
            session,
            [
                NotificationParams(
                    companyUuid=company,
                    projectUuid=project,
                    recipientType=kind,
                    recipientUuid=uuid,
                    entityType=event["targetType"],
                    entityUuid=event["targetUuid"],
                    entityTitle=title,
                    projectName=project_name,
                    action=ntype,
                    message=message,
                    actorType=actor_type,
                    actorUuid=actor_uuid,
                    actorName=actor_name,
                    extra=extra,
                )
                for kind, uuid in eligible
            ],
        )
    except Exception:
        log.exception("Failed to process activity")
        await session.rollback()


def install(sessions: async_sessionmaker[AsyncSession]) -> Callable[[], None]:
    """Subscribe to "activity" events; returns the unsubscribe function."""

    async def run(event: dict[str, Any]) -> None:
        async with sessions() as session:
            await handle_activity(session, event)

    def listener(event: dict[str, Any]) -> None:
        if event.get("_remote"):
            return
        task = asyncio.get_running_loop().create_task(run(event))
        _background.add(task)
        task.add_done_callback(_background.discard)

    return event_bus.on("activity", listener)
