"""Async database access. NOTE: the legacy schema has NO database foreign keys (Prisma relationMode="prisma"):
cascades/SetNull are application behaviour and must be re-implemented in services, never assumed from the DB."""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine

from app.config import Settings


class Database:
    def __init__(self, dsn: str) -> None:
        self.engine: AsyncEngine = create_async_engine(dsn, pool_pre_ping=True, pool_size=10, max_overflow=5)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)

    async def check(self) -> None:
        async with self.engine.connect() as conn:
            await conn.execute(text("SELECT 1"))

    async def close(self) -> None:
        await self.engine.dispose()


def build_database(settings: Settings) -> Database | None:
    dsn = settings.database_dsn
    return Database(dsn.get_secret_value()) if dsn is not None else None
