"""Task actions that existed only as Next.js server actions (tasks/[taskUuid]/actions.ts, criteria-actions.ts,
tasks/actions.ts): status change, verify, kanban move / force-move, acceptance-criteria marks, idea picker options.

Phase 7b. Same gates as the actions: editor access to the task, then actor type. Status / verify / move / criteria
marks / reset are human-only (agents move tasks through PATCH /tasks/{uuid} or MCP, which also enforce assignee
ownership); criteria self-check also accepts an agent with `task:write`. Unlike PATCH /tasks/{uuid} these do not
validate the transition table (the board lets a human drag anywhere), but a status must still be a known one.
"""

import json
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select

from app.auth.context import AgentAuthContext, AuthContext, UserAuthContext
from app.auth.dependencies import SessionDep, check_agent_permission, require_auth
from app.core.request import parse_json_body
from app.core.response import errors, success
from app.models.schema import Task
from app.services import ideas, tasks
from app.services.activity import ActivityParams, create_activity
from app.services.project_access import AccessScope, require_entity_access, require_project_access
from app.services.project_group_mutation import group_auth

router = APIRouter()
AuthDep = Annotated[AuthContext, Depends(require_auth)]

COLUMN_TO_STATUS = {"todo": "open", "in_progress": "in_progress", "to_verify": "to_verify", "done": "done"}
IDEA_OPTIONS_LIMIT = 200


async def _object(request: Request) -> dict[str, Any] | JSONResponse:
    raw = await parse_json_body(request)
    if not isinstance(raw, dict):
        return errors.validation_error({"body": "Body must be an object"})
    return raw


async def _editable_task(
    uuid: str, session: SessionDep, auth: AuthContext, *, human_only: bool
) -> tuple[UserAuthContext | AgentAuthContext, Task] | JSONResponse:
    if human_only and not isinstance(auth, UserAuthContext):
        return errors.forbidden("Only users can perform this action")
    check_agent_permission(auth, "task:write")
    if not isinstance(auth, UserAuthContext | AgentAuthContext):
        return errors.forbidden("Authenticated company actor is required")
    await require_entity_access(AccessScope(session, group_auth(auth.company_uuid, auth)), "task", uuid, "editor")
    task = await tasks.get_task_row(session, auth.company_uuid, uuid)
    return (auth, task) if task else errors.not_found("Task")


def _status_error(status: object) -> JSONResponse | None:
    if not isinstance(status, str) or status not in tasks.TASK_STATUS_TRANSITIONS:
        return errors.validation_error({"status": f"Status must be one of: {', '.join(tasks.TASK_STATUS_TRANSITIONS)}"})
    return None


