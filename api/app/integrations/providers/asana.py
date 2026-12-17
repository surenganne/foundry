"""Asana adapter. Containers are projects; "statuses" are the project's board sections plus a synthetic `completed`
marker (Asana tasks have no workflow-status field). See docs/connectors/asana.md for the model and the doc links."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlencode

import httpx

from app.integrations.base import (
    AccountInfo,
    BaseProvider,
    Container,
    Credentials,
    EventKind,
    ExternalIssue,
    Handshake,
    InboundEvent,
    IssueDraft,
    IssuePatch,
    OAuthApp,
    Status,
)
from app.integrations.errors import ProviderError
from app.integrations.http import SafeHttp, raise_for_status

API = "https://app.asana.com/api/1.0"
AUTHORIZE_URL = "https://app.asana.com/-/oauth_authorize"
TOKEN_URL = "https://app.asana.com/-/oauth_token"  # noqa: S105 - an endpoint, not a secret
COMPLETED = "completed"  # synthetic status id: the task's `completed` flag
TASK_FIELDS = "name,notes,completed,modified_at,permalink_url,memberships.project.gid,memberships.section.gid"
PAGE = "100"
MAX_PAGES = 100
# Task events (and story events, used for comments) are all the engine needs from a project webhook.
HOOK_FILTERS = [{"resource_type": "task", "action": a} for a in ("changed", "added", "removed", "deleted", "undeleted")]
HOOK_FILTERS.append({"resource_type": "story", "action": "added"})


def _ts(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


class AsanaProvider(BaseProvider):
    key = "asana"
    display_name = "Asana"
    supports_oauth = True
    allowed_hosts = ("app.asana.com",)

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport

    # -- plumbing ------------------------------------------------------------------------------------------------
    async def _send(
        self,
        creds: Credentials,
        method: str,
        path: str,
        *,
        params: Mapping[str, str] | None = None,
        body: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        headers = {"Authorization": f"Bearer {creds.access_token}", "Accept": "application/json"}
        async with SafeHttp(self.allowed_hosts, transport=self._transport) as http:
            response = await http.request(
                method,
                f"{API}{path}",
                headers=headers,
                params=params,
                json={"data": body} if body is not None else None,
            )
        raise_for_status(response)
        return _json(response)

    async def _paged(self, creds: Credentials, path: str, params: Mapping[str, str]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        query = {**params, "limit": PAGE}
        for _ in range(MAX_PAGES):
            payload = await self._send(creds, "GET", path, params=query)
            out.extend(x for x in payload.get("data") or [] if isinstance(x, dict))
            nxt = payload.get("next_page")
            offset = nxt.get("offset") if isinstance(nxt, dict) else None
            if not offset:
                return out
            query = {**params, "limit": PAGE, "offset": str(offset)}
        raise ProviderError("permanent", "Too many pages returned by the provider")

    @staticmethod
    def _issue(task: Mapping[str, Any]) -> ExternalIssue:
        memberships = [m for m in task.get("memberships") or [] if isinstance(m, dict)]
        member = memberships[0] if memberships else {}
        project = (member.get("project") or {}).get("gid")
        section = (member.get("section") or {}).get("gid")
        status = COMPLETED if task.get("completed") else section
        return ExternalIssue(
            id=str(task["gid"]),
            key=None,
            url=task.get("permalink_url"),
            title=str(task.get("name") or ""),
            status_id=str(status) if status else None,
            updated_at=_ts(task.get("modified_at")),
            description=task.get("notes"),
            container_id=str(project) if project else None,
        )

    # -- Provider ------------------------------------------------------------------------------------------------
    async def verify(self, creds: Credentials) -> AccountInfo:
        data = (await self._send(creds, "GET", "/users/me", params={"opt_fields": "name"})).get("data") or {}
        if not data.get("gid"):
            raise ProviderError("permanent", "Unexpected response from the provider")
        return AccountInfo(str(data["gid"]), str(data.get("name") or "Asana"))

    async def list_containers(self, creds: Credentials, config: Mapping[str, Any] | None = None) -> list[Container]:
        query = str((config or {}).get("query") or "").strip().lower()
        out: list[Container] = []
        for ws in await self._paged(creds, "/workspaces", {"opt_fields": "name"}):
            projects = await self._paged(
                creds, "/projects", {"workspace": str(ws["gid"]), "archived": "false", "opt_fields": "name"}
            )
            out += [Container(str(p["gid"]), str(p.get("name") or p["gid"])) for p in projects]
        return [c for c in out if query in c.name.lower()]

    async def list_statuses(self, creds: Credentials, container_id: str) -> list[Status]:
        sections = await self._paged(creds, f"/projects/{container_id}/sections", {"opt_fields": "name"})
        statuses = [Status(str(s["gid"]), str(s.get("name") or s["gid"])) for s in sections]
        return [*statuses, Status(COMPLETED, "Completed", "done")]

    async def _apply_status(self, creds: Credentials, task_id: str, status_id: str) -> None:
        if status_id != COMPLETED:
            await self._send(creds, "POST", f"/sections/{status_id}/addTask", body={"task": task_id})

    async def create_issue(self, creds: Credentials, container_id: str, draft: IssueDraft) -> ExternalIssue:
        body: dict[str, Any] = {"name": draft.title, "notes": draft.description, "projects": [container_id]}
        if draft.status_id == COMPLETED:
            body["completed"] = True
        created = (await self._send(creds, "POST", "/tasks", body=body)).get("data") or {}
        task_id = str(created.get("gid") or "")
        if not task_id:
            raise ProviderError("permanent", "Unexpected response from the provider")
        if draft.status_id:
            await self._apply_status(creds, task_id, draft.status_id)
        return await self.get_issue(creds, task_id)

    async def update_issue(self, creds: Credentials, external_id: str, patch: IssuePatch) -> ExternalIssue:
        fields: dict[str, Any] = {}
        if patch.title is not None:
            fields["name"] = patch.title
        if patch.description is not None:
            fields["notes"] = patch.description
        if patch.status_id is not None:
            fields["completed"] = patch.status_id == COMPLETED  # moving to a column reopens a completed task
        if fields:
            await self._send(creds, "PUT", f"/tasks/{external_id}", body=fields)
        if patch.status_id is not None:
            await self._apply_status(creds, external_id, patch.status_id)
        return await self.get_issue(creds, external_id)

    async def get_issue(self, creds: Credentials, external_id: str) -> ExternalIssue:
        payload = await self._send(creds, "GET", f"/tasks/{external_id}", params={"opt_fields": TASK_FIELDS})
        task = payload.get("data")
        if not isinstance(task, dict) or not task.get("gid"):
            raise ProviderError("permanent", "Unexpected response from the provider")
        return self._issue(task)

    async def add_comment(self, creds: Credentials, external_id: str, body: str) -> None:
        await self._send(creds, "POST", f"/tasks/{external_id}/stories", body={"text": body})

    async def list_changed(
        self, creds: Credentials, container_id: str, cursor: str | None
    ) -> tuple[list[ExternalIssue], str | None]:
        if cursor is None:  # baseline; shortcut: client clock, a skewed clock can skip or repeat a few changes
            return [], datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        tasks = await self._paged(
            creds, "/tasks", {"project": container_id, "modified_since": cursor, "opt_fields": TASK_FIELDS}
        )
        issues = [self._issue(t) for t in tasks if t.get("gid")]
        stamps = [i.updated_at for i in issues if i.updated_at]
        newest = max(stamps).astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z" if stamps else cursor
        return issues, newest

    async def register_webhook(self, creds: Credentials, container_id: str, url: str, secret: str) -> str | None:
        # Asana chooses the signing secret itself (delivered in the handshake); `secret` is unused.
        body = {"resource": container_id, "target": url, "filters": HOOK_FILTERS}
        data = (await self._send(creds, "POST", "/webhooks", body=body)).get("data") or {}
        return str(data["gid"]) if data.get("gid") else None

    async def delete_webhook(self, creds: Credentials, container_id: str, webhook_id: str) -> None:
        try:
            await self._send(creds, "DELETE", f"/webhooks/{webhook_id}")
        except ProviderError as exc:
            if exc.kind != "not_found":  # already gone (Asana deletes failing hooks itself)
                raise

    def handshake(self, headers: Mapping[str, str], body: bytes) -> Handshake | None:
        secret = {k.lower(): v for k, v in headers.items()}.get("x-hook-secret")
        if not secret:
            return None
        return Handshake(headers={"X-Hook-Secret": secret}, new_secret=secret)

    def verify_webhook(self, headers: Mapping[str, str], body: bytes, secret: str) -> bool:
        signature = {k.lower(): v for k, v in headers.items()}.get("x-hook-signature")
        if not secret or not signature:
            return False
        expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, signature.strip().lower())

    def parse_webhook(self, headers: Mapping[str, str], body: bytes) -> list[InboundEvent]:
        try:
            events = json.loads(body or b"{}").get("events") or []
        except (ValueError, AttributeError):
            return []
        out: dict[tuple[str, str], InboundEvent] = {}
        for ev in events if isinstance(events, list) else []:
            if not isinstance(ev, dict):
                continue
            resource = ev.get("resource") or {}
            parent = ev.get("parent") or {}
            kind: EventKind
            rtype, gid, action = resource.get("resource_type"), str(resource.get("gid") or ""), ev.get("action")
            if rtype == "story" and action == "added" and parent.get("resource_type") == "task":
                kind, gid = "comment", str(parent.get("gid") or "")
            elif rtype == "task" and parent.get("resource_type") != "task":  # a task parent means a subtask
                kinds: dict[str, EventKind] = {
                    "added": "issue_created",
                    "deleted": "issue_deleted",
                    "removed": "issue_deleted",
                }
                kind = kinds.get(str(action), "issue_updated")
            else:
                continue
            if gid:
                container = str(parent["gid"]) if parent.get("resource_type") == "project" else None
                # Events are thin (no timestamp): the engine fetches the task with get_issue.
                out.setdefault((kind, gid), InboundEvent(kind, gid, None, container))
        return list(out.values())

    # -- OAuth ---------------------------------------------------------------------------------------------------
    def authorize_url(self, app: OAuthApp, redirect_uri: str, state: str) -> str:
        params = {"client_id": app.client_id, "redirect_uri": redirect_uri, "response_type": "code", "state": state}
        scopes = os.environ.get("ASANA_OAUTH_SCOPES", "").strip()  # only for apps registered with specific scopes
        if scopes:
            params["scope"] = scopes
        return f"{AUTHORIZE_URL}?{urlencode(params)}"

    async def _token(self, form: Mapping[str, str]) -> dict[str, Any]:
        async with SafeHttp(self.allowed_hosts, transport=self._transport) as http:
            response = await http.request("POST", TOKEN_URL, data=form, headers={"Accept": "application/json"})
        raise_for_status(response)
        payload = _json(response)
        if not payload.get("access_token"):
            raise ProviderError("permanent", "Unexpected response from the provider")
        return payload

    @staticmethod
    def _creds(payload: Mapping[str, Any], fallback_refresh: str | None) -> Credentials:
        expires = payload.get("expires_in")
        return Credentials(
            access_token=str(payload["access_token"]),
            refresh_token=payload.get("refresh_token") or fallback_refresh,
            expires_at=datetime.now(UTC).timestamp() + float(expires) if isinstance(expires, int | float) else None,
        )

    async def exchange_code(self, app: OAuthApp, code: str, redirect_uri: str) -> Credentials:
        form = {
            "grant_type": "authorization_code",
            "client_id": app.client_id,
            "client_secret": app.client_secret,
            "redirect_uri": redirect_uri,
            "code": code,
        }
        return self._creds(await self._token(form), None)

    async def refresh(self, app: OAuthApp, creds: Credentials) -> Credentials:
        if not creds.refresh_token:
            raise ProviderError("auth", "No refresh token is stored for this connection")
        form = {
            "grant_type": "refresh_token",
            "client_id": app.client_id,
            "client_secret": app.client_secret,
            "refresh_token": creds.refresh_token,
        }
        return self._creds(await self._token(form), creds.refresh_token)


def _json(response: httpx.Response) -> dict[str, Any]:
    try:
        payload = response.json()
    except ValueError:
        raise ProviderError("permanent", "The provider returned an unreadable response") from None
    if not isinstance(payload, dict):
        raise ProviderError("permanent", "The provider returned an unreadable response")
    return payload


PROVIDER = AsanaProvider()
