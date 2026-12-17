> 

# Project Foundry - Technical Architecture

**Version**: 2.0
**Updated**: 2026-02-18

---

## 1. System Overview

### 1.1 Positioning

Foundry is a platform for AI Agent and human collaboration, implementing the AI-DLC (AI-Driven Development Lifecycle) methodology. The core philosophy is **Reversed Conversation**: AI proposes, humans verify.

### 1.2 Core Capabilities

| Capability | Description |
|-----|------|
| **Knowledge Base** | Project context storage and querying |
| **Task Management** | Task CRUD, status transitions, Kanban, **Task DAG dependencies** |
| **Assignment Mechanism** | Flexible Idea/Task assignment, supporting human and Agent collaboration |
| **Proposal Approval** | PM Agent creates proposals, humans/Admin approve |
| **MCP Server** | 50+ tools, Agents connect via MCP protocol (Public/Session/Developer/PM/Admin) |
| **Activity Stream** | Real-time tracking of all participant actions (with Session attribution) |
| **Notification System** | In-app notifications with SSE push, preference controls, MCP tools for agents |
| **Session Observability** | Agent Session + Task Checkin, Kanban/Task Detail displays active Workers in real-time |
| **Foundry Plugin** | Claude Code plugin, automating Session lifecycle (create/heartbeat/close) |
| **Task DAG** | Task dependency modeling, cycle detection, @xyflow/react + dagre visualization |
| **Global Search** | Unified search across 6 entity types with scope filtering and Cmd+K UI ([details](./SEARCH.md)) |

### 1.3 Participants

```
┌─────────────────────────────────────────────────────────────────────┐
│                         Foundry Platform                              │
└─────────────────────────────────────────────────────────────────────┘
        ↑               ↑               ↑               ↑
        │               │               │               │
   ┌────┴────┐    ┌─────┴─────┐   ┌─────┴─────┐   ┌─────┴─────┐
   │  Human  │    │ Agent w/  │   │ Agent w/  │   │ Agent w/  │
   │         │    │ PM perms  │   │ Dev perms │   │Admin perms│
   └─────────┘    └───────────┘   └───────────┘   └───────────┘
   Web UI access   Claude Code     Claude Code     Claude Code
   Approve proposals Propose tasks  Execute tasks  Proxy approval
```

**Agent Permission Model**:

Agents are no longer locked into three fixed roles. Each Agent carries a **permission set** built from 5 resources (`idea`, `proposal`, `document`, `project`, `task`) × 3 actions (`read`, `write`, `admin`) = 15 bits. The UI offers three **presets** plus a **Custom** option:

- **Developer preset** (`developer_agent`): all `*:read` + `task:write` — execute tasks, report work, submit for verification.
- **PM preset** (`pm_agent`): Developer preset + `idea:write`, `proposal:write`, `document:write`, `project:write` — requirements analysis, task breakdown, proposal creation.
- **Admin preset** (`admin_agent`): all 15 bits — proxy human actions such as approving Proposals, verifying Tasks, managing Projects. (Warning: dangerous permissions.)
- **Custom**: any combination of the 15 bits (e.g. a read-only auditor, or a PM that can also verify its own tasks).

See §6.3 for the authoritative preset-to-permission table and the effective-permission computation — `compute_effective_permissions(roles, custom)` in `api/app/auth/permissions.py`, which returns the union of every preset expansion and any custom permission bits.

---

## 2. Tech Stack

### 2.1 Core Technology Choices

| Layer | Technology | Version | Rationale |
|---|------|------|---------|
| **API framework** | FastAPI (Python, uvicorn) | 0.115+ | Async REST, SSE and MCP endpoints |
| **Language** | Python 3.12 (API), TypeScript 5 (UI, CLI) | - | Typed code on both sides |
| **ORM** | SQLAlchemy 2 (async) + asyncpg | 2.x | Explicit queries, async I/O, no database foreign key constraints by design |
| **Migrations** | Alembic | 1.13+ | Versioned schema migrations, run on API start-up |
| **Database** | PostgreSQL | 17 | Reliable, JSON support, future pgvector extensibility |
| **Web UI** | Next.js (App Router, React 19) | 15.x | UI-only; proxies `/api/*` to the API |
| **UI Components** | shadcn/ui | - | Based on Radix, customizable, elegant |
| **Styling** | Tailwind CSS | 4.x | Atomic CSS, rapid development |
| **Auth** | OIDC (PyJWT) for users, `fnd_` API keys for agents, bcrypt for the super admin | - | Company-scoped OIDC, hashed agent keys |
| **MCP** | Python MCP server (`api/app/mcp`) over HTTP | - | Stateless per-request server gated by agent permissions |
| **Cache/Pub-Sub** | Redis (redis-py) | 7.x | Cross-instance SSE event delivery via ElastiCache Serverless; optional |
| **Containerization** | Docker Compose | - | `web` + `api` + `db` + `redis` |

### 2.2 Development Tools

| Tool | Purpose |
|-----|------|
| pnpm | UI / CLI package management |
| uv | Python dependency management for `api/` |
| ESLint + Prettier | UI code standards |
| Ruff + mypy | API code standards and type checking |
| Vitest | UI unit testing |
| pytest | API unit and integration testing (`api/tests`) |
| Playwright | E2E testing |

---

## 3. System Architecture

### 3.1 Overall Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│                         Clients                                 │
├──────────────────┬──────────────────┬───────────────────────────┤
│    Web Browser   │    PM Agent      │    Personal Agent         │
│    (Human)       │    (Claude Code) │    (Claude Code)          │
└────────┬─────────┴────────┬─────────┴─────────┬─────────────────┘
         │                  │                   │
         │ HTTPS            │ MCP/HTTP          │ MCP/HTTP
         │                  │                   │
