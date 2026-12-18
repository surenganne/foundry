"""Jira Cloud adapter (Atlassian REST API v3). Setup, scopes, webhook behaviour and doc URLs: docs/connectors/jira.md.

Two auth paths share every call:
  * API token: basic auth (email + token) against `https://<site>.atlassian.net`; the site is the user-supplied
    `extra["site"]`, validated by `normalize_site_url` (SSRF boundary on top of the `*.atlassian.net` allow-list);
  * OAuth 2.0 (3LO): bearer token against `https://api.atlassian.com/ex/jira/<cloudId>`; `cloudId` comes from
    `accessible-resources` during `verify` and is stored in `AccountInfo.config`.

Jira moves status only through workflow transitions, so a status write looks up the transition to the target status.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import time
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote, urlencode

import httpx

from app.integrations.base import (
    AccountInfo,
    BaseProvider,
    Container,
    Credentials,
    ExternalIssue,
    InboundEvent,
    IssueDraft,
    IssuePatch,
    OAuthApp,
    Status,
)
from app.integrations.errors import ProviderError
from app.integrations.http import SafeHttp, raise_for_status

OAUTH_SCOPES = "read:jira-work write:jira-work read:jira-user offline_access"
AUTHORIZE_URL = "https://auth.atlassian.com/authorize"
TOKEN_URL = "https://auth.atlassian.com/oauth/token"  # noqa: S105 (endpoint, not a secret)
RESOURCES_URL = "https://api.atlassian.com/oauth/token/accessible-resources"
GATEWAY = "https://api.atlassian.com/ex/jira"
ISSUE_FIELDS = "summary,status,description,updated,project"
PAGE_SIZE = 100
MAX_PAGES = 10
OVERLAP_MS = 60_000  # search is eventually consistent: re-read the last minute on every poll
PRIORITIES = {"low": "Low", "medium": "Medium", "high": "High", "critical": "Highest"}
CATEGORIES = {"new": "todo", "indeterminate": "in_progress", "done": "done"}
WEBHOOK_EVENTS = ("jira:issue_created", "jira:issue_updated", "jira:issue_deleted")
_EVENT_KINDS = {
    "jira:issue_created": "issue_created",
    "jira:issue_updated": "issue_updated",
    "jira:issue_deleted": "issue_deleted",
    "comment_created": "comment",
    "comment_updated": "comment",
    "comment_deleted": "comment",
}

# ASCII-only (re.ASCII stops look-alike unicode letters matching), one DNS label, https, nothing else.
_SITE_RE = re.compile(r"https://([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)\.atlassian\.net/?", re.ASCII | re.IGNORECASE)
_CLOUD_ID_RE = re.compile(r"[A-Za-z0-9-]{8,64}", re.ASCII)
_NUMERIC_ID_RE = re.compile(r"[0-9]{1,18}", re.ASCII)
_SITE_KEYS = ("site", "siteUrl", "site_url", "url")


def normalize_site_url(value: str) -> str:
    """`https://<subdomain>.atlassian.net` only (no userinfo, port, path, query or fragment); returns it lower-cased."""
    m = _SITE_RE.fullmatch(value.strip(" "))
    if not m:
        raise ProviderError("config", "The Jira site must look like https://<your-site>.atlassian.net")
    return f"https://{m.group(1).lower()}.atlassian.net"


# ---- Atlassian Document Format ---------------------------------------------------------------------------------

_INLINE = re.compile(
    r"\*\*(?P<b>.+?)\*\*|`(?P<c>[^`]+)`|\[(?P<lt>[^\]]+)\]\((?P<lu>https?://[^)\s]+)\)|(?P<u>https?://[^\s<>]+)"
)
_HEADING = re.compile(r"(#{1,6})\s+(.+)")
_RULE = re.compile(r"(-{3,}|\*{3,})")
_TASK = re.compile(r"\s*[-*]\s+\[([ xX])\]\s+(.+)")
_BULLET = re.compile(r"\s*[-*+]\s+(.+)")
_ORDERED = re.compile(r"\s*\d+[.)]\s+(.+)")


def _text(text: str, *marks: dict[str, Any]) -> dict[str, Any]:
    node: dict[str, Any] = {"type": "text", "text": text}
    if marks:
        node["marks"] = list(marks)
    return node


def _inline_nodes(text: str) -> list[dict[str, Any]]:
    nodes: list[dict[str, Any]] = []
    pos = 0
    for m in _INLINE.finditer(text):
        if m.start() > pos:
            nodes.append(_text(text[pos : m.start()]))
        pos = m.end()
        if m.group("b"):
            nodes.append(_text(m.group("b"), {"type": "strong"}))
        elif m.group("c"):
            nodes.append(_text(m.group("c"), {"type": "code"}))
        elif m.group("lt"):
            nodes.append(_text(m.group("lt"), {"type": "link", "attrs": {"href": m.group("lu")}}))
        else:
            url = m.group("u")
            stripped = url.rstrip(".,;:!?)")
            nodes.append(_text(stripped, {"type": "link", "attrs": {"href": stripped}}))
            if stripped != url:
                nodes.append(_text(url[len(stripped) :]))
    if pos < len(text):
        nodes.append(_text(text[pos:]))
    return nodes


def _lines_to_inline(lines: Sequence[str]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for i, line in enumerate(lines):
        if i:
            out.append({"type": "hardBreak"})
        out.extend(_inline_nodes(line.strip()))
    return out


def _local_id(*parts: object) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_OID, ":".join(str(p) for p in parts)))


def text_to_adf(text: str) -> dict[str, Any] | None:
    """Markdown subset (headings, paragraphs, bullet/ordered/task lists, fenced code, rules, **bold**, `code`, links,
    bare URLs) to ADF. None for blank input. shortcut: lists are flat (nesting is flattened), no tables/quotes."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    blocks: list[dict[str, Any]] = []
    para: list[str] = []
    items: list[Any] = []  # (kind, payload) of the list being collected
    kind = ""

    def flush_para() -> None:
        if para:
            blocks.append({"type": "paragraph", "content": _lines_to_inline(para)})
            para.clear()

    def flush_list() -> None:
        nonlocal kind
        if not items:
            return
        n = len(blocks)
        if kind == "task":
            content = [
                {
                    "type": "taskItem",
                    "attrs": {"localId": _local_id("item", n, i, body), "state": "DONE" if done else "TODO"},
                    "content": _inline_nodes(body),
                }
                for i, (done, body) in enumerate(items)
            ]
            blocks.append({"type": "taskList", "attrs": {"localId": _local_id("list", n)}, "content": content})
        else:
            li = [{"type": "listItem", "content": [{"type": "paragraph", "content": _inline_nodes(b)}]} for b in items]
            blocks.append({"type": "orderedList" if kind == "ordered" else "bulletList", "content": li})
        items.clear()
        kind = ""

    i = 0
    while i < len(lines):
        line = lines[i]
        i += 1
        if line.strip().startswith("```"):
            flush_para()
            flush_list()
            lang = line.strip()[3:].strip()
            code: list[str] = []
            while i < len(lines) and not lines[i].strip().startswith("```"):
                code.append(lines[i])
                i += 1
            i += 1  # closing fence (or end of input)
            block: dict[str, Any] = {"type": "codeBlock"}
            if lang:
                block["attrs"] = {"language": lang}
            if any(c.strip() for c in code):
                block["content"] = [_text("\n".join(code))]
            blocks.append(block)
            continue
        stripped = line.strip()
        if not stripped:
            flush_para()
            flush_list()
        elif _RULE.fullmatch(stripped):
            flush_para()
            flush_list()
            blocks.append({"type": "rule"})
        elif m := _HEADING.fullmatch(stripped):
            flush_para()
            flush_list()
            blocks.append(
                {"type": "heading", "attrs": {"level": len(m.group(1))}, "content": _inline_nodes(m.group(2))}
            )
        elif m := _TASK.fullmatch(line):
            flush_para()
            if kind != "task":
                flush_list()
                kind = "task"
            items.append((m.group(1) != " ", m.group(2).strip()))
        elif (m := _BULLET.fullmatch(line)) or (m := _ORDERED.fullmatch(line)):
            flush_para()
            want = "bullet" if _BULLET.fullmatch(line) else "ordered"
            if kind != want:
                flush_list()
                kind = want
            items.append(m.group(1).strip())
        else:
            flush_list()
            para.append(line)
    flush_para()
    flush_list()
    return {"version": 1, "type": "doc", "content": blocks} if blocks else None


