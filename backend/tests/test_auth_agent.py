"""Auth slice 1: permissions, API-key validation, and the FastAPI dependencies (agent path).

Pure tests run anywhere; DB tests need FOUNDRY_TEST_DATABASE_URL (see conftest.session_factory).
"""

import hashlib
import re
from datetime import timedelta
from types import SimpleNamespace
from typing import Annotated

import httpx
import pytest
from fastapi import Depends, FastAPI
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.auth.api_key import extract_bearer, generate_api_key, hash_api_key, secure_compare, validate_api_key
from app.auth.context import AgentAuthContext, AuthContext, SuperAdminAuthContext, UserAuthContext
from app.auth.dependencies import check_agent_permission, require_agent_permission, require_auth, require_user
from app.auth.permissions import ALL_PERMISSIONS, compute_effective_permissions, is_valid_permission
from app.core.errors import ApiError
from app.core.response import success
from app.models.hooks import utcnow_ms
from app.models.schema import Agent, ApiKey, Company, User
from tests.conftest import ADMIN_URL, make_app

needs_db = pytest.mark.skipif(not ADMIN_URL, reason="FOUNDRY_TEST_DATABASE_URL not set")


# ---- permissions (port of lib/authz) -----------------------------------------------------------------------
def test_there_are_fifteen_bits_and_validation() -> None:
    assert len(ALL_PERMISSIONS) == 15 and is_valid_permission("task:admin")
    assert not is_valid_permission("task:delete") and not is_valid_permission("project")


def test_role_presets_and_normalisation() -> None:
    dev = compute_effective_permissions(["developer"], [])
    assert dev == ["idea:read", "proposal:read", "document:read", "project:read", "task:read", "task:write"]
    assert compute_effective_permissions(["developer_agent"], []) == dev  # suffix optional
    assert set(compute_effective_permissions(["admin"], [])) == set(ALL_PERMISSIONS)
    pm = compute_effective_permissions(["pm"], [])
    assert "idea:write" in pm and "task:admin" not in pm and len(pm) == 10


def test_effective_is_union_deduped_ignores_unknown_roles_and_bad_bits() -> None:
    out = compute_effective_permissions(["developer", "bogus"], ["task:admin", "nope:read", "task:read"])
    assert out[-1] == "task:admin" and out.count("task:read") == 1 and "nope:read" not in out
    assert compute_effective_permissions(None, None) == []


# ---- api key helpers ----------------------------------------------------------------------------------------
def test_hash_is_sha256_hex_and_generated_key_shape() -> None:
    assert hash_api_key("fnd_abc") == hashlib.sha256(b"fnd_abc").hexdigest()
    key, h, prefix = generate_api_key()
    assert re.fullmatch(r"fnd_[A-Za-z0-9_-]{43}", key) and h == hash_api_key(key)
    assert prefix == f"fnd_{key[4:8]}...{key[-4:]}"
    assert generate_api_key()[0] != key


@pytest.mark.parametrize(
    ("header", "token"),
    [
        ("Bearer fnd_x", "fnd_x"),
        ("bearer   fnd_x  ", "fnd_x"),
        ("BEARER abc", "abc"),
        ("Bearer", None),
        ("fnd_x", None),
        (None, None),
    ],
)
def test_extract_bearer(header: str | None, token: str | None) -> None:
    assert extract_bearer(header) == token


def test_secure_compare() -> None:
    assert secure_compare("a", "a") and not secure_compare("a", "b") and not secure_compare("a", "ab")


# ---- dependencies without a DB -----------------------------------------------------------------------------
def test_check_agent_permission_lets_users_through_and_blocks_agents_without_the_bit() -> None:
    agent = AgentAuthContext("c", "a", "bot", permissions=["task:read"])
    check_agent_permission(agent, "task:read")
    with pytest.raises(ApiError) as e:
        check_agent_permission(agent, "task:write")
    assert e.value.status == 403 and e.value.message == "Missing permission: task:write"
    check_agent_permission(UserAuthContext("c", "u"), "task:admin")
    check_agent_permission(SuperAdminAuthContext("admin@example.test"), "task:admin")


# ---- DB-backed ----------------------------------------------------------------------------------------------
async def _seed(s: AsyncSession, *, roles: list[str] | None = None) -> tuple[str, Agent, str]:
    company = Company(name="Acme", localAuthEnabled=True, oidcEnabled=False)
    s.add(company)
    await s.flush()
    agent = Agent(name="bot", companyUuid=company.uuid, roles=roles or ["developer"], permissions=[])
    s.add(agent)
    await s.flush()
    key, key_hash, prefix = generate_api_key()
    s.add(ApiKey(companyUuid=company.uuid, agentUuid=agent.uuid, keyHash=key_hash, keyPrefix=prefix))
    await s.flush()
    return company.uuid, agent, key


async def _key_row(s: AsyncSession, key: str) -> ApiKey:
    return (await s.execute(ApiKey.__table__.select().where(ApiKey.keyHash == hash_api_key(key)))).one()  # type: ignore[return-value]


@needs_db
async def test_valid_key_returns_agent_and_records_last_used(session_factory: async_sessionmaker[AsyncSession]) -> None:
    async with session_factory() as s, s.begin():
        _, agent, key = await _seed(s)
        r = await validate_api_key(s, key)
        assert r.valid and r.key and r.key.agent.uuid == agent.uuid
        assert (await _key_row(s, key)).lastUsed is not None


