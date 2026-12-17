# Deploying Foundry

Foundry runs as two application containers plus PostgreSQL and Redis. The browser only talks to `web`; `web` forwards
every `/api/*` request (REST, SSE streams, MCP) to `api`. Agents, the daemon and the CLI use the same URLs and `fnd_`
API keys.

```
browser / agents ──► web :8637 (Next.js UI) ──/api/*──► api :8000 (FastAPI) ──► PostgreSQL 17, Redis 7 (optional)
```

| Service | Image | Notes |
|---|---|---|
| `web` | `web/Dockerfile` (build context: repository root) | UI only. The API address is baked in at build time (`FOUNDRY_API_URL`, a Next rewrite) and also read at run time; rebuild the image if `api` moves. |
| `api` | `api/Dockerfile` (target `production`) | FastAPI on uvicorn, runs as uid 10001, applies migrations on start, health check `GET /api/health`. |
| `db` | `postgres:17-alpine` | Data in a named volume. |
| `redis` | `redis:7-alpine` | Optional. Without `REDIS_URL` the API uses an in-memory event bus, which is single-instance only. |

Other guides: [Docker](DOCKER.md), [Self-host on Linux or macOS](SELF_HOST.md), [AWS deployment modes](DEPLOYMENT_MODES.md),
[PostgreSQL 16 to 17](POSTGRES_UPGRADE.md), [Starting and stopping services](SERVICES.md).

## Start with `scripts/stack.sh`

```bash
scripts/stack.sh up                                     # http://localhost:8637
scripts/stack.sh up --url https://foundry.example.com   # behind your TLS proxy: secure cookies, public origin
scripts/stack.sh up --port 9000                         # different published port
scripts/stack.sh logs | status | down                   # `down --volumes` deletes the data
```

On the first run the script generates `FOUNDRY_DB_PASSWORD`, `FOUNDRY_REDIS_PASSWORD`, `NEXTAUTH_SECRET` and a default
login into `.env.stack` (mode 600, git-ignored) and reuses them afterwards. Treat that file as a secret: keep it out of
version control and logs. `NEXTAUTH_SECRET` signs session JWTs, so changing it logs everyone out. For production put
the file's values in a secret manager and set `SUPER_ADMIN_EMAIL` with `SUPER_ADMIN_PASSWORD_HASH` (a bcrypt hash,
never the password) for the `/admin` account.

### Plain Docker Compose

The script is a thin wrapper over the root `docker-compose.yml` (`docker compose --env-file .env.stack ...`). To run
compose yourself, export `FOUNDRY_DB_PASSWORD`, `FOUNDRY_REDIS_PASSWORD` and `NEXTAUTH_SECRET` (none has a default, and
compose refuses to start without them), plus `COOKIE_SECURE=false` for plain-http local use or `FOUNDRY_PUBLIC_URL` for
an https origin, then `docker compose up -d --build`.

### Development

`scripts/stack.sh dev` runs the database and Redis in Docker (loopback ports 55432 and 56379) and the API and UI on the
host with hot reload. Prerequisites: Docker, uv, pnpm.

## Configuration

The API reads these environment variables (`api/app/config.py`).

| Variable | Purpose |
|---|---|
| `DATABASE_URL` | `postgresql://user:password@host:5432/dbname`. Only `sslmode` is honoured from the query string. Wins over the `DB_*` variables. |
| `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USERNAME`, `DB_PASSWORD` | Alternative to `DATABASE_URL`; credentials are percent-encoded when the connection string is assembled. Used by the AWS deployment. |
| `NEXTAUTH_SECRET` | Required. Signs user and super-admin session JWTs. Use the same value on every replica. |
| `NEXTAUTH_URL` | Public origin of the site, used for cookies and OIDC redirects. |
| `COOKIE_SECURE` | Only the literal `false` turns off Secure cookies (plain-http use). |
| `DEFAULT_USER`, `DEFAULT_PASSWORD` | Optional default login (a development or demo path, not team SSO). |
| `SUPER_ADMIN_EMAIL`, `SUPER_ADMIN_PASSWORD_HASH` | Optional `/admin` account; the password is a bcrypt hash. |
| `REDIS_URL` or `REDIS_HOST`, `REDIS_PORT`, `REDIS_USERNAME`, `REDIS_PASSWORD` | Optional Redis for multi-instance SSE fan-out. |
| `AUTH_TRUST_PROXY`, `AUTH_TRUST_PROXY_HOPS` | `true` makes login throttling trust `X-Forwarded-For`; hops (1 to 16, default 1) are counted from the right. Enable only behind a proxy chain you control. |
| `LOG_LEVEL` | Default `info`. |
| `FOUNDRY_API_DOCS` | `true` serves `/api/docs` and `/api/openapi.json`; off by default. |
| `MAX_REQUEST_BODY_BYTES` | Largest accepted request body in bytes (default 16 MiB); larger requests get `413`. `0` disables the limit. |
| `DB_STATEMENT_TIMEOUT_MS` | Server-side cap per SQL statement (default `30000`); `0` disables it. |
| `DB_POOL_SIZE` / `DB_MAX_OVERFLOW` | Database connections per API process (defaults `10` / `5`). Keep `replicas x (pool + overflow)` below PostgreSQL `max_connections`. |
| `NODE_ENV` | `production` by default; only `development` exposes raw 500 messages. |
| `FOUNDRY_SKIP_MIGRATIONS` | Set to `1` when migrations run as a separate one-off task. |

