"""Connector sync engine against a real database: outbox enqueue, worker (success / retry / dead / auth failure /
OAuth refresh), webhook intake (signature, replay, handshake), loop guard, gate rule, importNew, polling, claiming.
Provider is `FakeProvider`; no vendor HTTP. All data synthetic."""

import asyncio
import datetime as dt
import uuid
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from sqlalchemy import select, update

from app.auth.context import UserAuthContext
from app.auth.dependencies import get_session, require_auth
from app.config import Settings
from app.core.event_bus import event_bus
from app.integrations import registry
from app.integrations.crypto import Crypto, generate_key
from app.integrations.errors import ProviderError
from app.integrations.testing import FakeProvider
from app.models.hooks import utcnow_ms
from app.models.schema import (
    AcceptanceCriterion,
    Activity,
    ExternalLink,
    IntegrationConnection,
    IntegrationInbound,
    IntegrationOutbox,
    IntegrationProjectLink,
    Task,
)
from app.services import integration_sync as sync
from app.services import integration_worker as worker
from app.services import tasks
from tests.conftest import ADMIN_URL, make_app
from tests.test_project_groups import SF, _world
from tests.test_projects import create
from tests.test_tasks import _task

pytestmark = pytest.mark.skipif(not ADMIN_URL, reason="FOUNDRY_TEST_DATABASE_URL not set")
KEY = generate_key()
CRYPTO = Crypto(KEY)
MAPPING = {"open": "s_todo", "in_progress": "s_doing", "to_verify": "s_review", "done": "s_done"}


def cfg(**kw: Any) -> Settings:
    return Settings(
        NODE_ENV="production", INTEGRATIONS_ENCRYPTION_KEY=KEY, PUBLIC_BASE_URL="https://foundry.example.com", **kw
    )


@pytest.fixture
def fake() -> Iterator[FakeProvider]:
    provider = FakeProvider("linear")
    registry.register(provider)
    yield provider
    registry.unregister("linear")


async def setup(
    sf: SF, *, auth_type: str = "token", creds: dict[str, Any] | None = None, **link_flags: Any
) -> SimpleNamespace:
    w = await _world(sf)
    w.project = (await create(sf, w, 0, "P"))["uuid"]  # u[0]: oldest user, so also the implicit company admin
    conn_uuid = str(uuid.uuid4())
    data = creds or {"access_token": "good-token"}
    async with sf() as s, s.begin():
        s.add(
            IntegrationConnection(
                uuid=conn_uuid, companyUuid=w.c, provider="linear", displayName="Fake", status="active",
                authType=auth_type, credentialsEnc=CRYPTO.encrypt_json(data, conn_uuid), config={},
                createdByUuid=w.u[3], webhookSecretEnc=CRYPTO.encrypt("whsec", conn_uuid + ":wh"),
            )
        )  # fmt: skip
        link = IntegrationProjectLink(
            companyUuid=w.c, connectionUuid=conn_uuid, projectUuid=w.project, externalContainerId="c1",
            externalContainerName="Container One", statusMapping=MAPPING, **link_flags,
        )  # fmt: skip
        s.add(link)
    w.conn = conn_uuid
    return w


async def add_task(sf: SF, w: Any, title: str = "Task one", **kw: Any) -> str:
    t = _task(w, w.project, title, **kw)
    async with sf() as s, s.begin():
        s.add(t)
    return str(t.uuid)


async def outbox(sf: SF) -> list[IntegrationOutbox]:
    async with sf() as s:
        return list((await s.execute(select(IntegrationOutbox).order_by(IntegrationOutbox.id))).scalars())


async def ext_link(sf: SF, task: str) -> ExternalLink | None:
    async with sf() as s:
        return (await s.execute(select(ExternalLink).where(ExternalLink.entityUuid == task))).scalar_one_or_none()


async def get(sf: SF, model: Any, **where: Any) -> Any:
    async with sf() as s:
        stmt = select(model)
        for k, v in where.items():
            stmt = stmt.where(getattr(model, k) == v)
        return (await s.execute(stmt)).scalars().first()


