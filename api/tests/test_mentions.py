"""@mention parsing, mention recording + wake notifications, and the mentionables routes."""

import uuid

from sqlalchemy import select, update

from app.auth.context import UserAuthContext
from app.models.schema import Agent, Mention, Notification, User
from app.services import mentions
from tests.test_notifications import _client
from tests.test_project_groups import SF, _world
from tests.test_projects import create

U1, U2 = str(uuid.uuid4()), str(uuid.uuid4())


def test_parse_pins_dedupe_and_snippet() -> None:
    text = f"hi @[Bob](user:{U1}) and @[Bot](agent:{U2}?cwd=%2Fw&host=h&runtime=1) @[Bob](user:{U1})"
    parsed = mentions.parse_mentions(text)
    assert [(m["type"], m["uuid"]) for m in parsed] == [("user", U1), ("agent", U2)]
    assert parsed[1]["pinnedCwd"] == "/w" and parsed[1]["pinnedHost"] == "h" and parsed[1]["runtimeCwd"] is True
    assert "pinnedHost" not in parsed[0]
    assert mentions.build_context_snippet(text).startswith("hi @Bob and @Bot")
    assert mentions.build_context_snippet("x" * 130) == "x" * 117 + "..."
    many = " ".join(f"@[n](user:{uuid.uuid4()})" for _ in range(15))
    assert len(mentions.parse_mentions(many)) == mentions.MAX_MENTIONS_PER_CONTENT


async def test_create_mentions_records_and_notifies(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    project = (await create(sf, w, 1, "P"))["uuid"]
    async with sf() as s, s.begin():
        await s.execute(update(User).where(User.uuid == w.u[2]).values(name="Bea"))
    content = f"ping @[Bea](user:{w.u[2]}) @[me](user:{w.u[1]}) @[ghost](user:{uuid.uuid4()})"
    async with sf() as s:
        await mentions.create_mentions(
            s,
            company=w.c,
            source_type="idea",
            source_uuid=str(uuid.uuid4()),
            content=content,
            actor_type="user",
            actor_uuid=w.u[1],
            project_uuid=project,
            entity_title="Title",
        )
    async with sf() as s:
        rows = (await s.execute(select(Mention).where(Mention.companyUuid == w.c))).scalars().all()
        notes = (await s.execute(select(Notification).where(Notification.companyUuid == w.c))).scalars().all()
    assert [r.mentionedUuid for r in rows] == [w.u[2]]  # self and unknown targets are dropped
    assert [(n.recipientUuid, n.action) for n in notes] == [(w.u[2], "mentioned")]
    assert notes[0].message.endswith('mentioned you: "ping @Bea @me @ghost"')


async def test_mentionables_routes(session_factory: SF) -> None:
    sf = session_factory
    w = await _world(sf)
    project = (await create(sf, w, 1, "P"))["uuid"]
    async with sf() as s, s.begin():
        await s.execute(update(User).where(User.uuid == w.u[2]).values(name="Beatrice"))
        s.add(Agent(companyUuid=w.c, name="beta-agent", roles=["pm_agent"], ownerUuid=w.u[1]))
    c, who = await _client(sf, UserAuthContext(company_uuid=w.c, actor_uuid=w.u[1]))
    empty = (await c.get("/api/mentionables")).json()["data"]
    assert [(m["type"], m["name"]) for m in empty] == [("agent", "beta-agent")]
    found = (await c.get("/api/mentionables", params={"q": "be"})).json()["data"]
    assert [(m["type"], m["name"]) for m in found] == [("agent", "beta-agent"), ("user", "Beatrice")]

    bad = await c.post("/api/mentionables/resolve", json={})
    assert bad.status_code == 400 and bad.json()["error"]["message"] == "Invalid mention resolution request"
    body = {"userUuids": [w.u[2]], "entityType": "idea", "entityUuid": str(uuid.uuid4())}
    assert (await c.post("/api/mentionables/resolve", json=body)).status_code == 404
    who["auth"] = UserAuthContext(company_uuid=w.d, actor_uuid=w.outsider)
    assert project  # cross-tenant callers never see another company's project
    assert (await c.get("/api/mentionables", params={"q": "bea"})).json()["data"] == []
