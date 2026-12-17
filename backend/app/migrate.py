"""Container start-up migration: `python -m app.migrate`.

- New database (no `_prisma_migrations`, no `alembic_version`): `alembic upgrade head` creates the baseline.
- Database migrated by the legacy Prisma app (has `_prisma_migrations`, no `alembic_version`): ADOPT with
  `alembic stamp 0001`, never upgrade (the tables already exist).
- Already under Alembic: `alembic upgrade head`.

A session-level advisory lock serialises replicas that start together. The database URL is never printed.
"""

import asyncio
import subprocess
import sys
from pathlib import Path

import asyncpg

from app.config import get_settings

BACKEND = Path(__file__).resolve().parent.parent
LOCK_KEY = 726_834_501  # arbitrary constant shared by all replicas
CONNECT_ATTEMPTS = 60  # x5s ~ 5 minutes, same patience as the legacy entrypoint


def _alembic(*args: str) -> None:
    subprocess.run([sys.executable, "-m", "alembic", *args], cwd=BACKEND, check=True)  # noqa: S603 - fixed argv


async def _connect() -> asyncpg.Connection:
    dsn = get_settings().database_dsn
    if dsn is None:
        raise SystemExit("No database configured: set DATABASE_URL or DB_HOST/DB_NAME/DB_USERNAME/DB_PASSWORD")
    url = dsn.get_secret_value().replace("postgresql+asyncpg://", "postgresql://", 1)
    last: Exception | None = None
    for attempt in range(CONNECT_ATTEMPTS):
        try:
            return await asyncpg.connect(url)
        except (OSError, asyncpg.PostgresError) as exc:
            last = exc
            print(f"database not ready (attempt {attempt + 1}/{CONNECT_ATTEMPTS}): {type(exc).__name__}", flush=True)
            await asyncio.sleep(5)
    raise SystemExit(f"database never became ready: {type(last).__name__}")


async def migrate() -> str:
    """Returns the action taken: "adopted" (Prisma database stamped) or "upgraded"."""
    conn = await _connect()
    try:
        await conn.execute("SELECT pg_advisory_lock($1)", LOCK_KEY)
        has_alembic = await conn.fetchval("SELECT to_regclass('public.alembic_version') IS NOT NULL")
        has_prisma = await conn.fetchval("SELECT to_regclass('public._prisma_migrations') IS NOT NULL")
        adopt = bool(has_prisma and not has_alembic)
        if adopt:
            await asyncio.to_thread(_alembic, "stamp", "0001")
        await asyncio.to_thread(_alembic, "upgrade", "head")
        return "adopted" if adopt else "upgraded"
    finally:
        await conn.close()  # closing the session releases the advisory lock


def main() -> None:
    print(f"migrations {asyncio.run(migrate())}", flush=True)


if __name__ == "__main__":
    main()