async def enqueue_for(sf: SF, w: Any, task: str, action: str = "created") -> int:
    event = {"companyUuid": w.c, "projectUuid": w.project, "entityType": "task", "entityUuid": task, "action": action}
    async with sf() as s:
        return await sync.handle_change(s, cfg(), event)


async def drain(sf: SF) -> int:
    return await worker.run_once(sf, cfg(), CRYPTO)


async def make_due(sf: SF) -> None:
    async with sf() as s:
        await s.execute(update(IntegrationOutbox).values(nextAttemptAt=utcnow_ms() - dt.timedelta(seconds=1)))
        await s.commit()


# ---- outbound enqueue -----------------------------------------------------------------------------
async def test_listener_enqueues_on_real_task_events_and_dedupes(session_factory: SF, fake: FakeProvider) -> None:
    sf = session_factory
    w = await setup(sf)
    off = sync.install(sf, cfg())
    try:
        async with sf() as s:
            created = await tasks.create_task(
                s, company_uuid=w.c, project_uuid=w.project, title="Hello", description=None, priority="medium",
                story_points=None, idea_uuid=None, created_by_uuid=w.u[1],
            )  # fmt: skip
        for _ in range(50):
            await asyncio.sleep(0.05)
            if await outbox(sf):
                break
        rows = await outbox(sf)
        assert [(r.op, r.entityUuid, r.status) for r in rows] == [("create", created["uuid"], "pending")]
        async with sf() as s:
            row = (await s.execute(select(Task).where(Task.uuid == created["uuid"]))).scalar_one()
            await tasks.update_task(s, row, {"title": "Hello again"}, ("user", w.u[1]))
        await asyncio.sleep(0.5)
        assert len(await outbox(sf)) == 1  # a waiting create already covers it: the worker pushes current state
    finally:
        off()


async def test_no_outbox_without_an_enabled_push_link_or_for_other_projects(
    session_factory: SF, fake: FakeProvider
) -> None:
    sf = session_factory
    w = await setup(sf, pushEnabled=False)
    t = await add_task(sf, w)
    assert await enqueue_for(sf, w, t) == 0
    async with sf() as s:
        await s.execute(update(IntegrationProjectLink).values(pushEnabled=True, enabled=False))
        await s.commit()
    assert await enqueue_for(sf, w, t) == 0
    async with sf() as s:
        await s.execute(update(IntegrationProjectLink).values(enabled=True))
        await s.commit()
    assert await enqueue_for(sf, w, t, "deleted") == 0
    other = (await create(sf, w, 1, "Other"))["uuid"]
    async with sf() as s, s.begin():
        stray = _task(w, other, "Elsewhere")
        s.add(stray)
    event = {
        "companyUuid": w.c,
        "projectUuid": other,
        "entityType": "task",
        "entityUuid": stray.uuid,
        "action": "created",
    }
    async with sf() as s:
        assert await sync.handle_change(s, cfg(), event) == 0
    assert await enqueue_for(sf, w, t) == 1


async def test_comments_are_synced_only_when_enabled(session_factory: SF, fake: FakeProvider) -> None:
    from app.models.schema import Comment

    sf = session_factory
    w = await setup(sf, syncComments=True)
    t = await add_task(sf, w)
    await enqueue_for(sf, w, t)
    await drain(sf)
    async with sf() as s, s.begin():
        s.add(
            Comment(
                companyUuid=w.c,
                targetType="task",
                targetUuid=t,
                content="Looks good",
                authorType="user",
                authorUuid=w.u[2],
            )
        )
    event = {
        "companyUuid": w.c,
        "projectUuid": w.project,
        "targetType": "task",
        "targetUuid": t,
        "action": "comment_added",
    }
    async with sf() as s:
        assert await sync.handle_activity(s, event) == 1
    async with sf() as s:
        assert await sync.handle_activity(s, event) == 0  # same comment is not queued twice
    await drain(sf)
    ext = await ext_link(sf, t)
    assert ext is not None
    (body,) = fake.comments[ext.externalId]
    assert "Looks good" in body and w.u[2] not in body  # no author identity
    async with sf() as s:
        await s.execute(update(IntegrationProjectLink).values(syncComments=False))
        await s.commit()
    async with sf() as s:
        assert await sync.handle_activity(s, event) == 0


