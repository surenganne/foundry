# Foundry Docker Images

Foundry ships as two container images built from this repository:

| Image | Build | Contents |
|---|---|---|
| web | `docker build -f web/Dockerfile --build-arg FOUNDRY_API_URL=http://api:8000 -t foundry-web:local .` (`web/Dockerfile`, context = repository root) | Next.js UI, listens on 8637, forwards `/api/*` to the API. |
| api | `docker build --target production -t foundry-api:local api` | FastAPI service, listens on 8000, applies migrations on start, runs as non-root uid 10001. |

PostgreSQL 17 and (optionally) Redis 7 run as separate containers. For the full topology, environment variables and AWS
deployment see [Deploying Foundry](DEPLOYMENT.md).

For a portable Linux or macOS + Docker Desktop deployment with PostgreSQL, private credentials, trusted-LAN HTTP, optional self-signed LAN HTTPS or a Cloudflare Named Tunnel, and backup/restore instructions, use the **[Self-host guide](SELF_HOST.md)**. It uses the isolated `deploy/self-host/` Compose files; the examples below are general, not hardened public-deployment defaults.

## Quick Start

**Existing PostgreSQL 16 volumes, including an older development database:** migrate before starting the PostgreSQL 17
default. Use the explicit [offline migration script and cutover instructions](POSTGRES_UPGRADE.md). The helper keeps
the original volume intact; ordinary Compose startup does not convert it. The script supports GNU/Linux and macOS host
tools (Bash 3.2, BSD stat and shasum). Native macOS CI mocks Docker; full Docker Desktop deployment/migration is not yet verified.

### Docker Compose (recommended)

The root `docker-compose.yml` builds both images and starts `web`, `api`, `db` (`postgres:17-alpine`) and `redis`
(`redis:7-alpine`). Three secrets are required and have no defaults:

```bash
export FOUNDRY_DB_PASSWORD=$(openssl rand -base64 24 | tr -d '/+=')
export FOUNDRY_REDIS_PASSWORD=$(openssl rand -base64 24 | tr -d '/+=')
export NEXTAUTH_SECRET=$(openssl rand -base64 32)
export COOKIE_SECURE=false      # only for plain-http local use
export DEFAULT_USER=YOUR_LOGIN_EMAIL DEFAULT_PASSWORD=YOUR_LONG_PASSPHRASE   # optional default login
docker compose up -d --build
```

Open http://localhost:8637 and log in with the `DEFAULT_USER` / `DEFAULT_PASSWORD` you set. Set `FOUNDRY_PORT` to publish
a different port.

