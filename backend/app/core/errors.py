"""Exception -> envelope mapping. Port of `withErrorHandler` in src/lib/api-handler.ts.

Legacy rules reproduced here:
  * ApiError(code, message, status, details) -> its own status + envelope
  * Prisma P2025 -> 404 NOT_FOUND ("Resource not found"); P2002 -> 409 CONFLICT ("Unique constraint violation");
    P2003 -> 500 DATABASE_ERROR ("Foreign key constraint violation")   (SQLAlchemy equivalents below)
  * malformed JSON body -> 400 BAD_REQUEST "Invalid JSON body"
  * validation failure -> 422 VALIDATION_ERROR "Validation failed", details = {field: message}
  * anything else -> 500 INTERNAL_ERROR; the real message is shown only when NODE_ENV=development
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError, NoResultFound
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.config import Settings
from app.core.response import ErrorCode, error, errors

log = logging.getLogger("foundry.errors")

# SQLSTATEs behind the three Prisma codes the legacy handler maps
PG_UNIQUE_VIOLATION = "23505"
PG_FOREIGN_KEY_VIOLATION = "23503"

_HTTP_CODES = {
    400: ErrorCode.BAD_REQUEST,
    401: ErrorCode.UNAUTHORIZED,
    403: ErrorCode.FORBIDDEN,
    404: ErrorCode.NOT_FOUND,
    409: ErrorCode.CONFLICT,
    422: ErrorCode.VALIDATION_ERROR,
}


class ApiError(Exception):
    def __init__(
        self, code: str, message: str, status: int = 400, details: Any = None, headers: dict[str, str] | None = None
    ) -> None:
        super().__init__(message)
        self.headers = headers
        self.code = str(code)
        self.message = message
        self.status = status
        self.details = details


def _sqlstate(exc: IntegrityError) -> str | None:
    orig = exc.orig
    return getattr(orig, "sqlstate", None) or getattr(getattr(orig, "__cause__", None), "sqlstate", None)


def validation_details(exc: RequestValidationError) -> dict[str, str]:
    """{field: message} like the legacy hand-written details. Never echoes the submitted value (may be a secret)."""
    details: dict[str, str] = {}
    for err in exc.errors():
        loc = [str(p) for p in err["loc"] if p not in {"body", "query", "path", "header", "cookie"}]
        details.setdefault(".".join(loc) or "body", str(err["msg"]))
    return details


def install_error_handlers(app: FastAPI, settings: Settings) -> None:
    @app.exception_handler(ApiError)
    async def _api_error(_: Request, exc: ApiError) -> JSONResponse:
        resp = error(exc.code, exc.message, exc.details, status_code=exc.status)
        for k, v in (exc.headers or {}).items():
            resp.headers[k] = v
        return resp

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError) -> JSONResponse:
        if any(e["type"] == "json_invalid" for e in exc.errors()):
            return errors.bad_request("Invalid JSON body")
        return errors.validation_error(validation_details(exc))

    @app.exception_handler(StarletteHTTPException)
    async def _http(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = _HTTP_CODES.get(exc.status_code)
        if code is None:
            return error(
                ErrorCode.INTERNAL_ERROR if exc.status_code >= 500 else ErrorCode.BAD_REQUEST,
                str(exc.detail),
                status_code=exc.status_code,
            )
        message = "Resource not found" if code is ErrorCode.NOT_FOUND else str(exc.detail)
        return error(code, message, status_code=exc.status_code)

    @app.exception_handler(NoResultFound)
    async def _no_result(_: Request, __: NoResultFound) -> JSONResponse:
        return errors.not_found()

    @app.exception_handler(IntegrityError)
    async def _integrity(request: Request, exc: IntegrityError) -> JSONResponse:
        state = _sqlstate(exc)
        if state == PG_UNIQUE_VIOLATION:
            return errors.conflict("Unique constraint violation")
        if state == PG_FOREIGN_KEY_VIOLATION:
            return errors.database("Foreign key constraint violation")
        return await _unhandled(request, exc)

    @app.exception_handler(Exception)
    async def _unhandled(_: Request, exc: Exception) -> JSONResponse:
        log.error("API error", exc_info=exc)
        return errors.internal(str(exc) if settings.is_development and str(exc) else "Internal server error")
