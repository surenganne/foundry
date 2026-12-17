# CLAUDE.md — Foundry Project Guide

## What is Foundry

Foundry is an AI Agent & Human collaboration platform implementing the **AI-DLC (AI-Driven Development Lifecycle)** workflow. AI Agents (with fine-grained, configurable permissions) and humans work together through a shared Idea → Proposal → Document + Task → Execute → Verify → Done pipeline.

Core philosophy: **"Reversed Conversation"** — AI proposes, humans verify (not human prompt → AI execute).

## Tech Stack

- **Backend** (`backend/`): Python 3.12, FastAPI, SQLAlchemy 2 (async) + asyncpg, Alembic, Pydantic 2; uv, ruff, mypy (strict), pytest
- **Database**: PostgreSQL 17
- **Cache/Pub-Sub**: Redis 7 (optional — the event bus falls back to in-memory)
- **Frontend** (`src/`): Next.js 15 (App Router, Turbopack for dev), UI only; React 19, TypeScript 5 (strict), Tailwind CSS 4, shadcn/ui (Radix UI), Plus Jakarta Sans + IBM Plex Mono
- **Frontend testing**: Vitest 4
- **Auth**: OIDC (users), API Keys with `fnd_` prefix (agents), SuperAdmin (env-based bcrypt)
- **MCP**: HTTP Streamable Transport served by the backend at `POST /api/mcp`
- **Messages**: `next-intl` (English — `messages/en.json`)
- **Package manager**: pnpm 9.15 (UI, CLI, packages); uv (backend)
- **Path alias**: `@/*` → `./src/*`

The Next.js app serves the UI and proxies every `/api/*` request to the FastAPI service (`next.config.ts` rewrite, address from `FOUNDRY_API_URL`, default `http://localhost:8000`). Browsers only talk to the UI origin.

## Project Structure

```
backend/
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

src/                    # Next.js UI
├── app/                # App Router
│ ├── (dashboard)/      # Main app layout (sidebar nav)
│ │ ├── projects/[uuid]/ # Project-scoped pages (tasks, ideas, proposals, docs)
│ │ └── settings/       # Agent API Key management, session management
│ ├── admin/            # SuperAdmin panel
│ └── login/            # OIDC / local login flow
├── components/ui/      # shadcn/ui primitives
├── contexts/           # React contexts
├── lib/                # UI utilities and API client helpers
├── i18n/               # config.ts + request.ts (English-only)
└── types/              # TypeScript type definitions

cli/                    # `foundry` agent CLI: daemon, login, mcp, agents, upgrade, update
packages/               # foundry-cdk (AWS CDK), agent integrations (dsh, hermes, pi, openclaw)
deploy/                 # self-host installer and Compose overlays
e2e/                    # Black-box API suite run against the docker stack
contract/               # Shared contracts (mcp-tools.json)
messages/en.json        # English UI copy
public/                 # Logo, embedded plugin bundle, standalone skill docs
docs/                   # Architecture, MCP, deployment docs
```

## Key Commands

```bash
# Backend (run from backend/)
uv sync                       # Install dependencies
uv run pytest -q              # Tests
uv run ruff check .           # Lint
uv run ruff format --check .  # Formatting check
uv run mypy app tests alembic # Type check
uv run alembic upgrade head   # Apply migrations to $DATABASE_URL
uv run uvicorn app.main:app --reload   # API on :8000

# UI (run from the repository root)
pnpm dev                # Dev server with Turbopack (:8637)
pnpm build              # Production build
pnpm lint               # ESLint
npx tsc --noEmit        # Type check
pnpm test               # Vitest
pnpm test:watch         # Vitest in watch mode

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
Business logic lives in `backend/app/services/`. API routers and MCP tools both call service functions — never put business logic directly in routers or tools. Database access goes through `backend/app/repositories/`.

### Auth Context
Every request resolves to an `AuthContext` with `type` ("user" | "agent" | "super_admin"), `companyUuid`, and `actorUuid`. Agent API keys use the `fnd_` prefix and carry flat effective `Permission[]` bits (`{resource}:{action}`).

### Multi-Tenancy
Scope every query by `companyUuid`.

### MCP Server
The MCP endpoint at `POST /api/mcp` is stateless — each request authenticates via `fnd_` API Key and builds a per-request server instance gated by the agent's effective permission set.

### Migrations
Schema changes are Alembic revisions in `backend/alembic/versions/`. The API container runs `python -m app.migrate` on start (advisory-locked, safe with several replicas); set `FOUNDRY_SKIP_MIGRATIONS=1` when migrations run as a separate task.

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
- **UI Strings**: Keep all user-facing strings in `messages/en.json` and access via `useTranslations()` / `getTranslations()`.
- **IME Composition Guard**: Any `onKeyDown` handler treating `Enter` as submit/navigate must call `isImeComposing(e)` from `@/lib/ime` first.

## Common Pitfalls

1. **Multi-tenancy**: Scope every query by `companyUuid`.
2. **API Key format**: Keys start with `fnd_` prefix and are stored as SHA-256 hashes.
3. **Async everywhere in the backend**: use the async SQLAlchemy session and `await` it; never call blocking I/O inside a request handler.
4. **`/api/*` proxy**: the UI needs the API reachable at `FOUNDRY_API_URL`; the production web image bakes the address in at build time, so rebuild it if the API moves.
5. **Secrets**: `NEXTAUTH_SECRET` signs session JWTs and must be identical on every API replica; never log or commit secrets or connection strings.
6. **Cross-platform dependencies**: Avoid native C/C++/Rust bindings without multi-platform prebuilds.
7. **Plugin shell scripts**: Keep `public/foundry-plugin/bin/*.sh` Bash 3.2 compatible for macOS.