┌────────▼──────────────────▼───────────────────▼─────────────────┐
│              Web (Next.js, UI only, port 8637)                  │
│  - Server Components + Server Actions (human frontend)          │
│  - Edge middleware (OIDC token renewal, redirects)              │
│  - Rewrite: /api/* (REST, SSE, MCP) -> API (FOUNDRY_API_URL)    │
└─────────────────────────────┬───────────────────────────────────┘
                              │ HTTP
┌─────────────────────────────▼───────────────────────────────────┐
│                     API (FastAPI, port 8000)                    │
│  ┌──────────────────────────────────────────────────────────┐   │
│  │                    Middleware Layer                       │   │
│  │  - Request id + path-only access logging                 │   │
│  │  - OIDC / session cookie authentication (Human)          │   │
│  │  - API Key authentication (Agent)                        │   │
│  │  - Auth throttling                                       │   │
│  └──────────────────────────────────────────────────────────┘   │
│  ┌──────────────────────────────────────────────────────────┐   │
│  │                  Routers (api/app/api)                │   │
│  │  /api/projects/*   /api/ideas/*      /api/documents/*    │   │
│  │  /api/tasks/*      /api/proposals/*  /api/agents/*       │   │
│  │  /api/auth/*       /api/events (SSE) /api/mcp (MCP HTTP) │   │
│  └──────────────────────────────────────────────────────────┘   │
│  ┌──────────────────────────────────────────────────────────┐   │
│  │               Service Layer (api/app/services)        │   │
│  │  projects, ideas, documents, tasks, proposals, comments, │   │
│  │  agents, activity, assignment, notifications, sessions   │   │
│  └──────────────────────────────────────────────────────────┘   │
│  ┌──────────────────────────────────────────────────────────┐   │
│  │       Data Access (SQLAlchemy async + asyncpg)            │   │
│  │       models: api/app/models · Alembic migrations     │   │
│  └──────────────────────────────────────────────────────────┘   │
└──────────────┬──────────────────────────────┬───────────────────┘
               │                              │
     ┌─────────▼─────────┐          ┌─────────▼─────────┐
     │    PostgreSQL     │          │  Redis (optional) │
     │    Database       │          │  SSE pub/sub      │
     └───────────────────┘          └───────────────────┘
```

### 3.2 Router-Service-Data Architecture

Foundry adopts a classic layered architecture with clear separation of concerns:

```
┌─────────────────────────────────────────────────────────────────┐
│                    Router Layer                                  │
│                    (FastAPI routers)                             │
│  ┌──────────────────────────────────────────────────────────┐   │
│  │  Responsibilities:                                       │   │
│  │  - Request/response handling                             │   │
│  │  - Auth/authorization checks (FastAPI dependencies)      │   │
│  │  - Parameter validation                                  │   │
│  │  - Calling the Service layer                             │   │
│  │  - Response formatting                                   │   │
│  └──────────────────────────────────────────────────────────┘   │
│  Code location: api/app/api/*.py (MCP tools: api/app/mcp)│
└─────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────┐
│                    Service Layer                                 │
│                    (Business Logic)                              │
│  ┌──────────────────────────────────────────────────────────┐   │
│  │  Responsibilities:                                       │   │
│  │  - Business logic implementation                         │   │
│  │  - Data querying and transformation                      │   │
│  │  - Transaction management                                │   │
│  │  - Cross-entity operation coordination                   │   │
│  │  - State machine validation                              │   │
│  └──────────────────────────────────────────────────────────┘   │
│  Code location: api/app/services/*.py                       │
└─────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────┐
│                    Data Layer                                    │
│                    (SQLAlchemy 2 async)                          │
│  ┌──────────────────────────────────────────────────────────┐   │
│  │  Responsibilities:                                       │   │
│  │  - Table mapping (declarative models)                    │   │
│  │  - Tenant-scoped repository base                         │   │
│  │  - Connection pool management                            │   │
│  └──────────────────────────────────────────────────────────┘   │
│  Code location: api/app/models/schema.py, api/app/db.py, │
│                 api/app/repositories/base.py                 │
└─────────────────────────────────────────────────────────────────┘
```

#### Service Layer Modules

| Service | File | Responsibility |
|-----|------|------|
| Projects | `projects.py` | Project CRUD |
| Ideas | `ideas.py`, `idea_status.py` | Idea CRUD + status transitions + assignment |
| Tasks | `tasks.py` | Task CRUD + status transitions + assignment |
| Documents | `documents.py` | Document CRUD |
| Proposals | `proposals.py` | Proposal CRUD + approval workflow |
| Agents | `agents.py` | Agent + API Key management |
| Comments | `comments.py` | Polymorphic comments |
| Activity | `activity.py` | Activity logging (including assignment/release records) |
| Assignment | `assignment.py` | Agent self-service queries (my tasks, available, unblocked) |
| Notifications | `notifications.py` | Notification CRUD, preferences, SSE event emission |
| Notification listener | `notification_listener.py` | Activity -> Notification mapping, recipient resolution |
| Agent sessions | `agent_sessions.py` | Agent Session CRUD + Task Checkin/Checkout + heartbeat |
| Search | `search.py` | Unified search across entity types |

All modules live in `api/app/services/`.

#### Code Examples

**Router (`api/app/api/search.py`, abridged)**:
```python
router = APIRouter()
AuthDep = Annotated[AuthContext, Depends(require_auth)]

@router.get("/search")
async def search(request: Request, session: SessionDep, auth: AuthDep) -> JSONResponse:
    if not isinstance(auth, UserAuthContext | AgentAuthContext):
        return errors.forbidden("Authenticated company actor is required")
    q = request.query_params.get("q")
    if not q or js_trim(q) == "":
        return errors.bad_request("Query parameter 'q' is required and cannot be empty")
    return success(await svc.search(session, auth, js_trim(q), "global", None, None, 20))
```

**Service and data access (`api/app/services/search.py`, abridged)**:
```python
async def _search_type(session, kind, company_uuid, query, project_uuids, group_uuid, group_clause, limit):
    model, body, status_col = _PROJECT_SCOPED[kind]
    where = [
        model.companyUuid == company_uuid,  # UUID-based, tenant-scoped query
        or_(_like(model.title, query), _like(getattr(model, body), query)),
        model.projectUuid.in_(project_uuids),
    ]
    total = await session.scalar(select(func.count()).select_from(model).where(*where)) or 0
    rows = (await session.scalars(select(model).where(*where).order_by(model.updatedAt.desc()).limit(limit))).all()
    return rows, total
```

### 3.3 Frontend Architecture: Server Components + Server Actions

The web app is UI only. It uses the Next.js 15 React Server Components (RSC) and Server Actions architecture to maximize server-side rendering and reduce client-side JavaScript, and it reaches all data through the FastAPI API.

```
┌─────────────────────────────────────────────────────────────────┐
│                    Server Components (Page layer)                │
│  ┌──────────────────────────────────────────────────────────┐   │
│  │  Responsibilities:                                       │   │
│  │  - Server-side data fetching (API client, web/src/lib/       │   │
│  │    api-client.ts, forwarding the auth cookies)           │   │
│  │  - Server-side HTML rendering                            │   │
│  │  - Passing data to Client Components                     │   │
│  └──────────────────────────────────────────────────────────┘   │
│  Code location: web/src/app/(dashboard)/**/page.tsx                 │
└─────────────────────────────────────────────────────────────────┘
                              │
              ┌───────────────┼───────────────┐
              ▼               ▼               ▼
