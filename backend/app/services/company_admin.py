"""Company administration (Super Admin). Port of src/services/company.service.ts.

SECURITY/PRIVACY DEVIATION (plan §17, finding S-6): legacy `deleteCompany` removed rows from only 12 tables and
silently left the rest of a deleted tenant's data (notifications, mentions, sessions, transcripts, memberships,
elaboration rounds ... 18 tenant tables plus 7 child tables) in the database. The schema has no foreign keys, so
nothing cascades. Here erasure is derived from the schema itself: every table carrying `companyUuid`, plus the child
tables below via their parent, and a test fails if a new table is added that is in neither group.
"""

from dataclasses import dataclass
from typing import Any

from sqlalchemy import Table, delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError
from app.core.response import ErrorCode
from app.models.schema import (
    Agent,
    AgentSession,
    AgentTeam,
    Base,
    Company,
    DaemonSession,
    ElaborationRound,
    Project,
    Task,
    User,
)

LOCKED_ERROR = "Local workspaces cannot be converted to OIDC"


@dataclass(frozen=True)
class CompanyRow:
    company: Company
    user_count: int
    agent_count: int
    project_count: int


async def list_companies(session: AsyncSession, skip: int, take: int) -> tuple[list[CompanyRow], int]:
    users = select(func.count()).select_from(User).where(User.companyUuid == Company.uuid).scalar_subquery()
    agents = select(func.count()).select_from(Agent).where(Agent.companyUuid == Company.uuid).scalar_subquery()
    rows = (
        await session.execute(
            select(Company, users, agents)
            .order_by(Company.createdAt.desc(), Company.id.desc())
            .offset(skip)
            .limit(take)
        )
    ).all()
    total = (await session.execute(select(func.count()).select_from(Company))).scalar_one()
    return [CompanyRow(c, int(u), int(a), 0) for c, u, a in rows], int(total)


async def get_company(session: AsyncSession, uuid: str) -> CompanyRow | None:
    company = (await session.execute(select(Company).where(Company.uuid == uuid))).scalar_one_or_none()
    if company is None:
        return None

    async def count(model: Any) -> int:
        return int(
            (
                await session.execute(select(func.count()).select_from(model).where(model.companyUuid == uuid))
            ).scalar_one()
        )

    return CompanyRow(company, await count(User), await count(Agent), await count(Project))


async def create_company(
    session: AsyncSession, name: str, email_domains: list[str], issuer: str | None, client_id: str | None
) -> Company:
    company = Company(
        name=name,
        emailDomains=[d.lower() for d in email_domains],
        oidcIssuer=issuer or None,
        oidcClientId=client_id or None,
        oidcEnabled=bool(issuer and client_id),
    )
    session.add(company)
    await session.flush()
    await session.refresh(company)
    return company


async def update_company(session: AsyncSession, uuid: str, changes: dict[str, Any]) -> Company:
    """Row-locked read-check-write, like the legacy transaction (serialises with account lifecycle operations)."""
    company = (
        await session.execute(select(Company).where(Company.uuid == uuid).with_for_update())
    ).scalar_one_or_none()
    if company is None:
        raise ApiError(ErrorCode.NOT_FOUND, "Company not found", 404)
    oidc_keys = {"oidcEnabled", "oidcIssuer", "oidcClientId", "emailDomains"}
    if company.localAuthEnabled and oidc_keys & changes.keys():
        raise ApiError(ErrorCode.BAD_REQUEST, LOCKED_ERROR, 400)
    if "emailDomains" in changes:
        changes = {**changes, "emailDomains": [d.lower() for d in changes["emailDomains"]]}
    for key, value in changes.items():
        setattr(company, key, value)
    await session.flush()
    await session.refresh(company)
    return company


# Child tables have no `companyUuid`; each is erased through its parent. (table, [(column, parent model)]) - a row
# goes if ANY listed column points into the company's parents.
def _child_rules() -> dict[str, list[tuple[str, Any]]]:
    return {
        "AcceptanceCriterion": [("taskUuid", Task)],
        "TaskDependency": [("taskUuid", Task), ("dependsOnUuid", Task)],
        "AgentTeamMember": [("teamUuid", AgentTeam)],
        "ElaborationQuestion": [("roundUuid", ElaborationRound)],
        "SessionTaskCheckin": [("sessionUuid", AgentSession), ("taskUuid", Task)],
        "DaemonSessionTurn": [("sessionUuid", DaemonSession)],
    }


def tenant_scoped_tables() -> list[Table]:
    return [t for t in Base.metadata.sorted_tables if "companyUuid" in t.c and t.name != "Company"]


def unscoped_child_tables() -> set[str]:
    return {t.name for t in Base.metadata.sorted_tables if "companyUuid" not in t.c and t.name != "Company"}


def covered_child_tables() -> set[str]:
    return {*_child_rules(), "DaemonTranscriptMessage"}


async def delete_company(session: AsyncSession, uuid: str) -> None:
    """Erase a tenant completely, inside the caller's transaction, under the same row lock the account flows use."""
    locked = (
        await session.execute(select(Company.uuid).where(Company.uuid == uuid).with_for_update())
    ).scalar_one_or_none()
    if locked is None:
        raise ApiError(ErrorCode.NOT_FOUND, "Company not found", 404)
    tables = {t.name: t for t in Base.metadata.sorted_tables}

    def own(model: Any) -> Any:
        return select(model.uuid).where(model.companyUuid == uuid)

    # grandchildren first: transcript messages hang off turns, which hang off the tenant's daemon sessions
    turns = tables["DaemonSessionTurn"]
    tm = tables["DaemonTranscriptMessage"]
    await session.execute(
        delete(tm).where(tm.c.turnUuid.in_(select(turns.c.uuid).where(turns.c.sessionUuid.in_(own(DaemonSession)))))
    )
    for name, rules in _child_rules().items():
        t = tables[name]
        await session.execute(delete(t).where(or_(*(t.c[col].in_(own(parent)) for col, parent in rules))))
    for t in tenant_scoped_tables():
        await session.execute(delete(t).where(t.c.companyUuid == uuid))
    await session.execute(delete(Company).where(Company.uuid == uuid))
