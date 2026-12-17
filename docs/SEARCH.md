# Global Search — Technical Design

**Version**: 1.0
**Updated**: 2026-03-20

---

## 1. Overview

Foundry Global Search provides unified search across 6 entity types: Task, Idea, Proposal, Document, Project, and Project Group. Users and AI agents can quickly locate any entity via the REST API, MCP tool, or the Cmd+K command palette UI.

## 2. Architecture

```
┌─────────────────────────────────────────────────┐
│  Frontend (global-search.tsx)                    │
│  Cmd+K Dialog · Filter Tabs · Keyboard Nav      │
│  Scope Selector (Global / Group / Project)       │
└──────────────────┬──────────────────────────────┘
                   │ GET /api/search?q=...&scope=...
                   ▼
┌─────────────────────────────────────────────────┐
│  REST API (backend/app/api/search.py)            │
│  Auth · Param Validation · Scope Resolution      │
└──────────────────┬──────────────────────────────┘
                   │
                   ▼
┌─────────────────────────────────────────────────┐
│  Search Service (backend/app/services/search.py) │
│  Per-type SQLAlchemy queries · Snippets          │
│  Unified Sort · Scope Filtering · Counts         │
└──────────────────┬──────────────────────────────┘
                   │
    ┌──────────────┼──────────────┐
    ▼              ▼              ▼
┌────────┐  ┌──────────┐  ┌───────────┐
│  Task  │  │   Idea   │  │ Proposal  │  ...
│  table │  │   table  │  │   table   │
└────────┘  └──────────┘  └───────────┘

┌─────────────────────────────────────────────────┐
│  MCP Tool (foundry_search)                        │
│  Backend: backend/app/mcp/tools.py               │
│  Same search service backend                     │
└─────────────────────────────────────────────────┘

┌─────────────────────────────────────────────────┐
│  OpenClaw Plugin (common-tools.ts)               │
│  Proxy tool → mcpClient.callTool()               │
└─────────────────────────────────────────────────┘
```

## 3. Searchable Entities & Fields

| Entity | Search Fields | Status Field | Scope Filtering |
|--------|--------------|--------------|-----------------|
| Task | title, description | status | projectUuid |
| Idea | title, content | status | projectUuid |
| Proposal | title, description | status | projectUuid |
| Document | title, content | type (as status) | projectUuid |
| Project | name, description | "active" (fixed) | uuid directly |
| Project Group | name, description | "active" (fixed) | uuid directly |

## 4. Search Strategy

### 4.1 Current: ILIKE Substring Matching

All queries use SQLAlchemy's `ilike`, which translates to PostgreSQL `ILIKE '%keyword%'`.

```python
where = [
    model.companyUuid == company_uuid,
    or_(model.title.ilike(f"%{query}%"), model.description.ilike(f"%{query}%")),
    model.projectUuid.in_(project_uuids),
]
```

A query that is a canonical UUID first tries an exact id lookup across the requested types and returns those hits (with an empty snippet) when any exist.

**Pros**: Simple, no extra dependencies, no schema changes.
**Cons**: No relevance ranking, no CJK word segmentation, performance degrades on large datasets.

### 4.2 Future: PostgreSQL Full-Text Search

When needed, add `to_tsvector` / `to_tsquery` with GIN indexes for:
- Relevance ranking (`ts_rank`)
- Match highlighting (`ts_headline`)
- Multi-language support (English + Chinese via `zhparser`)

## 5. Scope System

Three scope levels control the search boundary:

| Scope | Behavior | Parameter |
|-------|----------|-----------|
| `global` | All entities in the company | None |
| `group` | All projects within a Project Group | `scopeUuid` = group UUID |
| `project` | Single project | `scopeUuid` = project UUID |

### Scope Resolution

```
global  → projectUuid IN (projects the caller can access)
group   → accessible projects that belong to the group
project → the single project, if the caller can access it
```

Visibility always comes from the project-access engine first; the scope then narrows it. For `group` scope the service keeps the accessible projects that belong to the group (and only that group). For `project` scope, Project Group results are dropped.

### Scope Intelligence (UI)

The frontend automatically selects the default scope based on the current page:

| Current Page | Default Scope |
|-------------|---------------|
| `/projects` (global) | Global |
| `/project-groups/{uuid}` | Group (with group name) |
| `/projects/{uuid}/*` | This Project (with project name) |

Users can manually switch scope via the dropdown in the search header.

## 6. API Design

### 6.1 REST API

```
GET /api/search?q=keyword&scope=global&scopeUuid=xxx&types=task,idea&limit=20
```

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `q` | string | Yes | - | Search query |
| `scope` | enum | No | `global` | `global` \| `group` \| `project` |
| `scopeUuid` | string | No | - | Required when scope is `group` or `project` |
| `types` | string | No | all | Comma-separated: `task,idea,proposal,document,project,project_group` |
| `limit` | number | No | 20 | Max results (1-100) |

