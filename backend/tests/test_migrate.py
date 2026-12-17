"""Start-up migration (`app.migrate`): fresh database is created, a pre-migrated one is adopted, reruns are no-ops.

Needs FOUNDRY_TEST_DATABASE_URL (see test_schema_drift.py); skipped otherwise.
"""

import os
from collections.abc import Callable, Iterator

import asyncpg
import pytest

from app import migrate
from app.config import get_settings

pytestmark = pytest.mark.skipif(
    not os.environ.get("FOUNDRY_TEST_DATABASE_URL"), reason="FOUNDRY_TEST_DATABASE_URL not set"
)


@pytest.fixture
def point_at(monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[[str], None]]:
    def _point(url: str) -> None:
        monkeypatch.setenv("DATABASE_URL", url)
        get_settings.cache_clear()

    yield _point
    get_settings.cache_clear()


async def _version(url: str) -> str:
    conn = await asyncpg.connect(url)
    try:
        return str(await conn.fetchval("SELECT version_num FROM alembic_version"))
    finally:
        await conn.close()


async def test_fresh_database_is_created_then_rerun_is_a_noop(
    fresh_db_url: str, point_at: Callable[[str], None]
) -> None:
    point_at(fresh_db_url)
    assert await migrate.migrate() == "upgraded"
    assert await _version(fresh_db_url) == "0001"
    assert await migrate.migrate() == "upgraded"  # idempotent
    assert await _version(fresh_db_url) == "0001"


async def test_externally_migrated_database_is_adopted_without_touching_tables(
    fresh_db_url: str, point_at: Callable[[str], None]
) -> None:
    point_at(fresh_db_url)
    await migrate.migrate()
    conn = await asyncpg.connect(fresh_db_url)
    try:  # simulate a database migrated by another tool: app tables + _prisma_migrations, no alembic_version
        await conn.execute("DROP TABLE alembic_version")
        await conn.execute("CREATE TABLE _prisma_migrations (id text primary key)")
        await conn.execute(
            'INSERT INTO "Company" (uuid, name, "updatedAt") '
            "VALUES ('00000000-0000-4000-8000-0000000000aa', 'Synthetic Co', now())"
        )
    finally:
        await conn.close()

    assert await migrate.migrate() == "adopted"
    assert await _version(fresh_db_url) == "0001"
    conn = await asyncpg.connect(fresh_db_url)
    try:
        assert await conn.fetchval('SELECT count(*) FROM "Company"') == 1  # data untouched
    finally:
        await conn.close()
