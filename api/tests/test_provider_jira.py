"""Jira Cloud adapter: the shared contract suite plus Jira quirks (ADF, transitions, site validation, pagination,
webhooks, OAuth). Fixtures under tests/fixtures/jira are synthetic, shaped like the documented responses; nothing here
touches the network (httpx.MockTransport)."""

import hashlib
import hmac
import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from app.integrations.base import Credentials, IssueDraft, IssuePatch, OAuthApp, Provider
from app.integrations.errors import ProviderError
from app.integrations.providers.jira import (
    PROVIDER,
    JiraProvider,
    adf_to_text,
    normalize_site_url,
    text_to_adf,
)
from app.integrations.testing import ContractScenario, WebhookFixture, run_provider_contract

FIX = Path(__file__).parent / "fixtures" / "jira"
SITE = "https://acme.atlassian.net"
CLOUD = "1324a887-45db-1bf4-1e99-ef0ff456d421"
SECRET = "whsec-test-secret"
API_CREDS = Credentials("tok-api-123", email="user@example.test", extra={"site": SITE})
OAUTH_CREDS = Credentials("tok-oauth-456", refresh_token="rt-1", config={"cloudId": CLOUD, "site": SITE})
APP = OAuthApp("client-id", "client-secret")


def fx(name: str) -> Any:
    return json.loads((FIX / f"{name}.json").read_text())


def reply(name: str, status: int = 200) -> httpx.Response:
    return httpx.Response(status, json=fx(name))


class Router:
    """Answers by (method, path); `queue` entries override the default for one call each, in order."""

    def __init__(self) -> None:
        self.calls: list[httpx.Request] = []
        self.queue: dict[tuple[str, str], list[httpx.Response]] = {}
        self.routes: dict[tuple[str, str], Callable[[], httpx.Response]] = {
            ("GET", "/rest/api/3/myself"): lambda: reply("myself"),
            ("GET", "/oauth/token/accessible-resources"): lambda: reply("accessible_resources"),
            ("GET", "/rest/api/3/project/search"): lambda: reply("project_search_page2"),
            ("GET", "/rest/api/3/project/10000/statuses"): lambda: reply("project_statuses"),
            ("GET", "/rest/api/3/issue/createmeta/10000/issuetypes"): lambda: reply("createmeta_issuetypes"),
            ("POST", "/rest/api/3/issue"): lambda: reply("create_issue", 201),
            ("GET", "/rest/api/3/issue/10042"): lambda: reply("issue"),
            ("PUT", "/rest/api/3/issue/10042"): lambda: httpx.Response(204),
            ("GET", "/rest/api/3/issue/10042/transitions"): lambda: reply("transitions"),
            ("POST", "/rest/api/3/issue/10042/transitions"): lambda: httpx.Response(204),
            ("POST", "/rest/api/3/issue/10042/comment"): lambda: httpx.Response(201, json={"id": "10100"}),
            ("GET", "/rest/api/3/search/jql"): lambda: reply("search_jql_page2"),
            ("POST", "/rest/webhooks/1.0/webhook"): lambda: reply("webhook_registered", 201),
            ("DELETE", "/rest/webhooks/1.0/webhook/72"): lambda: httpx.Response(204),
            ("POST", "/oauth/token"): lambda: reply("token"),
        }

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        path = re.sub(rf"^/ex/jira/{CLOUD}", "", request.url.path)
        key = (request.method, path)
        if self.queue.get(key):
            return self.queue[key].pop(0)
        route = self.routes.get(key)
        return route() if route else httpx.Response(404, json={"errorMessages": ["no fixture"]})

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handler)

    def provider(self) -> JiraProvider:
        return JiraProvider(transport=self.transport())

    def to(self, method: str, path: str) -> list[httpx.Request]:
        return [c for c in self.calls if c.method == method and c.url.path.endswith(path)]


