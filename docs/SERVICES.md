# Starting and Stopping Foundry Services

This guide covers how to start, stop, inspect, and reset the services required to run Foundry in **Local Development**, **Docker**, and **Production**.

## Service Overview

| Service | Default Port | Required? | Notes |
| --- | --- | --- | --- |
| Foundry Web / API / MCP (`next`) | `8637` | Yes | App server and `/api/mcp` endpoint |
| PostgreSQL (`db`) or Embedded PGlite | `5432` (Postgres) / `5433` (PGlite) | Yes | Primary database |
| Redis (`redis`) | `6379` | Optional | Multi-instance SSE pub/sub; falls back to in-memory when `REDIS_URL` is unset |
| Foundry Agent Daemon (`foundry daemon`) | — (outbound SSE) | Optional | Runs on developer machines to wake local coding agents (Claude Code, Codex, Kiro, etc.) |

---

## 1. Local Development

### Option A: Embedded PGlite (No Docker Required)

Uses an embedded PostgreSQL instance (`pglite-server`) stored in `.pglite/` on port `5433` and the Next.js server on port `8637`.

**Start (dev mode with Turbopack):**
```bash
pnpm install
cp .env.example .env   # Point DATABASE_URL to localhost:5433 and set NEXTAUTH_SECRET; comment out REDIS_URL if not running Redis
pnpm db:generate
pnpm dev:local
```

**Start (production-like local build):**
```bash
pnpm build:local
pnpm start:local
```

**Stop:**
- Press `Ctrl+C` in the terminal running `pnpm dev:local` or `pnpm start:local`. The script's `EXIT`/`INT`/`TERM` trap automatically stops both Next.js and the embedded `pglite-server`.
- If a PGlite process was orphaned, check port `5433` and stop it:
  ```bash
  lsof -nP -iTCP:5433 -sTCP:LISTEN
  kill <PID>
  ```

**Reset local database (destructive):**
```bash
rm -rf .pglite
```

### Option B: Local App + Docker PostgreSQL & Redis

Runs PostgreSQL (`:5432`) and Redis (`:6379`) in Docker while running Next.js locally on `:8637`.

**Start:**
```bash
pnpm docker:db          # Starts db (5432) and redis (6379)
pnpm db:generate
pnpm db:migrate:dev
pnpm dev                # Starts Next.js on http://localhost:8637
```

**Stop:**
- Press `Ctrl+C` in the terminal running `pnpm dev`.
- Stop the Docker database and Redis containers:
  ```bash
  docker compose stop db redis    # Stop containers (preserves containers and data)
  # or
  docker compose down             # Stop and remove containers (preserves volumes)
  ```

### Local Agent Daemon (`foundry daemon`)

When running from a local checkout, invoke the CLI via `node foundry.mjs` (do **not** run `npm install -g foundry`, which installs an unrelated npm package).

| Action | Command |
| --- | --- |
| Run in foreground | `node foundry.mjs daemon` (`Ctrl+C` to stop) |
| Run detached (background) | `node foundry.mjs daemon -d` |
| Install & start boot service (`launchd` / `systemd`) | `node foundry.mjs daemon install` (add `-y` for non-interactive) |
| Check status | `node foundry.mjs daemon status` |
| View logs | `node foundry.mjs daemon logs` (or `tail -f ~/.foundry/daemon.log`) |
| Restart | `node foundry.mjs daemon restart` |
| Stop | `node foundry.mjs daemon stop` (use `--force` if a stale pidfile blocks stop) |
| Uninstall boot service | `node foundry.mjs daemon uninstall` |

For full daemon configuration and multi-agent setup, see [DAEMON.md](DAEMON.md).

---

## 2. Docker (Docker Compose)

### Full Stack (`app` + `db` + `redis`)

Uses `docker-compose.yml` with the `full` profile.

**Start:**
```bash
pnpm docker:up          # Equivalent to: docker compose --profile full up -d
```

**View logs / status:**
```bash
pnpm docker:logs        # Equivalent to: docker compose logs -f app
docker compose --profile full ps
```

**Stop:**
```bash
pnpm docker:down        # Equivalent to: docker compose --profile full down (keeps DB/Redis volumes)
```

**Stop and wipe all data (destructive):**
```bash
docker compose --profile full down -v
```

### Standalone Container (Embedded PGlite)

Uses `docker-compose.local.yml` (single `app` container with embedded PGlite, no external Postgres/Redis).

**Start:**
```bash
docker compose -f docker-compose.local.yml up -d
```

**Stop:**
```bash
docker compose -f docker-compose.local.yml down
```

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
docker compose -f deploy/self-host/docker-compose.yml logs -f app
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
