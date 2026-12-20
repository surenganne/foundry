"""Daemon connection registry, agent cwd preferences (save/clear/list/options) and project create with agentCwds."""

import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy import select

from app.auth.context import UserAuthContext
from app.models.hooks import utcnow_ms
from app.models.schema import Agent, DaemonDirectoryRequest, ProjectAgentCwdPreference
from app.services import daemon_connection as dc
from tests.test_notifications import _client
from tests.test_project_groups import SF, _world


async def _agent(sf: SF, w: Any, owner: str, name: str = "Bot") -> str:
    a = str(uuid.uuid4())
    async with sf() as s, s.begin():
        s.add(Agent(uuid=a, companyUuid=w.c, name=name, ownerUuid=owner, roles=["developer_agent"], permissions=[]))
    return a


async def _register(
    sf: SF, w: Any, agent: str, host: str = "h1", cwd: str | None = "/work", **kw: Any
) -> dc.ConnectionHandle:
    async with sf() as s:
        got = await dc.register_connection(
            s, w.c, agent, dc.SelfReport(client_type="claude_code", host=host, cwd=cwd, **kw)
        )
    assert isinstance(got, dc.ConnectionHandle)
    return got


async def _validation(sf: SF, w: Any, agent: str, conn: str, path: str | None, age: int = 0) -> str:
    """A completed daemon `validate` request, `age` seconds old."""
    uid = str(uuid.uuid4())
    done = utcnow_ms() - timedelta(seconds=age)
    async with sf() as s, s.begin():
        s.add(
            DaemonDirectoryRequest(
                uuid=uid,
                companyUuid=w.c,
                callerUserUuid=w.u[1],
                agentUuid=agent,
                targetConnectionUuid=conn,
                operation="validate",
                limit=1,
                status="success",
                deadlineAt=done + timedelta(seconds=15),
                completedAt=done,
                cwd=path,
                result={"normalizedPath": path} if path else None,
            )
        )
    return uid


