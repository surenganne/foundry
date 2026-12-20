"""Start-up migration (`app.migrate`): fresh database is created, reruns are no-ops.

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
    await migrate.migrate()
    assert await _version(fresh_db_url) == "0005"
    await migrate.migrate()  # idempotent
    assert await _version(fresh_db_url) == "0005"


def test_ssl_option_is_spelled_the_way_asyncpg_expects() -> None:
    assert (
        migrate.asyncpg_url("postgresql+asyncpg://u:p@h:5432/d?ssl=require")
        == "postgresql://u:p@h:5432/d?sslmode=require"
    )
    assert migrate.asyncpg_url("postgresql+asyncpg://u:p@h:5432/d") == "postgresql://u:p@h:5432/d"
