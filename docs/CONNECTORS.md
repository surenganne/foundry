# Connectors: two-way task sync with Linear, Jira Cloud, Asana and monday.com

Foundry tasks can be mirrored to an external work tracker and changes made there flow back. This document is the
contract for **adapter authors**; the engine, REST API, worker and database are already in place
(`api/app/services/integration_sync.py`, `integration_worker.py`, `integrations.py`, `api/app/api/integrations.py`).
An adapter is one module that exposes `PROVIDER`; it never touches the database.

## 1. Operating the feature

| Setting | Meaning |
| --- | --- |
| `INTEGRATIONS_ENCRYPTION_KEY` | urlsafe base64 of 32 random bytes (`python -c "from app.integrations.crypto import generate_key; print(generate_key())"`). Unset or invalid: the feature reports "not configured", refuses to store credentials, the worker does not start. There is no plaintext fallback. |
| `PUBLIC_BASE_URL` | Externally reachable origin (falls back to `NEXTAUTH_URL`). Builds webhook and OAuth callback URLs. If it is not public https, links fall back to polling and the API says so. |
| `INTEGRATIONS_POLL_INTERVAL_SECONDS` | Polling interval per enabled pull link, default 300. |
| `INTEGRATIONS_WORKER_INTERVAL_SECONDS` | Worker tick, default 5. |
| `LINEAR_CLIENT_ID/_SECRET`, `JIRA_CLIENT_ID/_SECRET` (Atlassian), `ASANA_*`, `MONDAY_*` | Optional OAuth apps. Token auth always works; OAuth is offered only when the provider's app exists. Callback URL to register: `{PUBLIC_BASE_URL}/api/integrations/oauth/{provider}/callback`. |

Data that leaves Foundry is exactly `IssueDraft` / `IssuePatch`: title, description (with acceptance criteria as a
checklist and a Foundry back-link), status id, priority, story points. Never assignees, names or e-mails.

## 2. The adapter interface

The authoritative definition is `app/integrations/base.py` (`Provider` protocol, dataclasses) and
`app/integrations/errors.py`. Subclass `BaseProvider` for defaults (no webhooks, no OAuth, no handshake, empty
`list_changed`). Rules:

1. **Stateless and concurrent.** The registry holds one instance per provider. Take
   `transport: httpx.AsyncBaseTransport | None = None` in `__init__` (tests inject recorded fixtures).
2. **All HTTP through `SafeHttp`** (`app/integrations/http.py`): `async with SafeHttp(self.allowed_hosts, transport=self._transport) as http: await http.request(...)`.
   It enforces https only, the allow-list (`"api.linear.app"` exact, `"*.atlassian.net"` sub-domains only), no IP
   literals, DNS results must be public, no redirects, timeouts and a 5 MiB response cap. A URL outside the list raises
   `UrlNotAllowedError`. Jira Cloud site URLs from user input must pass this guard (`*.atlassian.net` plus
   `api.atlassian.com`); never build a URL from user input without it.
3. **Map HTTP failures with `raise_for_status(response)`** or raise `ProviderError(kind, message)` yourself. Kinds:
   `auth` (401/403: refresh or mark the connection `error`), `rate_limited` (honour `retry_after`), `transient`
   (5xx, timeouts), `not_found` and `permanent` (the outbox row goes `dead` at once), `config`. Messages are stored in
   `lastError` and shown in the UI: **never** include tokens, URLs with secrets or response bodies.
4. **Never log credentials.** `Credentials.__repr__` hides them but do not rely on that.
5. Timestamps (`ExternalIssue.updated_at`) must be timezone-aware. The loop guard and last-write-wins depend on them.
   If the vendor has no usable timestamp return `None`; the engine then relies on a no-op check (same title and mapped
   status means nothing is written).

```python
class Provider(Protocol):
    key: str                      # "linear" | "jira" | "asana" | "monday"
    display_name: str
    supports_oauth: bool
    allowed_hosts: Sequence[str]  # https hosts; "*.example.com" matches sub-domains only

    async def verify(self, creds: Credentials) -> AccountInfo: ...
    async def list_containers(self, creds, config: Mapping[str, Any] | None = None) -> list[Container]: ...
    async def list_statuses(self, creds, container_id: str) -> list[Status]: ...
    async def create_issue(self, creds, container_id: str, draft: IssueDraft) -> ExternalIssue: ...
    async def update_issue(self, creds, external_id: str, patch: IssuePatch) -> ExternalIssue: ...
    async def get_issue(self, creds, external_id: str) -> ExternalIssue: ...
    async def add_comment(self, creds, external_id: str, body: str) -> None: ...
    async def list_changed(self, creds, container_id: str, cursor: str | None) -> tuple[list[ExternalIssue], str | None]: ...
    async def register_webhook(self, creds, container_id: str, url: str, secret: str) -> str | None: ...
    async def delete_webhook(self, creds, container_id: str, webhook_id: str) -> None: ...
    def verify_webhook(self, headers: Mapping[str, str], body: bytes, secret: str) -> bool: ...
    def parse_webhook(self, headers: Mapping[str, str], body: bytes) -> list[InboundEvent]: ...
    def handshake(self, headers: Mapping[str, str], body: bytes) -> Handshake | None: ...
    def authorize_url(self, app: OAuthApp, redirect_uri: str, state: str) -> str: ...
    async def exchange_code(self, app: OAuthApp, code: str, redirect_uri: str) -> Credentials: ...
    async def refresh(self, app: OAuthApp, creds: Credentials) -> Credentials: ...
```