@needs_db
async def test_track_usage_false_does_not_write(session_factory: async_sessionmaker[AsyncSession]) -> None:
    async with session_factory() as s, s.begin():
        _, _, key = await _seed(s)
        assert (await validate_api_key(s, key, track_usage=False)).valid
        assert (await _key_row(s, key)).lastUsed is None


@needs_db
@pytest.mark.parametrize("case", ["format", "unknown", "revoked", "expired"])
async def test_rejections_use_legacy_messages(session_factory: async_sessionmaker[AsyncSession], case: str) -> None:
    expected = {
        "format": "Invalid API key format",
        "unknown": "API key not found",
        "revoked": "API key has been revoked",
        "expired": "API key has expired",
    }[case]
    async with session_factory() as s, s.begin():
        _, _, key = await _seed(s)
        if case == "revoked":
            await s.execute(update(ApiKey).values(revokedAt=utcnow_ms()))
        if case == "expired":
            await s.execute(update(ApiKey).values(expiresAt=utcnow_ms() - timedelta(seconds=5)))
        probe = {"format": "xyz_123", "unknown": "fnd_does-not-exist"}.get(case, key)
        r = await validate_api_key(s, probe)
        assert not r.valid and r.error == expected and r.key is None


@needs_db
async def test_future_expiry_is_still_valid(session_factory: async_sessionmaker[AsyncSession]) -> None:
    async with session_factory() as s, s.begin():
        _, _, key = await _seed(s)
        await s.execute(update(ApiKey).values(expiresAt=utcnow_ms() + timedelta(days=1)))
        r = await validate_api_key(s, key)
        assert r.valid and r.key and r.key.expires_at_ms and r.key.expires_at_ms > 0


@needs_db
@pytest.mark.parametrize(
    ("owner_kw", "company_kw", "eligible"),
    [
        ({"status": "active", "authType": "oidc"}, {}, True),
        ({"status": "suspended", "authType": "oidc"}, {}, False),
        ({"status": "active", "authType": "oidc", "deletedAt": utcnow_ms()}, {}, False),
        ({"status": "active", "authType": "local"}, {"localAuthEnabled": True, "oidcEnabled": False}, True),
        ({"status": "active", "authType": "local"}, {"localAuthEnabled": False}, False),
        ({"status": "active", "authType": "local"}, {"localAuthEnabled": True, "oidcEnabled": True}, False),
    ],
)
async def test_owner_eligibility(
    session_factory: async_sessionmaker[AsyncSession],
    owner_kw: dict[str, object],
    company_kw: dict[str, object],
    eligible: bool,
) -> None:
    async with session_factory() as s, s.begin():
        company = Company(name="Acme", localAuthEnabled=True, oidcEnabled=False)
        s.add(company)
        await s.flush()
        for k, v in company_kw.items():
            setattr(company, k, v)
        owner = User(companyUuid=company.uuid, oidcSub="sub-1", **owner_kw)
        s.add(owner)
        await s.flush()
        agent = Agent(name="bot", companyUuid=company.uuid, ownerUuid=owner.uuid)
        s.add(agent)
        await s.flush()
        key, h, p = generate_api_key()
        s.add(ApiKey(companyUuid=company.uuid, agentUuid=agent.uuid, keyHash=h, keyPrefix=p))
        await s.flush()
        r = await validate_api_key(s, key)
        assert r.valid is eligible
        if not eligible:
            assert r.error == "Agent owner is not eligible"


# ---- end-to-end through FastAPI dependencies ----------------------------------------------------------------
def _app(session_factory: async_sessionmaker[AsyncSession]) -> FastAPI:
    app = make_app()
    app.state.db = SimpleNamespace(sessions=session_factory)

    @app.get("/t/any")
    async def any_(auth: Annotated[AuthContext, Depends(require_auth)]) -> object:
        return success({"type": auth.type})

    @app.get("/t/user")
    async def user(_: Annotated[object, Depends(require_user)]) -> object:
        return success({})

    @app.get("/t/write", dependencies=[Depends(require_agent_permission("task:write"))])
    async def write() -> object:
        return success({"ok": True})

    @app.get("/t/admin", dependencies=[Depends(require_agent_permission("project:admin"))])
    async def admin() -> object:
        return success({"ok": True})

    return app


@needs_db
async def test_dependency_matrix(session_factory: async_sessionmaker[AsyncSession]) -> None:
    async with session_factory() as s, s.begin():
        _, _, key = await _seed(s, roles=["developer"])
    t = httpx.ASGITransport(app=_app(session_factory), raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=t, base_url="http://test") as c:
        h = {"Authorization": f"Bearer {key}"}
        anon = await c.get("/t/any")
        assert anon.status_code == 401
        assert anon.json()["error"] == {"code": "UNAUTHORIZED", "message": "Authentication required"}
        assert (await c.get("/t/any", headers={"Authorization": "Bearer fnd_bad"})).status_code == 401
        assert (await c.get("/t/any", headers={"Authorization": "Bearer not-a-key"})).status_code == 401
        ok = await c.get("/t/any", headers=h)
        assert ok.status_code == 200 and ok.json() == {"success": True, "data": {"type": "agent"}}
        assert (await c.get("/t/any", headers={"authorization": f"bearer {key}"})).status_code == 200
        u = await c.get("/t/user", headers=h)
        assert u.status_code == 403 and u.json()["error"]["message"] == "This operation requires user authentication"
        assert (await c.get("/t/write", headers=h)).status_code == 200  # developer has task:write
        miss = await c.get("/t/admin", headers=h)
        assert miss.status_code == 403 and miss.json()["error"]["message"] == "Missing permission: project:admin"
        assert (await c.get("/t/write")).status_code == 401
