"""monday.com adapter (GraphQL, https://api.monday.com/v2). Setup and the choices below: docs/connectors/monday.md.

Mapping: container = board, issue = item, statuses = labels of the board's first `status`-type column (in the order
the API returns the board's columns). Description = the item's own description (`set_item_description_content`,
markdown, replaces the content, so repeating it is idempotent). Comments = item updates. Priority and story points are
not synced (monday boards have no fixed columns for them).
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import hmac
import html
import json
import re
import time
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlencode

import httpx

from app.integrations.base import (
    AccountInfo,
    BaseProvider,
    Container,
    Credentials,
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

API_VERSION = "2026-10"  # "Current" stable version per the monday versioning page; the header is mandatory
GRAPHQL_URL = "https://api.monday.com/v2"
AUTHORIZE_URL = "https://auth.monday.com/oauth2/authorize"
TOKEN_URL = "https://auth.monday.com/oauth_ms/oauth/token"  # noqa: S105
SCOPES = "me:read boards:read boards:write updates:write"
MAX_NAME = 255  # item names are 1-255 characters
PAGE = 500  # items_page maximum when nested under boards
MAX_PAGES = 20  # monday allows 10,000 items per board
_BOARD_PAGE = 50
_BOARD_PAGES = 10

_RATE_CODES = {
    "COMPLEXITY_BUDGET_EXHAUSTED",
    "ComplexityException",
    "DAILY_LIMIT_EXCEEDED",
    "IP_RATE_LIMIT_EXCEEDED",
    "maxConcurrencyExceeded",
    "CONCURRENCY_LIMIT_EXCEEDED",
    "RATE_LIMIT_EXCEEDED",
}
_AUTH_CODES = {"UserUnauthorizedException", "USER_ACCESS_DENIED", "missingRequiredPermissions", "Unauthorized"}
_NOT_FOUND_CODES = {"ResourceNotFoundException", "InvalidBoardIdException", "InvalidItemIdException"}
_TOO_BIG_CODES = {"REQUEST_MAX_COMPLEXITY_EXCEEDED", "maxComplexityExceeded"}
_SAFE_CODE = re.compile(r"^[A-Za-z0-9_]{1,64}$")

_ITEM = "id name updated_at url board { id columns { id type } } column_values { id type value }"
_PAGE_ITEM = "id name updated_at url column_values { id type value }"


def _error_from(err: Mapping[str, Any]) -> ProviderError:
    """One GraphQL error (HTTP 200 body) or legacy `{error_code, status_code}` body -> ProviderError. Never echoes the
    vendor message (it can contain request data); only a short code made of safe characters."""
    ext = err.get("extensions")
    ext = ext if isinstance(ext, Mapping) else {}
    code = str(ext.get("code") or err.get("error_code") or "")
    message = str(err.get("message") or err.get("error_message") or "")
    status = ext.get("status_code", err.get("status_code"))
    label = f" ({code})" if _SAFE_CODE.match(code) else ""
    retry: float | None = None
    with contextlib.suppress(TypeError, ValueError):
        retry = float(ext.get("retry_in_seconds") or ext.get("retryInSeconds"))  # type: ignore[arg-type]
    if code in _TOO_BIG_CODES:
        return ProviderError("permanent", f"The request is too complex for monday.com{label}")
    if code in _RATE_CODES or status == 429 or "rate limit exceeded" in message.lower():
        return ProviderError("rate_limited", f"monday.com is rate limiting requests{label}", retry)
    if code in _AUTH_CODES or status in (401, 403):
        return ProviderError("auth", f"monday.com rejected the credentials or permissions{label}")
    if code in _NOT_FOUND_CODES or status == 404:
        return ProviderError("not_found", f"monday.com reported the item or board as not found{label}")
    if (isinstance(status, int) and status >= 500) or code == "InternalServerError":
        return ProviderError("transient", f"monday.com had a temporary error{label}")
    return ProviderError("permanent", f"monday.com rejected the request{label}")


def _first_status_column(columns: Sequence[Mapping[str, Any]]) -> str | None:
    """Deterministic rule: the first column of type `status` in API order (board order)."""
    for col in columns:
        if col.get("type") == "status":
            return str(col["id"])
    return None


def _parse_time(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _status_index(item: Mapping[str, Any], column_id: str | None) -> str | None:
    if column_id is None:
        return None
    for cv in item.get("column_values") or []:
        if cv.get("id") == column_id and cv.get("value"):
            try:
                index = json.loads(cv["value"]).get("index")
            except (ValueError, AttributeError):
                return None
            return None if index is None else str(index)
    return None


def _to_issue(item: Mapping[str, Any], board_id: str | None, columns: Sequence[Mapping[str, Any]]) -> ExternalIssue:
    return ExternalIssue(
        id=str(item["id"]),
        key=None,
        url=item.get("url"),
        title=str(item.get("name") or ""),
        status_id=_status_index(item, _first_status_column(columns)),
        updated_at=_parse_time(item.get("updated_at")),
        description=None,  # the description is write-only here (its read shape is not relied on)
        container_id=board_id,
    )


def _status_value(status_id: str) -> dict[str, int]:
    try:
        return {"index": int(status_id)}  # the label's `id`, even though the API names the key `index`
    except ValueError:
        raise ProviderError("config", "The mapped monday.com status id is not a label id") from None


def _verifier(app: OAuthApp, redirect_uri: str) -> str:
    # shortcut: the adapter is stateless, so the PKCE verifier is derived from the client secret instead of stored;
    # an attacker who intercepts a code cannot compute it. Upgrade if the engine ever carries per-flow state.
    return hmac.new(
        app.client_secret.encode(), f"foundry-monday-pkce:{redirect_uri}".encode(), hashlib.sha256
    ).hexdigest()


class MondayProvider(BaseProvider):
    key = "monday"
    display_name = "monday.com"
    supports_oauth = True
    allowed_hosts = ("api.monday.com", "auth.monday.com")

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport

    # -- transport -----------------------------------------------------------------------------------------------
    async def _gql(self, creds: Credentials, query: str, variables: Mapping[str, Any] | None = None) -> dict[str, Any]:
        # Personal API tokens go in the header as-is; OAuth access tokens need "Bearer " (extra["scheme"]).
        bearer = creds.extra.get("scheme") == "bearer"
        headers = {
            "Authorization": f"Bearer {creds.access_token}" if bearer else creds.access_token,
            "API-Version": API_VERSION,
            "Content-Type": "application/json",
        }
        async with SafeHttp(self.allowed_hosts, transport=self._transport) as http:
            response = await http.request(
                "POST", GRAPHQL_URL, headers=headers, json={"query": query, "variables": dict(variables or {})}
            )
        raise_for_status(response)
        try:
            body = response.json()
        except ValueError:
            raise ProviderError("transient", "monday.com returned an unreadable response") from None
        if not isinstance(body, dict):
            raise ProviderError("transient", "monday.com returned an unexpected response")
        errors = body.get("errors")
        if isinstance(errors, list) and errors and isinstance(errors[0], Mapping):
            raise _error_from(errors[0])
        if "error_code" in body or "error_message" in body:
            raise _error_from(body)
        data = body.get("data")
        if not isinstance(data, dict):
            raise ProviderError("permanent", "monday.com returned no data")
        return data

    async def _columns(self, creds: Credentials, board_id: str) -> list[Mapping[str, Any]]:
        data = await self._gql(
            creds, "query($ids: [ID!]) { boards(ids: $ids) { columns { id type } } }", {"ids": [board_id]}
        )
        boards = data.get("boards") or []
        if not boards:
            raise ProviderError("not_found", "monday.com reported the board as not found")
        return list(boards[0].get("columns") or [])

    # -- Provider ------------------------------------------------------------------------------------------------
    async def verify(self, creds: Credentials) -> AccountInfo:
        me = (await self._gql(creds, "query { me { id name } }")).get("me") or {}
        if not me.get("id"):
            raise ProviderError("auth", "monday.com did not identify the token's user")
        return AccountInfo(str(me["id"]), str(me.get("name") or "monday.com"))

    async def list_containers(self, creds: Credentials, config: Mapping[str, Any] | None = None) -> list[Container]:
        needle = str((config or {}).get("query") or "").lower()
        found: list[Container] = []
        for page in range(1, _BOARD_PAGES + 1):
            data = await self._gql(
                creds,
                "query($limit: Int, $page: Int) { boards(limit: $limit, page: $page, state: active, order_by: used_at)"
                " { id name type } }",
                {"limit": _BOARD_PAGE, "page": page},
            )
            boards = data.get("boards") or []
            for b in boards:  # only real boards: not sub-item boards, documents
                if b.get("type") in (None, "board") and needle in str(b.get("name") or "").lower():
                    found.append(Container(str(b["id"]), str(b.get("name") or b["id"])))
            if len(boards) < _BOARD_PAGE:
                break
        return found

    async def list_statuses(self, creds: Credentials, container_id: str) -> list[Status]:
        data = await self._gql(
            creds, "query($ids: [ID!]) { boards(ids: $ids) { columns { id type settings } } }", {"ids": [container_id]}
        )
        boards = data.get("boards") or []
        if not boards:
            raise ProviderError("not_found", "monday.com reported the board as not found")
        columns = boards[0].get("columns") or []
        column_id = _first_status_column(columns)
        if column_id is None:
            raise ProviderError("config", "The board has no Status column")
        settings = next(c for c in columns if str(c["id"]) == column_id).get("settings")
        if isinstance(settings, str):
            try:
                settings = json.loads(settings)
            except ValueError:
                settings = None
        labels = settings.get("labels") if isinstance(settings, dict) else None
        if not isinstance(labels, list):
            raise ProviderError("permanent", "monday.com returned no status labels")
        return [
            Status(str(x["id"]), str(x["label"]), "done" if x.get("is_done") else None)
            for x in labels
            if isinstance(x, dict) and "id" in x and x.get("label") and not x.get("is_deactivated")
        ]

    async def create_issue(self, creds: Credentials, container_id: str, draft: IssueDraft) -> ExternalIssue:
        values: dict[str, Any] = {}
        if draft.status_id is not None:
            column_id = _first_status_column(await self._columns(creds, container_id))
            if column_id is None:
                raise ProviderError("config", "The board has no Status column")
            values[column_id] = _status_value(draft.status_id)
        data = await self._gql(
            creds,
            f"mutation($board: ID!, $name: String!, $cv: JSON) {{ create_item(board_id: $board, item_name: $name,"
            f" column_values: $cv) {{ {_ITEM} }} }}",
            {"board": container_id, "name": draft.title[:MAX_NAME], "cv": json.dumps(values)},
        )
        item = data.get("create_item") or {}
        if not item.get("id"):
            raise ProviderError("permanent", "monday.com did not return the created item")
        if draft.description:
            # the item exists: failing here would make a retry create a duplicate; the next update sets it
            with contextlib.suppress(ProviderError):
                await self._set_description(creds, str(item["id"]), draft.description)
        return _to_issue(
            item,
            str((item.get("board") or {}).get("id") or container_id),
            (item.get("board") or {}).get("columns") or [],
        )

    async def update_issue(self, creds: Credentials, external_id: str, patch: IssuePatch) -> ExternalIssue:
        current = await self._get(creds, external_id)
        values: dict[str, Any] = {}
        if patch.title is not None:
            values["name"] = patch.title[:MAX_NAME]
        if patch.status_id is not None:
            column_id = _first_status_column(current["board"].get("columns") or [])
            if column_id is None:
                raise ProviderError("config", "The board has no Status column")
            values[column_id] = _status_value(patch.status_id)
        if values:
            await self._gql(
                creds,
                "mutation($board: ID!, $item: ID!, $cv: JSON!) { change_multiple_column_values(board_id: $board,"
                " item_id: $item, column_values: $cv) { id } }",
                {"board": str(current["board"]["id"]), "item": external_id, "cv": json.dumps(values)},
            )
        if patch.description is not None:
            await self._set_description(creds, external_id, patch.description)
        if not values and patch.description is None:
            return _to_issue(current, str(current["board"]["id"]), current["board"].get("columns") or [])
        return await self.get_issue(creds, external_id)

    async def _get(self, creds: Credentials, external_id: str) -> dict[str, Any]:
        data = await self._gql(
            creds, f"query($ids: [ID!]) {{ items(ids: $ids) {{ {_ITEM} }} }}", {"ids": [external_id]}
        )
        items = data.get("items") or []
        if not items or not items[0] or not items[0].get("board"):
            raise ProviderError("not_found", "monday.com reported the item as not found")
        return dict(items[0])

    async def _set_description(self, creds: Credentials, external_id: str, markdown: str) -> None:
        data = await self._gql(
            creds,
            "mutation($item: ID!, $md: String!) { set_item_description_content(item_id: $item, markdown: $md)"
            " { success error } }",
            {"item": external_id, "md": markdown},
        )
        if not (data.get("set_item_description_content") or {}).get("success"):
            raise ProviderError("permanent", "monday.com did not accept the item description")

    async def get_issue(self, creds: Credentials, external_id: str) -> ExternalIssue:
        item = await self._get(creds, external_id)
        return _to_issue(item, str(item["board"]["id"]), item["board"].get("columns") or [])

    async def add_comment(self, creds: Credentials, external_id: str, body: str) -> None:
        text = html.escape(body).replace("\n", "<br>")  # update bodies are HTML
        await self._gql(
            creds,
            "mutation($item: ID!, $body: String!) { create_update(item_id: $item, body: $body) { id } }",
            {"item": external_id, "body": text},
        )

    async def list_changed(
        self, creds: Credentials, container_id: str, cursor: str | None
    ) -> tuple[list[ExternalIssue], str | None]:
        """shortcut: full scan of the board (<= 10,000 items, 500 per request) filtered on `updated_at` client side.
        monday's `__last_updated__` rule filters by day in the caller's timezone, so it cannot give an exact
        cursor. Upgrade to a server-side rule if boards get large."""
        since = _parse_time(cursor)
        first = await self._gql(
            creds,
            f"query($ids: [ID!], $limit: Int) {{ boards(ids: $ids) {{ columns {{ id type }} items_page(limit: $limit)"
            f" {{ cursor items {{ {_PAGE_ITEM} }} }} }} }}",
            {"ids": [container_id], "limit": PAGE},
        )
        boards = first.get("boards") or []
        if not boards:
            raise ProviderError("not_found", "monday.com reported the board as not found")
        columns = boards[0].get("columns") or []
        page = boards[0].get("items_page") or {}
        issues: list[ExternalIssue] = []
        for _ in range(MAX_PAGES):
            issues += [_to_issue(i, container_id, columns) for i in page.get("items") or []]
            next_cursor = page.get("cursor")
            if not next_cursor:
                break
            nxt = await self._gql(
                creds,
                f"query($cursor: String!) {{ next_items_page(cursor: $cursor) {{ cursor items {{ {_PAGE_ITEM} }} }} }}",
                {"cursor": next_cursor},
            )
            page = nxt.get("next_items_page") or {}
        stamps = [i.updated_at for i in issues if i.updated_at]
        newest = max([*stamps, *([since] if since else [])], default=None) or datetime.now(UTC)
        changed = [i for i in issues if since is None or (i.updated_at is not None and i.updated_at > since)]
        return changed, newest.isoformat()

    # -- webhooks ------------------------------------------------------------------------------------------------
    # Board webhooks made through the API carry no signature we can verify with a per-connection secret (signed ones
    # use the monday app's Signing Secret and need an integration-app token), and secrets must not go in URLs. So no
    # webhook is registered (the engine polls) and nothing inbound is ever accepted.
    async def register_webhook(self, creds: Credentials, container_id: str, url: str, secret: str) -> str | None:
        return None

    def verify_webhook(self, headers: Mapping[str, str], body: bytes, secret: str) -> bool:
        return False

    def parse_webhook(self, headers: Mapping[str, str], body: bytes) -> list[InboundEvent]:
        return []

    def handshake(self, headers: Mapping[str, str], body: bytes) -> Handshake | None:
        try:
            data = json.loads(body)
        except ValueError:
            return None
        challenge = data.get("challenge") if isinstance(data, dict) else None
        return Handshake(body={"challenge": challenge}) if isinstance(challenge, str) else None

    # -- OAuth 2.1 (PKCE) ----------------------------------------------------------------------------------------
    def authorize_url(self, app: OAuthApp, redirect_uri: str, state: str) -> str:
        challenge = base64.urlsafe_b64encode(hashlib.sha256(_verifier(app, redirect_uri).encode()).digest())
        query = urlencode(
            {
                "client_id": app.client_id,
                "redirect_uri": redirect_uri,
                "state": state,
                "scope": SCOPES,
                "code_challenge": challenge.rstrip(b"=").decode(),
                "code_challenge_method": "S256",
            }
        )
        return f"{AUTHORIZE_URL}?{query}"

    async def exchange_code(self, app: OAuthApp, code: str, redirect_uri: str) -> Credentials:
        return await self._token(
            {
                "grant_type": "authorization_code",
                "client_id": app.client_id,
                "client_secret": app.client_secret,
                "code": code,
                "redirect_uri": redirect_uri,
                "code_verifier": _verifier(app, redirect_uri),
            },
            None,
        )

    async def refresh(self, app: OAuthApp, creds: Credentials) -> Credentials:
        if not creds.refresh_token:
            raise ProviderError("auth", "There is no refresh token; authorize monday.com again")
        return await self._token(
            {
                "grant_type": "refresh_token",
                "client_id": app.client_id,
                "client_secret": app.client_secret,
                "refresh_token": creds.refresh_token,
            },
            creds,
        )

    async def _token(self, payload: dict[str, str], previous: Credentials | None) -> Credentials:
        async with SafeHttp(self.allowed_hosts, transport=self._transport) as http:
            response = await http.request("POST", TOKEN_URL, json=payload)
        if response.status_code in (400, 401):  # invalid_grant / invalid_client: the user must authorize again
            raise ProviderError("auth", f"monday.com rejected the authorization (HTTP {response.status_code})")
        raise_for_status(response)
        try:
            body = response.json()
            access = str(body["access_token"])
            expires_in = float(body.get("expires_in") or 0)
        except (ValueError, KeyError, TypeError, AttributeError):
            raise ProviderError("permanent", "monday.com returned an unexpected token response") from None
        return Credentials(
            access_token=access,
            refresh_token=body.get("refresh_token") or (previous.refresh_token if previous else None),
            expires_at=time.time() + expires_in if expires_in else None,
            email=previous.email if previous else None,
            extra={**(previous.extra if previous else {}), "scheme": "bearer"},
            config=dict(previous.config) if previous else {},
        )


PROVIDER = MondayProvider()