# ---- worker ---------------------------------------------------------------------------------------
async def test_worker_pushes_minimal_fields_and_never_people(session_factory: SF, fake: FakeProvider) -> None:
    sf = session_factory
    w = await setup(sf)
    t = await add_task(
        sf, w, "Ship it", description="Do the thing", priority="high", storyPoints=3.0, status="in_progress",
        assigneeType="user", assigneeUuid=w.u[2], acceptanceCriteria=None,
    )  # fmt: skip
    async with sf() as s, s.begin():
        s.add_all(
            [
                AcceptanceCriterion(
                    taskUuid=t, description="works", status="passed", sortOrder=0, updatedAt=utcnow_ms()
                ),
                AcceptanceCriterion(taskUuid=t, description="documented", sortOrder=1, updatedAt=utcnow_ms()),
            ]
        )
    assert await enqueue_for(sf, w, t) == 1
    assert await drain(sf) == 1
    (_, (container, draft)) = (
        next(c for c in fake.calls if c[0] == "create_issue")[0],
        next(c for c in fake.calls if c[0] == "create_issue")[1],
    )
    assert container == "c1"
    assert (draft.title, draft.status_id, draft.priority, draft.story_points) == ("Ship it", "s_doing", "high", 3.0)
    assert "Do the thing" in draft.description
    assert "- [x] works" in draft.description and "- [ ] documented" in draft.description
    assert f"https://foundry.example.com/projects/{w.project}/tasks/{t}" in draft.description
    blob = repr(draft)
    assert w.u[2] not in blob and "example.test" not in blob  # assignee / email never leave Foundry
    ext = await ext_link(sf, t)
    assert ext is not None and ext.externalKey == "FAKE-1" and ext.lastPushedHash and ext.lastExternalUpdatedAt
    assert (await outbox(sf))[0].status == "done"
    conn = await get(sf, IntegrationConnection, uuid=w.conn)
    assert conn.lastSyncAt is not None and conn.lastError is None

    # a later change becomes an update; an identical state is skipped by the hash
    async with sf() as s:
        row = (await s.execute(select(Task).where(Task.uuid == t))).scalar_one()
        await tasks.update_task(s, row, {"title": "Ship it now"}, ("user", w.u[1]))
    assert await enqueue_for(sf, w, t, "updated") == 1
    await drain(sf)
    assert fake.issues[ext.externalId].title == "Ship it now"
    assert await enqueue_for(sf, w, t, "updated") == 0  # nothing new to say


async def test_worker_retries_with_backoff_then_goes_dead(session_factory: SF, fake: FakeProvider) -> None:
    sf = session_factory
    w = await setup(sf)
    t = await add_task(sf, w)
    await enqueue_for(sf, w, t)
    fake.fail_next = [
        ProviderError("transient", "The provider had a temporary error (HTTP 503)") for _ in range(worker.MAX_ATTEMPTS)
    ]
    for attempt in range(1, worker.MAX_ATTEMPTS):
        assert await drain(sf) == 1
        (row,) = await outbox(sf)
        assert (row.status, row.attempts) == ("pending", attempt)
        assert row.nextAttemptAt > utcnow_ms()  # backed off
        assert await drain(sf) == 0  # not due yet
        await make_due(sf)
    await drain(sf)
    (row,) = await outbox(sf)
    assert (row.status, row.attempts) == ("dead", worker.MAX_ATTEMPTS) and "503" in (row.lastError or "")
    assert worker.backoff_seconds(1) < worker.backoff_seconds(4) <= worker.BACKOFF_CAP_SECONDS * 1.1
    assert worker.backoff_seconds(1, retry_after=600) >= 600


async def test_permanent_errors_are_dead_immediately(session_factory: SF, fake: FakeProvider) -> None:
    sf = session_factory
    w = await setup(sf)
    t = await add_task(sf, w)
    await enqueue_for(sf, w, t)
    fake.fail_next = [ProviderError("permanent", "The provider rejected the request (HTTP 400)")]
    await drain(sf)
    assert (await outbox(sf))[0].status == "dead"


