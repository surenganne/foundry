"""Self-service profile edits. Port of src/services/user-name.service.ts, user-avatar.service.ts and
src/lib/display-name.ts. Both writes are tenant- and state-scoped in the UPDATE itself (no read-then-write)."""

import re

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.context import UserAuthContext
from app.core.errors import ApiError
from app.core.request import js_trim
from app.core.response import ErrorCode
from app.models.schema import User

DISPLAY_NAME_MAX_LENGTH = 32
_FORBIDDEN = re.compile("[\x00\ud800-\udfff]")  # NUL and unpaired surrogates (JSON \ud800 escapes survive json.loads)


def parse_display_name(value: object) -> str | None:
    """zod displayNameSchema: string, trimmed, 1..32 Unicode code points, no NUL / lone surrogates. None = invalid."""
    if not isinstance(value, str):
        return None
    trimmed = js_trim(value)
    if not 1 <= len(trimmed) <= DISPLAY_NAME_MAX_LENGTH or _FORBIDDEN.search(trimmed):
        return None
    return trimmed


def _active_self(auth: UserAuthContext) -> tuple[object, ...]:
    return (
        User.uuid == auth.actor_uuid,
        User.companyUuid == auth.company_uuid,
        User.status == "active",
        User.deletedAt.is_(None),
    )


async def update_user_name(session: AsyncSession, auth: UserAuthContext, name: str) -> dict[str, str | None]:
    valid = parse_display_name(name)
    if valid is None:
        raise ApiError(ErrorCode.BAD_REQUEST, "Invalid display name", 400)
    row = (
        await session.execute(
            update(User)
            .where(*_active_self(auth))  # type: ignore[arg-type]
            .values(name=valid, nameCustomized=True)
            .returning(User.uuid, User.name)
        )
    ).first()
    if row is None:
        raise ApiError(ErrorCode.NOT_FOUND, "User not found", 404)
    return {"uuid": row.uuid, "name": row.name}


async def update_user_avatar(session: AsyncSession, auth: UserAuthContext, avatar_seed: str) -> dict[str, str | None]:
    row = (
        await session.execute(
            update(User)
            .where(*_active_self(auth))  # type: ignore[arg-type]
            .values(avatarSeed=avatar_seed)
            .returning(User.uuid, User.avatarSeed)
        )
    ).first()
    if row is None:
        raise ApiError(ErrorCode.NOT_FOUND, "User not found", 404)
    return {"uuid": row.uuid, "avatarSeed": row.avatarSeed}
