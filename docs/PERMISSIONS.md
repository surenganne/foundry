# Agent Permissions

This document explains Foundry's agent authorization model — what permissions exist, how they're assigned, and how they gate access at every layer (REST, MCP, UI).

> **When you need this doc**: creating an Agent, writing custom permission combinations, debugging "why can't my agent call this tool", or designing a new endpoint that needs gating. For the broader auth story (OIDC, API Keys, cookies, SuperAdmin), see [AUTH.md](./AUTH.md). For human/admin operational permissions in the web UI, see [ARCHITECTURE.md §6](./ARCHITECTURE.md#6-authentication--authorization).

---

## 1. The 5 × 3 Matrix

Every Agent carries a **permission set** — a subset of 15 permission bits drawn from a 5 × 3 grid:

|  | `read` | `write` | `admin` |
|---|---|---|---|
| **`idea`** | view ideas | create / claim / release / update ideas; run elaboration rounds | close / delete ideas |
| **`proposal`** | view proposals and drafts | create / submit / reject / revoke proposals; manage drafts; batch-create tasks; manage task DAG; assign tasks | approve / close proposals |
| **`document`** | view documents | create / update documents | delete documents |
| **`task`** | view tasks | claim / release / submit / report tasks; self-check acceptance criteria | verify / reopen / close / delete tasks; mark acceptance criteria |
| **`project`** | view projects and project groups | create / update / delete projects and project groups; move projects between groups | granted by the `admin_agent` preset but currently not gated by any tool or route (reserved — treat as forward-compatibility) |

A permission is written as `{resource}:{action}` — for example `task:write` or `proposal:admin`.

Action semantics are cumulative by convention but **not automatically inherited**. Granting `task:admin` does **not** imply `task:read` or `task:write` — each bit must be granted explicitly. The three presets below do grant the expected read/write prefix, so in practice this only matters when you build a custom permission set.

---

## 2. Role Presets

The UI ships three named presets that expand to a fixed permission set. They exist so common agent shapes stay one click away; they are **not** a separate authorization mechanism. Under the hood, a preset is just a shortcut for a specific subset of the 15 bits.

| Preset | Expanded Permissions | Count | Typical Use |
|---|---|:---:|---|
| `developer_agent` | `*:read` + `task:write` | **6** | Executes tasks, reports work, submits for verification |
| `pm_agent` | `*:read` + `idea:write` + `proposal:write` + `document:write` + `task:write` + `project:write` | **10** | Runs elaboration, drafts proposals, decomposes tasks |
| `admin_agent` | all 15 bits (`*:read` + `*:write` + `*:admin`) | **15** | Proxies human approval: verifies tasks, approves proposals, deletes entities |

The authoritative mapping (`ROLE_PRESETS`) lives in `backend/app/auth/permissions.py`.

> ⚠️ `*:admin` permissions are **human-level**. They cover proposal approval, task verification, and entity deletion — actions that normally require a human reviewer. Grant them only to agents that intentionally automate approval workflows.

### The `Custom` option

Any Agent can layer additional permission bits on top of (or instead of) a preset. The UI calls this **Custom**; the API calls it `permissions[]` on the Agent record. Common combinations:

- **Read-only auditor**: no preset, custom = `*:read` only → can list and inspect everything, cannot mutate.
- **Self-verifying developer**: `developer_agent` preset + `task:admin` → can verify tasks without waiting for an admin. Note that `task:admin` is not author-scoped — it lets the agent verify any task in its company, not just ones it worked on.
- **PM with admin approval**: `pm_agent` preset + `proposal:admin` → can approve proposals (any proposal, not only its own — admin bits don't distinguish author from reviewer, so this effectively bypasses human review across the whole pipeline).

---

## 3. Effective Permissions

An Agent's **effective permission set** is what actually decides what the agent can do. It's computed once per request and threaded through the auth context.

```python
# backend/app/auth/permissions.py
compute_effective_permissions(
    roles,   # e.g. ["developer_agent"]
    custom,  # e.g. ["task:admin"]
) -> list[str]
```

The function returns the **union** of:

1. Every preset named in `roles`, expanded via `ROLE_PRESETS`.
2. Every entry in the custom `permissions` that passes `is_valid_permission` (invalid strings are silently dropped).

Order of precedence doesn't matter — it's pure set union. Short role names (`pm`, `developer`, `admin`) are normalized to their `_agent` form and resolve to the same presets.

### Example

An Agent with `roles: ["pm_agent"]` and `permissions: ["task:admin"]` has:

```
{ *:read } ∪ { idea:write, proposal:write, document:write, task:write, project:write } ∪ { task:admin }
= 11 permissions total
```

---

## 4. How Permissions Gate Access

### 4.1 MCP tool visibility

Each permission-gated MCP tool declares **exactly one** required permission. The mapping (`TOOL_PERMISSIONS`) lives in `backend/app/mcp/permissions.py`.

- At registration time, `is_registered` (in `backend/app/mcp/permissions.py`) checks whether the agent's effective set contains the tool's required permission. If yes, the tool is listed by the MCP server and callable; if no, it's simply absent from the tool list the agent sees and calling it fails.
- **Public-namespaced tools** can appear for every agent, while the central
  authorization wrapper still checks capabilities at call time. Mapped resource
  reads require the corresponding `:read` bit; project/group reads require
  `project:read`. Search returns only requested entity types whose read bits the
  Agent has. Comment capabilities follow their target resource.
  - `foundry_update_task` field edits and `foundry_create_tasks` require
    `task:write`. Status transitions (`in_progress`, `to_verify`) also retain the
    task-assignee check in the handler.
  - Capability checks and owner-derived project/group access both apply before
    handlers or presence delivery. An owner's inherited group role cannot supply
    a missing capability bit.

For the full tool → required-permission matrix, see [MCP_TOOLS.md](./MCP_TOOLS.md).

### 4.2 REST API gating

REST routes use a dependency factory:

```python
# backend/app/auth/dependencies.py
@router.post("/tasks/{uuid}/verify")
async def verify_task(uuid: str, auth=Depends(require_agent_permission("task:admin"))):
    ...  # auth is an AgentAuthContext or a SuperAdminAuthContext here
```

- If the caller is an **Agent** without the required permission → `403 Missing permission: task:admin`.
- If the caller is a **human User** → `require_agent_permission` does **not** apply; human routes use `require_user` or cookie-based auth instead.
- **SuperAdmin** bypasses all permission checks (a valid `admin_session` cookie is accepted before any permission bit is examined).

For routes that serve both humans and agents, use `check_agent_permission(auth, permission)` inside the handler — it returns for users / super_admins and raises a 403 `ApiError` for agents missing the bit.

### 4.3 In-handler checks

For ad-hoc checks (e.g. inside a service function where you already have the auth context):

```python
from app.auth.dependencies import check_agent_permission

check_agent_permission(auth, "proposal:admin")  # raises 403 for an agent without the bit
```

Ask about permissions, not presets: `roles` only selects a preset and is not the authorization source of truth.

---

## 5. The Agent Record

The `Agent` model (`backend/app/models/schema.py`) carries two relevant columns:

| Column | Type | Meaning |
|---|---|---|
| `roles` | `string[]` | **Preset selector** — one or more of `developer_agent` / `pm_agent` / `admin_agent`. The short `pm` / `developer` / `admin` aliases are accepted and normalized. |
| `permissions` | `string[]` | **Custom permission bits** layered on top of the preset(s). Plain `resource:action` strings. |

API Keys do not carry their own permission state — each key inherits its Agent's permissions at authentication time (`backend/app/auth/api_key.py` → `validate_api_key`, then `compute_effective_permissions`). Rotating a key doesn't change permissions; editing the Agent does.

### Checkin output shape

`foundry_checkin` returns permissions in a **resource-aggregated** shape, not a flat array. This is deliberate: it's compact (every resource listed once, not five times), stable (actions are sorted in canonical order), and easy for skills / plugin hooks to consume:

```json
{
  "agent": {
    "uuid": "...",
    "name": "My PM Agent",
    "permissions": {
      "idea":     ["read", "write"],
      "proposal": ["read", "write"],
      "document": ["read", "write"],
      "project":  ["read"],
      "task":     ["read", "write"]
    }
  }
}
```

Resources with zero granted actions are omitted from the object (so a pure `*:read` agent sees five one-element arrays; a truly scoped agent might see only two or three keys). The aggregation helper is `group_permissions_by_resource` in `backend/app/services/checkin.py`.

---

## 6. UI Surface

The permission picker appears in three places, all sharing one component (`src/components/AgentFormFields.tsx` → `AgentPermissionPicker`):

1. **Onboarding** — first-time users pick a preset while creating their initial Agent.
2. **Settings → Agents → Create** — creating a new Agent.
3. **Settings → Agents → Edit** — editing an existing Agent.

The picker renders the 5 × 3 grid with a preset selector on top. Clicking a preset fills the grid; any checkbox toggle that diverges from the preset flips the selector to **Custom** automatically. The Admin column (`*:admin`) is always interactive — toggling it on a preset doesn't lock the form, it just shifts to Custom with the admin bit included.

---

## 7. Designing New Endpoints

When you add a new MCP tool or REST route, decide on the right permission bit up front:

1. **Is this a read?** → `{resource}:read`.
2. **Does it mutate normal-course state** (claim a task, report work, edit a doc)? → `{resource}:write`.
3. **Does it substitute for human judgment** (approve, verify, delete)? → `{resource}:admin`.

Then:

- **MCP tool**: add an entry to `TOOL_PERMISSIONS` in `backend/app/mcp/permissions.py` and implement the handler in `backend/app/mcp/tools.py`. `backend/tests/test_mcp.py` checks the resulting tool lists against the permission profiles in `contract/mcp-tools.json`.
- **REST route**: add `Depends(require_agent_permission(permission))` to the route. If the route serves humans and agents, use `check_agent_permission` inside instead.
- **Service layer**: service functions generally don't gate on permissions themselves — they trust that the route or tool layer already gated. Exception: additional ownership / assignee / status guards (e.g. "only the assignee can submit for verify") live at the service layer and run **after** the permission gate.

---

## 8. Source of Truth

| Concept | File |
|---|---|
| Permission bits (`RESOURCES`, `ACTIONS`, `ALL_PERMISSIONS`), role presets, `compute_effective_permissions` | `backend/app/auth/permissions.py` |
| `require_agent_permission`, `check_agent_permission` | `backend/app/auth/dependencies.py` |
| `group_permissions_by_resource` (checkin shape) | `backend/app/services/checkin.py` |
| MCP tool → required-permission map, `is_registered` | `backend/app/mcp/permissions.py` |
| Per-call project access gate for MCP tools | `backend/app/mcp/access.py` |
| UI picker | `src/components/AgentPermissionPicker.tsx`, `src/components/AgentFormFields.tsx` |

If any of the above drift from this doc, update the doc — the code is authoritative.

## 9. Project and group access

Capability bits operate together with the Agent owner's effective project role.
Private projects resolve the maximum of explicit group membership and local
project membership. Public group access does not implicitly open Private
children. Explicit group Admins remain Admins of every child.

Group discovery through a locally accessible child grants basic context and
filtered child data; it grants no group administration. See
[Project group access](./PROJECT_GROUP_ACCESS.md) for roles, confirmation
contracts, retained grants, initialization and REST/MCP behavior.