async def test_repeated_auth_failure_marks_connection_error_with_sanitised_message(
    session_factory: SF, fake: FakeProvider
) -> None:
    sf = session_factory
    w = await setup(sf)
    t = await add_task(sf, w)
    await enqueue_for(sf, w, t)
    leak = "Bearer abcdef.ghijkl.mnopqr and https://user:pw@host.example.com " + "x" * 1000
    fake.fail_next = [ProviderError("auth", leak) for _ in range(worker.AUTH_FAILURES_BEFORE_ERROR)]
    for _ in range(worker.AUTH_FAILURES_BEFORE_ERROR):
        await drain(sf)
        await make_due(sf)
    conn = await get(sf, IntegrationConnection, uuid=w.conn)
    assert conn.status == "error" and conn.lastError is not None
    assert len(conn.lastError) <= 300 and "abcdef" not in conn.lastError and "pw@" not in conn.lastError
    (row,) = await outbox(sf)
    assert row.status == "pending"  # held, not lost
    calls = len(fake.calls)
    await make_due(sf)
    await drain(sf)
    assert len(fake.calls) == calls  # nothing is sent while the connection is in error
    async with sf() as s:
        await worker.reset_for_reconnect(s, w.conn)
    await drain(sf)
    assert (await outbox(sf))[0].status == "done"


async def test_expired_oauth_token_is_refreshed_and_persisted_encrypted(
    session_factory: SF, fake: FakeProvider
) -> None:
    sf = session_factory
    w = await setup(
        sf, auth_type="oauth", creds={"access_token": "stale", "refresh_token": "refresh-1", "expires_at": 1.0}
    )
    t = await add_task(sf, w)
    await enqueue_for(sf, w, t)
    settings = cfg(LINEAR_CLIENT_ID="cid", LINEAR_CLIENT_SECRET="csecret")
    await worker.run_once(sf, settings, CRYPTO)
    assert ("refresh", ()) in fake.calls and (await outbox(sf))[0].status == "done"
    conn = await get(sf, IntegrationConnection, uuid=w.conn)
    stored = CRYPTO.decrypt_json(conn.credentialsEnc, conn.uuid)
    assert (
        stored["access_token"] == "good-token"
        and stored["expires_at"] > 1e9
        and "good-token" not in conn.credentialsEnc
    )


async def test_concurrent_workers_never_claim_the_same_row(session_factory: SF, fake: FakeProvider) -> None:
    sf = session_factory
    w = await setup(sf)
    for i in range(3):
        await enqueue_for(sf, w, await add_task(sf, w, f"T{i}"))
    holder = sf()
    locked = (
        (await holder.execute(select(IntegrationOutbox).order_by(IntegrationOutbox.id).limit(2).with_for_update()))
        .scalars()
        .all()
    )  # replica A is mid-claim on the first two rows
    assert len(locked) == 2
    locked_ids = [r.id for r in locked]
    async with sf() as other:
        claimed = await worker.claim(other)  # replica B must skip them, not wait
    assert [r.id for r in claimed] == [r.id for r in await outbox(sf)][2:]
    await holder.rollback()
    await holder.close()
    async with sf() as again:
        assert [r.id for r in await worker.claim(again)] == locked_ids  # the leased third row is not re-served


# ---- inbound: webhooks ----------------------------------------------------------------------------
async def client_for(sf: SF) -> httpx.AsyncClient:
    app = make_app(INTEGRATIONS_ENCRYPTION_KEY=KEY, PUBLIC_BASE_URL="https://foundry.example.com")

    async def _session() -> Any:
        async with sf() as s:
            yield s

    app.dependency_overrides[get_session] = _session
    app.dependency_overrides[require_auth] = lambda: UserAuthContext(company_uuid="x", actor_uuid="y")
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


async def synced_task(sf: SF, w: Any, fake: FakeProvider, **kw: Any) -> tuple[str, str]:
    t = await add_task(sf, w, **kw)
    await enqueue_for(sf, w, t)
    await drain(sf)
    ext = await ext_link(sf, t)
    assert ext is not None
    return t, ext.externalId


