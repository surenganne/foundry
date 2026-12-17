# SSE Real-Time UI Updates

## Overview

When AI Agents modify Foundry data through MCP tools (moving task status, claiming ideas, approving proposals, etc.), the browser UI automatically updates without requiring a manual page refresh. This is achieved through an Event Bus in the API process combined with Server-Sent Events (SSE), with optional Redis pub/sub to fan events out across API instances.

## Architecture

```
Agent/User → MCP Tool / REST API (FastAPI router)
                        ↓
               Service Layer (mutation, committed)
                        ↓ event_bus.emit_change()
              EventBus (in-process singleton, optional Redis relay)
                        ↓
              SSE endpoint (GET /api/events)
              ↓ filtered by companyUuid + projectUuid + project access
              Browser EventSource (via the web app's /api/* proxy)
                        ↓ debounced
              router.refresh() / entity subscribers → UI re-fetches data
```

## Components

### 1. Event Bus — `backend/app/core/event_bus.py`

A process-level singleton (`event_bus`). Every service-layer mutation calls `emit_change()` after the database transaction commits.

```python
event_bus.emit_change(
    {"companyUuid": company_uuid, "projectUuid": project_uuid,
     "entityType": "task", "entityUuid": task_uuid, "action": "updated"}
)
```

| Field | Meaning |
|-------|---------|
| `companyUuid` | Multi-tenant isolation |
| `projectUuid` | Project-level filtering |
| `entityType` | The kind of entity that changed (task, idea, proposal, document, ...) |
| `entityUuid` | The specific entity that changed |
| `action` | `created`, `updated` or `deleted` |

The bus dispatches to in-process listeners. When Redis is configured (`REDIS_URL`), it also publishes each event on the single `foundry:events` channel and relays events from other instances; each event carries an origin instance id so an instance ignores its own echoes. Without Redis the bus works in-process only, which is correct for a single API instance.

### 2. SSE Endpoint — `backend/app/api/events.py`

A FastAPI router that streams server-sent events to the browser (and to daemons).

- **URL**: `GET /api/events?projectUuid=<uuid>`
- **Auth**: `resolve_auth` accepts a Bearer API key first and falls back to the session cookie, which `EventSource` sends automatically
- **Filtering**: Events are filtered by `companyUuid` (from auth context) and optionally by `projectUuid` (from query param). Project-scoped events are delivered only while the project is in the subscriber's accessible set; access is re-validated through `SseGate` and revoked when project access changes
- **Heartbeat**: Sends a `: heartbeat` comment every 30 seconds (`HEARTBEAT_S`) to keep the connection alive
- **Cleanup**: When the client disconnects, the event listeners and heartbeat task are removed
- **Headers**: `Content-Type: text/event-stream`, `Cache-Control: no-cache`, `Connection: keep-alive`
- **Proxy**: The Next.js `/api/*` rewrite in `next.config.ts` forwards the stream to the API with a 15-minute proxy timeout so idle streams survive

### 3. Client Provider — `src/contexts/realtime-context.tsx`

`RealtimeProvider` manages the `EventSource` connection and triggers UI refreshes.

**Behavior:**
- Creates an `EventSource` connection to `/api/events?projectUuid=<uuid>` (or `/api/events` without a project) on mount
- Debounces incoming events (1 second of silence) before refreshing, and notifies per-entity-type subscribers with a 300 ms debounce
- `useRealtimeRefresh()` calls `router.refresh()` on events; `useRealtimeEvent()` and `useRealtimeEntityTypeEvent()` let components subscribe to events directly
- On tab visibility change: reconnects and refreshes when the tab becomes visible and the connection was lost
- Cleans up on unmount (closes EventSource, clears timers, removes listeners)

**Why debounce?** A single operation like approving a proposal can trigger multiple events (proposal update + batch task creation). The debounce window collapses these into a single refresh.

### 4. Service Layer Event Emission

Each mutation function in the service layer calls `event_bus.emit_change()` after the database commit. Emitting services in `backend/app/services/` include:

| Module | Entities |
|--------|----------|
| `tasks.py` | Task create / update / delete (claim, release and status changes are updates) |
| `ideas.py`, `idea_move.py`, `elaboration.py` | Idea changes |
| `proposals.py` | Proposal create, submit, approve, reject, close |
| `documents.py`, `comments.py`, `references.py` | Document and comment changes |
| `projects.py`, `project_members.py`, `project_group_mutation.py` | Project and group changes |
| `agent_sessions.py` | Session check-in / check-out / close (events are emitted on the task, which drives the worker badges on the Kanban board) |

### 5. Client Component Integration

The realtime hooks are used in client components such as:

| Component | File |
|-----------|------|
| `KanbanBoard` | `src/app/(dashboard)/projects/[uuid]/tasks/kanban-board.tsx` |
| `TaskDetailPanel` | `src/app/(dashboard)/projects/[uuid]/tasks/task-detail-panel.tsx` |

Other components subscribe through `useRealtimeEvent()`, `useRealtimeEntityTypeEvent()` and `usePresenceSubscription()` from `src/contexts/realtime-context.tsx`.

## Multi-Tenancy

Events are scoped by `companyUuid`. The SSE endpoint filters events using the authenticated user's `companyUuid`, ensuring no cross-tenant data leakage. A user in Company A will never receive events from Company B.

## Agent Compatibility

Agents mutate data through the MCP endpoint (API Key + `Authorization` header), and those mutations trigger events pushed to browser users watching the same project.

Agents also **consume** SSE. The project stream above (`GET /api/events`) is consumed only by the browser, but the agent daemon subscribes to the user-scoped notification stream `GET /api/events/notifications`, and this is its primary wake channel.

### Two auth paths on the SSE endpoints