def sign(body: bytes, secret: str = SECRET) -> dict[str, str]:
    return {"X-Hub-Signature": "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()}


HOOK_BODY = (FIX / "webhook_issue_updated.json").read_bytes()


def scenario(creds: Credentials) -> ContractScenario:
    router = Router()
    return ContractScenario(
        creds=creds,
        container_id="10000",
        transport=router.transport,
        draft=IssueDraft("Contract task", "Body"),
        webhook=WebhookFixture(sign(HOOK_BODY), HOOK_BODY, SECRET, ("issue_updated",)),
    )


# ---- contract --------------------------------------------------------------------------------------------------


def test_registered() -> None:
    assert isinstance(PROVIDER, Provider)
    assert PROVIDER.key == "jira" and PROVIDER.supports_oauth


async def test_contract_api_token() -> None:
    await run_provider_contract(lambda t: JiraProvider(transport=t), scenario(API_CREDS))


async def test_contract_oauth() -> None:
    await run_provider_contract(lambda t: JiraProvider(transport=t), scenario(OAUTH_CREDS))


# ---- site URL validation (SSRF boundary) -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "normalized"),
    [
        ("https://acme.atlassian.net", SITE),
        ("https://acme.atlassian.net/", SITE),
        (" HTTPS://Acme.Atlassian.NET ", SITE),
        ("https://a.atlassian.net", "https://a.atlassian.net"),
        ("https://my-team-1.atlassian.net", "https://my-team-1.atlassian.net"),
    ],
)
def test_site_url_accepts(value: str, normalized: str) -> None:
    assert normalize_site_url(value) == normalized


@pytest.mark.parametrize(
    "value",
    [
        "http://acme.atlassian.net",
        "acme.atlassian.net",
        "https://acme.example.com",
        "https://acme.atlassian.net.evil.com",
        "https://evil.com/acme.atlassian.net",
        "https://evil.com#.atlassian.net",
        "https://evil.com?.atlassian.net",
        "https://user@acme.atlassian.net",
        "https://user:pw@acme.atlassian.net",
        "https://acme.atlassian.net@evil.com",
        "https://acme.atlassian.net\\@evil.com",
        "https://acme.atlassian.net:8443",
        "https://acme.atlassian.net:443",
        "https://acme.atlassian.net/jira",
        "https://acme.atlassian.net//",
        "https://acme.atlassian.net/?next=1",
        "https://acme.atlassian.net#frag",
        "https://acme.atlassian.net.",
        "https://a.b.atlassian.net",
        "https://atlassian.net",
        "https://.atlassian.net",
        "https://-acme.atlassian.net",
        "https://acme-.atlassian.net",
        "https://acme.atlassian.net\n",
        "https://acme.atlassian.net\r\nHost: evil.com",
        "https://\uff41cme.atlassian.net",
        "https://acme.atlassian.net\u2024evil.com",
        "https://169.254.169.254",
        "https://127.0.0.1",
        "https://localhost",
        "file:///etc/passwd",
        "",
    ],
)
def test_site_url_rejects(value: str) -> None:
    with pytest.raises(ProviderError) as exc:
        normalize_site_url(value)
    assert exc.value.kind == "config"


@pytest.mark.parametrize("site", ["http://acme.atlassian.net", "https://evil.test", "https://acme.atlassian.net/x"])
async def test_bad_site_never_reaches_the_network(site: str) -> None:
    router = Router()
    creds = Credentials("t", email="user@example.test", extra={"site": site})
    with pytest.raises(ProviderError) as exc:
        await router.provider().get_issue(creds, "10042")
    assert exc.value.kind == "config" and router.calls == []


async def test_api_token_requests_use_basic_auth_on_the_site() -> None:
    router = Router()
    await router.provider().get_issue(API_CREDS, "10042")
    req = router.calls[0]
    assert req.url.host == "acme.atlassian.net" and req.url.path == "/rest/api/3/issue/10042"
    assert req.headers["authorization"].startswith("Basic ")
    assert req.url.params["fields"] == "summary,status,description,updated,project"


async def test_oauth_requests_use_the_gateway_with_bearer() -> None:
    router = Router()
    issue = await router.provider().get_issue(OAUTH_CREDS, "10042")
    req = router.calls[0]
    assert req.url.host == "api.atlassian.com" and req.url.path == f"/ex/jira/{CLOUD}/rest/api/3/issue/10042"
    assert req.headers["authorization"] == "Bearer tok-oauth-456"
    assert issue.url == f"{SITE}/browse/FND-7"