_MAX_DEPTH = 30


def _marks(node: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    marks = node.get("marks")
    if not isinstance(marks, list):
        return {}
    return {str(m.get("type")): m for m in marks if isinstance(m, dict)}


def _attrs(node: Mapping[str, Any]) -> Mapping[str, Any]:
    attrs = node.get("attrs")
    return attrs if isinstance(attrs, dict) else {}


def _inline_text(nodes: object, depth: int) -> str:
    if not isinstance(nodes, list) or depth > _MAX_DEPTH:
        return ""
    out: list[str] = []
    for n in nodes:
        if not isinstance(n, dict):
            continue
        t, attrs = n.get("type"), _attrs(n)
        if t == "text":
            s = str(n.get("text", ""))
            marks = _marks(n)
            if "code" in marks:
                s = f"`{s}`"
            if "strong" in marks:
                s = f"**{s}**"
            href = _attrs(marks["link"]).get("href") if "link" in marks else None
            if isinstance(href, str) and href != s:
                s = f"[{s}]({href})"
            out.append(s)
        elif t == "hardBreak":
            out.append("\n")
        elif t in ("mention", "emoji", "status"):
            out.append(str(attrs.get("text") or attrs.get("shortName") or ""))
        elif t in ("inlineCard", "blockCard"):
            out.append(str(attrs.get("url") or ""))
        else:
            out.append(_inline_text(n.get("content"), depth + 1))
    return "".join(out)


def _indent(text: str) -> str:
    return text.replace("\n", "\n  ")


def _block_text(node: object, depth: int) -> str:
    if not isinstance(node, dict) or depth > _MAX_DEPTH:
        return ""
    t, attrs, content = node.get("type"), _attrs(node), node.get("content")
    kids = content if isinstance(content, list) else []
    if t == "paragraph":
        return _inline_text(kids, depth)
    if t == "heading":
        level = attrs.get("level")
        return "#" * (level if isinstance(level, int) and 1 <= level <= 6 else 1) + " " + _inline_text(kids, depth)
    if t in ("bulletList", "orderedList"):
        order = attrs.get("order")
        start = order if isinstance(order, int) else 1
        rows = []
        for n, item in enumerate(kids):
            body = _indent(_blocks_text(item.get("content") if isinstance(item, dict) else None, depth + 1, "\n"))
            rows.append(f"{start + n}. {body}" if t == "orderedList" else f"- {body}")
        return "\n".join(rows)
    if t == "taskList":
        rows = []
        for item in kids:
            if isinstance(item, dict):
                done = _attrs(item).get("state") == "DONE"
                rows.append(f"- [{'x' if done else ' '}] {_inline_text(item.get('content'), depth + 1)}")
        return "\n".join(rows)
    if t == "codeBlock":
        lang = attrs.get("language")
        return f"```{lang if isinstance(lang, str) else ''}\n{_inline_text(kids, depth)}\n```"
    if t == "rule":
        return "---"
    if t == "blockquote":
        return "\n".join("> " + line for line in _blocks_text(kids, depth + 1, "\n").split("\n"))
    if t in ("media", "mediaSingle", "mediaGroup"):
        return ""
    return _blocks_text(kids, depth + 1, "\n\n")  # unknown container (panel, expand, table, ...): keep its text


def _blocks_text(nodes: object, depth: int, sep: str) -> str:
    if not isinstance(nodes, list):
        return ""
    return sep.join(s for s in (_block_text(n, depth) for n in nodes) if s)


def adf_to_text(doc: object) -> str:
    """Safe ADF to markdown-ish text for reads: unknown nodes keep their text, malformed input yields '' (never raises).
    A plain string (API v2 style) is returned as is."""
    if isinstance(doc, str):
        return doc
    if not isinstance(doc, dict):
        return ""
    return _blocks_text(doc.get("content"), 0, "\n\n").strip()


# ---- provider ----------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Target:
    base: str  # no trailing slash
    site: str | None  # `https://<site>.atlassian.net`, used for browse links and the admin-webhook API
    headers: dict[str, str]
    auth: tuple[str, str] | None
    api_token: bool


def _parse_ts(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _obj(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _site_extra(creds: Credentials) -> str | None:
    for k in _SITE_KEYS:
        if creds.extra.get(k):
            return creds.extra[k]
    return None


def _status_category(key: object) -> str | None:
    return CATEGORIES.get(str(key)) if key else None


class JiraProvider(BaseProvider):
    key = "jira"
    display_name = "Jira Cloud"
    supports_oauth = True
    # `*.atlassian.net` matches any sub-domain; the per-connection site is pinned to ONE label by normalize_site_url.
    allowed_hosts = ("*.atlassian.net", "api.atlassian.com", "auth.atlassian.com")

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport

    # -- plumbing --

    def _target(self, creds: Credentials) -> _Target:
        site_raw = _site_extra(creds)
        if creds.email or site_raw:
            if not creds.email or not site_raw:
                raise ProviderError("config", "Jira API-token auth needs the account e-mail and the site URL")
            own = normalize_site_url(site_raw)
            return _Target(own, own, {"Accept": "application/json"}, (creds.email, creds.access_token), True)
        cloud_id = str(creds.config.get("cloudId") or "")
        if not _CLOUD_ID_RE.fullmatch(cloud_id):
            raise ProviderError("config", "The Jira connection has no valid cloudId; reconnect it")
        site: str | None
        try:
            site = normalize_site_url(str(creds.config.get("site") or ""))
        except ProviderError:
            site = None
        headers = {"Accept": "application/json", "Authorization": f"Bearer {creds.access_token}"}
        return _Target(f"{GATEWAY}/{cloud_id}", site, headers, None, False)

    async def _send(
        self,
        creds: Credentials,
        method: str,
        path: str,
        *,
        json: Any = None,
        params: Mapping[str, str] | None = None,
    ) -> httpx.Response:
        t = self._target(creds)
        async with SafeHttp(self.allowed_hosts, transport=self._transport) as http:
            return await http.request(method, t.base + path, headers=t.headers, json=json, params=params, auth=t.auth)

    @staticmethod
    def _json(response: httpx.Response) -> Any:
        if not response.content:
            return None
        try:
            return response.json()
        except ValueError:
            raise ProviderError("transient", "Jira returned an unreadable response") from None

    async def _call(
        self,
        creds: Credentials,
        method: str,
        path: str,
        *,
        json: Any = None,
        params: Mapping[str, str] | None = None,
    ) -> Any:
        response = await self._send(creds, method, path, json=json, params=params)
        raise_for_status(response)
        return self._json(response)

    async def _write(self, creds: Credentials, method: str, path: str, fields: dict[str, Any]) -> Any:
        """Create/edit; a project whose priority scheme lacks our priority name gets the write retried without it."""
        response = await self._send(creds, method, path, json={"fields": fields})
        if response.status_code == 400 and "priority" in fields:
            rest = {k: v for k, v in fields.items() if k != "priority"}
            if method == "PUT" and not rest:
                return None
            response = await self._send(creds, method, path, json={"fields": rest})
        raise_for_status(response)
        return self._json(response)

    def _issue(self, raw: object, site: str | None) -> ExternalIssue:
        if not isinstance(raw, dict) or not raw.get("id"):
            raise ProviderError("transient", "Jira returned an unexpected issue payload")
        fields = _obj(raw.get("fields"))
        status = _obj(fields.get("status"))
        project = _obj(fields.get("project"))
        key = raw.get("key")
        return ExternalIssue(
            id=str(raw["id"]),
            key=str(key) if key else None,
            url=f"{site}/browse/{key}" if site and key else None,
            title=str(fields.get("summary") or ""),
            status_id=str(status["id"]) if status.get("id") is not None else None,
            updated_at=_parse_ts(fields.get("updated")),
            description=adf_to_text(fields.get("description")) if fields.get("description") else None,
            container_id=str(project["id"]) if project.get("id") is not None else None,
        )

    @staticmethod
    def _container(container_id: str) -> str:
        if not _NUMERIC_ID_RE.fullmatch(container_id):
            raise ProviderError("config", "Invalid Jira project id")
        return container_id

    # -- account / metadata --

    async def verify(self, creds: Credentials) -> AccountInfo:
        config: dict[str, Any] = {}
        if not (creds.email or _site_extra(creds)):  # OAuth: resolve the site (cloudId) the grant applies to
            resources = await self._oauth_get(creds, RESOURCES_URL)
            sites = [r for r in resources if isinstance(r, dict) and r.get("id") and r.get("url")]
            jira = [r for r in sites if any("jira" in str(s) for s in r.get("scopes") or [])]
            wanted = str(creds.config.get("cloudId") or "")
            pick = next((r for r in jira if r["id"] == wanted), None) or (jira[0] if jira else None)
            if pick is None:
                raise ProviderError("config", "The Atlassian grant does not include a Jira site")
            config = {"cloudId": str(pick["id"]), "site": str(pick["url"]), "siteName": str(pick.get("name") or "")}
            creds = Credentials(
                creds.access_token, creds.refresh_token, creds.expires_at, None, creds.extra, {**creds.config, **config}
            )
        else:
            config = {"site": self._target(creds).base}
        me = await self._call(creds, "GET", "/rest/api/3/myself")
        if not isinstance(me, dict) or not me.get("accountId"):
            raise ProviderError("auth", "Jira did not identify the account")
        return AccountInfo(str(me["accountId"]), str(me.get("displayName") or me["accountId"]), config)

    async def _oauth_get(self, creds: Credentials, url: str) -> list[Any]:
        async with SafeHttp(self.allowed_hosts, transport=self._transport) as http:
            response = await http.request(
                "GET", url, headers={"Accept": "application/json", "Authorization": f"Bearer {creds.access_token}"}
            )
        raise_for_status(response)
        data = self._json(response)
        return data if isinstance(data, list) else []

    async def list_containers(self, creds: Credentials, config: Mapping[str, Any] | None = None) -> list[Container]:
        query = str((config or {}).get("query") or "")
        out: list[Container] = []
        start = 0
        for _ in range(MAX_PAGES):
            params = {"startAt": str(start), "maxResults": "50", "orderBy": "name"}
            if query:
                params["query"] = query
            page = await self._call(creds, "GET", "/rest/api/3/project/search", params=params)
            values = page.get("values") if isinstance(page, dict) else None
            if not isinstance(values, list) or not values:
                break
            out += [Container(str(p["id"]), f"{p.get('name', p['id'])} ({p.get('key', p['id'])})") for p in values]
            if page.get("isLast", True):
                break
            start += len(values)
        return out

    async def list_statuses(self, creds: Credentials, container_id: str) -> list[Status]:
        pid = self._container(container_id)
        data = await self._call(creds, "GET", f"/rest/api/3/project/{pid}/statuses")
        seen: dict[str, Status] = {}
        for issue_type in data if isinstance(data, list) else []:
            if not isinstance(issue_type, dict) or issue_type.get("subtask"):
                continue
            for s in issue_type.get("statuses") or []:
                if isinstance(s, dict) and s.get("id") is not None and str(s["id"]) not in seen:
                    cat = s.get("statusCategory")
                    seen[str(s["id"])] = Status(
                        str(s["id"]), str(s.get("name") or s["id"]), _status_category(cat.get("key") if cat else None)
                    )
        return list(seen.values())

    async def _issue_type_id(self, creds: Credentials, project_id: str) -> str:
        """`Task` when the project has it, else the first non-subtask issue type."""
        types: list[dict[str, Any]] = []
        start = 0
        for _ in range(MAX_PAGES):
            params = {"startAt": str(start), "maxResults": "50"}
            page = await self._call(
                creds, "GET", f"/rest/api/3/issue/createmeta/{project_id}/issuetypes", params=params
            )
            batch = page.get("issueTypes") if isinstance(page, dict) else None
            if not isinstance(batch, list) or not batch:
                break
            types += [t for t in batch if isinstance(t, dict) and t.get("id") and not t.get("subtask")]
            start += len(batch)
            if start >= int(page.get("total") or 0):
                break
        for t in types:
            if str(t.get("name", "")).lower() == "task":
                return str(t["id"])
        if types:
            return str(types[0]["id"])
        raise ProviderError("config", "The Jira project has no issue type that can be created")

    # -- issues --

    async def create_issue(self, creds: Credentials, container_id: str, draft: IssueDraft) -> ExternalIssue:
        pid = self._container(container_id)
        fields: dict[str, Any] = {
            "project": {"id": pid},
            "issuetype": {"id": await self._issue_type_id(creds, pid)},
            "summary": _summary(draft.title),
            "priority": {"name": PRIORITIES.get(draft.priority, "Medium")},
        }
        if adf := text_to_adf(draft.description):
            fields["description"] = adf
        created = await self._write(creds, "POST", "/rest/api/3/issue", fields)
        if not isinstance(created, dict) or not created.get("id"):
            raise ProviderError("transient", "Jira did not return the created issue")
        issue = await self.get_issue(creds, str(created["id"]))
        if draft.status_id and issue.status_id != draft.status_id:
            try:
                await self._transition(creds, issue.id, draft.status_id)
            except ProviderError as exc:
                if (
                    exc.kind != "permanent"
                ):  # the issue exists: a missing transition must not trigger a duplicate create
                    raise
            issue = await self.get_issue(creds, issue.id)
        return issue

    async def update_issue(self, creds: Credentials, external_id: str, patch: IssuePatch) -> ExternalIssue:
        ref = quote(external_id, safe="")
        fields: dict[str, Any] = {}
        if patch.title is not None:
            fields["summary"] = _summary(patch.title)
        if patch.description is not None:
            fields["description"] = text_to_adf(patch.description)  # None clears it
        if patch.priority is not None:
            fields["priority"] = {"name": PRIORITIES.get(patch.priority, "Medium")}
        if fields:
            await self._write(creds, "PUT", f"/rest/api/3/issue/{ref}", fields)
        if patch.status_id is not None:
            current = await self.get_issue(creds, external_id)
            if current.status_id != patch.status_id:
                await self._transition(creds, external_id, patch.status_id)
        return await self.get_issue(creds, external_id)

    async def _transition(self, creds: Credentials, external_id: str, status_id: str) -> None:
        ref = quote(external_id, safe="")
        data = await self._call(creds, "GET", f"/rest/api/3/issue/{ref}/transitions")
        found = [
            t
            for t in (data.get("transitions") if isinstance(data, dict) else None) or []
            if isinstance(t, dict)
            and isinstance(t.get("to"), dict)
            and str(t["to"].get("id")) == status_id
            and t.get("isAvailable", True)
        ]
        if not found:
            raise ProviderError(
                "permanent", f"Jira has no workflow transition to status {status_id} from the issue's current status"
            )
        for t in sorted(found, key=lambda t: bool(t.get("hasScreen"))):  # screen-less transitions first
            response = await self._send(
                creds, "POST", f"/rest/api/3/issue/{ref}/transitions", json={"transition": {"id": str(t["id"])}}
            )
            if response.status_code != 400:  # 400 = the transition screen needs fields we cannot supply; try the next
                raise_for_status(response)
                return
        raise ProviderError("permanent", f"Jira rejected every transition to status {status_id} (required fields?)")

    async def get_issue(self, creds: Credentials, external_id: str) -> ExternalIssue:
        raw = await self._call(
            creds, "GET", f"/rest/api/3/issue/{quote(external_id, safe='')}", params={"fields": ISSUE_FIELDS}
        )
        return self._issue(raw, self._target(creds).site)

    async def add_comment(self, creds: Credentials, external_id: str, body: str) -> None:
        adf = text_to_adf(body) or text_to_adf("(empty comment)")
        await self._call(creds, "POST", f"/rest/api/3/issue/{quote(external_id, safe='')}/comment", json={"body": adf})

    async def list_changed(
        self, creds: Credentials, container_id: str, cursor: str | None
    ) -> tuple[list[ExternalIssue], str | None]:
        """Cursor = newest `updated` seen, in epoch milliseconds (unquoted epoch ms is timezone-proof in JQL)."""
        pid = self._container(container_id)
        if cursor is None or not cursor.isdigit():
            return [], str(int(time.time() * 1000))  # baseline: the engine does not import the backlog
        since = max(int(cursor) - OVERLAP_MS, 0)
        site = self._target(creds).site
        issues: list[ExternalIssue] = []
        token: str | None = None
        for _ in range(MAX_PAGES):
            params = {
                "jql": f"project = {pid} AND updated >= {since} ORDER BY updated ASC",
                "fields": ISSUE_FIELDS,
                "maxResults": str(PAGE_SIZE),
            }
            if token:
                params["nextPageToken"] = token
            page = await self._call(creds, "GET", "/rest/api/3/search/jql", params=params)
            if not isinstance(page, dict):
                break
            issues += [self._issue(i, site) for i in page.get("issues") or []]
            token = page.get("nextPageToken")
            if page.get("isLast", True) or not token:
                break
        newest = max((int(i.updated_at.timestamp() * 1000) for i in issues if i.updated_at), default=int(cursor))
        return issues, str(max(newest, int(cursor)))

    # -- webhooks --
    # Only API-token connections register: the admin webhook API (/rest/webhooks/1.0) is the one that supports a
    # `secret` (X-Hub-Signature, HMAC). The OAuth dynamic webhook API cannot take a secret (JWT signed with the app's
    # client secret, which verify_webhook does not receive), needs refreshing every 30 days and is limited per user, so
    # OAuth connections poll (register_webhook returns None).

    async def register_webhook(self, creds: Credentials, container_id: str, url: str, secret: str) -> str | None:
        t = self._target(creds)
        if not t.api_token:
            return None
        body = {
            "name": "Foundry sync",
            "url": url,
            "events": list(WEBHOOK_EVENTS),
            "filters": {"issue-related-events-section": f"project = {self._container(container_id)}"},
            "excludeBody": False,
            "secret": secret,
        }
        response = await self._send(creds, "POST", "/rest/webhooks/1.0/webhook", json=body)
        if response.status_code in (401, 403, 404, 405):
            return None  # not a Jira administrator (or the endpoint is closed to API tokens): fall back to polling
        raise_for_status(response)
        data = self._json(response)
        hook_id = str(data.get("self", "")).rstrip("/").rsplit("/", 1)[-1] if isinstance(data, dict) else ""
        if not _NUMERIC_ID_RE.fullmatch(hook_id):
            raise ProviderError("permanent", "Jira did not return a webhook id")
        return hook_id

    async def delete_webhook(self, creds: Credentials, container_id: str, webhook_id: str) -> None:
        if not self._target(creds).api_token or not _NUMERIC_ID_RE.fullmatch(webhook_id):
            return None
        response = await self._send(creds, "DELETE", f"/rest/webhooks/1.0/webhook/{webhook_id}")
        if response.status_code != 404:
            raise_for_status(response)

    def verify_webhook(self, headers: Mapping[str, str], body: bytes, secret: str) -> bool:
        if not secret:
            return False
        lowered = {k.lower(): v for k, v in headers.items()}
        method, _, digest = lowered.get("x-hub-signature", "").partition("=")
        if method.strip().lower() != "sha256" or not digest:
            return False
        expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected.encode(), digest.strip().lower().encode())

    def parse_webhook(self, headers: Mapping[str, str], body: bytes) -> list[InboundEvent]:
        try:
            data = json.loads(body)
        except ValueError:
            return []
        if not isinstance(data, dict) or not isinstance(data.get("issue"), dict):
            return []
        kind = _EVENT_KINDS.get(str(data.get("webhookEvent")))
        raw = data["issue"]
        if kind is None or not raw.get("id"):
            return []
        delivery = {k.lower(): v for k, v in headers.items()}.get("x-atlassian-webhook-identifier")
        issue = None
        if kind in ("issue_created", "issue_updated"):
            fields = raw.get("fields") if isinstance(raw.get("fields"), dict) else {}
            if fields.get("summary") and isinstance(fields.get("status"), dict) and fields.get("updated"):
                issue = self._issue(raw, None)  # partial payloads are re-fetched by the engine
        project = (raw.get("fields") or {}).get("project") if isinstance(raw.get("fields"), dict) else None
        container = str(project["id"]) if isinstance(project, dict) and project.get("id") is not None else None
        return [InboundEvent(kind, str(raw["id"]), delivery, container, issue)]  # type: ignore[arg-type]

    # -- OAuth 2.0 (3LO) --

    def authorize_url(self, app: OAuthApp, redirect_uri: str, state: str) -> str:
        query = urlencode(
            {
                "audience": "api.atlassian.com",
                "client_id": app.client_id,
                "scope": OAUTH_SCOPES,
                "redirect_uri": redirect_uri,
                "state": state,
                "response_type": "code",
                "prompt": "consent",
            },
            quote_via=quote,
        )
        return f"{AUTHORIZE_URL}?{query}"

    async def _token(self, payload: dict[str, str]) -> dict[str, Any]:
        async with SafeHttp(self.allowed_hosts, transport=self._transport) as http:
            response = await http.request("POST", TOKEN_URL, headers={"Accept": "application/json"}, json=payload)
        raise_for_status(response)
        data = self._json(response)
        if not isinstance(data, dict) or not data.get("access_token"):
            raise ProviderError("auth", "Atlassian did not return an access token")
        return data

    async def exchange_code(self, app: OAuthApp, code: str, redirect_uri: str) -> Credentials:
        data = await self._token(
            {
                "grant_type": "authorization_code",
                "client_id": app.client_id,
                "client_secret": app.client_secret,
                "code": code,
                "redirect_uri": redirect_uri,
            }
        )
        return Credentials(
            access_token=str(data["access_token"]),
            refresh_token=data.get("refresh_token"),
            expires_at=time.time() + float(data.get("expires_in") or 3600),
        )

    async def refresh(self, app: OAuthApp, creds: Credentials) -> Credentials:
        if not creds.refresh_token:
            raise ProviderError("auth", "No refresh token; reconnect Jira")
        data = await self._token(
            {
                "grant_type": "refresh_token",
                "client_id": app.client_id,
                "client_secret": app.client_secret,
                "refresh_token": creds.refresh_token,
            }
        )
        return Credentials(
            access_token=str(data["access_token"]),
            refresh_token=data.get("refresh_token") or creds.refresh_token,  # rotating: persist the new one
            expires_at=time.time() + float(data.get("expires_in") or 3600),
            email=creds.email,
            extra=creds.extra,
            config=creds.config,
        )


def _summary(title: str) -> str:
    return " ".join(title.split())[:255] or "(untitled)"


PROVIDER = JiraProvider()