Both SSE routes authenticate through `resolve_auth` (`backend/app/auth/dependencies.py`), which checks a Bearer token before falling back to cookies:

| Client | Transport | Auth |
|--------|-----------|------|
| Browser | `EventSource` | Session cookie, sent automatically |
| Agent daemon | `fetch` with a streamed response body | `Authorization: Bearer fnd_…` + `Accept: text/event-stream` (`SseListener` endpoint + `connect()` in `cli/sse-listener.mjs`) |

`EventSource` cannot set custom request headers, which is why the browser relies on the cookie. That limitation applies only to `EventSource`. The daemon is a Node process reading the stream with `fetch`, so it sends the Bearer API key like any other request.

### Pending-turns recovery (`GET /api/daemon/pending-turns`)

`GET /api/daemon/pending-turns?connectionUuid=…` (Bearer agent key) returns the `pending` (unstarted) turns of sessions whose origin is that daemon connection (`backend/app/api/daemon.py`, `backend/app/services/daemon_pending.py`). It is a **recovery path, not a replacement** for SSE: every turn is persisted in the turn table when it is created, so a wake whose SSE delivery was lost can still be re-derived from that table.

When the daemon reads it (`createDeliveryRecovery` in `cli/delivery-recovery.mjs`, wired per connection in `cli/daemon.mjs`):

1. **On (re)registration.** Every time the SSE handshake delivers `connection_registered`, the daemon calls `recovery.register()` from the listener's `onConnectionId` callback (`cli/daemon.mjs`), which schedules an immediate sweep (`register()` in `cli/delivery-recovery.mjs`).
2. **Periodically while connected.** After each sweep the next one is due 30s later (`intervalMs = 30_000` and `sweepAt = now() + intervalMs` in `run()`, `cli/delivery-recovery.mjs`), so lost deliveries are recovered even on a connection that never dropped (test: `cli/__tests__/delivery-recovery.test.mjs` "periodically reconciles protocol work on an otherwise healthy connection").
3. **On a live `deliver_turn` control ping.** The ping triggers a targeted read of only the announced turn, through the same sweep function (`deliverTurn` → `recovery.deliver()` in `cli/daemon.mjs`; `backfill.pendingTurnsOnly` in `cli/backfill.mjs`).

How it relates to SSE disconnects:

- **Silent partition.** If the stream receives no bytes (data or the server's 30s `: heartbeat`) for 75s, the listener aborts it and reconnects (`WATCHDOG_TIMEOUT_MS = 75_000` and `#refreshWatchdog` in `cli/sse-listener.mjs`; test: `cli/__tests__/sse-silent-partition.integration.test.mjs`).
- **During reconnect** recovery is suspended (`onReconnect` → `recovery.suspend()`, `cli/daemon.mjs`). It resumes, starting with a sweep, as soon as the new connection is registered (step 1).

```mermaid
sequenceDiagram
    participant S as Foundry server
    participant D as Agent daemon
    D->>S: GET /api/events/notifications (Bearer fnd_…)
    S-->>D: connection_registered
    D->>S: GET /api/daemon/pending-turns (sweep)
    loop every 30s
        D->>S: GET /api/daemon/pending-turns
    end
    S-->>D: new_notification / deliver_turn (primary path)
    Note over D,S: no bytes for 75s → abort, suspend recovery, reconnect
    D->>S: GET /api/events/notifications (reconnect)
    S-->>D: connection_registered
    D->>S: GET /api/daemon/pending-turns (catch-up sweep)
```

**Deduplication.** Each daemon connection keeps one in-process `seen` set, shared by its live SSE router and its recovery reads (`const seen = new Set()` in `cli/daemon.mjs`). Turns are keyed `turn:<turnUuid>` and notifications by their uuid. The router marks keys as seen and returns `duplicate` for any key it has already accepted (`EventRouter.#track` / `#accept` in `cli/event-router.mjs`). The recovery path only pre-checks the set and leaves marking to the router (`backfillNotifications` / `backfillPendingTurns` in `cli/backfill.mjs`). So within one daemon process, a turn that reaches both paths is dispatched once, whichever path sees it first (test: `cli/__tests__/backfill-pending-turns.test.mjs` "live deliver_turn (pendingTurnsOnly) then reconnect backfill share the seen set → turn handled at most once").

The scope of that set is limited. It survives SSE reconnects, but not a daemon restart, and the router releases entries when an admission is rejected or cancelled so the turn can be retried (`EventRouter.releaseAccepted`). Starting a turn is separately gated by a status-guarded transition on the server, which only moves an unclaimed `pending` turn to `running` (`backend/app/services/daemon_turns.py`). This section does not describe an end-to-end exactly-once guarantee.

## Scaling Considerations

With a single API instance the event bus works in-process. For multi-instance deployments, set `REDIS_URL`:

1. Each instance subscribes to the `foundry:events` Redis channel
2. When a mutation occurs, the instance dispatches locally and publishes to Redis
3. Other instances receive the message (skipping their own by origin id) and push it to their connected browsers

The SSE endpoint and client code are the same in both modes; only the bus transport differs.

## File Summary

| File | Purpose |
|------|---------|
| `backend/app/core/event_bus.py` | Event bus singleton, Redis relay, presence throttling |
| `backend/app/core/sse.py` | `SseGate` delivery gate (re-validated auth, access-aware delivery) |
| `backend/app/api/events.py` | SSE endpoint with auth, filtering, heartbeat |
| `backend/app/api/events_notifications.py` | User-scoped notification stream (`GET /api/events/notifications`) |
| `backend/app/services/*.py` | Mutations that call `emit_change()` |
| `src/contexts/realtime-context.tsx` | Client EventSource provider with debounce + visibility handling |
