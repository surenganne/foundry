"""Response envelope — port of src/lib/api-response.ts. Shapes and key order are part of the contract."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from fastapi.responses import JSONResponse


class ErrorCode(StrEnum):
    BAD_REQUEST = "BAD_REQUEST"
    UNAUTHORIZED = "UNAUTHORIZED"
    FORBIDDEN = "FORBIDDEN"
    NOT_FOUND = "NOT_FOUND"
    CONFLICT = "CONFLICT"
    VALIDATION_ERROR = "VALIDATION_ERROR"
    ALREADY_CLAIMED = "ALREADY_CLAIMED"
    NOT_CLAIMED = "NOT_CLAIMED"
    INVALID_STATUS_TRANSITION = "INVALID_STATUS_TRANSITION"
    PERMISSION_DENIED = "PERMISSION_DENIED"
    INTERNAL_ERROR = "INTERNAL_ERROR"
    DATABASE_ERROR = "DATABASE_ERROR"
    RATE_LIMITED = "RATE_LIMITED"


STATUS_FOR_CODE: dict[str, int] = {
    ErrorCode.BAD_REQUEST: 400,
    ErrorCode.UNAUTHORIZED: 401,
    ErrorCode.FORBIDDEN: 403,
    ErrorCode.NOT_FOUND: 404,
    ErrorCode.CONFLICT: 409,
    ErrorCode.VALIDATION_ERROR: 422,
    ErrorCode.ALREADY_CLAIMED: 409,
    ErrorCode.NOT_CLAIMED: 400,
    ErrorCode.INVALID_STATUS_TRANSITION: 400,
    ErrorCode.PERMISSION_DENIED: 403,
    ErrorCode.INTERNAL_ERROR: 500,
    ErrorCode.DATABASE_ERROR: 500,
    ErrorCode.RATE_LIMITED: 429,
}


def iso_now() -> str:
    """JS `new Date().toISOString()` format: millisecond precision, trailing Z."""
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def success(data: Any, meta: dict[str, Any] | None = None, status_code: int = 200) -> JSONResponse:
    body: dict[str, Any] = {"success": True, "data": data}
    if meta is not None:  # JS drops `meta: undefined` from the JSON
        body["meta"] = meta
    return JSONResponse(body, status_code=status_code)


def paginated(data: list[Any], page: int, page_size: int, total: int) -> JSONResponse:
    return success(data, {"page": page, "pageSize": page_size, "total": total})


def error(code: str, message: str, details: Any = None, status_code: int | None = None) -> JSONResponse:
    err: dict[str, Any] = {"code": str(code), "message": message}
    if details is not None:  # JS drops `details: undefined`
        err["details"] = details
    return JSONResponse(
        {"success": False, "error": err}, status_code=status_code or STATUS_FOR_CODE.get(str(code), 500)
    )


class errors:  # mirrors the legacy `errors.*` helper namespace so ported routes read the same
    @staticmethod
    def bad_request(message: str, details: Any = None) -> JSONResponse:
        return error(ErrorCode.BAD_REQUEST, message, details)

    @staticmethod
    def unauthorized(message: str = "Authentication required") -> JSONResponse:
        return error(ErrorCode.UNAUTHORIZED, message)

    @staticmethod
    def forbidden(message: str = "Access denied") -> JSONResponse:
        return error(ErrorCode.FORBIDDEN, message)

    @staticmethod
    def not_found(resource: str = "Resource") -> JSONResponse:
        return error(ErrorCode.NOT_FOUND, f"{resource} not found")

    @staticmethod
    def conflict(message: str) -> JSONResponse:
        return error(ErrorCode.CONFLICT, message)

    @staticmethod
    def validation_error(details: Any) -> JSONResponse:
        return error(ErrorCode.VALIDATION_ERROR, "Validation failed", details)

    @staticmethod
    def already_claimed() -> JSONResponse:
        return error(ErrorCode.ALREADY_CLAIMED, "Resource is already claimed")

    @staticmethod
    def not_claimed() -> JSONResponse:
        return error(ErrorCode.NOT_CLAIMED, "Resource is not claimed")

    @staticmethod
    def invalid_status_transition(from_: str, to: str) -> JSONResponse:
        return error(ErrorCode.INVALID_STATUS_TRANSITION, f"Invalid status transition from {from_} to {to}")

    @staticmethod
    def permission_denied(action: str) -> JSONResponse:
        return error(ErrorCode.PERMISSION_DENIED, f"Permission denied: {action}")

    @staticmethod
    def internal(message: str = "Internal server error") -> JSONResponse:
        return error(ErrorCode.INTERNAL_ERROR, message)

    @staticmethod
    def database(message: str = "Database error") -> JSONResponse:
        return error(ErrorCode.DATABASE_ERROR, message)


def json_number(value: float | None) -> int | float | None:
    """JS has one number type: a Double column holding 3.0 serialises as `3`, not `3.0`."""
    return int(value) if value is not None and value.is_integer() else value


def to_iso(dt: datetime) -> str:
    """JS `Date.prototype.toISOString()` for a naive-UTC database timestamp: always milliseconds and a Z suffix."""
    utc = dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
    return utc.strftime("%Y-%m-%dT%H:%M:%S.") + f"{utc.microsecond // 1000:03d}Z"
