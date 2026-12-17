"""SseGate: ordered delivery, revocation by account-access event, lease expiry (port of src/lib/sse-auth.ts).

Callers: pytest. No database; identities are synthetic uuids.
"""

import asyncio

from app.core.events import publish_account_access_changed
from app.core.sse import SseGate

COMPANY, ACTOR = "c-1", "u-1"


def gate(validate: object, lease: float = 30.0) -> tuple[SseGate, list[str]]:
    cleaned: list[str] = []
    g = SseGate(
        validate,  # type: ignore[arg-type]
        lambda: cleaned.append("x"),
        company_uuid=COMPANY,
        actor_uuid=ACTOR,
        owner_uuid=None,
        is_agent=False,
        lease=lease,
    )
    return g, cleaned


async def drain(g: SseGate, count: int) -> list[str | None]:
    return [await asyncio.wait_for(g.out.get(), 2) for _ in range(count)]


async def test_frames_are_delivered_in_order_and_allowed_gate_is_honoured() -> None:
    async def ok() -> bool:
        return True

    g, _ = gate(ok)
    g.send("a")
    g.send("hidden", allowed=lambda: False)
    g.send("b")
    assert await drain(g, 2) == ["a", "b"]
    g.close()
    assert await drain(g, 1) == [None]


async def test_revocation_event_revalidates_and_closes_the_stream() -> None:
    state = {"valid": True}

    async def validate() -> bool:
        return state["valid"]

    g, cleaned = gate(validate)
    g.send("before")
    assert await drain(g, 1) == ["before"]
    state["valid"] = False
    publish_account_access_changed(COMPANY, user_uuid=ACTOR)
    g.send("after")  # must wait for the re-validation, then be dropped
    assert await drain(g, 1) == [None]
    assert g.closed and cleaned == ["x"]


async def test_other_identity_and_company_do_not_trigger_revalidation() -> None:
    calls = {"n": 0}

    async def validate() -> bool:
        calls["n"] += 1
        return True

    g, _ = gate(validate)
    await asyncio.sleep(0.05)
    baseline = calls["n"]
    publish_account_access_changed(COMPANY, user_uuid="someone-else")
    publish_account_access_changed("other-company", user_uuid=ACTOR)
    await asyncio.sleep(0.05)
    assert calls["n"] == baseline
    g.close()


async def test_lease_that_cannot_be_renewed_closes_the_stream() -> None:
    async def slow_invalid() -> bool:
        await asyncio.sleep(0.05)
        return False

    g, _ = gate(slow_invalid, lease=0.2)
    assert await drain(g, 1) == [None]
