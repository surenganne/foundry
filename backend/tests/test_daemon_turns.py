"""Daemon turn lifecycle + heartbeat route. Modules under test: app/services/daemon_turns.py, app/api/daemon.py.
No other tests cover them. Data is synthetic (random UUIDs, example text, fake usage numbers).
"""

import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy import select, update

from app.auth.context import AgentAuthContext, UserAuthContext
from app.core.event_bus import control_event_name, event_bus
from app.models.hooks import utcnow_ms
from app.models.schema import Agent, DaemonConnection, DaemonExecution, DaemonSession, DaemonSessionTurn
from app.services import daemon_turns
from tests.test_notifications import _client
from tests.test_project_groups import SF, _world


def _uid() -> str:
    return str(uuid.uuid4())


class World:
    def __init__(self, company: str, owner: str) -> None:
        self.company, self.owner = company, owner
        self.agent, self.conn = _uid(), _uid()


async def _seed(sf: SF, *, last_seen_age: timedelta = timedelta(), **session_kw: Any) -> tuple[World, DaemonSession]:
    w = await _world(sf)
    world = World(w.c, w.u[1])
    now = utcnow_ms()
    ds = DaemonSession(
        uuid=_uid(),
        companyUuid=w.c,
        agentUuid=world.agent,
        sessionId="s",
        originConnectionUuid=world.conn,
        **session_kw,
    )
    async with sf() as s, s.begin():
        s.add(Agent(uuid=world.agent, companyUuid=w.c, name="Bot", ownerUuid=world.owner, roles=[], permissions=[]))
        s.add(
            DaemonConnection(
                uuid=world.conn,
                companyUuid=w.c,
                agentUuid=world.agent,
                clientType="claude",
                host="h",
                cwd="/w",
                connectedAt=now,
                lastSeenAt=now - last_seen_age,
            )
        )
        s.add(ds)
    return world, ds


def _turn(ds: DaemonSession, seq: int, trigger: str = "human_instruction", prompt: str | None = "do", **kw: Any) -> Any:
    return DaemonSessionTurn(uuid=_uid(), sessionUuid=ds.uuid, seq=seq, trigger=trigger, promptText=prompt, **kw)


async def _row(sf: SF, model: Any, uuid_: str) -> Any:
    stmt = select(model).where(model.uuid == uuid_).execution_options(populate_existing=True)
    async with sf() as s:
        return (await s.execute(stmt)).scalar_one()


async def test_advance_turn_lifecycle(session_factory: SF) -> None:
    sf = session_factory
    world, ds = await _seed(sf)
    t1, t2, t_cli = _turn(ds, 1), _turn(ds, 2, backendSessionId="x"), _turn(ds, 3, "cli_session")
    t_research = _turn(ds, 4, "research_requested", "[Foundry Tracker Research] q")
    async with sf() as s, s.begin():
        s.add_all([t1, t2, t_cli, t_research])
    seen: list[str] = []
    names = (daemon_turns.SESSION_ACTIVITY_EVENT_NAME, daemon_turns.transcript_event_name(ds.uuid))

    def listen(name: str) -> Any:
        return event_bus.on(name, lambda p: seen.append(f"{name}:{p.get('type', p.get('trigger'))}"))

    offs = [listen(n) for n in names]
    try:
        async with sf() as s:
            started = await daemon_turns.advance_turn(s, t1.uuid, "running", started_at=utcnow_ms())
            assert started["ok"] and started["turn"]["status"] == "running"
            usage = {"inputTokens": 10, "outputTokens": 5, "source": "claude"}
            ended = await daemon_turns.advance_turn(s, t1.uuid, "ended", ended_at=utcnow_ms(), usage=usage)
            assert ended["ok"] and ended["turn"]["usage"]["inputTokens"] == 10
            again = await daemon_turns.advance_turn(s, t1.uuid, "running")
            assert again == {"ok": False, "reason": "invalid_transition", "from": "ended", "to": "running"}
            assert (await daemon_turns.advance_turn(s, _uid(), "running"))["reason"] == "not_found"
            assert (await daemon_turns.advance_turn(s, t_cli.uuid, "running"))["from"] == "cli_session"
            clash = await daemon_turns.advance_turn(s, t2.uuid, "running", backend_session_id="y")
            assert clash["reason"] == "backend_session_conflict"
            fence = {"companyUuid": world.company, "agentUuid": world.agent, "originConnectionUuid": _uid()}
            assert (await daemon_turns.advance_turn(s, t2.uuid, "running", origin_fence=fence))["ok"] is False
            bound = await daemon_turns.advance_turn(s, t2.uuid, "running", backend_session_id="x")
            assert bound["ok"]
            research = await daemon_turns.advance_turn(s, t_research.uuid, "running")
            assert research["from"] == "research_stage_changed"
    finally:
        for off in offs:
            off()
    row = await _row(sf, DaemonSession, ds.uuid)
    assert (row.totalInputTokens, row.totalOutputTokens) == (10, 5)
    assert (await _row(sf, DaemonSessionTurn, t_research.uuid)).interruptedReason == "research_stage_changed"
    assert "session_activity:session_started" in seen and "session_activity:session_ended" in seen