async def test_oauth_without_cloud_id_is_a_config_error() -> None:
    with pytest.raises(ProviderError) as exc:
        await Router().provider().get_issue(Credentials("t"), "1")
    assert exc.value.kind == "config"
    with pytest.raises(ProviderError):
        await Router().provider().get_issue(Credentials("t", config={"cloudId": "../../evil"}), "1")


async def test_api_token_without_email_or_site_is_a_config_error() -> None:
    for creds in (Credentials("t", extra={"site": SITE}), Credentials("t", email="user@example.test")):
        with pytest.raises(ProviderError) as exc:
            await Router().provider().get_issue(creds, "1")
        assert exc.value.kind == "config"


# ---- verify ----------------------------------------------------------------------------------------------------


async def test_verify_api_token_stores_site() -> None:
    info = await Router().provider().verify(API_CREDS)
    assert info.account_id == "5b10ac8d82e05b22cc7d4ef5" and info.config == {"site": SITE}


async def test_verify_oauth_resolves_cloud_id_for_the_jira_site() -> None:
    router = Router()
    info = await router.provider().verify(Credentials("tok", refresh_token="rt"))
    assert info.config == {"cloudId": CLOUD, "site": SITE, "siteName": "Acme"}  # skipped the Confluence-only entry
    assert router.calls[-1].url.path == f"/ex/jira/{CLOUD}/rest/api/3/myself"


async def test_verify_oauth_without_jira_site_fails() -> None:
    router = Router()
    router.queue[("GET", "/oauth/token/accessible-resources")] = [httpx.Response(200, json=[])]
    with pytest.raises(ProviderError) as exc:
        await router.provider().verify(Credentials("tok"))
    assert exc.value.kind == "config"


# ---- containers / statuses / pagination ------------------------------------------------------------------------


async def test_list_containers_paginates() -> None:
    router = Router()
    router.queue[("GET", "/rest/api/3/project/search")] = [reply("project_search_page1")]
    out = await router.provider().list_containers(API_CREDS, {"query": "fo"})
    assert [(c.id, c.name) for c in out] == [("10000", "Foundry (FND)"), ("10001", "Operations (OPS)")]
    first, second = router.calls
    assert first.url.params["query"] == "fo" and first.url.params["startAt"] == "0"
    assert second.url.params["startAt"] == "1"


async def test_list_statuses_dedupes_and_skips_subtask_types() -> None:
    out = await Router().provider().list_statuses(API_CREDS, "10000")
    assert [(s.id, s.category) for s in out] == [
        ("10000", "todo"),
        ("10001", "in_progress"),
        ("10002", "done"),
        ("10003", "in_progress"),
    ]


async def test_container_id_must_be_numeric() -> None:
    for bad in ("10000 OR project = X", "../x", ""):
        with pytest.raises(ProviderError) as exc:
            await Router().provider().list_statuses(API_CREDS, bad)
        assert exc.value.kind == "config"


async def test_list_changed_baseline_then_paginated_poll() -> None:
    router = Router()
    p = router.provider()
    issues, cursor = await p.list_changed(API_CREDS, "10000", None)
    assert issues == [] and cursor is not None and cursor.isdigit() and router.calls == []

    router.queue[("GET", "/rest/api/3/search/jql")] = [reply("search_jql_page1")]
    since = 1_772_359_000_000
    issues, new_cursor = await p.list_changed(API_CREDS, "10000", str(since))
    assert [i.key for i in issues] == ["FND-8", "FND-9", "FND-10"]
    first, second = router.calls
    assert first.url.path == "/rest/api/3/search/jql" and "nextPageToken" not in first.url.params
    assert first.url.params["jql"] == f"project = 10000 AND updated >= {since - 60_000} ORDER BY updated ASC"
    assert second.url.params["nextPageToken"] == "tok-page-2"
    assert new_cursor == "1772359740000"  # 2026-03-01T10:09:00Z, the newest `updated`
    assert all(i.updated_at is not None and i.updated_at.tzinfo is not None for i in issues)