OIDC providers are configured per company in the admin UI, not through environment variables. See [Authentication](AUTH.md).

## Health

`GET /api/health` on either service returns `{"status":"ok","database":"connected"}` with HTTP 200, or HTTP 503 with
`"database":"disconnected"`. Compose starts `web` only after `api` is healthy.

## Migrations

The API container runs `python -m app.migrate` before it starts, under a PostgreSQL advisory lock, so several replicas
can start together.

| Database state | What happens |
|---|---|
| Empty | `alembic upgrade head` creates the schema. |
| Already under Alembic | `alembic upgrade head` applies pending revisions. |

Set `FOUNDRY_SKIP_MIGRATIONS=1` on the API when migrations run as a separate one-off task (for example before an ECS
rollout). The database must become reachable within about 5 minutes of container start, otherwise the container exits
non-zero.

## Upgrading

1. Back up the database with `pg_dump` and keep `NEXTAUTH_SECRET`; sessions and API keys survive an upgrade only with the same secret.
2. Build or pull the new `web` and `api` images and start `api` first. Check `GET /api/health`, then start `web`.
3. Migrations are forward-only. To roll back, restore the pre-upgrade dump into a separate project and validate it
   before switching; do not run older code against a migrated database.

PostgreSQL major-version changes are a separate procedure: see [PostgreSQL 16 to 17](POSTGRES_UPGRADE.md).

## AWS (CDK)

`packages/foundry-cdk` deploys Foundry to AWS with `./install.sh` (target `aws`, the default) or `pnpm cdk:deploy`;
`pnpm cdk:synth`, `pnpm cdk:diff` and `pnpm cdk:destroy` are the other entry points. It works with both the `alb` and
`cloudfront` modes described in [AWS deployment modes](DEPLOYMENT_MODES.md).

The service is one ECS Fargate task with two containers: `Web` (the load-balancer target, port 8637) and `Api` (port 8000,
health-checked; `Web` starts only after `Api` is healthy). `Web` reaches `Api` on `127.0.0.1:8000`. The database
credentials, `NEXTAUTH_SECRET`, the super-admin values and the Redis password stay in Secrets Manager and are injected
into `Api` as secrets. The service runs two tasks by default with a circuit breaker that rolls back failed deployments.

Migrations run in the `Api` entrypoint under the advisory lock, so a rolling deploy of two tasks is safe for additive
migrations. A destructive migration needs the one-off-task route: `FOUNDRY_SKIP_MIGRATIONS=1` on the service plus a
separate migration run first.

## Troubleshooting

| Symptom | Check |
|---|---|
| Compose exits with "set FOUNDRY_DB_PASSWORD" (or another secret) | Export all three required secrets in the same shell. |
| `api` restarts and logs "database not ready" | `db` is unreachable or the credentials differ from the ones the database was created with. An existing volume keeps its original role password. |
| Login works over https but not over http | Set `COOKIE_SECURE=false` for plain-http use only. |
| Everyone is logged out after a redeploy | `NEXTAUTH_SECRET` changed or differs between replicas. |
| `web` returns 502 for `/api/*` | `api` is not healthy or `FOUNDRY_API_URL` baked into the web image points elsewhere; rebuild `web`. |
| Live updates stall behind a proxy | Disable response buffering for `/api/events`, `/api/events/notifications` and `/api/mcp`. |
