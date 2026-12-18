# Asana connector

Adapter: `api/app/integrations/providers/asana.py`. Host allow-list: `app.asana.com` (API, OAuth authorize and token).

## Data model: sections are the statuses

Asana tasks have no workflow-status field. Foundry therefore maps its statuses onto:

* **Board sections of the linked project** (a task's section is its column). `list_statuses` returns the project's
  sections (id = section gid) plus one synthetic status `completed` ("Completed", category `done`) for the task's
  `completed` flag.
* Reading a task: `completed == true` gives status `completed`; otherwise the gid of the section the task is in
  (first membership). A task with no section in its project has no status and is left alone by the engine.
* Writing a status: a **section id** calls `POST /sections/{gid}/addTask` (Asana removes the task from the project's
  other sections) and sets `completed=false`, so moving a finished task back to a column reopens it. `completed`
  only sets `completed=true` and leaves the section untouched. Map Foundry `done`/`closed` to `completed`, the other
  Foundry statuses to columns.
* Not synced: priority and story points (Asana has no native fields; custom fields are not touched), assignees,
  people. Description is the task `notes` (plain text). Comments are posted as stories.
* `ExternalIssue.container_id` is the task's first project membership, so a task that lives in several projects reports
  the first one. Subtasks are ignored in webhooks.

## Authentication

### Personal access token (always works)

Asana: profile photo, My Settings, Apps, Developer apps, Create new token. In Foundry create the connection with
`{"token": "<PAT>"}`. The PAT acts as that user; use a dedicated service user if you can.

### OAuth app (optional)

1. Create an app in the developer console (https://app.asana.com/0/my-apps).
2. Redirect URL: `<PUBLIC_BASE_URL>/api/integrations/oauth/asana/callback`.
3. Set `ASANA_CLIENT_ID` and `ASANA_CLIENT_SECRET` for Foundry.
4. Permissions. Either enable **Full permissions** (nothing more to configure), or register specific scopes and
   set `ASANA_OAUTH_SCOPES` (space separated), which the adapter passes as `scope`. Scopes the adapter needs
   (verified per endpoint in Asana's OpenAPI definition):
   `users:read workspaces:read projects:read tasks:read tasks:write stories:write webhooks:read webhooks:write webhooks:delete`.
   Asana rejects a `scope` parameter for a Full-permissions app and a missing one for a scoped app
   (`forbidden_scopes`), so the setting must match how the app is registered.

Access tokens last one hour; the refresh token is long lived and is not rotated, so the adapter keeps the stored one.
PKCE is optional at Asana and not used (the client secret stays server side).

## Webhooks

* `register_webhook` creates a webhook on the **project** with filters for `task` (`changed, added, removed, deleted,
  undeleted`) and `story` (`added`, for comments). The `secret` Foundry passes is unused: Asana picks its own.
* Handshake: while `POST /webhooks` is in flight Asana POSTs the target with `X-Hook-Secret`. `handshake()` echoes it
  (`200` plus the same header) and returns it as `new_secret`; the engine stores it only while a registration is
  pending. Each webhook has its own secret, so `verify_webhook` is tried against every stored secret.
* Deliveries carry `X-Hook-Signature`, hex HMAC-SHA256 of the raw body keyed by the handshake secret (compared in
  constant time).
* Events are thin (`action`, `resource.gid`, `parent`, no task data and no event id). `parse_webhook` emits an
  event with no `issue`, so the engine calls `get_issue`. Several changes to one task in a delivery collapse into one
  event; story events become `comment` events on the parent task; subtask events and non-task resources are dropped.
  `delivery_id` is `None`, so the engine hashes the body.
* Heartbeats (empty `events`, at registration and every 8 hours) parse to no events and must be answered `200`.
  Asana deletes a webhook that fails deliveries for 24 hours; the engine's polling still covers the link.
* Asana only delivers to a public https target (`localhost` is refused with 403).

## Polling

`list_changed` uses `GET /tasks?project=<gid>&modified_since=<cursor>` (paginated). The cursor is the newest
`modified_at` seen (the first call is a baseline using the local clock and fetches nothing). Chosen over the Events
API because that one needs a per-resource sync token, answers `412` to hand out a fresh token when it expires, and
caps 100 events per call.

## Limits

`limit=100` and `next_page.offset` pagination (capped at 100 pages per call). `429` honours `Retry-After`.

## Not verified against official docs

* Whether `GET /tasks?project=` returns completed tasks without `completed_since` (we send neither and rely on
  the default).
* Rate-limit numbers (the adapter only reacts to `429`).
* The exact `X-Hook-Signature` encoding is not spelled out ("SHA256 HMAC"); lower-case hex is assumed (Asana's
  own samples and the engine's `sign()` agree). Replays use synthetic fixtures; nothing was run against a live
  Asana workspace.

## Sources

* Webhooks guide: https://developers.asana.com/docs/webhooks-guide
* OAuth: https://developers.asana.com/docs/oauth
* Pagination: https://developers.asana.com/docs/pagination
* Rate limits: https://developers.asana.com/docs/rate-limits
* OpenAPI definition (endpoints, fields, scopes, `modified_since`, `addTask`, events): https://github.com/Asana/openapi/blob/master/defs/asana_oas.yaml
