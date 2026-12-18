"""GitHub pull-request linking: signature, UUID auto-link, manual link, refresh, dedupe, isolation, review queue.
Synthetic data only; GitHub is a fake transport injected into `app.integrations.github.transport`."""

import hashlib
import hmac
import json
import uuid
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from app.auth.context import AgentAuthContext, UserAuthContext
from app.integrations import github as gh
from app.integrations.crypto import Crypto
from app.models.schema import Activity, IntegrationConnection, Task, TaskPullRequest
from tests.conftest import ADMIN_URL
from tests.test_integrations_api import admin, agent, api, foreign_admin, member
from tests.test_integrations_engine import CRYPTO, KEY, get
from tests.test_notifications import _client
from tests.test_project_groups import SF, _world
from tests.test_projects import create
from tests.test_tasks import _task

SECRET = "whsec-test-secret"
TOKEN = "test-token-not-real"


# ---- pure helpers (no database) ------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "url",
    [
        "http://github.com/o/r/pull/1",  # not https
        "https://gitlab.com/o/r/pull/1",
        "https://github.com.evil.test/o/r/pull/1",
        "https://api.github.com/o/r/pull/1",
        "https://user:pw@github.com/o/r/pull/1",  # userinfo
        "https://github.com:8443/o/r/pull/1",
        "https://github.com/o/r/pull/1/files",  # extra path
        "https://github.com/o/r/pulls/1",
        "https://github.com/o/r/issues/1",
        "https://github.com/o/r/pull/abc",
        "https://github.com/o/pull/1",
        "https://github.com/../r/pull/1",
        "https://github.com/o/r/pull/1234567890",
        "javascript:alert(1)",
        "",
    ],
)
def test_parse_pr_url_rejects(url: str) -> None:
    assert gh.parse_pr_url(url) is None


def test_parse_pr_url_accepts() -> None:
    assert gh.parse_pr_url("https://github.com/Acme-Inc/my.repo_1/pull/42") == ("Acme-Inc/my.repo_1", 42)
    assert gh.parse_pr_url(" https://GitHub.com/o/r/pull/7/?x=1#issuecomment-2 ") == ("o/r", 7)


