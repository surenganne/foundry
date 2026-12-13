# CLAUDE.md — Foundry Project Guide

## What is Foundry

Foundry is an AI Agent & Human collaboration platform implementing the **AI-DLC (AI-Driven Development Lifecycle)** workflow. AI Agents (with fine-grained, configurable permissions) and humans work together through a shared Idea → Proposal → Document + Task → Execute → Verify → Done pipeline.

Core philosophy: **"Reversed Conversation"** — AI proposes, humans verify (not human prompt → AI execute).

## Tech Stack

- **Framework**: Next.js 15 (App Router, Turbopack for dev)
- **Language**: TypeScript 5 (strict mode)
- **Frontend**: React 19, Tailwind CSS 4, shadcn/ui (Radix UI), Plus Jakarta Sans + IBM Plex Mono
- **Database**: PostgreSQL 17, Prisma ORM 7
- **Cache/Pub-Sub**: Redis 7 (ioredis, optional — falls back to in-memory)
- **Testing**: Vitest 4
- **Auth**: OIDC (users), API Keys with `fnd_` prefix (agents), SuperAdmin (env-based bcrypt)
- **MCP**: `@modelcontextprotocol/sdk` (HTTP Streamable Transport)
- **Messages**: `next-intl` (English — `messages/en.json`)
- **Package Manager**: pnpm 9.15
- **Path alias**: `@/*` → `./src/*`

## Project Structure

```
src/
├── app/                # Next.js App Router
│ ├── (dashboard)/      # Main app layout (sidebar nav)
│ │ ├── projects/[uuid]/ # Project-scoped pages (tasks, ideas, proposals, docs)
│ │ └── settings/       # Agent API Key management, session management
│ ├── api/              # REST API routes + MCP endpoint
│ │ └── mcp/            # MCP HTTP streaming
│ ├── admin/            # SuperAdmin panel
│ └── login/            # OIDC / local login flow
├── lib/                # Core utilities (auth, prisma, api-response, uuid-resolver)
├── services/           # Business logic layer (all UUID-based)
├── mcp/                # MCP Server factory + permission-gated tool modules
├── components/ui/      # shadcn/ui primitives
├── contexts/           # React contexts
├── i18n/               # config.ts + request.ts (English-only)
└── types/              # TypeScript type definitions

prisma/
├── schema.prisma       # UUID-first Prisma schema
└── migrations/         # DB migrations

messages/
└── en.json             # English UI copy

public/
├── foundry-icon.svg    # Foundry logo mark
├── foundry-icon.png    # Rasterized Foundry logo
├── foundry-plugin/     # Embedded plugin bundle
└── skill/              # Standalone MCP skill documentation

docs/                   # Technical architecture, MCP, and deployment docs
packages/foundry-cdk/   # AWS CDK for deployment
```

## Key Commands

```bash
pnpm dev                # Dev server with Turbopack (:8637)
pnpm build              # Production build (runs prisma generate first)
pnpm lint               # ESLint
npx tsc --noEmit        # Type check
pnpm test               # Run tests (Vitest)
pnpm test:watch         # Run tests in watch mode
pnpm db:migrate:dev     # Create/run dev migration
pnpm db:generate        # Regenerate Prisma client (REQUIRED after schema changes)
pnpm db:push            # Push schema to DB without migration (dev only)
pnpm db:studio          # Prisma Studio GUI (:5555)
pnpm docker:db          # Start PostgreSQL + Redis via Docker
```

## Architecture Patterns

### UUID-First
All entities use UUIDs as public identifiers. Never expose database serial IDs.

### Service Layer
Business logic lives in `src/services/*.service.ts`. API routes and MCP tools both call service functions — never put business logic directly in routes or tools.

### Auth Context
Every request resolves to an `AuthContext` with `type` ("user" | "agent" | "super_admin"), `companyUuid`, and `actorUuid`. Agent API keys use the `fnd_` prefix and carry flat effective `Permission[]` bits (`{resource}:{action}`).

### MCP Server
The MCP endpoint at `POST /api/mcp` is stateless — each request authenticates via `fnd_` API Key and builds a per-request server instance gated by the agent's effective permission set.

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

1. **Prisma client stale after schema change**: Run `npx prisma generate` and restart the dev server.
2. **Multi-tenancy**: Scope every query by `companyUuid`.
3. **API Key format**: Keys start with `fnd_` prefix and are stored as SHA-256 hashes.
4. **Cross-platform dependencies**: Avoid native C/C++/Rust bindings without multi-platform prebuilds.
5. **Plugin shell scripts**: Keep `public/foundry-plugin/bin/*.sh` Bash 3.2 compatible for macOS.
