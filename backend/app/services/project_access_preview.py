"""Access-impact previews shared by project and group visibility/move changes. Port of the pure half of
project-access-preview.service.ts (the project-specific preview builders arrive with the projects slice).

A confirmation token is the SHA-256 of a canonical JSON snapshot of everything the preview depended on. A mutation
recomputes the preview inside its lock and refuses (409) if the caller's token no longer matches, so a stale review
can never authorise a wider change than the one the person looked at. Tokens are opaque and only meaningful to the
backend that issued them (a preview taken against the legacy backend is rejected here: re-preview).
"""

import hashlib
import hmac
import json
import re
from dataclasses import dataclass
from typing import Any

from app.core.errors import ApiError
from app.core.response import ErrorCode
from app.services.project_access import level_at_least, required_level_for_operation

_TOKEN_RE = re.compile(r"[a-f0-9]{64}", re.ASCII)
_PERMISSION_OPERATIONS = ("manage_project", "change_visibility", "manage_members")


@dataclass(frozen=True)
class PermissionChange:
    user_uuid: str
    increased: bool


def role_raises(before: str, after: str) -> bool:
    return not level_at_least(before, after)


def retained_project_permission_changes(
    user_uuid: str, before_role: str, after_role: str, before_visibility: str, after_visibility: str
) -> list[PermissionChange]:
    """A visibility change can move the bar for an operation even when the person's role is unchanged."""
    if before_role != after_role or before_visibility == after_visibility:
        return []
    out: list[PermissionChange] = []
    for operation in _PERMISSION_OPERATIONS:
        before = level_at_least(before_role, required_level_for_operation(operation, before_visibility))  # type: ignore[arg-type]
        after = level_at_least(after_role, required_level_for_operation(operation, after_visibility))  # type: ignore[arg-type]
        if before != after:
            out.append(PermissionChange(user_uuid, after))
    return out


def summarize_access_changes(
    changes: list[dict[str, Any]],
    affected_project_count: int = 0,
    permission_changes: list[PermissionChange] | None = None,
) -> dict[str, int]:
    """Count people once per impact type, even when several resources change."""
    affected: set[str] = set()
    gained: set[str] = set()
    lost: set[str] = set()
    increased: set[str] = set()
    decreased: set[str] = set()
    for change in changes:
        before, after, user = change["beforeRole"], change["afterRole"], change["userUuid"]
        if before == after:
            continue
        affected.add(user)
        if before == "none":
            gained.add(user)
        elif after == "none":
            lost.add(user)
        elif role_raises(before, after):
            increased.add(user)
        else:
            decreased.add(user)
    for pc in permission_changes or []:
        affected.add(pc.user_uuid)
        (increased if pc.increased else decreased).add(pc.user_uuid)
    return {
        "affectedUserCount": len(affected),
        "gainedAccessCount": len(gained),
        "lostAccessCount": len(lost),
        "increasedPermissionsCount": len(increased),
        "decreasedPermissionsCount": len(decreased),
        "affectedProjectCount": affected_project_count,
    }


def access_confirmation_token(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def assert_access_confirmation(expected: str, supplied: Any = None) -> None:
    if (
        not isinstance(supplied, str)
        or not _TOKEN_RE.fullmatch(supplied)
        or not hmac.compare_digest(expected, supplied)
    ):
        raise ApiError(
            ErrorCode.CONFLICT, "Access changed or confirmation is missing; review a fresh access preview", 409
        )


def company_access(before: str, after: str) -> str:
    return "unchanged" if before == after else "opened" if after == "public" else "closed"
