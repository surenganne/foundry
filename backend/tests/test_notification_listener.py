"""Activity events become inbox notifications (legacy notification-listener handleActivity)."""

import uuid
from typing import Any

from sqlalchemy import select

from app.models.schema import Notification, Task
from app.services import notification_listener as nl
from tests.test_project_groups import SF, _world
from tests.test_projects import create


def test_type_mapping_and_messages() -> None:
    assert nl.resolve_notification_type("assigned", "task") == "task_assigned"
    assert nl.resolve_notification_type("submitted", "proposal") is None
    assert nl.build_message("proposal_rejected", "A", "P", {"reviewNote": " nope "}) == (
        'Proposal "P" has been rejected. Reason: nope'
    )
    assert nl.build_message("task_assigned", "Bea", "T") == 'Bea assigned you to task "T"'


async def test_task_assigned_and_comment_added_notify_the_right_people(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    project = (await create(sf, w, 1, "P"))["uuid"]
    task = str(uuid.uuid4())
    async with sf() as s, s.begin():
        s.add(
            Task(
                uuid=task, companyUuid=w.c, projectUuid=project, title="T", status="open", priority="medium",
                assigneeType="user", assigneeUuid=w.u[2], createdByUuid=w.u[1],
            )
        )  # fmt: skip

    def event(action: str, actor: str) -> dict[str, Any]:
        return {
            "companyUuid": w.c, "projectUuid": project, "targetType": "task", "targetUuid": task,
            "actorType": "user", "actorUuid": actor, "action": action, "value": None,
        }  # fmt: skip

    async with sf() as s:
        await nl.handle_activity(s, event("assigned", w.u[1]))
        await nl.handle_activity(s, event("comment_added", w.u[2]))  # assignee comments: creator is told, not self
        await nl.handle_activity(s, event("nothing_notifiable", w.u[1]))
    async with sf() as s:
        rows = (await s.execute(select(Notification).where(Notification.companyUuid == w.c))).scalars().all()
    assert sorted((n.recipientUuid, n.action) for n in rows) == sorted(
        [(w.u[2], "task_assigned"), (w.u[1], "comment_added")]
    )