async def test_webhook_signature_unknown_connection_replay_and_status_apply(
    session_factory: SF, fake: FakeProvider
) -> None:
    sf = session_factory
    w = await setup(sf)
    t, ext_id = await synced_task(sf, w, fake, status="open")
    c = await client_for(sf)
    edited = fake.external_edit(ext_id, status_id="s_doing", title="Renamed outside")
    headers, body = fake.webhook_request("issue_updated", edited, "whsec", "d-1")
    url = f"/api/integrations/webhooks/{w.conn}"

    bad = await c.post(url, content=body, headers={**headers, "x-fake-signature": "0" * 64})
    unknown = await c.post(f"/api/integrations/webhooks/{uuid.uuid4()}", content=body, headers=headers)
    assert (bad.status_code, unknown.status_code) == (401, 401) and bad.content == unknown.content  # no oracle
    assert (await c.post(url, content=body, headers={})).status_code == 401
    assert (await get(sf, Task, uuid=t)).status == "open"

    ok = await c.post(url, content=body, headers=headers)
    assert ok.status_code == 200 and ok.json()["data"] == {"processed": 1}
    task = await get(sf, Task, uuid=t)
    assert (task.status, task.title) == ("in_progress", "Renamed outside")
    act = await get(sf, Activity, targetUuid=t, action="status_changed")
    assert act.actorUuid == w.u[3] and act.value["via"] == "linear"  # attributed to the connection creator, with marker

    replay = await c.post(url, content=body, headers=headers)
    assert replay.status_code == 200 and replay.json()["data"] == {"duplicate": True}
    async with sf() as s:
        rows = (
            (await s.execute(select(IntegrationInbound).where(IntegrationInbound.connectionUuid == w.conn)))
            .scalars()
            .all()
        )
    assert len(rows) == 1
    assert (await outbox(sf))[-1].status == "done"  # the apply did not queue anything new to push
    await enqueue_for(sf, w, t, "updated")
    assert len([r for r in await outbox(sf) if r.status == "pending"]) == 0  # loop guard: vendor already has this state


async def test_webhook_for_a_disconnected_key_and_malformed_payload(session_factory: SF, fake: FakeProvider) -> None:
    sf = session_factory
    w = await setup(sf)
    c = await client_for(sf)
    import hashlib
    import hmac

    body = b"not json"
    sig = hmac.new(b"whsec", body, hashlib.sha256).hexdigest()
    r = await c.post(f"/api/integrations/webhooks/{w.conn}", content=body, headers={"x-fake-signature": sig})
    assert r.status_code == 400  # signed but unparseable
    async with sf() as s:
        await s.execute(update(IntegrationConnection).values(status="error"))
        await s.commit()
    _, ext_id = await synced_task_quiet(sf, w, fake)
    edited = fake.external_edit(ext_id, title="X")
    headers, body = fake.webhook_request("issue_updated", edited, "whsec", "d-9")
    ignored = await c.post(f"/api/integrations/webhooks/{w.conn}", content=body, headers=headers)
    assert ignored.json()["data"] == {"ignored": True}


async def synced_task_quiet(sf: SF, w: Any, fake: FakeProvider) -> tuple[str, str]:
    t = await add_task(sf, w, "Quiet")
    issue = fake.seed("Quiet")
    async with sf() as s, s.begin():
        s.add(ExternalLink(companyUuid=w.c, connectionUuid=w.conn, entityUuid=t, externalId=issue.id))
    return t, issue.id


async def test_handshake_secret_is_only_accepted_during_registration(session_factory: SF, fake: FakeProvider) -> None:
    sf = session_factory
    w = await setup(sf)
    c = await client_for(sf)
    url = f"/api/integrations/webhooks/{w.conn}"
    refused = await c.post(url, content=b"{}", headers={"x-fake-hook-secret": "attacker-secret"})
    assert refused.status_code == 401
    async with sf() as s:
        await s.execute(update(IntegrationConnection).values(config={"handshakePending": True}))
        await s.commit()
    ok = await c.post(url, content=b"{}", headers={"x-fake-hook-secret": "vendor-secret"})
    assert ok.status_code == 200 and ok.headers["x-fake-hook-secret"] == "vendor-secret"
    conn = await get(sf, IntegrationConnection, uuid=w.conn)
    assert CRYPTO.decrypt(conn.webhookSecretEnc, conn.uuid + ":wh").split("\n") == ["whsec", "vendor-secret"]
    t, ext_id = await synced_task(sf, w, fake)
    headers, body = fake.webhook_request(
        "issue_updated", fake.external_edit(ext_id, title="Signed by vendor secret"), "vendor-secret", "d-2"
    )
    assert (await c.post(url, content=body, headers=headers)).status_code == 200
    assert (await get(sf, Task, uuid=t)).title == "Signed by vendor secret"


