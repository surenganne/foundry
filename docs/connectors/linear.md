# Linear connector

Adapter: `api/app/integrations/providers/linear.py`. Containers are Linear teams, statuses are the team's workflow
states. Foundry sends title, description, status, priority and (when the team uses estimates) story points. Never
people. See `docs/CONNECTORS.md` for the engine side.

## 1. Connect with a personal API key (simplest)

1. In Linear: Settings, Account, Security & access, create a personal API key
   (<https://linear.app/developers/graphql#personal-api-keys>).
2. In Foundry: Settings, Integrations, Linear, paste the key as the token.
3. The key is sent as `Authorization: <key>` with **no** `Bearer` prefix (Linear refuses a Bearer-prefixed key).
4. The key acts as its owner. If the owner is a workspace admin, Foundry can also register webhooks (see section 4).

## 2. Connect with an OAuth app

1. Linear: Settings, API, OAuth applications, create an application
   (<https://linear.app/developers/oauth-2-0-authentication>).
2. Redirect URI (exact): `<PUBLIC_BASE_URL>/api/integrations/oauth/linear/callback`
3. Put the client id and secret in `LINEAR_CLIENT_ID` and `LINEAR_CLIENT_SECRET` and restart the API.
4. Scopes requested by Foundry: `read,issues:create,comments:create`. `issues:create` also covers updating issues and
   `comments:create` covers comments. Foundry does not request `write` or `admin`.
5. Access tokens last 24 hours and are sent as `Authorization: Bearer <token>`. Foundry refreshes them with the refresh
   token (each refresh token lives 30 days and rotates on use; the engine persists the new pair).

## 3. What maps to what

| Foundry | Linear |
| --- | --- |
| priority critical / high / medium / low | `priority` 1 (urgent) / 2 (high) / 3 (medium) / 4 (low) |
| story points | `estimate` (integer, rounded) only if the team's `issueEstimationType` is not `notUsed`, else omitted |
| status | `stateId`; state types backlog/unstarted/triage map to `todo`, started to `in_progress`, completed/canceled/duplicate to `done` |
| comment | `commentCreate` |

Polling (`list_changed`): the cursor is the newest `updatedAt` seen. Linear only sorts newest first, so each poll reads
every page of `issues(filter: {team, updatedAt: {gt: cursor}}, orderBy: updatedAt)` (100 per page, relay cursors) and
then advances the cursor. The first call only records a baseline.

Rate limits: HTTP 429 or a GraphQL error with `extensions.code = RATELIMITED` map to `rate_limited`. `retry_after` comes
from `Retry-After`, else from `X-RateLimit-Requests-Reset` (UTC epoch ms)
(<https://linear.app/developers/rate-limiting>).

## 4. Webhooks

* Created through `webhookCreate` for one team, resource types `Issue` and `Comment`, with Foundry's per-connection
  secret (`secret`, up to 256 chars); removed with `webhookDelete`
  (<https://linear.app/developers/webhooks>).
* Linear only allows workspace admins or OAuth apps with the `admin` scope to create webhooks. If the credentials are
  not allowed, Foundry silently falls back to polling (`register_webhook` returns `None`). To get webhooks over OAuth
  you would have to add the `admin` scope; it is deliberately not requested.
* Deliveries carry `Linear-Signature` (hex HMAC-SHA256 of the raw body), `Linear-Delivery` (UUID, used as the replay
  key), `Linear-Event` and `Linear-Timestamp`. Foundry verifies the signature in constant time and requires the body's
  `webhookTimestamp` (UNIX ms) to be within 60 seconds of the server clock, as Linear recommends. Keep the API host
  clock on NTP.
* The public URL must be https and non-localhost and answer 200 within 5 seconds. Linear retries after 1 minute,
  1 hour and 6 hours and may disable a webhook that keeps failing. A retry that arrives after the 60 second window
  is rejected, so such changes are picked up by polling instead.

## 5. Verified against official docs, and what is not

Verified (fetched 2026-12-17): the pages above plus <https://linear.app/developers/pagination>,
<https://linear.app/developers/filtering> and the public GraphQL schema
(<https://github.com/linear/linear/blob/master/packages/sdk/src/schema.graphql>): endpoints, header styles, scopes,
token and refresh parameters, `webhookCreate`/`webhookDelete` inputs, signature, timestamp, payload shape, priority and
estimate fields, state types, filter and `orderBy`.

Not documented by Linear (matched defensively, observed in third-party reports only): the `extensions.code` values
`AUTHENTICATION_ERROR`, `FORBIDDEN`, `INPUT_ERROR`/`INVALID_INPUT` and the "could not find" wording for missing
entities. Only `RATELIMITED` is documented. Unknown GraphQL errors map to `permanent`.
