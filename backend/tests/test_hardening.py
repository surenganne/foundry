"""Request body limit, statement timeout and pool settings."""

from collections.abc import AsyncIterator

import httpx
import pytest
from fastapi import Request
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.config import to_async_dsn
from app.db import Database
from tests.conftest import ADMIN_URL, make_app

needs_db = pytest.mark.skipif(not ADMIN_URL, reason="FOUNDRY_TEST_DATABASE_URL is not set")


async def _post(max_bytes: int, **kwargs: object) -> httpx.Response:
    app = make_app(MAX_REQUEST_BODY_BYTES=max_bytes)

    @app.post("/api/_echo_size")
    async def echo_size(request: Request) -> dict[str, int]:
        return {"size": len(await request.body())}

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        return await c.post("/api/_echo_size", **kwargs)  # type: ignore[arg-type]


async def test_declared_oversize_body_is_413_envelope() -> None:
    r = await _post(100, content=b"x" * 101, headers={"content-type": "application/json"})
    assert r.status_code == 413
    assert r.json() == {
        "success": False,
        "error": {"code": "PAYLOAD_TOO_LARGE", "message": "Request body exceeds the 100 byte limit"},
    }


async def test_chunked_oversize_body_is_413() -> None:
    async def chunks() -> AsyncIterator[bytes]:
        for _ in range(5):
            yield b"x" * 30

    r = await _post(100, content=chunks(), headers={"content-type": "application/json"})
    assert r.status_code == 413


async def test_body_within_limit_reaches_the_handler() -> None:
    r = await _post(100, content=b"{}", headers={"content-type": "application/json"})
    assert r.status_code == 200
    assert r.json() == {"size": 2}


async def test_zero_disables_the_limit() -> None:
    r = await _post(0, content=b"x" * 1000, headers={"content-type": "application/json"})
    assert r.json() == {"size": 1000}


@needs_db
async def test_statement_timeout_cancels_a_runaway_query() -> None:
    assert ADMIN_URL
    db = Database(to_async_dsn(ADMIN_URL), pool_size=1, max_overflow=0, statement_timeout_ms=200)
    try:
        async with db.engine.connect() as conn:
            with pytest.raises(Exception, match="statement timeout"):
                await conn.execute(text("SELECT pg_sleep(5)"))
    finally:
        await db.close()


@needs_db
async def test_no_timeout_by_default() -> None:
    assert ADMIN_URL
    db = Database(to_async_dsn(ADMIN_URL))
    try:
        async with db.engine.connect() as conn:
            assert (await conn.execute(text("SHOW statement_timeout"))).scalar_one() == "0"
    finally:
        await db.close()
        await create_async_engine(to_async_dsn(ADMIN_URL)).dispose()
