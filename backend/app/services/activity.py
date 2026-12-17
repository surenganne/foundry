"""Activity (audit trail) writes. Port of the write half of src/services/activity.service.ts.

The audited change and its Activity row commit (or roll back) together: `create_activity_in_tx` adds the row to the
caller's session and returns a `publish` callable that MUST be invoked only AFTER the transaction commits (listeners
such as notification fan-out read through their own session). Listing with actor names comes with the activity route.
`start_development` takes the research-project lock (research_eligibility).
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.event_bus import event_bus
from app.models.schema import Activity
from app.services.research_eligibility import lock_research_project

TARGET_TYPES = ("idea", "task", "proposal", "document", "project")


@dataclass(frozen=True)
class ActivityParams:
    company_uuid: str
    project_uuid: str
    target_type: str
    target_uuid: str
    actor_type: str
    actor_uuid: str
    action: str
    value: Any = None
    session_uuid: str | None = None
    session_name: str | None = None


def _js_truthy(value: Any) -> bool:
    return not (value is None or value is False or value == 0 or value == "")


def _build(p: ActivityParams) -> Activity:
    return Activity(
        companyUuid=p.company_uuid,
        projectUuid=p.project_uuid,
        targetType=p.target_type,
        targetUuid=p.target_uuid,
        actorType=p.actor_type,
        actorUuid=p.actor_uuid,
        action=p.action,
        value=p.value if _js_truthy(p.value) else None,  # legacy `value || undefined`
        sessionUuid=p.session_uuid or None,
        sessionName=p.session_name or None,
    )


def _publisher(p: ActivityParams, uuid: str) -> Callable[[], None]:
    def publish() -> None:
        event_bus.emit(
            "activity",
            {
                "companyUuid": p.company_uuid,
                "projectUuid": p.project_uuid,
                "targetType": p.target_type,
                "targetUuid": p.target_uuid,
                "actorType": p.actor_type,
                "actorUuid": p.actor_uuid,
                "action": p.action,
                "value": p.value,
                "sessionUuid": p.session_uuid,
                "sessionName": p.session_name,
                "uuid": uuid,
            },
        )

    return publish


async def create_activity_in_tx(session: AsyncSession, params: ActivityParams) -> tuple[Activity, Callable[[], None]]:
    """Add the row to the caller's transaction. Call the returned publish() AFTER it commits."""
    activity = _build(params)
    session.add(activity)
    await session.flush()
    await session.refresh(activity)
    return activity, _publisher(params, activity.uuid)


async def create_activity(session: AsyncSession, params: ActivityParams) -> Activity:
    """Standalone write: commits, then publishes. `start_development` first takes the research-project lock, so it
    cannot interleave with a research turn being consumed for the same project."""
    if params.action == "start_development":
        await lock_research_project(session, params.company_uuid, params.project_uuid)
    activity, publish = await create_activity_in_tx(session, params)
    await session.commit()
    publish()
    return activity