async def test_lease_expiry_drains_queue_and_orphans_converge(session_factory: SF) -> None:
    sf = session_factory
    now = utcnow_ms()
    world, ds = await _seed(sf, cliLeaseHolder="h", cliLeaseExpiresAt=now - timedelta(seconds=5))
    cli, queued = _turn(ds, 1, "cli_session", None, status="running"), _turn(ds, 2)
    async with sf() as s, s.begin():
        s.add_all([cli, queued])
    pings: list[dict[str, Any]] = []
    off = event_bus.on(control_event_name(world.conn), pings.append)
    try:
        async with sf() as s:
            lapsed = await _row(sf, DaemonSession, ds.uuid)
            assert await daemon_turns.drain_expired_cli_leases(s, world.company, [lapsed]) == 1
    finally:
        off()
    assert (await _row(sf, DaemonSession, ds.uuid)).cliLeaseHolder is None
    assert (await _row(sf, DaemonSessionTurn, cli.uuid)).status == "ended"
    assert (await _row(sf, DaemonSessionTurn, queued.uuid)).drainedAt is not None
    assert [(p["command"], p["turnUuid"]) for p in pings] == [("deliver_turn", queued.uuid)]

    stale_world, stale_ds = await _seed(sf, last_seen_age=timedelta(minutes=10))
    running = _turn(stale_ds, 1, status="running")
    async with sf() as s, s.begin():
        s.add(running)
    client, _ = await _client(sf, UserAuthContext(company_uuid=stale_world.company, actor_uuid=stale_world.owner))
    async with client:
        detail = (await client.get(f"/api/daemon-sessions/{stale_ds.uuid}")).json()["data"]
    only = detail["turns"][0]
    assert (only["status"], only["interruptedReason"]) == ("interrupted", "offline")