async def test_list_changed_without_results_keeps_the_cursor() -> None:
    router = Router()
    router.queue[("GET", "/rest/api/3/search/jql")] = [httpx.Response(200, json={"issues": [], "isLast": True})]
    assert await router.provider().list_changed(API_CREDS, "10000", "1772359000000") == ([], "1772359000000")


# ---- issues ----------------------------------------------------------------------------------------------------


async def test_get_issue_maps_fields() -> None:
    issue = await Router().provider().get_issue(API_CREDS, "10042")
    assert (issue.id, issue.key, issue.title, issue.status_id, issue.container_id) == (
        "10042",
        "FND-7",
        "Contract task",
        "10000",
        "10000",
    )
    assert issue.description == "Body\n\n- [x] first"
    assert issue.updated_at is not None and issue.updated_at.isoformat() == "2026-03-01T10:15:30.123000+00:00"


async def test_create_issue_sends_task_type_adf_and_priority() -> None:
    router = Router()
    desc = "Intro\n\n**Acceptance criteria**\n- [x] one\n- [ ] two\n\n---\nFoundry: https://f.example.test/t/1"
    await router.provider().create_issue(
        API_CREDS, "10000", IssueDraft("A\nmulti line title", desc, priority="critical")
    )
    fields = json.loads(router.to("POST", "/rest/api/3/issue")[0].content)["fields"]
    assert fields["project"] == {"id": "10000"} and fields["issuetype"] == {"id": "10001"}  # Task, not Bug/Sub-task
    assert fields["summary"] == "A multi line title" and fields["priority"] == {"name": "Highest"}
    assert fields["description"]["type"] == "doc" and fields["description"]["version"] == 1
    assert [n["type"] for n in fields["description"]["content"]] == [
        "paragraph",
        "paragraph",
        "taskList",
        "rule",
        "paragraph",
    ]


async def test_create_issue_falls_back_when_project_has_no_task_type() -> None:
    router = Router()
    router.queue[("GET", "/rest/api/3/issue/createmeta/10000/issuetypes")] = [reply("createmeta_issuetypes_no_task")]
    await router.provider().create_issue(API_CREDS, "10000", IssueDraft("t", ""))
    fields = json.loads(router.to("POST", "/rest/api/3/issue")[0].content)["fields"]
    assert fields["issuetype"] == {"id": "10020"} and "description" not in fields


async def test_create_issue_without_creatable_type_is_config_error() -> None:
    router = Router()
    router.queue[("GET", "/rest/api/3/issue/createmeta/10000/issuetypes")] = [
        httpx.Response(200, json={"issueTypes": [{"id": "1", "name": "Sub-task", "subtask": True}], "total": 1})
    ]
    with pytest.raises(ProviderError) as exc:
        await router.provider().create_issue(API_CREDS, "10000", IssueDraft("t", ""))
    assert exc.value.kind == "config"


async def test_create_retries_without_priority_when_the_scheme_lacks_it() -> None:
    router = Router()
    router.queue[("POST", "/rest/api/3/issue")] = [httpx.Response(400, json={"errors": {"priority": "bad"}})]
    await router.provider().create_issue(API_CREDS, "10000", IssueDraft("t", "d"))
    bodies = [json.loads(r.content)["fields"] for r in router.to("POST", "/rest/api/3/issue")]
    assert "priority" in bodies[0] and "priority" not in bodies[1]


async def test_create_with_status_runs_the_transition() -> None:
    router = Router()
    router.queue[("GET", "/rest/api/3/issue/10042")] = [reply("issue"), reply("issue_done")]
    issue = await router.provider().create_issue(API_CREDS, "10000", IssueDraft("t", "d", status_id="10002"))
    assert json.loads(router.to("POST", "/transitions")[0].content) == {"transition": {"id": "21"}}
    assert issue.status_id == "10002"


async def test_create_survives_a_missing_transition() -> None:
    router = Router()
    router.queue[("GET", "/rest/api/3/issue/10042/transitions")] = [reply("transitions_none")]
    issue = await router.provider().create_issue(API_CREDS, "10000", IssueDraft("t", "d", status_id="10002"))
    assert issue.id == "10042"  # created; no duplicate-create retry is provoked


