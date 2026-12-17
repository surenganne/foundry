"""Local-account administration. Port of the management half of src/services/local-user.service.ts.

Security properties kept from the legacy service:
  * every mutation runs under a row lock on the Company, so invitations, edits, removals and credential acceptance
    serialise and a stale link or a racing "demote the other admin" cannot slip through;
  * the acting user is re-verified inside that lock (active, local, has a password, Workspace Admin);
  * the last effective Workspace Admin can never be demoted, disabled or removed;
  * credential links carry 32 random bytes; only their SHA-256 is stored; issuing one deletes every older link;
  * every edit bumps `sessionVersion` (revokes live sessions and stale links) and writes a `LocalUserAudit` row;
  * removal releases the login identifiers but keeps the row (tombstone), so history keeps pointing at that UUID;
  * the plaintext token appears only in the one response that issues it (never logged, never stored).
Deliberate difference: unique violations are detected inside a SAVEPOINT so the whole request can still answer 409.
"""

import hashlib
import re
import secrets
import uuid as uuidlib
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.context import AuthContext, SuperAdminAuthContext, UserAuthContext
from app.core.errors import ApiError
from app.core.events import publish_account_access_changed
from app.core.request import is_safe_integer, js_len, js_trim
from app.core.response import ErrorCode, to_iso
from app.models.hooks import utcnow_ms
from app.models.schema import Company, LocalUserAudit, User, UserCredentialToken

CREDENTIAL_LINK_TTL = timedelta(hours=24)

_USERNAME_RE = re.compile(r"[a-z0-9][a-z0-9._-]{2,63}", re.ASCII)
# zod 4 `z.string().email()`; length is checked first so the nested quantifier stays bounded.
_EMAIL_RE = re.compile(
    r"(?:[A-Za-z0-9_'+\-]+\.)*[A-Za-z0-9_'+\-]*[A-Za-z0-9_+-]@(?:[A-Za-z0-9][A-Za-z0-9\-]*\.)+[A-Za-z]{2,}", re.ASCII
)
_BOOTSTRAP_ACTIONS = ("local_workspace_bootstrapped", "local_initial_admin_replaced")
_REVOKED_ACTION = "local_initial_admin_revoked"


def _invalid(message: str) -> ApiError:
    return ApiError(ErrorCode.BAD_REQUEST, message, 400)


def _forbidden() -> ApiError:
    return ApiError(ErrorCode.FORBIDDEN, "Active local Workspace Admin required", 403)


def _bootstrap_conflict() -> ApiError:
    return ApiError(ErrorCode.CONFLICT, "Initial admin setup has changed or is no longer manageable", 409)


# ---- input parsing (hand-rolled zod equivalents; every shape failure is the same generic 400) ---------------------
def _bad_input() -> ApiError:
    return _invalid("Invalid account input")


def _strict(body: Any, allowed: set[str]) -> dict[str, Any]:
    if not isinstance(body, dict) or not set(body) <= allowed:
        raise _bad_input()
    return body


def _trimmed(value: Any, *, required: bool) -> str:
    """zod `z.string().trim().max(200)` (+ `.min(1)` when required). Length is UTF-16 code units like JS."""
    if not isinstance(value, str):
        raise _bad_input()
    s = js_trim(value)
    if js_len(s) > 200 or (required and s == ""):
        raise _bad_input()
    return s


def normalize_local_username(value: Any) -> str:
    if not isinstance(value, str):
        raise _invalid("Username is required")
    username = js_trim(value).lower()
    if _USERNAME_RE.fullmatch(username) is None:
        raise _invalid("Username must be 3-64 ASCII letters, numbers, dots, underscores or hyphens, without @")
    return username


def normalize_local_email(value: Any) -> str:
    if not isinstance(value, str):
        raise _invalid("Email is required")
    email = js_trim(value).lower()
    if js_len(email) > 254 or _EMAIL_RE.fullmatch(email) is None:
        raise _invalid("Valid email is required")
    return email