**Response**:

```json
{
  "success": true,
  "data": {
    "results": [
      {
        "entityType": "task",
        "uuid": "...",
        "title": "...",
        "snippet": "...matched context...",
        "status": "in_progress",
        "projectUuid": "...",
        "projectName": "...",
        "updatedAt": "2026-03-20T..."
      }
    ],
    "counts": {
      "tasks": 3, "ideas": 2, "proposals": 1,
      "documents": 4, "projects": 1, "projectGroups": 1
    }
  }
}
```

### 6.2 MCP Tool

```
foundry_search({
  query: "keyword",
  scope?: "global" | "group" | "project",
  scopeUuid?: "uuid",
  entityTypes?: ["task", "idea", "proposal", "document", "project", "project_group"]
})
```

Implemented in `backend/app/mcp/tools.py`. Entity types are limited to those the agent holds a `:read` permission for (`project_group` follows `project:read`), and results are capped at 50.

## 7. Search Execution

### 7.1 Per-type Queries

One query per requested entity type (task, idea, proposal, document, project, project group). Each returns up to `limit` rows (newest first) plus the total match count for that type.

```python
for kind in kinds:
    rows, total = await _search_type(session, kind, company_uuid, query, project_uuids, group_uuid, group_clause, limit)
    merged.extend(rows)
    counts[_COUNT_KEY[kind]] = total
```

### 7.2 Result Merging & Sorting

Results from all entity types are merged into a single array, sorted by `updatedAt` descending, then truncated to the requested `limit`.

### 7.3 Snippet Generation

For each result, a ~100 character snippet is extracted around the first match position:

1. Find the match position in the text (case-insensitive)
2. Calculate a window centered on the match
3. Adjust start to a word boundary if possible
4. Add ellipsis markers (`...`) when truncated

If the query doesn't match in the description/content, the beginning of the text is returned instead.

## 8. Frontend Design

### 8.1 Cmd+K Command Palette

The search UI is a Dialog-based command palette, inspired by Linear and Notion:

- **Trigger**: Sidebar button (desktop) / Header icon (mobile) / `Cmd+K` keyboard shortcut
- **Search Header**: Input field + Scope selector dropdown
- **Filter Tabs**: All / Tasks / Ideas / Proposals / Documents / Projects (server-side filtering)
- **Results List**: Scrollable list with keyboard navigation
- **Footer**: Keyboard hints (desktop only)

### 8.2 Keyboard Navigation

| Key | Action |
|-----|--------|
| `Cmd+K` / `Ctrl+K` | Open search dialog |
| `Esc` | Close dialog |
| `↑` / `↓` | Navigate results |
| `Enter` | Open selected result |

Selected result is visually highlighted and auto-scrolls into view.

### 8.3 Filter Tabs (Server-Side)

Clicking a filter tab sends a new API request with `types=<selected_type>`, returning up to 20 results of that specific type. This ensures the user sees the full Top 20 of each type, not just what happened to be in the mixed Top 20.

### 8.4 Responsive Design

| Aspect | Desktop | Mobile |
|--------|---------|--------|
| Trigger | Sidebar button with text + ⌘K badge | Header icon button |
| Dialog position | `top: 20%` | `top: 1rem` |
| Dialog width | `max-w: 600px` | `100vw - 2rem` |
| Footer hints | Visible | Hidden |
| Filter tabs | Inline | Horizontally scrollable |

### 8.5 Navigation

Clicking a result navigates to the entity's detail page:

| Entity Type | Route |
|-------------|-------|
| Task | `/projects/{projectUuid}/tasks/{taskUuid}` |
| Idea | `/projects/{projectUuid}/ideas/{ideaUuid}` |
| Proposal | `/projects/{projectUuid}/proposals/{proposalUuid}` |
| Document | `/projects/{projectUuid}/documents/{documentUuid}` |
| Project | `/projects/{projectUuid}/dashboard` |
| Project Group | `/projects` |

## 9. File Map

| File | Purpose |
|------|---------|
| `backend/app/services/search.py` | Core search logic, scope resolution, snippet generation |
| `backend/app/api/search.py` | REST API endpoint (`GET /api/search`) |
| `backend/app/mcp/tools.py` | `foundry_search` MCP tool |
| `src/components/global-search.tsx` | Cmd+K dialog component |
| `src/app/(dashboard)/layout.tsx` | Search trigger integration |
| `packages/openclaw-plugin/src/tools/common-tools.ts` | OpenClaw proxy tool |
| `messages/en.json` | i18n keys under `search.*` |

## 10. Multi-tenancy

All search queries are scoped by `companyUuid` from the authenticated actor's `AuthContext`. No cross-tenant data leakage is possible — every query includes `companyUuid` as a mandatory filter.
