"""Daemon sessions read routes: owner scoping, paging, current backend id, first instruction, transcript windows.
Module under test: app/services/daemon_sessions.py + app/api/daemon_sessions.py. No other tests cover them.
Data is synthetic (random UUIDs, example text); the wake-error blob carries a fake `fnd_` token to prove redaction.
"""

import uuid
from datetime import timedelta
from typing import Any

from app.auth.context import UserAuthContext
from app.models.hooks import utcnow_ms
from app.models.schema import Agent, DaemonSession, DaemonSessionTurn, DaemonTranscriptMessage
from tests.test_notifications import _client
from tests.test_project_groups import SF, _world


def _uid() -> str:
    return str(uuid.uuid4())


async def test_daemon_sessions_read(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    mine, theirs = _uid(), _uid()
    now = utcnow_ms()

    def sess(agent: str, name: str, age: int) -> DaemonSession:
        at = now - timedelta(minutes=age)
        return DaemonSession(uuid=_uid(), companyUuid=w.c, agentUuid=agent, sessionId=name, lastTurnAt=at)

    s1, s2, s_other = sess(mine, "s1", 0), sess(mine, "s2", 5), sess(theirs, "s3", 1)

    def turn(s: DaemonSession, seq: int, trigger: str, prompt: str | None, backend: str | None, **kw: Any) -> Any:
        return DaemonSessionTurn(
            uuid=_uid(), sessionUuid=s.uuid, seq=seq, trigger=trigger, promptText=prompt, backendSessionId=backend, **kw
        )

    t1 = turn(s1, 1, "human_instruction", "do X", "b1")
    t2 = turn(s1, 2, "research_requested", "[Foundry Tracker Research] dig", "b-research")
    ok_wake = {"kind": "startup", "source": "claude", "message": "boom fnd_secret123 Bearer abc.def"}
    t3 = turn(s1, 3, "human_instruction", "then Y", "b3", wakeError=ok_wake)
    t4 = turn(s1, 4, "human_instruction", "again", None, wakeError={**ok_wake, "extra": 1})
    msgs = [
        DaemonTranscriptMessage(uuid=_uid(), turnUuid=t1.uuid, role="assistant", text_="done X", seq=1),
        DaemonTranscriptMessage(uuid=_uid(), turnUuid=t1.uuid, role="assistant", text_="more", seq=2),
    ]
    async with sf() as s, s.begin():
        for a, owner in ((mine, w.u[1]), (theirs, w.u[2])):
            s.add(Agent(uuid=a, companyUuid=w.c, name="Bot", ownerUuid=owner, roles=[], permissions=[]))
        s.add_all([s1, s2, s_other, t1, t2, t3, t4, *msgs])

    c, _ = await _client(sf, UserAuthContext(company_uuid=w.c, actor_uuid=w.u[1]))
    async with c:
        idx = (await c.get("/api/daemon-sessions?view=agents")).json()["data"]["agents"]
        assert [(a["agentUuid"], a["sessionCount"]) for a in idx] == [(mine, 2)]

        data = (await c.get("/api/daemon-sessions")).json()["data"]["sessions"]
        assert [x["sessionId"] for x in data] == ["s1", "s2"]
        assert data[0]["backendSessionId"] == "b3" and data[0]["firstInstruction"] == "do X"
        assert data[1]["firstInstruction"] is None and data[1]["originOnline"] is False

        base = f"/api/daemon-sessions?agentUuid={mine}"
        page = (await c.get(f"{base}&limit=1")).json()["data"]
        assert [x["sessionId"] for x in page["sessions"]] == ["s1"] and page["hasMore"]
        assert page["nextCursor"] == s1.uuid
        nxt = (await c.get(f"{base}&limit=1&before={s1.uuid}")).json()["data"]
        assert [x["sessionId"] for x in nxt["sessions"]] == ["s2"] and not nxt["hasMore"]
        gone = (await c.get(f"{base}&before={_uid()}")).json()["data"]
        assert gone == {"sessions": [], "nextCursor": None, "hasMore": False}
        assert (await c.get(f"/api/daemon-sessions?agentUuid={theirs}")).json()["data"]["sessions"] == []
        assert len((await c.get(f"{base}&limit=abc")).json()["data"]["sessions"]) == 2

        assert (await c.get(f"/api/daemon-sessions/{s_other.uuid}")).status_code == 404
        detail = (await c.get(f"/api/daemon-sessions/{s1.uuid}")).json()["data"]
        assert [x["seq"] for x in detail["turns"]] == [1, 2, 3, 4] and not detail["hasMore"]
        first = detail["turns"][0]["messages"]
        assert [m["text"] for m in first] == ["do X", "done X", "more"] and first[0]["uuid"].startswith("synthetic:")
        assert detail["turns"][1]["messages"] == []  # research prompts are not rendered as chat
        wake = {x["seq"]: x["wakeError"] for x in detail["turns"]}
        assert wake[3]["message"] == "boom [redacted] Bearer [redacted]" and wake[4] is None

        newest = (await c.get(f"/api/daemon-sessions/{s1.uuid}?limit=2")).json()["data"]
        assert newest["hasMore"]
        assert [m["text"] for t in newest["turns"] for m in t["messages"]] == ["then Y", "again"]
        cursor = f"beforeTurnSeq={newest['oldestTurnSeq']}&beforeMsgSeq={newest['oldestMsgSeq']}"
        older = (await c.get(f"/api/daemon-sessions/{s1.uuid}?limit=2&{cursor}")).json()["data"]
        assert older["turns"][-1]["seq"] <= 3
