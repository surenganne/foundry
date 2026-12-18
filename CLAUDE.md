# CLAUDE.md — Foundry Project Guide

## What is Foundry

Foundry is an AI Agent & Human collaboration platform implementing the **AI-DLC (AI-Driven Development Lifecycle)** workflow. AI Agents (with fine-grained, configurable permissions) and humans work together through a shared Idea → Proposal → Document + Task → Execute → Verify → Done pipeline.

Core philosophy: **"Reversed Conversation"** — AI proposes, humans verify (not human prompt → AI execute).

## Tech Stack

- **API** (`api/`): Python 3.12, FastAPI, SQLAlchemy 2 (async) + asyncpg, Alembic, Pydantic 2; uv, ruff, mypy (strict), pytest
- **Database**: PostgreSQL 17
- **Cache/Pub-Sub**: Redis 7 (optional — the event bus falls back to in-memory)
- **Frontend** (`web/`): Next.js 15 (App Router, Turbopack for dev), UI only; React 19, TypeScript 5 (strict), Tailwind CSS 4, shadcn/ui (Radix UI), Plus Jakarta Sans + IBM Plex Mono
- **Frontend testing**: Vitest 4
- **Auth**: OIDC (users), API Keys with `fnd_` prefix (agents), SuperAdmin (env-based bcrypt)
- **MCP**: HTTP Streamable Transport served by the API at `POST /api/mcp`
- **Messages**: `next-intl` (English — `web/messages/en.json`)
- **Package manager**: pnpm 9.15 workspace (`web`, `cli`, `packages/*`); uv (api)
- **Path alias**: `@/*` → `web/src/*`

The Next.js app serves the UI and proxies every `/api/*` request to the FastAPI service (`web/next.config.ts` rewrite, address from `FOUNDRY_API_URL`, default `http://localhost:8000`). Browsers only talk to the UI origin.

## Project Structure

```
api/                    # FastAPI service (uv)
├── app/
│   ├── api/            # FastAPI routers (REST, SSE, MCP endpoint)
│   ├── services/       # Business logic layer (all UUID-based)
│   ├── repositories/   # Database access
│   ├── models/         # SQLAlchemy models
│   ├── auth/           # Auth context, API keys, OIDC, sessions, permissions, throttling
│   ├── core/           # Errors, response envelope, event bus, SSE, logging, Redis
│   ├── mcp/            # MCP server factory + permission-gated tool modules
│   ├── config.py       # Settings from environment variables
│   └── migrate.py      # Start-up migration runner (advisory-locked)
├── alembic/            # Schema migrations
├── tests/              # pytest suite
└── docker-entrypoint.sh

web/                    # Next.js UI (package `foundry-web`, UI only)
├── src/
│ ├── app/              # App Router
│ │ ├── (dashboard)/    # Main app layout (sidebar nav)
│ │ │ ├── projects/[uuid]/ # Project-scoped pages (tasks, ideas, proposals, docs)
│ │ │ └── settings/     # Agent API Key management, session management
│ │ ├── admin/          # SuperAdmin panel
│ │ └── login/          # OIDC / local login flow
│ ├── components/ui/    # shadcn/ui primitives
│ ├── contexts/         # React contexts
│ ├── lib/              # UI utilities and API client helpers
│ ├── i18n/             # config.ts + request.ts (English-only)
│ └── types/            # TypeScript type definitions
├── messages/en.json    # English UI copy
├── public/             # Logo, embedded plugin bundle, standalone skill docs
└── Dockerfile          # Web image (build context: repository root)

cli/                    # `foundry` agent CLI, its own npm package: foundry.mjs, daemon, login, mcp, agents, upgrade, update
packages/               # foundry-cdk (AWS CDK), agent integrations (dsh, hermes, pi, openclaw)
deploy/                 # self-host installer and Compose overlays
e2e/                    # Black-box API suite run against the docker stack
contract/               # Shared contracts (mcp-tools.json)
docs/                   # Architecture, MCP, deployment docs
.claude-plugin/ .agents/ plugins/   # Marketplace manifests and plugins (must stay at the repo root)
```

## Key Commands

