"""`account_access_changed` event of src/lib/account-access-events.ts, carried on the shared event bus so another
instance's revocation also reaches this instance's SSE streams (Redis relay). Broadcast is best effort and must never
undo a committed change, so listener errors are logged and swallowed by the bus.
"""

from collections.abc import Callable
from typing import Any

from app.core.event_bus import event_bus

EVENT = "account_access_changed"


def on_account_access_changed(listener: Callable[[dict[str, Any]], None]) -> Callable[[], None]:
    """Subscribe; returns the matching unsubscribe function."""
    return event_bus.on(EVENT, listener)


def publish_account_access_changed(
    company_uuid: str, user_uuid: str | None = None, agent_uuid: str | None = None, key_uuid: str | None = None
) -> None:
    event = {"companyUuid": company_uuid, "userUuid": user_uuid, "agentUuid": agent_uuid, "keyUuid": key_uuid}
    event_bus.emit(EVENT, {k: v for k, v in event.items() if v is not None})