@dataclass(frozen=True)
class NewUser:
    username: str
    email: str
    name: str | None
    workspace_admin: bool


def _require_identity_keys(body: dict[str, Any]) -> None:
    """zod 4 `z.unknown()` still requires the key to be present (null passes, then normalisation rejects it)."""
    if "username" not in body or "email" not in body:
        raise _bad_input()


def _optional_name(body: dict[str, Any]) -> str | None:
    if "name" not in body:
        return None
    return _trimmed(body["name"], required=False) or None  # "" -> undefined, like the legacy transform


def parse_initial_admin(value: Any) -> dict[str, Any]:
    """`initialAdminSchema`: strict {username, email, name?}; returns the raw (still un-normalised) fields."""
    body = _strict(value, {"username", "email", "name"})
    _require_identity_keys(body)
    _optional_name(body)  # validate only; create_input trims again
    return body


def create_input(value: Any, *, workspace_admin: bool | None = None) -> NewUser:
    body = _strict(value, {"username", "email", "name", "workspaceAdmin"})
    _require_identity_keys(body)
    name = _optional_name(body)
    flag = body.get("workspaceAdmin")
    if "workspaceAdmin" in body and not isinstance(flag, bool):
        raise _bad_input()
    admin = workspace_admin if workspace_admin is not None else bool(flag)
    return NewUser(
        normalize_local_username(body.get("username")), normalize_local_email(body.get("email")), name, admin
    )


@dataclass(frozen=True)
class UserPatch:
    username: str | None
    email: str | None
    name: str | None
    workspace_admin: bool | None
    status: str | None


def parse_update(value: Any) -> UserPatch:
    body = _strict(value, {"username", "email", "name", "workspaceAdmin", "status"})
    if not body:
        raise _bad_input()
    for key in ("username", "email"):
        if key in body and not isinstance(body[key], str):
            raise _bad_input()
    name = _trimmed(body["name"], required=True) if "name" in body else None
    if "workspaceAdmin" in body and not isinstance(body["workspaceAdmin"], bool):
        raise _bad_input()
    if "status" in body and body["status"] not in ("active", "disabled"):
        raise _bad_input()
    return UserPatch(
        normalize_local_username(body["username"]) if "username" in body else None,
        normalize_local_email(body["email"]) if "email" in body else None,
        name,
        body.get("workspaceAdmin"),
        body.get("status"),
    )


def check_pagination(page: float, page_size: float) -> tuple[int, int]:
    if not (is_safe_integer(page) and page >= 1 and is_safe_integer(page_size) and 1 <= page_size <= 100):
        raise _invalid("Invalid pagination")
    p, ps = int(page), int(page_size)
    if not is_safe_integer((p - 1) * ps):
        raise _invalid("Invalid pagination")
    return p, ps


# ---- shared helpers ---------------------------------------------------------------------------------------------
def public_local_user(user: User) -> dict[str, Any]:
    return {
        "uuid": user.uuid,
        "companyUuid": user.companyUuid,
        "username": user.username if user.username is not None else "",
        "email": user.localEmail if user.localEmail is not None else (user.email or ""),
        "name": user.name,
        "workspaceAdmin": user.workspaceAdmin,
        "status": user.status,
        "createdAt": to_iso(user.createdAt),
    }


