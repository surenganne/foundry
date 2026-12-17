"""Local (username/email + password) accounts: login verification and credential-link acceptance.

Port of the login/accept parts of src/services/local-user.service.ts. Security properties kept:
  * constant-work login: bcrypt is always run (against a dummy hash for missing/ineligible users) so response time does
    not reveal whether an account exists;
  * only a valid, current, unexpired, unused credential link may trigger bcrypt work on accept; the company row lock is
    held through hashing and consumption so a stale link cannot be replayed;
  * every failure on accept is the same opaque 400 "Invalid or expired credential link";
  * passwords are validated as >= 8 characters and <= 72 UTF-8 bytes (bcrypt's hard limit) and never logged.
"""

import asyncio
import hashlib
import re
from dataclasses import dataclass
from typing import Any

import bcrypt
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError
from app.core.events import publish_account_access_changed
from app.core.request import js_trim
from app.core.response import ErrorCode
from app.models.hooks import utcnow_ms
from app.models.schema import Company, LocalUserAudit, User, UserCredentialToken

LOCAL_PASSWORD_WORK_FACTOR = 12
_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{43}$")
_dummy_hash: str | None = None


def _bad_request(message: str) -> ApiError:
    return ApiError(ErrorCode.BAD_REQUEST, message, 400)


def _invalid_link() -> ApiError:
    return _bad_request("Invalid or expired credential link")


def normalize_local_identifier(value: str) -> str:
    return js_trim(value).lower()


def validate_local_password(value: Any) -> str:
    if not isinstance(value, str) or len(value) < 8 or len(value.encode("utf-8")) > 72:
        # JS `[...value].length` counts code points == Python len(str).
        raise _bad_request("Password must contain at least 8 characters and at most 72 UTF-8 bytes")
    return value


async def _hash(password: str) -> str:
    salt = bcrypt.gensalt(LOCAL_PASSWORD_WORK_FACTOR)
    return (await asyncio.to_thread(bcrypt.hashpw, password.encode(), salt)).decode()


async def _check(password: str, hashed: str) -> bool:
    try:
        return await asyncio.to_thread(bcrypt.checkpw, password.encode(), hashed.encode())
    except ValueError:
        return False


@dataclass(frozen=True)
class LocalAccount:
    uuid: str
    company_uuid: str
    email: str
    name: str | None
    workspace_admin: bool
    session_version: int


async def verify_local_login_credentials(
    session: AsyncSession, company_uuid: str, identifier: str, password: str
) -> LocalAccount | None:
    global _dummy_hash
    try:
        validate_local_password(password)
        valid_password = True
    except ApiError:
        valid_password = False
    normalized = normalize_local_identifier(identifier) if isinstance(identifier, str) else ""
    user: User | None = None
    if len(normalized) <= 254 and valid_password:
        lookup = User.localEmail == normalized if "@" in normalized else User.username == normalized
        user = (
            await session.execute(
                select(User)
                .join(Company, Company.uuid == User.companyUuid)
                .where(
                    User.companyUuid == company_uuid,
                    User.authType == "local",
                    lookup,
                    Company.localAuthEnabled.is_(True),
                    Company.oidcEnabled.is_(False),
                )
                .limit(1)
            )
        ).scalar_one_or_none()
    eligible = user is not None and user.status == "active" and user.deletedAt is None and bool(user.passwordHash)
    if eligible and user is not None and user.passwordHash:
        comparison = user.passwordHash
    else:
        if _dummy_hash is None:
            _dummy_hash = await _hash("local-dummy-password")
        comparison = _dummy_hash
    matches = await _check(password if valid_password else "invalid-password", comparison)
    if not eligible or not matches or user is None:
        return None
    return LocalAccount(
        uuid=user.uuid,
        company_uuid=user.companyUuid,
        email=user.localEmail or user.email or "",
        name=user.name,
        workspace_admin=bool(user.workspaceAdmin),
        session_version=user.sessionVersion,
    )


async def accept_local_credential(session: AsyncSession, body: Any) -> None:
    """Consume an invite/reset link and set the password. Commits before returning (events fire only after commit)."""
    if (
        not isinstance(body, dict)
        or not set(body) <= {"token", "password"}
        or not isinstance(body.get("token"), str)
        or not _TOKEN_RE.match(body["token"])
    ):
        raise _invalid_link()
    password = validate_local_password(body.get("password"))
    token_hash = hashlib.sha256(body["token"].encode()).hexdigest()

    hint = (
        await session.execute(select(UserCredentialToken).where(UserCredentialToken.tokenHash == token_hash))
    ).scalar_one_or_none()
    if hint is None:
        raise _invalid_link()
    company = (
        await session.execute(select(Company).where(Company.uuid == hint.companyUuid).with_for_update())
    ).scalar_one_or_none()
    if company is None or not company.localAuthEnabled or company.oidcEnabled:
        raise _invalid_link()
    # Re-read after acquiring the lock: another acceptance/edit may have committed.
    await session.refresh(hint)
    now = utcnow_ms()
    token = hint
    if token.usedAt is not None or token.expiresAt <= now or token.purpose not in ("invite", "reset"):
        raise _invalid_link()
    user = (
        await session.execute(
            select(User).where(
                User.uuid == token.userUuid, User.companyUuid == token.companyUuid, User.authType == "local"
            )
        )
    ).scalar_one_or_none()
    if user is None or user.deletedAt is not None or user.sessionVersion != token.sessionVersion:
        raise _invalid_link()
    if token.purpose == "invite":
        if user.status != "invited" or user.passwordHash:
            raise _invalid_link()
    elif user.status != "active" or not user.passwordHash:
        raise _invalid_link()
    password_hash = await _hash(password)  # expensive work only for a valid, current credential
    consumed = await session.execute(
        update(UserCredentialToken)
        .where(
            UserCredentialToken.uuid == token.uuid,
            UserCredentialToken.tokenHash == token_hash,
            UserCredentialToken.companyUuid == user.companyUuid,
            UserCredentialToken.userUuid == user.uuid,
            UserCredentialToken.sessionVersion == user.sessionVersion,
            UserCredentialToken.usedAt.is_(None),
            UserCredentialToken.expiresAt > now,
        )
        .values(usedAt=now)
    )
    if consumed.rowcount != 1:  # type: ignore[attr-defined]
        raise _invalid_link()
    user.passwordHash = password_hash
    user.status = "active"
    user.sessionVersion = user.sessionVersion + 1  # revokes every live session of this account
    await session.execute(
        delete(UserCredentialToken).where(
            UserCredentialToken.companyUuid == user.companyUuid,
            UserCredentialToken.userUuid == user.uuid,
            UserCredentialToken.uuid != token.uuid,
        )
    )
    # Owner API keys are retained on password reset; owner state is re-checked on every key authentication.
    session.add(
        LocalUserAudit(
            companyUuid=user.companyUuid,
            actorType="user",
            actorUuid=user.uuid,
            targetUuid=user.uuid,
            action=f"local_{token.purpose}_accepted",
        )
    )
    company_uuid, user_uuid = user.companyUuid, user.uuid
    await session.commit()
    publish_account_access_changed(company_uuid, user_uuid=user_uuid)