# ---- inbound: loop guard, LWW, gate, import, poll -------------------------------------------------
async def test_echo_of_our_own_push_is_ignored(session_factory: SF, fake: FakeProvider) -> None:
    sf = session_factory
    w = await setup(sf)
    t, ext_id = await synced_task(sf, w, fake, title="Original")
    before = (await get(sf, Task, uuid=t)).updatedAt
    ext = await ext_link(sf, t)
    assert ext is not None
    pushed = fake.issues[ext_id]
    assert pushed.updated_at is not None and ext.lastExternalUpdatedAt is not None
    assert abs(pushed.updated_at.replace(tzinfo=None) - ext.lastExternalUpdatedAt) < dt.timedelta(milliseconds=1)
    headers, body = fake.webhook_request("issue_updated", pushed, "whsec", "echo-1")
    async with sf() as s:
        conn = await get(sf, IntegrationConnection, uuid=w.conn)
        link = await get(sf, IntegrationProjectLink, connectionUuid=w.conn)
        assert await sync.apply_external_issue(s, cfg(), conn, link, pushed) == "stale"
    c = await client_for(sf)
    assert (await c.post(f"/api/integrations/webhooks/{w.conn}", content=body, headers=headers)).status_code == 200
    assert (await get(sf, Task, uuid=t)).updatedAt == before  # untouched: no write, so no event, so no loop
    # even a newer-stamped echo (vendor bumps updated_at asynchronously) changes nothing: same title, same status
    bumped = fake.external_edit(ext_id)
    async with sf() as s:
        assert await sync.apply_external_issue(s, cfg(), conn, link, bumped) == "noop"
    assert (await get(sf, Task, uuid=t)).updatedAt == before


async def test_last_write_wins_between_foundry_and_the_tracker(session_factory: SF, fake: FakeProvider) -> None:
    sf = session_factory
    w = await setup(sf)
    t, ext_id = await synced_task(sf, w, fake, title="Base")
    conn = await get(sf, IntegrationConnection, uuid=w.conn)
    link = await get(sf, IntegrationProjectLink, connectionUuid=w.conn)
    stale_issue = fake.external_edit(ext_id, title="External edit made before Foundry's")
    await asyncio.sleep(0.02)
    async with sf() as s:  # Foundry edits after the external timestamp
        row = (await s.execute(select(Task).where(Task.uuid == t))).scalar_one()
        await tasks.update_task(s, row, {"title": "Foundry wins"}, ("user", w.u[1]))
    async with sf() as s:
        assert await sync.apply_external_issue(s, cfg(), conn, link, stale_issue) == "foundry_newer"
    assert (await get(sf, Task, uuid=t)).title == "Foundry wins"
    fresh = fake.external_edit(ext_id, title="Later external edit")
    fresh = fresh.__class__(**{**fresh.__dict__, "updated_at": fresh.updated_at + dt.timedelta(days=365 * 100)})  # type: ignore[operator]
    async with sf() as s:
        assert await sync.apply_external_issue(s, cfg(), conn, link, fresh) == "applied"
    assert (await get(sf, Task, uuid=t)).title == "Later external edit"