async def _lock_company(session: AsyncSession, company_uuid: str) -> Company:
    # READ COMMITTED + row lock; populate_existing so a row the auth step already loaded is re-read after the lock.
    company = (
        await session.execute(
            select(Company)
            .where(Company.uuid == company_uuid)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if company is None or not company.localAuthEnabled or company.oidcEnabled:
        raise _forbidden()
    return company


async def _require_admin(session: AsyncSession, auth: UserAuthContext) -> User:
    actor = (
        await session.execute(
            select(User)
            .where(User.uuid == auth.actor_uuid, User.companyUuid == auth.company_uuid)
            .limit(1)
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if (
        actor is None
        or actor.authType != "local"
        or actor.status != "active"
        or actor.deletedAt is not None
        or not actor.passwordHash
        or not actor.workspaceAdmin
    ):
        raise _forbidden()
    return actor


async def _managed[T](
    session: AsyncSession,
    auth: AuthContext,
    fn: Callable[[UserAuthContext], Awaitable[T]],
    changed_user_uuid: str | None = None,
) -> T:
    if not isinstance(auth, UserAuthContext):
        raise _forbidden()
    await _lock_company(session, auth.company_uuid)
    await _require_admin(session, auth)
    result = await fn(auth)
    await session.commit()  # events must only fire for committed changes
    if changed_user_uuid:
        publish_account_access_changed(auth.company_uuid, user_uuid=changed_user_uuid)
    return result


async def _target_user(session: AsyncSession, company_uuid: str, user_uuid: str) -> User:
    user = (
        await session.execute(
            select(User)
            .where(
                User.companyUuid == company_uuid,
                User.uuid == user_uuid,
                User.authType == "local",
                User.deletedAt.is_(None),
                User.status != "deleted",
            )
            .limit(1)
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if user is None:
        raise ApiError(ErrorCode.NOT_FOUND, "Local user not found", 404)
    return user


def _audit(
    session: AsyncSession, company_uuid: str, actor_type: str, actor_uuid: str, target: str, action: str
) -> None:
    session.add(
        LocalUserAudit(
            companyUuid=company_uuid, actorType=actor_type, actorUuid=actor_uuid, targetUuid=target, action=action
        )
    )


async def _issue_token(session: AsyncSession, user: User, purpose: str) -> dict[str, str]:
    await _delete_tokens(session, user.companyUuid, user.uuid)
    token = secrets.token_urlsafe(32)  # 32 random bytes -> 43 base64url characters, exactly what accept expects
    expires_at = utcnow_ms() + CREDENTIAL_LINK_TTL
    session.add(
        UserCredentialToken(
            companyUuid=user.companyUuid,
            userUuid=user.uuid,
            tokenHash=hashlib.sha256(token.encode()).hexdigest(),
            purpose=purpose,
            sessionVersion=user.sessionVersion,
            expiresAt=expires_at,
        )
    )
    await session.flush()
    return {"url": f"/login/local/accept?token={token}", "expiresAt": to_iso(expires_at), "purpose": purpose}


async def _delete_tokens(session: AsyncSession, company_uuid: str, user_uuid: str) -> None:
    await session.execute(
        delete(UserCredentialToken).where(
            UserCredentialToken.companyUuid == company_uuid, UserCredentialToken.userUuid == user_uuid
        )
    )


async def _flush_unique(session: AsyncSession) -> None:
    """Flush inside a savepoint; a duplicate username/email becomes the legacy 409."""
    try:
        async with session.begin_nested():
            await session.flush()
    except IntegrityError as exc:
        orig = exc.orig
        sqlstate = getattr(orig, "sqlstate", None) or getattr(getattr(orig, "__cause__", None), "sqlstate", None)
        if sqlstate == "23505":
            raise ApiError(ErrorCode.CONFLICT, "Username or email already exists in this workspace", 409) from exc
        raise


async def _insert_invited_user(session: AsyncSession, company_uuid: str, new: NewUser) -> User:
    user = User(
        companyUuid=company_uuid,
        oidcSub=f"local_{uuidlib.uuid4()}",
        authType="local",
        username=new.username,
        email=new.email,
        localEmail=new.email,
        name=new.name,
        workspaceAdmin=new.workspace_admin,
        status="invited",
    )
    session.add(user)
    await _flush_unique(session)
    await session.refresh(user)
    return user


def _tombstone(user: User) -> None:
    """Release login identifiers, not identity: history and ownership stay on this UUID."""
    user.status = "deleted"
    user.deletedAt = utcnow_ms()
    user.username = None
    user.localEmail = None
    user.passwordHash = None
    user.workspaceAdmin = False
    user.sessionVersion = user.sessionVersion + 1


# ---- Super Admin: bootstrap + initial-admin recovery ------------------------------------------------------------
async def bootstrap_local_company(session: AsyncSession, auth: SuperAdminAuthContext, body: Any) -> dict[str, Any]:
    parsed = _strict(body, {"name", "initialAdmin"})
    if "name" not in parsed or "initialAdmin" not in parsed:
        raise _bad_input()
    name = _trimmed(parsed["name"], required=True)
    admin = create_input(parse_initial_admin(parsed["initialAdmin"]), workspace_admin=True)
    company = Company(name=name, localAuthEnabled=True, oidcEnabled=False)
    session.add(company)
    await session.flush()
    user = await _insert_invited_user(session, company.uuid, admin)
    link = await _issue_token(session, user, "invite")
    _audit(session, company.uuid, "super_admin", auth.email, user.uuid, "local_workspace_bootstrapped")
    await session.commit()
    return {
        "company": {"uuid": company.uuid, "name": company.name, "localAuthEnabled": True, "oidcEnabled": False},
        "user": public_local_user(user),
        "credentialLink": link,
    }


@dataclass(frozen=True)
class InitialAdminState:
    user: User | None
    manageable: bool


async def _initial_admin_state(session: AsyncSession, company_uuid: str) -> InitialAdminState:
    # Never infer bootstrap identity from roles or creation time: revocations are durable even after tombstoning.
    history = (
        (
            await session.execute(
                select(LocalUserAudit).where(
                    LocalUserAudit.companyUuid == company_uuid,
                    LocalUserAudit.actorType == "super_admin",
                    LocalUserAudit.action.in_([*_BOOTSTRAP_ACTIONS, _REVOKED_ACTION]),
                )
            )
        )
        .scalars()
        .all()
    )
    principals = [h.targetUuid for h in history if h.action in _BOOTSTRAP_ACTIONS]
    revoked = {h.targetUuid for h in history if h.action == _REVOKED_ACTION}
    current = [u for u in dict.fromkeys(principals) if u not in revoked]
    accepted = None
    if principals:
        accepted = (
            await session.execute(
                select(LocalUserAudit)
                .where(
                    LocalUserAudit.companyUuid == company_uuid,
                    LocalUserAudit.targetUuid.in_(principals),
                    LocalUserAudit.action == "local_invite_accepted",
                )
                .limit(1)
            )
        ).scalar_one_or_none()
    user: User | None = None
    if len(current) == 1:
        user = (
            await session.execute(
                select(User)
                .where(User.companyUuid == company_uuid, User.uuid == current[0], User.authType == "local")
                .limit(1)
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
    live = user if user is not None and user.deletedAt is None and user.status != "deleted" else None
    bootstrapped = sum(1 for h in history if h.action == "local_workspace_bootstrapped") == 1
    pending_invite = live is not None and live.status == "invited" and not live.passwordHash and live.workspaceAdmin
    manageable = bootstrapped and accepted is None and len(current) <= 1 and (len(current) == 0 or pending_invite)
    return InitialAdminState(live, manageable)


async def get_initial_admin(session: AsyncSession, company_uuid: str) -> dict[str, Any]:
    await _lock_company(session, company_uuid)
    state = await _initial_admin_state(session, company_uuid)
    return {"user": public_local_user(state.user) if state.user else None, "manageable": state.manageable}


def _parse_initial_admin_action(body: Any) -> tuple[str, str | None, NewUser | None]:
    action = body.get("action") if isinstance(body, dict) else None
    if action in ("reinvite", "revoke"):
        parsed = _strict(body, {"action", "expectedUserUuid"})
        expected = parsed.get("expectedUserUuid")
        if not isinstance(expected, str) or expected == "":
            raise _bad_input()
        return action, expected, None
    if action == "replace":
        parsed = _strict(body, {"action", "expectedUserUuid", "initialAdmin"})
        expected = parsed.get("expectedUserUuid")
        if "expectedUserUuid" not in parsed or "initialAdmin" not in parsed:
            raise _bad_input()
        if expected is not None and (not isinstance(expected, str) or expected == ""):
            raise _bad_input()
        admin = parse_initial_admin(parsed["initialAdmin"])
        return action, expected, create_input(admin, workspace_admin=True)
    raise _bad_input()


async def manage_initial_admin(
    session: AsyncSession, auth: SuperAdminAuthContext, company_uuid: str, body: Any
) -> dict[str, Any]:
    action, expected, replacement = _parse_initial_admin_action(body)
    # Acceptance takes this same lock and writes local_invite_accepted before committing, so recovery cannot race it.
    await _lock_company(session, company_uuid)
    state = await _initial_admin_state(session, company_uuid)
    if not state.manageable or expected != (state.user.uuid if state.user else None):
        raise _bootstrap_conflict()
    if action == "reinvite":
        if state.user is None:
            raise _bootstrap_conflict()
        user = state.user
        user.sessionVersion = user.sessionVersion + 1
        await session.flush()
        link = await _issue_token(session, user, "invite")
        _audit(session, company_uuid, "super_admin", auth.email, user.uuid, "local_initial_admin_reinvited")
        await session.commit()
        return {"user": public_local_user(user), "manageable": True, "credentialLink": link}
    if state.user is not None:
        # Explicit pre-activation recovery only; never bypasses the last-admin guard for active users.
        _tombstone(state.user)
        await session.flush()
        await _delete_tokens(session, company_uuid, state.user.uuid)
        _audit(session, company_uuid, "super_admin", auth.email, state.user.uuid, _REVOKED_ACTION)
    if action == "revoke":
        await session.commit()
        return {"user": None, "manageable": True}
    if replacement is None:  # unreachable: the parser returns one for "replace"
        raise _bad_input()
    user = await _insert_invited_user(session, company_uuid, replacement)
    link = await _issue_token(session, user, "invite")
    _audit(session, company_uuid, "super_admin", auth.email, user.uuid, "local_initial_admin_replaced")
    await session.commit()
    return {"user": public_local_user(user), "manageable": True, "credentialLink": link}


# ---- Workspace Admin: user management ---------------------------------------------------------------------------
async def list_local_users(
    session: AsyncSession, auth: AuthContext, page: float, page_size: float
) -> tuple[list[dict[str, Any]], int, int, int]:
    p, ps = check_pagination(page, page_size)

    async def run(actor: UserAuthContext) -> tuple[list[dict[str, Any]], int]:
        where = (
            User.companyUuid == actor.company_uuid,
            User.authType == "local",
            User.deletedAt.is_(None),
            User.status != "deleted",
        )
        order = (User.createdAt.desc(), User.uuid.asc())
        rows = (
            (await session.execute(select(User).where(*where).order_by(*order).offset((p - 1) * ps).limit(ps)))
            .scalars()
            .all()
        )
        total = (await session.execute(select(func.count()).select_from(User).where(*where))).scalar_one()
        return [public_local_user(u) for u in rows], total

    users, total = await _managed(session, auth, run)
    return users, total, p, ps


async def create_local_user(session: AsyncSession, auth: AuthContext, body: Any) -> dict[str, Any]:
    new = create_input(body)

    async def run(actor: UserAuthContext) -> dict[str, Any]:
        user = await _insert_invited_user(session, actor.company_uuid, new)
        link = await _issue_token(session, user, "invite")
        _audit(session, actor.company_uuid, "user", actor.actor_uuid, user.uuid, "local_user_created")
        return {"user": public_local_user(user), "credentialLink": link}

    return await _managed(session, auth, run)


async def _guard_last_admin(session: AsyncSession, user: User, *, next_admin: bool, next_status: str) -> None:
    effective = user.workspaceAdmin and user.status == "active" and bool(user.passwordHash) and user.deletedAt is None
    remains_effective = next_admin and next_status == "active" and bool(user.passwordHash)
    removes_invited_admin = (
        user.workspaceAdmin and user.status == "invited" and (not next_admin or next_status != "invited")
    )
    if (not effective or remains_effective) and not removes_invited_admin:
        return
    other_active = (
        await session.execute(
            select(func.count())
            .select_from(User)
            .where(
                User.companyUuid == user.companyUuid,
                User.uuid != user.uuid,
                User.authType == "local",
                User.workspaceAdmin.is_(True),
                User.status == "active",
                User.passwordHash.is_not(None),
                User.deletedAt.is_(None),
            )
        )
    ).scalar_one()
    if not other_active:
        raise ApiError(ErrorCode.CONFLICT, "Cannot remove the last effective Workspace Admin", 409)


async def update_local_user(session: AsyncSession, auth: AuthContext, user_uuid: str, body: Any) -> dict[str, Any]:
    patch = parse_update(body)

    async def run(actor: UserAuthContext) -> dict[str, Any]:
        current = await _target_user(session, actor.company_uuid, user_uuid)
        # Re-enable a suspended invitation as invited, never as an active passwordless account.
        reinvite = patch.status == "active" and current.status == "disabled" and not current.passwordHash
        status = "invited" if reinvite else patch.status
        if status == "active" and (not current.passwordHash or current.status == "invited"):
            raise _invalid("Accept an invitation before activating this user")
        await _guard_last_admin(
            session,
            current,
            next_admin=patch.workspace_admin if patch.workspace_admin is not None else current.workspaceAdmin,
            next_status=status if status is not None else current.status,
        )
        # Every account edit revokes sessions and stale links, including identity changes.
        if patch.username is not None:
            current.username = patch.username
        if patch.email is not None:
            current.localEmail = patch.email
            current.email = patch.email
        if patch.name is not None:
            current.name = patch.name
        if patch.workspace_admin is not None:
            current.workspaceAdmin = patch.workspace_admin
        if status is not None:
            current.status = status
        current.sessionVersion = current.sessionVersion + 1
        await _flush_unique(session)
        await _delete_tokens(session, actor.company_uuid, user_uuid)
        link = await _issue_token(session, current, "invite") if current.status == "invited" else None
        _audit(session, actor.company_uuid, "user", actor.actor_uuid, user_uuid, "local_user_updated")
        return {"user": public_local_user(current), **({"credentialLink": link} if link else {})}

    return await _managed(session, auth, run, user_uuid)


async def remove_local_user(session: AsyncSession, auth: AuthContext, user_uuid: str) -> dict[str, Any]:
    async def run(actor: UserAuthContext) -> dict[str, Any]:
        current = await _target_user(session, actor.company_uuid, user_uuid)
        await _guard_last_admin(session, current, next_admin=False, next_status="deleted")
        _tombstone(current)
        await session.flush()
        await _delete_tokens(session, actor.company_uuid, user_uuid)
        _audit(session, actor.company_uuid, "user", actor.actor_uuid, user_uuid, "local_user_removed")
        return {"user": public_local_user(current)}

    return await _managed(session, auth, run, user_uuid)


async def issue_local_user_credential(
    session: AsyncSession, auth: AuthContext, user_uuid: str, body: Any
) -> dict[str, Any]:
    parsed = _strict(body, {"purpose"})
    purpose = parsed.get("purpose")
    if purpose not in ("invite", "reset"):
        raise _bad_input()

    async def run(actor: UserAuthContext) -> dict[str, Any]:
        current = await _target_user(session, actor.company_uuid, user_uuid)
        if purpose == "invite":
            ineligible = current.status != "invited"
        else:
            ineligible = current.status != "active" or not current.passwordHash
        if ineligible:
            raise _invalid("Invitation requires an invited user; reset requires an active user")
        current.sessionVersion = current.sessionVersion + 1
        await session.flush()
        link = await _issue_token(session, current, purpose)
        _audit(session, actor.company_uuid, "user", actor.actor_uuid, user_uuid, f"local_{purpose}_issued")
        return {"user": public_local_user(current), "credentialLink": link}

    return await _managed(session, auth, run, user_uuid)
