# Running Foundry on the FastAPI backend

Two containers plus Postgres and Redis. The browser only talks to `web`; `web` forwards every `/api/*` request
(REST, SSE streams, MCP) to `api`. Agents, the daemon and the CLI keep using the same URLs and `fnd_` API keys.

```
browser / agents ──► web :8637 (Next.js UI) ──/api/*──► api :8000 (FastAPI) ──► Postgres 17, Redis 7
```

## Start it

```bash
export FOUNDRY_DB_PASSWORD=$(openssl rand -base64 24 | tr -d '/+=')
export FOUNDRY_REDIS_PASSWORD=$(openssl rand -base64 24 | tr -d '/+=')
export NEXTAUTH_SECRET=$(openssl rand -base64 32)   # signs session JWTs; changing it logs everyone out
export COOKIE_SECURE=false                          # only for plain-http local use
export DEFAULT_USER=you@example.test DEFAULT_PASSWORD=choose-a-long-passphrase   # optional default login
docker compose -f docker-compose.fastapi.yml up -d --build
```

Open `http://localhost:8637`. Compose refuses to start if the three secrets are missing; there are no defaults.
Keep the values in a secret manager or a mode-600 env file, never in the compose file, a URL or a log.
`FOUNDRY_PORT` changes the published port. Optional: `SUPER_ADMIN_EMAIL` with `SUPER_ADMIN_PASSWORD_HASH` (bcrypt hash,
never the password).

The web image bakes the API address in at build time (`FOUNDRY_API_URL`, a Next rewrite); rebuild it if `api` moves.

## Migrations

The API container runs `python -m app.migrate` before it starts, under a Postgres advisory lock, so several replicas
can start together.

| Database state | What happens |
|---|---|
| Empty | `alembic upgrade head` creates the schema |
| Created by the old Next.js/Prisma app (`_prisma_migrations`, no `alembic_version`) | **adopted**: `alembic stamp 0001`, tables and data untouched |
| Already under Alembic | `alembic upgrade head` |

Set `FOUNDRY_SKIP_MIGRATIONS=1` on the API when migrations run as a separate one-off task (for example before an ECS
rollout). The database must be reachable for about 5 minutes after start, then the container exits non-zero.

## Moving an existing installation

1. Back up the database (`pg_dump`). The adoption does not change the schema, but the backup is your rollback.
2. Point the new `api` at the same database and use the **same `NEXTAUTH_SECRET`**; existing sessions and API keys keep working.
3. Start `api`, check `GET /api/health`, then start `web`.
4. Rollback: stop `web`/`api` and start the previous image on the same database. The adoption only adds an
   `alembic_version` table.

## AWS (CDK)

`packages/foundry-cdk` deploys the FastAPI topology when synthesised with `-c backend=fastapi` (works with both `alb` and
`cloudfront` deploy modes). It is one ECS task with two containers: `Web` (the load-balancer target, :8637) and `Api`
(:8000, health-checked; `Web` starts only after `Api` is healthy). `Web` reaches `Api` on `127.0.0.1:8000`. Database and Redis
credentials stay in Secrets Manager. Without the flag the stack is the single Next.js container, as before.
Migrations run in the `Api` entrypoint under the advisory lock, so a rolling deploy of two tasks is safe for additive
migrations; a destructive migration still needs the one-off-task route (`FOUNDRY_SKIP_MIGRATIONS=1` plus a separate run).

## Not covered yet

`install.sh` and self-host scripts, the npm package, and HTTPS in front of `web` outside AWS are still
described by the single-container documents (`DOCKER.md`, `DEPLOYMENT_MODES.md`, `SELF_HOST.md`). See
`FASTAPI_MIGRATION_PLAN.md` §17.61–17.62 and Phase 8.
