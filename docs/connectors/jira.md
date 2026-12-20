# Jira Cloud connector

Adapter: `api/app/integrations/providers/jira.py` (key `jira`). Contract: [../CONNECTORS.md](../CONNECTORS.md).
Jira Cloud only (REST API v3). Jira Data Center / Server is not supported.

## What syncs

| Foundry | Jira |
| --- | --- |
| Link container | Jira project (listed as `Name (KEY)`, id is the numeric project id) |
| Task title / description | `summary` (newlines collapsed, 255 chars) / `description` as Atlassian Document Format |
| Acceptance criteria | ADF `taskList` (`- [x]` is `DONE`) inside the description |
| Priority `low/medium/high/critical` | `Low/Medium/High/Highest`; if the project's priority scheme rejects it (HTTP 400) the write is retried without priority |
| Status mapping | The project's workflow statuses (`GET /project/{id}/statuses`, sub-task types skipped). Jira status is never written as a field: the adapter calls `GET .../transitions`, picks an available transition whose `to.id` is the target (screen-less first), and `POST`s it. No such transition: `ProviderError("permanent")` ("Jira has no workflow transition to status X ..."), so the outbox row goes `dead` at once. On create a missing transition is swallowed (the issue exists; a retry would duplicate it) |
| Story points | Not synced (the field is a per-site custom field) |
| Issue type on create | `Task`, else the first non-sub-task type the project allows (`createmeta`), else a `config` error |

Descriptions: `text_to_adf` converts the markdown subset the engine emits (headings, paragraphs, bullet/ordered/task
lists, fenced code, `---`, `**bold**`, `` `code` ``, `[text](https://...)`, bare URLs; lists are flat) and `adf_to_text`
reads ADF back safely (unknown nodes keep their text, malformed or hostile input returns `""`, depth capped). Only
http(s) links are emitted. Only title and status flow back to Foundry anyway.

## Auth path A: API token (email + token)

1. In Atlassian: Account settings > Security > Create and manage API tokens > Create API token.
2. Create the connection with `{"token": "<API token>", "email": "<account e-mail>", "site": "https://<subdomain>.atlassian.net"}`.
3. The token acts as that user: it needs Browse + Create + Edit + Transition permission on the linked projects. Use a
   dedicated service account, not a personal one.

Site validation (`normalize_site_url`, also an SSRF boundary): the value must fully match
`https://<one DNS label>.atlassian.net` (ASCII, optional single trailing `/`). Rejected: `http`, other domains,
`*.atlassian.net.evil.com`, userinfo, ports, any path/query/fragment, nested labels, IP literals, unicode look-alikes,
control characters. `allowed_hosts` is `("*.atlassian.net", "api.atlassian.com", "auth.atlassian.com")`; the `*.` form
is the documented sub-domain-only wildcard of `SafeHttp`, and the single-label check is applied before every call, so
the per-connection host never leaves the Atlassian tenant namespace. Residual risk: the user can point the connection at
any Atlassian tenant, including one they do not own, and the token is sent there; this is inherent to a user-chosen site.

Atlassian's own notice discourages apps that collect API tokens and recommends a single distributable 3LO app (see
"Basic auth for REST APIs" below). Prefer path B where an OAuth app can be registered.

## Auth path B: OAuth 2.0 (3LO)

