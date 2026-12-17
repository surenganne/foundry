"""The error envelope is a public contract (see e2e/golden). Each case mirrors a legacy behaviour."""

import httpx
import pytest
from fastapi import APIRouter, FastAPI
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError, NoResultFound

from app.core.errors import ApiError
from app.core.response import errors, paginated, success
from tests.conftest import make_app


class _Orig(Exception):
    def __init__(self, sqlstate: str) -> None:
        super().__init__("db error")
        self.sqlstate = sqlstate


class Body(BaseModel):
    name: str = Field(min_length=1)


def _router() -> APIRouter:
    r = APIRouter()

    @r.post("/body")
    async def body(b: Body) -> object:
        return success({"name": b.name})

    @r.get("/api-error")
    async def api_error() -> None:
        raise ApiError("CONFLICT", "taken", 409, {"field": "name"})

    @r.get("/boom")
    async def boom() -> None:
        raise RuntimeError("internal detail that must not leak")

    @r.get("/no-result")
    async def no_result() -> None:
        raise NoResultFound

    @r.get("/integrity/{state}")
    async def integrity(state: str) -> None:
        raise IntegrityError("INSERT …", {}, _Orig(state))

    @r.get("/page")
    async def page() -> object:
        return paginated([1], 1, 20, 1)

    @r.get("/plain")
    async def plain() -> object:
        return success({"ok": True})

    return r


def _with_routes(app: FastAPI) -> FastAPI:
    app.include_router(_router(), prefix="/t")
    return app


@pytest.fixture
async def c() -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=_with_routes(make_app()), raise_app_exceptions=False)
    return httpx.AsyncClient(transport=transport, base_url="http://test")


async def test_success_envelope_omits_meta(c: httpx.AsyncClient) -> None:
    r = await c.get("/t/plain")
    assert r.status_code == 200 and r.json() == {"success": True, "data": {"ok": True}}
    assert r.headers["content-type"] == "application/json"


async def test_paginated_meta(c: httpx.AsyncClient) -> None:
    assert (await c.get("/t/page")).json()["meta"] == {"page": 1, "pageSize": 20, "total": 1}


async def test_api_error_keeps_status_and_details(c: httpx.AsyncClient) -> None:
    r = await c.get("/t/api-error")
    assert r.status_code == 409
    assert r.json() == {
        "success": False,
        "error": {"code": "CONFLICT", "message": "taken", "details": {"field": "name"}},
    }


async def test_invalid_json_is_400_bad_request(c: httpx.AsyncClient) -> None:
    r = await c.post("/t/body", content="{not json", headers={"Content-Type": "application/json"})
    assert r.status_code == 400
    assert r.json() == {"success": False, "error": {"code": "BAD_REQUEST", "message": "Invalid JSON body"}}


async def test_validation_is_422_with_flat_details_and_never_echoes_input(c: httpx.AsyncClient) -> None:
    r = await c.post("/t/body", json={"name": ""})
    assert r.status_code == 422
    err = r.json()["error"]
    assert err["code"] == "VALIDATION_ERROR" and err["message"] == "Validation failed"
    assert set(err["details"]) == {"name"} and isinstance(err["details"]["name"], str)
    secret = await c.post("/t/body", json={"name": "", "password": "hunter2-do-not-echo"})
    assert "hunter2" not in secret.text


async def test_unhandled_exception_hides_message_in_production(c: httpx.AsyncClient) -> None:
    r = await c.get("/t/boom")
    assert r.status_code == 500
    assert r.json() == {"success": False, "error": {"code": "INTERNAL_ERROR", "message": "Internal server error"}}


async def test_unhandled_exception_shows_message_only_in_development() -> None:
    app = _with_routes(create_dev_app())
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as dev:
        assert "internal detail" in (await dev.get("/t/boom")).json()["error"]["message"]


def create_dev_app() -> FastAPI:
    from app.config import Settings
    from app.main import create_app

    return create_app(Settings(NODE_ENV="development"))


async def test_no_result_is_404(c: httpx.AsyncClient) -> None:
    r = await c.get("/t/no-result")
    assert r.status_code == 404
    assert r.json()["error"] == {"code": "NOT_FOUND", "message": "Resource not found"}


@pytest.mark.parametrize(
    ("state", "status", "code", "message"),
    [
        ("23505", 409, "CONFLICT", "Unique constraint violation"),
        ("23503", 500, "DATABASE_ERROR", "Foreign key constraint violation"),
        ("23502", 500, "INTERNAL_ERROR", "Internal server error"),  # other integrity errors are NOT specially mapped
    ],
)
async def test_integrity_errors(c: httpx.AsyncClient, state: str, status: int, code: str, message: str) -> None:
    r = await c.get(f"/t/integrity/{state}")
    assert r.status_code == status
    assert r.json()["error"] == {"code": code, "message": message}


async def test_unknown_route_uses_envelope(c: httpx.AsyncClient) -> None:
    # TODO(backlog B-03): confirm what legacy Next returns for an unknown /api path and pin it in e2e/golden.
    r = await c.get("/api/definitely-not-a-route")
    assert r.status_code == 404 and r.json()["error"]["code"] == "NOT_FOUND"


def test_helper_defaults_match_legacy() -> None:
    assert bytes(errors.unauthorized().body) == (
        b'{"success":false,"error":{"code":"UNAUTHORIZED","message":"Authentication required"}}'
    )
    assert bytes(errors.not_found("Project").body).endswith(b'"message":"Project not found"}}')
    assert errors.forbidden().status_code == 403 and errors.validation_error({"a": "b"}).status_code == 422
