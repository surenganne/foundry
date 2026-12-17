"""Schema drift gate (Phase 3): baseline migration == SQLAlchemy models, and the schema has no foreign keys.

Needs a PostgreSQL server where the user may CREATE DATABASE. Set FOUNDRY_TEST_DATABASE_URL (any database on that
server, plain postgresql:// URL); a throw-away database is created and dropped. Skipped otherwise.
"""

import os
import subprocess
import sys
from pathlib import Path

import asyncpg
import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import inspect
from sqlalchemy.ext.asyncio import create_async_engine

from app.config import to_async_dsn
from app.models import Base

ADMIN_URL = os.environ.get("FOUNDRY_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not ADMIN_URL, reason="FOUNDRY_TEST_DATABASE_URL not set")
BACKEND = Path(__file__).resolve().parent.parent


def _alembic(url: str, *args: str) -> None:
    env = {**os.environ, "DATABASE_URL": url}
    subprocess.run(  # noqa: S603 - fixed argv, test-only
        [sys.executable, "-m", "alembic", *args], cwd=BACKEND, env=env, check=True, capture_output=True, text=True
    )


async def test_baseline_matches_models_and_has_no_foreign_keys(fresh_db_url: str) -> None:
    _alembic(fresh_db_url, "upgrade", "head")
    engine = create_async_engine(to_async_dsn(fresh_db_url))
    try:
        async with engine.connect() as conn:
            diffs = await conn.run_sync(
                lambda c: compare_metadata(MigrationContext.configure(c, opts={"compare_type": True}), Base.metadata)
            )
            fks = await conn.run_sync(
                lambda c: {t: inspect(c).get_foreign_keys(t) for t in inspect(c).get_table_names()}
            )
    finally:
        await engine.dispose()
    assert diffs == [], f"models and baseline diverge: {diffs[:5]}"
    assert {t: f for t, f in fks.items() if f} == {}, "legacy schema has no FKs; adding one needs a compat review"
    assert len(fks) == 39  # 38 app tables + alembic_version


async def test_stamp_adopts_an_existing_prisma_database(fresh_db_url: str) -> None:
    """Production path: tables already exist, so `stamp 0001` must succeed and `upgrade head` must then be a no-op."""
    _alembic(fresh_db_url, "upgrade", "head")
    conn = await asyncpg.connect(fresh_db_url)
    await conn.execute("DROP TABLE alembic_version")
    await conn.close()
    _alembic(fresh_db_url, "stamp", "0001")
    _alembic(fresh_db_url, "upgrade", "head")