(`key`, `display_name`, `supports_oauth` and `allowed_hosts` are declared as read-only properties in the protocol, so
plain class attributes satisfy it.)

### Method semantics

* `Credentials`: `access_token` (API token or OAuth access token), `refresh_token`, `expires_at` (epoch seconds or
  `None`), `email` (Jira API-token auth is email + token), `extra` (other user-supplied strings, e.g. a site URL) and
  `config` (the connection's non-secret config, e.g. Jira `cloudId`, filled from `AccountInfo.config`). Token
  connections arrive from `POST /api/integrations/connections` as `{"token": ..., "email"?: ..., <extra strings>}`.
* `verify` proves the credentials work and returns `AccountInfo(account_id, display_name, config)`. `config` is
  persisted on the connection and handed back to every later call in `creds.config`.
* `list_containers` returns teams / projects / boards. `config` carries an optional `{"query": "..."}` search hint.
* `list_statuses(container)` returns the workflow statuses the UI maps Foundry statuses onto
  (`statusMapping`: Foundry status -> external status id).
* `create_issue` / `update_issue` / `get_issue` return an `ExternalIssue(id, key, url, title, status_id,
  updated_at, description, container_id)`. `IssuePatch` fields that are `None` mean "leave unchanged". Priority is
  `low|medium|high|critical`; translate to the vendor scale, or ignore it where the vendor has none.
* `add_comment` posts plain text (the engine prepends "Comment from Foundry:" and omits author identity).
* `list_changed(container, cursor)` is the polling fallback: issues changed since `cursor`, plus the new cursor
  (opaque text, stored per link). The first call has `cursor=None`; the engine treats it as a baseline and does not
  import the backlog even with `importNew`.
* `register_webhook(container, url, secret)` returns the vendor webhook id, or `None` when the vendor has no webhooks
  (the engine polls). `secret` is the per-connection secret; configure the vendor to sign with it where it allows.
* `verify_webhook(headers, body, secret)` is a **constant-time** signature check (`hmac.compare_digest`), returns
  `False` for an empty secret or missing header, never raises. `headers` is the raw request headers (any case; lower
  the keys yourself).
* `parse_webhook(headers, body)` is called only after verification. Return `InboundEvent(kind, external_id,
  delivery_id, container_id, issue)` where `kind` is `issue_created | issue_updated | issue_deleted | comment`.
  `issue` may be partial; without `updated_at` the engine calls `get_issue`. `delivery_id` (the vendor's event id)
  is the replay key; without one the engine hashes the body. Deletions and comments are ignored inbound.
* `handshake(headers, body)` is the optional challenge hook, evaluated **before** signature verification:
  * monday.com: reply to `{"challenge": x}` with `Handshake(body={"challenge": x})`.
  * Asana: the vendor sends `X-Hook-Secret` while we register; return `Handshake(headers={"X-Hook-Secret": v}, new_secret=v)`.
    The engine accepts and stores a `new_secret` only while a registration is in flight (it sets
    `connection.config.handshakePending` around `register_webhook`), appends it to the connection's secret list and
    `verify_webhook` is then tried against every stored secret (one per webhook).
  * Everyone else returns `None` (the `BaseProvider` default).
* OAuth: `authorize_url` builds the consent URL including `state` (never put the client secret in it);
  `exchange_code` returns `Credentials` with `expires_at`; `refresh` returns new credentials (keep the old
  `refresh_token` if the vendor does not rotate it). The engine refreshes expired tokens before every call and once more
  after an `auth` error, and persists the result encrypted. OAuth endpoints (token URL) must also be listed in
  `allowed_hosts` and called through `SafeHttp`.

## 3. Registering an adapter

Create `api/app/integrations/providers/<key>.py` with a module-level `PROVIDER = LinearProvider()`. The registry
imports every module in that package at startup (`registry.load_builtin()`); a module that fails to import is logged
and skipped. No shared file needs editing. Only registered adapters are listed by `GET /api/integrations/providers`.

## 4. Testing an adapter: the contract suite

`app/integrations/testing.py` ships `run_provider_contract(factory, scenario)` plus `FakeProvider` (used by the engine
tests). Record real vendor responses (strip tokens, use synthetic data), replay them with an `httpx.MockTransport`
and run the suite once per adapter:

```python
from app.integrations.testing import ContractScenario, WebhookFixture, run_provider_contract

async def test_linear_contract():
    scenario = ContractScenario(
        creds=Credentials("test-token"),
        container_id="team-1",
        transport=lambda: httpx.MockTransport(replay_fixtures),   # answers in the order the suite calls: verify,
        webhook=WebhookFixture(headers, body, secret="whsec"),     # containers, statuses, create, update, get,
    )                                                              # comment, list_changed
    await run_provider_contract(lambda transport: LinearProvider(transport=transport), scenario)
```

The suite asserts: metadata and a sane `allowed_hosts` (no bare `*`, no schemes); the SSRF guard rejects http, foreign
hosts and metadata IPs for this provider; every operation returns the right types; timezone-aware timestamps; webhook
verification accepts the recorded signature and rejects a tampered body, a wrong secret, a missing header and an empty
secret; `parse_webhook` yields the expected kinds; the authorize URL carries the state and no secret; and that 401,
429, 500 and 404 map to `auth`, `rate_limited`, `transient` and `not_found` without leaking the token or the response
body. Pass `skip=("webhook",)` for a poll-only vendor or `skip=("errors",)` only with a reason.
Adapter authors still write their own tests for vendor quirks (pagination, status category mapping, markdown dialect).

## 5. What the engine does (so adapters can rely on it)

* **Outbound.** An after-commit listener on the event bus enqueues `IntegrationOutbox` rows for task create/update
  (and comments when `syncComments`) in projects with an enabled push link. Errors there are logged and swallowed.
  The worker (an asyncio task in the app lifespan, off when the key is unset) leases rows with
  `SELECT ... FOR UPDATE SKIP LOCKED`, so replicas are safe. A row pushes the *current* task state, skipped when its
  hash equals `ExternalLink.lastPushedHash`. Retryable errors back off 30 s, 60 s, ... up to 1 h, `dead` after 8
  attempts; three `auth` failures set the connection to `error` (sanitised, 300 char `lastError`) and hold its rows.
  Crash window: a create whose response is lost can create a duplicate vendor issue after retry; keep creates
  idempotent on the vendor side if the API allows it.
* **Inbound.** `POST /api/integrations/webhooks/{connectionUuid}` is unauthenticated and gated only by
  `verify_webhook`. Unknown connection and bad signature answer identically (401). Deliveries are deduplicated in
  `IntegrationInbound`. Polling (`list_changed`) feeds the same apply path.
* **Apply.** Only title and status come back. Status goes through the link's reverse `statusMapping` (first Foundry
  status wins when several map to one external id, unless the task already is one of them) and the existing task
  service (`tasks.update_task`), attributed to the connection's creator with `via: <provider>` in the activity.
* **Loop guard.** An event whose timestamp is not newer than the last one seen or pushed is ignored; a change that
  matches the current Foundry state writes nothing; inbound applies record the new state hash so nothing is pushed back.
* **Gate rule.** Foundry wins: `done` is only accepted from `to_verify` with all required acceptance criteria passed,
  `in_progress` only with resolved dependencies. A rejected change is recorded as an `integration_status_rejected`
  activity and the authoritative status is pushed back. Otherwise last write wins by timestamp.
* **importNew** creates open tasks for new issues in the linked container and never pushes them back.

## 6. REST surface

All under `/api`, response envelope as elsewhere. Connection routes need a company admin (local Workspace Admin, or in
OIDC workspaces the company's first user); project routes need project admin; agents always get 403.
`GET /integrations/providers`, `POST|GET /integrations/connections`, `DELETE /integrations/connections/{uuid}`,
`POST /integrations/connections/{uuid}/retry`, `GET /integrations/connections/{uuid}/containers[/{id}/statuses]`,
`GET /integrations/oauth/{provider}/start|callback`, `GET|PUT /projects/{uuid}/integrations`,
`DELETE /projects/{uuid}/integrations/{linkUuid}`, `POST /projects/{uuid}/integrations/{linkUuid}/sync`,
`GET /tasks/{uuid}/external-links`, `POST /integrations/webhooks/{connectionUuid}`.
Credentials, secrets and ciphertext are never returned. OAuth `state` is a signed, 10 minute JWT bound to user,
company and provider and is single use (its nonce is burned in `IntegrationInbound`).

GitHub pull-request linking is a separate, read-only feature that reuses the connection store, encryption and `SafeHttp`: see [connectors/github.md](connectors/github.md).
