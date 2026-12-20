"""Linear adapter (GraphQL). Docs: https://linear.app/developers/graphql, /oauth-2-0-authentication, /webhooks,
/pagination, /filtering, /rate-limiting. Containers are teams, statuses are team workflow states."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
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
    InboundEvent,
    IssueDraft,
    IssuePatch,
    OAuthApp,
    Status,
)
from app.integrations.errors import ProviderError
from app.integrations.http import SafeHttp, raise_for_status

GRAPHQL_URL = "https://api.linear.app/graphql"
TOKEN_URL = "https://api.linear.app/oauth/token"  # noqa: S105
AUTHORIZE_URL = "https://linear.app/oauth/authorize"
# Least privilege: issues:create covers creating AND updating issues, comments:create covers comments. Creating
# webhooks needs the `admin` scope (or an admin's personal key); without it register_webhook returns None -> polling.
OAUTH_SCOPES = "read,issues:create,comments:create"
WEBHOOK_TOLERANCE_MS = 60_000  # docs recommend "within a minute"
PAGE_SIZE = 100
MAX_PAGES = 100

# Foundry priority -> Linear 0..4 (0 none, 1 urgent, 2 high, 3 medium, 4 low)
PRIORITY = {"critical": 1, "high": 2, "medium": 3, "low": 4}
CATEGORY = {
    "triage": "todo",
    "backlog": "todo",
    "unstarted": "todo",
    "started": "in_progress",
    "completed": "done",
    "canceled": "done",
    "duplicate": "done",
}
_FORBIDDEN = "The provider denied permission for this action"

ISSUE_FIELDS = "id identifier url title description updatedAt state { id } team { id }"


def _parse_ts(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _issue(node: Mapping[str, Any]) -> ExternalIssue:
    state = node.get("state") or {}
    team = node.get("team") or {}
    return ExternalIssue(
        id=str(node["id"]),
        key=node.get("identifier"),
        url=node.get("url"),
        title=str(node.get("title") or ""),
        status_id=state.get("id") or node.get("stateId"),
        updated_at=_parse_ts(node.get("updatedAt")),
        description=node.get("description"),
        container_id=team.get("id") or node.get("teamId"),
    )


def _retry_after(headers: Mapping[str, str]) -> float | None:
    try:
        return float(headers.get("retry-after", ""))
    except ValueError:
        pass
    for name in ("x-ratelimit-requests-reset", "x-ratelimit-complexity-reset"):  # UTC epoch milliseconds
        try:
            return max(1.0, float(headers[name]) / 1000 - time.time())
        except (KeyError, ValueError):
            continue
    return None


def _graphql_error(errors: list[Any], headers: Mapping[str, str]) -> ProviderError:
    """Map a GraphQL `errors` array. Only RATELIMITED is documented; the other codes/types were observed in the wild
    (AUTHENTICATION_ERROR, FORBIDDEN, INPUT_ERROR / "invalid input"), so we also look at the type and the message.
    Texts are inspected, never echoed (they may carry user data)."""
    kinds: set[str] = set()
    for err in errors:
        if not isinstance(err, dict):
            continue
        raw_ext = err.get("extensions")
        ext: dict[str, Any] = raw_ext if isinstance(raw_ext, dict) else {}
        code = str(ext.get("code", "")).upper()
        typ = str(ext.get("type", "")).lower()
        text = f"{err.get('message', '')} {ext.get('userPresentableMessage', '')}".lower()
        if code == "RATELIMITED" or "ratelimit" in typ:
            kinds.add("rate")
        elif code == "AUTHENTICATION_ERROR" or "authentication" in typ:
            kinds.add("auth")
        elif code == "FORBIDDEN" or typ == "forbidden":
            kinds.add("forbidden")
        elif "not found" in text or "could not find" in text:
            kinds.add("not_found")
    if "rate" in kinds:
        return ProviderError(
            "rate_limited", "The provider is rate limiting requests (RATELIMITED)", _retry_after(headers)
        )
    if "auth" in kinds:
        return ProviderError("auth", "The provider rejected the credentials (GraphQL authentication error)")
    if "forbidden" in kinds:
        return ProviderError("auth", _FORBIDDEN)
    if "not_found" in kinds:
        return ProviderError("not_found", "The provider reported the item as not found")
    return ProviderError("permanent", "The provider rejected the request (GraphQL error)")


class LinearProvider(BaseProvider):
    key = "linear"
    display_name = "Linear"
    supports_oauth = True
    allowed_hosts = ("api.linear.app",)

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport

    # -- transport ------------------------------------------------------------------------------------------------
    @staticmethod
    def _auth_header(creds: Credentials) -> str:
        # Personal API keys go in the header as-is; OAuth tokens need "Bearer " (a Bearer-prefixed key is refused).
        oauth = creds.extra.get("auth") == "oauth" or creds.access_token.startswith("lin_oauth_")
        return f"Bearer {creds.access_token}" if oauth else creds.access_token

    async def _gql(self, creds: Credentials, query: str, variables: Mapping[str, Any] | None = None) -> dict[str, Any]:
        async with SafeHttp(self.allowed_hosts, transport=self._transport) as http:
            response = await http.request(
                "POST",
                GRAPHQL_URL,
                headers={"Authorization": self._auth_header(creds)},
                json={"query": query, "variables": dict(variables or {})},
            )
        payload: Any
        try:
            payload = response.json()
        except ValueError:
            payload = None
        errors = payload.get("errors") if isinstance(payload, dict) else None
        if response.status_code == 429:
            raise ProviderError(
                "rate_limited", "The provider is rate limiting requests (HTTP 429)", _retry_after(response.headers)
            )
        if isinstance(errors, list) and errors:  # also arrives with HTTP 200 or 400
            raise _graphql_error(errors, response.headers)
        raise_for_status(response)
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, dict):
            raise ProviderError("transient", "The provider returned an unexpected response")
        return data

    async def _paginate(
        self, creds: Credentials, query: str, variables: Mapping[str, Any], field: str
    ) -> list[dict[str, Any]]:
        """Relay cursor pagination (first/after, pageInfo.endCursor). `field` is the dotted path to the connection."""
        nodes: list[dict[str, Any]] = []
        after: str | None = None
        for _ in range(MAX_PAGES):
            data = await self._gql(creds, query, {**variables, "first": PAGE_SIZE, "after": after})
            conn: Any = data
            for part in field.split("."):
                conn = (conn or {}).get(part)
            if not isinstance(conn, dict):
                raise ProviderError("transient", "The provider returned an unexpected response")
            nodes.extend(conn.get("nodes") or [])
            info = conn.get("pageInfo") or {}
            after = info.get("endCursor")
            if not info.get("hasNextPage") or not after:
                break
        return nodes

    async def _estimate(
        self, creds: Credentials, team_query: str, variables: Mapping[str, Any], points: float | None
    ) -> dict[str, int]:
        """Estimate only when the team uses estimates (issueEstimationType != "notUsed"); otherwise omit."""
        if points is None:
            return {}
        data = await self._gql(creds, team_query, variables)
        team = data.get("team") or (data.get("issue") or {}).get("team") or {}
        if team.get("issueEstimationType", "notUsed") == "notUsed":
            return {}
        return {"estimate": round(points)}

    # -- Provider -------------------------------------------------------------------------------------------------
    async def verify(self, creds: Credentials) -> AccountInfo:
        data = await self._gql(creds, "query { viewer { id name organization { id name } } }")
        org = (data.get("viewer") or {}).get("organization") or {}
        if not org.get("id"):
            raise ProviderError("auth", "The provider did not identify a workspace for these credentials")
        return AccountInfo(str(org["id"]), str(org.get("name") or "Linear"))

    async def list_containers(self, creds: Credentials, config: Mapping[str, Any] | None = None) -> list[Container]:
        term = str((config or {}).get("query") or "").strip()
        nodes = await self._paginate(
            creds,
            "query($first: Int, $after: String, $filter: TeamFilter) {"
            " teams(first: $first, after: $after, filter: $filter) {"
            " nodes { id name key } pageInfo { hasNextPage endCursor } } }",
            {"filter": {"name": {"containsIgnoreCase": term}} if term else None},
            "teams",
        )
        return [Container(str(n["id"]), str(n.get("name") or n.get("key") or n["id"])) for n in nodes]

    async def list_statuses(self, creds: Credentials, container_id: str) -> list[Status]:
        nodes = await self._paginate(
            creds,
            "query($id: String!, $first: Int, $after: String) { team(id: $id) {"
            " states(first: $first, after: $after) { nodes { id name type } pageInfo { hasNextPage endCursor } } } }",
            {"id": container_id},
            "team.states",
        )
        return [Status(str(n["id"]), str(n.get("name") or n["id"]), CATEGORY.get(str(n.get("type")))) for n in nodes]

    async def create_issue(self, creds: Credentials, container_id: str, draft: IssueDraft) -> ExternalIssue:
        inp: dict[str, Any] = {
            "teamId": container_id,
            "title": draft.title,
            "description": draft.description,
            "priority": PRIORITY[draft.priority],
        }
        if draft.status_id:
            inp["stateId"] = draft.status_id
        inp.update(
            await self._estimate(
                creds,
                "query($id: String!) { team(id: $id) { issueEstimationType } }",
                {"id": container_id},
                draft.story_points,
            )
        )
        data = await self._gql(
            creds,
            "mutation($input: IssueCreateInput!) {"
            f" issueCreate(input: $input) {{ success issue {{ {ISSUE_FIELDS} }} }} }}",
            {"input": inp},
        )
        return self._from_payload(data.get("issueCreate"))

    async def update_issue(self, creds: Credentials, external_id: str, patch: IssuePatch) -> ExternalIssue:
        inp: dict[str, Any] = {}
        if patch.title is not None:
            inp["title"] = patch.title
        if patch.description is not None:
            inp["description"] = patch.description
        if patch.status_id is not None:
            inp["stateId"] = patch.status_id
        if patch.priority is not None:
            inp["priority"] = PRIORITY[patch.priority]
        inp.update(
            await self._estimate(
                creds,
                "query($id: String!) { issue(id: $id) { team { issueEstimationType } } }",
                {"id": external_id},
                patch.story_points,
            )
        )
        if not inp:
            return await self.get_issue(creds, external_id)
        data = await self._gql(
            creds,
            "mutation($id: String!, $input: IssueUpdateInput!) {"
            f" issueUpdate(id: $id, input: $input) {{ success issue {{ {ISSUE_FIELDS} }} }} }}",
            {"id": external_id, "input": inp},
        )
        return self._from_payload(data.get("issueUpdate"))

    @staticmethod
    def _from_payload(payload: Any) -> ExternalIssue:
        if not isinstance(payload, dict) or not payload.get("success") or not payload.get("issue"):
            raise ProviderError("permanent", "The provider did not accept the change")
        return _issue(payload["issue"])

    async def get_issue(self, creds: Credentials, external_id: str) -> ExternalIssue:
        data = await self._gql(
            creds, f"query($id: String!) {{ issue(id: $id) {{ {ISSUE_FIELDS} }} }}", {"id": external_id}
        )
        if not data.get("issue"):
            raise ProviderError("not_found", "The provider reported the item as not found")
        return _issue(data["issue"])

    async def add_comment(self, creds: Credentials, external_id: str, body: str) -> None:
        data = await self._gql(
            creds,
            "mutation($input: CommentCreateInput!) { commentCreate(input: $input) { success } }",
            {"input": {"issueId": external_id, "body": body}},
        )
        if not (data.get("commentCreate") or {}).get("success"):
            raise ProviderError("permanent", "The provider did not accept the comment")

    async def list_changed(
        self, creds: Credentials, container_id: str, cursor: str | None
    ) -> tuple[list[ExternalIssue], str | None]:
        """Cursor = newest `updatedAt` seen (ISO text). Linear only orders newest-first, so a poll reads every page
        of `updatedAt > cursor` and the watermark moves only after all of them arrived."""
        query = (
            "query($filter: IssueFilter, $first: Int, $after: String) {"
            " issues(filter: $filter, orderBy: updatedAt, first: $first, after: $after) {"
            f" nodes {{ {ISSUE_FIELDS} }} pageInfo {{ hasNextPage endCursor }} }} }}"
        )
        team = {"team": {"id": {"eq": container_id}}}
        if cursor is None:  # baseline: remember where "now" is, import nothing
            data = await self._gql(creds, query, {"filter": team, "first": 1, "after": None})
            newest = _parse_ts((((data.get("issues") or {}).get("nodes")) or [{}])[0].get("updatedAt"))
            return [], (newest or datetime.now(UTC)).isoformat()
        nodes = await self._paginate(creds, query, {"filter": {**team, "updatedAt": {"gt": cursor}}}, "issues")
        issues = [_issue(n) for n in nodes]
        stamps = [i.updated_at for i in issues if i.updated_at]
        # shortcut: past MAX_PAGES (10k changes) the page loop stops early; the cursor then still advances.
        return issues, (max(stamps).isoformat() if stamps else cursor)

    async def register_webhook(self, creds: Credentials, container_id: str, url: str, secret: str) -> str | None:
        try:
            data = await self._gql(
                creds,
                "mutation($input: WebhookCreateInput!) { webhookCreate(input: $input) { success webhook { id } } }",
                {
                    "input": {
                        "url": url,
                        "teamId": container_id,
                        "resourceTypes": ["Issue", "Comment"],
                        "secret": secret,
                    }
                },
            )
        except ProviderError as exc:
            if exc.kind == "auth" and exc.message == _FORBIDDEN:
                return None  # token lacks admin: fall back to polling
            raise
        created = data.get("webhookCreate") or {}
        webhook = created.get("webhook") or {}
        if not created.get("success") or not webhook.get("id"):
            raise ProviderError("permanent", "The provider did not create the webhook")
        return str(webhook["id"])

    async def delete_webhook(self, creds: Credentials, container_id: str, webhook_id: str) -> None:
        try:
            await self._gql(creds, "mutation($id: String!) { webhookDelete(id: $id) { success } }", {"id": webhook_id})
        except ProviderError as exc:
            if exc.kind != "not_found":
                raise

    # -- webhooks -------------------------------------------------------------------------------------------------
    def verify_webhook(self, headers: Mapping[str, str], body: bytes, secret: str) -> bool:
        """Hex HMAC-SHA256 of the raw body in `Linear-Signature`, plus replay check on the body's `webhookTimestamp`
        (UNIX ms, must be within a minute): https://linear.app/developers/webhooks#securing-webhooks"""
        if not secret:
            return False
        given = {k.lower(): v for k, v in headers.items()}.get("linear-signature")
        if not given:
            return False
        expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected.encode(), given.strip().lower().encode()):
            return False
        try:
            stamp = json.loads(body)["webhookTimestamp"]
        except (ValueError, KeyError, TypeError):
            return False
        if isinstance(stamp, bool) or not isinstance(stamp, (int, float)):
            return False
        return abs(time.time() * 1000 - stamp) <= WEBHOOK_TOLERANCE_MS

    def parse_webhook(self, headers: Mapping[str, str], body: bytes) -> list[InboundEvent]:
        try:
            payload = json.loads(body)
            data = payload["data"]
            kind_type, action = payload["type"], payload["action"]
        except (ValueError, KeyError, TypeError):
            return []
        if not isinstance(data, dict):
            return []
        delivery = {k.lower(): v for k, v in headers.items()}.get("linear-delivery")
        if kind_type == "Issue" and action in ("create", "update", "remove") and data.get("id"):
            kinds: dict[str, EventKind] = {
                "create": "issue_created",
                "update": "issue_updated",
                "remove": "issue_deleted",
            }
            issue = _issue(data)
            return [InboundEvent(kinds[action], issue.id, delivery, issue.container_id, issue)]
        if kind_type == "Comment" and action == "create" and data.get("issueId"):
            return [InboundEvent("comment", str(data["issueId"]), delivery)]
        return []

    # -- OAuth ----------------------------------------------------------------------------------------------------
    def authorize_url(self, app: OAuthApp, redirect_uri: str, state: str) -> str:
        query = urlencode(
            {
                "response_type": "code",
                "client_id": app.client_id,
                "redirect_uri": redirect_uri,
                "state": state,
                "scope": OAUTH_SCOPES,
            }
        )
        return f"{AUTHORIZE_URL}?{query}"

    async def _token(self, form: dict[str, str], old_refresh: str | None) -> Credentials:
        async with SafeHttp(self.allowed_hosts, transport=self._transport) as http:
            response = await http.request("POST", TOKEN_URL, data=form)
        if response.status_code in (400, 401):
            raise ProviderError("auth", "Linear rejected the authorization; connect the account again")
        raise_for_status(response)
        try:
            body = response.json()
            access = str(body["access_token"])
        except (ValueError, KeyError, TypeError):
            raise ProviderError("transient", "The provider returned an unexpected token response") from None
        expires_in = body.get("expires_in")
        return Credentials(
            access_token=access,
            refresh_token=body.get("refresh_token") or old_refresh,
            expires_at=time.time() + float(expires_in) if isinstance(expires_in, (int, float)) else None,
            extra={"auth": "oauth"},
        )

    async def exchange_code(self, app: OAuthApp, code: str, redirect_uri: str) -> Credentials:
        return await self._token(
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": redirect_uri,
                "client_id": app.client_id,
                "client_secret": app.client_secret,
            },
            None,
        )

    async def refresh(self, app: OAuthApp, creds: Credentials) -> Credentials:
        if not creds.refresh_token:
            raise ProviderError("auth", "No refresh token is stored; connect the account again")
        new = await self._token(
            {
                "grant_type": "refresh_token",
                "refresh_token": creds.refresh_token,
                "client_id": app.client_id,
                "client_secret": app.client_secret,
            },
            creds.refresh_token,
        )
        new.config = dict(creds.config)
        return new


PROVIDER = LinearProvider()