async def test_update_fields_only_does_not_touch_transitions() -> None:
    router = Router()
    await router.provider().update_issue(API_CREDS, "10042", IssuePatch(title="New", description="", priority="low"))
    body = json.loads(router.to("PUT", "/rest/api/3/issue/10042")[0].content)["fields"]
    assert body == {"summary": "New", "description": None, "priority": {"name": "Low"}}
    assert router.to("GET", "/transitions") == []


# ---- transitions -----------------------------------------------------------------------------------------------


async def test_update_status_looks_up_and_executes_the_transition() -> None:
    router = Router()
    await router.provider().update_issue(API_CREDS, "10042", IssuePatch(status_id="10002"))
    assert router.to("PUT", "/rest/api/3/issue/10042") == []  # status is never written as a field
    posted = router.to("POST", "/transitions")
    assert len(posted) == 1 and json.loads(posted[0].content) == {"transition": {"id": "21"}}  # screen-less first


async def test_transition_skipped_when_already_in_status() -> None:
    router = Router()
    await router.provider().update_issue(API_CREDS, "10042", IssuePatch(status_id="10000"))
    assert router.to("GET", "/transitions") == [] and router.to("POST", "/transitions") == []


async def test_transition_missing_is_permanent() -> None:
    router = Router()
    for target in ("10003", "99999"):  # 10003 exists but its transition is not available; 99999 is unknown
        with pytest.raises(ProviderError) as exc:
            await router.provider().update_issue(API_CREDS, "10042", IssuePatch(status_id=target))
        assert (
            exc.value.kind == "permanent"
            and target in exc.value.message
            and "no workflow transition" in exc.value.message
        )
    assert router.to("POST", "/transitions") == []


async def test_transition_tries_the_next_candidate_when_a_screen_needs_fields() -> None:
    router = Router()
    router.queue[("POST", "/rest/api/3/issue/10042/transitions")] = [httpx.Response(400, json={"errors": {}})]
    await router.provider().update_issue(API_CREDS, "10042", IssuePatch(status_id="10002"))
    assert [json.loads(r.content)["transition"]["id"] for r in router.to("POST", "/transitions")] == ["21", "31"]


async def test_transition_all_rejected_is_permanent() -> None:
    router = Router()
    router.queue[("POST", "/rest/api/3/issue/10042/transitions")] = [httpx.Response(400)] * 2
    with pytest.raises(ProviderError) as exc:
        await router.provider().update_issue(API_CREDS, "10042", IssuePatch(status_id="10002"))
    assert exc.value.kind == "permanent"


async def test_add_comment_posts_adf() -> None:
    router = Router()
    await router.provider().add_comment(API_CREDS, "10042", "Comment from Foundry:\n\nhello")
    body = json.loads(router.to("POST", "/comment")[0].content)["body"]
    assert body["type"] == "doc" and adf_to_text(body) == "Comment from Foundry:\n\nhello"


# ---- errors ----------------------------------------------------------------------------------------------------


async def test_429_carries_retry_after() -> None:
    router = Router()
    router.queue[("GET", "/rest/api/3/issue/10042")] = [httpx.Response(429, headers={"Retry-After": "7"})]
    with pytest.raises(ProviderError) as exc:
        await router.provider().get_issue(API_CREDS, "10042")
    assert exc.value.kind == "rate_limited" and exc.value.retry_after == 7.0


async def test_unreadable_success_body_is_transient() -> None:
    router = Router()
    router.queue[("GET", "/rest/api/3/issue/10042")] = [httpx.Response(200, content=b"<html>")]
    with pytest.raises(ProviderError) as exc:
        await router.provider().get_issue(API_CREDS, "10042")
    assert exc.value.kind == "transient"


# ---- ADF -------------------------------------------------------------------------------------------------------

ENGINE_DESCRIPTION = (
    "Implement the thing.\nSecond line **bold** and `code` with a [link](https://example.test/x?a=1).\n\n"
    "## Notes\n- bullet one\n- bullet two\n\n1. first\n2. second\n\n"
    "```python\nprint('hi')\n```\n\n"
    "**Acceptance criteria**\n- [x] passes tests\n- [ ] documented\n\n---\nFoundry: https://foundry.example.test/projects/p/tasks/t"
)