async def test_gate_rule_rejects_done_without_verification_and_pushes_foundry_state_back(
    session_factory: SF, fake: FakeProvider
) -> None:
    sf = session_factory
    w = await setup(sf)
    t, ext_id = await synced_task(sf, w, fake, status="to_verify")
    async with sf() as s, s.begin():
        s.add(AcceptanceCriterion(taskUuid=t, description="not yet", required=True, updatedAt=utcnow_ms()))
    conn = await get(sf, IntegrationConnection, uuid=w.conn)
    link = await get(sf, IntegrationProjectLink, connectionUuid=w.conn)
    moved = fake.external_edit(ext_id, status_id="s_done")
    async with sf() as s:
        assert await sync.apply_external_issue(s, cfg(), conn, link, moved) == "rejected"
    assert (await get(sf, Task, uuid=t)).status == "to_verify"  # Foundry's rules win
    note = await get(sf, Activity, targetUuid=t, action="integration_status_rejected")
    assert note.value["attempted"] == "done" and note.value["via"] == "linear" and "criteria" in note.value["reason"]
    pending = [r for r in await outbox(sf) if r.status == "pending"]
    assert [r.op for r in pending] == ["update"]  # authoritative state is queued for the tracker
    await drain(sf)
    assert fake.issues[ext_id].status_id == "s_review"  # rolled back in the tool

    # done without ever being to_verify is refused too; with a verified path it is accepted
    _, ext2 = await synced_task(sf, w, fake, title="Other", status="in_progress")
    async with sf() as s:
        assert (
            await sync.apply_external_issue(s, cfg(), conn, link, fake.external_edit(ext2, status_id="s_done"))
            == "rejected"
        )
    t3, ext3 = await synced_task(sf, w, fake, title="Verified", status="to_verify")
    async with sf() as s:
        assert (
            await sync.apply_external_issue(s, cfg(), conn, link, fake.external_edit(ext3, status_id="s_done"))
            == "applied"
        )
    assert (await get(sf, Task, uuid=t3)).status == "done"


async def test_blocked_task_cannot_be_started_from_the_tracker(session_factory: SF, fake: FakeProvider) -> None:
    from app.models.schema import TaskDependency

    sf = session_factory
    w = await setup(sf)
    t, ext_id = await synced_task(sf, w, fake)
    blocker = await add_task(sf, w, "Blocker")
    async with sf() as s, s.begin():
        s.add(TaskDependency(taskUuid=t, dependsOnUuid=blocker))
    conn = await get(sf, IntegrationConnection, uuid=w.conn)
    link = await get(sf, IntegrationProjectLink, connectionUuid=w.conn)
    async with sf() as s:
        assert (
            await sync.apply_external_issue(s, cfg(), conn, link, fake.external_edit(ext_id, status_id="s_doing"))
            == "rejected"
        )
    assert (await get(sf, Task, uuid=t)).status == "open"


async def test_import_new_creates_open_tasks_without_pushing_them_back(session_factory: SF, fake: FakeProvider) -> None:
    sf = session_factory
    w = await setup(sf, importNew=True)
    c = await client_for(sf)
    issue = fake.seed("Brand new in the tracker", status_id="s_doing")
    headers, body = fake.webhook_request("issue_created", issue, "whsec", "new-1")
    assert (await c.post(f"/api/integrations/webhooks/{w.conn}", content=body, headers=headers)).status_code == 200
    ext = await get(sf, ExternalLink, externalId=issue.id)
    assert ext is not None
    task = await get(sf, Task, uuid=ext.entityUuid)
    assert (task.title, task.status, task.createdByUuid, task.projectUuid) == (
        "Brand new in the tracker",
        "open",
        w.u[3],
        w.project,
    )
    assert await enqueue_for(sf, w, task.uuid) == 0  # the tracker already has it
    assert await get(sf, Activity, targetUuid=task.uuid, action="integration_imported") is not None

    other = fake.seed("In another container", container_id="c2")
    headers, body = fake.webhook_request("issue_created", other, "whsec", "new-2")
    await c.post(f"/api/integrations/webhooks/{w.conn}", content=body, headers=headers)
    assert await get(sf, ExternalLink, externalId=other.id) is None

    async with sf() as s:
        await s.execute(update(IntegrationProjectLink).values(importNew=False))
        await s.commit()
    off = fake.seed("Ignored because importNew is off")
    headers, body = fake.webhook_request("issue_created", off, "whsec", "new-3")
    await c.post(f"/api/integrations/webhooks/{w.conn}", content=body, headers=headers)
    assert await get(sf, ExternalLink, externalId=off.id) is None