async def test_register_conflict_and_views(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    agent = await _agent(sf, w, w.u[1], "Alpha")
    t0 = utcnow_ms().replace(microsecond=0)
    first = await _register(sf, w, agent, started_at=t0)
    again = await _register(sf, w, agent, started_at=t0)  # same daemon reconnecting: same row
    assert first.uuid == again.uuid
    async with sf() as s:  # a different live daemon on the same (agent, host, cwd): refused
        other = await dc.register_connection(
            s,
            w.c,
            agent,
            dc.SelfReport(client_type="codex", host="h1", cwd="/work", started_at=t0 + timedelta(seconds=5)),
        )
        assert isinstance(other, dc.ConnectionConflict)
        assert await dc.register_connection(s, w.c, agent, dc.SelfReport(client_type="bogus")) is None
        views = await dc.list_connections_for_owner(s, w.c, w.u[1])
        assert [(v["agentName"], v["effectiveStatus"], v["host"]) for v in views] == [("Alpha", "online", "h1")]
        assert await dc.list_connections_for_owner(s, w.c, w.u[2]) == []
        await dc.mark_disconnected(s, w.c, first)  # stale generation: fenced out, no effect
        assert (await dc.list_connections_for_agent(s, w.c, agent))[0]["effectiveStatus"] == "online"
        await dc.mark_disconnected(s, w.c, again)
        assert (await dc.list_connections_for_agent(s, w.c, agent))[0]["effectiveStatus"] == "offline"
        assert await dc.touch_connection(s, w.c, first, agent) is False
        assert await dc.touch_connection(s, w.c, again, agent) is True
        assert (await dc.list_connections_for_agent(s, w.c, agent))[0]["effectiveStatus"] == "online"
        instances = await dc.list_instances_for_agent(s, w.c, agent)
        assert [(i["host"], i["cwd"], i["online"]) for i in instances] == [("h1", "/work", True)]


async def test_preference_lifecycle_over_http(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    agent = await _agent(sf, w, w.u[1])
    conn = await _register(sf, w, agent)
    from tests.test_projects import create

    project = (await create(sf, w, 1, "P"))["uuid"]
    c, _ = await _client(sf, UserAuthContext(company_uuid=w.c, actor_uuid=w.u[1]))
    url = f"/api/projects/{project}/agent-cwds"
    async with c:
        opts = (await c.get("/api/projects/agent-cwd-options")).json()["data"]["agents"]
        assert opts[0]["agent"]["uuid"] == agent and opts[0]["preference"] is None
        assert opts[0]["onlineInstances"][0]["cwd"] == "/work"

        assert (await c.put(url, json={"agentUuid": agent})).status_code == 422
        stale = await _validation(sf, w, agent, conn.uuid, "/work/app", age=120)
        res = await c.put(url, json={"agentUuid": agent, "validationRequestUuid": stale})
        assert res.status_code == 409 and res.json()["error"]["code"] == "STALE_TARGET"

        fresh = await _validation(sf, w, agent, conn.uuid, "/work/app")
        saved = await c.put(url, json={"agentUuid": agent, "validationRequestUuid": fresh})
        pref = saved.json()["data"]["preference"]
        assert saved.status_code == 200 and (pref["host"], pref["cwd"]) == ("h1", "/work/app") and "id" not in pref
        listed = (await c.get(url)).json()["data"]["agents"]
        assert listed[0]["preference"]["status"] == "valid"

        cleared = await c.request("DELETE", url, json={"agentUuid": agent})
        assert cleared.json()["data"] == {"cleared": True}
        assert (await c.get(url)).json()["data"]["agents"][0]["preference"] is None

        # project create with agentCwds saves the preference for the creator
        again = await _validation(sf, w, agent, conn.uuid, "/work/new")
        cwds = [{"agentUuid": agent, "validationRequestUuid": again}]
        made = await c.post("/api/projects", json={"name": "Fresh", "agentCwds": cwds})
        assert made.status_code == 200
        async with sf() as s:
            rows = (await s.execute(select(ProjectAgentCwdPreference.cwd, ProjectAgentCwdPreference.projectUuid))).all()
            assert [r.cwd for r in rows if r.projectUuid == made.json()["data"]["uuid"]] == ["/work/new"]
        ghost = [{"agentUuid": agent, "validationRequestUuid": str(uuid.uuid4())}]
        bad = await c.post("/api/projects", json={"name": "X", "agentCwds": ghost})
        assert bad.status_code == 409 and bad.json()["error"]["details"] == {"agentUuid": agent}

        # other users cannot save against this agent
        c2, _ = await _client(sf, UserAuthContext(company_uuid=w.c, actor_uuid=w.u[2]))
        async with c2:
            fresh2 = await _validation(sf, w, agent, conn.uuid, "/work/x")
            nope = await c2.put(url, json={"agentUuid": agent, "validationRequestUuid": fresh2})
            assert nope.status_code == 404


async def test_directory_request_flow(session_factory: SF) -> None:
    from app.auth.context import AgentAuthContext
    from app.core.event_bus import control_event_name, event_bus

    sf = session_factory
    w = await _world(sf)
    agent = await _agent(sf, w, w.u[1])
    conn = await _register(sf, w, agent)
    seen: list[Any] = []
    off = event_bus.on(control_event_name(conn.uuid), seen.append)
    user, _ = await _client(sf, UserAuthContext(company_uuid=w.c, actor_uuid=w.u[1]))
    daemon, _ = await _client(
        sf,
        AgentAuthContext(
            company_uuid=w.c, actor_uuid=agent, agent_name="Bot", roles=[], permissions=[], owner_uuid=w.u[1]
        ),
    )
    try:
        async with user, daemon:
            body = {"operation": "roots", "agentUuid": agent, "targetConnectionUuid": conn.uuid}
            assert (await user.post("/api/daemon-directory-requests", json={"operation": "list"})).status_code == 422
            offline = await user.post("/api/daemon-directory-requests", json={**body, "targetConnectionUuid": "nope"})
            assert offline.status_code == 409 and offline.json()["error"]["code"] == "HOST_OFFLINE"
            made = (await user.post("/api/daemon-directory-requests", json=body)).json()["data"]["request"]
            assert made["status"] == "pending" and "id" not in made and seen[0]["command"] == "browse_directory"

            report = {"requestUuid": made["uuid"], "connectionUuid": conn.uuid, "status": "succeeded"}
            empty = (await daemon.post("/api/daemon/directory-request/report", json={**report, "roots": []})).json()
            assert empty["data"]["request"]["errorCode"] == "INTERNAL_ERROR"  # a roots answer needs real roots
            again = await daemon.post("/api/daemon/directory-request/report", json={**report, "roots": ["/w"]})
            assert again.status_code == 404  # already completed

            second = (await user.post("/api/daemon-directory-requests", json=body)).json()["data"]["request"]
            ok = {**report, "requestUuid": second["uuid"], "roots": ["/w"]}
            done = (await daemon.post("/api/daemon/directory-request/report", json=ok)).json()["data"]["request"]
            assert done["status"] == "success" and done["result"]["roots"] == ["/w"]
            polled = (await user.get(f"/api/daemon-directory-requests/{second['uuid']}")).json()["data"]["request"]
            assert polled["status"] == "success"
            assert (await user.get(f"/api/daemon-directory-requests/{uuid.uuid4()}")).status_code == 404
            assert (await user.post("/api/daemon/directory-request/report", json=ok)).status_code == 403
    finally:
        off()


async def test_project_settings_saves_name_and_cwds_together(session_factory: SF) -> None:
    from tests.test_projects import create

    sf = session_factory
    w = await _world(sf)
    agent = await _agent(sf, w, w.u[1])
    other = await _agent(sf, w, w.u[1], "Other")
    conn = await _register(sf, w, agent)
    project = (await create(sf, w, 1, "Old"))["uuid"]
    c, _ = await _client(sf, UserAuthContext(company_uuid=w.c, actor_uuid=w.u[1]))
    url = f"/api/projects/{project}/settings"

    fresh = await _validation(sf, w, agent, conn.uuid, "/srv/app")
    ok = await c.put(
        url,
        json={
            "name": " New ",
            "agentCwds": {"upserts": [{"agentUuid": agent, "validationRequestUuid": fresh}], "clears": []},
        },
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["data"]["name"] == "New"
    prefs = (await c.get(f"/api/projects/{project}/agent-cwds")).json()["data"]["agents"]
    assert any(a["agent"]["uuid"] == agent and a["preference"]["cwd"] == "/srv/app" for a in prefs)

    stale = await _validation(sf, w, other, conn.uuid, "/x", age=600)  # also not this agent's connection
    bad = await c.put(
        url, json={"name": "Changed", "agentCwds": {"upserts": [{"agentUuid": other, "validationRequestUuid": stale}]}}
    )
    assert bad.status_code == 409 and bad.json()["error"]["details"] == {"agentUuid": other}
    assert (await c.get(f"/api/projects/{project}")).json()["data"]["name"] == "New"  # nothing applied

    cleared = await c.put(url, json={"agentCwds": {"upserts": [], "clears": [agent]}})
    assert cleared.status_code == 200
    async with sf() as s:
        left = (
            await s.execute(select(ProjectAgentCwdPreference).where(ProjectAgentCwdPreference.projectUuid == project))
        ).all()
        assert left == []
    dup = {"upserts": [{"agentUuid": agent, "validationRequestUuid": fresh}], "clears": [agent]}
    assert (await c.put(url, json={"agentCwds": dup})).status_code == 422