1. Developer console (https://developer.atlassian.com/console/myapps/): create an OAuth 2.0 (3LO) app, add the Jira API
   with the scopes below, set the callback URL to `{PUBLIC_BASE_URL}/api/integrations/oauth/jira/callback`.
2. Set `JIRA_CLIENT_ID` / `JIRA_CLIENT_SECRET`.
3. Consent URL: `https://auth.atlassian.com/authorize?audience=api.atlassian.com&client_id=...&scope=...&redirect_uri=...&state=...&response_type=code&prompt=consent`.
   Token exchange / refresh: `POST https://auth.atlassian.com/oauth/token` (JSON). Refresh tokens rotate (90 days of
   inactivity); `refresh` returns the new one and keeps the old only if none is returned.
4. `verify` calls `GET https://api.atlassian.com/oauth/token/accessible-resources`, picks the site with a Jira scope
   (the one matching an existing `cloudId`, else the first), stores `{"cloudId", "site", "siteName"}` in
   `AccountInfo.config`, then calls `GET /rest/api/3/myself`. All later calls go to
   `https://api.atlassian.com/ex/jira/<cloudId>/rest/api/3/...`. A grant covering several Jira sites connects the first;
   reconnect and select one site on the consent screen to choose.

Classic scopes requested: `read:jira-work`, `write:jira-work`, `read:jira-user`, `offline_access`.
Mapping: read project/issue/search/transitions = `read:jira-work`; create/edit/transition/comment = `write:jira-work`;
`/myself` = `read:jira-user`; refresh token = `offline_access`. (`manage:jira-webhook` is deliberately not requested, see below.)

## Change detection

* Polling (`list_changed`, always available): `GET /rest/api/3/search/jql` (the enhanced search; the classic
  `/rest/api/3/search` is removed, announced CHANGE-2046). JQL: `project = <id> AND updated >= <epoch ms> ORDER BY updated ASC`,
  `fields=summary,status,description,updated,project` (the endpoint returns ids only by default), `maxResults=100`,
  token pagination via `nextPageToken` / `isLast`, up to 10 pages per call. The cursor is the newest `updated` in epoch
  milliseconds; each poll re-reads the last 60 s because search is eventually consistent (duplicates are absorbed by the
  engine's loop guard). The first call (cursor `None`) is a baseline: it returns no issues and a "now" cursor without HTTP.
  Project id is validated as digits before it is placed in JQL.
* Webhooks, API-token connections: `register_webhook` creates an **admin webhook** (`POST {site}/rest/webhooks/1.0/webhook`,
  events `jira:issue_created|updated|deleted`, filter `project = <id>`, `secret` = the connection secret). Jira signs
  deliveries with `X-Hub-Signature: sha256=<hex HMAC of the body>`; `verify_webhook` checks it in constant time (sha256
  only, header case-insensitive, never raises). `X-Atlassian-Webhook-Identifier` is the delivery id (stable across
  retries). Admin webhooks do not expire. Creating one requires Jira administrator rights: on 401/403/404/405 the adapter
  returns `None` and the engine polls. `delete_webhook` calls `DELETE .../webhook/<id>` (404 ignored).
* Webhooks, OAuth connections: **not registered** (`register_webhook` returns `None`, the engine polls). The only
  OAuth-capable API (`POST /rest/api/3/webhook`, scope `manage:jira-webhook`) accepts no secret; deliveries carry a bearer
  JWT signed with the app's client secret, which `verify_webhook(headers, body, secret)` is not given; the webhooks expire
  after 30 days and must be extended with `PUT /rest/api/3/webhook/refresh` (the engine has no refresh hook); a user may
  hold only 5 per app; for non-public OAuth apps delivery needs the app owner to be the registering user.
* Inbound events handled: issue created/updated/deleted and comment events (the engine ignores comments and deletions).
  Created/updated carry a partial issue only when the payload has summary, status and `updated`; otherwise the engine
  re-fetches. Retries and 429/5xx from the callback are Jira-side; answer 2xx quickly.

## Errors

401/403 `auth`, 404 `not_found`, 429 `rate_limited` (honours `Retry-After`, seconds), 5xx/timeouts `transient`, other
4xx `permanent`. Messages never contain tokens, URLs with secrets or response bodies.

## Not verified against official docs / assumptions

* That basic auth with an API token is accepted by the Cloud admin webhook endpoint `/rest/webhooks/1.0/webhook`: the
  docs show the endpoint but only with `--user username:password` examples (password auth is deprecated). If Jira
  refuses, registration returns `None` and polling takes over, so behaviour stays safe.
* That unquoted epoch-millisecond values are accepted in Cloud JQL (the Atlassian Server/DC fields reference documents it;
  the Cloud page was not confirmed). If it is not, polling fails with `permanent`; switch to `"yyyy/MM/dd HH:mm"` (timezone caveat).
* That every Jira Cloud project renders ADF `taskList` in `description`; the node exists in ADF but was not tested live.
* Scoped (granular) API tokens and their URL form were not researched; only classic unscoped tokens are assumed.
* `Retry-After` is assumed to be seconds (documented example `Retry-After: 1`).
* The test fixtures are synthetic; no call was made to Atlassian.

## References

* Webhooks (admin vs dynamic, 30-day expiry, `X-Hub-Signature`, OAuth bearer, limits, events, headers): https://developer.atlassian.com/cloud/jira/platform/webhooks/
* Dynamic webhook REST API (scopes, Connect/OAuth only): https://developer.atlassian.com/cloud/jira/platform/rest/v3/api-group-webhooks/
* OAuth 2.0 (3LO): https://developer.atlassian.com/cloud/jira/platform/oauth-2-3lo-apps/
* Scopes: https://developer.atlassian.com/cloud/jira/platform/scopes-for-oauth-2-3LO-and-forge-apps/
* Basic auth for REST APIs: https://developer.atlassian.com/cloud/jira/platform/basic-auth-for-rest-apis/
* Issues, transitions, comments, create metadata: https://developer.atlassian.com/cloud/jira/platform/rest/v3/api-group-issues/
* Enhanced JQL search (`/search/jql`): https://developer.atlassian.com/cloud/jira/platform/rest/v3/api-group-issue-search/
* Projects, project statuses: https://developer.atlassian.com/cloud/jira/platform/rest/v3/api-group-projects/
* REST intro (base URLs, ADF scope of v3): https://developer.atlassian.com/cloud/jira/platform/rest/v3/intro/
* Rate limiting (429, `Retry-After`): https://developer.atlassian.com/cloud/jira/platform/rate-limiting/
* ADF structure: https://developer.atlassian.com/cloud/jira/platform/apis/document/structure/
* JQL epoch ms (Server/DC reference): https://confluence.atlassian.com/jiracoreserver0813/advanced-searching-fields-reference-1027139131.html