def test_adf_structure() -> None:
    doc = text_to_adf(ENGINE_DESCRIPTION)
    assert doc is not None and doc["type"] == "doc" and doc["version"] == 1
    assert [b["type"] for b in doc["content"]] == [
        "paragraph",
        "heading",
        "bulletList",
        "orderedList",
        "codeBlock",
        "paragraph",
        "taskList",
        "rule",
        "paragraph",
    ]
    para = doc["content"][0]["content"]
    assert {"type": "hardBreak"} in para
    assert any(n.get("marks") == [{"type": "strong"}] for n in para)
    assert any(n.get("marks") == [{"type": "link", "attrs": {"href": "https://example.test/x?a=1"}}] for n in para)
    tasks = doc["content"][6]["content"]
    assert [t["attrs"]["state"] for t in tasks] == ["DONE", "TODO"]
    assert all(t["attrs"]["localId"] for t in tasks) and doc["content"][6]["attrs"]["localId"]
    assert doc["content"][1]["attrs"] == {"level": 2}
    assert doc["content"][4]["attrs"] == {"language": "python"}
    assert text_to_adf(ENGINE_DESCRIPTION) == doc  # deterministic (stable localIds)


def test_adf_round_trip() -> None:
    doc = text_to_adf(ENGINE_DESCRIPTION)
    canonical = (
        ENGINE_DESCRIPTION.replace("## Notes\n-", "## Notes\n\n-")
        .replace("**Acceptance criteria**\n-", "**Acceptance criteria**\n\n-")
        .replace("---\nFoundry", "---\n\nFoundry")
    )
    assert adf_to_text(doc) == canonical
    again = text_to_adf(adf_to_text(doc))
    assert adf_to_text(again) == adf_to_text(doc)


def test_adf_bare_urls_become_links_without_trailing_punctuation() -> None:
    doc = text_to_adf("See https://example.test/a, then (https://example.test/b).")
    nodes = doc["content"][0]["content"]  # type: ignore[index]
    hrefs = [m["attrs"]["href"] for n in nodes for m in n.get("marks", [])]
    assert hrefs == ["https://example.test/a", "https://example.test/b"]
    assert adf_to_text(doc) == "See https://example.test/a, then (https://example.test/b)."


def test_adf_only_http_links_and_no_empty_text_nodes() -> None:
    doc = text_to_adf("[x](javascript:alert(1)) and [ok](https://example.test)")
    text_nodes = [n for n in doc["content"][0]["content"] if n["type"] == "text"]  # type: ignore[index]
    assert all(n["text"] for n in text_nodes)
    assert [m["attrs"]["href"] for n in text_nodes for m in n.get("marks", [])] == ["https://example.test"]


@pytest.mark.parametrize("blank", ["", "   ", "\n\n"])
def test_adf_blank_is_none(blank: str) -> None:
    assert text_to_adf(blank) is None


def test_adf_to_text_is_safe_on_hostile_or_unknown_input() -> None:
    assert adf_to_text(None) == "" and adf_to_text(42) == "" and adf_to_text([]) == "" and adf_to_text({}) == ""
    assert adf_to_text("plain v2 text") == "plain v2 text"
    deep: dict[str, Any] = {"type": "paragraph", "content": [{"type": "text", "text": "deep"}]}
    for _ in range(500):
        deep = {"type": "panel", "content": [deep]}
    assert adf_to_text({"type": "doc", "content": [deep]}) == ""  # depth-capped, no RecursionError
    weird = {
        "type": "doc",
        "content": [
            "junk",
            {"type": "paragraph", "content": "not-a-list"},
            {"type": "heading", "attrs": {"level": "x"}, "content": [{"type": "text", "text": "H", "marks": "bad"}]},
            {"type": "panel", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "in panel"}]}]},
            {
                "type": "paragraph",
                "content": [
                    {"type": "mention", "attrs": {"text": "@someone"}},
                    {"type": "emoji", "attrs": {"shortName": ":ok:"}},
                ],
            },
            {"type": "mediaSingle", "content": [{"type": "media"}]},
            {
                "type": "bulletList",
                "content": [
                    {
                        "type": "listItem",
                        "content": [
                            {"type": "paragraph", "content": [{"type": "text", "text": "a"}]},
                            {
                                "type": "bulletList",
                                "content": [
                                    {
                                        "type": "listItem",
                                        "content": [
                                            {"type": "paragraph", "content": [{"type": "text", "text": "nested"}]}
                                        ],
                                    }
                                ],
                            },
                        ],
                    }
                ],
            },
        ],
    }
    assert adf_to_text(weird) == "# H\n\nin panel\n\n@someone:ok:\n\n- a\n  - nested"


