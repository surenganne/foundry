import json
import logging
import re

import httpx
import pytest
from fastapi import FastAPI

from app.config import Settings, to_async_dsn
from app.core.logging import JsonFormatter, redact, redact_text
from tests.conftest import make_app

ISO_MS_Z = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")


class _Db:
    def __init__(self, fail: Exception | None = None) -> None:
        self.fail = fail

    async def check(self) -> None:
        if self.fail:
            raise self.fail


async def _get(app: FastAPI, path: str) -> httpx.Response:
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        return await c.get(path)


# ---- health: same body/shape as src/app/api/health/route.ts ------------------------------------------
async def test_health_ok() -> None:
    app = make_app()
    app.state.db = _Db()
    r = await _get(app, "/api/health")
    body = r.json()
    assert r.status_code == 200 and list(body) == ["status", "timestamp", "database"]
    assert body["status"] == "ok" and body["database"] == "connected" and ISO_MS_Z.match(body["timestamp"])
    assert "success" not in body  # not enveloped


async def test_health_db_down_is_503_and_redacts_credentials() -> None:
    app = make_app()
    app.state.db = _Db(RuntimeError("connect failed postgresql://foundry:hunter2@db:5432/foundry"))
    r = await _get(app, "/api/health")
    assert r.status_code == 503 and r.json()["status"] == "error" and r.json()["database"] == "disconnected"
    assert "hunter2" not in r.text


async def test_health_without_database_configured_is_503() -> None:
    assert (await _get(make_app(), "/api/health")).status_code == 503


async def test_docs_are_off_by_default_and_on_by_flag() -> None:
    assert (await _get(make_app(), "/api/openapi.json")).status_code == 404
    assert (await _get(make_app(FOUNDRY_API_DOCS=True), "/api/openapi.json")).status_code == 200


# ---- config ------------------------------------------------------------------------------------------
def test_dsn_from_url_keeps_only_sslmode() -> None:
    url = "postgresql://u:p@db:5432/foundry?sslmode=disable&schema=public&connection_limit=5&pgbouncer=true"
    assert to_async_dsn(url) == "postgresql+asyncpg://u:p@db:5432/foundry?ssl=disable"
    assert to_async_dsn("postgres://u:p@db/x") == "postgresql+asyncpg://u:p@db/x"


def test_dsn_rejects_other_schemes() -> None:
    with pytest.raises(ValueError, match="unsupported"):
        to_async_dsn("mysql://u:p@db/x")


def test_dsn_assembled_from_parts_percent_encodes_credentials() -> None:
    s = Settings(DB_HOST="db", DB_PORT=5433, DB_NAME="foundry", DB_USERNAME="us er", DB_PASSWORD="p@ss/w:rd")
    assert s.database_dsn is not None
    assert s.database_dsn.get_secret_value() == "postgresql+asyncpg://us%20er:p%40ss%2Fw%3Ard@db:5433/foundry"


def test_database_url_wins_and_secrets_never_repr() -> None:
    s = Settings(DATABASE_URL="postgresql://u:topsecret@db/x", DB_HOST="other")
    assert s.database_dsn is not None and "@db/x" in s.database_dsn.get_secret_value()
    assert "topsecret" not in repr(s) and "topsecret" not in str(s.database_dsn)


def test_no_database_config_means_none() -> None:
    assert Settings().database_dsn is None


# ---- logging ---------------------------------------------------------------------------------------
def test_redaction_covers_headers_tokens_keys_and_url_userinfo() -> None:
    jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjMifQ.c2lnbmF0dXJl"
    out = redact(
        {
            "Authorization": "Bearer abc.def",
            "nested": {"password": "x", "ok": "fine"},
            "msg": f"key fnd_abcdef0123456789 jwt {jwt} url postgresql://u:pw@h/db",
            "NEXTAUTH_SECRET": "s",
        }
    )
    flat = json.dumps(out)
    for leaked in ("abc.def", "pw@", jwt, "fnd_abcdef", '"x"', '"s"'):
        assert leaked not in flat
    assert out["nested"]["ok"] == "fine"
    assert redact_text("Bearer abc123") == "Bearer <redacted>"


def test_formatter_emits_legacy_pino_shape_and_redacts_extras() -> None:
    rec = logging.LogRecord("foundry.http", logging.INFO, "f", 1, "hello %s", ("fnd_secret123456",), None)
    rec.password = "nope"  # an extra field a developer might log by accident
    entry = json.loads(JsonFormatter().format(rec))
    assert entry["level"] == 30 and entry["service"] == "foundry" and entry["module"] == "http"
    assert entry["msg"] == "hello <apikey>" and entry["password"] == "<redacted>" and isinstance(entry["time"], int)


async def test_access_log_has_path_only_and_skips_credential_links(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    app = make_app()
    await _get(app, "/api/nothing?token=SUPER-SECRET-QUERY")
    await _get(app, "/login/local/accept?token=CREDENTIAL-LINK-TOKEN")
    text = " ".join(r.getMessage() + json.dumps({k: str(v) for k, v in r.__dict__.items()}) for r in caplog.records)
    assert "SUPER-SECRET-QUERY" not in text and "CREDENTIAL-LINK-TOKEN" not in text
    assert "/api/nothing" in text and "/login/local/accept" not in text
