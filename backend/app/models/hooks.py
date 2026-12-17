"""Session hooks that replace what Prisma did client-side.

Prisma sets `uuid` (@default(uuid())) and `updatedAt` (@updatedAt) in the client; the database has no default for
either. Doing it in one `before_flush` hook means no repository, service or script can forget it.
"""

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import event
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import get_history


def utcnow_ms() -> datetime:
    """Naive UTC truncated to milliseconds: the column type is TIMESTAMP(3) WITHOUT time zone (Prisma convention)."""
    now = datetime.now(UTC).replace(tzinfo=None)
    return now.replace(microsecond=now.microsecond // 1000 * 1000)


def _has(obj: Any, attr: str) -> bool:
    return hasattr(type(obj), attr)


def stamp_before_flush(session: Session, _ctx: Any, _instances: Any) -> None:
    now = utcnow_ms()
    for obj in session.new:
        if _has(obj, "uuid") and obj.uuid is None:
            obj.uuid = str(uuid.uuid4())
        if _has(obj, "updatedAt") and obj.updatedAt is None:
            obj.updatedAt = now
    for obj in session.dirty:
        # Only touch rows that really changed, and respect an explicit updatedAt set by the caller.
        if _has(obj, "updatedAt") and session.is_modified(obj) and not get_history(obj, "updatedAt").has_changes():
            obj.updatedAt = now


def install() -> None:
    event.listen(Session, "before_flush", stamp_before_flush)


install()
