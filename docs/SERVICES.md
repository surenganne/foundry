# Starting and Stopping Foundry Services

This guide covers how to start, stop, inspect, and reset the services required to run Foundry in **Local Development**, **Docker**, and **Production**.

## Service Overview

| Service | Default Port | Required? | Notes |
| --- | --- | --- | --- |
| Foundry Web (`web`, Next.js UI) | `8637` | Yes | The only published port; proxies `/api/*` (REST, SSE, MCP) to the API |
| Foundry API (`api`, FastAPI) | `8000` (internal) | Yes | REST API, SSE and the `/api/mcp` endpoint; health check at `/api/health` |
| PostgreSQL 17 (`db`) | `5432` | Yes | Primary database; schema managed by Alembic |
| Redis (`redis`) | `6379` | Optional | Multi-instance SSE pub/sub; falls back to in-memory when `REDIS_URL` is unset |
| Foundry Agent Daemon (`foundry daemon`) | — (outbound SSE) | Optional | Runs on developer machines to wake local coding agents (Claude Code, Codex, Kiro, etc.) |

---

## 1. Local Development

### Option A: Docker Compose (all services)

Builds and runs `web`, `api`, `db` and `redis` from the repository root `docker-compose.yml`. Compose refuses to start without the required secrets (`FOUNDRY_DB_PASSWORD`, `FOUNDRY_REDIS_PASSWORD`, `NEXTAUTH_SECRET`); see the header of `docker-compose.yml` for the exact exports.

**Start:**
```bash
pnpm stack:up           # Equivalent to: scripts/stack.sh up
```

**View logs / status:**
```bash
pnpm stack:logs         # Equivalent to: scripts/stack.sh logs
scripts/stack.sh status
```

**Stop:**
```bash
pnpm stack:down         # Equivalent to: scripts/stack.sh down (keeps DB/Redis volumes)
```

**Stop and wipe all data (destructive):**
```bash
docker compose down -v
```

The API container runs `python -m app.migrate` (Alembic, advisory-locked) before it starts serving, so the schema is created or upgraded automatically.

### Option B: Hot-reload UI + locally run API

Run PostgreSQL 17 (and optionally Redis) however you prefer, then run the API and the UI as separate processes. The Next.js dev server forwards `/api/*` to the API through the `FOUNDRY_API_URL` rewrite in `next.config.ts`.

**Start the API (`api/`, Python 3.12, managed with `uv`):**
```bash
cd api
uv sync
export DATABASE_URL=postgresql://foundry:<DB_PASSWORD>@localhost:5432/foundry
export NEXTAUTH_SECRET=<RANDOM_SECRET>
uv run python -m app.migrate                 # apply Alembic migrations
uv run uvicorn app.main:app --port 8000 --reload
```

**Start the UI:**
```bash
pnpm install
FOUNDRY_API_URL=http://localhost:8000 pnpm dev    # Next.js with Turbopack on http://localhost:8637
```

**Stop:** press `Ctrl+C` in each terminal, and stop any database containers you started.

### Local Agent Daemon (`foundry daemon`)

When running from a local checkout, invoke the CLI via `node cli/foundry.mjs` (do **not** run `npm install -g foundry`, which installs an unrelated npm package).

| Action | Command |
| --- | --- |
| Run in foreground | `node cli/foundry.mjs daemon` (`Ctrl+C` to stop) |
| Run detached (background) | `node cli/foundry.mjs daemon -d` |
| Install & start boot service (`launchd` / `systemd`) | `node cli/foundry.mjs daemon install` (add `-y` for non-interactive) |
| Check status | `node cli/foundry.mjs daemon status` |
| View logs | `node cli/foundry.mjs daemon logs` (or `tail -f ~/.foundry/daemon.log`) |
| Restart | `node cli/foundry.mjs daemon restart` |
| Stop | `node cli/foundry.mjs daemon stop` (use `--force` if a stale pidfile blocks stop) |
| Uninstall boot service | `node cli/foundry.mjs daemon uninstall` |

For full daemon configuration and multi-agent setup, see [DAEMON.md](DAEMON.md).

---

## 2. Docker (Docker Compose)

See Local Development, Option A for the commands to start, inspect and stop the stack with `docker-compose.yml`.

For image details, environment variables, and JWT secret persistence, see [DOCKER.md](DOCKER.md).

---

## 3. Production

### Self-Hosted (Linux / macOS via Docker Compose)

Self-hosted deployments use the compose stack under `deploy/self-host/` (see [SELF_HOST.md](SELF_HOST.md) for initial setup, TLS/tunnel exposure, and backups).

**Start / update:**
```bash
docker compose -f deploy/self-host/docker-compose.yml --env-file deploy/self-host/.env up -d
```

**Check status / logs:**
```bash
docker compose -f deploy/self-host/docker-compose.yml ps
docker compose -f deploy/self-host/docker-compose.yml logs -f api web
```

**Stop:**
```bash
docker compose -f deploy/self-host/docker-compose.yml down
```

### AWS Production (CDK / ECS Fargate)

AWS deployments are managed by `packages/foundry-cdk` (see [DEPLOYMENT_MODES.md](DEPLOYMENT_MODES.md) for `alb` vs `cloudfront` front doors).

**Deploy / start:**
```bash
./install.sh            # Interactive installer
# or via CDK directly:
pnpm cdk:build
pnpm cdk:deploy
```

**Pause / resume the ECS service (without destroying the stack or database):**
```bash
# Stop running tasks (scale to 0)
aws ecs update-service --cluster <CLUSTER_NAME> --service <SERVICE_NAME> --desired-count 0

# Resume tasks
aws ecs update-service --cluster <CLUSTER_NAME> --service <SERVICE_NAME> --desired-count 1
```

**Tear down the entire stack (destructive):**
```bash
pnpm cdk:destroy
```
