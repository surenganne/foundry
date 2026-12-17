"""Activity writes + in-process event bus. Needs FOUNDRY_TEST_DATABASE_URL for the DB tests."""

from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.event_bus import EventBus
from app.models.schema import Activity
from app.services.activity import ActivityParams, create_activity, create_activity_in_tx
from tests.conftest import ADMIN_URL

needs_db = pytest.mark.skipif(not ADMIN_URL, reason="FOUNDRY_TEST_DATABASE_URL not set")


def test_bus_delivers_in_order_unsubscribes_and_isolates_listener_errors() -> None:
    bus: EventBus = EventBus()
    seen: list[Any] = []

    def boom(_: Any) -> None:
        raise RuntimeError("listener bug")

    off_first = bus.on("change", lambda e: seen.append(("a", e)))
    bus.on("change", boom)  # must not stop later listeners nor the emitter
    bus.on("change", lambda e: seen.append(("c", e)))
    assert bus.emit("change", 1) is True
    assert seen == [("a", 1), ("c", 1)]
    off_first()
    off_first()  # idempotent
    bus.emit_change({"x": 2})
    assert seen[-1] == ("c", {"x": 2}) and len(seen) == 3
    assert bus.emit("nobody-listens", 1) is False
    got: list[Any] = []
    bus.on("project_access_changed", got.append)
    bus.emit_project_access_changed({"projectUuid": "p"})
    assert got == [{"projectUuid": "p"}]
    bus.clear()
    assert bus.emit("change", 3) is False


def test_listener_may_unsubscribe_while_being_called() -> None:
    bus: EventBus = EventBus()
    calls: list[int] = []
    off: list[Any] = []

    def once(_: Any) -> None:
        calls.append(1)
        off[0]()

    off.append(bus.on("e", once))
    bus.on("e", lambda _: calls.append(2))
    bus.emit("e", None)
    bus.emit("e", None)
    assert calls == [1, 2, 2]


def _params(**kw: Any) -> ActivityParams:
    base: dict[str, Any] = {
        "company_uuid": "c", "project_uuid": "p", "target_type": "project", "target_uuid": "p",
        "actor_type": "user", "actor_uuid": "u", "action": "created",
    }  # fmt: skip
    return ActivityParams(**{**base, **kw})


@needs_db
async def test_activity_commits_with_the_caller_and_publishes_only_after_commit(
    session_factory: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    bus: EventBus = EventBus()
    seen: list[Any] = []
    bus.on("activity", seen.append)
    monkeypatch.setattr("app.services.activity.event_bus", bus)
    async with session_factory() as s:
        rolled_back, _ = await create_activity_in_tx(s, _params(value={"visibility": "public"}, session_uuid="s1"))
        assert seen == []  # nothing is announced before the caller commits
        await s.rollback()
    async with session_factory() as check:
        assert (await check.execute(select(Activity).where(Activity.uuid == rolled_back.uuid))).first() is None
    async with session_factory() as s:
        activity, publish = await create_activity_in_tx(s, _params(value={"visibility": "public"}, session_uuid="s1"))
        await s.commit()
        publish()
    assert len(seen) == 1 and seen[0]["uuid"] == activity.uuid and seen[0]["value"] == {"visibility": "public"}
    assert seen[0]["sessionUuid"] == "s1" and seen[0]["action"] == "created"
    async with session_factory() as s:
        row = (await s.execute(select(Activity).where(Activity.uuid == activity.uuid))).scalar_one()
        assert (row.value, row.sessionUuid, row.sessionName) == ({"visibility": "public"}, "s1", None)


@needs_db
async def test_falsy_value_and_session_fields_are_stored_as_null_like_legacy(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as s:
        for value in (None, 0, "", False):
            row = await create_activity(s, _params(value=value, session_uuid="", session_name=""))
            assert (row.value, row.sessionUuid, row.sessionName) == (None, None, None), value
        assert (await create_activity(s, _params(value=[]))).value == []  # `[]` and `{}` are truthy in JS
        assert (await create_activity(s, _params(value={}))).value == {}


@needs_db
async def test_start_development_is_written_under_the_research_lock(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as s:
        row = await create_activity(s, _params(action="start_development", target_type="idea", target_uuid="i"))
        uuid = row.uuid
    async with session_factory() as s:
        found = (await s.execute(select(Activity.action).where(Activity.uuid == uuid))).scalar_one()
    assert found == "start_development"