┌─────────────────┐  ┌─────────────────┐  ┌─────────────────────────┐
│ Client Components│  │ Server Actions  │  │   Browser fetch / SSE   │
│ (Interactive)    │  │ (Data mutation) │  │   (same-origin /api/*)  │
│                  │  │                 │  │                         │
│ *-actions.tsx    │  │ actions.ts      │  │ proxied to the API      │
│ *-form.tsx       │  │                 │  │ by the Next.js rewrite  │
│ Uses useTransition│  │ "use server"    │  │                         │
└────────┬─────────┘  └────────┬────────┘  └────────────┬────────────┘
         │                     │                        │
         └─────────────────────┼────────────────────────┘
                               ▼
                    ┌─────────────────────┐
                    │  FastAPI API        │
                    └─────────────────────┘
```

#### Data Flow Patterns

**Reading data (Server Components)**:
```
URL request -> Server Component -> API client (cookies forwarded) -> FastAPI router -> Service -> PostgreSQL -> Render HTML
```

**Writing data (Server Actions)**:
```
User action -> Client Component -> Server Action -> API client -> FastAPI router -> Service -> PostgreSQL -> revalidatePath
```

#### File Organization Pattern

Each feature page follows this file structure:

```
projects/[uuid]/tasks/[taskUuid]/
├── page.tsx           # Server Component (data fetching + rendering)
├── actions.ts         # Server Actions (data mutation)
├── task-actions.tsx   # Client Component (interactive buttons)
└── task-form.tsx      # Client Component (form)
```

#### Code Examples

**Server Component (page.tsx)**:
```typescript
// Server component: fetches data from the API
import { apiCall } from "@/lib/api-client";
import { TaskActions } from "./task-actions";

export default async function TaskPage({ params }: PageProps) {
  const { taskUuid } = await params;
  const result = await apiCall<Task>(`/tasks/${taskUuid}`);
  if (!result.ok) notFound();

  return (
    <div>
      <h1>{result.data.title}</h1>
      <TaskActions taskUuid={taskUuid} status={result.data.status} />
    </div>
  );
}
```

**Server Action (actions.ts)**:
```typescript
"use server";

import { revalidatePath } from "next/cache";
import { apiCall } from "@/lib/api-client";

export async function claimTaskAction(taskUuid: string) {
  const result = await apiCall(`/tasks/${taskUuid}/claim`, { method: "POST" });
  if (!result.ok) return { success: false, error: result.message };

  revalidatePath(`/projects`);
  return { success: true };
}
```

**Client Component (task-actions.tsx)**:
```typescript
"use client";

import { useTransition } from "react";
import { claimTaskAction } from "./actions";

export function TaskActions({ taskUuid, status }: Props) {
  const [isPending, startTransition] = useTransition();

  const handleClaim = () => {
    startTransition(async () => {
      await claimTaskAction(taskUuid);
    });
  };

  return (
    <Button onClick={handleClaim} disabled={isPending}>
      {isPending ? "Processing..." : "Claim Task"}
    </Button>
  );
}
```

#### Architecture Benefits

| Benefit | Description |
|-----|------|
| **Security** | The browser never sees the API base URL or raw auth cookies in server-side calls; the API enforces auth and tenancy |
| **Performance** | Reduced client-side JavaScript, faster initial page render |
| **Single source of truth** | All business rules live in the API services, shared by the UI, agents and MCP |
| **Cache Control** | `revalidatePath` for precise cache invalidation |

#### Client-Side Auth Infrastructure

Browser code talks to the API through the same-origin `/api/*` proxy for session state, SSE and interactive fetches:

| File | Purpose |
|-----|------|
| `web/src/lib/auth-client.ts` | Client-side auth fetch utilities |
| `web/src/middleware.ts` | Edge middleware: OIDC token renewal and redirects |

### 3.4 Directory Structure

```
foundry/
├── docker-compose.yml          # web + api + db + redis
├── docker-compose.dev.yml      # dev override (db/redis on loopback)
├── package.json                # thin workspace root (scripts delegate with pnpm --filter)
├── pnpm-workspace.yaml         # web, cli, packages/*
├── pnpm-lock.yaml
│
├── api/                        # FastAPI API
│   ├── Dockerfile              # API image (runs migrations, then uvicorn)
│   ├── pyproject.toml / uv.lock
│   ├── alembic/                # Database migrations
│   │   └── versions/
│   ├── app/
│   │   ├── main.py             # App factory, middleware, routers
│   │   ├── config.py           # Settings (environment variables)
│   │   ├── db.py               # Async engine / session factory
│   │   ├── migrate.py          # Advisory-locked Alembic runner
│   │   ├── api/                # FastAPI routers (REST, SSE, MCP endpoint)
│   │   ├── services/           # Business logic layer
│   │   ├── repositories/       # Tenant-scoped repository base
│   │   ├── models/             # SQLAlchemy models (schema.py, hooks.py)
│   │   ├── auth/               # API keys, OIDC, sessions, permissions, throttle
│   │   ├── core/               # Errors, responses, event bus, SSE, Redis, logging
│   │   └── mcp/                # MCP server, tool catalog, access gate, presence
│   └── tests/                  # pytest suite
│
├── web/                        # Next.js UI (package foundry-web)
│   ├── Dockerfile              # Web image (build context: repository root)
│   ├── package.json / next.config.ts / tsconfig.json   # /api/* rewrite to the API
│   ├── messages/en.json        # UI strings
│   ├── src/
│   │   ├── app/                # App Router
│   │   │   ├── layout.tsx      # Root layout
│   │   │   ├── page.tsx        # Home
│   │   │   ├── login/          # Login flow
│   │   │   ├── onboarding/
│   │   │   ├── admin/          # Super admin panel
│   │   │   └── (dashboard)/    # Main app layout
│   │   │       ├── projects/   # Project pages (ideas, proposals, tasks, documents, ...)
│   │   │       ├── project-groups/
│   │   │       └── settings/   # Agent API keys, sessions
│   │   ├── components/         # React components (ui/ = shadcn/ui)
│   │   ├── contexts/           # React contexts (realtime, auth, ...)
│   │   ├── hooks/
│   │   ├── lib/                # api-client.ts, auth-client.ts, logger, utilities
│   │   ├── middleware.ts       # Edge middleware
│   │   └── types/              # TypeScript type definitions
│   └── public/
│       ├── skill/                  # Standalone Skill docs (served at /skill/)
│       └── foundry-plugin/         # Foundry Plugin for Claude Code
│           ├── hooks/              # Claude Code hooks configuration
│           ├── bin/                # Hook scripts (on-subagent-start/stop/idle)
│           ├── skills/foundry/     # Plugin-embedded Skill (with session automation)
│           └── .mcp.json           # MCP server config template
│
├── cli/                        # foundry CLI and agent daemon (npm package `foundry`, Node ESM; foundry.mjs)
├── contract/                   # MCP tool contract
├── packages/                   # foundry-cdk and agent integration packages
├── plugins/                    # Agent plugins
├── e2e/                        # End-to-end test harness
└── deploy/self-host/           # Self-host compose files
```

---

## 4. Data Model

### 4.0 Database Design Principles: UUID-Based Architecture + No Foreign Key Constraints

**Design Decisions**:

1. **UUID-Based Foreign Key References**: All inter-entity associations use UUIDs instead of numeric IDs
2. **No database foreign keys**: The schema declares no `FOREIGN KEY` constraints; referential integrity and cascades are enforced in the service layer

**Configuration**:

```python
# api/app/models/schema.py
class Base(DeclarativeBase):
    pass

# The schema has no database foreign keys; referential integrity and cascades are enforced in the
# service layer. Do not add ForeignKey() here without a migration.
```

**UUID-Based Architecture Design Principles**:

| Principle | Description |
|-----|------|
| **Foreign keys use UUID** | All `*Id` fields renamed to `*Uuid` (e.g., `companyUuid`, `projectUuid`) |
| **References point at UUID** | Cross-table references store the target row's `uuid`, not its numeric `id` |
| **No ID queries** | All queries/operations are UUID-based, numeric `id` is not used |
| **API consistency** | UUIDs used uniformly internally and externally, no ID-UUID conversion needed |

**Why UUID-Based Design**:

| Benefit | Description |
|-----|------|
| **Security** | Prevents numeric ID enumeration attacks |
| **Simplified code** | No ID-UUID conversion logic needed |
| **API consistency** | UUIDs used uniformly internally and externally |
| **Distributed-friendly** | UUIDs can be generated client-side without database sequences |

**Model Definition Example**:

```python
class Task(Base):
    __tablename__ = "Task"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="Task_pkey"),
        Index("Task_uuid_key", "uuid", unique=True),
        Index("Task_companyUuid_idx", "companyUuid"),
        Index("Task_projectUuid_idx", "projectUuid"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    uuid: Mapped[str] = mapped_column(Text, nullable=False)
    companyUuid: Mapped[str] = mapped_column(Text, nullable=False)
    projectUuid: Mapped[str] = mapped_column(Text, nullable=False)
```

**Notes**:

1. **Numeric ID retained**: `id` still serves as primary key for internal indexing, but is not used in business logic
2. **UUID indexes**: All UUID reference fields have indexes for query performance optimization
3. **Referential integrity**: Enforced by the service layer (the database does not check it)
4. **Cascade operations**: Deletes cascade in services (for example `api/app/services/project_cascade.py`), never in the database
5. **UUID and `updatedAt` assignment**: A SQLAlchemy `before_flush` hook (`api/app/models/hooks.py`) assigns `uuid` and `updatedAt`; the columns have no database default

### 4.1 ER Diagram

**ID Design Principles**: UUID-Based Architecture
- `id`: Auto-incrementing numeric primary key (internal indexing only, not used in business logic)
- `uuid`: UUID string (used for all foreign key references and API exposure)
- All association fields use `*Uuid` naming (e.g., `companyUuid`, `projectUuid`)

```
┌─────────────┐       ┌─────────────┐       ┌─────────────┐
│   Company   │───┬───│    User     │       │   Agent     │
│             │   │   │             │───────│             │
│  id (Int)   │   │   │  id (Int)   │       │  id (Int)   │
│  uuid       │   │   │  uuid       │       │  uuid       │
│  name       │   │   │  companyUuid│       │  companyUuid│
│  emailDomains    │   │  oidcSub    │       │  name       │
│  oidcIssuer │   │   │  email      │       │  roles[]    │
│  oidcClientId    │   │  name       │       │  ownerUuid  │
│  oidcEnabled│   │   └─────────────┘       │  persona    │
│  createdAt  │   │                         │  systemPrompt│
└─────────────┘   │                         └─────────────┘
       │          │                                │
       │          │   ┌─────────────┐              │
       │          └───│   ApiKey    │──────────────┘
       │              │             │
       │              │  id (Int)   │
       │              │  uuid       │
       │              │  companyUuid│
       │              │  agentUuid  │
       │              │  keyHash    │
       │              │  lastUsed   │
       │              │  expiresAt  │
       │              │  revokedAt  │
       │              └─────────────┘
       │
       ├──────────────────────────────────────────────────────┐
       │                                                      │
┌──────▼──────┐                                        ┌──────▼──────┐
│   Project   │                                        │  Proposal   │
│             │                                        │             │
│  id (Int)   │                                        │  id (Int)   │
│  uuid       │       ┌─────────────┐                  │  uuid       │
│  companyUuid│───────│    Idea     │                  │  companyUuid│
│  name       │       │             │                  │  projectUuid│
│  description│       │  id (Int)   │                  │  title      │
│  createdAt  │       │  uuid       │                  │  inputType  │
└─────────────┘       │  companyUuid│──── N:1 ─────────│  inputUuids │
       │              │  projectUuid│                  │  outputType │
       │              │  content    │                  │  outputData │
       │              │  attachments│                  │  status     │
       │              │  assigneeType                  │  createdByUuid│
       │              │  assigneeUuid                  │  reviewedByUuid│
       │              │  createdByUuid                 └─────────────┘
       │              └─────────────┘                         │
       │              ┌─────────────┐                         │
       │              │  Document   │<────────────────────────┘
       │              │             │     (outputType=document)
       │              │  id (Int)   │
       │              │  uuid       │
       │              │  companyUuid│
       │              │  projectUuid│
       │              │  type       │  (prd | tech_design | adr)
       │              │  title      │
       │              │  content    │
       │              │  version    │
       │              │  proposalUuid│
       │              │  createdByUuid│
       │              └─────────────┘
       │
       │              ┌─────────────┐
       ├──────────────│    Task     │<────────────────────────┐
       │              │             │     (outputType=task)   │
       │              │  id (Int)   │                         │
       │              │  uuid       │                         │
       │              │  companyUuid│                         │
       │              │  projectUuid│                         │
       │              │  title      │                         │
       │              │  description│                         │
       │              │  status     │                         │
       │              │  assigneeType                         │
       │              │  assigneeUuid                         │
       │              │  proposalUuid│────────────────────────┘
       │              │  createdByUuid│
       │              │  storyPoints│
       │              └─────────────┘
       │                     │
       │              ┌──────▼──────┐
       ├──────────────│  Activity   │
       │              │             │
       │              │  id (Int)   │
       │              │  uuid       │
       │              │  companyUuid│
       │              │  projectUuid│
       │              │  targetType │  (idea|task|proposal|document)
       │              │  targetUuid │
       │              │  actorType  │  (user|agent)
       │              │  actorUuid  │
       │              │  action     │  (created|assigned|released|...)
       │              │  value      │  (JSON: operation result value)
       │              └─────────────┘
       │
       │              ┌────────────────┐
       ├──────────────│ TaskDependency │
       │              │                │
       │              │  id (Int)      │
       │              │  taskUuid      │
       │              │  dependsOnUuid │
       │              │  companyUuid   │
       │              └────────────────┘
       │
       │              ┌────────────────┐
       ├──────────────│ AgentSession   │
       │              │                │
       │              │  id (Int)      │
       │              │  uuid          │
       │              │  agentUuid     │
       │              │  companyUuid   │
       │              │  name          │
       │              │  status        │  (active|inactive|closed)
       │              │  lastActiveAt  │
       │              └────────────────┘
       │                     │
       │              ┌──────▼─────────────┐
       └──────────────│ SessionTaskCheckin │
                      │                    │
                      │  id (Int)          │
                      │  sessionUuid       │
                      │  taskUuid          │
                      │  checkinAt         │
                      │  checkoutAt        │
                      └────────────────────┘
```

### 4.2 Core Entity Descriptions

**Common Fields**:
- `id`: Auto-incrementing numeric primary key (`Int @id @default(autoincrement())`) - internal indexing only
- `uuid`: UUID string (`String @unique @default(uuid())`) - business identifier and foreign key reference
- **All foreign keys use UUID** (e.g., `companyUuid`, `projectUuid`)

#### Company (Tenant)
- Root entity for multi-tenant isolation
- All data is associated via `companyUuid`
- `emailDomains`: Email domain list, used to identify Company during login
- `oidcIssuer`: OIDC Provider URL
- `oidcClientId`: OIDC Client ID (PKCE only, no Client Secret required)
- `oidcEnabled`: Whether OIDC login is enabled

#### User
- Human user, authenticated via OIDC
- `companyUuid`: Parent company UUID
- `oidcSub`: OIDC Provider subject

#### Agent
- AI Agent entity (Claude Code, etc.)
- `companyUuid`: Parent company UUID
- `roles`: Preset selector array — one or more of `developer_agent` / `pm_agent` / `admin_agent` (the `_agent` suffix is optional, so `pm` resolves as `pm_agent` and `developer` as `developer_agent`). Roles only select the preset; actual authorization is driven by `permissions`.
- `permissions`: Custom permission bits layered on top of the preset(s). Effective set = union of expanded presets + custom. See §6.3.
- `ownerUuid`: Creator User UUID
- `persona`: Custom personality description
- `systemPrompt`: Full system prompt
- One Agent can have multiple API Keys (all inherit the Agent's effective permissions)

#### ApiKey
- Independently managed, supports rotation and revocation
- `companyUuid`: Parent company UUID
- `agentUuid`: Associated Agent UUID
- `keyHash`: API key hash storage
- `expiresAt`: Optional expiration time
- `revokedAt`: Revocation time

#### Project
- Project container, parent of all business data
- `companyUuid`: Parent company UUID
- Contains Ideas, Documents, Tasks, Proposals, Activities

#### Idea
- Raw human input, can be assigned to a PM Agent for processing
- `companyUuid`: Parent company UUID
- `projectUuid`: Parent project UUID
- `title`: Title
- `content`: Text content
- `attachments`: Attachment list (images, files, etc.)
- `status`: `open` | `assigned` | `in_progress` | `pending_review` | `completed` | `closed`
- `assigneeType`: `user` | `agent` (polymorphic association)
- `assigneeUuid`: Assignee UUID
- `assignedAt`: Assignment time
- `assignedByUuid`: Assigner User UUID (recorded when assigned by human)
- `createdByUuid`: Creator User UUID
- Serves as input source for Proposals (one Idea can only belong to one Proposal, multiple Ideas can be combined into the same Proposal, N:1 relationship via JSON array)

**Assignment Methods**:
- Assign to user: Visible and operable by all PM Agents under that user
- Assign to specific PM Agent: Visible and operable only by that Agent
- Humans can reassign at any time (regardless of current status)

#### Document
- Product of a Proposal (PRD, technical design, etc.)
- `companyUuid`: Parent company UUID
- `projectUuid`: Parent project UUID
- `type`: `prd` | `tech_design` | `adr` | ...
- `content`: Markdown format content
- `version`: Version number
- `proposalUuid`: Source Proposal UUID (traceable)
- `createdByUuid`: Creator UUID

#### Task
- Product of a Proposal or manually created, can be assigned to Agent/human for execution
- `companyUuid`: Parent company UUID
- `projectUuid`: Parent project UUID
- `status`: `open` | `assigned` | `in_progress` | `to_verify` | `done` | `closed`
- `priority`: `low` | `medium` | `high`
- `storyPoints`: Effort estimation (unit: Agent hours)
- `assigneeType`: `user` | `agent` (polymorphic association)
- `assigneeUuid`: Assignee UUID
- `assignedAt`: Assignment time
- `assignedByUuid`: Assigner User UUID (recorded when assigned by human)
- `proposalUuid`: Source Proposal UUID (traceable, optional)
- `createdByUuid`: Creator UUID

**Assignment Methods**:
- Assign to user: Visible and operable by all Developer Agents under that user
- Assign to specific Agent: Visible and operable only by that Agent
- Humans can reassign at any time (regardless of current status)

#### Proposal
- Created by PM Agent, approved by humans, connects inputs and outputs
- `companyUuid`: Parent company UUID
- `projectUuid`: Parent project UUID
- **Input**:
  - `inputType`: `idea` | `document`
  - `inputUuids`: Associated input UUID list (JSON array, supports multiple Ideas combined)
- **Output**:
  - `outputType`: `document` | `task`
  - `outputData`: Proposed content (Document draft or Task list)
- `status`: `pending` | `approved` | `rejected` | `revised`
- `createdByUuid`: Creator Agent UUID
- `reviewedByUuid`: Reviewer User UUID
- Upon approval, automatically creates Documents or Tasks based on outputType

#### Activity
- Project-level activity log, generic design supporting all entity types
- `companyUuid`: Parent company UUID
- `projectUuid`: Parent project UUID
- `targetType`: Target entity type (`idea` | `task` | `proposal` | `document`)
- `targetUuid`: Target entity UUID
- `actorType`: Actor type (`user` | `agent`)
- `actorUuid`: Actor UUID
- `action`: Action type (see table below)
- `value`: Action result value (e.g., new status, assignment target, etc., JSON format)

**Activity Field Design Principles**:
- `targetType` + `targetUuid`: Identifies the target entity of the operation (generic design)
- `action`: Describes what operation occurred
- `value`: Records the operation result/post-change value (concise, records result only)

**Activity Action Types**:

| Action | Description | Value Example |
|--------|------|-----------|
| `created` | Entity was created | - |
| `assigned` | Entity was assigned | `{ type: "user", uuid: "...", name: "..." }` |
| `released` | Entity was released | - |
| `status_changed` | Status changed | `"in_progress"` (new status) |
| `submitted` | Submitted for approval/verification | - |
| `approved` | Approved | - |
| `rejected` | Rejected | `"reason text"` (optional) |
| `comment_added` | Comment added | - |

**Activity Maintenance Principles**:
- **Created in Service layer**: All Activities are automatically created by the Service layer during business operations
- **value records result only**: Status changes only record the post-change value, not the pre-change value
- **Assignment operations must be recorded**: Any assignment/release operation must create an Activity

#### Comment
- Polymorphic comments, can comment on Idea, Proposal, Task, Document
- `companyUuid`: Parent company UUID
- `targetType`: `idea` | `proposal` | `task` | `document`
- `targetUuid`: Target entity UUID
- `authorType`: `user` | `agent`
- `authorUuid`: Author UUID
- `content`: Comment content

#### TaskDependency
- DAG dependency relationship between tasks
- `taskUuid`: Current task UUID
- `dependsOnUuid`: Predecessor task UUID
- Cycle detection implemented in the Service layer

#### AgentSession
- Session tracking Agent work status
- `agentUuid`: Parent Agent UUID
- `name`: Session name (e.g., "frontend-worker")
- `status`: `active` | `inactive` | `closed`
- `lastActiveAt`: Last heartbeat time
- Automatically marked `inactive` after 1 hour of inactivity

#### SessionTaskCheckin
- Records which task a Session is currently working on
- `sessionUuid`: Session UUID
- `taskUuid`: Task UUID
- `checkinAt` / `checkoutAt`: Checkin/checkout time
- UI uses this to display Kanban Worker badges and Task Detail active Workers

---

## 5. API Design

### 5.1 REST API

#### Authentication
- **Human**: OIDC + Session Cookie
- **Agent**: `Authorization: Bearer {api_key}`

#### Endpoint Overview

**UUID-Based API**: All URL parameters and request/response data uniformly use UUIDs, consistent internally and externally.

| Method | Path | Description | Permissions |
|-----|------|------|------|
| **Projects** |
| GET | /api/projects | Project list | User, Agent |
| POST | /api/projects | Create project | User |
| GET | /api/projects/:uuid | Project details | User, Agent |
| PATCH | /api/projects/:uuid | Update project | User |
| DELETE | /api/projects/:uuid | Delete project | User |
| **Ideas** |
| GET | /api/projects/:uuid/ideas | Project Ideas list | User, PM Agent |
| POST | /api/projects/:uuid/ideas | Create Idea | User |
| GET | /api/ideas/:uuid | Idea details | User, PM Agent |
| PATCH | /api/ideas/:uuid | Update Idea (including status) | User, PM Agent |
| POST | /api/ideas/:uuid/claim | Claim Idea | PM Agent |
| POST | /api/ideas/:uuid/release | Release claimed Idea | PM Agent |
| DELETE | /api/ideas/:uuid | Delete Idea | User |
| **Documents** |
| GET | /api/projects/:uuid/documents | Project Documents list | User, Agent |
| GET | /api/documents/:uuid | Document details | User, Agent |
| PATCH | /api/documents/:uuid | Update Document | User |
| **Tasks** |
| GET | /api/projects/:uuid/tasks | Project task list | User, Agent |
| POST | /api/projects/:uuid/tasks | Create task (manual) | User |
| GET | /api/tasks/:uuid | Task details | User, Agent |
| PATCH | /api/tasks/:uuid | Update task (including status) | User, Agent (assignee) |
| POST | /api/tasks/:uuid/claim | Claim Task | Developer Agent |
| POST | /api/tasks/:uuid/release | Release claimed Task | Developer Agent |
| **Comments** |
| GET | /api/comments | List comments for a target | User, Agent |
| POST | /api/comments | Add comment | User, Agent |
| **Proposals** |
| GET | /api/projects/:uuid/proposals | Project proposal list | User, PM Agent |
| POST | /api/projects/:uuid/proposals | Create proposal | PM Agent |
| GET | /api/proposals/:uuid | Proposal details | User, PM Agent |
| POST | /api/proposals/:uuid/approve | Approve proposal | User |
| POST | /api/proposals/:uuid/reject | Reject proposal | User |
| **Search** |
| GET | /api/search | Unified search across entity types | User, Agent |
| **Agents** |
| GET | /api/agents | Agent list | User |
| POST | /api/agents | Create Agent | User |
| GET | /api/agents/:uuid | Agent details | User |
| GET | /api/api-keys | List API Keys | User |
| POST | /api/api-keys | Create API Key | User |
| DELETE | /api/api-keys/:uuid | Revoke API Key | User |
| **Activities** |
| GET | /api/projects/:uuid/activity | Project activity list | User, Agent |
| **Agent Self-Service** |
| GET | /api/me/assignments | Get my claimed Ideas + Tasks | Agent |
| GET | /api/projects/:uuid/available | Get claimable Ideas + Tasks | Agent |
| **Super Admin (Super Admin Only)** |
| POST | /api/auth/login | Email-based login entry | Public |
| POST | /api/admin/login | Super admin password login | Public |
| GET | /api/admin/companies | Company list | Super Admin |
| POST | /api/admin/companies | Create Company | Super Admin |
| GET | /api/admin/companies/:uuid | Company details | Super Admin |
| PATCH | /api/admin/companies/:uuid | Update Company (including OIDC config) | Super Admin |
| DELETE | /api/admin/companies/:uuid | Delete Company | Super Admin |

### 5.2 MCP API

#### Endpoint
```
POST /api/mcp
```

#### Transport
Streamable HTTP Transport (supports SSE)

#### Authentication
```
Header: Authorization: Bearer {api_key}
```

Based on the Agent's effective **permission set** (associated with the API Key), different tool sets are returned. Each gated MCP tool declares a single required permission (e.g. `task:write`, `proposal:admin`); only tools whose required permission is present in the caller's permission set are exposed. Public tools (discover, comment, session) carry no gate. See [MCP_TOOLS.md](./MCP_TOOLS.md) for the complete tool → permission mapping.

#### Project Filtering (Optional)

Agents can filter results by project(s) using optional HTTP headers:

| Header | Format | Description |
|--------|--------|-------------|
| `X-Foundry-Project` | Single UUID or comma-separated UUIDs | Filter by specific project(s) |
| `X-Foundry-Project-Group` | Group UUID | Filter by project group |

**Behavior**:
- No header: Returns all projects (default, backward compatible)
- `X-Foundry-Project`: Returns only specified project(s)
- `X-Foundry-Project-Group`: Returns all projects in the group
- Priority: `X-Foundry-Project-Group` > `X-Foundry-Project`

**Affected tools**: `foundry_checkin`, `foundry_get_my_assignments`

**Example**:
```json
// .mcp.json
{
  "mcpServers": {
    "foundry": {
      "type": "http",
      "url": "http://localhost:8637/api/mcp",
      "headers": {
        "Authorization": "Bearer fnd_xxx",
        "X-Foundry-Project": "project-uuid-1,project-uuid-2"
      }
    }
  }
}
```

#### Transport (Stateless MCP)

`POST /api/mcp` is **stateless**. Each request authenticates via the `Authorization: Bearer fnd_…` header, the server builds a fresh per-request MCP server instance gated by the agent's effective permission set, and the instance is torn down once the response is flushed.

**Implications**:
- No `initialize` → keep-alive → expire flow; no `Mcp-Session-Id` exchange; no inactivity timeout.
- Permission changes in the UI take effect on the **next** MCP call, with no reconnect needed.
- Any container can serve any request — the endpoint scales horizontally without sticky sessions. Cross-instance event propagation for SSE goes through Redis when `REDIS_URL` is set (otherwise the in-process event bus is used in single-instance mode).
- The `foundry_create_session` / `foundry_session_*` tools operate on the **AgentSession** model (swarm-mode observability) — that is a database-backed Agent-level concept and is unrelated to MCP transport state.

#### Public Tools (All Agents)

| Tool | Description |
|-----|------|
| `foundry_checkin` | Check in: returns persona, resource-aggregated effective permissions, project-grouped ideaTracker, and an unread-notification summary |
| `foundry_get_project` | Get project details |
| `foundry_get_ideas` / `foundry_get_idea` | List/get Ideas |
| `foundry_get_documents` / `foundry_get_document` | List/get Documents |
| `foundry_get_proposals` / `foundry_get_proposal` | List/get Proposals (including drafts) |
| `foundry_list_tasks` / `foundry_get_task` | List/get Tasks |
| `foundry_get_activity` | Project activity stream |
| `foundry_get_my_assignments` | Full per-idea idea/task tracker grouped by project (`foundry_checkin` returns only an `activeProjects` project→count distribution) |
| `foundry_get_available_ideas` | Claimable Ideas |
| `foundry_get_available_tasks` | Claimable Tasks |
| `foundry_get_unblocked_tasks` | Tasks with all dependencies completed (for scheduling) |
| `foundry_add_comment` / `foundry_get_comments` | Comment CRUD |

#### Session Tools (All Agents)

| Tool | Description |
|-----|------|
| `foundry_create_session` | Create a named Session |
| `foundry_list_sessions` | List Sessions |
| `foundry_close_session` / `foundry_reopen_session` | Close/reopen Session |
| `foundry_session_checkin_task` / `foundry_session_checkout_task` | Task Checkin/Checkout |
| `foundry_session_heartbeat` | Session heartbeat |

#### Gated Tools by Required Permission

Gated tools are grouped below by the permission they require. An agent sees a tool if and only if that permission is in its effective set (preset-expanded + custom). The full tool → permission matrix is maintained in [MCP_TOOLS.md](./MCP_TOOLS.md) and in source at `api/app/mcp/permissions.py`.

| Required Permission | Representative Tools |
|-----|-----|
| `idea:write` | `foundry_claim_idea`, `foundry_release_idea`, `foundry_move_idea`, `foundry_pm_create_idea`, `foundry_pm_start_elaboration`, `foundry_pm_skip_elaboration` |
| `proposal:write` | `foundry_pm_create_proposal`, `foundry_pm_submit_proposal`, `foundry_pm_validate_proposal`, `foundry_pm_{add,update,remove}_document_draft`, `foundry_pm_{add,update,remove}_task_draft`, `foundry_pm_assign_task`, `foundry_pm_{reject,revoke}_proposal` |
| `document:write` | `foundry_pm_create_document`, `foundry_pm_update_document` |
| `task:write` | `foundry_claim_task`, `foundry_release_task`, `foundry_submit_for_verify`, `foundry_report_work`, `foundry_report_criteria_self_check` |
| `project:write` | `foundry_admin_create_project`, `foundry_admin_{create,update,delete}_project_group`, `foundry_admin_move_project_to_group` |
| `proposal:admin` | `foundry_admin_approve_proposal`, `foundry_admin_close_proposal` |
| `task:admin` | `foundry_admin_verify_task`, `foundry_admin_reopen_task`, `foundry_admin_close_task`, `foundry_mark_acceptance_criteria`, `foundry_admin_delete_task` |
| `idea:admin` | `foundry_pm_validate_elaboration`, `foundry_admin_delete_idea` |
| `document:admin` | `foundry_admin_delete_document` |

The `admin_agent` preset grants all `*:admin` bits and so exposes every tool in the table above. Any custom combination (e.g. Developer preset + `task:admin` to self-verify) produces the corresponding tool set automatically.

**Warning**: `*:admin` permissions are human-level — they cover Proposal approval, Task verification, Idea/Document deletion. Grant them only to Agents that are intentionally automating human approval workflows.

#### Proposal Input/Output Description

| Scenario | inputType | inputUuids | outputType | outputData |
|-----|-----------|------------|------------|------------|
| Ideas -> PRD | `idea` | Idea UUIDs (supports multiple) | `document` | PRD draft |
| PRD -> Tasks | `document` | Document UUID | `task` | Task list |
| PRD -> Tech Design | `document` | Document UUID | `document` | Tech design draft |

---

## 6. Authentication & Authorization

### 6.0 Super Admin Authentication

**Configuration** (environment variables):
```bash
SUPER_ADMIN_EMAIL=admin@example.com
SUPER_ADMIN_PASSWORD_HASH=$2b$10$...  # bcrypt hash
```

**Login Flow**:
```
┌──────────┐     ┌──────────┐     ┌──────────────┐
│  Browser │     │  Foundry  │     │   Database   │
│          │     │  Server  │     │              │
└────┬─────┘     └────┬─────┘     └──────┬───────┘
     │                │                   │
     │  1. Enter email│                   │
     │ ──────────────>│                   │
     │                │                   │
     │                │  2. Check if super admin
     │                │  (compare with env var)
     │                │                   │
     │  3a. Is super  │                   │
     │  admin, return │                   │
     │  password page │                   │
     │ <──────────────│                   │
     │                │                   │
     │  4a. Enter     │                   │
     │  password      │                   │
     │ ──────────────>│                   │
     │                │                   │
     │                │  5a. Verify password hash
     │                │                   │
     │  6a. Super     │                   │
     │  admin panel   │                   │
     │ <──────────────│                   │
     │                │                   │
     │  3b. Not super │                   │
     │  admin         │  Query email domain│
     │                │ ─────────────────>│
     │                │                   │
     │                │  Return Company   │
     │                │  OIDC config      │
     │                │ <─────────────────│
     │                │                   │
     │  4b. Redirect  │                   │
     │  to Company    │                   │
     │  OIDC          │                   │
     │ <──────────────│                   │
```

**Super Admin Panel Routes**:
- `/admin` - Super admin panel entry
- `/admin/companies` - Company management
- `/admin/companies/[id]` - Company details/OIDC configuration

### 6.1 Human Authentication (OIDC + PKCE)

```
┌──────────┐     ┌──────────┐     ┌──────────────┐
│  Browser │     │  Foundry  │     │    OIDC      │
│          │     │  Server  │     │   Provider   │
└────┬─────┘     └────┬─────┘     └──────┬───────┘
     │                │                   │
     │  1. Login      │                   │
     │ ──────────────>│                   │
     │                │                   │
     │  2. Redirect   │                   │
     │ <──────────────│                   │
     │                │                   │
     │  3. Auth Request (PKCE)            │
     │ ──────────────────────────────────>│
     │                │                   │
     │  4. User Login │                   │
     │ <──────────────────────────────────│
     │                │                   │
     │  5. Callback with code             │
     │ ──────────────>│                   │
     │                │                   │
     │                │  6. Exchange code │
     │                │ ─────────────────>│
     │                │                   │
     │                │  7. Tokens        │
     │                │ <─────────────────│
     │                │                   │
     │  8. Set Session Cookie             │
     │ <──────────────│                   │
```

### 6.2 Agent Authentication (API Key)

```
┌──────────┐     ┌──────────┐     ┌──────────────┐
│  Claude  │     │  Foundry  │     │   Database   │
│   Code   │     │  Server  │     │              │
└────┬─────┘     └────┬─────┘     └──────┬───────┘
     │                │                   │
     │  MCP Request   │                   │
     │  + API Key     │                   │
     │ ──────────────>│                   │
     │                │                   │
     │                │  Validate Key     │
     │                │ ─────────────────>│
     │                │                   │
     │                │  Agent+Perms      │
     │                │ <─────────────────│
     │                │                   │
     │                │  Filter tools by  │
     │                │  permission set   │
     │                │                   │
     │  MCP Response  │                   │
     │ <──────────────│                   │
```

### 6.3 Permission Model

Authorization for Agents is a **15-bit permission matrix** — 5 resources × 3 actions. The UI exposes three presets plus a Custom option.

**Resources × Actions**:

| Resource | `read` | `write` | `admin` |
|-----|:---:|:---:|:---:|
| `idea` | view ideas | create/claim/release/update ideas, run elaboration | close/delete ideas |
| `proposal` | view proposals and drafts | create/submit/reject/revoke proposals, manage drafts, batch-create tasks, manage task DAG, assign tasks | approve / close proposals |
| `document` | view documents | create/update documents | delete documents |
| `project` | view projects and groups | create/update/delete projects and project groups, move projects between groups | granted by `admin_agent` preset, but no tool or route currently checks this bit |
| `task` | view tasks | claim/release/submit/report tasks, self-check acceptance criteria | verify/reopen/close/delete tasks, mark acceptance criteria |

**Role Presets → Permission Set**:

| Preset | Expanded permissions | Total |
|-----|------|:---:|
| `developer_agent` | `*:read` + `task:write` | 6 |
| `pm_agent` | `*:read` + `idea:write`, `proposal:write`, `document:write`, `task:write`, `project:write` | 10 |
| `admin_agent` | all 15 bits (`*:read` + `*:write` + `*:admin`) | 15 |

**Effective permission computation**: `compute_effective_permissions(roles, custom)` returns the **union** of every preset's expansion and any custom bits attached to the Agent (see `api/app/auth/permissions.py`). Both REST gating (`require_agent_permission` in `api/app/auth/dependencies.py`) and MCP tool visibility (`api/app/mcp/access.py` and `api/app/mcp/permissions.py`) consult this effective set.

**Human users** do not go through the Agent permission matrix — REST routers gate them via the standard `UserAuthContext` path. SuperAdmin bypasses all checks.

**Checkin output**: `foundry_checkin` (and the `/api/agents/me` endpoint) surfaces permissions as a resource-aggregated object for token efficiency:

```json
{
  "permissions": {
    "idea": ["read", "write"],
    "proposal": ["read", "write"],
    "document": ["read", "write"],
    "project": ["read"],
    "task": ["read", "write"]
  }
}
```

Skills and plugin hooks read this aggregated shape directly instead of scanning a flat list.

---

## 7. Core Workflows

### 7.1 Reversed Conversation Workflow (Idea -> Proposal -> Document/Task)

```
┌─────────────────────────────────────────────────────────────────┐
│  1. Human creates Ideas                                         │
│     - Text: "I want to implement user auth with OAuth and       │
│       email/password login"                                     │
│     - Attachments: competitor screenshots, design sketches, etc.│
└─────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────┐
│  2. PM Agent creates PRD Proposal                               │
│     - Get Ideas (foundry_pm_get_ideas)                          │
│     - Read project knowledge base (foundry_query_knowledge)     │
│     - Create proposal (foundry_pm_create_proposal)              │
│       inputType: idea, inputIds: [idea1, idea2, ...]           │
│       Supports selecting multiple Ideas combined as input      │
│       outputType: document, outputData: { PRD draft }          │
└─────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────┐
│  3. Human reviews PRD Proposal (Web UI)                         │
│     - View PRD draft                                            │
│     - Approve -> Create Document(PRD)                           │
│     - Request changes -> Return for revision                    │
│     - Reject -> Mark as rejected                                │
└─────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────┐
│  4. PM Agent creates Task Breakdown Proposal                    │
│     - Read Document(PRD)                                        │
│     - Create proposal (foundry_pm_create_proposal)              │
│       inputType: document, inputIds: [prd_id]                  │
│       outputType: task, outputData: { Task list }              │
└─────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────┐
│  5. Human reviews Task Breakdown Proposal (Web UI)              │
│     - View task list                                            │
│     - Approve -> Create Tasks (status: todo)                    │
└─────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────┐
│  6. Personal Agent executes tasks                               │
│     - Get task (foundry_get_task)                               │
│     - Get related documents (foundry_get_document)              │
│     - Execute development work                                  │
│     - Report completion (foundry_report_work)                   │
└─────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────┐
│  7. PM Agent continuous tracking                                │
│     - Analyze progress (foundry_pm_analyze_progress)            │
│     - Identify risks (foundry_pm_identify_risks)                │
│     - Create new Proposals to adjust plans when needed          │
└─────────────────────────────────────────────────────────────────┘
```

**Complete Traceability Chain**:
```
Ideas -> Proposal -> Document(PRD) -> Proposal -> Tasks
                       |
               Proposal -> Document(Tech Design)
```

Every Task/Document can be traced back to its source Proposal and Ideas.

### 7.2 Task Status Transitions

```
                    ┌──────────────┐
                    │   created    │
                    │  (from UI    │
                    │  or proposal)│
                    └──────┬───────┘
                           │
                           ▼
                    ┌──────────────┐
         ┌─────────│     open     │<─────────────────┐
         │         │ (unassigned) │                  │
         │         └──────┬───────┘                  │
         │                │                          │
         │                │ Assign to User/Agent     │ Release
         │                ▼                          │
         │         ┌──────────────┐                  │
         │         │   assigned   │──────────────────┘
         │         │  (assigned)  │
         │         └──────┬───────┘
         │                │
         │                │ Start work
         │                ▼
         │         ┌──────────────┐
         │         │ in_progress  │
         │         │  (executing) │
         │         └──────┬───────┘
         │                │
         │                │ Finish execution
         │                ▼
         │         ┌──────────────┐
         │         │  to_verify   │
         │         │(awaiting     │
         │         │ human verify)│
         │         └──────┬───────┘
         │                │
         │                │ Human verification passed
         │                ▼
         │         ┌──────────────┐
         │         │     done     │
         │         │  (completed) │
         │         └──────────────┘
         │
         │         ┌──────────────┐
         └────────>│    closed    │  (can be closed at any stage)
                   │   (closed)   │
                   └──────────────┘
```

**Assignment Rules**:
- Only the current assignee can update the status
- **Humans can reassign tasks at any status at any time**
- Everyone can comment on tasks at any status
- Release operation clears the assignee, status returns to open

**Assignment Flow (UI)**:
```
Click Assign button -> Open Assign modal
    ├── Assign to myself -> Visible to all my Developer Agents
    ├── Assign to specific Agent -> Visible only to that Agent
    ├── Assign to another user -> Visible to that user and their Agents
    └── Release -> Clear assignee, status -> open
```

**Activity Recording**:
Each assignment/release operation automatically creates an Activity:
- `task_assigned`: Task was assigned, payload includes target info
- `task_released`: Task was released

### 7.3 Idea Status Transitions

```
                    ┌──────────────┐
                    │   created    │
                    │(human created)│
                    └──────┬───────┘
                           │
                           ▼
                    ┌──────────────┐
         ┌─────────│     open     │<─────────────────┐
         │         │(awaiting claim)│                  │
         │         └──────┬───────┘                  │
         │                │                          │
         │                │ PM Agent claims          │ Release claim
         │                ▼                          │
         │         ┌──────────────┐                  │
         │         │   assigned   │──────────────────┘
         │         │  (claimed)   │
         │         └──────┬───────┘
         │                │
         │                │ Start processing
         │                ▼
         │         ┌──────────────┐
         │         │ in_progress  │
         │         │(producing    │
         │         │ Proposal)    │
         │         └──────┬───────┘
         │                │
         │                │ Submit Proposal
         │                ▼
         │         ┌──────────────┐
         │         │pending_review│
         │         │(awaiting     │
         │         │human approval)│
         │         └──────┬───────┘
         │                │
         │                │ Proposal approved
         │                ▼
         │         ┌──────────────┐
         │         │  completed   │
         │         │  (completed) │
         │         └──────────────┘
         │
         │         ┌──────────────┐
         └────────>│    closed    │  (can be closed at any stage)
                   │   (closed)   │
                   └──────────────┘
```

**Claim Rules**:
- Only Ideas in `open` status can be claimed
- Only the claimant (assignee) can update the status
- Humans can force reassign Ideas at any status
- Everyone can comment on Ideas at any status

### 7.4 Proposal Approval Workflow

```
                           ┌──────────────────────────────────────┐
                           │        Determined by outputType      │
                           │                                      │
┌──────────────┐     ┌─────▼──────┐     ┌──────────────────────┐  │
│   pending    │────>│  approved  │────>│  outputType=document │──┼──> Create Document
└──────────────┘     └────────────┘     └──────────────────────┘  │
       │                                ┌──────────────────────┐  │
       │                                │  outputType=task     │──┼──> Create Tasks
       │                                └──────────────────────┘  │
       │                                                          │
       ▼                                                          │
┌──────────────┐                                                  │
│   rejected   │                                                  │
└──────────────┘                                                  │
       │                                                          │
       ▼                                                          │
┌──────────────┐                                                  │
│   revised    │─────────────────────────────────────────────────>┘
└──────────────┘    (resubmit after revision)
```

**Approval Results**:
- `approved` + `outputType=document` -> Create Document, record proposalId
- `approved` + `outputType=task` -> Batch create Tasks, record proposalId
- `rejected` -> End, can re-propose
- `revised` -> Re-approve after revision

---

## 8. Deployment Architecture

### 8.1 Local Development

The root `docker-compose.yml` runs four services: `web` (Next.js UI, the only published port, `8637`), `api` (FastAPI, port `8000` inside the network), `db` (`postgres:17-alpine`) and `redis` (`redis:7-alpine`). The browser only talks to `web`, which forwards `/api/*` (REST, SSE, MCP) to `api`.

```yaml
# docker-compose.yml (abridged)
services:
  web:
    build: { context: ., dockerfile: web/Dockerfile, args: { FOUNDRY_API_URL: "http://api:8000" } }
    ports: ["${FOUNDRY_PORT:-8637}:8637"]
    environment: { FOUNDRY_API_URL: "http://api:8000" }
    depends_on: { api: { condition: service_healthy } }

  api:
    build: { context: ./backend, target: production }
    environment:
      DATABASE_URL: postgresql://foundry:${FOUNDRY_DB_PASSWORD:?set FOUNDRY_DB_PASSWORD}@db:5432/foundry
      REDIS_URL: redis://default:${FOUNDRY_REDIS_PASSWORD:?set FOUNDRY_REDIS_PASSWORD}@redis:6379
      NEXTAUTH_SECRET: ${NEXTAUTH_SECRET:?set NEXTAUTH_SECRET (openssl rand -base64 32)}
      NEXTAUTH_URL: http://localhost:${FOUNDRY_PORT:-8637}
    depends_on: { db: { condition: service_healthy }, redis: { condition: service_healthy } }

  db:
    image: postgres:17-alpine
    volumes: ["foundry-data:/var/lib/postgresql/data"]

  redis:
    image: redis:7-alpine
    volumes: ["redis-data:/data"]
```

The API container runs `python -m app.migrate` (Alembic, advisory-locked, safe with several replicas) before it starts uvicorn; set `FOUNDRY_SKIP_MIGRATIONS=1` where migrations run as a separate one-off task. See [SERVICES.md](SERVICES.md) for start/stop commands.

**JWT signing secret (`NEXTAUTH_SECRET`)**: signs both `user_session` and `admin_session` JWTs (HS256). Compose has **no** default for it and refuses to start without it. Multi-replica deployments must inject the same explicit value everywhere (the CDK stack does this from Secrets Manager). Rotating the secret invalidates every session. See [DOCKER.md](DOCKER.md).

### 8.2 Production Deployment (AWS CDK)

```
┌─────────────────────────────────────────────────────────────────┐
│                    ALB (Application Load Balancer)               │
│                    HTTPS + ACM Certificate                       │
└─────────────────────────────────────────────────────────────────┘
                              │
              ┌───────────────┼───────────────┐
              ▼               ▼               ▼
       ┌──────────┐    ┌──────────┐    ┌──────────┐
       │  ECS     │    │  ECS     │    │  ECS     │
       │  Fargate │    │  Fargate │    │  Fargate │
       │ Web + Api│    │ Web + Api│    │ Web + Api│
       └──────────┘    └──────────┘    └──────────┘
              │               │               │
              └───────┬───────┴───────┬───────┘
                      │               │
            ┌─────────▼─────┐  ┌──────▼──────────────┐
            │  Aurora        │  │  ElastiCache         │
            │  Serverless v2 │  │  Serverless Redis 7  │
            │  (PostgreSQL)  │  │  (Pub/Sub + RBAC)    │
            └───────────────┘  └──────────────────────┘
```

**CDK Infrastructure** (`packages/foundry-cdk/`):

| Construct | File | Resources |
|-----------|------|-----------|
| Network | `network.ts` | VPC (2 AZs), public/private subnets, NAT Gateway, Security Groups |
| Database | `database.ts` | Aurora Serverless v2, Secrets Manager (DB creds + app config) |
| Cache | `cache.ts` | ElastiCache Serverless Redis 7, RBAC user + password in Secrets Manager |
| Service | `service.ts` | ECS Fargate cluster, ALB, Task Definition with `Api` and `Web` containers, ECR image build |

**Redis Authentication**: RBAC with password user (`foundry`), default user disabled. Password auto-generated and stored in Secrets Manager, injected into ECS container as `REDIS_PASSWORD` secret.

---

## 9. Security Considerations

### 9.1 API Key Security

- API Keys are stored as SHA-256 hashes
- Plaintext is only returned at creation time and cannot be recovered afterward
- Supports expiration time and manual revocation
- Records last usage time

### 9.2 Data Isolation

- All queries include `companyUuid` filtering (UUID-based multi-tenant isolation)
- Service layer enforces tenant ownership checks

### 9.3 Input Validation

- Routers and services validate request parameters and bodies explicitly and return structured `4xx` errors
- Prevents SQL injection (SQLAlchemy parameterized queries)
- Prevents XSS (React automatic escaping)

### 9.4 Rate Limiting

- Auth endpoints (identify / login / accept) are throttled per client address and per identity (`api/app/auth/throttle.py`), returning HTTP 429 with `Retry-After`; counters are shared across instances through Redis when configured
- Agent API keys are random, hashed at rest and validated on every request

---

## 10. Extensibility Considerations

### 10.1 Future Features

| Feature | Description | Status |
|-----|------|------|
| Task DAG | Dependency modeling + cycle detection + visualization | Implemented |
| Session Observability | Agent Session + Checkin + Kanban integration | Implemented |
| Foundry Plugin | Claude Code plugin, automating Session lifecycle | Implemented |
| Task Auto-Scheduling Query | `foundry_get_unblocked_tasks` MCP tool | Implemented |
| Notification System | In-app notifications + SSE push + Redis Pub/Sub | **Implemented** |
| Global Search | Unified search across 6 entity types, Cmd+K UI, MCP tool | **Implemented** |
| Execution Metrics | Agent Hours, velocity statistics | To be developed (P1) |
| Git Integration | Associate commits and PRs | To be developed |
| Semantic Search | pgvector knowledge base search | To be developed |

### 10.2 Technical Reserves

- **pgvector**: PostgreSQL natively supports it, can be added seamlessly later
- **Redis**: ElastiCache Serverless for Pub/Sub event delivery; can be extended for caching or queues later

---

## Appendix

### A. Environment Variables

API (`api/app/config.py`):

```bash
# Database (alternatively DB_HOST / DB_PORT / DB_NAME / DB_USERNAME / DB_PASSWORD)
DATABASE_URL=postgresql://foundry:<DB_PASSWORD>@localhost:5432/foundry

# Auth
NEXTAUTH_URL=http://localhost:8637
# JWT signing secret (user + super-admin sessions). Generate: openssl rand -base64 32
NEXTAUTH_SECRET=<openssl rand -base64 32>

# Super Admin (system startup config, manages Companies and global settings)
SUPER_ADMIN_EMAIL=admin@example.com
SUPER_ADMIN_PASSWORD_HASH=<bcrypt hash>

# Redis (optional; the event bus falls back to in-process delivery when unset)
# CDK: assembled from REDIS_HOST + REDIS_PORT + REDIS_USERNAME + REDIS_PASSWORD
REDIS_URL=redis://default:<REDIS_PASSWORD>@localhost:6379

# Other: LOG_LEVEL (default info), COOKIE_SECURE=false for plain-http local use,
# AUTH_TRUST_PROXY=true (+ AUTH_TRUST_PROXY_HOPS) to trust X-Forwarded-For for auth throttling,
# FOUNDRY_API_DOCS=true to expose /api/docs and /api/openapi.json,
# FOUNDRY_SKIP_MIGRATIONS=1 when migrations run as a separate task

# Note: OIDC configuration lives in the database (Company table),
# each Company is independently configured
# PKCE only, no Client Secret required
```

Web (Next.js): `FOUNDRY_API_URL` is the API origin used by the `/api/*` rewrite and the server-side API client (build-time argument in the production image).

### B. Reference Documentation

- [FastAPI Documentation](https://fastapi.tiangolo.com/)
- [SQLAlchemy 2.0 Documentation](https://docs.sqlalchemy.org/en/20/)
- [Alembic Documentation](https://alembic.sqlalchemy.org/)
- [Next.js Documentation](https://nextjs.org/docs)
- [Model Context Protocol](https://modelcontextprotocol.io/)
- [shadcn/ui](https://ui.shadcn.com/)
