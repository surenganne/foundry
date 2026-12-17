"""Wake context carried on a turn. Port of createWakeContext (src/services/daemon-wake-context.ts); the reader side is
`daemon_transcript.parse_wake_context`. Callers: app/services/notification_create.py. Pure; no tables."""

from typing import Any

_STRINGS = (
    "uuid",
    "action",
    "entityType",
    "entityUuid",
    "projectUuid",
    "recipientUuid",
    "message",
    "entityTitle",
    "projectName",
    "actorType",
    "actorUuid",
    "actorName",
)
_NON_EMPTY = ("uuid", "action", "entityType", "entityUuid", "recipientUuid")


def create_wake_context(notification: Any) -> dict[str, Any] | None:
    """`{version: 1, notificationUuid, notification}` for an agent-recipient notification row, else None."""

    def get(key: str) -> Any:
        return getattr(notification, key, None)

    picked: dict[str, Any] = {}
    for key in _STRINGS:
        value = get(key)
        if not isinstance(value, str) or (key in _NON_EMPTY and not value):
            return None
        picked[key] = value
    if get("recipientType") != "agent":
        return None
    instruction = get("instructionText")
    if instruction is not None and not isinstance(instruction, str):
        return None
    picked["recipientType"] = "agent"
    picked["instructionText"] = instruction
    return {"version": 1, "notificationUuid": picked["uuid"], "notification": picked}
