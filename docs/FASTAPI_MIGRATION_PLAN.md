# Foundry Backend → Python FastAPI: Migration Plan

Status: **PLAN ONLY — nothing in this document has been executed.**
Cleanup of the legacy backend (Phase 9) happens only after explicit sign-off.

## 1. Goal, scope, definition of done

**Goal:** Replace the Next.js/Prisma backend (REST routes, MCP server, services, auth, realtime) with a
Python FastAPI backend. The existing UI keeps working with no user-visible change. Agents, the CLI daemon
and plugins keep working with no client change.

**In scope:** REST API, MCP endpoint, auth/authz, services, DB access + migrations, SSE/realtime,
background listeners, logging, config, Docker/compose/CDK/self-host deployment, npm/CLI packaging,
all documentation, CI, e2e tests, legacy removal.

**Out of scope (unless you decide otherwise):** UI redesign, new features, changing the data model.

**Done means all of:**
1. Every legacy route + method and every MCP tool appears in the inventory (§5, Phase 0) as `ported + contract-tested + e2e-covered`.
2. Differential suite (§7) shows zero unexplained diffs; all e2e layers green in CI.
3. A real upgrade of an existing DB (from an older release, anonymised) works with no data loss.
4. Deployment (Docker, compose, CDK, self-host, local) works on the new stack and has been rehearsed incl. rollback.
5. Docs updated; you have signed off. **Only then** Phase 9 removes the legacy backend.

## 2. Measured inventory (as of 2026-12-14)

| Item | Count / fact |
|---|---|
| REST route files | 123 files = **174 handlers** (GET 71, POST 57, DELETE 21, PATCH 20, PUT 4, OPTIONS 1); 2 SSE routes (verified by `migration/inventory.mjs`) |
| Services | 55 files, ~27.7k LOC (`src/services/*.service.ts`) |
| MCP | 13 files, ~5.7k LOC (`src/mcp/**`), stateless HTTP at `POST /api/mcp`, permission-gated per `fnd_` key. **88 tools** (38 always-on, 50 gated by 11 permission bits via `registerPermissionedTool`) |
| DB | PostgreSQL 17, Prisma 7, 38 models, 1,118-line schema, 56 migrations |
| Existing tests | 317 Vitest files; **no Playwright/e2e suite; no CI (`.github/` absent)** |
| API clients | `cli/` daemon, `plugins/foundry`, `public/foundry-plugin`, `packages/foundry-{pi,hermes,dsh}`, `openclaw-plugin` — 33 distinct `/api/...` paths referenced |
| Server-side entry points | `src/middleware.ts` (edge: idea-URL 308 redirects + **OIDC token refresh**), `src/instrumentation.ts` (startup secret check + `notification-listener`) |
| UI → backend coupling (**verified, Phase 0**) | **99 server actions in 23 `"use server"` files** carry all UI mutations and call services directly; 18 value imports of backend modules in 10 server-component/module files; **0** in client components; 41 type-only imports (free after OpenAPI codegen). Full list: `migration/PHASE0_REPORT.md` |
| Realtime | SSE: `/api/events`, `/api/events/notifications`; Redis pub/sub with in-memory fallback (`lib/event-bus.ts`, `lib/redis.ts`) |
| Auth | OIDC (users, `oidc-client-ts`/`jose`), `fnd_` API keys (SHA-256), SuperAdmin env bcrypt, JWT signed with `NEXTAUTH_SECRET`, local users/credential links |
| Packaging | npm package `foundry` (`foundry.mjs` bin, ships `.next/standalone` + prisma schema); Docker image `foundryaidlc/foundry-app` port 8637; embedded **PGlite** fallback when no `DATABASE_URL` |
| Deploy | `Dockerfile` (dev/builder/prod), `docker-compose.yml` (+ `.local`), `docker-entrypoint.sh`, `docker/ensure-secret.sh`, `deploy/self-host`, `packages/foundry-cdk` (Network/Database/Cache/Service) |
| Docs touching backend | ~30 files in `docs/` (ARCHITECTURE, AUTH, MCP_TOOLS, SERVICES, SSE_REALTIME_UPDATES, DEPLOYMENT_MODES, DOCKER, SELF_HOST, POSTGRES_UPGRADE, LOGGING, PERMISSIONS, SEARCH, DAEMON, CONNECT_*, …), `README.md`, `CLAUDE.md`, `public/skill/`, `THIRD_PARTY_NOTICES.md` |
| Env vars | `DATABASE_URL, NEXTAUTH_URL, NEXTAUTH_SECRET, SUPER_ADMIN_EMAIL, SUPER_ADMIN_PASSWORD_HASH, REDIS_URL, DEFAULT_USER, DEFAULT_PASSWORD, AUTH_TRUST_PROXY, AUTH_TRUST_PROXY_HOPS` + `DB_*` split vars |

## 3. Decisions — **ACCEPTED 2026-12-14: all recommended defaults (bold) apply**

1. **Frontend runtime.** Next.js stays as a UI-only server (SSR pages call FastAPI over HTTP). **Recommended.**
   Static export is not viable for the App Router pages that do server-side data loading.
2. **Topology.** **Two containers (`web` Next, `api` FastAPI) behind one origin** — reverse proxy / Next `rewrites` send `/api/*` and `/mcp` to FastAPI so cookies, CORS and client URLs do not change.
   Single-container (supervisord) is possible for self-host but not recommended.
3. **Schema owner.** **Alembic owns the schema from the moment of cutover**; during the strangler phase Prisma remains owner (no Alembic writes). Alembic baseline = current Prisma state.
4. **Embedded PGlite / `npx foundry` local mode.** No Python equivalent. Options: (a) **drop it; local mode = Docker Postgres or user-supplied `DATABASE_URL`**, (b) ship a bundled Postgres binary, (c) keep a Node PGlite sidecar. This changes the npm distribution story and docs — you must choose.
5. **Session/JWT continuity.** **Keep the same JWT format and `NEXTAUTH_SECRET`** so users stay logged in across cutover.
6. **ORM.** **SQLAlchemy 2 (async) + Alembic + asyncpg**, with a mandatory tenant-scoped repository layer (every query filtered by `companyUuid`).
7. **MCP.** **Official Python `mcp` SDK, streamable HTTP, stateless, per-request server** (same model as today).
8. **Python tooling.** **uv, Python 3.12, ruff, mypy --strict on `app/`, pytest + pytest-asyncio + httpx, structured logging with PII redaction.**

## 4. Target architecture and repo layout

```
backend/                      # NEW – FastAPI
  app/
    main.py, config.py, deps.py
    api/v1/...                # routers, one per domain (mirrors legacy paths exactly)
    mcp/                      # tool modules + permission map (ported 1:1)
    services/                 # business logic (ported 1:1, same names)
    models/                   # SQLAlchemy
    schemas/                  # pydantic (request/response; source of OpenAPI)
    core/                     # auth, authz, tenancy, events, redis, logging, errors
  alembic/
  tests/ (unit, contract, e2e)
  pyproject.toml, uv.lock, Dockerfile
src/ (Next.js UI only after cleanup)  # server-only code removed in Phase 9
migration/                    # TEMPORARY: inventory.json, golden recorder/replayer, parity report
```

Rules carried over: UUID-first public IDs, service layer holds all logic (routes and MCP tools call services),
every query scoped by `companyUuid`, `fnd_` keys stored as SHA-256, response envelope/error shapes byte-compatible.

## 5. Phases (each ends with a hard exit gate)

### Phase 0 — Discovery & contract freeze (2–3 wks)
- **Inventory generator**: script enumerates every `route.ts` + exported HTTP method, every MCP tool (name, input schema, required permission bits), every SSE channel/event type, every `"use server"` action, every env var, every cron/listener. Output `migration/inventory.json`. Each row has status columns: `ported | contract_test | e2e | docs`. **CI fails if any row is incomplete** — this is the "no miss" mechanism.
- Generate OpenAPI for the legacy API from zod schemas/handlers (or hand-author where absent); freeze as `contract/openapi.legacy.yaml`.
- Snapshot MCP `tools/list` for each permission profile.
- Verify the UI-coupling counts (§2) and classify every direct service/prisma use in `src/app`, `src/components`, `src/contexts` as: type-only / needs new API endpoint / server action.
- Document undocumented behaviour: status codes, error bodies, pagination, ordering, rate limits, headers, cookie attributes, CORS, trust-proxy handling.
- **Security hygiene before any fixtures exist:** tests use synthetic seed data only; no production dumps unless anonymised (DPDP Act 2023; names/emails/phones/IDs replaced).
- **Exit gate:** inventory complete and reviewed by you; contract frozen.

### Phase 1 — E2E & parity harness *before* porting (2–3 wks)
Build the test machinery against the **legacy** backend first (see §7). Add CI (there is none today). Gate: all
harness layers run green against legacy, so any later red is a regression in the port, not in the harness.

### Phase 2 — FastAPI foundation (2 wks)
App factory, config (same env var names), structured logging with redaction (no PII/credentials/tokens in logs;
`/login/local/accept` credential URLs excluded from access logs, as `next.config.ts` does today), error/response
envelope, request context, health/readiness endpoints, OpenAPI, Dockerfile, uv lockfile, lint/type gates.

### Phase 3 — Data layer (3 wks)
SQLAlchemy models for all 38 models; **Alembic baseline generated from the live Prisma-migrated schema and
diffed to zero** (schema-drift test, §7). Tenant-scoped repository base. Seed/fixture factories (port `src/__test-utils__`).
Gate: drift test green; upgrade test from every published release's DB shape passes.

### Phase 4 — Auth, authz, tenancy (3–4 wks)
OIDC login/callback/refresh (**the Next middleware currently does token refresh — decide whether it moves into
FastAPI or stays in Next as a thin BFF; document in ARCHITECTURE**), JWT compatibility, local users + credential links,
SuperAdmin, `fnd_` keys, permission bits (`lib/authz`, `permission-map.ts`), auth throttling (`rate-limiter-flexible` → equivalent),
cookie options, trust-proxy semantics, account-access events. Gate: full auth × route × tenant matrix green.

### Phase 5 — Services + REST routes, by domain (8–10 wks)
Port in dependency order (identity/company → project/access → ideas/elaboration → proposals/documents → tasks →
comments/mentions/activity → agents/keys/teams → presence/daemon/execution → notifications/search/graph/export → admin).
Per domain: port services → routers → port that domain's Vitest tests to pytest → add contract + differential tests →
flip that domain's traffic through the proxy (shadow first, then primary) → tick the inventory rows.
`daemon-execution.service.ts` and notification/event paths get extra review.

### Phase 6 — MCP + realtime + background work (3 wks, overlaps Phase 5)
MCP tools 1:1 with identical names/schemas/permission gating; SSE endpoints; Redis pub/sub + in-memory fallback;
`notification-listener` (replace with an async Postgres LISTEN/NOTIFY worker or equivalent — confirm what it does in Phase 0).

### Phase 7 — UI integration (4–6 wks, overlaps Phase 5/6)
- Generate a typed TS client from the new OpenAPI; replace the 7 server pages' direct service/prisma imports and the
  client-side value imports with API calls; convert `"use server"` actions to API calls or thin Next route handlers that proxy.
- Keep Next middleware for redirects (and token refresh if decided in Phase 4).
- Keep all UI strings in `messages/en.json`; any backend error text shown in UI must be keyed, not hard-coded.
- Gate: Playwright journeys (§7) green with Next pointing at FastAPI only.

### Phase 8 — Deployment, packaging, docs, hardening (3–4 wks)
Detail in §6. Includes load/soak test, security review (OWASP, SSRF, authz fuzz), dependency audit, SBOM / `THIRD_PARTY_NOTICES.md` refresh.

### Phase 9 — Cutover → sign-off → legacy removal (1–2 wks + your approval)
1. **Staging cutover rehearsal** with an anonymised production-shaped DB; rollback rehearsal.
2. **Production cutover** (§8). Soak period (default 1–2 weeks) with legacy code still in repo, tagged.
3. **You review the parity report and confirm.** Only on your explicit go-ahead:
4. **Cleanup** (§9) in its own PR(s) so it is trivially revertable.

Estimated total: **~20–26 weeks** for 2–3 engineers (about 4.5–6 months); phases overlap as noted. This is an
estimate from LOC/route counts, not a measured velocity.

## 6. Deployment, packaging & docs — everything that changes

