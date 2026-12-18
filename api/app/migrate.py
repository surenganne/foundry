"""Container start-up migration: `python -m app.migrate`.

- `alembic upgrade head` creates the schema on a new database and applies pending revisions on an existing one.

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
CONNECT_ATTEMPTS = 60  # x5s ~ 5 minutes


def _alembic(*args: str) -> None:
    subprocess.run([sys.executable, "-m", "alembic", *args], cwd=BACKEND, check=True)  # noqa: S603 - fixed argv


def asyncpg_url(dsn: str) -> str:
    """The SQLAlchemy DSN as asyncpg.connect wants it: plain scheme, `ssl=` spelled `sslmode=`."""
    return dsn.replace("postgresql+asyncpg://", "postgresql://", 1).replace("?ssl=", "?sslmode=", 1)


async def _connect() -> asyncpg.Connection:
    dsn = get_settings().database_dsn
    if dsn is None:
        raise SystemExit("No database configured: set DATABASE_URL or DB_HOST/DB_NAME/DB_USERNAME/DB_PASSWORD")
    url = asyncpg_url(dsn.get_secret_value())
    last: Exception | None = None
    for attempt in range(CONNECT_ATTEMPTS):
        try:
            return await asyncpg.connect(url)
        except (OSError, asyncpg.PostgresError) as exc:
            last = exc
            print(f"database not ready (attempt {attempt + 1}/{CONNECT_ATTEMPTS}): {type(exc).__name__}", flush=True)
            await asyncio.sleep(5)
    raise SystemExit(f"database never became ready: {type(last).__name__}")


async def migrate() -> None:
    conn = await _connect()
    try:
        await conn.execute("SELECT pg_advisory_lock($1)", LOCK_KEY)
        await asyncio.to_thread(_alembic, "upgrade", "head")
    finally:
        await conn.close()  # closing the session releases the advisory lock


def main() -> None:
    asyncio.run(migrate())
    print("migrations applied", flush=True)


if __name__ == "__main__":
    main()