async def test_polling_applies_changes_baselines_first_and_claims_atomically(
    session_factory: SF, fake: FakeProvider
) -> None:
    sf = session_factory
    w = await setup(sf, importNew=True)
    t, ext_id = await synced_task(sf, w, fake)
    fake.seed("Pre-existing backlog item")
    settings = cfg(INTEGRATIONS_POLL_INTERVAL_SECONDS=300)
    await worker.poll_once(sf, settings, CRYPTO)  # first pass: baseline cursor only, backlog is not imported
    link = await get(sf, IntegrationProjectLink, connectionUuid=w.conn)
    assert link.cursor is not None and link.lastPolledAt is not None
    assert len((await get(sf, Task, projectUuid=w.project)) and [1]) == 1
    async with sf() as s:
        assert len((await s.execute(select(Task).where(Task.projectUuid == w.project))).scalars().all()) == 1

    assert await worker.poll_once(sf, settings, CRYPTO) == 0  # not due again within the interval
    fake.external_edit(ext_id, status_id="s_doing", title="Edited while webhooks were down")
    fake.seed("Created after the baseline")
    async with sf() as s:
        await s.execute(update(IntegrationProjectLink).values(lastPolledAt=utcnow_ms() - dt.timedelta(hours=1)))
        await s.commit()
    assert await worker.poll_once(sf, settings, CRYPTO) == 2
    assert (await get(sf, Task, uuid=t)).status == "in_progress"
    async with sf() as s:
        titles = {x.title for x in (await s.execute(select(Task).where(Task.projectUuid == w.project))).scalars()}
    assert "Created after the baseline" in titles and "Pre-existing backlog item" not in titles
    # two replicas claiming at once: only one gets the link
    async with sf() as s:
        await s.execute(update(IntegrationProjectLink).values(lastPolledAt=None))
        await s.commit()
    async with sf() as a, sf() as b:
        first, second = await asyncio.gather(sync.claim_due_links(a, 300), sync.claim_due_links(b, 300))
    assert len(first) + len(second) == 1


async def test_manual_resync_requeues_everything_and_task_delete_cleans_up(
    session_factory: SF, fake: FakeProvider
) -> None:
    sf = session_factory
    w = await setup(sf)
    t, _ = await synced_task(sf, w, fake)
    t2 = await add_task(sf, w, "Second")
    link = await get(sf, IntegrationProjectLink, connectionUuid=w.conn)
    async with sf() as s:
        link = await s.merge(link)
        assert await sync.manual_sync(s, cfg(), link) == {"queued": 2, "tasks": 2}
    await drain(sf)
    assert (
        sum(1 for c in fake.calls if c[0] == "update_issue") == 1
        and sum(1 for c in fake.calls if c[0] == "create_issue") == 2
    )
    async with sf() as s:
        row = (await s.execute(select(Task).where(Task.uuid == t))).scalar_one()
        await tasks.delete_task(s, row)
    assert await ext_link(sf, t) is None and await ext_link(sf, t2) is not None


async def test_worker_lifecycle_runs_passes_and_stops_gracefully(session_factory: SF, fake: FakeProvider) -> None:
    sf = session_factory
    w = await setup(sf)
    t = await add_task(sf, w)
    await enqueue_for(sf, w, t)
    disabled = worker.IntegrationWorker(sf, Settings(NODE_ENV="production"))
    assert disabled.start() is False  # no INTEGRATIONS_ENCRYPTION_KEY: the worker never runs
    running = worker.IntegrationWorker(sf, cfg(INTEGRATIONS_WORKER_INTERVAL_SECONDS=0.05))
    assert running.start() is True
    for _ in range(100):
        await asyncio.sleep(0.05)
        if (await outbox(sf))[0].status == "done":
            break
    await running.stop()
    assert (await outbox(sf))[0].status == "done" and await ext_link(sf, t) is not None
    await running.stop()  # idempotent


async def test_app_lifespan_installs_and_removes_the_listener_and_starts_the_worker() -> None:
    assert ADMIN_URL
    kw: dict[str, Any] = {"DATABASE_URL": ADMIN_URL, "INTEGRATIONS_ENCRYPTION_KEY": KEY}
    before = len(event_bus._listeners.get("change", []))
    app = make_app(**kw)
    async with app.router.lifespan_context(app):
        assert len(event_bus._listeners.get("change", [])) == before + 1
    assert len(event_bus._listeners.get("change", [])) == before
    off = make_app(DATABASE_URL=ADMIN_URL)  # no key: nothing is installed
    async with off.router.lifespan_context(off):
        assert len(event_bus._listeners.get("change", [])) == before
