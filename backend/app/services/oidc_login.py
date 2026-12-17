"""OIDC / default-auth account provisioning and login-path discovery.
Port of findOrCreateUserByOidc + findOrCreateDefaultUser (src/services/user.service.ts) and
getCandidateCompaniesForEmail (src/services/company.service.ts).

SECURITY DEVIATION from legacy (plan §16.3, finding S-1): legacy re-pointed an EXISTING user's `oidcSub` to whatever
subject the caller named whenever the e-mail matched. Combined with an unauthenticated callback that is an account
takeover (name the victim's e-mail with your own `sub`, then sign in at the IdP as yourself). Here an existing user is
only re-linked while still carrying a default-auth placeholder subject (`default_<email>`, the one legitimate
migration path); any other subject mismatch is refused with the same opaque 401 as every other rejection.
"""

from dataclasses import dataclass

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError
from app.core.response import ErrorCode
from app.models.schema import Company, User

DEFAULT_SUB_PREFIX = "default_"


def _invalid() -> ApiError:
    return ApiError(ErrorCode.UNAUTHORIZED, "Invalid credentials", 401)


def _reject_managed(user: User | None) -> None:
    if user is not None and (user.authType == "local" or user.deletedAt is not None or user.status != "active"):
        raise _invalid()


async def _sync_name(session: AsyncSession, user: User, name: str | None) -> User:
    if name is not None:
        await session.execute(
            update(User)
            .where(User.id == user.id, User.companyUuid == user.companyUuid, User.nameCustomized.is_(False))
            .values(name=name)
        )
        await session.refresh(user)
    return user


async def find_or_create_user_by_oidc(
    session: AsyncSession, company_uuid: str, sub: str, email: str, name: str | None
) -> User:
    company = (await session.execute(select(Company).where(Company.uuid == company_uuid))).scalar_one_or_none()
    if company is None or company.localAuthEnabled:
        raise _invalid()
    by_sub = (
        await session.execute(select(User).where(User.companyUuid == company_uuid, User.oidcSub == sub))
    ).scalar_one_or_none()
    if by_sub is not None:
        _reject_managed(by_sub)
        if by_sub.email != email:
            by_sub.email = email
        return await _sync_name(session, by_sub, name)
    by_email = (
        await session.execute(select(User).where(User.companyUuid == company_uuid, User.email == email).limit(1))
    ).scalar_one_or_none()
    if by_email is not None:
        _reject_managed(by_email)
        if not by_email.oidcSub.startswith(DEFAULT_SUB_PREFIX):
            raise _invalid()
        by_email.oidcSub = sub
        return await _sync_name(session, by_email, name)
    user = User(email=email, name=name, oidcSub=sub, companyUuid=company_uuid)
    try:
        async with session.begin_nested():
            session.add(user)
    except IntegrityError:
        # concurrent first login for the same subject: the winner's row is the account
        raced = (
            await session.execute(select(User).where(User.companyUuid == company_uuid, User.oidcSub == sub))
        ).scalar_one_or_none()
        if raced is None:
            raise
        _reject_managed(raced)
        return raced
    await session.refresh(user)
    return user


async def find_or_create_default_user(session: AsyncSession, email: str) -> tuple[User, Company]:
    domain = email.split("@")[1].lower() if "@" in email else ""
    if not domain:
        raise ValueError("Invalid email: no domain")
    by_domain_q = select(Company).where(Company.emailDomains.contains([domain])).order_by(Company.id).limit(1)
    company = (await session.execute(by_domain_q)).scalar_one_or_none()
    if company is not None and company.localAuthEnabled:
        raise _invalid()
    if company is None:
        company = Company(name=domain, emailDomains=[domain], oidcEnabled=False)
        session.add(company)
        await session.flush()
    sub = f"{DEFAULT_SUB_PREFIX}{email.lower()}"
    existing = (
        await session.execute(
            select(User)
            .where(User.companyUuid == company.uuid, (func.lower(User.email) == email.lower()) | (User.oidcSub == sub))
            .limit(1)
        )
    ).scalar_one_or_none()
    _reject_managed(existing)
    user = (
        await session.execute(select(User).where(User.companyUuid == company.uuid, User.oidcSub == sub))
    ).scalar_one_or_none()
    if user is None:
        user = User(email=email, name=email.split("@")[0], oidcSub=sub, companyUuid=company.uuid)
        session.add(user)
        await session.flush()
    elif user.email != email:
        user.email = email
    return user, company


@dataclass(frozen=True)
class CandidateCompany:
    uuid: str
    name: str
    oidcIssuer: str
    oidcClientId: str


async def candidate_companies_for_email(session: AsyncSession, email: str) -> list[CandidateCompany]:
    """OIDC-ready companies reachable by e-mail domain, or because a user with that e-mail already exists there."""
    normalized = email.strip().lower()
    if "@" not in normalized:
        return []
    domain = normalized.split("@")[1]
    ready = (
        Company.oidcEnabled.is_(True),
        Company.oidcIssuer.is_not(None),
        Company.oidcClientId.is_not(None),
    )
    by_domain = (
        await session.execute(select(Company).where(Company.emailDomains.contains([domain]), *ready))
    ).scalars()
    user_company_uuids = set(
        (await session.execute(select(User.companyUuid).where(User.email == normalized))).scalars().all()
    )
    by_user: list[Company] = []
    if user_company_uuids:
        by_user = list(
            (await session.execute(select(Company).where(Company.uuid.in_(user_company_uuids), *ready))).scalars()
        )
    merged: dict[str, CandidateCompany] = {}
    for c in [*by_domain, *by_user]:
        if c.oidcIssuer and c.oidcClientId and c.uuid not in merged:
            merged[c.uuid] = CandidateCompany(c.uuid, c.name, c.oidcIssuer, c.oidcClientId)
    # shortcut: JS localeCompare (ICU) is approximated by casefold order; differs only for accents/punctuation.
    return sorted(merged.values(), key=lambda c: (c.name.casefold(), c.name))