@router.post("/tasks/{uuid}/status")
async def change_status(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    found = await _editable_task(uuid, session, auth, human_only=True)
    if isinstance(found, JSONResponse):
        return found
    actor, task = found
    body = await _object(request)
    if isinstance(body, JSONResponse):
        return body
    if (bad := _status_error(body.get("status"))) is not None:
        return bad
    status, project_uuid = str(body["status"]), task.projectUuid
    updated = await tasks.update_task(session, task, {"status": status}, (actor.type, actor.actor_uuid))
    await create_activity(
        session,
        ActivityParams(
            company_uuid=actor.company_uuid,
            project_uuid=project_uuid,
            target_type="task",
            target_uuid=uuid,
            actor_type=actor.type,
            actor_uuid=actor.actor_uuid,
            action="status_changed",
            value={"status": status},
        ),
    )
    return success(updated)


@router.post("/tasks/{uuid}/verify")
async def verify_task(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    found = await _editable_task(uuid, session, auth, human_only=True)
    if isinstance(found, JSONResponse):
        return found
    actor, task = found
    if task.status != "to_verify":
        return errors.bad_request("Task is not in to_verify status")
    gate = await tasks.check_acceptance_criteria_gate(session, task.uuid)
    if not gate["allowed"]:
        return errors.bad_request(gate.get("reason") or "Not all required acceptance criteria are passed")
    return success(await tasks.update_task(session, task, {"status": "done"}, (actor.type, actor.actor_uuid)))


@router.post("/tasks/{uuid}/move")
async def move_to_column(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    found = await _editable_task(uuid, session, auth, human_only=True)
    if isinstance(found, JSONResponse):
        return found
    actor, task = found
    body = await _object(request)
    if isinstance(body, JSONResponse):
        return body
    column = body.get("columnId")
    new_status = COLUMN_TO_STATUS.get(column) if isinstance(column, str) else None
    if new_status is None:
        return errors.bad_request("Invalid column")
    if new_status == "in_progress":
        resolution = await tasks.check_dependencies_resolved(session, task.uuid)
        if not resolution["resolved"]:
            return JSONResponse(
                {
                    "success": False,
                    "error": "Dependencies not resolved",
                    "blocked": True,
                    "blockers": resolution["blockers"],
                },
                status_code=409,
            )
    if new_status == "done":
        if task.status == "to_verify":
            gate = await tasks.check_acceptance_criteria_gate(session, task.uuid)
            if not gate["allowed"]:
                reason = gate.get("reason") or "Not all required acceptance criteria are passed"
                return errors.bad_request(
                    reason, {"gateBlocked": True, "unresolvedCriteria": gate.get("unresolvedCriteria", [])}
                )
        else:
            new_status = "to_verify"  # "done" is only reachable through verification
    return success(await tasks.update_task(session, task, {"status": new_status}, (actor.type, actor.actor_uuid)))


@router.post("/tasks/{uuid}/force-move")
async def force_move(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    found = await _editable_task(uuid, session, auth, human_only=True)
    if isinstance(found, JSONResponse):
        return found
    actor, task = found
    body = await _object(request)
    if isinstance(body, JSONResponse):
        return body
    if (bad := _status_error(body.get("status"))) is not None:
        return bad
    status, previous, project_uuid = str(body["status"]), task.status, task.projectUuid
    updated = await tasks.update_task(session, task, {"status": status}, (actor.type, actor.actor_uuid))
    await create_activity(
        session,
        ActivityParams(
            company_uuid=actor.company_uuid,
            project_uuid=project_uuid,
            target_type="task",
            target_uuid=uuid,
            actor_type=actor.type,
            actor_uuid=actor.actor_uuid,
            action="force_status_change",
            value=json.dumps({"from": previous, "to": status}, separators=(",", ":")),
        ),
    )
    return success(updated)


def _criteria_items(body: dict[str, Any], status_key: str, evidence_key: str) -> list[dict[str, Any]] | JSONResponse:
    items = body.get("criteria")
    if not isinstance(items, list) or not items:
        return errors.validation_error({"criteria": "criteria must be a non-empty array"})
    out: list[dict[str, Any]] = []
    for item in items:
        if (
            not isinstance(item, dict)
            or not isinstance(item.get("uuid"), str)
            or item.get(status_key) not in ("passed", "failed")
            or (item.get(evidence_key) is not None and not isinstance(item.get(evidence_key), str))
        ):
            return errors.validation_error(
                {"criteria": f"Each item needs uuid, {status_key} (passed|failed) and optional {evidence_key}"}
            )
        out.append({"uuid": item["uuid"], status_key: item[status_key], evidence_key: item.get(evidence_key)})
    return out


@router.get("/tasks/{uuid}/acceptance-criteria")
async def criteria_status(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    check_agent_permission(auth, "task:read")
    if not isinstance(auth, UserAuthContext | AgentAuthContext):
        return errors.forbidden("Authenticated company actor is required")
    await require_entity_access(AccessScope(session, group_auth(auth.company_uuid, auth)), "task", uuid, "viewer")
    return success(await tasks.get_acceptance_status(session, auth.company_uuid, uuid))


@router.post("/tasks/{uuid}/acceptance-criteria/mark")
async def mark_criteria(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    found = await _editable_task(uuid, session, auth, human_only=True)
    if isinstance(found, JSONResponse):
        return found
    actor, _ = found
    body = await _object(request)
    if isinstance(body, JSONResponse):
        return body
    items = _criteria_items(body, "status", "evidence")
    if isinstance(items, JSONResponse):
        return items
    return success(
        await tasks.mark_acceptance_criteria(session, actor.company_uuid, uuid, items, (actor.type, actor.actor_uuid))
    )


@router.post("/tasks/{uuid}/acceptance-criteria/self-check")
async def self_check_criteria(uuid: str, request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    found = await _editable_task(uuid, session, auth, human_only=False)
    if isinstance(found, JSONResponse):
        return found
    actor, _ = found
    body = await _object(request)
    if isinstance(body, JSONResponse):
        return body
    items = _criteria_items(body, "devStatus", "devEvidence")
    if isinstance(items, JSONResponse):
        return items
    return success(
        await tasks.report_criteria_self_check(session, actor.company_uuid, uuid, items, (actor.type, actor.actor_uuid))
    )


@router.post("/tasks/{uuid}/acceptance-criteria/{criterion_uuid}/reset")
async def reset_criterion(uuid: str, criterion_uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    found = await _editable_task(uuid, session, auth, human_only=True)
    if isinstance(found, JSONResponse):
        return found
    await tasks.reset_acceptance_criterion(session, found[0].company_uuid, uuid, criterion_uuid)
    return success({"reset": True})


@router.get("/projects/{uuid}/task-idea-options")
async def task_idea_options(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    """Candidate ideas for a Quick Task's direct idea link: same project, containers (themes) excluded."""
    check_agent_permission(auth, "idea:read")
    if not isinstance(auth, UserAuthContext | AgentAuthContext):
        return errors.forbidden("Authenticated company actor is required")
    await require_project_access(AccessScope(session, group_auth(auth.company_uuid, auth)), uuid, "viewer")
    rows, total = await ideas.list_ideas(session, auth.company_uuid, uuid, 0, IDEA_OPTIONS_LIMIT, None)
    options = [{"uuid": i["uuid"], "title": i["title"]} for i in rows if not i["isContainer"]]
    return success({"options": options, "hasMore": total > len(rows)})


@router.get("/projects/{uuid}/idea-picker")
async def idea_picker(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    """Candidate parents for the set-parent dialog: every same-project idea (containers included), first 200."""
    check_agent_permission(auth, "idea:read")
    if not isinstance(auth, UserAuthContext | AgentAuthContext):
        return errors.forbidden("Authenticated company actor is required")
    await require_project_access(AccessScope(session, group_auth(auth.company_uuid, auth)), uuid, "viewer")
    rows, total = await ideas.list_ideas(session, auth.company_uuid, uuid, 0, IDEA_OPTIONS_LIMIT, None)
    picked = [{"uuid": i["uuid"], "title": i["title"]} for i in rows]
    return success(picked, {"total": total, "hasMore": total > len(rows)})


@router.get("/projects/{uuid}/task-options")
async def task_options(uuid: str, session: SessionDep, auth: AuthDep) -> JSONResponse:
    """Dependency picker (getProjectTasksForDependencyAction): `{uuid, title, status}` for up to 1000 project tasks."""
    check_agent_permission(auth, "task:read")
    if not isinstance(auth, UserAuthContext | AgentAuthContext):
        return errors.forbidden("Authenticated company actor is required")
    await require_project_access(AccessScope(session, group_auth(auth.company_uuid, auth)), uuid, "viewer")
    stmt = (
        select(Task.uuid, Task.title, Task.status)
        .where(Task.projectUuid == uuid, Task.companyUuid == auth.company_uuid)
        .order_by(Task.createdAt.desc(), Task.id.desc())
        .limit(1000)
    )
    return success([{"uuid": u, "title": t, "status": st} for u, t, st in (await session.execute(stmt)).all()])
