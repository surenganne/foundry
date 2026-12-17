"""Async database access. NOTE: the schema has no database foreign keys:
cascades/SetNull are application behaviour and must be re-implemented in services, never assumed from the DB."""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine

from app.config import Settings


class Database:
    def __init__(self, dsn: str, *, pool_size: int = 10, max_overflow: int = 5, statement_timeout_ms: int = 0) -> None:
        connect_args: dict[str, object] = {}
        if statement_timeout_ms > 0:
            connect_args["server_settings"] = {"statement_timeout": str(statement_timeout_ms)}
        self.engine: AsyncEngine = create_async_engine(
            dsn, pool_pre_ping=True, pool_size=pool_size, max_overflow=max_overflow, connect_args=connect_args
        )
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)

    async def check(self) -> None:
        async with self.engine.connect() as conn:
            await conn.execute(text("SELECT 1"))

    async def close(self) -> None:
        await self.engine.dispose()


def build_database(settings: Settings) -> Database | None:
    dsn = settings.database_dsn
    if dsn is None:
        return None
    return Database(
        dsn.get_secret_value(),
        pool_size=settings.DB_POOL_SIZE,
        max_overflow=settings.DB_MAX_OVERFLOW,
        statement_timeout_ms=settings.DB_STATEMENT_TIMEOUT_MS,
    )
