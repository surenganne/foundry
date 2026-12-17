"""Tenant-scoped repository base.

Every query is filtered by `companyUuid` (legacy "multi-tenancy" rule). Cross-tenant access yields None / empty
results, which routes turn into 404 — never 403 (pinned by the legacy goldens).

Child tables without a `companyUuid` column (AcceptanceCriterion, TaskDependency, …) are deliberately rejected here:
they must be reached through their tenant-scoped parent, in an explicit repository that says so.
"""

from collections.abc import Sequence
from typing import Any

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Base

DEFAULT_PAGE_SIZE = 20
MAX_PAGE_SIZE = 100


def clamp_pagination(page: int | None, page_size: int | None) -> tuple[int, int]:
    """Legacy rule: page >= 1, pageSize clamped to 1..100, default 20 (page=0 and pageSize=1000 are clamped)."""
    p = max(1, page if page is not None else 1)
    s = min(MAX_PAGE_SIZE, max(1, page_size if page_size is not None else DEFAULT_PAGE_SIZE))
    return p, s


class TenantRepository[M: Base]:
    model: type[M]

    def __init__(self, session: AsyncSession, company_uuid: str, model: type[M]) -> None:
        if not hasattr(model, "companyUuid"):
            raise TypeError(f"{model.__name__} has no companyUuid; reach it through its tenant-scoped parent")
        if not company_uuid:
            raise ValueError("company_uuid is required")
        self.session, self.company_uuid, self.model = session, company_uuid, model

    def _scoped(self) -> Any:
        return select(self.model).where(self.model.companyUuid == self.company_uuid)  # type: ignore[attr-defined]

    async def get(self, uuid: str) -> M | None:
        # A non-UUID id simply matches nothing => None => 404 (legacy behaviour).
        row = await self.session.execute(self._scoped().where(self.model.uuid == uuid))  # type: ignore[attr-defined]
        return row.scalar_one_or_none()

    async def list(
        self,
        *where: ColumnElement[bool],
        page: int | None = None,
        page_size: int | None = None,
        order_by: Sequence[Any] = (),
    ) -> tuple[list[M], int]:
        p, s = clamp_pagination(page, page_size)
        base = self._scoped().where(*where)
        total = (await self.session.execute(select(func.count()).select_from(base.subquery()))).scalar_one()
        rows = await self.session.execute(base.order_by(*order_by).offset((p - 1) * s).limit(s))
        return list(rows.scalars()), total

    async def add(self, **values: Any) -> M:
        # companyUuid always comes from the authenticated context, never from the payload.
        values.pop("companyUuid", None)
        obj = self.model(**values, companyUuid=self.company_uuid)
        self.session.add(obj)
        await self.session.flush()
        return obj

    async def update(self, obj: M, **values: Any) -> M:
        self._own(obj)
        values.pop("companyUuid", None)
        for k, v in values.items():
            setattr(obj, k, v)
        await self.session.flush()
        return obj

    async def delete(self, obj: M) -> None:
        self._own(obj)
        await self.session.delete(obj)
        await self.session.flush()

    def _own(self, obj: M) -> None:
        if obj.companyUuid != self.company_uuid:  # type: ignore[attr-defined]
            raise PermissionError("object belongs to another tenant")