**Existing PostgreSQL 16 installations:** PostgreSQL 17 cannot open a PostgreSQL 16 data volume. Do not simply change the image and restart against the existing volume. Keep the source on PostgreSQL 16, take a logical backup with `pg_dump`, and restore with `pg_restore` into a fresh volume on PostgreSQL 17 in an isolated Compose project before validating and planning cutover. Preserve the original volume, app signing material, and private configuration for recovery; never run `docker compose down -v` as an upgrade step. See the [self-host backup and restore guide](SELF_HOST.md#6-back-up-and-restore-safely).

> **HTTP-only deployments**: `COOKIE_SECURE` defaults to `true`. Set `COOKIE_SECURE=false` only for plain-http use such as internal network testing; with HTTPS keep it `true`.

### Docker Run (API against an existing PostgreSQL)

If you already run PostgreSQL 17, run the API image on its own and point a UI container (or `pnpm dev`) at it:

```bash
docker run -d --name foundry-api -p 8000:8000 \
  -e DATABASE_URL=postgresql://USER:PASSWORD@your-db-host:5432/foundry \
  -e NEXTAUTH_SECRET="$(openssl rand -base64 32)" \
  -e COOKIE_SECURE=false \
  foundry-api:local
```

> The example generates a fresh secret on every `docker run`, which logs all users out each time the container is recreated. For a stable deployment store the generated value in a secret manager and pass the same value on every run.

## Environment Variables

### Required (API)

| Variable | Description |
|---|---|
| `DATABASE_URL` | PostgreSQL connection string, `postgresql://user:password@host:port/dbname`. Alternatively set the individual `DB_*` variables below. |
| `NEXTAUTH_SECRET` | Secret for signing user and super-admin JWT session tokens. Set the same value on every replica. Generate with `openssl rand -base64 32`. See [JWT secret security](#jwt-secret-security). |

### Database (alternative to `DATABASE_URL`)

If `DATABASE_URL` is not set, the connection string is built from these variables:

| Variable | Description |
|---|---|
| `DB_HOST` | Database hostname. |
| `DB_PORT` | Port (default `5432`). |
| `DB_NAME` | Database name. |
| `DB_USERNAME` | Database user. |
| `DB_PASSWORD` | Database password (percent-encoded automatically). |

### Optional (API)

| Variable | Description |
|---|---|
| `REDIS_URL` | Redis connection string, `redis://[username:password@]host:port`. Alternatively `REDIS_HOST`, `REDIS_PORT`, `REDIS_USERNAME`, `REDIS_PASSWORD`. Without Redis the event bus is in-memory and single-instance only. |
| `NEXTAUTH_URL` | Public origin, used for cookies and OIDC redirects. |
| `COOKIE_SECURE` | `false` disables Secure cookies for plain-http use. Default is secure. |
| `DEFAULT_USER`, `DEFAULT_PASSWORD` | Default login (a development or demo path, not team SSO). |
| `SUPER_ADMIN_EMAIL`, `SUPER_ADMIN_PASSWORD_HASH` | `/admin` account; the password is a bcrypt hash. |
| `AUTH_TRUST_PROXY`, `AUTH_TRUST_PROXY_HOPS` | Trust `X-Forwarded-For` for login throttling (`true`, hops 1 to 16). Enable only behind a proxy chain you control. |
| `LOG_LEVEL` | Log verbosity (default `info`). |
| `FOUNDRY_API_DOCS` | `true` serves `/api/docs` and `/api/openapi.json`. Off by default. |
| `MAX_REQUEST_BODY_BYTES` | Largest accepted request body in bytes (default 16 MiB); larger requests get `413`. `0` disables the limit. |
| `DB_STATEMENT_TIMEOUT_MS` | Server-side cap per SQL statement (default `30000`); `0` disables it. |
| `DB_POOL_SIZE` / `DB_MAX_OVERFLOW` | Database connections per API process (defaults `10` / `5`). Keep `replicas x (pool + overflow)` below PostgreSQL `max_connections`. |
| `FOUNDRY_SKIP_MIGRATIONS` | `1` skips start-up migrations when they run as a separate task. |

### Web

| Variable | Description |
|---|---|
| `FOUNDRY_API_URL` | Address of the API (for example `http://api:8000`). Baked in at image build time and read at run time. |

## JWT secret security

`NEXTAUTH_SECRET` signs every user and super-admin session token. Anyone who knows it can forge sessions, so:

- Generate it with `openssl rand -base64 32` and keep it in a secret manager or a mode-600 env file, never in the compose file or a URL.
- Never use a published placeholder value.
- Use the same value on every API replica, and keep it stable across upgrades: rotating it logs every user out.

## Health checks

`GET /api/health` returns HTTP 200 with `{"status":"ok","database":"connected"}`, or HTTP 503 when the database is
unreachable. Both images define a container health check against it; `web` starts only after `api` is healthy.

## Data and backups

PostgreSQL data lives in the `foundry-data` volume and Redis data in `redis-data`. `docker compose down` keeps them;
`docker compose down -v` deletes them. Back up with `pg_dump` (see the [self-host backup guide](SELF_HOST.md#6-back-up-and-restore-safely)).