def sign(body: bytes, secret: str = SECRET) -> dict[str, str]:
    return {"X-Hub-Signature-256": "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()}


def test_signature_accept_reject_tamper_missing() -> None:
    body = b'{"action":"opened"}'
    assert gh.verify_signature([SECRET], sign(body), body)
    assert gh.verify_signature(["other", SECRET], {k.lower(): v for k, v in sign(body).items()}, body)
    assert not gh.verify_signature([SECRET], sign(body, "wrong"), body)
    assert not gh.verify_signature([SECRET], sign(body), body + b" ")  # tampered body
    assert not gh.verify_signature([SECRET], {}, body)  # missing header
    assert not gh.verify_signature([SECRET], {"X-Hub-Signature-256": sign(body)["X-Hub-Signature-256"][7:]}, body)
    assert not gh.verify_signature([SECRET], {"X-Hub-Signature-256": "sha1=" + "0" * 40}, body)
    assert not gh.verify_signature([], sign(body), body)


def test_find_task_uuids_lowercase_canonical_only() -> None:
    a, b = str(uuid.uuid4()), str(uuid.uuid4())
    assert gh.find_task_uuids(f"fix {a}", None, f"task/{b}-x", a) == [a, b]
    assert gh.find_task_uuids(a.upper(), f"{a}0", f"0{a}") == []  # upper case / glued to more hex
    assert gh.find_task_uuids(f"{a}-fix-login") == [a]  # branch slug after the uuid is fine


def test_check_summary() -> None:
    def run(status: str, conclusion: str | None = None) -> dict[str, Any]:
        return {"status": status, "conclusion": conclusion}

    assert gh.summarize_check_runs([]) == "none"
    assert gh.summarize_check_runs([run("completed", "success"), run("completed", "skipped")]) == "passing"
    assert gh.summarize_check_runs([run("completed", "success"), run("in_progress")]) == "pending"
    assert gh.summarize_check_runs([run("queued"), run("completed", "failure")]) == "failing"
    assert gh.summarize_check_runs([run("completed", "timed_out")]) == "failing"
    assert gh.summarize_check_runs([run("completed", None)]) == "pending"  # unknown is never reported as passing
    assert gh.summarize_check_suite({"status": "completed", "conclusion": "success"}) == "passing"
    assert gh.worst_check(["passing", "none"]) == "passing" and gh.worst_check([]) == "none"


def test_review_summary() -> None:
    def rev(who: str, state: str) -> dict[str, Any]:
        return {"user": {"login": who}, "state": state}

    assert gh.summarize_reviews([]) == "none"
    assert gh.summarize_reviews([rev("a", "COMMENTED"), rev("b", "PENDING")]) == "none"  # comments are not a verdict
    assert gh.summarize_reviews([rev("a", "APPROVED"), rev("b", "APPROVED")]) == "approved"
    assert gh.summarize_reviews([rev("a", "APPROVED"), rev("b", "CHANGES_REQUESTED")]) == "changes_requested"
    assert gh.summarize_reviews([rev("a", "CHANGES_REQUESTED"), rev("a", "APPROVED")]) == "approved"  # latest wins
    assert gh.summarize_reviews([rev("a", "CHANGES_REQUESTED"), rev("a", "COMMENTED")]) == "changes_requested"
    assert gh.summarize_reviews([rev("a", "CHANGES_REQUESTED"), rev("a", "DISMISSED")]) == "none"
    assert gh.summarize_reviews([{"state": "APPROVED"}, {"user": None, "state": "APPROVED"}]) == "none"  # ghost user


# ---- database-backed -------------------------------------------------------------------------------------------------
pytestmark_db = pytest.mark.skipif(not ADMIN_URL, reason="FOUNDRY_TEST_DATABASE_URL not set")


class FakeGitHub:
    """Handler for httpx.MockTransport; `prs` maps number -> pull payload, `runs` maps sha -> check-run list."""

    def __init__(self) -> None:
        self.prs: dict[int, dict[str, Any]] = {}
        self.runs: dict[str, list[dict[str, Any]]] = {}
        self.reviews: dict[int, list[dict[str, Any]]] = {}
        self.calls: list[tuple[str, str]] = []
        self.status: dict[str, int] = {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.calls.append((request.method, path))
        assert request.url.host == "api.github.com" and request.headers["authorization"] == f"Bearer {TOKEN}"
        if path in self.status:
            return httpx.Response(self.status[path])
        if path == "/user":
            return httpx.Response(200, json={"login": "octo-test"})
        parts = path.strip("/").split("/")
        if parts[:1] == ["repos"] and parts[3] == "pulls" and parts[5:] == ["reviews"]:
            return httpx.Response(200, json=self.reviews.get(int(parts[4]), []))
        if parts[:1] == ["repos"] and parts[3] == "pulls" and int(parts[4]) in self.prs:
            return httpx.Response(200, json=self.prs[int(parts[4])])
        if parts[:1] == ["repos"] and parts[3] == "commits" and parts[5] == "check-runs":
            return httpx.Response(200, json={"total_count": 0, "check_runs": self.runs.get(parts[4], [])})
        return httpx.Response(404, json={"message": "Not Found"})


def pull(number: int, **kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "number": number, "title": "Add thing", "body": "", "state": "open", "merged": False, "draft": False,
        "user": {"login": "octo-test"}, "head": {"ref": "feature/x", "sha": "a" * 40},
    }  # fmt: skip
    return base | kw


@pytest.fixture
def fake_gh() -> Iterator[FakeGitHub]:
    fake = FakeGitHub()
    gh.transport = httpx.MockTransport(fake)
    yield fake
    gh.transport = None


async def world(sf: SF, *, visibility: str | None = None) -> SimpleNamespace:
    w = await _world(sf)
    w.project = (await create(sf, w, 0, "P", visibility=visibility))["uuid"]
    w.conn = str(uuid.uuid4())
    async with sf() as s, s.begin():
        s.add_all(
            [
                IntegrationConnection(
                    uuid=w.conn, companyUuid=w.c, provider="github", displayName="GitHub (octo-test)", status="active",
                    authType="token", credentialsEnc=CRYPTO.encrypt_json({"access_token": TOKEN}, w.conn), config={},
                    createdByUuid=w.u[0], webhookSecretEnc=CRYPTO.encrypt(SECRET, w.conn + ":wh"),
                ),
            ]
        )  # fmt: skip
        t = _task(w, w.project, "Task one", status="in_progress")
        s.add(t)
    w.task = t.uuid
    return w


async def deliver(
    c: httpx.AsyncClient, conn: str, event: str, payload: Any, *, delivery: str | None = None, secret: str = SECRET
) -> httpx.Response:
    body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    headers = {**sign(body, secret), "X-GitHub-Event": event, "X-GitHub-Delivery": delivery or str(uuid.uuid4())}
    return await c.post(f"/api/integrations/github/webhooks/{conn}", content=body, headers=headers)


def pr_event(number: int, task_uuid: str, action: str = "opened", repo: str = "acme/web", **kw: Any) -> dict[str, Any]:
    return {
        "action": action,
        "repository": {"full_name": repo},
        "pull_request": pull(number, head={"ref": f"task/{task_uuid}", "sha": "b" * 40}, **kw),
    }


async def rows(sf: SF, **where: Any) -> list[TaskPullRequest]:
    async with sf() as s:
        stmt = select(TaskPullRequest).order_by(TaskPullRequest.id)
        for k, v in where.items():
            stmt = stmt.where(getattr(TaskPullRequest, k) == v)
        return list((await s.execute(stmt)).scalars())


async def actions(sf: SF, task: str) -> list[str]:
    async with sf() as s:
        found = await s.execute(select(Activity.action).where(Activity.targetUuid == task).order_by(Activity.id))
        return [a for (a,) in found.all()]


@pytestmark_db
async def test_webhook_auto_link_update_merge_dedupe_and_status_untouched(session_factory: SF) -> None:
    sf = session_factory
    w = await world(sf)
    c, _, _ = await api(sf, admin(w))
    ok = await deliver(c, w.conn, "pull_request", pr_event(5, w.task), delivery="d-1")
    assert ok.status_code == 200 and ok.json()["data"] == {"updated": 1}
    (row,) = await rows(sf, companyUuid=w.c)
    assert (row.repo, row.number, row.state, row.merged, row.checks) == ("acme/web", 5, "open", False, "none")
    assert row.url == "https://github.com/acme/web/pull/5" and row.headBranch == f"task/{w.task}"

    dup = await deliver(
        c, w.conn, "pull_request", pr_event(5, w.task, "closed", state="closed", merged=True), delivery="d-1"
    )
    assert dup.json()["data"] == {"duplicate": True}  # same delivery id: ignored
    assert (await rows(sf))[0].merged is False

    merged = pr_event(5, w.task, "closed", state="closed", merged=True)
    assert (await deliver(c, w.conn, "pull_request", merged, delivery="d-2")).status_code == 200
    (row,) = await rows(sf)
    assert row.merged is True and row.state == "closed"
    await deliver(c, w.conn, "pull_request", merged, delivery="d-3")  # replay with a new id: no second activity
    assert await actions(sf, w.task) == ["pull_request_linked", "pull_request_merged"]
    assert (await get(sf, Task, uuid=w.task)).status == "in_progress"  # PR events never move a task

    # an existing link keeps updating even when the PR text no longer carries the uuid
    edited = pr_event(5, str(uuid.uuid4()), "edited", title="renamed", state="closed", merged=True)
    await deliver(c, w.conn, "pull_request", edited)
    assert (await rows(sf))[0].title == "renamed" and len(await rows(sf)) == 1


@pytestmark_db
async def test_auto_link_matches_title_body_branch_and_ignores_other_companies_and_unknown(session_factory: SF) -> None:
    sf = session_factory
    w = await world(sf)
    other = _task(w, str(uuid.uuid4()), "foreign task")
    other.companyUuid = w.d  # a task of ANOTHER company whose uuid is quoted in a PR
    async with sf() as s, s.begin():
        s.add(other)
        t2 = _task(w, w.project, "Task two")
        s.add(t2)
    c, _, _ = await api(sf, admin(w))
    payload = {
        "action": "opened", "repository": {"full_name": "acme/web"},
        "pull_request": pull(9, title=f"Fixes {t2.uuid}", body=f"also {other.uuid} and {uuid.uuid4()}"),
    }  # fmt: skip
    await deliver(c, w.conn, "pull_request", payload)
    await deliver(c, w.conn, "pull_request", {**payload, "pull_request": pull(10, body=w.task)})
    await deliver(c, w.conn, "pull_request", {**payload, "pull_request": pull(11, title="no uuid at all")})
    assert [(r.taskUuid, r.number) for r in await rows(sf)] == [(t2.uuid, 9), (w.task, 10)]
    assert await rows(sf, taskUuid=other.uuid) == []


@pytestmark_db
async def test_webhook_rejections_ping_unknown_event_bad_json_size(session_factory: SF) -> None:
    sf = session_factory
    w = await world(sf)
    c, _, _ = await api(sf, admin(w))
    body = json.dumps(pr_event(1, w.task)).encode()
    url = f"/api/integrations/github/webhooks/{w.conn}"
    assert (await c.post(url, content=body, headers={"X-GitHub-Event": "pull_request"})).status_code == 401
    assert (await deliver(c, w.conn, "pull_request", pr_event(1, w.task), secret="nope")).status_code == 401
    assert (await deliver(c, str(uuid.uuid4()), "pull_request", pr_event(1, w.task))).status_code == 401
    other_company = await api(sf, foreign_admin(w))  # signature gate does not depend on the caller
    assert (await deliver(other_company[0], w.conn, "pull_request", pr_event(1, w.task), secret="x")).status_code == 401
    tampered = {**sign(body), "X-GitHub-Event": "pull_request"}
    assert (await c.post(url, content=body + b" ", headers=tampered)).status_code == 401
    assert await rows(sf) == []
    assert (await deliver(c, w.conn, "ping", {"zen": "x"})).json()["data"] == {"pong": True}
    assert (await deliver(c, w.conn, "star", {"a": 1})).json()["data"] == {"ignored": True}
    assert (await deliver(c, w.conn, "pull_request", b"{not json")).status_code == 400
    assert (await deliver(c, w.conn, "pull_request", b"[1]")).status_code == 400
    assert (await deliver(c, w.conn, "pull_request", {"action": "opened"})).json()["data"] == {"updated": 0}
    big = b" " * (2 * 1024 * 1024 + 1)
    assert (await deliver(c, w.conn, "pull_request", big)).status_code == 413
    # the generic tracker webhook route never accepts a github connection
    assert (await c.post(f"/api/integrations/webhooks/{w.conn}", content=body, headers=sign(body))).status_code == 401
    async with sf() as s:
        assert (await s.execute(select(IntegrationConnection))).scalars().first() is not None


@pytestmark_db
async def test_check_suite_recomputes_checks(session_factory: SF) -> None:
    sf = session_factory
    w = await world(sf)
    c, _, _ = await api(sf, admin(w))
    await deliver(c, w.conn, "pull_request", pr_event(5, w.task))  # head sha "b"*40

    def suite(status: str, conclusion: str | None, sha: str = "b" * 40, n: int = 5) -> dict[str, Any]:
        return {
            "action": "completed",
            "repository": {"full_name": "acme/web"},
            "check_suite": {
                "status": status, "conclusion": conclusion, "head_sha": sha, "pull_requests": [{"number": n}],
            },
        }  # fmt: skip

    await deliver(c, w.conn, "check_suite", suite("in_progress", None))
    assert (await rows(sf))[0].checks == "pending"
    await deliver(c, w.conn, "check_suite", suite("completed", "failure"))
    assert (await rows(sf))[0].checks == "failing"
    await deliver(c, w.conn, "check_suite", suite("completed", "success"))  # another suite, same commit: sticky
    assert (await rows(sf))[0].checks == "failing"
    await deliver(c, w.conn, "check_suite", suite("completed", "success", sha="c" * 40))  # new commit resets
    assert (await rows(sf))[0].checks == "passing"
    await deliver(c, w.conn, "check_suite", suite("completed", "failure", n=99))  # unknown PR: nothing to update
    assert len(await rows(sf)) == 1
    sync = pr_event(5, w.task, "synchronize")  # a push: sha changes, results unknown yet
    sync["pull_request"]["head"]["sha"] = "d" * 40
    await deliver(c, w.conn, "pull_request", sync)
    assert (await rows(sf))[0].checks == "pending"


@pytestmark_db
async def test_review_state_webhook_is_sticky_and_refresh_is_authoritative(
    session_factory: SF, fake_gh: FakeGitHub
) -> None:
    sf = session_factory
    w = await world(sf)
    c, _, _ = await api(sf, admin(w))
    await deliver(c, w.conn, "pull_request", pr_event(5, w.task))
    assert (await rows(sf))[0].reviews == "none"  # a pull_request payload carries no review data

    def review(state: str, n: int = 5) -> dict[str, Any]:
        return {"repository": {"full_name": "acme/web"}, "pull_request": {"number": n}, "review": {"state": state}}

    await deliver(c, w.conn, "pull_request_review", review("approved"))
    assert (await rows(sf))[0].reviews == "approved"
    await deliver(c, w.conn, "pull_request_review", review("changes_requested"))
    await deliver(c, w.conn, "pull_request_review", review("approved"))  # sticky until Refresh
    await deliver(c, w.conn, "pull_request_review", review("commented"))
    await deliver(c, w.conn, "pull_request_review", review("approved", n=99))  # unknown PR
    assert (await rows(sf))[0].reviews == "changes_requested"

    fake_gh.prs[5] = pull(5)
    fake_gh.reviews[5] = [
        {"user": {"login": "a"}, "state": "CHANGES_REQUESTED"},
        {"user": {"login": "a"}, "state": "APPROVED"},
    ]
    rr = await c.post(f"/api/tasks/{w.task}/pull-requests/refresh")
    assert rr.status_code == 200, rr.text
    assert rr.json()["data"]["items"][0]["reviews"] == "approved"
    assert (await rows(sf))[0].reviews == "approved"


@pytestmark_db
async def test_manual_link_list_refresh_unlink(session_factory: SF, fake_gh: FakeGitHub) -> None:
    sf = session_factory
    w = await world(sf)
    fake_gh.prs[7] = pull(7)
    fake_gh.runs["a" * 40] = [{"status": "completed", "conclusion": "success"}]
    c, who, _ = await api(sf, admin(w))
    url = f"/api/tasks/{w.task}/pull-requests"
    r = await c.post(url, json={"url": "https://github.com/acme/web/pull/7"})
    assert r.status_code == 201, r.text
    pr = r.json()["data"]
    assert (pr["repo"], pr["number"], pr["checks"], pr["url"]) == (
        "acme/web", 7, "passing", "https://github.com/acme/web/pull/7",
    )  # fmt: skip
    assert ("GET", "/repos/acme/web/pulls/7") in fake_gh.calls
    assert (await c.post(url, json={"url": "https://github.com/acme/web/pull/7"})).status_code == 201  # idempotent
    assert len(await rows(sf)) == 1
    assert [x["number"] for x in (await c.get(url)).json()["data"]] == [7]

    for bad in ("http://github.com/acme/web/pull/7", "https://evil.test/acme/web/pull/7", 5, None):
        assert (await c.post(url, json={"url": bad})).status_code == 422
    assert (await c.post(url, content=b"nope")).status_code == 400
    fake_gh.status["/repos/acme/web/pulls/8"] = 404
    nf = await c.post(url, json={"url": "https://github.com/acme/web/pull/8"})
    assert nf.status_code == 404 and "not found" in nf.json()["error"]["message"].lower()
    fake_gh.status["/repos/acme/web/pulls/9"] = 403
    denied = await c.post(url, json={"url": "https://github.com/acme/web/pull/9"})
    assert denied.status_code == 400 and TOKEN not in denied.text

    fake_gh.prs[7] = pull(7, state="closed", merged=True, title="Merged now")
    fake_gh.runs["a" * 40] = [{"status": "completed", "conclusion": "failure"}]
    rr = await c.post(f"{url}/refresh")
    assert rr.status_code == 200
    item = rr.json()["data"]["items"][0]
    assert (item["merged"], item["checks"], item["title"], rr.json()["data"]["failed"]) == (
        True,
        "failing",
        "Merged now",
        0,
    )
    assert await actions(sf, w.task) == ["pull_request_linked", "pull_request_merged"]
    fake_gh.status["/repos/acme/web/pulls/7"] = 404
    assert (await c.post(f"{url}/refresh")).status_code == 404  # every PR failed -> a clear error

    assert (await c.delete(f"{url}/{uuid.uuid4()}")).status_code == 404
    assert (await c.delete(f"{url}/{pr['uuid']}")).json()["data"] == {"deleted": True}
    assert await rows(sf) == [] and (await c.get(url)).json()["data"] == []
    assert (await get(sf, Task, uuid=w.task)).status == "in_progress"
    who["auth"] = admin(w)


@pytestmark_db
async def test_manual_link_needs_a_connection_and_the_feature_key(session_factory: SF, fake_gh: FakeGitHub) -> None:
    sf = session_factory
    w = await world(sf)
    fake_gh.prs[7] = pull(7)
    body = {"url": "https://github.com/acme/web/pull/7"}
    c, _, _ = await api(sf, admin(w), INTEGRATIONS_ENCRYPTION_KEY=None)
    off = await c.post(f"/api/tasks/{w.task}/pull-requests", json=body)
    assert off.status_code == 400 and "not configured" in off.json()["error"]["message"]
    async with sf() as s, s.begin():
        await s.execute(IntegrationConnection.__table__.delete())  # type: ignore[attr-defined]
    c, _, _ = await api(sf, admin(w))
    none = await c.post(f"/api/tasks/{w.task}/pull-requests", json=body)
    assert none.status_code == 400 and "GitHub connection" in none.json()["error"]["message"]
    assert fake_gh.calls == []


@pytestmark_db
async def test_permissions_and_company_isolation(session_factory: SF, fake_gh: FakeGitHub) -> None:
    sf = session_factory
    w = await world(sf, visibility="private")
    fake_gh.prs[7] = pull(7)
    body = {"url": "https://github.com/acme/web/pull/7"}
    c, who, _ = await api(sf, admin(w))
    url = f"/api/tasks/{w.task}/pull-requests"
    pr = (await c.post(url, json=body)).json()["data"]
    for actor in (member(w), foreign_admin(w)):  # private project: not even visible
        who["auth"] = actor
        assert (await c.get(url)).status_code in (403, 404)
        assert (await c.post(url, json=body)).status_code in (403, 404)
        assert (await c.post(f"{url}/refresh")).status_code in (403, 404)
        assert (await c.delete(f"{url}/{pr['uuid']}")).status_code in (403, 404)
    who["auth"] = agent(w)
    assert (await c.get(url)).status_code in (200, 403, 404)  # agent access follows the project engine
    who["auth"] = AgentAuthContext(
        company_uuid=w.c, actor_uuid=str(uuid.uuid4()), agent_name="ro", permissions=["task:read"]
    )
    assert (await c.post(url, json=body)).status_code == 403  # write needs task:write
    assert (await c.delete(f"{url}/{pr['uuid']}")).status_code == 403
    assert len(await rows(sf)) == 1

    # another company's webhook with the same repo/number never touches our rows
    d_conn = str(uuid.uuid4())
    async with sf() as s, s.begin():
        s.add(
            IntegrationConnection(
                uuid=d_conn, companyUuid=w.d, provider="github", displayName="D", status="active", authType="token",
                credentialsEnc=CRYPTO.encrypt_json({"access_token": TOKEN}, d_conn), config={},
                createdByUuid=w.outsider, webhookSecretEnc=CRYPTO.encrypt("d-secret", d_conn + ":wh"),
            )
        )  # fmt: skip
    ev = pr_event(7, w.task, "closed", title="hijack", state="closed", merged=True)
    assert (await deliver(c, d_conn, "pull_request", ev, secret="d-secret")).json()["data"] == {"updated": 0}
    assert (await deliver(c, d_conn, "pull_request", ev, secret=SECRET)).status_code == 401  # our secret on their hook
    (row,) = await rows(sf)
    assert (row.title, row.merged, row.companyUuid) == ("Add thing", False, w.c)


@pytestmark_db
async def test_github_connection_create_shows_secret_once_and_health(session_factory: SF, fake_gh: FakeGitHub) -> None:
    sf = session_factory
    w = await _world(sf)
    c, who, _ = await api(sf, admin(w))
    r = await c.post("/api/integrations/connections", json={"provider": "github", "credentials": {"token": TOKEN}})
    assert r.status_code == 201, r.text
    data = r.json()["data"]
    assert data["provider"] == "github" and data["displayName"] == "GitHub (octo-test)"
    hook = data["webhook"]
    assert hook["url"] == f"https://foundry.example.com/api/integrations/github/webhooks/{data['uuid']}"
    assert len(hook["secret"]) >= 32
    async with sf() as s:
        row = (
            await s.execute(select(IntegrationConnection).where(IntegrationConnection.uuid == data["uuid"]))
        ).scalar_one()
    blob = f"{row.credentialsEnc}{row.webhookSecretEnc}{row.config}"
    assert TOKEN not in blob and hook["secret"] not in blob  # only inside the AES-GCM envelope
    assert Crypto(KEY).decrypt(row.webhookSecretEnc or "", row.uuid + ":wh") == hook["secret"]
    listed = (await c.get("/api/integrations/connections")).text
    assert hook["secret"] not in listed and TOKEN not in listed and "webhook" not in listed
    assert (await c.post(f"/api/integrations/connections/{data['uuid']}/retry")).status_code == 200
    fake_gh.status["/user"] = 401
    assert (await c.post(f"/api/integrations/connections/{data['uuid']}/retry")).status_code == 400
    # signed with the shown-once secret, the webhook is accepted
    assert (await deliver(c, data["uuid"], "ping", {}, secret=hook["secret"])).status_code == 200
    assert (await c.delete(f"/api/integrations/connections/{data['uuid']}")).json()["data"] == {"deleted": True}
    who["auth"] = member(w)
    assert (
        await c.post("/api/integrations/connections", json={"provider": "github", "credentials": {"token": "x"}})
    ).status_code == 403
    c2, _, _ = await api(sf, admin(w), INTEGRATIONS_ENCRYPTION_KEY=None)
    off = await c2.post("/api/integrations/connections", json={"provider": "github", "credentials": {"token": TOKEN}})
    assert off.status_code == 400


@pytestmark_db
async def test_review_queue_pull_request_summary(session_factory: SF) -> None:
    sf = session_factory
    w = await world(sf)
    async with sf() as s, s.begin():
        t_verify = _task(w, w.project, "verify me", status="to_verify")
        t_plain = _task(w, w.project, "plain", status="to_verify")
        s.add_all([t_verify, t_plain])
        for number, merged, checks in ((1, False, "passing"), (2, True, "failing"), (3, False, "pending")):
            s.add(
                TaskPullRequest(
                    companyUuid=w.c, taskUuid=t_verify.uuid, connectionUuid=w.conn, repo="acme/web", number=number,
                    title="t", state="open", merged=merged, draft=False, checks=checks, url="https://github.com/a/b/pull/1",
                    reviews="changes_requested" if number == 3 else "approved",
                )
            )  # fmt: skip
        s.add(  # a different company's PR on the same task uuid must not count
            TaskPullRequest(
                companyUuid=w.d, taskUuid=t_verify.uuid, connectionUuid="x", repo="acme/web", number=4, title="t",
                state="open", checks="failing", url="https://github.com/a/b/pull/4",
            )
        )  # fmt: skip
    c, _ = await _client(sf, UserAuthContext(company_uuid=w.c, actor_uuid=w.u[0]))
    async with c:
        tasks = {t["title"]: t for t in (await c.get("/api/review-queue")).json()["data"]["tasks"]}
    assert tasks["verify me"]["pullRequests"] == {
        "count": 3,
        "merged": True,
        "checks": "failing",
        "reviews": "changes_requested",
    }
    assert tasks["plain"]["pullRequests"] == {"count": 0, "merged": False, "checks": "none", "reviews": "none"}