# ---- webhooks --------------------------------------------------------------------------------------------------


def test_verify_webhook_known_answer_from_atlassian_docs() -> None:
    headers = {"x-hub-signature": "sha256=a4771c39fbe90f317c7824e83ddef3caae9cb3d976c214ace1f2937e133263c9"}
    assert PROVIDER.verify_webhook(headers, b"Hello World!", "It's a Secret to Everybody") is True


def test_verify_webhook_edge_cases() -> None:
    sig = sign(HOOK_BODY)["X-Hub-Signature"]
    digest = sig.split("=")[1]
    assert PROVIDER.verify_webhook({"X-HUB-SIGNATURE": sig}, HOOK_BODY, SECRET)  # header case-insensitive
    assert not PROVIDER.verify_webhook({"X-Hub-Signature": "sha1=" + digest}, HOOK_BODY, SECRET)  # only sha256
    assert not PROVIDER.verify_webhook({"X-Hub-Signature": digest}, HOOK_BODY, SECRET)  # no method
    assert not PROVIDER.verify_webhook({"X-Hub-Signature": "sha256="}, HOOK_BODY, SECRET)
    assert not PROVIDER.verify_webhook({"X-Hub-Signature": "sha256=éé"}, HOOK_BODY, SECRET)  # never raises
    assert not PROVIDER.verify_webhook({"X-Hub-Signature": sig}, HOOK_BODY, "")


def test_parse_webhook_issue_updated() -> None:
    headers = {"X-Atlassian-Webhook-Identifier": "delivery-1"}
    [event] = PROVIDER.parse_webhook(headers, HOOK_BODY)
    assert (event.kind, event.external_id, event.delivery_id, event.container_id) == (
        "issue_updated",
        "10042",
        "delivery-1",
        "10000",
    )
    assert event.issue is not None and event.issue.title == "Renamed in Jira" and event.issue.status_id == "10000"
    assert event.issue.updated_at is not None


def test_parse_webhook_other_kinds_and_garbage() -> None:
    [comment] = PROVIDER.parse_webhook({}, (FIX / "webhook_comment_created.json").read_bytes())
    assert comment.kind == "comment" and comment.external_id == "10042" and comment.issue is None
    [deleted] = PROVIDER.parse_webhook({}, (FIX / "webhook_issue_deleted.json").read_bytes())
    assert deleted.kind == "issue_deleted" and deleted.issue is None
    partial = json.dumps({"webhookEvent": "jira:issue_updated", "issue": {"id": "5", "fields": {}}}).encode()
    [p] = PROVIDER.parse_webhook({}, partial)
    assert p.issue is None  # the engine re-fetches
    for junk in (b"not json", b"[]", b'{"webhookEvent":"sprint_started"}', b'{"webhookEvent":"jira:issue_updated"}'):
        assert PROVIDER.parse_webhook({}, junk) == []


async def test_register_webhook_api_token_uses_admin_api_with_secret() -> None:
    router = Router()
    hook_id = await router.provider().register_webhook(API_CREDS, "10000", "https://f.example.test/hook/1", SECRET)
    assert hook_id == "72"
    req = router.calls[0]
    assert req.url.host == "acme.atlassian.net" and req.url.path == "/rest/webhooks/1.0/webhook"
    body = json.loads(req.content)
    assert body["secret"] == SECRET and body["url"] == "https://f.example.test/hook/1"
    assert body["filters"] == {"issue-related-events-section": "project = 10000"}
    assert body["events"] == ["jira:issue_created", "jira:issue_updated", "jira:issue_deleted"]


