import asyncio
import os
import subprocess
import sys
import uuid
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import asyncpg
import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import Settings, to_async_dsn
from app.main import create_app


def make_app(**overrides: object) -> FastAPI:
    # Explicit kwargs beat the environment, so tests never depend on the developer's shell.
    return create_app(Settings(NODE_ENV="production", **overrides))  # type: ignore[arg-type]


@pytest.fixture
def app() -> FastAPI:
    return make_app()


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    # raise_app_exceptions=False: unhandled errors must surface as the 500 envelope, like a real server
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


ADMIN_URL = os.environ.get("FOUNDRY_TEST_DATABASE_URL")


@pytest.fixture
async def fresh_db_url() -> AsyncIterator[str]:
    assert ADMIN_URL
    name = f"foundry_drift_{uuid.uuid4().hex[:8]}"
    admin = await asyncpg.connect(ADMIN_URL)
    await admin.execute(f'CREATE DATABASE "{name}"')
    try:
        yield make_url(ADMIN_URL).set(database=name).render_as_string(hide_password=False)
    finally:
        await admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        await admin.close()


def _db_url(name: str) -> str:
    assert ADMIN_URL
    return make_url(ADMIN_URL).set(database=name).render_as_string(hide_password=False)


@pytest.fixture(scope="session")
def migrated_template() -> Iterator[str | None]:
    """One database migrated with the real Alembic baseline per test run; tests clone it (milliseconds, not seconds)."""
    if not ADMIN_URL:
        yield None
        return
    name = f"foundry_tpl_{uuid.uuid4().hex[:8]}"

    async def admin(sql: str) -> None:
        conn = await asyncpg.connect(ADMIN_URL)
        try:
            await conn.execute(sql)
        finally:
            await conn.close()

    asyncio.run(admin(f'CREATE DATABASE "{name}"'))
    try:
        subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            cwd=Path(__file__).resolve().parent.parent,
            env={**os.environ, "DATABASE_URL": _db_url(name)},
            check=True,
            capture_output=True,
        )
        yield name
    finally:
        asyncio.run(admin(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))


@pytest.fixture
async def session_factory(migrated_template: str) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """A private, migrated database (cloned from the template) plus a session factory for it."""
    assert ADMIN_URL
    name = f"foundry_t_{uuid.uuid4().hex[:8]}"
    admin = await asyncpg.connect(ADMIN_URL)
    await admin.execute(f'CREATE DATABASE "{name}" TEMPLATE "{migrated_template}"')
    engine = create_async_engine(to_async_dsn(_db_url(name)))
    try:
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()
        await admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        await admin.close()