```bash
# API (run from api/)
uv sync                       # Install dependencies
uv run pytest -q              # Tests
uv run ruff check .           # Lint
uv run ruff format --check .  # Formatting check
uv run mypy app tests alembic # Type check
uv run alembic upgrade head   # Apply migrations to $DATABASE_URL
uv run uvicorn app.main:app --reload   # API on :8000

# UI and CLI (run from the repository root; scripts delegate with `pnpm --filter`)
pnpm install            # Install the whole workspace
pnpm dev                # Web dev server with Turbopack (:8637)
pnpm build              # Web production build
pnpm lint               # ESLint (web)
pnpm typecheck          # tsc --noEmit (web)
pnpm test               # Vitest for web and cli (pnpm test:web / pnpm test:cli for one side)
pnpm test:watch         # Vitest in watch mode (web)

# Web image: docker build -f web/Dockerfile --build-arg FOUNDRY_API_URL=http://api:8000 -t foundry-web .   (context = repo root)
# CLI from a checkout: node cli/foundry.mjs <command>

# Full stack and end-to-end
scripts/stack.sh up            # web + api + db + redis; generates secrets into .env.stack
scripts/stack.sh dev           # db + redis in Docker, API and UI on the host with reload
e2e/run.sh up                  # Build and start the e2e stack with generated credentials
e2e/run.sh test                # Reset the seed, run the pytest suite against it
e2e/run.sh down                # Stop the stack and delete its volumes
```

## Architecture Patterns

### UUID-First
All entities use UUIDs as public identifiers. Never expose database serial IDs.

### Service Layer
Business logic lives in `api/app/services/`. API routers and MCP tools both call service functions — never put business logic directly in routers or tools. Database access goes through `api/app/repositories/`.

### Auth Context
Every request resolves to an `AuthContext` with `type` ("user" | "agent" | "super_admin"), `companyUuid`, and `actorUuid`. Agent API keys use the `fnd_` prefix and carry flat effective `Permission[]` bits (`{resource}:{action}`).

### Multi-Tenancy
Scope every query by `companyUuid`.

### MCP Server
The MCP endpoint at `POST /api/mcp` is stateless — each request authenticates via `fnd_` API Key and builds a per-request server instance gated by the agent's effective permission set.

### Migrations
Schema changes are Alembic revisions in `api/alembic/versions/`. The API container runs `python -m app.migrate` on start (advisory-locked, safe with several replicas); set `FOUNDRY_SKIP_MIGRATIONS=1` when migrations run as a separate task.

## Design System — Emerald Anvil & Obsidian

Foundry ships two themes via `next-themes` (`storageKey="foundry-theme"`):

- **Light Mode (Cool Stone & Forged Emerald)**:
  - Background `#F8FAFB`, Card `#FFFFFF`, Secondary `#ECEFF3`, Border `#DCE1E8`, Foreground `#151A23`
  - Primary `#047857` (Forged Emerald) with `#FFFFFF` foreground
- **Dark Mode (Obsidian & Forged Emerald)**:
  - Background `#0F1215`, Card `#171C20`, Secondary `#23292F`, Border `#2D343B`, Foreground `#ECF0F3`
  - Primary `#10B981` (Luminous Emerald) with `#042F23` foreground
- **Typography**: `Plus Jakarta Sans` (`--font-plus-jakarta-sans`) and `IBM Plex Mono` (`--font-ibm-plex-mono`)
- **UI Components**: Always use shadcn/ui primitives from `@/components/ui/*` and semantic Tailwind tokens (`bg-background`, `bg-card`, `text-foreground`, `bg-primary`, `border-border`).
- **UI Strings**: Keep all user-facing strings in `web/messages/en.json` and access via `useTranslations()` / `getTranslations()`.
- **IME Composition Guard**: Any `onKeyDown` handler treating `Enter` as submit/navigate must call `isImeComposing(e)` from `@/lib/ime` first.

## Common Pitfalls

1. **Multi-tenancy**: Scope every query by `companyUuid`.
2. **API Key format**: Keys start with `fnd_` prefix and are stored as SHA-256 hashes.
3. **Async everywhere in the API**: use the async SQLAlchemy session and `await` it; never call blocking I/O inside a request handler.
4. **`/api/*` proxy**: the UI needs the API reachable at `FOUNDRY_API_URL`; the production web image bakes the address in at build time, so rebuild it if the API moves.
5. **Secrets**: `NEXTAUTH_SECRET` signs session JWTs and must be identical on every API replica; never log or commit secrets or connection strings.
6. **Cross-platform dependencies**: Avoid native C/C++/Rust bindings without multi-platform prebuilds.
7. **Plugin shell scripts**: Keep `web/public/foundry-plugin/bin/*.sh` Bash 3.2 compatible for macOS.
