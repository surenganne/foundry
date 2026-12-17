"""TenantRepository + session hooks. Pure tests run anywhere; DB tests need FOUNDRY_TEST_DATABASE_URL."""

import re
from datetime import datetime

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.schema import AcceptanceCriterion, Company, Project
from app.repositories.base import TenantRepository, clamp_pagination
from tests.conftest import ADMIN_URL

needs_db = pytest.mark.skipif(not ADMIN_URL, reason="FOUNDRY_TEST_DATABASE_URL not set")
UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")


@pytest.mark.parametrize(
    ("page", "size", "expected"),
    [(None, None, (1, 20)), (0, 1000, (1, 100)), (-5, 0, (1, 1)), (3, 50, (3, 50)), (2, 100, (2, 100))],
)
def test_pagination_matches_legacy_clamps(page: int | None, size: int | None, expected: tuple[int, int]) -> None:
    assert clamp_pagination(page, size) == expected


def test_models_without_companyuuid_are_refused() -> None:
    with pytest.raises(TypeError, match="tenant-scoped parent"):
        TenantRepository(None, "c1", AcceptanceCriterion)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        TenantRepository(None, "c1", Company)  # type: ignore[arg-type]


def test_empty_tenant_is_refused() -> None:
    with pytest.raises(ValueError, match="company_uuid"):
        TenantRepository(None, "", Project)  # type: ignore[arg-type]


async def _company(s: AsyncSession, name: str) -> str:
    c = Company(name=name)
    s.add(c)
    await s.flush()
    return c.uuid


async def _two_tenants(s: AsyncSession) -> tuple[TenantRepository[Project], TenantRepository[Project]]:
    a, b = [await _company(s, n) for n in ("Acme", "Globex")]
    return TenantRepository(s, a, Project), TenantRepository(s, b, Project)


@needs_db
async def test_hook_fills_uuid_and_timestamps(session_factory: async_sessionmaker[AsyncSession]) -> None:
    async with session_factory() as s, s.begin():
        repo_a, _ = await _two_tenants(s)
        p = await repo_a.add(name="P1")
        assert UUID_RE.match(p.uuid) and p.createdAt is not None and p.updatedAt is not None
        assert p.updatedAt.microsecond % 1000 == 0  # TIMESTAMP(3): millisecond precision


@needs_db
async def test_updatedat_bumped_on_change_untouched_otherwise_explicit_respected(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as s, s.begin():
        repo_a, _ = await _two_tenants(s)
        p = await repo_a.add(name="P")
        p.updatedAt = datetime(2000, 1, 1)  # pretend it was written long ago
        await s.flush()
        await s.flush()  # nothing changed => untouched
        assert p.updatedAt == datetime(2000, 1, 1)
        await repo_a.update(p, name="renamed")  # real change, no explicit updatedAt => bumped
        assert p.updatedAt > datetime(2000, 1, 1)
        explicit = datetime(2030, 1, 2, 3, 4, 5)
        await repo_a.update(p, name="again", updatedAt=explicit)
        assert p.updatedAt == explicit


@needs_db
async def test_tenant_isolation_get_list_update_delete(session_factory: async_sessionmaker[AsyncSession]) -> None:
    async with session_factory() as s, s.begin():
        repo_a, repo_b = await _two_tenants(s)
        pa = await repo_a.add(name="A-only")
        pb = await repo_b.add(name="B-only")

        assert await repo_a.get(pa.uuid) is not None
        assert await repo_a.get(pb.uuid) is None  # cross-tenant => None => 404, never 403
        assert await repo_a.get("not-a-uuid") is None

        items_a, total_a = await repo_a.list()
        assert [p.name for p in items_a] == ["A-only"] and total_a == 1

        with pytest.raises(PermissionError):
            await repo_a.update(pb, name="hijack")
        with pytest.raises(PermissionError):
            await repo_a.delete(pb)

        await repo_a.delete(pa)
        assert await repo_a.get(pa.uuid) is None
        assert await repo_b.get(pb.uuid) is not None  # untouched


@needs_db
async def test_payload_cannot_override_tenant(session_factory: async_sessionmaker[AsyncSession]) -> None:
    async with session_factory() as s, s.begin():
        repo_a, repo_b = await _two_tenants(s)
        p = await repo_a.add(name="sneaky", companyUuid=repo_b.company_uuid)
        assert p.companyUuid == repo_a.company_uuid
        await repo_a.update(p, companyUuid=repo_b.company_uuid)
        assert p.companyUuid == repo_a.company_uuid


@needs_db
async def test_list_paginates_with_total_and_clamps(session_factory: async_sessionmaker[AsyncSession]) -> None:
    async with session_factory() as s, s.begin():
        repo_a, _ = await _two_tenants(s)
        for i in range(25):
            await repo_a.add(name=f"p{i:02d}")
        page1, total = await repo_a.list(order_by=[Project.name])
        assert total == 25 and len(page1) == 20 and page1[0].name == "p00"
        page2, _ = await repo_a.list(page=2, order_by=[Project.name])
        assert [p.name for p in page2] == [f"p{i:02d}" for i in range(20, 25)]
        everything, _ = await repo_a.list(page=0, page_size=1000, order_by=[Project.name])
        assert len(everything) == 25  # pageSize clamped to 100, page to 1
        filtered, ftotal = await repo_a.list(Project.name == "p03")
        assert ftotal == 1 and filtered[0].name == "p03"
