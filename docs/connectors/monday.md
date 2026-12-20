# monday.com connector

Adapter: `api/app/integrations/providers/monday.py`. GraphQL endpoint `https://api.monday.com/v2`, header
`API-Version: 2026-10` (the version the versioning page marks "Current"; the header is mandatory on every request).
Allowed hosts: `api.monday.com`, `auth.monday.com`.

## Mapping

| Foundry | monday.com |
| --- | --- |
| container | board (active boards of type `board`; sub-item boards and documents are hidden) |
| issue | item |
| status | label of the board's **first `status`-type column** (board column order as the API returns it) |
| status id | the label's `id` (not its display `index`) |
| description | the item's own description, set with `set_item_description_content` (markdown, **replaces** the content, so repeating it is idempotent) |
| comment | item update (`create_update`, HTML-escaped plain text) |
| priority, story points | not synced (boards have no fixed columns for them) |

Description is write-only: it is never read back (its read shape is not relied on) and the item title and status are
the only inbound fields anyway. If setting the description fails right after `create_item`, the failure is ignored
(retrying the create would duplicate the item); the next update sets it. Titles are cut to 255 characters (monday's limit).
Creates are not idempotent on the vendor side (monday has no idempotency key).

If a board has several Status columns, put the one Foundry should use first (or remove the others from the board's
column order); the choice is deterministic but not configurable.

## Connect with a personal API token (simplest)

1. In monday.com: profile picture, Developers (or Administration > Connections > Personal API token), copy the token.
2. In Foundry: Integrations, add monday.com, paste the token. Personal tokens inherit all the user's permissions.
3. The token is sent in the `Authorization` header **without** a `Bearer` prefix (docs: `Authorization: <token>`).

## Connect with OAuth (app)

1. Create an app in the monday Developer Center, enable OAuth (OAuth 2.1 with PKCE is the default for new apps).
2. Redirect URI: `<PUBLIC_BASE_URL>/api/integrations/oauth/monday/callback`.
3. Scopes: `me:read boards:read boards:write updates:write` (`boards:write` also covers changing item values and
   descriptions; `updates:write` is for comments).
4. Set `MONDAY_CLIENT_ID` and `MONDAY_CLIENT_SECRET` on the API.

Flow: authorize at `https://auth.monday.com/oauth2/authorize` (with `code_challenge`, S256), token and refresh at
`https://auth.monday.com/oauth_ms/oauth/token`. Access tokens expire (`expires_in`) and refresh tokens **rotate and
are single use**, so the engine must persist each refreshed credential at once. OAuth access tokens are sent as
`Authorization: Bearer <token>` (the adapter marks such credentials with `extra.scheme = "bearer"`).
Because the adapter is stateless, the PKCE verifier is derived as `HMAC-SHA256(client_secret, "foundry-monday-pkce:" +
redirect_uri)` instead of being stored per flow; an attacker who intercepts a code cannot compute it. Apps still on the
legacy OAuth 2.0 flow (no PKCE) are not supported; monday announces that API version 2027-04 accepts OAuth 2.1 tokens only.

## Change detection: polling (no webhooks)

`list_changed` reads the board with `items_page` (500 per page, `next_items_page` cursor, at most 20 pages: monday
caps a board at 10,000 items) and keeps the items whose `updated_at` is newer than the stored cursor; the cursor is the
newest `updated_at` seen (ISO 8601). Why not a server-side filter: the `__last_updated__` rule filters by day in the
caller's timezone, so it cannot express an exact instant. Cost: one full board scan per poll interval; fine for typical
boards, revisit with a server-side rule for very large ones.

### Webhooks: deliberately not registered

monday's `create_webhook` needs the endpoint to echo `{"challenge": x}` (the adapter's `handshake()` does) but:

* board webhooks created with a personal or normal OAuth token carry **no signature**;
* signed deliveries (a JWT in the `Authorization` header) exist only when the webhook is created with an integration
  app's OAuth token, and are signed with the app's **Signing Secret**, which is app-wide, not the per-connection secret
  the engine passes in; and
* Foundry's rules forbid putting a secret in the webhook URL.

So `register_webhook` returns `None` (the engine polls), `verify_webhook` always returns `False` and `parse_webhook`
returns nothing. Nothing weakens the unauthenticated inbound route.

## Errors

monday answers application errors with HTTP 200 and an `errors` array; the adapter maps them by `extensions.code`
(and `status_code`): `COMPLEXITY_BUDGET_EXHAUSTED`, `ComplexityException`, `DAILY_LIMIT_EXCEEDED`,
`IP_RATE_LIMIT_EXCEEDED`, `maxConcurrencyExceeded`, "Rate Limit Exceeded" -> `rate_limited` (uses `retry_in_seconds`);
`REQUEST_MAX_COMPLEXITY_EXCEEDED` / `maxComplexityExceeded` (one query too heavy) -> `permanent`;
`UserUnauthorizedException`, `USER_ACCESS_DENIED`, `missingRequiredPermissions`, 401/403 -> `auth`;
not-found codes and an empty item/board result -> `not_found`; 5xx -> `transient`; anything else -> `permanent`.
Messages contain only a short error code, never the vendor message or any body. Plain HTTP 401/404/429/5xx map through
the shared `raise_for_status`.

## Not verified against official docs

* The `__last_updated__` + date-operator combination (not used; see above).
* The exact algorithm of the webhook JWT (HS256 is assumed in the community, the page does not state it); unused.
* Error codes `ResourceNotFoundException`, `InvalidBoardIdException`, `InvalidItemIdException` and
  `CONCURRENCY_LIMIT_EXCEEDED`/`RATE_LIMIT_EXCEEDED` are from memory, not from the error-handling page (harmless if
  they never occur; unknown codes fall to `permanent`).
* The read shape of an item's `description`, the `type` field of `boards`, the `columns { type settings }` selection
  and `column_values { id type value }` are taken from the reference pages' field tables, not exercised live.
  `set_item_description_content` needs API version 2026-04 or later. Nothing here was run against a real account.

## Sources

* Versioning: https://developer.monday.com/api-reference/docs/api-versioning
* Authentication (personal token): https://developer.monday.com/api-reference/docs/authentication
* OAuth overview and scopes: https://developer.monday.com/apps/docs/oauth
* OAuth 2.1 (endpoints, PKCE, refresh rotation): https://developer.monday.com/apps/docs/oauth-2-1
* Authorization server metadata: https://auth.monday.com/.well-known/oauth-authorization-server
* Webhooks (challenge, create/delete, retry, JWT note): https://developer.monday.com/api-reference/reference/webhooks
* Webhook JWT secrets: https://developer.monday.com/apps/docs/integration-authorization
* Rate limits and complexity: https://developer.monday.com/api-reference/docs/rate-limits
* Error handling: https://developer.monday.com/api-reference/docs/error-handling
* Items: https://developer.monday.com/api-reference/reference/items
* Items page: https://developer.monday.com/api-reference/reference/items-page
* Last updated filter: https://developer.monday.com/api-reference/reference/last-updated
* Status column: https://developer.monday.com/api-reference/reference/status
* Columns (change values): https://developer.monday.com/api-reference/reference/columns
* Item name: https://developer.monday.com/api-reference/reference/name
* Updates: https://developer.monday.com/api-reference/reference/updates
* Boards: https://developer.monday.com/api-reference/reference/boards
* Me: https://developer.monday.com/api-reference/reference/me
