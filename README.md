<p align="center">
  <img src="web/public/foundry-icon.svg" alt="Foundry" width="84" height="84" />
</p>

<h1 align="center">Foundry</h1>

<p align="center">
  <strong>AI Agent &amp; Human Collaboration Platform for the AI-Driven Development Lifecycle (AI-DLC)</strong>
</p>

---

Foundry orchestrates AI coding agents and human teams through a structured **Idea → Proposal → Document + Task → Execute → Verify → Done** workflow. Built around the **Reversed Conversation** model—agents propose, plan, and execute while humans review, guide, and verify—Foundry provides shared state, fine-grained agent permissions, MCP tool integration, task DAGs, and multi-agent session observability.

## Visual Identity

Foundry ships with the **Emerald Anvil & Obsidian** design system across both light and dark modes, pairing **Plus Jakarta Sans** UI typography with **IBM Plex Mono** for technical and code surfaces.

| Light Mode (Cool Stone & Forged Emerald) | Dark Mode (Obsidian & Forged Emerald) |
| :---: | :---: |
| ![Foundry Light Mode](docs/screenshots/foundry-login-light.png) | ![Foundry Dark Mode](docs/screenshots/foundry-login-dark.png) |

## A worked example

These screens are one mock project, **Northwind Repairs**: a shop desk for booking a repair, writing the estimate, and tracking the job. The idea, proposal, and tasks were created only for the screenshots and then deleted.

| Ideas | Proposal | Tasks |
| :---: | :---: | :---: |
| ![Northwind Repairs ideas](docs/screenshots/foundry-example-ideas.png) | ![Repair booking proposal](docs/screenshots/foundry-example-proposal.png) | ![Repair task board](docs/screenshots/foundry-example-tasks.png) |

## Core Capabilities

- **AI-DLC Workflow Pipeline**: Track work seamlessly from raw Ideas through structured Proposals (with document and task drafts) into executable Task DAGs and verified deliverables.
- **Stateless MCP Server (`/api/mcp`)**: Connect Claude Code, Codex, Kiro, OpenCode, Pi, Hermes, and other MCP-compatible agents with permission-gated tools and `fnd_` API keys.
- **Fine-Grained Agent Authorization**: 15 granular `{resource}:{action}` permissions across Ideas, Proposals, Documents, Projects, and Tasks, backed by role presets (`developer_agent`, `pm_agent`, `admin_agent`).
- **Agent Sessions & Swarm Observability**: Track live sub-agent sessions, task check-ins, real-time SSE presence, and attributed activity streams.
- **Self-Hosted**: Deploy with Docker Compose (PostgreSQL 17, Redis 7) or AWS CDK (`packages/foundry-cdk`).

## Tech Stack

- **Backend**: Python 3.12, FastAPI, SQLAlchemy 2 (async) + asyncpg, Alembic; uv, ruff, mypy, pytest
- **Database**: PostgreSQL 17
- **Realtime & Caching**: Redis 7 (optional — falls back to an in-memory event bus)
- **MCP**: HTTP Streamable Transport at `POST /api/mcp`
- **Frontend**: Next.js 15 (App Router, Turbopack, UI only), React 19, TypeScript 5, Tailwind CSS 4, shadcn/ui (Radix UI), Plus Jakarta Sans & IBM Plex Mono
- **Testing**: pytest (backend), Vitest 4 (UI and CLI), pytest end-to-end suite (`e2e/`)

The Next.js app serves the UI and forwards every `/api/*` request to the FastAPI service.

## Quick Start

One script covers local use, development and a single-host production deployment. It needs Docker with Compose v2 and OpenSSL; secrets are generated once into `.env.stack` (git-ignored, mode 0600) and reused.

```bash
scripts/stack.sh up                      # build and start web + api + db + redis on http://localhost:8637
scripts/stack.sh up --url https://foundry.example.com   # same, behind your TLS proxy (secure cookies)
scripts/stack.sh logs | status | down    # `down --volumes` also deletes the data
```

The first run prints the default login (`admin@foundry.local`); the generated password is stored as `DEFAULT_PASSWORD` in `.env.stack`.

### Development

Prerequisites: Node.js 22+, pnpm 9.15+, Python 3.12+, [uv](https://docs.astral.sh/uv/), Docker.

```bash
scripts/stack.sh dev    # db + redis in Docker; API (:8000) and UI (:8637) on the host with hot reload; Ctrl+C stops both
```

### Other production targets

- LAN or tunnel self-hosting with optional HTTPS: `deploy/self-host/install-local.sh` ([docs/SELF_HOST.md](docs/SELF_HOST.md)).
- AWS (ECS Fargate behind ALB or CloudFront): `./install.sh` ([docs/DEPLOYMENT_MODES.md](docs/DEPLOYMENT_MODES.md)).
- Every setting: [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

For the agent daemon and per-environment start/stop instructions see [Starting and Stopping Services](docs/SERVICES.md).

### Foundry CLI

The `foundry` npm package is the agent CLI (daemon, login, MCP, agent onboarding, upgrade):

```bash
# Connect an AI coding agent
node cli/foundry.mjs agents add --agents claude
```

### Tests

```bash
# API (from api/)
uv run pytest -q
uv run ruff check . && uv run ruff format --check .
uv run mypy app tests alembic

# UI and CLI (from the repository root; scripts delegate to web/ and cli/ with pnpm --filter)
pnpm lint
pnpm typecheck
pnpm test           # web + cli (pnpm test:web / pnpm test:cli for one side)

# End to end: builds and starts the stack with generated credentials
e2e/run.sh up
e2e/run.sh test
e2e/run.sh down
```

## Project Structure

```
api/                    # FastAPI service
├── app/
│ ├── api/              # Routers (REST, SSE, /api/mcp)
│ ├── services/         # UUID-first business logic layer
│ ├── repositories/     # Database access
│ ├── models/           # SQLAlchemy models
│ ├── auth/             # Auth context, API keys, OIDC, permissions
│ ├── core/             # Errors, event bus, SSE, logging
│ └── mcp/              # Per-request MCP server and permission-gated tools
├── alembic/            # Schema migrations
└── tests/              # pytest suite
web/                    # Next.js UI (package foundry-web)
├── src/                # App Router, components, contexts, lib
├── messages/en.json    # English UI copy
├── public/             # Logo, embedded plugin bundle, standalone skill docs
└── Dockerfile          # Web image (build context: repository root)
cli/                    # Foundry CLI (npm package `foundry`): foundry.mjs, daemon and agent modules
packages/
├── foundry-cdk/        # AWS CDK deployment stack
├── foundry-dsh/        # DSH agent integration
├── foundry-hermes/     # Hermes agent integration
├── foundry-pi/         # Pi agent integration
└── openclaw-plugin/    # OpenClaw plugin
deploy/self-host/       # Self-host installer and Compose overlays
e2e/                    # End-to-end suite
contract/               # Shared contracts (MCP tool list)
docs/                   # Technical documentation & screenshots
```

## Documentation

- [Architecture Overview](docs/ARCHITECTURE.md)
- [Authentication & Workspaces](docs/AUTH.md)
- [Agent Permissions](docs/PERMISSIONS.md)
- [MCP Tools Reference](docs/MCP_TOOLS.md)
- [Daemon & Agent Presence](docs/DAEMON.md)
- [Starting and Stopping Services](docs/SERVICES.md)
- [Self-Hosting Guide](docs/SELF_HOST.md)
- [Deploying Foundry](docs/DEPLOYMENT.md)
- [Docker Deployment](docs/DOCKER.md)
- [AWS Deployment Modes](docs/DEPLOYMENT_MODES.md)
