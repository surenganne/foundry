"""Per-request id + access log (pure ASGI — BaseHTTPMiddleware breaks streaming/SSE and contextvars).

Logs method, PATH ONLY (never the query string: credential links carry tokens there), status and duration.
Paths in QUIET_PREFIXES are not logged at all (legacy suppressed /login/local/accept for the same reason).
"""

from __future__ import annotations

import logging
import time
import uuid

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.logging import request_id_var

log = logging.getLogger("foundry.http")
QUIET_PREFIXES = ("/login/local/accept", "/api/auth/local/accept")


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        token = request_id_var.set(str(uuid.uuid4()))
        started = time.perf_counter()
        status = 500

        async def send_wrapper(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            path: str = scope["path"]
            if not path.startswith(QUIET_PREFIXES):
                log.info(
                    "request",
                    extra={
                        "method": scope["method"],
                        "path": path,
                        "status": status,
                        "ms": round((time.perf_counter() - started) * 1000, 1),
                    },
                )
            request_id_var.reset(token)