async def test_register_webhook_oauth_polls() -> None:
    router = Router()
    assert await router.provider().register_webhook(OAUTH_CREDS, "10000", "https://f.example.test/h", SECRET) is None
    assert router.calls == []


@pytest.mark.parametrize("status", [401, 403, 404])
async def test_register_webhook_without_admin_rights_polls(status: int) -> None:
    router = Router()
    router.queue[("POST", "/rest/webhooks/1.0/webhook")] = [httpx.Response(status)]
    assert await router.provider().register_webhook(API_CREDS, "10000", "https://f.example.test/h", SECRET) is None


async def test_register_webhook_server_error_is_transient() -> None:
    router = Router()
    router.queue[("POST", "/rest/webhooks/1.0/webhook")] = [httpx.Response(503)]
    with pytest.raises(ProviderError) as exc:
        await router.provider().register_webhook(API_CREDS, "10000", "https://f.example.test/h", SECRET)
    assert exc.value.kind == "transient"


async def test_delete_webhook() -> None:
    router = Router()
    p = router.provider()
    await p.delete_webhook(API_CREDS, "10000", "72")
    router.queue[("DELETE", "/rest/webhooks/1.0/webhook/72")] = [httpx.Response(404)]
    await p.delete_webhook(API_CREDS, "10000", "72")  # already gone: fine
    await p.delete_webhook(API_CREDS, "10000", "../../rest/api/3/issue/1")  # not numeric: ignored, nothing sent
    await p.delete_webhook(OAUTH_CREDS, "10000", "72")  # OAuth never registered one
    assert [c.method for c in router.calls] == ["DELETE", "DELETE"]


# ---- OAuth -----------------------------------------------------------------------------------------------------


def test_authorize_url() -> None:
    url = PROVIDER.authorize_url(APP, "https://f.example.test/api/integrations/oauth/jira/callback", "st-1")
    parts = urlsplit(url)
    q = parse_qs(parts.query)
    assert f"{parts.scheme}://{parts.netloc}{parts.path}" == "https://auth.atlassian.com/authorize"
    assert q["audience"] == ["api.atlassian.com"] and q["client_id"] == ["client-id"] and q["state"] == ["st-1"]
    assert q["response_type"] == ["code"] and q["prompt"] == ["consent"]
    assert set(q["scope"][0].split()) == {"read:jira-work", "write:jira-work", "read:jira-user", "offline_access"}
    assert "client-secret" not in url


async def test_exchange_code_and_refresh() -> None:
    router = Router()
    p = router.provider()
    creds = await p.exchange_code(APP, "the-code", "https://f.example.test/cb")
    sent = json.loads(router.calls[0].content)
    assert router.calls[0].url.host == "auth.atlassian.com" and router.calls[0].url.path == "/oauth/token"
    assert sent == {
        "grant_type": "authorization_code",
        "client_id": "client-id",
        "client_secret": "client-secret",
        "code": "the-code",
        "redirect_uri": "https://f.example.test/cb",
    }
    assert creds.access_token == "new-access-token" and creds.refresh_token == "new-refresh-token"
    assert creds.expires_at is not None and creds.expires_at > 0

    refreshed = await p.refresh(APP, OAUTH_CREDS)
    assert json.loads(router.calls[1].content)["refresh_token"] == "rt-1"
    assert refreshed.refresh_token == "new-refresh-token" and refreshed.config == OAUTH_CREDS.config  # rotated

    router.queue[("POST", "/oauth/token")] = [reply("token_no_rotation")]
    assert (await p.refresh(APP, OAUTH_CREDS)).refresh_token == "rt-1"  # kept when the vendor does not rotate


async def test_refresh_failure_maps_to_auth_without_leaking() -> None:
    router = Router()
    router.queue[("POST", "/oauth/token")] = [httpx.Response(403, json={"error": "invalid_grant", "refresh": "rt-1"})]
    with pytest.raises(ProviderError) as exc:
        await router.provider().refresh(APP, OAUTH_CREDS)
    assert exc.value.kind == "auth" and "rt-1" not in str(exc.value) and "client-secret" not in str(exc.value)
    with pytest.raises(ProviderError) as exc2:
        await router.provider().refresh(APP, Credentials("x"))
    assert exc2.value.kind == "auth"
