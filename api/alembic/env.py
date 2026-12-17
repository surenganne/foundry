"""Alembic environment (async). The URL comes from app.config; nothing secret lives in alembic.ini."""

import asyncio
from logging.config import fileConfig

from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine

from alembic import context
from app.config import get_settings
from app.models import Base

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _dsn() -> str:
    dsn = get_settings().database_dsn
    if dsn is None:
        raise SystemExit("No database configured: set DATABASE_URL or DB_HOST/DB_NAME/DB_USERNAME/DB_PASSWORD")
    return dsn.get_secret_value()


def _do_run(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


async def _run_async() -> None:
    engine = create_async_engine(_dsn(), poolclass=pool.NullPool)
    async with engine.connect() as conn:
        await conn.run_sync(_do_run)
    await engine.dispose()


asyncio.run(_run_async())
