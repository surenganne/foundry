<p align="center">
  <img src="public/foundry-icon.svg" alt="Foundry" width="84" height="84" />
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
- **Self-Hosted & Local-First**: Run locally with embedded PGlite or deploy with PostgreSQL 17, Redis 7, Docker Compose, or AWS CDK (`packages/foundry-cdk`).

## Tech Stack

- **Framework**: Next.js 15 (App Router, Turbopack), React 19, TypeScript 5
- **Styling & UI**: Tailwind CSS 4, shadcn/ui (Radix UI), Plus Jakarta Sans & IBM Plex Mono
- **Database**: PostgreSQL 17 (or embedded PGlite for local dev), Prisma ORM 7
- **Realtime & Caching**: Redis 7 (`ioredis`, optional — falls back to in-memory event bus)
- **MCP**: `@modelcontextprotocol/sdk` (HTTP Streamable Transport)
- **Testing**: Vitest 4

## Quick Start

### Prerequisites

- Node.js 22+
- pnpm 9.15+
- PostgreSQL 17 (via Docker Compose or local installation)

### Local Development

**Option A — Embedded PGlite (no Docker required):**

```bash
pnpm install
cp .env.example .env    # Set DATABASE_URL to localhost:5433, generate NEXTAUTH_SECRET, and comment out REDIS_URL
pnpm db:generate
pnpm dev:local          # Starts PGlite (:5433) + Next.js (:8637); Ctrl+C stops both
```

**Option B — Docker PostgreSQL + Redis:**

```bash
# Install dependencies
pnpm install

# Start PostgreSQL and Redis via Docker
pnpm docker:db

# Copy environment template and configure values
cp .env.example .env

# Generate Prisma client and apply migrations
pnpm db:generate
pnpm db:migrate:dev

# Start the development server on http://localhost:8637
pnpm dev
# Stop: Ctrl+C in the dev terminal, then `docker compose down` to stop DB & Redis
```

For full start/stop instructions across Local, Docker, and Production (including the agent daemon), see [Starting and Stopping Services](docs/SERVICES.md).

### Foundry CLI

Foundry includes the `foundry` CLI (`foundry.mjs`) for local server startup, daemon management, and agent onboarding:

```bash
# Start Foundry locally
node foundry.mjs start

# Connect an AI coding agent
node foundry.mjs agents add --agents claude
```

## Project Structure

```
src/
├── app/                # Next.js App Router pages, API routes, and /api/mcp
├── components/         # shadcn/ui primitives and feature components
├── contexts/           # React contexts (auth, notifications, locale)
├── lib/                # Auth, permissions, Prisma client, SSE, utilities
├── mcp/                # Per-request MCP server and permission-gated tools
└── services/           # UUID-first business logic layer
cli/                    # Foundry CLI & daemon modules
packages/
├── foundry-cdk/        # AWS CDK deployment stack
├── foundry-dsh/        # DSH agent integration
├── foundry-hermes/     # Hermes agent integration
├── foundry-pi/         # Pi agent integration
└── openclaw-plugin/    # OpenClaw plugin
public/
├── foundry-icon.svg    # Foundry brand mark
├── foundry-plugin/     # Embedded agent plugin assets
└── skill/              # Standalone MCP skill documentation
docs/                   # Technical documentation & screenshots
prisma/                 # Prisma schema and migrations
```

## Documentation

- [Architecture Overview](docs/ARCHITECTURE.md)
- [Authentication & Workspaces](docs/AUTH.md)
- [Agent Permissions](docs/PERMISSIONS.md)
- [MCP Tools Reference](docs/MCP_TOOLS.md)
- [Daemon & Agent Presence](docs/DAEMON.md)
- [Starting and Stopping Services](docs/SERVICES.md)
- [Self-Hosting Guide](docs/SELF_HOST.md)
- [Docker Deployment](docs/DOCKER.md)
- [Deployment Modes](docs/DEPLOYMENT_MODES.md)

## Scripts

```bash
pnpm dev                # Start development server (:8637)
pnpm build              # Production build (runs prisma generate first)
pnpm lint               # Run ESLint
npx tsc --noEmit        # TypeScript type check
pnpm test               # Run Vitest unit & component tests
pnpm test:coverage      # Run tests with coverage report
```