**Containers / compose**
- New `backend/Dockerfile` (python:3.12-slim, uv, non-root, healthcheck, `uvicorn`/`gunicorn -k uvicorn.workers.UvicornWorker`).
- Root `Dockerfile` becomes UI-only (Next standalone, no prisma generate, no `prisma-migration-version`).
- `docker-compose.yml` / `docker-compose.local.yml`: services `web`, `api`, `db` (postgres:17), `redis`; healthchecks + `depends_on: service_healthy`; one published port (8637) via proxy or Next rewrites.
- `docker-entrypoint.sh` + `docker/ensure-secret.sh`: re-implement in the API image — migrations on start (`alembic upgrade head`, advisory-locked so multiple replicas don't race), secret bootstrap. **Flag:** the current script persists a generated JWT secret as a plaintext file at `/app/data/.secret`; keep fail-closed behaviour, restrict file mode to 0600, and prefer secret-manager injection in cloud.
- PGlite startup path removed or replaced per Decision 4. `DB_*` → `DATABASE_URL` assembly retained (never logged).

**CDK (`packages/foundry-cdk`)**
- `service.ts`: two Fargate services (or one task, two containers) — `web` and `api`; ALB path routing (`/api/*`, `/mcp` → api), health checks, autoscaling, task env/secrets from Secrets Manager (no secrets in env literals or URLs).
- Migration step as a one-off task / deployment hook before rollout; DB/cache constructs unchanged; deploy-mode matrix (`deploy-mode.ts`) re-validated; `cdk synth` + `cdk diff` snapshot tests.
- ECR repos/images, build pipeline, rollback (previous task def) documented.

**Self-host / npm**
- `deploy/self-host`, `install.sh`, `scripts/start-local.sh`, `dev-local.sh`, `docker-push.sh`, `npm-publish.sh`, `coordinated-npm-release`, `test:release-contract`: rewrite for the new artifacts.
- `foundry.mjs` bin + `package.json` `files` (`.next/standalone`, `prisma/*`) updated; if local mode is dropped, the CLI launches Docker or points at a user DB. Remove `@electric-sql/pglite*`, `prepack-pglite.mjs`.
- `foundry-plugin`, `plugins/foundry`, `packages/*`, `openclaw-plugin`: **no API change expected**; contract tests prove it. Bash 3.2 compatibility of plugin scripts preserved.

**CI/CD (new — none exists today)**
Lint+type (ruff, mypy, eslint, tsc), pytest unit, contract/differential, e2e (compose-based), alembic drift, image build + scan (Trivy), CDK synth, release contract. Required checks on `main`.

**Docs to rewrite or update** (checklist in the inventory, CI-enforced via grep for stale terms):
`README.md`, `CLAUDE.md` (stack, commands, patterns, pitfalls — Prisma/pnpm db:* guidance replaced), `docs/ARCHITECTURE.md`, `AUTH.md`,
`SERVICES.md`, `MCP_TOOLS.md`, `MCP_CLIENT.md`, `SSE_REALTIME_UPDATES.md`, `DEPLOYMENT_MODES.md`, `DOCKER.md`, `SELF_HOST.md`,
`POSTGRES_UPGRADE.md`, `LOGGING.md`, `PERMISSIONS.md`, `PROJECT_GROUP_ACCESS.md`, `SEARCH.md`, `PRESENCE_DESIGN.md`, `DAEMON.md`,
`WORKSPACE_LOCAL_USERS.md`, `OPENSPEC_MODE.md`, `SPEC_LITE.md`, all `CONNECT_*.md`, `docs/deployment/*`, `public/skill/*`,
`THIRD_PARTY_NOTICES.md`. Add: API reference (generated OpenAPI/Redoc), `docs/MIGRATION_FROM_NODE.md` (operator upgrade guide), runbook (cutover, rollback, backup/restore), contributor guide for the Python backend.

## 7. E2E and test strategy

| Layer | What it proves | Tooling |
|---|---|---|
| L1 Unit | Port of the 317 Vitest files (services, authz, mcp) | pytest |
| L2 Schema drift | Alembic head ≡ Prisma-migrated schema; every historical release DB upgrades | alembic + pg diff (migra/pgdiff) |
| L3 **Differential (golden)** | Same seeded DB + same scripted requests ⇒ legacy vs FastAPI responses identical (status, headers that matter, body after normalising UUIDs/timestamps/ordering) for **every inventory row** | recorder/replayer in `migration/`, httpx |
| L4 Spec fuzz | Responses conform to OpenAPI; no 5xx on malformed input | Schemathesis |
| L5 Auth/tenancy matrix | role {user, agent×permission-sets, super_admin, anon} × every route × {own tenant, other tenant}: allowed/denied exactly as legacy; no cross-tenant leakage | generated from inventory |
| L6 MCP conformance | `tools/list` per permission profile identical; tool calls replayed with a real MCP client | mcp SDK client |
| L7 Realtime | SSE delivery, ordering, reconnect, heartbeat, Redis on/off | httpx stream + redis |
| L8 Browser journeys | Login (OIDC + local), Idea→Proposal→Task→Execute→Verify→Done, review/approve, settings & API keys, admin panel, notifications, realtime updates, graph, export, i18n strings | Playwright against full compose stack |
| L9 Client smoke | `cli/` daemon end-to-end, plugin scripts, `foundry-pi`/`hermes`/`openclaw` against FastAPI | scripted |
| L10 Non-functional | Load/latency vs legacy baseline on hot routes, soak, connection-pool limits, graceful shutdown, log redaction (no PII/credentials in logs) | k6/locust, log scanners |
| L11 Deployment | compose up from scratch; upgrade-in-place; CDK synth/diff; migration under concurrent replicas; rollback | CI + staging |

**Pass criteria:** inventory 100% green on L3/L5/L6; L8 journeys 100%; L10 p95 no worse than legacy +10% (or an agreed budget);
zero open Sev1/Sev2. Intentional diffs are listed in `migration/accepted-diffs.md` and approved by you.

## 8. Cutover & rollback

- **Strangler:** both backends share one Postgres; the proxy routes per path prefix. Prisma owns schema until the final
  switch; both stacks must tolerate the same schema (expand/contract changes only).
- **Shadow phase:** mirror a copy of read traffic to FastAPI, diff, don't serve.
- **Per-domain flip** with a feature flag/route weight; instant rollback = flip the route back.
- **Final switch:** freeze schema, take a verified backup, run `alembic stamp`/baseline, switch ownership to Alembic, deploy, smoke, soak.
- **Rollback plan:** until Phase 9 step 4, legacy code and images stay deployable; DB changes since freeze are backward compatible.
  After schema ownership moves, rollback = restore backup or run the documented down-path (tested in rehearsal).

## 9. Cleanup — executed only after your explicit confirmation

1. Tag the last legacy commit (`legacy-node-backend-final`) and keep the final legacy image in the registry.
2. Delete: `src/app/api/**`, `src/services/**`, `src/mcp/**`, server-only parts of `src/lib/**`
   (prisma, auth-server, redis, event-bus, logger server, etc.), `src/instrumentation.ts`, `prisma/`, `prisma.config.ts`,
   PGlite scripts/deps, legacy `docker-entrypoint.sh` paths, obsolete `scripts/*`, legacy tests superseded by pytest/e2e.
3. `package.json`: drop `@prisma/*`, `prisma`, `pg`, `ioredis`, `bcryptjs`, `jose` (if unused), `@modelcontextprotocol/sdk` (if unused),
   `pglite*`, `pino`, `rate-limiter-flexible`, `db:*` scripts; fix `files`, `bin`, `prepack`. Regenerate lockfile.
4. Remove dead env vars/docs/CDK constructs; `THIRD_PARTY_NOTICES.md` regenerated.
5. **Verification:** repo-wide grep for `prisma|@/services|pglite|NEXTAUTH` etc. returns only intended hits; `knip`/`ts-prune` clean;
   fresh clone → `docker compose up` → full e2e suite green; `cdk synth` green; docs link-check green.
6. Remove `migration/` harness (keep the parity report in the PR description / archived release notes).

## 10. Risk register

| Risk | Mitigation |
|---|---|
| Hidden behaviour not in routes (middleware, listeners, startup hooks) | Inventory covers middleware/instrumentation/listeners; Phase 0 review |
| Cross-tenant leak from missed `companyUuid` filter | Central tenant-scoped repository; L5 matrix; code review gate; lint rule banning raw session use |
| Prisma→SQLAlchemy semantic gaps (JSON, relations, defaults, enums, transactions, `onDelete`) | Schema drift test; per-model round-trip tests; transaction-boundary review |
| Session break at cutover | Same JWT format/secret; L8 login-persistence test across switch |
| Frontend coupling bigger than estimated | Phase 0 verification; Phase 7 starts early; budget buffer |
| PGlite/npm local mode loss | Decision 4 made explicit and announced; migration doc |
| Dual-writer drift during strangler | Prisma sole schema owner until switch; differential tests per domain; short per-domain overlap |
| Secrets/PII leakage in logs, fixtures, URLs | Redaction tests, synthetic data only, anonymised dumps, credential-URL log suppression |
| Performance regression (async ORM, N+1) | L10 baseline vs legacy; query-count assertions on hot paths |
| Scope creep ("while we're here") | No behaviour changes without an accepted-diff entry |

## 11. Phase 0 progress (started 2026-12-14)

Done:
- Decisions in §3 accepted (all defaults).
- `migration/inventory.mjs` (read-only) generates `migration/inventory.json` + `migration/PHASE0_REPORT.md`:
  174 route handlers, 88 MCP tools (with permission bits), 99 server actions, 29 env vars, 3 server hooks, UI coupling list.
  MCP count reconciled against raw call counts (38 direct + 50 gated = 88). The first draft missed `registerPermissionedTool`
  and found only 39 — kept here as the reason the inventory must be reconciled against raw greps, not trusted blindly.
- Corrections to the earlier estimate: UI coupling is **mutations via 99 server actions**, not client-side imports.
  Phase 7 is therefore "replace 23 action files with API calls" plus 10 server files, not a hunt through client components.

Findings to carry into later phases:
- `notification-listener` is an in-process subscriber on the in-memory `EventBus` (not a separate worker): FastAPI must keep the
  event bus and listener in the same process (or move the bus to Redis pub/sub before running >1 worker).
- `src/app/api/__tests__/access-inventory.test.ts` already classifies every route as project-scoped or non-project (with reasons) —
  reuse it as the seed of the L5 auth/tenancy matrix and port it to pytest.
- 1 route exports `OPTIONS`; check CORS behaviour explicitly.

### Phase 0 results (2026-12-14, second pass)

Delivered (all regenerable: `node migration/inventory.mjs && node migration/analyze.mjs`; MCP: `npx vitest run --config migration/vitest.config.ts`):
- `contract/mcp-tools.legacy.json` — **live** `tools/list` for 20 permission profiles (none, all, 3 role presets, 15 single-bit). Cross-checked against the static inventory: 88/88 tools, **0 gating mismatches**. Four bits (`proposal:read`, `document:read`, `task:read`, `project:admin`) unlock no MCP tools beyond the 38 always-on ones.
- `contract/openapi.legacy.json` — OpenAPI 3.1 **skeleton** (174 operations; path/query params, status codes found in source, envelope schemas, per-operation `x-foundry` facts: auth signals, access checks, cookies, throttling, pagination). It does **not** describe request/response bodies; the golden recordings (Phase 1) are the contract of record. (Earlier text said `.yaml`; it is `.json`.)
- `migration/server-actions.md` — all 99 actions → service calls (19 services), `revalidatePath` targets (47 actions), `redirect()` (9 actions). Only **5 touch Prisma directly** (`elaboration-actions.ts` ×3, `stage-advance-actions.ts` ×2) — these need new service functions, not just endpoints.
- `migration/env-reconcile.md` — 29 env vars read by code vs `.env.example` / docs / deploy files.

Contract facts that FastAPI must reproduce exactly (from `lib/api-response.ts`, `lib/api-handler.ts`):
- Envelope: `{success:true,data,meta?}` / `{success:false,error:{code,message,details?}}`. Code→status: BAD_REQUEST 400, UNAUTHORIZED 401, FORBIDDEN 403, NOT_FOUND 404, CONFLICT 409, VALIDATION_ERROR 422, ALREADY_CLAIMED 409, NOT_CLAIMED 400, INVALID_STATUS_TRANSITION 400, PERMISSION_DENIED 403, INTERNAL_ERROR 500, DATABASE_ERROR 500.
  FastAPI's default 422 body and `HTTPException` shape **must be overridden** to this envelope (including for pydantic validation errors, where legacy zod routes return 422 `VALIDATION_ERROR` with `details`).
- `withErrorHandler`: per-request UUID + request-scoped logger; `ApiError(code,msg,status,details)`; Prisma `P2025`→404 `NOT_FOUND`, `P2002`→409 `CONFLICT` ("Unique constraint violation"), `P2003`→500 `DATABASE_ERROR`; unknown errors → 500 with the real message **only when `NODE_ENV=development`**. SQLAlchemy equivalents (`NoResultFound`, unique/FK `IntegrityError` by SQLSTATE 23505/23503) must map identically.
- Invalid JSON body → 400 `BAD_REQUEST` "Invalid JSON body". Pagination: `page>=1`, `pageSize` clamped to 1–100 (default 20), `meta:{page,pageSize,total}` (21 routes).
- Status codes observed in source: 200, 204 (3), 400, 401, 403, 404, **405 (3 routes)**, 409, 422, 500, 503 (1; health/readiness).

Items that need **hand review** (static analysis can't see through helpers):
- **12 route files bypass `withErrorHandler`**: `agent-teams/*` (4), `auth/{callback,logout,sync-token}`, `events` and `events/notifications` (SSE), `health`, `mcp`, `session`. Their error shapes may differ from the envelope — record them explicitly in the golden suite.
- **14 handlers show no detectable auth call** (`agent-teams/*`, `workspace/users/*`, `auth/local/accept`, `health`): most delegate to a helper; each must be classified (public vs gated) by hand and covered by the L5 matrix. `access-inventory.test.ts` already documents the intent for the workspace/auth ones.
- Cookie-setting routes (7): `auth/{callback,default-login,local/login,logout,sync-token}`, `session` (GET/DELETE) — cookie attributes (name, Secure/HttpOnly/SameSite, Max-Age, `COOKIE_SECURE`) must match byte-for-byte or users get logged out at cutover.
- Throttled routes (3): `auth/identify`, `auth/local/accept`, `auth/local/login` — port limiter thresholds and key derivation (trust-proxy aware).
- Event bus connects to Redis at **import time** (`lib/event-bus.ts`) — a singleton side effect; the FastAPI port should do this in the app lifespan.

Env/deploy findings (feed Phase 8):
- **Read by code but absent from `.env.example`:** `DB_HOST/PORT/NAME/USERNAME/PASSWORD`, `REDIS_HOST/PORT/USERNAME/PASSWORD`, `COOKIE_SECURE`, `LOG_LEVEL`, `NEXT_PUBLIC_LOG_LEVEL`, `FOUNDRY_USE_PGLITE`, `FOUNDRY_DEDICATED_OPERATION_WRITES`. `NEXT_RUNTIME` is undocumented (Next-internal; drops out). Fix the example file in the new stack.
- `FOUNDRY_API_KEY`, `FOUNDRY_DAEMON_CONFIG_PATH`, `FOUNDRY_CLAUDE_SETTINGS_PATH` are CLI/daemon variables, not backend.
- **Deploy surface is wider than compose/CDK:** `install.sh` + `deploy/self-host` use ~25 shell-only vars (`FOUNDRY_INSTALL_*`, `FOUNDRY_DEPLOY_TARGET`, `FOUNDRY_LOCAL_HTTPS`, `FOUNDRY_HTTPS_*`, `FOUNDRY_TLS_CERT_FILE/KEY_FILE`, `FOUNDRY_PUBLIC_URL`, `FOUNDRY_SECRET_FILE`, `FOUNDRY_DATA_DIR`, `PGLITE_DIR/PORT`, `POSTGRES_*`). The installer, including its **local HTTPS/TLS** mode, must be re-validated against the two-container topology. Also, `SUPER_ADMIN_PASSWORD` (plaintext) appears in deploy files — confirm it is only a bootstrap input that is hashed immediately and never logged.
- `FOUNDRY_DEDICATED_OPERATION_WRITES` is a backend flag that is documented somewhere but missing from `.env.example` — read its code path in Phase 5 before porting `daemon-execution`.

**Phase 0 status: ~85% done.** Remaining: (1) hand-classify the 14 no-auth-signal handlers and 12 unwrapped routes; (2) pick and document the golden request set per inventory row (needs the seeded-DB design from Phase 1); (3) get your review of the inventory (§5 exit gate). Then Phase 1: CI skeleton + compose-based e2e harness against legacy.

## 12. Phase 1 progress (2026-12-14) — harness proven against legacy, coverage still 15.5%

Delivered and **verified by running it** (11/11 tests green against the legacy container; golden recorded from it):
- `e2e/` (permanent, backend-agnostic, Python/uv): `harness/` (scenario runner, normaliser, golden diff with a reviewable `accepted-diffs.json`), `scenarios/` (5 scenarios, 55 steps), `golden/` (recordings), `tests/` (golden, determinism, live-MCP-vs-snapshot), `seed/seed.sql` (synthetic, fixed UUIDs, loadable into any backend's schema), `docker-compose.e2e.yml` (db + redis + app + one-shot seed), `run.sh up|test|record|reset|down|logs`.
- Per-run credentials generated by `harness/creds.py` into a git-ignored `.e2e.env` (mode 600); nothing secret is committed; request bodies are never recorded.
- `.github/workflows/ci.yml` (node quality + e2e). **Not yet run on GitHub** — only validated locally; first PR will be its real test.
- `migration/coverage.mjs` → `migration/COVERAGE.md`: **27/174 REST handlers (15.5%)**, 0/88 MCP tool *calls*, 0/99 server actions have e2e coverage. `--strict` fails the build below 100%; wire it in once the baseline starts rising.
- Harness sanity: five injected regressions (status, renamed field, pagination meta, error code, extra header) were all detected; each scenario is deterministic across two runs.

Legacy behaviour discovered while building it (all now pinned by golden tests, all must be reproduced):
- Cross-tenant access returns **404 `NOT_FOUND`** (never 403 — no existence leak). A non-UUID id (`/api/projects/not-a-uuid`) also returns **404**, not 400/422.
- Local login with a body that fails validation returns **401 "Invalid credentials"** (not 422); successful login sets the `user_session` cookie and clears four OIDC cookies.
- Agents get **403** on `GET /api/agents`, `GET /api/agents/{id}` and on deleting tasks/ideas ("Only users can …"): many rules key on `auth.type`, not just permission bits.
- `GET /api/health` is **not** in the standard envelope (`{status, timestamp, database}`; 503 on DB failure).
- Pagination: `page=0` and `pageSize=1000` are clamped, not rejected.
- **Schema uses `relationMode = "prisma"`: there are no database foreign keys.** Cascades are emulated in application code (verified: deleting a project removed its tasks, ideas and activities). SQLAlchemy models/services must reimplement every cascade/`SetNull`, or the migration must add real FKs after an orphan-data audit. `P2003` (FK violation) therefore never fires in practice.
- `updatedAt` is `@updatedAt` (set by Prisma client code, **no DB default**) — the seed must set it explicitly and SQLAlchemy needs `onupdate`/service-level stamping. `avatarSeed` has a DB-level default (`gen_random_uuid()::text`).
- `event-bus.ts` connects to Redis at module import time; any test/tooling that imports services must clear `REDIS_URL`.
- The container's `localhost` healthcheck failed on Alpine (IPv6 vs Next binding `0.0.0.0`) — use `127.0.0.1` in the new healthchecks too.

**Phase 1 gate — status: partially met.** Met: harness, seed, stack, determinism, MCP contract, diff sensitivity. **Not met yet:** coverage of the 174 handlers / 99 actions; L2 schema-drift, L4 Schemathesis, L5 auth matrix, L7 SSE, L8 Playwright, L10 baseline latency; super-admin and OIDC login paths (no OIDC provider in the stack yet); verified CI run. Coverage expands **per domain just before each domain is ported** (Phase 5 rule: no port without its golden scenarios), starting with `projects` (13/36), `ideas`, `tasks`, `auth`.

### 12.1 Coverage expansion (same day, second pass) — breadth done, depth not

Generated by `migration/gen-scenarios.mjs` (output is permanent): 28 `50-matrix-<domain>` scenarios = **every non-SSE, non-throttled REST handler × {anonymous, agent API key, session user}** (494 steps) and `60-mcp-calls` (all 88 tools called with empty args; the 27 read-only tools also with seed args; 119 steps). Writes only ever target an unknown-but-well-formed UUID, so the seed is never mutated. **Suite: 69/69 green, twice in a row, order-independent** (the legacy container, unchanged).

| Measure (`migration/COVERAGE.md`, regenerate with `node migration/coverage.mjs`) | Now | Total |
|---|---|---|
| REST handlers with ≥1 golden step | 168 (96.6%) | 174 |
| REST handlers with a **success path** pinned | **57 (32.8%)** | 174 |
| MCP tools with live `tools/list` contract | 88 | 88 |
| MCP tools with a **success path** pinned | **22** | 88 |
| Server actions with any test | **0** | 99 |

Not yet touched at all: `POST /api/auth/identify` and `/auth/local/accept` (throttled), both SSE routes (`/api/events*`), `DELETE`/`OPTIONS /api/mcp`. The remaining success-path worklist is listed per domain in `migration/COVERAGE.md`; weakest: `admin` 1/11 (needs `SUPER_ADMIN_*` in the e2e stack), `daemon` 1/11, `project-groups` 1/11, `ideas` 2/10, `daemon-sessions` 1/8, `proposals`/`documents`/`comments`/`references`/`sessions`/`users` 0 each. Server actions cannot be driven over plain HTTP (Next server-action protocol); they are covered through Playwright in Phase 7 or via the service-level tests.

New legacy facts pinned by the sweep:
- **No 5xx in 494 steps.** Anonymous callers get 401 on 156/164 handler calls; the only anonymous 2xx are `GET /api/health`, `GET /api/auth/check-default`, `DELETE /api/admin/session`.
- **A plain GET with an agent API key writes to the DB** (`Agent.lastActiveAt` is set on first authenticated use). Goldens therefore reset state before every test and between the two determinism runs (`e2e/reset.sh`, ~0.3 s); otherwise results depended on scenario order (this was a real bug in my first harness, caught by the suite).
- Login is throttled at 10 attempts per window, so generated scenarios share **one** login per run (`"session": "shared"`, re-validated each scenario).
- **MCP always answers HTTP 200 over SSE**, even for failures (`result.isError = true`). Unknown/ungated tool ⇒ text `MCP error -32602: Tool <name> not found`; bad args ⇒ zod text such as `Input validation error: Invalid arguments for tool X: Invalid input: expected string, received undefined at taskUuid`.

**Decision needed from you — validation-message parity.** Exact zod-generated message text (MCP and REST `details`) cannot be reproduced byte-for-byte by pydantic. Recommended policy: pin **status, error `code`, field path and the isError flag** exactly; allow the free-text validation message to differ and list that class once in `e2e/golden/accepted-diffs.json` with an owner-approved rule rather than per-step. Business-rule messages (e.g. "Only users can delete tasks") stay byte-exact. Tell me if you want strict byte-for-byte instead (it would mean hand-porting zod's message formats).

---

## 13. Phase 2 progress (2026-12-14) — FastAPI foundation built and gated

**What exists (`backend/`, Python 3.12, uv, `uv.lock` committed with the code):**

| Piece | File | Behaviour mirrored from legacy |
|---|---|---|
| Settings | `app/config.py` | Legacy env names (`DATABASE_URL` or `DB_*`, `NEXTAUTH_*`, `SUPER_ADMIN_*`, `REDIS_*`, `COOKIE_SECURE`, …); secrets are `SecretStr`; Prisma-only URL params are dropped, only `sslmode` is kept |
| Envelope | `app/core/response.py` | `{success,data,meta?}` / `{success:false,error:{code,message,details?}}`, code→status map, JS-style ISO timestamps |
| Errors | `app/core/errors.py` | `ApiError`; invalid JSON→400 "Invalid JSON body"; validation→422 flat `details` that never echo input; no-row→404; unique→409; FK→500 DATABASE_ERROR; unknown→500 with the real message only when `NODE_ENV=development` |
| Logging | `app/core/logging.py`, `request_context.py` | pino-shaped JSON; redaction of keys/JWT/`fnd_`/bearer/URL userinfo; access log is **path only** (never the query string); credential-link paths (`/login/local/accept`, `/api/auth/local/accept`) not logged; `httpx`/`httpcore` forced to WARNING |
| DB | `app/db.py` | Async engine, `pool_pre_ping`; documents that the legacy schema has **no DB foreign keys** |
| Health | `app/api/health.py` | Not enveloped, 503 on DB failure with credentials redacted |
| Image | `backend/Dockerfile` | multi-stage, uv, non-root uid 10001, `127.0.0.1` healthcheck, `--no-access-log` |
| E2E wiring | `e2e/docker-compose.e2e.yml`, `e2e/run.sh up-api` | `api` service on :18638 (profile `api`), same DB/Redis as legacy |

**Gate results (all actually run):**
- `ruff check` clean, `ruff format` clean, `mypy` (strict, pydantic plugin) clean.
- `pytest`: **25 passed** (error envelope ×12, health ×4, config/DSN ×5, redaction/logging ×4).
- Container built, healthy, runs as uid 10001.
- **`00-health` golden passes against the FastAPI container** (`E2E_BASE_URL=http://localhost:18638`). Raw responses are byte-identical in shape (`{"status","timestamp","database"}`); the only header difference is uvicorn vs Next noise, which the normaliser ignores.

**Defects found by my own tests while building (fixed):**
1. The app's logging config would have let `httpx` log full outbound URLs (query strings included) at INFO. Any future OIDC call would have written auth codes to logs. Now suppressed.
2. `configure_logging` replaced *all* root handlers; it now only manages its own handler (idempotent, leaves foreign handlers).

**Not yet verified / honest limits:**
- Only `/api/health` is covered by a golden against FastAPI. The remaining 33 goldens fail by design until their routes exist (Phases 3–6).
- The DB-down 503 path is covered by a unit test with a fake DB, not against a real stopped Postgres.
- Unknown-route 404 shape of legacy Next is unpinned (B-03); the FastAPI test asserts the envelope, which may differ from legacy.
- The legacy image's `pnpm build` failed once right after a cold Docker start and succeeded on retry (cause not diagnosed; treated as transient). Watch for it in CI.
- CI (`.github/workflows/ci.yml`) has no Python job yet; adding `backend-quality` is B-14.

## 14. Backlog register — every open item, its owner phase, and the gate that closes it

"Backlog" here means the open items left over from Phases 0–2 of this migration. It does **not** mean Foundry's own product backlog (ideas/tasks inside the app); if you meant that, tell me and I will map it to the data-migration checks instead (those rows would be verified in Phase 3 by row-count/hash comparison of the `Idea`, `Task`, `Proposal`, … tables).

| ID | Open item | Source | Owner phase | Closed when |
|---|---|---|---|---|
| B-01 | Hand-classify 14 handlers with no auth signal and 12 routes bypassing `withErrorHandler` | Ph0 | 4 | Each has an explicit golden (anon + authed) |
| B-02 | Get your review of `migration/PHASE0_REPORT.md` inventory | Ph0 exit gate | 3 | You sign off |
| B-03 | Pin unknown-route 404 shape of legacy | Ph0 | 3 | Golden recorded, FastAPI matches |
| B-04 | `SUPER_ADMIN_PASSWORD` handling and `FOUNDRY_DEDICATED_OPERATION_WRITES` semantics | Ph0 | 4 | Documented + tested |
| B-05 | REST success paths: 117 of 174 handlers have none pinned | Ph1 | 5 (per domain) | `coverage.mjs --strict` = 0 gaps |
| B-06 | MCP success paths: 66 of 88 tools | Ph1 | 6 | Same, MCP section |
| B-07 | Server actions (99; 5 touch Prisma directly) | Ph1 | 7 | Playwright journeys + service tests |
| B-08 | SSE routes `/api/events*` untested | Ph1 | 5 | L7 SSE tests pass on both backends |
| B-09 | Throttled routes `identify`, `local/accept` untested | Ph1 | 4 | Tests with throttle reset |
| B-10 | OIDC and super-admin e2e (need `SUPER_ADMIN_*` + a fake IdP in the stack) | Ph1 | 4 | Auth matrix green |
| B-11 | Daemon / daemon-sessions / project-groups success paths | Ph1 | 5 | Part of B-05 |
| B-12 | Schema drift check (needs Alembic baseline), Schemathesis, latency baseline | Ph1 | 3 / 8 | L2 DONE (drift test); L4/L10 open |
| B-13 | Validation-message parity policy (pin code/field, free-text may differ) | Ph1 | decide now | ACCEPTED 2026-12-14 (default; rule goes in accepted-diffs.json in Phase 5) |
| B-14 | Python CI job (`ruff`, `mypy`, `pytest`) and first real GitHub run of `ci.yml` | Ph2 | 2→3 | Job added to ci.yml; still needs a first green run on GitHub |
| B-15 | DB-down health test against a real stopped Postgres | Ph2 | 3 | e2e test added |
| B-16 | Alembic baseline that reproduces the **no-FK** schema + app-level cascades | Ph3 | 3 | **DONE 2026-12-14** (drift test green) |
| B-17 | Legacy `pnpm build` flakiness (one failure after cold Docker start) | Ph2 | 8 | Root cause or confirmed transient |

Phase 9 (legacy removal) stays blocked on your explicit confirmation regardless of this table.

## 15. Phase 3 progress (2026-12-14) — schema owned by Alembic, drift gate green; repository layer still to do

**Done and verified (all actually run, against PostgreSQL 17 from the e2e stack):**
- `backend/app/models/schema.py`: SQLAlchemy models for all **38 tables**, reflected once from the live Prisma-migrated schema (Prisma's `_prisma_migrations` bookkeeping table deliberately excluded). Legacy camelCase column names kept; hand-maintained from now on.
- `backend/alembic/`: async `env.py` (URL from `app.config`, nothing in `alembic.ini`), revision `0001` baseline = `pg_dump --schema-only` of the live schema (3,035 lines, 38 tables, 146 indexes, **0 foreign keys**, 0 enums, 0 functions), shipped inside the API image (`alembic heads` → `0001 (head)` inside the container).
- `tests/test_schema_drift.py` (needs `FOUNDRY_TEST_DATABASE_URL`, skipped otherwise; CI job has a Postgres service):
  1. fresh DB + `alembic upgrade head` ⇒ `compare_metadata(models)` returns **no differences**, and no table has a foreign key;
  2. production adoption path: `alembic stamp 0001` on a DB that already has the tables, then `upgrade head` is a no-op.
  Sensitivity proven: an injected `Agent.ghost` column made test 1 fail with the exact diff; restored afterwards.
- Gate totals: ruff/format/mypy-strict clean on `app tests alembic`; **27 tests pass** (25 unit + 2 drift); API image rebuilt with Alembic and `00-health` golden still passes.
- `e2e/docker-compose.e2e.yml` now publishes the e2e Postgres on **127.0.0.1:15432 only** (loopback) for the drift tests.

**Decisions / facts this phase pinned**
- Production switch-over rule: databases migrated by Prisma are **adopted with `alembic stamp 0001`, never `upgrade`**. Brand-new databases get the baseline. Documented in the revision docstring; to be repeated in the runbook (Phase 8).
- `updatedAt` has no DB default (Prisma sets it client-side) and `avatarSeed` defaults to `gen_random_uuid()::text` in the DB. The repository layer must set `updatedAt` on every insert and update, otherwise inserts fail with NOT NULL. Tracked as B-18.

**Still open in Phase 3 (not done, so the gate is NOT fully met):**
- Tenant-scoped repository base (every query filtered by `companyUuid`) and fixture factories (port of `src/__test-utils__`) — B-18/B-19.
- "Upgrade from every published release's DB shape": only the *current* shape is tested; older releases would need dumps from older git tags — B-20.
- The CI Postgres password is a throw-away literal for an ephemeral service container, not a real credential.

New register rows from Phase 3: **B-18** tenant-scoped repository base + `updatedAt` handling (Ph3); **B-19** fixture factories (Ph3); **B-20** upgrade tests from older release DB shapes (Ph3/8).

### 15.1 Phase 3 update — repository base done (2026-12-14)
- `app/models/hooks.py`: one `before_flush` hook fills `uuid` (v4) and `updatedAt` (UTC, millisecond precision) on insert, bumps `updatedAt` only when a row really changed, and respects an explicit caller-supplied `updatedAt`. This replaces Prisma's client-side `@default(uuid())`/`@updatedAt` for every model, so **B-18 (`updatedAt`) is closed**.
- `app/repositories/base.py`: `TenantRepository[M]` — every query filtered by `companyUuid`; cross-tenant `get` returns `None` (→ 404, never 403); `add`/`update` ignore a `companyUuid` in the payload; update/delete of another tenant's object raises; legacy pagination clamps (page ≥ 1, pageSize 1–100, default 20) with total count. Models lacking `companyUuid` (7 child tables plus `Company`) are **refused**, so child tables must be reached through their parent explicitly. Facts: **30 of 38** tables carry `companyUuid`; the other 8 are `AcceptanceCriterion`, `AgentTeamMember`, `DaemonSessionTurn`, `DaemonTranscriptMessage`, `ElaborationQuestion`, `SessionTaskCheckin`, `TaskDependency` (7 child tables, scoped via parent) and `Company` (the tenant itself).
- Tests: **39 pass** (12 new: clamps, refusal rules, hook behaviour, isolation get/list/update/delete, payload tenant override, pagination). Mutation check: removing the tenant filter made the isolation test fail; restored.
- Still open in Phase 3: **B-19** fixture factories (tests build rows inline for now) and **B-20** older-release upgrade shapes. The 7 child-table repositories are written per domain in Phase 5.

## 16. Phase 4 progress (2026-12-14) — slice 1 of 4: agent API-key auth

**Decision taken (default, recommended):** token refresh and all auth logic move into FastAPI; Next keeps no auth logic after cutover. (Recorded here because you said "continue" after I proposed it; revise if you prefer a thin Next BFF.)

**Built (`backend/app/auth/`) and verified:**
- `permissions.py` — exact port of `lib/authz` (15 bits; `developer_agent`/`pm_agent`/`admin_agent` presets; role suffix optional; union with valid custom bits; unknown roles/bits ignored; insertion order like a JS Set).
- `context.py` — `UserAuthContext` / `AgentAuthContext` / `SuperAdminAuthContext`.
- `api_key.py` — SHA-256 lookup, `fnd_` generator, constant-time compare, bearer extraction (case-insensitive scheme, trimmed), and validation with the **legacy messages verbatim** ("Invalid API key format", "API key not found", "…has been revoked", "…has expired", "Agent owner is not eligible", "Internal validation error"); owner-eligibility rule (exists, same company, not deleted, `active`, and local-auth owners need `localAuthEnabled && !oidcEnabled`); best-effort `ApiKey.lastUsed` write that can never fail the request.
- `dependencies.py` — `get_session` (commit/rollback), `require_auth` (401 "Authentication required"), `require_user` (403 "This operation requires user authentication"), `require_agent_permission(bit)` (403 "This operation requires agent authentication" / "Missing permission: <bit>"), `check_agent_permission` (users and super-admins pass).
- Tests: **26 new, 65 total pass** (ruff, format, mypy strict clean). Mutation checks: removing the revoked-key check and removing the permission check each made a test fail; both restored.

**Correction to an earlier note:** `Agent.lastActiveAt` is **not** written by auth. It is written by `checkin.service.ts` (a route concern, Phase 5). Auth writes only `ApiKey.lastUsed`.

**Remaining Phase 4 slices (not started — gate NOT met):**
| Slice | Scope | Backlog |
|---|---|---|
| 2 | Foundry JWT (cookie + bearer; same format and `NEXTAUTH_SECRET` as legacy so existing sessions keep working), user-session eligibility + `sessionVersion`, SuperAdmin cookie, cookie options, trust-proxy | B-22 |
| 3 | Local login + credential links + throttling (identify 30 / login 10 / accept 10), bcrypt work factor, dummy-hash constant-work path | B-09, B-22 |
| 4 | OIDC login/callback/refresh, `oidc_access_token` cookie, `isOidcToken` detection, account-access events | B-10 |
| gate | full auth × route × tenant matrix green against **both** backends | — |

Also still to classify here: B-01 (14 handlers with no auth signal; 12 bypassing `withErrorHandler`) and B-04.

### 16.1 Phase 4 slice 2 — session JWTs, cookies, SuperAdmin (2026-12-14) — verified

**Built:** `app/auth/tokens.py` (HS256 user/admin tokens), `cookies.py`, `user_session.py` (account-state resolution), and the dependencies `require_super_admin`, `get_super_admin`, session-aware `require_auth`/`require_user`, SuperAdmin-aware `require_agent_permission`. `pyjwt` added.

**Verified (actually run):**
- **Wire compatibility with the legacy `jose` tokens, both directions.** Tokens minted by real `jose` 6.1.3 verify in Python (HS256 and HS512; fixtures committed in `tests/fixtures/jose_tokens.json`, signed with a throw-away test secret); tokens minted by Python verify in `jose`. Consequence: **live user sessions survive the backend swap, and a rollback keeps them valid.**
- Fail-closed: expired, wrong secret, wrong `tokenType`, missing claims, tampered signature, `alg:none`, user-token-as-admin and admin-token-as-user are all rejected; an unset `NEXTAUTH_SECRET` authenticates nobody.
- Session revocation by account state (11-case matrix): `sessionVersion` mismatch/missing/bool, token/auth-mode mismatch, company flipping to OIDC or disabling local auth, suspended, soft-deleted, cross-company, unknown user.
- Legacy precedence rules reproduced: `fnd_` key first; bearer JWT before cookie; a bearer that verifies but is ineligible does **not** fall back to a good cookie; an unverifiable bearer **does** fall back; the SuperAdmin cookie is not a general auth context (401 on ordinary routes) but is accepted where a route allows it and bypasses permission bits.
- Gate totals: ruff/format/mypy-strict clean; **99 tests pass**. Mutation checks: removing the `sessionVersion` comparison (2 tests fail), the active-status check (1) or the `tokenType` check (1) is detected; restored.

**Defect found and fixed in my own earlier code:** `COOKIE_SECURE` defaulted to `False`, so FastAPI would have issued **non-`Secure` session cookies in production by default**. Legacy makes cookies `Secure` whenever `NODE_ENV=production` unless the variable is exactly `"false"`. Now `Settings.cookie_secure` implements the legacy rule; tested for production/true/false/"0"/development.

**Known gaps / notes:**
- Cookie `Set-Cookie` text for *clearing* differs cosmetically from Next (Starlette also writes an `expires`); to be compared when the login/logout routes are ported and goldens pin headers.
- `UserSessionPayload.email`/`oidcSub` are optional because legacy does not validate them.
- `rememberStreamCredential` (SSE re-validation of the credential on long-lived streams) is **not** ported yet; it belongs with SSE in Phase 6 (B-08).
- Slices 3 (local login, credential links, throttling) and 4 (OIDC) are still open; gate not met.

### 16.2 Phase 4 slice 3 — local login, credential links, throttling (2026-12-14) — verified

**Built:** `app/auth/throttle.py` (+ `app/core/redis.py`), `app/services/local_auth.py`, `app/api/auth.py` with five routes — `POST /api/auth/local/login`, `POST /api/auth/local/accept`, `POST /api/auth/logout`, `GET /api/auth/me`, `GET /api/auth/check-default` — plus `app/core/request.py` (JS-compatible JSON parsing, `trim`, UTF-16 length, zod-4 UUID rule), `app/core/events.py` (account-access event hook; SSE subscribes in Phase 6), `RATE_LIMITED`/429 and `ApiError.headers`.

**Verified (actually run; 206 backend tests pass in 16 s; ruff/format/mypy-strict clean):**
- **Throttle parity measured against the real legacy limiter**, not assumed: legacy Redis keys are `foundry:auth_rl:<action>:<scope>:<addr>:<sha256>` holding a plain integer with a ~60 s TTL — the FastAPI limiter writes the identical layout (asserted against a real Redis), so both backends can share counters in a parallel run. Boundary measured on legacy: exactly **10** `login` and **10** `accept` attempts allowed, the 11th is `429 RATE_LIMITED` with `Retry-After`. (A first probe showed 11 allowed: that was legacy's cold-start artifact — its first request used the in-memory insurance limiter while its Redis client connected — not a semantic difference.)
- `X-Forwarded-For` handling: trusted only for the literal `"true"`; hops 1–16; port stripping; zone ids rejected; IPv6 normalised exactly like WHATWG `new URL()` (checked against Node: `::ffff:1.2.3.4`→`::ffff:102:304`, longest zero-run compression, single zero not compressed). Redis outage ⇒ per-instance insurance limits (not an open door); other backend errors fail open.
- Login: body-shape failures are **401 "Invalid credentials"** (not 422), malformed/empty JSON is 400; same opaque 401 for 11 distinct rejection reasons; **bcrypt always runs** (dummy hash for unknown/ineligible users, a fixed string for policy-violating passwords); success sets a `Secure; HttpOnly; SameSite=lax; Max-Age=3600` cookie and clears the four SSO cookies; the cookie then authenticates `/api/auth/me`.
- Accept: strict body, opaque 400 for every bad link (expired, wrong purpose, stale `sessionVersion`, company switched to OIDC, deleted user, wrong status), password policy (≥8 chars, ≤72 UTF-8 bytes), company row lock, single use, siblings deleted, `sessionVersion` bumped (**old sessions are revoked**), audit row written, `no-store`/`no-referrer`, no session created, event published only after commit; neither token nor password reaches the logs.
- Mutation checks: off-by-one throttle (10 tests fail), no session revocation (2), skipping bcrypt for ineligible users (1), removing both single-use guards (1) are all detected. Removing only the Python-side `usedAt` check is **not** detected by design — the SQL `UPDATE … WHERE usedAt IS NULL` is a second, redundant layer (equivalent mutant).

**Defects found and fixed this slice**
1. `AUTH_TRUST_PROXY` was a permissive bool (`"1"`, `"yes"` would have trusted a spoofable header); now the literal `"true"` only, as in legacy.
2. **Phase 1 harness flaw:** the seeded API key's 4-char display prefix is random per run but was not normalised, so the e2e suite only passed while `.e2e.env` persisted. Fixed (`KEY_PREFIX_RE`), two goldens updated, legacy suite **69/69 on two fresh credential sets**.
3. Test-suite speed: a migrated template database is cloned per test (205 s → 16 s).

**Not done / open:**
- `POST /api/auth/identify` (30/min limiter) and `default-login`, `sync-token`, `callback`, `company-oidc` belong with slice 4 (OIDC) — B-09 stays open for `identify`.
- Local-user *administration* (create/invite/reset/revoke/replace initial admin) lives in `local-user.service.ts` and is ported with the admin/user domain in Phase 5; only login + accept are done here.
- Goldens are not yet run against FastAPI for these routes (that is the Phase 4 gate: auth × route × tenant matrix on both backends); the legacy-vs-FastAPI differential for headers (`Set-Cookie` clearing text) is still to be compared.

### 16.3 Phase 4 slice 4 — OIDC, SSO routes, default auth (2026-12-14) — verified; gate not yet closed

**Built:** `app/auth/oidc.py` (RS*/ES* verification, injectable JWKS provider, `is_oidc_token`), OIDC bearer + `oidc_access_token` cookie in `resolve_auth` (legacy order preserved), `app/services/oidc_login.py`, `app/api/auth_sso.py` with `identify`, `company-oidc`, `callback`, `sync-token`, `default-login`; `pyjwt[crypto]`.

**Security findings in the LEGACY backend (fixed in FastAPI, not yet in legacy — it is being retired, but it is live until cut-over, so treat as open until then):**
| ID | Finding | FastAPI behaviour |
|---|---|---|
| S-1 | `POST /api/auth/callback` is unauthenticated and trusts the body's `oidcSub`/`email`; when a user with that e-mail exists it **overwrites that user's `oidcSub`**. Anyone with a company UUID and *any* account at that company's IdP can re-point a victim to their own subject, then sign in as the victim (account takeover); it also lets anyone create user rows. | Access token is verified (signature, issuer = the company's configured issuer, company matches body) and its `sub` must equal the body `oidcSub`. An existing user is re-linked **only** if its subject is a default-auth placeholder (`default_<email>`); any other mismatch is the opaque 401. |
| S-2 | `default-login` compares a plaintext env password with `===` and has **no throttle** (online guessing unlimited, timing-comparable). | Constant-time compare; shares the `login` limiter (10/min per address+identity). |
| S-3 | `verifyOidcAccessToken` fetches `<iss>/.well-known/jwks.json` for the **attacker-chosen `iss`** before checking it against any company (blind SSRF, plus cache growth per issuer). | Company is resolved from `iss` in the DB first; the JWKS is fetched only for a configured issuer. Test proves no fetch for unknown/metadata-IP issuers. |
| S-4 (hardening) | Tokens without `exp` verify forever; algorithms were whatever the JWKS key allowed. | `exp` and `sub` required; allow-list RS256/384/512, ES256/384/512. |

**Residual risk (open, needs a decision — B-23):** the callback's `email` is still client-supplied (Cognito *access* tokens carry no e-mail claim), so a user with an IdP account can create a user row in that company with an arbitrary e-mail. They cannot take over an existing account any more, but the row can be mislabelled. Closing it needs the frontend to send the ID token (`user.id_token`) so the e-mail can be verified — a UI change.

**Behaviour deltas to be aware of:** callback/sync-token/identify with malformed JSON return 400 "Invalid JSON body" (legacy: 500 or a thrown TypeError); callback now requires an access token (legacy accepted none and only registered the user); `callback`'s 404 message keeps legacy's literal "Company not found not found" (the legacy route passes a full sentence to `notFound()`); candidate companies are sorted with `casefold()` (legacy `localeCompare`) — differs only for accents/punctuation.

**Cookie compatibility defect found and fixed:** Starlette's `set_cookie` **quotes** values containing `:` or `/` (the issuer URL), and the Next middleware that keeps running (`oidc_issuer`, `oidc_client_id`, `oidc_refresh_token`) does not strip quotes, so refresh would have broken after cut-over. Cookies are now written byte-for-byte like Next (`encodeURIComponent` value; `Path; Max-Age; [Secure]; HttpOnly; SameSite=lax`), which also closes the open "logout `Set-Cookie` text differs" item.

**Verified (actually run):**
- Backend: **251 tests pass in 15 s** (45 new in `test_auth_oidc.py`: bearer/cookie auth and fall-through order; 12 opaque-401 rejection cases; no-JWKS-fetch for hostile issuers; callback create/update/idempotent/customised-name/7 rejections/disabled/malformed; takeover refused; default-placeholder re-link; sync-token stale-token & 6 rejections; default-login success/validation/3 bad credentials/throttle/local-company; identify shapes incl. `oidc_multi_match`/`multi_role`/super-admin/throttle 30; company-oidc). ruff, format, strict mypy clean.
- **Mutation checks, all detected:** drop `sub` binding; allow re-link of any subject; accept ID tokens; drop company match; drop default-password check; stop requiring `exp`.
- **Legacy-vs-FastAPI differential on real goldens:** `50-matrix-auth` (19 requests across anon/key/session for callback, check-default, company-oidc, default-login, me, sync-token, logout) **identical** (cookie text included); new `52-identify` (17 steps, recorded on legacy, replayed on FastAPI) **identical**; `10-auth-session` and `30-tenancy-and-auth` differ only on `/api/session`, `/api/projects` and other not-yet-ported routes.
- Legacy e2e suite 71/71 (was 69; +identify golden). CI `backend-quality` now has a Redis service (`FOUNDRY_TEST_REDIS_URL`).

**Not verified / open:**
- **No real IdP.** Tokens in tests are minted by an RSA key the test generates and served by a fake JWKS provider; `RemoteJwks` (PyJWKClient over HTTPS, 5 s timeout, per-issuer cache) is not exercised against a live Cognito/Keycloak. B-10 stays open: needs a fake-IdP container in the e2e stack to run callback/sync-token goldens end to end.
- Super-admin login (`/api/admin/login`) and the `DEFAULT_USER`/`SUPER_ADMIN_*` paths are not in the e2e stack (identify/default-login success paths verified only in pytest).
- `rememberStreamCredential` (SSE credential re-validation after expiry) is Phase 6 (B-08).
- The **Phase 4 gate** (full auth × route × tenant matrix green on both backends) cannot close until the route domains land in Phase 5; what is closed is the auth *mechanism* set: agent keys, user JWT, OIDC bearer/cookie, local login/accept, default login, throttling.
- **Phase 9 note:** `src/middleware.ts` (stays in the frontend; it refreshes the OIDC cookie directly at the IdP with no DB access) imports `lib/cookie-utils`, `lib/token-fingerprint`, `lib/idea-url-redirect`, `lib/logger` — they must survive the cleanup deletion list.

New backlog: **B-23** (verified e-mail on first OIDC login → frontend sends `idToken`); **B-24** (add a fake IdP to e2e; record callback/sync-token goldens); **B-25** (back-port S-1…S-3 to legacy if cut-over is more than a few weeks away — your call).

## 17. Phase 5 — domain ports (running log)

### 17.1 Identity & company admin (2026-12-14) — verified

**Ported:** `GET/DELETE /api/session`, `PATCH /api/users/me/{name,avatar}`, `POST /api/admin/login`, `GET/DELETE /api/admin/session`, `GET/POST /api/admin/companies`, `GET/PATCH/DELETE /api/admin/companies/{uuid}`. Shared helpers: `parse_pagination`, `js_parse_int`, `to_iso` (JS `toISOString`), `has_trusted_origin` (CSRF Origin guard, WHATWG origin rules).

**Legacy defects found (fixed in FastAPI; live in legacy until cut-over):**
| ID | Finding | FastAPI |
|---|---|---|
| **S-5** | `POST /api/admin/login` (Super Admin password) has **no throttle** — unlimited online guessing of the highest-privilege credential. | Shares the `login` limiter (10/min per address+identity). |
| **S-6** | `deleteCompany` removes rows from **12 tables only**. 18 tenant tables (AgentInstance, AgentSession, AgentTeam, DaemonConnection/Execution/Session/DirectoryRequest, ElaborationRound, Mention, Notification, NotificationPreference, Project{AgentCwdPreference,AgentTeam,Group,GroupMember,Member,Visit}, ReferenceArtifact) and all 7 child tables are **left in the database** after a tenant is "deleted" — a data-erasure gap (DPDP Act 2023: erasure on request/withdrawal). No FKs, so nothing cascades. | Erasure is derived from the schema: every table with `companyUuid` + child tables through their parents. A test fails if a table is added that is in neither group, and another populates **every table** with one row per tenant and proves exactly the deleted tenant's rows disappear. |
| S-7 (minor) | bcryptjs silently truncates passwords at 72 bytes; python-bcrypt raises. | Truncated identically so an existing admin hash keeps working. |

**Action for you (S-6):** any tenant deleted through the legacy app already left orphaned rows. A one-off reconciliation (find rows whose `companyUuid` has no `Company`) should be run against production before cut-over and, if rows exist, a decision made on purging them. I have not touched any real data.

**Behaviour deltas:** inputs legacy crashed on with 500 (non-string company name, non-array `emailDomains`, NaN pagination) answer 422 / defaults; company list adds a stable `id DESC` tie-break; `Content` of every success body is otherwise identical.

**Verified (actually run):** 294 backend tests pass (43 new: identity 28, companies 15), ruff/mypy-strict clean. Mutations all detected: erase limited to legacy table list; skip child tables; unfiltered Company delete; remove Super Admin gate. Differential: `50-matrix-session` and `50-matrix-users` goldens now **pass fully** on FastAPI; `50-matrix-admin` differs only on the two not-yet-ported routes (`initial-admin`, `companies/local`).

**Not verified:** goldens only exercise anon / agent-key / user-cookie modes, so every **Super Admin success path** (create/list/patch/delete companies, admin login success) is verified by pytest only, not differentially against legacy. Closing that needs `SUPER_ADMIN_*` in the e2e stack (B-10) and a super-admin auth mode in the harness.

**Next in this domain:** local-user administration — `POST /api/admin/companies/local` (bootstrap), `GET/POST …/{uuid}/initial-admin`, `GET/POST /api/workspace/users`, `…/{uuid}`, `…/{uuid}/credentials` (create/invite/reset/revoke, last-admin guard, credential links, audit trail). Security-critical; will get mutation tests on the last-admin guard and token issuance.

### 17.2 Local-user administration (2026-12-14) — verified

**Ported:** `GET/POST /api/workspace/users`, `PATCH/DELETE /api/workspace/users/{uuid}`, `POST /api/workspace/users/{uuid}/credentials`, `POST /api/admin/companies/local` (bootstrap), `GET/POST /api/admin/companies/{uuid}/initial-admin` (reinvite / revoke / replace). Code: `backend/app/services/local_users.py`, `api/workspace_users.py`, `api/admin_local_companies.py`; helpers `js_number` / `is_safe_integer` in `core/request.py`.

**Security properties kept (each pinned by a test and a mutation):** company row lock around every mutation; acting user re-verified inside the lock (active, local, password set, Workspace Admin); last effective Workspace Admin can never be demoted / disabled / removed (also guards a pending initial admin); credential links are 32 random bytes, only the SHA-256 is stored, 24 h TTL, issuing one deletes every older link; every edit bumps `sessionVersion` (revokes live sessions) and writes a `LocalUserAudit` row; removal tombstones the row and releases username/e-mail; account-access events fire only after commit; `Referrer-Policy: no-referrer` + `Cache-Control: no-store` on every response that can carry a link.

**Legacy quirks reproduced on purpose (golden-pinned):** zod 4 makes `z.unknown()` keys *required* — a body without `username`/`email` is "Invalid account input", whereas `null` passes the shape and fails normalisation with "Username is required"; validation (400) runs *before* the admin check (403), so an agent with a bad body sees 400; `GET …/initial-admin` on an unknown or non-local company is **403** "Active local Workspace Admin required" (not 404); editing yourself bumps your own `sessionVersion` and signs you out; `URLSearchParams.get` semantics for `page`/`pageSize` (first value, `Number()` parsing incl. `""`→0, hex).

**Found while porting:**
| ID | Finding | Action |
|---|---|---|
| **S-8** (privacy, open decision) | `removeLocalUser` / initial-admin revoke tombstone the row but **keep `User.email` and `User.name`** (only `username`, `localEmail`, `passwordHash` are cleared). A "removed" person's e-mail and name therefore stay in the database indefinitely. | Kept for parity (history/ownership attribution may need a name). **Your call:** anonymise both on removal (recommended: `name`→`"Removed user"`, `email`→`NULL`) or document the retention basis for DPDP. |
| B-26 | Existing `js_parse_int` used a Unicode-aware `\d`, so `"٣"` parsed as 3 (JS: NaN). | Fixed (`re.ASCII`); same rule applied to the new `js_number`. |

**Verified (actually run):** backend 346 tests pass (52 new), ruff + mypy-strict clean. 10 mutations all detected: last-admin guard removed; old links survive re-issue; edit does not bump `sessionVersion`; admin role unchecked; cross-tenant target lookup; token stored in plaintext; removal keeps the password hash; "accepted" marker ignored; credential state check removed; remove skips the guard. Differential: new scenario `54-local-users` (51 steps, recorded on legacy, replays identically on FastAPI **and** is deterministic); `50-matrix-admin`, `50-matrix-workspace`, `50-matrix-users`, `50-matrix-session`, `50-matrix-auth`, `52-identify` now all pass on FastAPI (admin matrix previously differed on `initial-admin` / `companies/local`). Legacy suite 73/73. The harness normaliser now masks 43-char `token=` link values.

**Not verified:** Super Admin success paths of bootstrap / initial-admin (e2e stack has no `SUPER_ADMIN_*`; adding it needs a harness `admin` auth mode and re-checking the admin-login goldens) — pytest only; no real browser flow through `/login/local/accept` (UI integration is Phase 7). The 30 remaining golden failures are all domains not yet ported.

**Next:** project / access domain (projects, project-groups, visits, access checks), then ideas/elaboration per §17 order.

### 17.3 Project access engine (2026-12-14) — verified (engine only; project routes not yet ported)

The project domain is ~4,000 lines of services + 30 route files, so it is sliced: **(a) access engine ← done**, (b) projects CRUD + visits, (c) groups + group members, (d) project members + previews + agent-cwd, then the project-scoped sub-routes with their own domains (ideas, proposals, tasks, documents…).

**Ported:** `backend/app/services/project_access.py` = `project-access.service.ts` + `project-group-access.service.ts` + `project-group-implicit-admin.service.ts`: access levels, public editor floor, group inheritance, "no-Admin" fallback to the company's first user (applies to public projects too; ignores user status — legacy parity), agents via their owner, `AccessScope` per-request memo (+ `invalidate`), `require_project_access / require_project_operation / require_entity_access / require_proposal_inputs_access`, SQL list filters (`accessible_project_clause`, `accessible_group_clause`), third-party checks (`can_actor_access_project`), notification fan-out filter (`filter_recipients_by_project_access`), `private_project_member_uuids`, group access/operations. Hidden == nonexistent (404, entity-labelled message); insufficient level is 403.
**Deliberately deferred (consumers not ported):** `redactLineageByAccess`, `filterExecutionViewsByAccess`.

**Verified (run):** 31 new tests; full backend suite green; ruff + mypy-strict clean. The world has 9 projects × 7 actors covering every branch (public/private, group/no group, dangling group, local vs group role, implicit admins, ownerless agent, other tenant). Besides pinned expectations there are **consistency properties** tying independent implementations together: per-project resolver == SQL list filter == member listing == recipient filter; group discovery SQL == per-group hidden/visible. 12 mutations all detected: private none→viewer; group role ignored; implicit group admin even when an Admin exists; tenant filter dropped; agent uses its own uuid; list filter without group branch; private manage needs only editor; level check skipped; dangling group treated as live; recipient filter skipped for private; hidden private group exposed; comment-on-comment resolving.
**Not verified:** no HTTP surface yet, so no golden comparison for this slice (the access engine is exercised by goldens as soon as projects / ideas routes land); behaviour under concurrent membership edits (needs the row-locking mutation services).

### 17.4 Shared services found as prerequisites of the project routes (2026-12-14) — verified

**Finding (plan change):** `POST /api/projects` is not a thin route. Creating a project also (a) takes group locks (`project-group-mutation`), (b) records a `created` Activity in the same transaction and, after commit, emits an `activity` and a realtime `change` event, and (c) goes through `project-agent-cwd.service` (902 lines; daemon validation requests). Deleting needs `idea.service.detachIdeaLineageForProjects`. So the project routes cannot land before these shared pieces. Revised order of sub-slices inside Phase 5: **(1) shared foundations ← this entry**, (2) group mutation locks + group CRUD/members, (3) agent-cwd service, (4) projects CRUD + visits + project members/previews, (5) project-scoped domains.
**Ported now:** `app/core/event_bus.py` (in-process `emit/on`, `emit_change`, `emit_project_access_changed`; Redis fan-out, presence throttling, control events and SSE stay in Phase 6) and `app/services/activity.py` (`create_activity_in_tx` + publish-after-commit, `create_activity`; legacy `value || undefined` semantics; `start_development` explicitly refused until the research-eligibility lock is ported). **Delta:** a throwing listener is logged and swallowed instead of breaking the emitting request (a committed change must never be undone by a broadcast bug).
**Verified:** 5 new tests (bus order/unsubscribe/error isolation, publish only after commit and nothing on rollback, falsy-to-NULL, start_development guard); backend 382 passed; ruff + mypy-strict clean. **Not verified:** no HTTP surface, no goldens for this slice.

### 17.5 Project groups (Phase 5, sub-slice 2)

Ported: group CRUD, members, access preview, dashboard, project move (service only; route comes with projects), plus
`project_access_preview`, `project_group_mutation` (locks, audit, publish, materialise grants), `project_group_preview`
and `project_cascade`.

- **Finding:** the DB has no foreign keys, so Prisma-emulated cascades must be hand-written. `project_cascade.py`
  covers Project -> Idea/Document/Task/Proposal/Activity/ProjectMember/ProjectAgentTeam/ProjectAgentCwdPreference and
  Task -> TaskDependency/AcceptanceCriterion/SessionTaskCheckin, plus idea-lineage detach. The projects slice reuses it.
- **Parity kept:** member add/update responses include the row's serial `id` (legacy leaks it). Remove after cut-over (S-9).
- **Deliberate diff (B-27):** legacy returns 500 for a non-string group `name`/`description`; FastAPI returns 422. Not in goldens.
- Confirmation tokens are opaque and backend-local: a preview taken on legacy is rejected here (409, re-preview).
  Normaliser now masks 64-hex tokens and row serial ids; `50-matrix-projects` re-recorded on legacy for that.
- **Verified:** 17 unit tests, 15/17 mutations caught (2 not catchable: redundant list filter; in-lock re-check needs a
  true concurrency test). Goldens `50-matrix-project-groups` and new `55-project-groups` (57 steps) pass on FastAPI.
- **Not verified:** concurrent membership edits; move/dashboard with real projects via HTTP (needs projects routes).

### 17.6 Phase 5 — projects core (CRUD, members, visibility, group move)

- Ported: `GET/POST /api/projects`, `GET/PATCH/DELETE /api/projects/{uuid}`, `GET …/access-preview`, `PATCH …/group`, `GET/POST …/members`, `PATCH/DELETE …/members/{user}`.
- Services: `projects.py`, `project_members.py`, `project_visibility_preview.py` (group-then-project row locks, in-lock re-checks, activity written in the same transaction, events published after commit).
- Deliberate difference: `POST /api/projects` with a non-empty valid `agentCwds` returns 501 until the agent-cwd service is ported.
- Verification: 11 unit tests, 15 of 17 mutants caught (2 equivalent/unreachable), new golden `56-projects` (68 steps, session + agent actors) replays identically on FastAPI. `50-matrix-projects` differs only on routes not yet ported (activity, agent-cwds, agent-cwd-options, available, documents, ideas, proposals, resource-graph, stats, tasks, team).
- Next: agent-cwd service, then project-scoped domains.

### 17.7 Phase 5 — project activity + stats; agent-cwd re-sequenced

- Ported: `GET /api/projects/{uuid}/activity` (paginated, newest first, avatarSeed for user actors only) and `GET …/stats` (status buckets + 5 most recent activities with resolved actor names). New services: `actor_identity.py` (batchResolveActorIdentities), `project_activity.py`.
- Re-sequencing: `project-agent-cwd.service` depends on daemon connections and directory requests (`daemon-connection.service`, SSE control events), so agent-cwd, agent-cwds and agent-cwd-options move into the Phase 6 daemon slice, together with the `agentCwds` 501 guard on project create.
- B-28 (legacy bug, deliberate fix): `parsePagination` yields NaN for a non-numeric `page`, which Prisma rejects, so every list route returns 500. The port falls back to page 1.
- Tie-break: the activity list adds `id desc` after `createdAt desc` (legacy leaves ties unordered).
- Verification: 4 unit tests (full suite 414 passed, ruff and mypy strict clean); golden `57-project-activity` (22 steps incl. anon, agent, cross-company, paging) replays identically with `56-projects`. No mutation run for this slice.

### 17.8 Phase 5 — shared actor/assignee helpers (foundation for ideas, tasks, proposals, documents)

- `actor_identity.py` now also ports `formatCreatedBy`, `resolveAssignmentActor`, `formatAssigneeComplete` (incl. pinned `agent_instance` info), `resolveAssigneeAgentUuid`, `isAssignmentOwnedByActor` and `buildAssigneeMatch` (as one SQLAlchemy OR clause usable on Idea or Task).
- Payload parity rule: only `user` identities carry `avatarSeed` (possibly null); agents, instances and super-admin do not.
- Verification: 5 unit tests; full suite 419 passed; ruff and mypy strict clean. Six mutants run: 4 caught, 2 equivalent (`type == "user"` early return is redundant with the following `in ("agent", None)` guard; `bool(owner) and …` cannot differ because assignee uuid is never None there).
- Next: ideas (CRUD + lineage → derived status/list/tracker → claim/assign/release → move/preview), each as its own slice with a golden scenario. Prerequisites still to port: mention service, document/proposal read models needed by `reports` and derived status, `idea-task-context.service`.

### 17.9 Phase 5 — ideas part 1 (write paths)

- Ported: `POST /api/projects/{uuid}/ideas`, `PATCH /api/ideas/{uuid}`, `DELETE /api/ideas/{uuid}`, `PATCH /api/ideas/{uuid}/parent` (`services/ideas.py`, `api/ideas.py`). Status rules (3-state model, legacy values normalised), lineage cycle/same-project guards, `edited`/`reparented` activity, weak-lineage delete (children orphaned, linked Quick Tasks unlinked) all match legacy.
- Deliberate differences: non-string `title`/`content`/`parentUuid`/`status` and non-boolean `isContainer` return 422 (legacy threw a TypeError or a Prisma validation error, i.e. 500) — B-29. A content edit that adds a brand-new @mention returns 501 before writing anything until the mention service is ported.
- Routing note for Phase 8: these paths are only partly ported (for example `GET /api/ideas/{uuid}` and `GET /api/projects/{uuid}/ideas` are not), so the strangler router must route by method and path, not by path prefix.
- Verification: 8 unit tests (full suite 427 passed, ruff and mypy strict clean); 12 mutants, all caught after two tests were strengthened (self-skip in descendant walk, strict `updatedAt` bump on an empty update); golden `58-ideas-write` (56 steps: user and agent actors, anon, cross-company, validation, cycle, delete) replays identically on FastAPI along with the earlier project and group goldens (10 passed).
- Next: ideas part 2 — list, detail and tracker, which need derived status (`idea-task-context`, task and proposal reads, reports).

### 17.10 Phase 5 — ideas part 2 (read paths: list, detail, tracker)

- Ported: `GET /api/projects/{uuid}/ideas` (status filter, `reportCount`, `childCount`), `GET /api/projects/{uuid}/ideas/tracker`, `GET /api/ideas/{uuid}` (parent, children with derived status, transitive `descendantUuids`, completion reports from approved/closed proposals). New: `idea_task_context.py` (two-query loader: latest approved proposal tasks ∪ linked Quick Tasks, project-scoped proposal inputs) and `idea_status.py` (derived status + badge, container rollup leaves-first with deterministic cycle handling, tracker board).
- Deliberate differences: ideas with equal `createdAt` are ordered by `id desc` as a tie-break (legacy unordered). The `assignedToMe` list filter is not exposed here (the REST route never passes it); `assignee_match` is ready for the assignments slice.
- Verification: 27 unit tests (full suite 454 passed, ruff and mypy strict clean); 19 mutants run, 15 caught, 4 survivors judged equivalent or unreachable (one real gap, the cross-project proposal guard, was closed with a new test); golden `59-ideas-read` (43 steps incl. seed project, agent, anon, private project, cross-company, delete re-roll-up) replays identically on FastAPI with the earlier goldens (12 passed).
- Limit: scenarios can only call routes already ported, so proposal/task/report-driven derived statuses are covered by service-level tests, not by a golden. A golden for them lands once proposals and tasks are ported (re-record 59 then).
- Next: ideas part 3 (claim / assign / release; needs task.service assignee access checks and agent-instance resolution), part 4 (move + preview), then elaboration and mentions.

### 17.11 Phase 5 — ideas part 3 (claim, release) and assignee eligibility

- Ported: `POST /api/ideas/{uuid}/claim` (agent self-claim, user self-claim, user assigns to an agent holding `idea:write`, optional durable `instanceUuid` pin) and `POST /api/ideas/{uuid}/release`. New `assignee_access.py` (`assertAssigneeProjectAccess`, `resolveLiveAssignee`): the ASSIGNEE needs editor access; users must be active and not removed even on public projects; agents resolve through their owner; `agent_instance` through its agent.
- Observed legacy rule, now pinned by golden 60: an agent may release an idea held by its OWNER (owner-as-assignee arm).
- Deliberate difference B-30: claiming an already-elaborated idea returned 500 (unhandled plain `Error`); it now returns 400 "Cannot claim an elaborated Idea". Wrong-typed `agentUuid` / `instanceUuid` return 422 (legacy 500).
- Not ported: `assignIdea` (reassign) — it has no REST route; it comes with the MCP tools in Phase 6.
- Verification: 7 new unit tests (full suite green, ruff and mypy strict clean); 15 mutants run, 13 caught, 2 survivors judged defence-in-depth (company filter on instance lookup is also enforced by the later agent lookup; dangling-instance guard is redundant with `can_actor_access_project` rejecting an `agent_instance` actor); golden `60-ideas-claim` (34 steps: user, agent, anon, cross-company, 409 double claim, release rules, elaborated release) replays identically on FastAPI with the earlier goldens.
- Not exercised by a golden: instance pins that resolve (needs daemon-created `AgentInstance` rows, Phase 6) and claiming an elaborated idea (the legacy 500 differs on purpose).
- Next: ideas part 4 (move + move preview, with the cascade across proposals, documents, tasks and activities).

### 17.12 Ideas part 4 — move + move preview (done)

- `PATCH /api/ideas/{uuid}/move`, `GET /api/ideas/{uuid}/move/preview` (`app/api/ideas.py`, `app/services/idea_move.py`).
- Cascade: idea subtree, proposals (same source project, `inputType=idea`, citing a moved idea via jsonb `@>`), their documents and tasks, Quick Tasks linked to a moved idea, and Activity rows for all of them. The moved root is detached from its parent. A `moved` activity is written on the target project in the same transaction.
- Every live assignee (ideas + tasks) must have Editor on the target, otherwise 403 with `details.blockedAssignees`; nothing is written. Dangling assignees are skipped.
- **B-31 (deliberate):** non-string `targetProjectUuid` on move returns 422 (legacy 500).
- `descendantUuids` order stays storage order like legacy (golden 59 pins it); the move treats descendants as a set.
- Verified: 5 unit tests, golden `61-ideas-move` replayed on FastAPI with goldens 55–60 (16 passed), 466 tests, ruff and mypy strict clean.
- Not covered: blocked-assignee path over HTTP (seed has one human; covered at service level only); no mutation pass this slice.

### 17.13 Elaboration (done, with two gaps)

- **Finding:** legacy has **no REST route** for elaboration; the UI calls Next.js server actions (`elaboration-actions.ts`) and agents call MCP tools. There are 23 `"use server"` files in `src/`; every service ported for them needs a new REST route (Phase 7 replaces the actions) and, where agents use it, an MCP tool (Phase 6). New routes have no legacy golden; they are covered by service and route-wiring tests instead.
- `app/services/elaboration.py`: `start_elaboration`, `answer_elaboration`, `resolve_elaboration`, `skip_elaboration`, `get_elaboration`, `validate_questions_format`, formatters. New routes in `app/api/ideas.py`: `GET /ideas/{uuid}/elaboration` (viewer), `POST .../elaboration/answers` (editor), `POST .../elaboration/skip` (editor). Start and resolve are service-only (MCP tools, Phase 6).
- **B-32 (deliberate):** answers are validated and saved in one transaction; legacy saved them one by one, so a bad later answer left the earlier ones stored.
- **Gap 1:** `verifyElaboration` (human "Verify Elaborate") needs the stage-advance framework, which resolves the agent cwd target (Phase 6 daemon slice). Ported together with it.
- **Gap 2:** the agent-team product delegate may start a round in legacy; teams are not ported, so only the assignee can.
- **Legacy quirk kept:** the UI skip action passes the caller as a plain user, so it only succeeds when that user is the idea's assignee (no `idea:admin` flag). Agents with `idea:admin` act as gateway.
- Verified: 11 tests (477 total), ruff and mypy strict clean.

### 17.14 Re-sequencing finding + Documents (done)

- **Mention service cannot be completed before the wake pipeline.** `createMentions` calls `notification.service` (963 lines) -> `notification-turn` (1253) -> `daemon-connection` / `project-agent-cwd` (~1900). Porting only the Mention rows would silently drop notifications and wake turns, so idea edits that add a new @mention keep returning 501 until the Phase 6 wake slice. Mention, notification, stage-advance, project-agent-cwd and the daemon services are one cluster, now scheduled together in Phase 6.
- Services with no wake dependency, ported first: documents (this slice), then proposals, agents/keys/teams, tasks (guarded like ideas), resource-graph, search, sessions, visits.
- **Documents:** `GET/POST /api/projects/{uuid}/documents`, `GET/PATCH/DELETE /api/documents/{uuid}` (`app/api/documents.py`, `app/services/documents.py`). `createdBy` uses the unscoped legacy formatter (`format_created_by_unscoped`: no company filter, no avatarSeed). Report documents emit document/idea change events and a `report_created` activity, best effort. `create_document_from_proposal` lands with proposals.
- Golden `62-documents` (36 steps) replayed on FastAPI with goldens 55-61 (18 passed).
- Deviation: wrong-typed body fields -> 422 where legacy threw a 500 (B-29).

### 17.15 Proposals part 1 — reads, validation, create (done)

- `GET/POST /api/projects/{uuid}/proposals`, `GET /api/proposals/{uuid}`, `GET .../proposals/summary`, `GET .../proposals/{proposalUuid}/validate` (`app/api/proposals.py`, `app/services/proposals.py`). Service-only (UI/MCP): `get_proposals_by_idea_uuid`, `get_proposal_section`, `check_ideas_availability`, `check_ideas_assignee`.
- Validation ports every rule (E1-E5, E-AC, E-DEP-*, W1/W2/W4/W5, W-IMPL, I-KIND, I1, I2) with JS template rendering for missing titles; `findDependencyCycles` is a deterministic DFS.
- `createdBy` / `review` use the company-scoped identity formatters (`format_review` added to `actor_identity`).
- **B-33 (deliberate):** a container idea as input is a 400 (legacy threw a plain Error, so a 500).
- Gap kept from legacy-parity list: agent-team product delegate is not an accepted assignee in `check_ideas_assignee` (teams not ported).
- Still to port: draft add/update/remove, update content, submit, delete, approve / revoke / reject / close (materialization of documents and tasks, needs the task slice's `create_tasks_from_proposal`).
- Golden `63-proposals-read` (35 steps) replayed on FastAPI; 7 new tests.

### 17.16 Proposals part 2 — lifecycle and draft editing (done)

- Service (`app/services/proposals.py`): `update_proposal_content`, `submit_proposal` (runs the full validation, failure is a 400 listing `[level] message` lines), `reject_proposal`, `close_proposal`, `delete_proposal`, and draft add / update / remove for documents and tasks. Draft edits run under `SELECT ... FOR UPDATE` on a draft proposal so concurrent whole-column JSON writes cannot lose each other (legacy #555). Task-draft acceptance criteria follow the shared rule: at least one non-blank item, normalised, never clearable.
- REST (legacy routes that exist): `POST /api/proposals/{uuid}/reject`, `POST /api/proposals/{uuid}/close`. Reject records the `rejected_to_draft` activity. Delete, submit, content update and draft edits have **no legacy REST route** (server actions / MCP): service-only until Phase 6/7.
- Draft ops: an empty list after removal is stored as JSON null (as Prisma's JsonNull did); removing a task draft also strips it from the other drafts' `dependsOnDraftUuids`.
- Not ported: approve / revoke (materialization, needs the task slice), the team "submitted" activity, product-delegate arm.
- Verification: 13 proposal tests incl. an HTTP wiring test (auth overridden) for reject/close success paths. Goldens: `64-proposals-review-guards` (refusal paths only: the seed has no pending proposal and legacy has no REST route to submit one) plus 63 and earlier, 22 passed.

### 17.17 Tasks parts 1–2 — reads, create / update / delete (done)

- Service (`app/services/tasks.py`): batch formatting (assignee, creator, dependsOn / dependedBy, criteria with acceptance status, comment counts), `list_tasks`, `get_task`, `get_project_task_dependencies`, `create_task`, `update_task`, `delete_task`, `check_dependencies_resolved` (blockers with assignee and open session check-in), `assert_valid_task_idea_link`, status-transition table, `compute_acceptance_status`.
- REST: `GET/POST /api/projects/{uuid}/tasks`, `GET /api/projects/{uuid}/tasks/dependencies`, `GET/PATCH/DELETE /api/tasks/{uuid}`.
- Legacy quirks kept on purpose: create / update return the row **without** the dependency and criteria includes (empty arrays, `acceptanceStatus: not_started`, `commentCount: 0`); `storyPoints` of `0` is stored as null on create; the forced status change activity value is a JSON **string**; a dependency-blocked start is a 409 with `blocked` / `blockers` outside the standard envelope. A Double column holding `3.0` serialises as `3` (new `json_number`), as JS does.
- Execution history: status changes into or out of `in_progress/to_verify/done`, and deletes of executed tasks, run under the project row lock, write `execution_started` on the task and on every input Idea; leaving `to_verify` (other than to `done`) resets all criteria.
- B-34 (deliberate): wrong-typed body fields (title, description, priority, storyPoints, status) are 422 where legacy threw a 500.
- Gap: a description edit that adds a new @mention returns 501 until the mention / notification cluster (Phase 6) is ported. Not ported yet: claim / release (+ `/sessions`), dependency add / remove, acceptance-criteria routes, `create_tasks_from_proposal`.
- Verification: 10 task tests; golden `65-tasks` (56 steps incl. the full status lifecycle, agent refusals, execution activity and delete) replayed on FastAPI; full suite 500 passed, ruff and mypy clean, 25 goldens pass (the MCP golden `60-mcp-calls` is expected to fail until MCP is ported).

### 17.18 Tasks parts 3–4 — dependencies, claim, release (done)

- REST: `POST/GET /api/tasks/{uuid}/dependencies`, `DELETE /api/tasks/{uuid}/dependencies/{dependsOnUuid}`, `POST /api/tasks/{uuid}/claim`, `POST /api/tasks/{uuid}/release`. Service: `add_task_dependency` (same-project, cycle check over all edges like legacy, 409 on cycle), `remove_task_dependency` (missing edge is a no-op), `get_task_dependencies`, `claim_task` (atomic `UPDATE … WHERE status IN (open, assigned)`, optional agent-instance pin, assignee project-access check), `release_task`.
- Kept from legacy: claim with no provenance leaves the previous `assignedBy*` untouched; claim/release/create/update all return the bare task shape; a hidden dependency target is the same 400 as a missing one.
- B-35 (deliberate): a task depending on itself is a 400 (legacy: unmapped plain Error, 500). Pytest-covered, left out of the golden.
- Not ported: `GET /api/tasks/{uuid}/sessions` (needs the session service), acceptance-criteria functions/routes, unblocked-tasks, `create_tasks_from_proposal`.
- Verification: 12 task tests; golden `66-tasks-deps-claim` (blocked start 409, forced start by a user, agent force refused, claim / reassign / pin / release) replayed on FastAPI with every ported golden: 26 passed.

### 17.19 Proposal approve / revoke (done)

- Service (`app/services/proposals.py`, part 3): `approve_proposal` flips the status and, in the same transaction, creates the documents, tasks, dependency edges (unknown draft uuids skipped) and normalized acceptance criteria, returning the proposal plus `materializedTasks` / `materializedDocuments`; `revoke_proposal` closes the materialized tasks, deletes their check-ins, deletes the documents and their comments, drops edges from *other* tasks (internal edges stay for history) and returns the draft status with the review note.
- REST: `POST /api/proposals/{uuid}/approve` (perm `proposal:admin`, pending only, writes the `approved` activity) and `POST /api/proposals/{uuid}/revoke` (perm `proposal:write`, approved only, writes `revoked` with task/document counts).
- B-36 (deliberate): a task draft whose criteria are all blank is a 400 at approve (legacy: plain Error, 500); nothing is written.
- No golden: the seed has no pending proposal and legacy has no REST route to submit one (same limit as §17.16). Pinned by 3 pytest tests (service round trip, blank-criteria refusal, HTTP wiring with overridden auth). 505 tests pass; the 26 ported goldens still replay green.
- Remaining Phase 5 proposal/task gaps: `create_tasks_from_proposal` is unused by legacy approve (skipped), acceptance-criteria routes and `/tasks/{uuid}/sessions`, unblocked-tasks.

### 17.20 Task acceptance criteria (service-only, done)

- Legacy has **no REST route** for acceptance criteria (MCP tools and server actions only), so `app/services/tasks.py` gains the service half for Phase 6/7 to call: `create_acceptance_criteria`, `replace_acceptance_criteria` (atomic, needs ≥1 non-blank item, discards prior marks), `mark_acceptance_criteria` (admin / user marks), `report_criteria_self_check` (dev marks), `reset_acceptance_criterion` (clears only the admin mark), `get_acceptance_status`, `check_acceptance_criteria_gate` (to_verify → done; no criteria = allowed).
- Marks pre-validate every criterion uuid before any write (all-or-nothing). Legacy plain Errors map to 404 (task / criterion missing) and 400 (foreign criterion, no non-blank criterion).
- Verification: 1 service test walking the whole life cycle; 506 tests pass, ruff and mypy clean. The gate is not wired into `PATCH /api/tasks/{uuid}` because legacy's REST route does not call it either.
- Task service is now complete except `GET /api/tasks/{uuid}/sessions` (session service), `get_unblocked_tasks` and the @mention path (Phase 6).

### 17.21 Comments (done)

- REST: `GET /api/comments?targetType=&targetUuid=` and `POST /api/comments`. Offset mode (`page` / `pageSize`, newest first) returns the usual paginated envelope; cursor mode is opt-in by the presence of `cursor` or `limit` (limit 1..100, default 10) and returns `{comments, total, nextCursor, hasMore}` with `Cache-Control: no-store` and `author.owner` for agent authors. A cursor that is not a comment of the target degrades to the newest page.
- No agent permission gate on either method (legacy has none): project access to the target (viewer to read, editor to write) is the only check; hidden targets read as 404.
- Service-only: `delete_comment` (author, or owner of an agent author; every refusal is the same 400 so nothing leaks) with its Mention rows. Legacy reaches it through a server action.
- Gap: a new comment containing an @mention is a 501 until the mention / notification cluster (Phase 6) lands; no `mentioned` activity or review-request dispatch.
- Verification: 3 service tests; golden `67-comments` (29 steps) replayed with 27 other goldens: 28 passed.

### 17.22 Agents and API keys (done)

- REST (users only, 403 for agents): `GET/POST /api/agents`, `GET/PATCH/DELETE /api/agents/{uuid}`, `GET/POST /api/api-keys`, `DELETE /api/api-keys/{uuid}`. Effective permissions come from `compute_effective_permissions`; the list's `apiKeyCount` counts revoked keys too (legacy); a role / permission change publishes `account_access_changed`.
- Delete: in one transaction, tasks in `assigned` / `in_progress` and ideas assigned to the agent or any of its instances are released (ideas whose derived status is `done` and tasks in `to_verify` / `done` / `closed` keep their assignee for history; a non-elaborated idea also returns to `open` with elaboration cleared; each release writes a `released` activity), then the agent and everything that cascades from it are removed by hand (keys, instances, sessions + check-ins, team membership, daemon connections / executions / sessions / turns / directory requests, cwd preferences). Writes re-check the assignee so a concurrent claim is left alone.
- Secrets: the plaintext key is returned once at creation and never stored or logged (SHA-256 hash + display prefix only).
- B-37 (deliberate): `expiresAt` must be ISO-8601 (or epoch ms); odd free-form strings JS tolerates are a 422. B-29 again for wrong-typed fields.
- Harness: the normalizer now masks generated key display prefixes (`fnd_xxxx...yyyy`) and accepts `-` inside keys, which random base64url keys contain.
- Not ported: `GET /api/agents/{uuid}/sessions` (session service), agent instances routes, agent teams, agent-connections.
- Verification: 2 service tests (release + cascade, hash-only storage); golden `68-agents-keys` (53 steps) replayed with all ported goldens: 30 passed; `50-matrix-api-keys` passes; 511 tests pass.

### 17.23 Agent teams (Phase 5)

Ported: `GET/POST /api/agent-teams`, `GET /api/agent-teams/candidates`, `POST /api/agent-teams/presets`,
`GET/PATCH/DELETE /api/agent-teams/{uuid}` (`app/services/agent_teams.py`, `agent_team_presets.py`,
`app/api/agent_teams.py`). Users only (agents get 403). Teams are owner-scoped: a team only sees agents its owner owns.

Parity kept on purpose: an unparseable JSON body is **422** `VALIDATION_ERROR "Invalid JSON body"` on these routes (legacy
quirk, not the usual 400); PATCH checks the team exists (404) before it reads the body; deleting a team freezes every
`ProjectAgentTeam` that used it (`templateUuid` null, snapshot = roster + overrides, `revision + 1`).

Differences (accepted):
- **B-38** zod issue objects in `error.details` for body validation failures (`code`, `origin`, `minimum`, ...) are replaced
  by `[{path, message}]`; status, code and top-level message match. Golden `69-agent-teams` omits the six steps that
  assert those details; pytest covers their 422s.
- Serializable-transaction retry replaced by a row lock on the team for PATCH/DELETE. Concurrent creation of members
  for one owner is not serialised (`shortcut:` upgrade if duplicate bindings are ever seen; the unique index on
  `(teamUuid, role, agentUuid)` still prevents duplicate rows).
- Legacy member order for same-role members is by random agent UUID (so golden uses a preset with one member per role).

Deferred: `GET /api/agent-connections` (needs the daemon-connection service, Phase 6); `/projects/{uuid}/team*` (needs
`enrichAgentLiveness` from the mention service, Phase 6).

Verified: 513 tests, ruff, mypy strict; golden `69-agent-teams` replays on FastAPI (twice, incl. determinism).

### 17.24 Project read views (Phase 5)

Ported: `GET /api/projects/{uuid}/available` (`services/assignment.py`) and `GET /api/projects/{uuid}/resource-graph`
(`services/resource_graph.py`), both in `app/api/project_views.py`. Agents need `project:read` / `task:read`; `available`
shows agents ideas only with `idea:write` and tasks only with `task:write`. Golden `70-project-views` (session + API key,
empty project, 404, 401) replays on FastAPI; 513 tests, ruff, mypy strict clean.

Notes: the graph reads rows in insertion order (`id`) because legacy has no `ORDER BY`; if a golden ever shows node
reordering after updates, that is the cause. `getMyAssignments` (`/api/me/assignments`) is still pending (needs the tracker
service). Agent-cwd routes (`/projects/{uuid}/agent-cwds`, `/projects/agent-cwd-options`) are deferred with the daemon
cluster (Phase 6) because they use the directory-request machinery.

### 17.25 Project visits and my assignments (Phase 5)

Ported: `GET/DELETE /api/project-visits`, `PUT/DELETE /api/project-visits/pin`, `POST /api/project-visits/visit`
(`services/project_visits.py`, `api/project_visits.py`; users only; writes skip projects the user cannot see; pin is
idempotent; forget never deletes a pinned row) and `GET /api/me/assignments` (`services/idea_tracker.py`,
`services/assignment.py`; users and agents; agents also match their owner and their instances; optional comma-separated
`projectUuids`). Goldens `71-project-visits`, `72-me-assignments` replay on FastAPI. New accepted difference: a
non-object body or non-string `projectUuid` on the visits routes is 422 where legacy crashed with 500 (B-29 family).

Harness: `e2e/harness/normalize.py` now normalizes dict keys as well as values (trackers are keyed by project uuid, so
goldens could never match otherwise). All previously green goldens still pass.

Full golden run at this point: 91 pass, 18 fail; every failure is an unported route (daemon*, sessions, references,
mentionables, notifications, search, entities, agent-cwds, wake-preview, conversational ideas, agent-connections, MCP) or
the B-38 zod-details diff on agent-teams.

### 17.26 Search and notification inbox (Phase 5)

Ported: `GET /api/search` (`services/search.py`, `api/search.py`; goldens `73-search`, `50-matrix-search`) and the notification
read side: `GET /api/notifications`, `GET /unread-count`, `POST /read-all`, `PATCH /{uuid}/read`, `PATCH /{uuid}/archive`,
`GET/PUT /preferences` (`services/notifications.py`, `api/notifications.py`; `50-matrix-notifications` + 3 pytest tests,
because legacy creates notifications from events that FastAPI does not emit yet, so a live golden would diverge).

- **Quirk kept (B-39):** search uses unescaped `ILIKE`, so `%` and `_` in `q` act as wildcards and match everything. Legacy
  does the same (verified by golden steps `q-percent`, `q-underscore`); escape them in a later hardening pass if wanted.
- Notification visibility is one SQL predicate before paging/counts (project visible to the caller; agents also need
  `:read` on the entity type, comment notifications need it on their target). `orchestrator` and `wakerSession` are
  computed as in legacy (waker anchor = the agent's daemon session for the idea, only while its connection is online
  within 90 s).
- Differences: non-numeric `limit`/`offset` fall back to defaults (legacy 500); preferences body must be an object of known
  booleans, else 422 (legacy 500).
- **Not ported (Phase 6):** notification creation, batch fan-out, wake turns, SSE `count_update` consumers.

Verified: 516 tests, ruff, mypy strict; full golden run 96 pass / 15 fail, every failure an unported route or B-38.

### 17.27 Phase 6 breakdown (not started)

The remaining server cluster is ~13k lines of TypeScript plus MCP (~5.7k) and 24 route files. Proposed order, each slice
shippable with its own tests/goldens where legacy has a REST surface:

| Slice | Contents | Approx. TS lines |
|---|---|---|
| 6a | lineage, orchestrator, daemon-connection (register, heartbeat, views), project-agent-cwd, daemon-wake-context, `agent-connections`, `agent-cwds` routes, `/projects/{uuid}/team*`, agent instances | ~2.5k |
| 6b | daemon-session, daemon-execution, daemon-control, directory requests, sessions routes (`/agents/{uuid}/sessions`, `/tasks/{uuid}/sessions`, `/sessions`, `/daemon-sessions*`) | ~5.5k |
| 6c | notification create/fan-out + `notification-turn` + `notification-listener`, mention service (parse/create/search/resolve), mentionables routes; lifts the 501 guards on @mentions | ~4.3k |
| 6d | stage-advance + `verifyElaboration`, daemon-instruction, wake-preview, conversational ideas | ~1.8k |
| 6e | SSE / realtime / Redis pub-sub, `/api/events`, `/api/daemon/*` stream routes | ~1k |
| 6f | MCP server (`/api/mcp`, tool modules, snapshot + `60-mcp-calls`) | ~5.7k |

Dependencies: 6a before everything; 6b before 6c/6d (wake turns need sessions); 6e before 6f is not required but SSE is
needed for daemon streams.

### 17.28 Phase 6a — lineage, references, daemon connections, agent cwd, project team (done)

Ported: `GET /entities/{type}/{uuid}/root-idea` (lineage resolver + redaction by project access), `/references*` (CRUD,
activity `reference_added`, change event), `GET /agent-connections` + the daemon-connection registry (register /
touch / mark-disconnected / views / instances / agent liveness; the two legacy fire-and-forget follow-ups are hooks for
slice 6b), `GET /projects/agent-cwd-options`, `GET|PUT|DELETE /projects/{uuid}/agent-cwds`, project create with
`agentCwds` (the 501 guard is gone), `GET /projects/{uuid}/group/preview` (service existed, route was missing — found
by the projects matrix), `GET|PUT|DELETE /projects/{uuid}/team` and `POST /projects/{uuid}/team/handoff`.
`/users/me/avatar|name` were already ported with identity.

Verification: pytest 522 pass; ruff/mypy clean; goldens 102/113 (was 96/111) — new `74-references-entities`;
`50-matrix-projects`, `-references`, `-entities`, `-agent-connections`, `-agent-cwds` now pass. The 11 failures are
all unported (daemon, daemon-sessions, daemon-directory-requests, sessions, mentionables, wake-preview, conversational
ideas, MCP list/calls) or B-38.

New deviations / notes:
- B-40: the saved cwd preference is returned without the serial `id` (legacy returned the raw Prisma row incl. `id`).
- B-41: the handoff confirmation fingerprint is a canonical-JSON hash, not byte-identical to legacy; a token minted
  by one backend does not confirm on the other (previews live 5 minutes).
- B-42: team save uses a per-(project, owner) advisory lock instead of a SERIALIZABLE retry loop.
- B-43: stored team overrides/snapshot JSON is trusted (legacy re-parses with zod and 500s on bad data).
- Zod-details shapes for `agent-cwds` bodies follow the zod v4 wording; the team/handoff `details` are approximations (B-38).
- Directory requests (create/get/complete) and `createProjectWithAgentCwds` callers other than project create stay with 6b.

Remaining Phase 6: 6b daemon-session/execution/control/directory-request + sessions routes; 6c notification fan-out,
mention service, mentionables, turn/listener; 6d stage-advance, daemon-instruction, wake-preview, conversational ideas;
6e SSE/realtime; 6f MCP.

### 17.29 Phase 6b-1 — daemon directory requests (done)

`POST /daemon-directory-requests`, `GET /daemon-directory-requests/{uuid}`, `POST /daemon/directory-request/report`
(create with 15 s TTL and a `control:{connectionUuid}` `browse_directory` event, poll with lazy timeout, daemon
completion with roots validation). Rows are returned without the serial `id` (B-40). The control event is in-process
only; cross-instance delivery arrives with 6e. pytest 523 pass; `50-matrix-daemon-directory-requests` passes; goldens
103/113. Remaining 6b: daemon-session / execution / control / instruction services (~8k lines) and the sessions routes.

### 17.30 Slice 6b-2 — agent session routes (done)

- `app/services/agent_sessions.py` + `app/api/sessions.py`: `GET /agents/{uuid}/sessions` (users only; fresh = active and `lastActiveAt` within 1 h), `GET /tasks/{uuid}/sessions` (agents need `task:read`), `GET /sessions/{uuid}` (touches `lastActiveAt` on open sessions), `PATCH /sessions/{uuid}` (`closed` checks out open check-ins; `active` reopens closed only, else 400).
- Not ported (arrive with MCP): session create, checkin/checkout, heartbeat, worker counts.
- Verification: pytest 524 passed; goldens 106/113 pass (`50-matrix-agents/-tasks/-sessions` now green). Remaining 7: `50-matrix-agent-teams` (B-38), `-daemon`, `-daemon-sessions`, `-ideas`, `-mentionables`, `60-mcp-calls`, MCP tools snapshot.

### 17.31 Slice 6b-3 — daemon session read side (done)

- `app/services/daemon_sessions.py` + `app/api/daemon_sessions.py`: `GET /daemon-sessions` (`?view=agents` index, `?agentUuid=&limit=&before=` keyset page, default full list), `GET /daemon-sessions/{uuid}` (transcript window with `limit`/`beforeTurnSeq`/`beforeMsgSeq`, synthetic user-prompt messages, operation/research turns not rendered). Views enriched with `originOnline`, `firstInstruction`, `ideaTitle`; current `backendSessionId` = latest non-operation turn; wake errors re-validated and redacted (`fnd_`, Bearer, `FOUNDRY_API_KEY`).
- Owner scope: agents see their own sessions, users see sessions of agents they own; super admin gets 403.
- **B-44:** legacy read-time side effects (`drainExpiredCliLeases`, `reconcileOrphanTurnsForSessions`) are not run; wire them in once the write side lands.
- Verification: pytest 525 passed; goldens 106/113 (unchanged; `50-matrix-daemon-sessions` still needs ad-hoc/cli/instruction/repoint/heartbeat/release).

### 17.32 Slice 6b-4 — turn lifecycle + connection heartbeat (done)

- `app/services/daemon_turns.py`: `advance_turn` (pending→running→ended|interrupted, status-guarded claim, usage totals, write-once backend-session binding, origin fence, wake-error normalisation), `end_cli_turn`, `retire_not_continuable_queued_turns`, `drain_queued_turns` (+ `deliver_turn` control event), `expire_cli_lease_and_drain`, `drain_expired_cli_leases`, `sweep_expired_cli_leases_for_connection`, `reconcile_orphan_turns(+_for_sessions)`, `dispatch_control`; events `transcript:{session}`, `session_activity`, `control:{conn}` on the in-process bus.
- `daemon_sessions.py` reads now converge lapsed leases / orphaned turns first (B-44 closed; views come from pre-convergence rows as in legacy).
- `app/api/daemon.py`: `POST /daemon/connection-heartbeat` (agent only; zod-shaped 422; sweeps lapsed CLI leases).
- **B-45:** a pending research turn moving to running is now admitted only while the idea is research-eligible (ported, §17.49).
- **B-46 (done in §17.48):** `ReconcileOrphanTurns` / `BindCliSessions` hooks are registered in the app lifespan.
- Verification: pytest 528 passed; goldens 106/113 (unchanged; remaining daemon/daemon-sessions steps hit routes not yet ported).

### 17.33 Slice 6b-5 — daemon transcript append (done)

- `app/services/daemon_transcript.py`: `append_transcript_messages` (by `turnUuid`, or `sessionId` → running/latest daemon-owned turn; empty/blank/invalid-role messages dropped; per-session cap 200 with oldest trimmed; `transcript_appended` event), `resolve_legacy_idea_turn`, `parse_session_anchor`, `parse_wake_context` (strict v1 schema). `daemon_sessions.non_operation_turn` made public.
- `app/api/daemon.py`: `POST /daemon/transcript` (agent only; zod-shaped 422 incl. the "exactly one of turnUuid or sessionId" form error; non-owned turn → 404).
- Verification: pytest 529 passed; goldens 106/113 unchanged. Next: `turn-advance` (needs `advanceTurnForWake`, wake-recovery admission, execution entities), `pending-turns`, then control/resume/execution-state/executions/report-interrupt.

### 17.34 Slice 6b-6 — turn-advance for wake (done)

- `app/services/daemon_wake.py`: `advance_turn_for_wake` (legacy protocol: idea-anchored resolution, CLI-lease guard, FIFO selection with operation/research isolation and delivery filters, origin fence for operation/research turns, operation-payload validation, abort of pending operation turns, idempotent terminal replay, write-once backend binding, execution linking, usage, `coalescedCount` merge → `merged` turns), `validate_operation_payload`, `connection_belongs_to_agent`.
- `app/api/daemon.py`: `POST /daemon/turn-advance` (zod-shaped 422 incl. interruptedReason/exact-protocol refinements; 404 for unowned connection; 409 for invalid transition / backend conflict / invalid operation payload). `/daemon/transcript` and `/daemon/turn-advance` accept any authenticated caller (legacy behaviour: the actor uuid is used as the agent uuid, so users get 404).
- **B-47 (exact protocol done in §17.48):** exact wake-recovery protocol (`wakeRecoveryProtocol=1`, `advanceExactWake`). **B-48:** zod messages for nested usage/wakeError/turnUuids problems are generic ("Invalid input").
- Verification: pytest 530 passed; goldens 106/113. `-daemon` diff now only lists `control`, `execution-state`, `executions` (heartbeat/transcript/turn-advance match).

### 17.35 Slice 6b-7 — executions, execution-state, control (done)

- `app/services/daemon_executions.py`: execution views (entity titles, project, root-idea title, daemon-session conversation names), `get_visible_executions` / `get_executions_for_connection` (live connections only; running first then newest), `connection_visible_to_caller`, `is_connection_live`, `has_running_execution`, `filter_valid_execution_entities`, `reconcile_snapshot` (ends missing active rows, upserts the snapshot), `publish_execution_change` (`execution:{conn}`), `resolve_control_session_id`, `filter_execution_views_by_access` (hides foreign projects, redacts invisible idea anchors).
- `app/api/daemon.py`: `GET /daemon/executions`, `GET|POST /daemon/execution-state`, `POST /daemon/control` (owner or `task:admin` agent; dispatches interrupt/resume on the control channel; interrupt with no live run settles the session's running turn as `user`-interrupted via `advance_turn_for_wake`). Legacy accepts any authenticated caller on these; super admin gets 401 here (no company scope).
- Verification: pytest 531 passed; goldens 106/113; `-daemon` diff now only lists `pending-turns`, `report-interrupt` (and `resume`).
- Still to port: `getPendingTurnsForConnection`, `reportExecutionInterrupt` / `resumeExecution` / `restoreInterruptedExecution`, then the `/daemon-sessions` write routes.

### 17.36 Slice 6b-8 — pending-turns, report-interrupt, resume (done)

- `app/services/daemon_pending.py`: `get_pending_turns_for_connection` (pending, daemon-owned turns of the agent's continuable, un-leased sessions for the connection; ordered by session creation then seq; per-session/trigger delivery verdict via `can_agent_receive_session_turn`, which re-resolves current project access at delivery; `operationProtocol` / `wakeRecoveryProtocol` projections; `resume` block from the linked execution), `RESUME_TURN_PROMPT_TEXT` wire contract.
- `app/services/daemon_turn_create.py`: `create_pending_turn` (operation-payload validation, seq allocation with retry on a seq race, `lastTurnAt`, `turn_created` event) and `create_resume_turn` (supersedes older pending resume turns as `merged`). The wake-context arguments wait for 6c.
- `app/services/daemon_executions.py`: `report_execution_interrupt`, `resume_execution`, `restore_interrupted_execution`. `app/services/notifications.py`: `resolve_resource_orchestrator` extracted from the private helper.
- `app/api/daemon.py`: `GET /daemon/pending-turns`, `POST /daemon/report-interrupt`, `POST /daemon/resume` (owner or `task:admin` agent; offline connection → 400; `hermes` clients get a resume turn, a failed turn creation restores the interrupted execution and answers 409).
- **B-45 applies here too:** a pending research turn is re-checked for eligibility and retired as `research_stage_changed` only when ineligible (§17.49).
- Verification: pytest 535 passed (ruff + mypy strict clean); goldens 107/113 (`50-matrix-daemon` now green). Remaining failures: `-agent-teams` (B-38), `-daemon-sessions` (write routes), `-ideas`, `-mentionables`, `60-mcp-calls`, MCP tools snapshot.
- Still to port in 6b: the `/daemon-sessions` write routes (ad-hoc, cli, instruction, repoint, cli heartbeat/release) and exact wake recovery (B-47).

### 17.37 Slice 6b-9 — CLI lease routes (done)

- `app/services/daemon_cli_sessions.py`: `register_cli_session` (idea editor-access check, serving-connection binding via exact cwd → discovered root/validate → previously used cwd → saved preference, session + running `cli_session` turn, `turn_created` + `session_started` events), `heartbeat_cli_session` (lease renew, write-once backend session id), `release_cli_session` (clear lease, optionally mark not continuable, end CLI turn, drain queued turns), `find_serving_connection`, `path_contains`, `bind_unbound_cli_sessions_for_connection` (the B-46 hook body; not yet registered).
- `app/api/daemon_sessions.py`: `POST /daemon-sessions/cli`, `/cli/{uuid}/heartbeat`, `/cli/{uuid}/release` (agent API keys only; zod-shaped 422; 404 unknown session; 409 lease not held; 400 inaccessible idea).
- Fix: `publish_transcript_event` takes a `trigger` (it always said `turn_status_changed`, so `create_pending_turn` never emitted `turn_created`).
- **Deferred to 6c:** `POST /daemon-sessions/ad-hoc`, `/{uuid}/instruction`, `/{uuid}/repoint`. They create their turn through `notificationService.createReturningTurn` → `createTurnAndResolveTarget` (notification-turn chokepoint), so they land with the notification create / fan-out slice.
- Verification: pytest 538 passed (ruff + mypy strict clean). `50-matrix-daemon-sessions` golden diff now lists only `ad-hoc` and `repoint`.

### 17.38 Slice 6c-1 — notification create / wake-turn chokepoint + instruction routes (done)

- `app/services/notification_create.py`: `create_returning_turn` / `create` / `create_batch` / `create_batch_with_turns` (project-visibility filter for private projects, `recipient_auth` + `recipient_unread_count`, one `new_notification` event per recipient, `wakeRecoveryOnly` for later same-recipient entries). `NotificationParams` carries the optional wake-target steering fields (`extra`).
- `app/services/notification_turn.py`: `create_turn_and_resolve_target` (action→trigger map, session anchor resolution, hard pins from mention markup / task+idea `agent_instance` assignment / project cwd preference / resolved cwd, origin selection `directed | online_first | offline_pin | none`, idea-session origin and project-owner cwd upgrades, proposal-review multi-online suppression, session upsert + origin repoint, reuse of an identical pending instruction turn, `deliver_turn` ping on directed wakes; failures are logged and swallowed like legacy).
- `app/services/daemon_turn_create.py`: `create_pending_turn` now takes `wake_context` / wake target (idempotent insert on the notification uuid), plus `resolve_or_create_session`, `find_reusable_pending_instruction_turn`, `assert_continuable` and the `SessionUnbound` / `SessionNotContinuable` / `SessionReadOnly` errors. `app/services/wake_context.py`: `create_wake_context`. `app/services/lineage.py`: `resolve_direct_idea_uuid`. `daemon_turns.deliver_turn_ping`.
- `app/services/daemon_instruction.py` + `app/api/daemon_sessions.py`: `POST /daemon-sessions/ad-hoc`, `/{uuid}/instruction`, `/{uuid}/repoint` (validation, visibility, queued-behind-CLI-lease path, read-only / unbound / not-continuable conflicts with `details.reason`).
- Not ported: `createConversationalIdeaSession` (6d), research eligibility for `research_requested` wakes (6d, B-45), the mention/elaboration/task/proposal callers of `create_batch` (next 6c slices), exact wake recovery (B-47, needs the admission side).
- Verification: pytest 542 passed (ruff + mypy strict clean); goldens 108/113 (`50-matrix-daemon-sessions` green). Remaining: `-agent-teams` (B-38), `-ideas`, `-mentionables`, `60-mcp-calls`, MCP tools snapshot.

### 17.39 Slice 6c-2 — mentions + mentionables (done, partial)

- `app/services/mentions.py`: `parse_mentions` / `decode_pin_suffix` / `build_context_snippet`, `create_mentions` (records `Mention` rows, access-filters recipients, honours notification prefs, resolves project-fixed / registered-instance cwd pins, sends `mentioned` wake notifications; review anchors use `create_batch_with_turns`), `resolve_user_mentions`, `search_mentionables` (+ liveness / instance / idea-context / project-fixed-cwd enrichment), `get_mentions_by_source`. `actor_identity.get_actor_name` added.
- `app/api/mentionables.py`: `GET /api/mentionables`, `POST /api/mentionables/resolve` (`Cache-Control: no-store` on every outcome via a path middleware in `app/main.py`, since the auth 401 never reaches the handler).
- Tests: `tests/test_mentions.py` (3). Results: pytest 545 passed, ruff + mypy strict clean, goldens 109/113 (`50-matrix-mentionables` green).
- **Still open:** the 501 guards for new @mentions in idea content (`ideas.py`), comments (`comments.py`) and task descriptions (`tasks.py`) stay until those flows call `create_mentions` together with their other notifications (task/idea/proposal/comment `create_batch` callers are not wired yet). Shortcuts: name ordering is casefold-based, not ICU; search patterns are not wildcard-escaped (B-39 parity).

### 17.40 Slice 6c-3 — @mention guards lifted (done)

`mentions.process_mentions` (append-only diff of old vs new content, `create_mentions`, one `mentioned` activity per brand-new mention, errors logged not raised) now runs after the commit in `comments.create_comment`, `ideas.update_idea` and `tasks.update_task` (task passes `exclude_old`, idea does not — legacy parity). The three 501 guards and `ideas._new_mentions` are gone; the tests that pinned the 501 now assert the content saves and the activity is logged. Unchanged: pytest 545 passed, goldens 109/113. Not ported: comment `reviewAnchor` / `reviewDispatch`, and the other (non-mention) notification callers (task assign / status, proposal, comment-added).

### 17.41 Slice 6c-4 — activity → notification listener (done, partial)

`app/services/notification_listener.py` ports `handleActivity` (type mapping, recipient resolution per notification type, project-access filter, de-dupe, self-filter, preference gate, messages, cwd pass-through) and is subscribed to the in-process "activity" event from the app lifespan (`install(db.sessions)`, fire-and-forget). Tests: `tests/test_notification_listener.py` (2; handler called directly — the lifespan wiring itself is not exercised). pytest 547 passed, goldens 109/113 (unchanged). Not ported: Idea Team handoff (`notifyIdeaTeamHandoff`, needs idea-team service), `_remote` filtering (no cross-instance activity fan-out yet), comment `reviewAnchor`. Note `proposal:submitted` has no listener mapping in legacy either (handoff only).

### 17.42 Slice 6d-1 — wake-preview + conversational ideas (done)

- `app/services/wake_preview.py` (`preview_idea_wake_target`) + `GET /api/ideas/{uuid}/wake-preview` (users only; agents 403; viewer access).
- `daemon_instruction.create_conversational_idea_session` (+ `derive_placeholder_title`, `compose_conversational_idea_instruction`, errors `ProjectNotVisibleError` / `ConnectionInstanceMissingError` / `ProjectCwdTargetUnavailableError`) + `POST /api/ideas/conversational`. One transaction creates the idea (assigned to the connection's agent instance, status `elaborating`), the session (`sessionId` = idea uuid) and turn 1 (`idea_creation_requested` with operation payload unless `FOUNDRY_DEDICATED_OPERATION_WRITES=false`), then publishes `turn_created`, the idea `created` change and the wake ping.
- **Duplication to remember:** the prompt text is a Python copy of `cli/operation-prompts.mjs` (`composeConversationalIdeaInstruction`); keep them in step (or generate one from the other) until the Node CLI is retired.
- Results: pytest 548 passed, ruff + mypy strict clean, goldens **110/113** (`50-matrix-ideas` green). Remaining: `50-matrix-agent-teams` (B-38), `60-mcp-calls` + tools snapshot (MCP server, 6f).
- Not ported / unchecked: (stage-advance + `verifyElaboration` and research eligibility B-45 are ported, §17.49); placeholder-title truncation counts code points (legacy UTF-16 units); super admin gets 403 on wake-preview (legacy behaviour unverified); the project-fixed cwd branch of conversational creation is untested.

### 17.43 B-38 (agent-team validation details) closed

A missing required string in `POST /api/agent-teams` (`name`) and `/presets` (`presetId`) now yields the zod v4 issue `{code:"invalid_type", expected:"string", message:"Invalid input: expected string, received undefined", path:[key]}` as `details` (legacy returns the raw issue list). Other agent-team validation messages ("Expected string", "Too small", ...) still use simplified wording; only the missing-key case is pinned by a golden. Goldens now 111/113 (remaining: `60-mcp-calls`, MCP tools snapshot — MCP server, 6f). Tooling note: `./run.sh up-api` rebuilds the Next image too and takes minutes; run it in the foreground with output visible, because a run piped to /dev/null once left a stale container.

### 17.44 Slice 6f-1 — MCP transport, catalog, gating, validation (done); tool handlers pending

- `app/api/mcp.py` — `POST /api/mcp` stateless Streamable HTTP: API-key auth with legacy `{error}` bodies, Accept/Content-Type checks (406/415), parse errors (-32700), SSE replies (`event: message`, `content-type: text/event-stream` without charset), 202 for notification-only posts, `DELETE` 405, CORS `OPTIONS`. `x-foundry-project` is read into `McpContext.project_uuids`; `x-foundry-project-group` is **refused with 501** (fail closed until group scoping is ported).
- `app/mcp/catalog.json` — the 88 tool definitions (name, description, inputSchema, annotations, `_meta` for the 18 collection tools) generated from `contract/mcp-tools.legacy.json` in legacy registration order (public, session, pm, developer, admin); `app/mcp/permissions.py` — registration gate (47 `TOOL_PERMISSIONS` + 3 team read tools); `app/mcp/validate.py` — zod v4 wording from the JSON Schema; `app/mcp/server.py` — dispatch (`initialize`, `ping`, `tools/list`, `tools/call`; unknown tool -> `MCP error -32602: Tool X not found`; unknown method -32601); `app/mcp/collection.py` — bounded collection / aggregate serializers (64 KiB cap); `app/mcp/tools.py` — handler registry (`@tool(name)`), empty so far: an unimplemented tool returns an error result naming it.
- Tests: `tests/test_mcp.py` checks visibility, schemas and descriptions against **all 20** legacy permission profiles, plus validation wording. pytest 569 passed; goldens 112/113 (tools-list snapshot test green).
- **Remaining for `60-mcp-calls`:** handlers for foundry_checkin, get_my_assignments, get_notifications, get_project_groups, get_activity, get_available_ideas/tasks, get_comments, get_document(s), get_elaboration, get_group_dashboard, get_idea, get_idea_team_context, get_ideas, get_project, get_project_group, get_project_team (and then every other tool for real use, ~70 more, incl. all writes). Handler errors currently follow `{error: message}` + `isError`, not each legacy tool's wording.
- Not checked: project scoping (`project_uuids`) and per-call project access are not enforced anywhere yet because no handler exists; the presence/tool-call logging layers (`enableToolCallLogging`, `enablePresence`) are not ported.

### 17.45 MCP handlers (slice 6f)

- `app/mcp/tools.py` registers a handler for 87 of the 88 catalog tools through `@tool(name)`: reads, shared writes, sessions, developer, admin and PM tools. The one tool left is `foundry_request_review`; it needs the review-request service and the comment `reviewAnchor`/`reviewDispatch` wake flow, so it stays with the wake slice. It returns "Tool X is not available on this backend yet".
- Handler results: a `str` is printed as is, a `dict` or list as indent-2 JSON, and `_compact` is used where legacy printed bare `JSON.stringify`. A ready MCP result is recognised only when `result["content"]` is a list, because idea dicts carry a `content` string. `McpToolError`/`ApiError` become plain-text `isError`; legacy "Failed to X: msg" errors go through `_failed`.
- New services: `checkin.py`, `idea_team.py`, `notifications.list_with_total`, `ideas.get_idea_with_derived_status`, `tasks.get_unblocked_tasks`, session list/create/heartbeat/checkin/checkout in `agent_sessions.py`, `references.create_references`, `assignment.get_available_items(proposal_uuids)`, `idea_tracker.build_active_project_distribution`.
- Verification: pytest 574 passed (`tests/test_mcp_tools.py` covers the task lifecycle, sessions, comments, check-in, the idea PM flow, the proposal gates and project-group admin); ruff and mypy clean; goldens 113/113.
- Not done: tests for idea-team recommend/delegate, a successful proposal approval, `collection.py` and `access.py`; the `x-foundry-project` filter is honoured only in some handlers; the `x-foundry-project-group` header still returns 501; the presence and tool-call logging layers; the `agent_checkin` presence event; `tools.py` (about 1,700 lines) should be split into modules.

### 17.46 `foundry_request_review` and group scoping

- `foundry_request_review` has a handler, so all 88 catalog tools are covered. `app/services/review_request.py` ports the legacy service: validates the round, reviewer, access and Idea lineage; posts the envelope comment; wakes only the named reviewer in `review:<type>:<uuid>`; records a `review_requested` activity. `comments.create_comment(review_anchor=...)` now returns `reviewDispatch`. Rejections read "Review request rejected: <reason>".
- `x-foundry-project-group` (`app/api/mcp.py`) now works instead of returning 501. An unknown group gives 404 `{"error":"Project group not found"}`; otherwise the request is scoped to the group's projects the agent can see. The group header wins over `x-foundry-project`.
- Verification: pytest 575 passed, ruff and mypy clean, goldens 113/113. The 404 was checked by hand against the API container.
- Not checked: a successful review dispatch (needs an online reviewer and a daemon connection); the positive group-scope path over HTTP.

### 17.47 Realtime (slice 6e): Redis fan-out and the two SSE streams

- `app/core/event_bus.py`: every `emit` is also published to Redis channel `foundry:events` (envelope with an origin id); `run_subscriber` (started in the app lifespan when Redis is configured) relays other instances' events to local listeners tagged `_remote: true` and skips this instance's own echoes. Redis failures are logged and retried, never raised. Added throttled `emit_presence` (one event per agent/entity per 2 s). `app/core/events.py` (`account_access_changed`) now rides the same bus, so a revocation on another instance reaches this instance's streams.
- `app/core/sse.py` (`SseGate`, port of `sse-auth.ts`): one serial worker per stream, a 30 s auth lease renewed 5 s early, immediate re-validation on an `account_access_changed` event for the caller, and close on a failed or late re-validation. Deliberate difference: the Python auth layer keeps no captured credential, so re-validation re-resolves the caller from the same request (no API-key usage write) and compares identity, owner and permissions. Any key-revocation event re-checks agent streams.
- `GET /api/events` (`app/api/events.py`): change / presence / execution / transcript / session-activity events with private-project isolation (accessible set revoked synchronously on `project_access_changed`, recomputed behind it; group events gated on fresh group access), running-turn replay on connect, 30 s heartbeat with the implicit-admin refresh, and daemon self-report registration with the disconnect lifecycle (mark offline, end executions, push the empty set, orphan-turn reconcile after the staleness window).
- `GET /api/events/notifications` (`app/api/events_notifications.py`): `connection_registered` / `connection_conflict` handshake, per-user notification channel with delivery-time project access checks, `control` events (`deliver_turn` re-validated per turn), and the `wakeRecoveryProtocol=1` path. New in `daemon_pending.py`: `can_agent_receive_turn`, `get_wake_recovery_delivery`. New in `daemon_executions.py` / `daemon_sessions.py`: `list_visible_connection_uuids`, `reconcile_offline`, `is_session_visible_to_caller`, `list_visible_running_session_activities`.
- Verification: pytest 581 passed (new `test_event_bus_redis.py`, `test_sse_gate.py`), ruff and mypy clean, goldens 113/113. By hand against the API container: `/api/events` sent `: connected` and then the `created` change event for an idea made through MCP; `/api/events/notifications` sent `connection_registered` (with `wakeRecoveryProtocol` and `connectedAt`), 400 for protocol 2, 401 without auth.
- Not checked: browser cookie auth on the streams; private-project revocation mid-stream; multi-instance Redis relay through the real streams (the bus relay itself is tested); the wake-recovery delivery payloads under a live daemon; the `agent_checkin` presence event and presence emission from MCP tools are still not wired. The request-scoped `_remote` filtering of wake side effects (B-47) is not done.

### 17.48 B-46 hooks and exact wake recovery (B-47)

- B-46: `main.py` registers `daemon_connection.ReconcileOrphanTurns` (settle the previous generation's orphaned turns) and `BindCliSessions` (bind unbound CLI sessions) in the lifespan, each on its own DB session; cleared on shutdown.
- B-47: `daemon_wake.advance_exact_wake` ports `advanceExactWake`; `POST /daemon/turn-advance` with `wakeRecoveryProtocol=1` no longer answers 501. It admits one primary turn plus the turns it coalesced (`turnUuids`, recorded in `admissionTurnUuids`, the rest become `merged`), is idempotent for a replay of the same admission, rejects a different admission uuid, a foreign connection, a CLI-leased session and any member the agent may no longer receive (`can_agent_receive_session_turn`), and settles `ended` / `interrupted` with usage totals, wake error and backend session id. Deviation: the SERIALIZABLE transaction is replaced by a `FOR UPDATE` session lock plus conditional UPDATEs with row-count checks. A research turn fails closed (`research_stage_changed`, B-45).
- Verification: pytest 583 passed (`tests/test_daemon_exact_wake.py`; the old 501 expectation in `test_daemon_turns.py` is now 409 for a never-admitted exact settle), ruff and mypy clean. The API image was not rebuilt and the goldens were not re-run for this slice.
- Not checked: concurrent admissions of the same turn from two daemons (the claim logic is there, no concurrency test); the route's validation messages for exact requests are unchanged from §17.35.


### 17.49 Research eligibility (B-45) and human stage-advance routes

- B-45: `services/research_eligibility.py` (`lock_research_project` = `SELECT … FOR UPDATE` on the Project row, `get_research_eligibility`, `recheck_research_turn`). `start_development` activities take the lock when written; research turns are admitted (`advance_turn` pending→running, `daemon_pending` delivery re-check, `advance_exact_wake`) only while eligible, otherwise retired as `research_stage_changed` (exact wake: 409 conflict). Tests: `tests/test_research_eligibility.py`.
- Stage advance: `services/stage_advance.py` ports `stage-advance.service`, `start-development.service`, `yolo-request.service` and the `elaboration_verified` definition. Legacy had only server actions, so these are new REST routes for Phase 7: `POST /api/ideas/{uuid}/verify-elaboration`, `/start-development`, `/request-yolo` (users only, editor access; optional JSON body `{temporary:{agentUuid,validationRequestUuid}}` — an empty body is fine). Failures carry `error.details.errorCode` (`not_human`, `no_rounds`, `pending_answers`, `no_approved_proposal`, `no_unfinished_tasks`, `assignee_not_agent`, `agent_offline`, `instance_offline`, `fixed_cwd_host_offline`, …) for UI localisation.
- Verification: pytest 592 passed (`tests/test_stage_advance.py`: 4 tests), ruff and mypy clean, API image rebuilt, goldens 113/113.
- Not checked: the `temporary` cwd body path over HTTP; `FIXED_CWD_HOST_OFFLINE` / `INSTANCE_OFFLINE` branches (no test); the UI does not call these routes yet (Phase 7).
### 17.50 Idea Team handoff, `_remote` filter, review-wake coverage (rest of 6c)

- `notification_listener.install` skips `_remote` activity events (legacy parity; the originating instance already notified).
- `notify_idea_team_handoff` (port of `notifyIdeaTeamHandoff`): proposal submitted/approved and task submitted (incl. `status_changed` → `to_verify`) send the active Team-managed Idea's orchestrator a `mentioned` notification with routing guidance and the last-task hint. Backed by `idea_team.get_idea_team_orchestrators`. Skipped when the orchestrator is the actor.
- Tests: `tests/test_idea_team.py` (managed state, delegate, recommend, handoff notification, `foundry_request_review` creating a pending reviewer turn on `review:<type>:<uuid>`), `test_event_bus_redis.py` (remote skip).
- Verification: pytest 596 passed, ruff/mypy clean, API image rebuilt, goldens 113/113.
- Not checked: task-submitted handoff and last-task computation; document-input proposal lineage; review/development recommendation arms; a review request to an offline reviewer over HTTP.

### 17.51 Phase 7 gap analysis: server actions without a FastAPI route (backend-first)

The 99 server actions (`migration/inventory.json`) call services directly, many adding activities / gates the REST routes do not. Compared by name against the 180 FastAPI paths (not yet verified per action). Actions that look **covered** by an existing route (still need a per-action semantic check in 7b): project CRUD, idea CRUD/claim/release/move/parent, elaboration get/answer/skip/verify, start-development, yolo, proposal approve/reject/close/revoke/create/list, references CRUD, task claim/release/create/update/delete/dependencies/list, comments list/create, agents/api-keys, sessions close/reopen, documents CRUD.

**No REST equivalent (new routes needed, each with the action's activity/gate semantics):**
- Proposals: submit, delete, drafts (get, add/update/remove document and task drafts), proposals-for-idea, reports-for-idea.
- Tasks: status change (`updateTaskStatus`), verify (acceptance gate), move-to-column (+ force), criteria mark/reset/self-check, source (proposal / idea), tasks-for-proposal/idea filters, idea options, batch worker counts, project active sessions.
- Ideas/tasks: entity activity lists, research eligibility + request research, claim-to-agent/user and reassign-no-wake (cwd-target resolution), assignable PM/developer agents + agent instances.
- Comments: delete. Settings: delete agent+key (`deleteApiKeyAction`), `updateAgent` with api-key name sync.
Order: 7a proposals → 7b tasks → 7c ideas/assignment/research/activities → 7d comments/settings → 7e typed client + UI switch-over.

### 17.52 Phase 7a + 7b: proposal and task routes for the server actions

**7a — `app/api/proposal_drafts.py`.** New REST routes with no legacy equivalent (the UI called server actions):
`POST /proposals/{uuid}/submit`, `DELETE /proposals/{uuid}`, `GET /proposals/{uuid}/drafts`, and add / update / remove for
`document-drafts` and `task-drafts`. Gates match the actions: editor access to the proposal; submit also re-checks that every
stored input is still readable and requires a draft proposal. Agents holding `proposal:write` may call them (the actions were
human-only). Test: `tests/test_proposal_drafts.py`.

**7b — `app/api/task_actions.py`.** `POST /tasks/{uuid}/status`, `/verify`, `/move` (`{columnId}`), `/force-move`
(`{status}`), `GET /tasks/{uuid}/acceptance-criteria`, `POST .../acceptance-criteria/mark`, `/self-check`,
`/{criterion_uuid}/reset`, and `GET /projects/{uuid}/task-idea-options`. Status, verify, move, mark and reset are human-only;
self-check also accepts an agent with `task:write`. Semantics kept from the actions: no transition-table check on a human
status change or move (the board can drag anywhere), `done` reachable only through `to_verify` (a drag to Done from elsewhere
lands in `to_verify`), dependency block → 409 `{blocked, blockers}`, criteria gate → 400 with `details.gateBlocked` and
`unresolvedCriteria`, `status_changed` / `force_status_change` activities. One hardening: a status must be a known one (422);
the action stored any string. Test: `tests/test_task_actions.py`.

**Not covered / deviations:** task-source reads reuse `GET /proposals/{uuid}` and `GET /ideas/{uuid}` rather than a new route;
super-admin callers (allowed by the criteria actions) get 403 here; claim-to-agent/user and reassign-no-wake with cwd-target
resolution are 7c. Checked: backend suite 600 passed, ruff and mypy clean, API image rebuilt, goldens 113 passed.

### 17.53 Phase 7c (part 1): assignment, activity lists, pickers, research

**`app/api/assignments.py`** — `POST /tasks|ideas/{uuid}/assign-agent` (`{agentUuid, instanceUuid?}`), `/assign-user`
(`{userUuid}`), `/reassign-instance` (`{agentUuid, instanceUuid}`, pins without the `assigned` activity, so no wake);
`GET /tasks|ideas/{uuid}/activities` (newest 50 + total, actor names); `GET /assignable-agents?permission=task:write|idea:write`
(the caller's own agents holding the permission + active company users + `currentUserUuid`); `GET /agents/{uuid}/instances?projectUuid=`
(connections with `effectiveStatus` + the project's `resolvedTarget`). Human-only, editor access. assign-agent resolves the
project's fixed directory (a `project_fixed` target overrides the picked instance and writes cwd source / host / path) and records
the `assigned` activity with `instanceUuid` and the resolved-cwd fields, as the actions did. These may replace an existing
assignee (unlike `/claim`); task assignment needs `open|assigned` (400 otherwise). Services: `tasks.claim_task` gained cwd
arguments, new `ideas.assign_idea`, `project_activity.activities_with_names`. Test: `tests/test_assignments.py`.

**`app/api/research.py` + `app/services/research.py`** — `GET /ideas/{uuid}/research-eligibility` and `POST /ideas/{uuid}/research`
(`{temporary?, selection?}`), a port of `requestResearch`: owner-only agent with the six required permissions, private-project
re-check under the project lock, target resolution, origin online check, session + one pending `research_requested` turn +
audit notification, origin ping. Failures return `details.errorCode` with the legacy code (409 for state conflicts, 403
`permission_denied`, 404 `idea_not_found`). **Deviation (documented in the module):** the shared turn helpers commit on their
own, so session / turn / notification are not one transaction as in legacy; wake admission re-checks eligibility, so a stale
turn cannot run. Test: `tests/test_research_request.py` (eligibility, unassigned / offline / foreign agent, dispatch incl.
turn payload and notification).

Not covered: super-admin callers (403); concurrent-research races and `temporary` / `selection` bodies are untested; the
idea-assign `allowElaboratedInstanceRepin` flag the action passes is ignored by the legacy service too. Checked: suite 602
passed, ruff and mypy clean, API image rebuilt, goldens 113 passed.
**Left for 7c part 2:** panel reads (`getProposalsForIdea`, `getReportsForIdea`, `getProjectsAndGroups`, ideas picker), task
sessions / batch worker counts / project active sessions. Then 7d.

### 17.54 Phase 7c part 2 — panel reads (done)

New routes replacing the remaining read-only server actions of the idea/task panels:
- `GET /ideas/{uuid}/proposals` (getProposalsForIdeaAction) and `GET /ideas/{uuid}/reports` (getReportsForIdeaAction;
  `report` documents of the idea's approved proposals, newest first). Project is derived from the idea, so the legacy
  `projectUuid` argument is gone; viewer access; agents need `proposal:read` / `document:read`.
- `GET /projects/{uuid}/active-sessions` (getProjectActiveSessionsAction, max 7 workers, session-based first then
  sessionless in-progress agents; `agent_instance` assignees resolve to the owning agent) and
  `GET /projects/{uuid}/worker-counts?taskUuids=a,b` (getBatchWorkerCountsAction). Worker counts are project-scoped:
  uuids that are not tasks of that project are dropped, which replaces the per-task access check. Users only.
- `GET /projects/{uuid}/idea-picker` (getProjectIdeasForPickerAction; containers included, 200 cap, `meta.total/hasMore`).

Already covered, no new route: getTaskSessionsAction (`/tasks/{uuid}/sessions`), getTasksForProposal/IdeaAction
(`/projects/{uuid}/tasks?proposalUuids=&ideaUuid=`), getProjectsAndGroupsAction (`/projects` + `/project-groups`, both
page size 100 like legacy), moveIdea / moveIdeaPreview / setIdeaParent / getElaboration (`/ideas/{uuid}/move`,
`/move/preview`, `/parent`, `/elaboration`), getIdeaAction / getTaskAction (detail routes).
Backend suite 604 passed. Left: 7d (comments, settings, references, documents/projects actions, dependencies), 7e.

### 17.55 Phase 7d — settings, comments, project settings, parity sweep (done)

Per-action semantic sweep of all 23 `"use server"` files against the FastAPI routes. Result: most actions already map
1:1 to ported REST routes (references, documents update/delete, ideas CRUD, proposals incl. drafts, dependencies, task
sources via `GET /proposals|ideas/{uuid}`). Genuine gaps closed:
- **Settings page:** `GET /me/api-keys` (owner-filtered, with permissions/persona/effectivePermissions),
  `DELETE /me/api-keys/{uuid}` (ownership check, deletes the key's agent), `POST /agents/with-key` (agent + first key,
  `{key, agentUuid}`; roles validated, legacy accepted any string).
- **Comments:** `DELETE /comments/{uuid}` (author or agent owner; else 400 "Comment cannot be deleted").
- **Project settings dialog:** `PUT /projects/{uuid}/settings` — name/description + `agentCwds {upserts, clears}` in one
  transaction (`projects.update_project_with_agent_cwds`, preference upsert shared with the save route). Cwd errors carry
  `details.agentUuid`.
- **Overviews / pickers (take 1000/200, REST pages cap at 100):** `GET /projects/{uuid}/ideas|proposals|tasks/overview`
  (ideas include `commentCount`, `usedIdeaUuids`, `ideaProposalMap`), `GET /projects/{uuid}/task-options`.
- **Task create/edit:** `acceptanceCriteria` (text) on create and PATCH; `acceptanceCriteriaItems` on PATCH replaces the
  structured criteria (empty → 400).
- **Dashboard-only side effects.** The actions recorded activity rows that the public REST routes never did, and the goldens
  pin the REST behaviour (a first attempt failed goldens 65/66/68). They now apply only when the request carries
  `X-Foundry-Client: dashboard` (`app.core.request.from_dashboard`): `comment_added`, `document_created`, `task_created`
  activities and API-key name sync on agent rename. **The 7e typed client must send that header on every call.**
  Also: an idea `assign-user` to oneself records `assigned` (legacy `claimIdeaAction`).
Deviations: dependency add requires editor on the target task (action: viewer); super admin still gets 403 on user-only
routes. Backend 611 tests, goldens 113 passed. Left: 7e (typed client + UI switch-over).

### 17.56 Phase 7e — started: server API client + first two action files

- `src/lib/api-client.ts` (`apiCall`): server-only fetch to `FOUNDRY_API_URL` (default `http://127.0.0.1:8000`, `/api` prefix
  added), forwards only the `oidc_access_token` / `user_session` cookies, always sends `X-Foundry-Client: dashboard`, never
  throws on HTTP errors (`{ok:false,status,code,message,details}`; network failure → status 0 `UNREACHABLE`).
  Test: `src/lib/__tests__/api-client.test.ts`. No generated OpenAPI types yet (hand-typed per action; needs `openapi-typescript`).
- Converted: `settings/actions.ts` (7 actions), `projects/comment-actions.ts` (3 actions). Same exports and result shapes.
  Old service-level tests for them were removed (authz now lives in, and is tested by, the backend); new thin mock tests added.
  Authz cases for comments dropped from `action-project-access.test.ts`.
- Pre-existing, unrelated: `access-inventory.test.ts` fails on `src/app/api/agent-teams/presets/route.ts` (unclassified route).
- Still importing services/Prisma: 21 action files, ~10 server pages/layouts, `src/lib/*` (15 files), contexts/hooks. Types
  such as `CommentWithOwner`/`SessionResponse` are still imported (type-only) from `@/services/*`; move them to `src/types`
  before deleting the services (Phase 9).

### 17.57 Phase 7e — all 23 server-action files now call FastAPI

Every `"use server"` file goes through `apiCall` (`src/lib/api-client.ts`); none imports a service or Prisma at runtime
(remaining `@/services/*` imports are `import type` only and move to `src/types` before Phase 9). Converted since §17.56:
settings, comments, documents (×2), task/idea activity, task source, dependencies, criteria, references, session,
project (×2), elaboration, stage-advance, research, ideas, proposals, proposal detail + drafts, idea claim/assign,
tasks (kanban), task detail, dashboard panels.

Backend additions that came with it:
- `POST /projects/{uuid}/proposals`: with `X-Foundry-Client: dashboard`, idea inputs must be assigned to the caller
  (400 "You can only create proposals from ideas assigned to you"); plain REST keeps the legacy permissive behaviour.
- `POST /tasks/{uuid}/release`: dashboard header records the `released` activity (the old action did).
- `GET /ideas/{uuid}/with-status`: idea detail with `derivedStatus`/`badgeHint` for the panel.

Design notes:
- Self-claim of a task/idea = `GET /auth/me` then `assign-user` with the caller's uuid (the Next side no longer decodes
  the session).
- Actions without a project uuid revalidate by route pattern (`revalidatePath("/projects/[uuid]/tasks", "page")`).
- `moveTaskToColumnAction` reads `blocked`/`blockers` (409) and `gateBlocked`/`unresolvedCriteria` (400) from `details`.
- Service-level authorization tests of the old actions (`action-project-access`, `project-create-access`) were removed:
  authorization is covered by backend pytest. `projects/[uuid]/__tests__/actions.test.ts` now pins only the response
  mapping.

Verification: backend 614 passed, ruff/mypy clean, goldens 113 passed; `tsc --noEmit` clean.
Not yet done: server pages/layouts and `src/lib/*` still call services/Prisma (94 UI files import them); no live
Next + FastAPI run; reject/close via REST require a non-empty `reviewNote` (the old action allowed an empty one).

### 17.58 Phase 7e — server pages, access guard and the `/api` cutover switch

- `projects/[uuid]/access-guard.ts` is now API-backed: `requireUserAuth()` (`GET /auth/me`), `requireProjectPageAccess()`
  (`GET /projects/{uuid}`, which already returns `accessLevel`), `canViewEntityInProject()` (`GET /entity-access/{type}/{uuid}`).
  401 → `/login`; 403/404 → `notFound()`.
- Pages converted: proposals list / new / detail, documents list / detail, activity, tasks (`tasks-page-content`),
  dashboard data. New backend reads: `GET /projects/{uuid}/documents/overview`, `/ideas/assigned-to-me`,
  `/activity/feed?take=` (actor names resolved), `GET /proposals/{uuid}/materialized`, `GET /entity-access/{type}/{uuid}`.
- Import-graph check (script over `src/`): no UI file (pages, components, contexts, hooks) reaches Prisma at runtime any
  more; only `src/lib/{auth*,api-key,uuid-resolver,stream-credentials,user-session,event-bus,redis,project-access-action,…}`
  remain, and those serve the legacy `src/app/api` handlers and `src/mcp`, which are Phase 9 deletions.
- Route parity: all 173 Next route handlers (method + path) have a FastAPI counterpart (229 FastAPI operations).
- `next.config.ts` rewrites `/api/:path*` to `FOUNDRY_API_URL` (build-time; `beforeFiles`, so it wins over the legacy
  handlers; middleware cookie renewal still runs first). Unset = legacy handlers.
- **Live check done** (Next dev on :18640 → FastAPI e2e container): login through the proxy, then 200 and no server-side
  errors for `/projects`, dashboard, dashboard/{idea}, tasks, tasks/{task}, proposals, proposals/new, proposals/{id},
  documents, documents/{id}, activity, graph, settings, with synthetic data rendered from the API. This caught a stale API
  image (404 on the new routes) before it reached a test.
- Still to do: `src/instrumentation` starts the legacy notification listener inside Next (must not run alongside the
  API's); client-side `CLI_SESSION_TRIGGER` import from `@/services/daemon-cli-lease` and the shared types move out of
  `@/services/*`; server actions were not driven through a browser (only the pages above were fetched); SSE through the
  Next rewrite is unverified (buffering / timeouts), a reverse proxy in front is the safer production topology.

### 17.59 Phase 7e — browser check of the server actions, instrumentation, shared constant

Headless Chrome (Playwright, driven from a scratch script; no repo dependency added) against Next dev → FastAPI e2e:
- New Idea dialog → idea exists via API (`fetch` through the `/api` rewrite).
- Idea panel "Assign to myself" → `claimIdeaAction` → assignee = the user, one `assigned` activity.
- Proposal page: "Add Document" → `addDocumentDraftAction` → draft listed by `/proposals/{id}/drafts`. "Submit for Review" stays
  disabled by the client-side checklist (2 errors), which is the existing gating, not an API failure.
- Kanban card → task panel (dependencies, activity, references, comments loaded through the converted actions) → "Assign to
  myself" → task `assigned`, one `assigned` activity.
- No console or page errors in any of these.
Also: `src/instrumentation.ts` skips the legacy notification listener when `FOUNDRY_API_URL` is set (FastAPI runs its own);
`CLI_SESSION_TRIGGER` moved to `src/lib/cli-session-trigger.ts` (re-exported by the service). Not turned into a repo suite yet:
the journeys live only in the scratch directory.

### 17.60 Full vitest re-run after the UI conversion

`npx vitest run src`: 403 files pass, 10 fail. Two were mine (old service/Prisma-mock tests of the converted
guard and activity page) and are rewritten against the `apiCall` mock: `projects/[uuid]/__tests__/access-guard.test.tsx`
(18 tests) and `activity/__tests__/user-avatars.test.tsx` (5 tests). The remaining 8 are unrelated to the migration:
four fail because `window.localStorage` is undefined in this Node/jsdom combination
(`group-expansion-preference`, `projects-page-lock`, `dashboard-view-preference`, `idea-tracker`), and four exercise
legacy code slated for Phase 9 (`install-local`, `postgres-upgrade`, `access-inventory`, `idea-completion-report`).
`tsc --noEmit` clean.

### 17.61 Phase 8 (first slice): the web + api topology runs from one command

- `backend/app/migrate.py` (`python -m app.migrate`), run by the new `backend/docker-entrypoint.sh` before uvicorn:
  waits for Postgres (~5 min), takes an advisory lock (replicas can start together), then **stamps `0001` when the
  database has `_prisma_migrations` and no `alembic_version`** (adoption, tables untouched) or runs
  `alembic upgrade head` (fresh or already-Alembic). `FOUNDRY_SKIP_MIGRATIONS=1` skips it for a one-off migration task.
  `tests/test_migrate.py`: fresh create + idempotent rerun; Prisma-state adoption keeps data.
- Root `Dockerfile` gained `web-builder` / `web` stages: UI-only image, no Prisma CLI, no PGlite, non-root, `FOUNDRY_API_URL`
  build arg required (it drives the `/api/*` rewrite). Legacy `development`/`builder`/`production` stages are unchanged.
- `docker-compose.fastapi.yml`: `web` (only published port) + `api` + `db` + `redis`. No secret has a default;
  `FOUNDRY_DB_PASSWORD`, `FOUNDRY_REDIS_PASSWORD`, `NEXTAUTH_SECRET` are required (`${VAR:?}`).
- Verified on a throwaway project: fresh DB migrated (`migrations upgraded`), all four services healthy, default login
  through the web port, project + idea created, `/projects` and `/settings` render, and the SSE stream delivered the
  idea-created event through the Next rewrite (unbuffered). Stack and volumes removed afterwards.
- e2e after the entrypoint change: the Prisma-seeded e2e DB is adopted (`migrations adopted`); goldens 113 passed; pytest 620 passed.
- Still Phase 8: CDK two-service layout, `install.sh` / `deploy/self-host` / npm packaging, CI workflows, docs rewrite,
  load/soak and security review. Not done: the legacy compose files and `docker-entrypoint.sh` still describe the monolith.

### 17.62 Phase 8: CI and the operator doc

- `.github/workflows/ci.yml`: the e2e job now also starts the FastAPI service (`up-api`) and runs goldens, determinism and
  MCP contract against it; a new `images` job checks that `docker-compose.fastapi.yml` fails without secrets and valid with
  them, then builds the `api` and `web` images. Workflow parses; **not run on GitHub** (no runner access from here).
- `docs/FASTAPI_DEPLOYMENT.md`: start-up, migration states (empty / Prisma-adopted / Alembic), moving an existing
  installation with rollback. Linked from `docker-compose.fastapi.yml`'s header through the plan; single-container docs unchanged.

### 17.63 Next rewrite proxy timeout (found while sizing the CDK change)

Next's production rewrite proxy aborts a proxied request after 30 s of socket inactivity by default
(`next/dist/server/lib/router-utils/proxy-request.js`, `proxyTimeout || 30000`; dev has no timeout, which is why the
earlier 12 s live check could not see it). The API's SSE heartbeat is also 30 s (`HEARTBEAT_S`), so streams could drop.
`next.config.ts` now sets `experimental.proxyTimeout` to 15 min. Verified on a production build (`next build` +
`next start`, rewrite to the e2e API): an idle `/api/events` stream stayed open for 80 s and delivered its 30 s heartbeats.
Not done: a control run without the setting, so "would have dropped" is read from the source, not observed.
The same source shows the proxy sets only `x-forwarded-host` and does not append `X-Forwarded-For`, so
`AUTH_TRUST_PROXY_HOPS` does not change when `web` sits in front of `api`.

### 17.64 Phase 8: CDK opt-in `backend=fastapi`

- `-c backend=fastapi` (default `legacy`, typo = synth error): one Fargate task, two containers. `Api` (backend image, `/api/health`
  container health check, DB/Redis env and Secrets Manager secrets as before, `NODE_ENV=production`) and `Web` (root Dockerfile
  target `web`, `FOUNDRY_API_URL=http://127.0.0.1:8000`, depends on `Api` HEALTHY). The target group is bound explicitly to
  `Web:8637` (CDK would otherwise pick the first container, `Api`). Task memory is split half/half.
- Checked by `cdk synth` only, in `alb`, `cloudfront` and legacy modes: legacy template equals the one from `HEAD` apart from the
  random bcrypt salt in the super-admin hash. **Not deployed** (no AWS account used) and `verify:modes` was not re-run (needs AWS credentials).
- Not done: separate migration task, per-container scaling (web and api scale together), `cdk diff` snapshot tests.
