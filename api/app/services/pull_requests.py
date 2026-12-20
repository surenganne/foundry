"""GitHub pull-request links on tasks: manual link, UUID auto-link from webhooks, refresh, review-queue summary.

Everything is scoped by companyUuid. A PR never changes a task's status; it is evidence only. The token is read from the
company's `github` IntegrationConnection (AES-GCM envelope) and never leaves `app.integrations.github`.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import logging
from collections.abc import Mapping
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.core.errors import ApiError
from app.core.response import ErrorCode, to_iso
from app.integrations import github as gh
from app.integrations.crypto import Crypto
from app.integrations.errors import ProviderError
from app.models.hooks import utcnow_ms
from app.models.schema import IntegrationConnection, IntegrationInbound, Task, TaskPullRequest
from app.services import integrations as svc
from app.services.activity import ActivityParams, create_activity
from app.services.integration_sync import REJECTED, WebhookResult, _decoy_verify

log = logging.getLogger("foundry.github")
MAX_PER_TASK = 50
MAX_WEBHOOK_BYTES = 2 * 1024 * 1024
_OK = {"success": True}


def serialize(row: TaskPullRequest) -> dict[str, Any]:
    return {
        "uuid": row.uuid,
        "taskUuid": row.taskUuid,
        "repo": row.repo,
        "number": row.number,
        "title": row.title,
        "state": row.state,
        "merged": row.merged,
        "draft": row.draft,
        "checks": row.checks,
        "reviews": row.reviews,
        "url": row.url,
        "headBranch": row.headBranch,
        "authorLogin": row.authorLogin,
        "createdAt": to_iso(row.createdAt),
        "updatedAt": to_iso(row.updatedAt),
    }


async def list_for_task(session: AsyncSession, company_uuid: str, task_uuid: str) -> list[TaskPullRequest]:
    rows = await session.execute(
        select(TaskPullRequest)
        .where(TaskPullRequest.companyUuid == company_uuid, TaskPullRequest.taskUuid == task_uuid)
        .order_by(TaskPullRequest.createdAt, TaskPullRequest.id)
    )
    return list(rows.scalars())


async def summaries(session: AsyncSession, company_uuid: str, task_uuids: list[str]) -> dict[str, dict[str, Any]]:
    """Review-queue badge data per task: {count, merged (any), checks, reviews (worst)}. No PRs: task absent."""
    if not task_uuids:
        return {}
    rows = await session.execute(
        select(TaskPullRequest.taskUuid, TaskPullRequest.merged, TaskPullRequest.checks, TaskPullRequest.reviews).where(
            TaskPullRequest.companyUuid == company_uuid, TaskPullRequest.taskUuid.in_(task_uuids)
        )
    )
    grouped: dict[str, list[tuple[bool, str, str]]] = {}
    for task_uuid, merged, checks, reviews in rows.all():
        grouped.setdefault(task_uuid, []).append((merged, checks, reviews))
    return {
        t: {
            "count": len(v),
            "merged": any(m for m, _, _ in v),
            "checks": gh.worst_check(c for _, c, _ in v),
            "reviews": max((r for _, _, r in v), key=gh.REVIEW_ORDER.index),
        }
        for t, v in grouped.items()
    }


# ---- connection + GitHub calls ------------------------------
async def _connection(session: AsyncSession, company_uuid: str) -> IntegrationConnection:
    conn = (
        await session.execute(
            select(IntegrationConnection)
            .where(
                IntegrationConnection.companyUuid == company_uuid,
                IntegrationConnection.provider == "github",
                IntegrationConnection.status == "active",
            )
            .order_by(IntegrationConnection.createdAt, IntegrationConnection.id)
            .limit(1)
        )
    ).scalar_one_or_none()
    if conn is None:
        raise ApiError(
            ErrorCode.BAD_REQUEST, "No active GitHub connection. A workspace admin can add one under Integrations", 400
        )
    return conn


def _api_error(exc: ProviderError) -> ApiError:
    if exc.kind == "not_found":
        return ApiError(ErrorCode.NOT_FOUND, svc.sanitize_error(exc.message), 404)
    return svc.provider_error_to_api(exc)


async def _fetch(settings: Settings, conn: IntegrationConnection, repo: str, number: int) -> gh.PullRequestInfo:
    crypto = svc.require_crypto(settings)
    try:
        return await gh.fetch_pull_request(svc.load_credentials(crypto, conn), repo, number)
    except ProviderError as exc:
        raise _api_error(exc) from None


# ---- persistence ------------------------------
async def _upsert(
    session: AsyncSession, company_uuid: str, task_uuid: str, conn_uuid: str, info: gh.PullRequestInfo
) -> tuple[TaskPullRequest, bool, bool]:
    """Returns (row, created, became_merged). Does not commit."""
    row = (
        await session.execute(
            select(TaskPullRequest).where(
                TaskPullRequest.companyUuid == company_uuid,
                TaskPullRequest.taskUuid == task_uuid,
                TaskPullRequest.repo == info.repo,
                TaskPullRequest.number == info.number,
            )
        )
    ).scalar_one_or_none()
    created = row is None
    was_merged = False if row is None else row.merged
    if row is None:
        row = TaskPullRequest(
            companyUuid=company_uuid, taskUuid=task_uuid, connectionUuid=conn_uuid, repo=info.repo, number=info.number,
            url=info.url, checks="none", reviews="none", headSha="",
        )  # fmt: skip
        session.add(row)
    if info.checks is not None:
        row.checks = info.checks
    elif not created and row.headSha != info.head_sha:
        row.checks = "pending"  # a new commit: its results are not in yet
    if info.reviews is not None:
        row.reviews = info.reviews
    row.title, row.state, row.merged, row.draft = info.title, info.state, info.merged, info.draft
    row.headBranch, row.headSha, row.authorLogin = info.head_branch, info.head_sha, info.author
    row.updatedAt = utcnow_ms()
    await session.flush()
    return row, created, info.merged and not was_merged


async def _activity(
    session: AsyncSession, task: Task, actor_type: str, actor_uuid: str, action: str, row: TaskPullRequest
) -> None:
    await create_activity(
        session,
        ActivityParams(
            company_uuid=task.companyUuid, project_uuid=task.projectUuid, target_type="task", target_uuid=task.uuid,
            actor_type=actor_type, actor_uuid=actor_uuid, action=action, value={"repo": row.repo, "number": row.number},
        ),
    )  # fmt: skip


async def _save(
    session: AsyncSession,
    task: Task,
    conn_uuid: str,
    info: gh.PullRequestInfo,
    actor: tuple[str, str],
    *,
    announce_link: bool = True,
) -> TaskPullRequest:
    row, created, merged_now = await _upsert(session, task.companyUuid, task.uuid, conn_uuid, info)
    await session.commit()
    if created and announce_link:
        await _activity(session, task, *actor, "pull_request_linked", row)
    if merged_now:
        await _activity(session, task, *actor, "pull_request_merged", row)
    return row


# ---- task-level operations (route handlers call these after authorising) -------------------------------------------
async def link_by_url(
    session: AsyncSession, settings: Settings, task: Task, url: Any, actor: tuple[str, str]
) -> TaskPullRequest:
    parsed = gh.parse_pr_url(url) if isinstance(url, str) and len(url) <= 500 else None
    if parsed is None:
        raise ApiError(
            ErrorCode.VALIDATION_ERROR, "Validation failed", 422,
            {"url": "Must be a https://github.com/<owner>/<repo>/pull/<number> URL"},
        )  # fmt: skip
    count = await session.scalar(
        select(func.count())
        .select_from(TaskPullRequest)
        .where(TaskPullRequest.companyUuid == task.companyUuid, TaskPullRequest.taskUuid == task.uuid)
    )
    if (count or 0) >= MAX_PER_TASK:
        raise ApiError(ErrorCode.CONFLICT, "This task already has the maximum number of linked pull requests", 409)
    conn = await _connection(session, task.companyUuid)
    info = await _fetch(settings, conn, *parsed)
    return await _save(session, task, conn.uuid, info, actor)


async def unlink(session: AsyncSession, company_uuid: str, task_uuid: str, pr_uuid: str) -> None:
    result = await session.execute(
        delete(TaskPullRequest).where(
            TaskPullRequest.uuid == pr_uuid,
            TaskPullRequest.companyUuid == company_uuid,
            TaskPullRequest.taskUuid == task_uuid,
        )
    )
    if result.rowcount == 0:  # type: ignore[attr-defined]
        raise ApiError(ErrorCode.NOT_FOUND, "Pull request link not found", 404)
    await session.commit()


async def refresh(
    session: AsyncSession, settings: Settings, task: Task, actor: tuple[str, str]
) -> tuple[list[TaskPullRequest], int]:
    """Re-fetch every linked PR. One failing PR (deleted, no access) does not stop the rest; returns (rows, failed)."""
    rows = await list_for_task(session, task.companyUuid, task.uuid)
    if not rows:
        return rows, 0
    conn = await _connection(session, task.companyUuid)
    failed, first_error = 0, None
    for row in rows:
        try:
            info = await _fetch(settings, conn, row.repo, row.number)
        except ApiError as exc:
            failed, first_error = failed + 1, first_error or exc
            continue
        await _save(session, task, conn.uuid, info, actor)
    if first_error is not None and failed == len(rows):
        raise first_error
    return await list_for_task(session, task.companyUuid, task.uuid), failed


# ---- webhook (unauthenticated: the per-connection HMAC is the only gate) -------------------------------------------
async def handle_webhook(
    session: AsyncSession, settings: Settings, connection_uuid: str, headers: Mapping[str, str], body: bytes
) -> WebhookResult:
    crypto = Crypto.from_settings(settings)
    conn = (
        await session.execute(
            select(IntegrationConnection).where(
                IntegrationConnection.uuid == connection_uuid, IntegrationConnection.provider == "github"
            )
        )
    ).scalar_one_or_none()
    if crypto is None or conn is None:
        await _decoy_verify(body)
        return REJECTED
    if not gh.verify_signature(svc.webhook_secrets(crypto, conn) or [""], headers, body):
        return REJECTED

    h = {k.lower(): v for k, v in headers.items()}
    event = h.get("x-github-event", "")
    if event == "ping":
        return WebhookResult(200, {**_OK, "data": {"pong": True}}, {})
    handlers = {"pull_request": _on_pull_request, "check_suite": _on_check_suite, "pull_request_review": _on_review}
    if event not in handlers:
        return WebhookResult(200, {**_OK, "data": {"ignored": True}}, {})
    try:
        payload = json.loads(body.decode("utf-8"))
        if not isinstance(payload, dict):
            raise ValueError
    except (ValueError, UnicodeDecodeError):
        return WebhookResult(400, {"success": False, "error": {"code": "BAD_REQUEST", "message": "Invalid JSON"}}, {})

    delivery = (h.get("x-github-delivery") or "").strip()[:100] or hashlib.sha256(body).hexdigest()
    fresh = await session.execute(
        pg_insert(IntegrationInbound)
        .values(companyUuid=conn.companyUuid, connectionUuid=conn.uuid, deliveryId=delivery)
        .on_conflict_do_nothing()
        .returning(IntegrationInbound.id)
    )
    inbound_id = fresh.scalar_one_or_none()
    await session.commit()
    if inbound_id is None:
        return WebhookResult(200, {**_OK, "data": {"duplicate": True}}, {})
    try:
        updated = await handlers[event](session, conn, payload)
    except Exception:
        await session.rollback()
        await session.execute(delete(IntegrationInbound).where(IntegrationInbound.id == inbound_id))
        await session.commit()  # let GitHub's redelivery through
        log.error("GitHub webhook processing failed", extra={"connection": conn.uuid}, exc_info=False)
        return WebhookResult(
            500, {"success": False, "error": {"code": "INTERNAL_ERROR", "message": "Processing failed"}}, {}
        )
    return WebhookResult(200, {**_OK, "data": {"updated": updated}}, {})


async def _on_pull_request(session: AsyncSession, conn: IntegrationConnection, payload: dict[str, Any]) -> int:
    repo = (payload.get("repository") or {}).get("full_name")
    pr = payload.get("pull_request")
    info = gh.pr_from_payload(pr, repo) if isinstance(pr, dict) and isinstance(repo, str) else None
    if info is None:
        return 0
    wanted = gh.find_task_uuids(info.title, info.body, info.head_branch)
    existing = select(TaskPullRequest.taskUuid).where(
        TaskPullRequest.companyUuid == conn.companyUuid,
        TaskPullRequest.repo == info.repo,
        TaskPullRequest.number == info.number,
    )
    tasks = (
        (
            await session.execute(
                select(Task).where(
                    Task.companyUuid == conn.companyUuid, Task.uuid.in_([*wanted, *(await session.scalars(existing))])
                )
            )
        )
        .scalars()
        .all()
    )  # tasks of other companies never match: the company filter is part of the query
    info = dataclasses.replace(info, checks=None)
    for task in tasks:
        await _save(session, task, conn.uuid, info, ("user", conn.createdByUuid))
    return len(tasks)


async def _on_check_suite(session: AsyncSession, conn: IntegrationConnection, payload: dict[str, Any]) -> int:
    repo = (payload.get("repository") or {}).get("full_name")
    suite = payload.get("check_suite")
    if not isinstance(suite, dict) or not gh.valid_repo(repo):
        return 0
    sha = str(suite.get("head_sha") or "")[:64]
    new = gh.summarize_check_suite(suite)
    numbers = [
        p["number"]
        for p in suite.get("pull_requests") or []
        if isinstance(p, dict) and isinstance(p.get("number"), int) and not isinstance(p["number"], bool)
    ][:20]
    if not numbers or not sha:
        return 0
    rows = (
        (
            await session.execute(
                select(TaskPullRequest).where(
                    TaskPullRequest.companyUuid == conn.companyUuid,
                    TaskPullRequest.repo == repo,
                    TaskPullRequest.number.in_(numbers),
                )
            )
        )
        .scalars()
        .all()
    )
    for row in rows:
        if row.headSha == sha:  # same commit, possibly several suites: a failure is sticky until Refresh
            row.checks = "failing" if "failing" in (new, row.checks) else new
        else:
            row.headSha, row.checks = sha, new
        row.updatedAt = utcnow_ms()
    await session.commit()
    return len(rows)


async def _on_review(session: AsyncSession, conn: IntegrationConnection, payload: dict[str, Any]) -> int:
    """A review was submitted. Approximate like check suites: a change request is sticky until Refresh (which reads
    every reviewer's latest verdict); dismissals and comments are left to Refresh."""
    repo = (payload.get("repository") or {}).get("full_name")
    pr, review = payload.get("pull_request"), payload.get("review")
    number = pr.get("number") if isinstance(pr, dict) else None
    state = str(review.get("state") or "").lower() if isinstance(review, dict) else ""
    if not gh.valid_repo(repo) or not isinstance(number, int) or isinstance(number, bool):
        return 0
    if state not in ("approved", "changes_requested"):
        return 0
    rows = (
        await session.scalars(
            select(TaskPullRequest).where(
                TaskPullRequest.companyUuid == conn.companyUuid,
                TaskPullRequest.repo == repo,
                TaskPullRequest.number == number,
            )
        )
    ).all()
    for row in rows:
        row.reviews = "changes_requested" if "changes_requested" in (state, row.reviews) else state
        row.updatedAt = utcnow_ms()
    await session.commit()
    return len(rows)
