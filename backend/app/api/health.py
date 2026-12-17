"""GET /api/health — port of src/app/api/health/route.ts. Deliberately NOT in the standard envelope."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.core.logging import redact_text
from app.core.response import iso_now
from app.db import Database

router = APIRouter()
log = logging.getLogger("foundry.health")


@router.get("/health", include_in_schema=True)
async def health(request: Request) -> JSONResponse:
    db: Database | None = request.app.state.db
    try:
        if db is None:
            raise RuntimeError("database is not configured")
        await db.check()
        return JSONResponse({"status": "ok", "timestamp": iso_now(), "database": "connected"})
    except Exception as exc:
        log.error("Health check failed", exc_info=exc)
        return JSONResponse(
            {
                "status": "error",
                "timestamp": iso_now(),
                "database": "disconnected",
                "error": redact_text(str(exc)) or "Unknown error",
            },
            status_code=503,
        )