async def test_connection_heartbeat(session_factory: SF) -> None:
    sf = session_factory
    now = utcnow_ms()
    world, ds = await _seed(sf, cliLeaseHolder="h", cliLeaseExpiresAt=now - timedelta(seconds=5))
    cli = _turn(ds, 1, "cli_session", None, status="running")
    async with sf() as s, s.begin():
        s.add(cli)
    conn = await _row(sf, DaemonConnection, world.conn)
    stamp = conn.connectedAt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{conn.connectedAt.microsecond // 1000:03d}Z"
    agent_ctx = AgentAuthContext(company_uuid=world.company, actor_uuid=world.agent, agent_name="Bot")
    c, who = await _client(sf, agent_ctx)
    url = "/api/daemon/connection-heartbeat"
    async with c:
        ok = await c.post(url, json={"connectionUuid": world.conn, "connectedAt": stamp})
        assert ok.status_code == 200 and ok.json()["data"] == {"acknowledged": True}
        assert (await _row(sf, DaemonSessionTurn, cli.uuid)).status == "ended"  # sweep released the lapsed lease
        old = await c.post(url, json={"connectionUuid": world.conn, "connectedAt": "2001-01-01T00:00:00Z"})
        assert old.status_code == 404
        bad = await c.post(url, json={"connectedAt": "nope"})
        assert bad.status_code == 422
        assert bad.json()["error"]["details"]["fieldErrors"] == {
            "connectionUuid": ["Invalid input: expected string, received undefined"],
            "connectedAt": ["Invalid ISO datetime"],
        }
        who["auth"] = UserAuthContext(company_uuid=world.company, actor_uuid=world.owner)
        assert (await c.post(url, json={})).status_code == 401


async def test_transcript_append(session_factory: SF) -> None:
    sf = session_factory
    world, ds = await _seed(sf)
    running = _turn(ds, 1, status="running")
    scoped = DaemonSession(
        uuid=_uid(), companyUuid=world.company, agentUuid=world.agent, sessionId="task:T1", directIdeaUuid="idea-1"
    )
    scoped_turn = _turn(scoped, 1, status="running")
    async with sf() as s, s.begin():
        s.add_all([running, scoped, scoped_turn])
    agent_ctx = AgentAuthContext(company_uuid=world.company, actor_uuid=world.agent, agent_name="Bot")
    c, who = await _client(sf, agent_ctx)
    url = "/api/daemon/transcript"
    hello = [{"role": "user", "text": "hi"}, {"role": "assistant", "text": "  "}, {"role": "assistant", "text": "yo"}]
    async with c:
        first = (await c.post(url, json={"turnUuid": running.uuid, "messages": hello})).json()["data"]
        assert (first["appended"], first["stored"]) == (2, 2) and [m["seq"] for m in first["messages"]] == [1, 2]
        by_session = (await c.post(url, json={"sessionId": "s", "messages": hello[:1]})).json()["data"]
        assert by_session["messages"][0]["seq"] == 3 and by_session["stored"] == 3
        legacy = (await c.post(url, json={"sessionId": "idea-1", "messages": hello[:1]})).json()["data"]
        assert legacy["appended"] == 1  # resolved to the task-scoped child session's running turn
        both = await c.post(url, json={"turnUuid": "a", "sessionId": "b", "messages": []})
        assert both.json()["error"]["details"]["formErrors"] == ["Provide exactly one of turnUuid or sessionId"]
        bad = await c.post(url, json={"turnUuid": "a", "messages": [{"role": "system", "text": "x"}]})
        assert bad.status_code == 422 and "messages" in bad.json()["error"]["details"]["fieldErrors"]
        assert (await c.post(url, json={"turnUuid": _uid(), "messages": hello})).status_code == 404
        flood = [{"role": "user", "text": f"m{i}"} for i in range(205)]
        capped = (await c.post(url, json={"turnUuid": running.uuid, "messages": flood})).json()["data"]
        assert capped["appended"] == 205 and capped["stored"] == 200  # oldest overflow trimmed
        who["auth"] = UserAuthContext(company_uuid=world.company, actor_uuid=world.owner)
        assert (await c.post(url, json={"turnUuid": "x", "messages": []})).status_code == 404


async def test_turn_advance_for_wake(session_factory: SF) -> None:
    sf = session_factory
    world, ds = await _seed(sf, directIdeaUuid="idea-1")
    p1, p2, p3, p4, p5 = (_turn(ds, i) for i in range(1, 6))
    op = _turn(ds, 6, "idea_creation_requested", None, operationPayload={"version": 1, "kind": "bogus"})
    async with sf() as s, s.begin():
        s.add_all([p1, p2, p3, p4, p5, op])
    agent_ctx = AgentAuthContext(company_uuid=world.company, actor_uuid=world.agent, agent_name="Bot")
    c, who = await _client(sf, agent_ctx)
    url = "/api/daemon/turn-advance"
    base = {"connectionUuid": world.conn, "sessionId": "s"}
    async with c:
        merged = await c.post(url, json={**base, "status": "running", "coalescedCount": 3})
        assert merged.status_code == 200 and merged.json()["data"]["turn"]["uuid"] == p1.uuid  # FIFO head
        assert [(await _row(sf, DaemonSessionTurn, x.uuid)).status for x in (p2, p3, p4)] == [
            "merged",
            "merged",
            "pending",
        ]
        done = {**base, "status": "ended", "turnUuid": p1.uuid, "usage": {"inputTokens": 3, "source": "claude"}}
        first = await c.post(url, json=done)
        assert first.status_code == 200 and first.json()["data"]["turn"]["status"] == "ended"
        assert (await c.post(url, json=done)).status_code == 200  # idempotent terminal replay
        early = await c.post(url, json={**base, "status": "ended", "turnUuid": p4.uuid})
        assert early.status_code == 409 and "pending" in early.json()["error"]["message"]
        bound = await c.post(url, json={**base, "status": "running", "turnUuid": p5.uuid, "backendSessionId": "b-1"})
        assert bound.status_code == 200
        clash = await c.post(url, json={**base, "status": "ended", "turnUuid": p5.uuid, "backendSessionId": "b-2"})
        assert clash.status_code == 409 and "Backend session" in clash.json()["error"]["message"]
        bad_op = await c.post(url, json={**base, "status": "running", "turnUuid": op.uuid})
        assert bad_op.status_code == 409 and "operation payload" in bad_op.json()["error"]["message"]
        no_reason = await c.post(url, json={**base, "status": "interrupted"})
        assert no_reason.json()["error"]["details"]["fieldErrors"]["interruptedReason"] == [
            "interruptedReason is required with status=interrupted"
        ]
        other = await c.post(url, json={**base, "connectionUuid": _uid(), "status": "running"})
        assert other.status_code == 404
        exact = {**base, "status": "ended", "turnUuid": p5.uuid, "wakeRecoveryProtocol": 1, "admissionUuid": _uid()}
        assert (await c.post(url, json=exact)).status_code == 409  # exact protocol: never admitted
        assert (await c.post(url, json={})).status_code == 422
        who["auth"] = UserAuthContext(company_uuid=world.company, actor_uuid=world.owner)
        assert (await c.post(url, json={**base, "status": "running"})).status_code == 404


async def test_execution_state_and_control(session_factory: SF) -> None:
    sf = session_factory
    world, ds = await _seed(sf)
    running = _turn(ds, 1, status="running", prompt="  build   the thing ")
    async with sf() as s, s.begin():
        s.add(running)
    agent_ctx = AgentAuthContext(company_uuid=world.company, actor_uuid=world.agent, agent_name="Bot")
    c, who = await _client(sf, agent_ctx)
    state = "/api/daemon/execution-state"
    live = {"entityType": "daemon_session", "entityUuid": "s", "status": "running", "startedAt": "2030-01-01T00:00:00Z"}
    ghost = {"entityType": "task", "entityUuid": _uid(), "status": "running"}
    async with c:
        bad = await c.post(state, json={"connectionUuid": world.conn, "executions": [{"entityType": "nope"}]})
        assert bad.status_code == 422 and "executions" in bad.json()["error"]["details"]["fieldErrors"]
        assert (await c.post(state, json={"connectionUuid": _uid(), "executions": []})).status_code == 404
        first = await c.post(state, json={"connectionUuid": world.conn, "executions": [live, ghost]})
        assert first.json()["data"] == {"reconciled": 1}  # the unknown task is dropped before reconcile
        listed = (await c.get(f"{state}?connectionUuid={world.conn}")).json()["data"]["executions"]
        assert [(e["entityUuid"], e["status"], e["sessionId"]) for e in listed] == [("s", "running", "")]
        assert (await c.get(state)).status_code == 400

        who["auth"] = UserAuthContext(company_uuid=world.company, actor_uuid=world.owner)
        mine = (await c.get("/api/daemon/executions")).json()["data"]["executions"]
        assert [e["entityUuid"] for e in mine] == ["s"]

        pings: list[dict[str, Any]] = []
        off = event_bus.on(control_event_name(world.conn), pings.append)
        ctl = {
            "command": "interrupt",
            "targetConnectionUuid": world.conn,
            "entityType": "daemon_session",
            "entityUuid": "s",
        }
        try:
            stray = UserAuthContext(company_uuid=world.company, actor_uuid=_uid())
            who["auth"] = stray
            assert (await c.post("/api/daemon/control", json=ctl)).status_code == 403
            who["auth"] = UserAuthContext(company_uuid=world.company, actor_uuid=world.owner)
            assert (
                await c.post("/api/daemon/control", json={**ctl, "targetConnectionUuid": _uid()})
            ).status_code == 404
            done = await c.post("/api/daemon/control", json=ctl)
        finally:
            off()
        assert done.json()["data"] == {
            "dispatched": True,
            "settled": False,
        }  # a live execution is running: the daemon settles
        assert pings and pings[0]["command"] == "interrupt"

        who["auth"] = agent_ctx
        await c.post(state, json={"connectionUuid": world.conn, "executions": []})
        who["auth"] = UserAuthContext(company_uuid=world.company, actor_uuid=world.owner)
        settled = await c.post("/api/daemon/control", json=ctl)
        assert settled.json()["data"] == {"dispatched": True, "settled": True}
        assert (await _row(sf, DaemonSessionTurn, running.uuid)).interruptedReason == "user"
        assert (await c.get(f"{state}?connectionUuid={world.conn}")).json()["data"]["executions"] == []


async def _pending_client(sf: SF, world: World) -> Any:
    agent_ctx = AgentAuthContext(company_uuid=world.company, actor_uuid=world.agent, agent_name="Bot")
    return await _client(sf, agent_ctx)


async def test_pending_turns(session_factory: SF) -> None:
    sf = session_factory
    world, ds = await _seed(sf)
    other = DaemonSession(
        uuid=_uid(), companyUuid=world.company, agentUuid=world.agent, sessionId="s2", originConnectionUuid=_uid()
    )
    plain, done, cli = _turn(ds, 1), _turn(ds, 2, status="ended"), _turn(ds, 3, "cli_session", None)
    research = _turn(ds, 4, prompt="[Foundry Tracker Research] q")
    async with sf() as s, s.begin():
        s.add(other)
        await s.flush()
        s.add_all([plain, done, cli, research, _turn(other, 1)])
    c, who = await _pending_client(sf, world)
    url = "/api/daemon/pending-turns"
    async with c:
        res = await c.get(url, params={"connectionUuid": world.conn})
        assert res.status_code == 200
        turns = res.json()["data"]["turns"]
        assert [t["turnUuid"] for t in turns] == [plain.uuid]  # not ended, not cli, not another origin, no research
        assert turns[0]["sessionId"] == "s" and turns[0]["runtimeCwd"] is None and "wakeContext" not in turns[0]
        assert (await _row(sf, DaemonSessionTurn, research.uuid)).interruptedReason == "research_stage_changed"
        again = await c.get(url, params={"connectionUuid": world.conn, "wakeRecoveryProtocol": "1"})
        assert again.json()["data"]["wakeRecoveryProtocol"] == 1
        assert again.json()["data"]["turns"][0]["wakeContext"] is None
        assert (await c.get(url)).status_code == 400
        bad = await c.get(url, params={"connectionUuid": world.conn, "wakeRecoveryProtocol": "2"})
        assert bad.status_code == 400
        assert (await c.get(url, params={"connectionUuid": _uid()})).status_code == 404
        # an autonomous turn on a session with no resolvable entity is never delivered
        async with sf() as s, s.begin():
            s.add(_turn(ds, 5, "task_assigned", "gone"))
        res = await c.get(url, params={"connectionUuid": world.conn})
        assert [t["turnUuid"] for t in res.json()["data"]["turns"]] == []
        who["auth"] = UserAuthContext(company_uuid=world.company, actor_uuid=world.owner)
        assert (await c.get(url, params={"connectionUuid": world.conn})).status_code == 404


async def test_pending_turn_views(session_factory: SF, monkeypatch: Any) -> None:
    from app.services import daemon_pending

    async def allow(*_: Any) -> bool:
        return True

    monkeypatch.setattr(daemon_pending, "can_agent_receive_session_turn", allow)
    sf = session_factory
    world, ds = await _seed(sf, runtimeCwd="/session")
    op = _turn(ds, 1, "idea_creation_requested", "x", operationPayload={"version": 1})
    text = "Resumed after the previous run exited abnormally."
    execution = _uid()
    resume = _turn(ds, 2, "resume", text, executionUuid=execution)
    wake = _turn(ds, 3, wakeTargetConnectionUuid=world.conn, wakeRuntimeCwd="/wake")
    async with sf() as s, s.begin():
        s.add_all([op, resume, wake])
        s.add(
            DaemonExecution(
                uuid=execution,
                companyUuid=world.company,
                connectionUuid=world.conn,
                agentUuid=world.agent,
                entityType="task",
                entityUuid="t1",
                status="interrupted",
            )
        )
    c, _ = await _pending_client(sf, world)
    url = "/api/daemon/pending-turns"
    async with c:
        legacy = (await c.get(url, params={"connectionUuid": world.conn})).json()["data"]["turns"]
        assert [t["trigger"] for t in legacy] == ["human_instruction", "resume", "human_instruction"]
        assert "operationPayload" not in legacy[0]
        assert legacy[1]["resume"] == {"entityType": "task", "entityUuid": "t1", "resumedFrom": "crash"}
        assert [t["runtimeCwd"] for t in legacy] == ["/session", "/session", "/wake"]
        new = await c.get(url, params={"connectionUuid": world.conn, "operationProtocol": "1"})
        turns = new.json()["data"]["turns"]
        assert turns[0]["trigger"] == "idea_creation_requested" and turns[0]["operationPayload"] == {"version": 1}


def _exec(world: World, **kw: Any) -> DaemonExecution:
    kw.setdefault("status", "running")
    return DaemonExecution(
        uuid=_uid(),
        companyUuid=world.company,
        connectionUuid=world.conn,
        agentUuid=world.agent,
        entityType="task",
        entityUuid="t1",
        **kw,
    )


async def test_report_interrupt_and_resume(session_factory: SF) -> None:
    sf = session_factory
    world, _ds = await _seed(sf)
    ex = _exec(world)
    async with sf() as s, s.begin():
        s.add(ex)
    c, who = await _pending_client(sf, world)
    who["auth"] = UserAuthContext(company_uuid=world.company, actor_uuid=world.owner)  # the agent's owner
    body = {"connectionUuid": world.conn, "entityType": "task", "entityUuid": "t1"}
    commands: list[dict[str, Any]] = []
    off = event_bus.on(control_event_name(world.conn), commands.append)
    try:
        async with c:
            report, resume = "/api/daemon/report-interrupt", "/api/daemon/resume"
            bad = await c.post(report, json={"connectionUuid": "", "entityType": "x", "reason": "nope"})
            assert bad.status_code == 422
            assert set(bad.json()["error"]["details"]["fieldErrors"]) == {
                "connectionUuid",
                "entityType",
                "entityUuid",
                "reason",
            }
            assert (await c.post(report, json={**body, "reason": "user", "connectionUuid": _uid()})).status_code == 404
            assert (await c.post(report, json={**body, "entityUuid": "zz", "reason": "user"})).status_code == 404
            ok = await c.post(report, json={**body, "reason": "crash"})
            assert ok.status_code == 200 and ok.json()["data"] == {"recorded": True}
            row = await _row(sf, DaemonExecution, ex.uuid)
            assert (row.status, row.interruptedReason) == ("interrupted", "crash")
            # a stranger that is neither owner nor task:admin is refused
            who["auth"] = AgentAuthContext(company_uuid=world.company, actor_uuid=_uid(), agent_name="Other")
            assert (await c.post(resume, json=body)).status_code == 403
            who["auth"] = UserAuthContext(company_uuid=world.company, actor_uuid=world.owner)
            done = await c.post(resume, json=body)
            assert done.status_code == 200 and done.json()["data"] == {"resumed": True}
            row = await _row(sf, DaemonExecution, ex.uuid)
            assert (row.status, row.interruptedReason) == ("running", None)
            again = await c.post(resume, json=body)
            assert again.status_code == 400 and "not resumable (status=running, reason=none)" in again.text
            assert (await c.post(resume, json={**body, "entityUuid": "zz"})).status_code == 404
    finally:
        off()
    assert commands[-1]["command"] == "resume" and commands[-1]["resumeReason"] == "crash"
    assert "turnUuid" not in commands[-1]  # claude clients do not use resume turns


async def test_resume_creates_turn_for_hermes(session_factory: SF) -> None:
    sf = session_factory
    world, ds = await _seed(sf, runtimeCwd="/repo")
    ex = _exec(world, sessionId="s", status="interrupted", interruptedReason="user")
    old = _turn(ds, 1, "resume", "Resumed after an interrupt.")
    async with sf() as s, s.begin():
        s.add_all([ex, old])
        await s.execute(update(DaemonConnection).where(DaemonConnection.uuid == world.conn).values(clientType="hermes"))
    c, who = await _pending_client(sf, world)
    who["auth"] = UserAuthContext(company_uuid=world.company, actor_uuid=world.owner)
    commands: list[dict[str, Any]] = []
    off = event_bus.on(control_event_name(world.conn), commands.append)
    try:
        async with c:
            body = {"connectionUuid": world.conn, "entityType": "task", "entityUuid": "t1", "sessionId": "s"}
            res = await c.post("/api/daemon/resume", json=body)
            assert res.status_code == 200
    finally:
        off()
    assert (await _row(sf, DaemonSessionTurn, old.uuid)).status == "merged"  # superseded
    async with sf() as s:
        turns = (await s.execute(select(DaemonSessionTurn).where(DaemonSessionTurn.sessionUuid == ds.uuid))).scalars()
        new = [t for t in turns if t.status == "pending"]
    assert len(new) == 1 and new[0].seq == 2 and new[0].executionUuid == ex.uuid
    assert new[0].promptText == "Resumed after an interrupt."
    assert commands[-1]["turnUuid"] == new[0].uuid and commands[-1]["runtimeCwd"] == "/repo"
