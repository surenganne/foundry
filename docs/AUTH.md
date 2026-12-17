# Authentication Architecture

Foundry supports five authentication methods, all converging into a single unified `AuthContext` through the `resolve_auth()` function in `backend/app/auth/dependencies.py`. This document explains each method, how they are resolved, and how token lifecycle is managed.

---

## Table of Contents

1. [Unified AuthContext](#1-unified-authcontext)
2. [Authentication Methods](#2-authentication-methods)
   - [2.1 API Key (Agent)](#21-api-key-agent)
   - [2.2 OIDC (User)](#22-oidc-user)
   - [2.3 Default Auth (User)](#23-default-auth-user)
   - [2.4 Super Admin](#24-super-admin)
   - [2.5 Workspace Local Auth (User)](#25-workspace-local-auth-user)
3. [Resolution Cascade](#3-resolution-cascade)
4. [Token Lifecycle & Auto-Refresh](#4-token-lifecycle--auto-refresh)
5. [Multi-Tenancy](#5-multi-tenancy)
6. [Security Patterns](#6-security-patterns)
7. [Key Files](#7-key-files)

---

## 1. Unified AuthContext

All five authentication methods produce one of three context types, defined in `backend/app/auth/context.py`:

```
AuthContext = UserAuthContext | AgentAuthContext | SuperAdminAuthContext
```

| Context Type | `type` field | Key fields | Produced by |
|---|---|---|---|
| `UserAuthContext` | `"user"` | `company_uuid`, `actor_uuid`, `email`, `name`, `auth_type`, `workspace_admin` | OIDC, Default Auth, Workspace Local Auth |
| `AgentAuthContext` | `"agent"` | `company_uuid`, `actor_uuid`, `roles` (preset selector), `permissions` (effective 15-bit set), `agent_name`, `owner_uuid` | API Key |
| `SuperAdminAuthContext` | `"super_admin"` | `email` (no company_uuid) | Super Admin cookie |

Route handlers declare their authentication as FastAPI dependencies from `backend/app/auth/dependencies.py`:

```python
from app.auth.dependencies import require_auth, require_user, require_agent_permission

# Any authenticated caller (user or agent)
auth: AuthContext = Depends(require_auth)

# Humans only
user: UserAuthContext = Depends(require_user)

# Agents must hold the permission bit; a Super Admin cookie bypasses the check
auth = Depends(require_agent_permission("task:admin"))
```

`check_agent_permission(auth, "resource:action")` is the in-handler variant for routes that serve both humans and agents: users and Super Admins pass, agents must hold the bit (403 otherwise). Gate on permissions, not roles; roles are only preset selectors, not the authorization source of truth.

---

## 2. Authentication Methods

### 2.1 API Key (Agent)

**Purpose**: AI Agents accessing the MCP endpoint or REST APIs.

**Key files**: `backend/app/auth/api_key.py`

**How it works**:

1. Agent sends `Authorization: Bearer fnd_<random64bytes>`
2. `resolve_auth()` detects the `fnd_` prefix
3. `validate_api_key()` hashes the token with SHA-256 and looks up the `ApiKey` row by `keyHash`
4. Checks: not revoked, not expired, and the owning user (if any) is still eligible
5. Returns `AgentAuthContext` with the agent's `roles` (preset selector), `permissions` (effective 15-bit set — preset expansion ∪ custom), `company_uuid`, `actor_uuid`

**Key generation**: `generate_api_key()` creates `fnd_<32-byte-random-base64url>`. The raw key is shown once at creation time; only the SHA-256 hash is stored in the database.

**Security**: The key is only ever compared by its SHA-256 hash (database lookup by `keyHash`); keys are never logged.

**Agent permissions** determine which MCP tools are registered. Each Agent carries a **15-bit permission matrix** (5 resources × 3 actions). `roles[]` only selects one of three presets; the real authorization source is the effective `permissions[]` set (preset expansion ∪ custom permissions). See [ARCHITECTURE.md §6.3](./ARCHITECTURE.md#63-permission-model) for the full matrix.

**Role Preset → Expanded Permissions** (see `ROLE_PRESETS` in `backend/app/auth/permissions.py`):

| Preset | Expanded Permissions | Representative Tools |
|---|---|---|
| `developer_agent` | `*:read` + `task:write` (6 perms) | Task claim/release, submit for verify, report work, sessions |
| `pm_agent` | `*:read` + `idea:write` + `proposal:write` + `document:write` + `task:write` + `project:write` (10 perms) | Proposal/document/task creation, draft management, assignment |
| `admin_agent` | All 15 perms (`*:read` + `*:write` + `*:admin`) | Approve/reject proposals, verify/reopen/close tasks, delete entities |

Custom agents layer additional permission bits on top of any preset (e.g. a Developer agent with `task:admin` to self-verify, or a read-only auditor with only `*:read`). MCP tool visibility is driven by the effective set; REST routes gate via `require_agent_permission("resource:action")`.

### 2.2 OIDC (User)

**Purpose**: Enterprise SSO login for human users.

**Key files**: `backend/app/auth/oidc.py`, `backend/app/api/auth_sso.py`, `src/lib/oidc.ts`, `src/app/login/page.tsx`, `src/app/login/callback/page.tsx`, `src/middleware.ts`

**Flow**:

1. User enters email on login page
2. `POST /api/auth/identify` checks if the email's company has OIDC configured
3. Frontend redirects to the OIDC provider's `/authorize` endpoint (PKCE, no client secret)
4. Provider redirects back with authorization code
5. Frontend exchanges code for tokens via the provider's token endpoint
6. `POST /api/auth/callback` receives `companyUuid`, `oidcSub`, `email`, `accessToken`, `refreshToken`; the server verifies the access token (signature, issuer, company, and that its `sub` matches `oidcSub`) before trusting any of it
7. Server finds-or-creates user by `(companyUuid, oidcSub)`
8. Sets four HTTP-only cookies:

| Cookie | Purpose | Max-Age |
|---|---|---|
| `oidc_access_token` | Access token for API calls | Token lifetime + 60 s |
| `oidc_refresh_token` | Refresh token for auto-renewal | 30 days |
| `oidc_client_id` | For middleware token refresh | 30 days |
| `oidc_issuer` | For JWKS discovery | 30 days |

**Token verification** (`verify_oidc_access_token()`):
- Decodes the token (unverified) to extract the `iss` claim and looks up the company that an administrator configured for that issuer; an unknown issuer never triggers a JWKS fetch
- Fetches JWKS from `{issuer}/.well-known/jwks.json` (cached per issuer by PyJWT's `PyJWKClient`)
- Verifies the JWT signature with PyJWT; only asymmetric algorithms (RS*/ES*) are accepted and `exp` and `sub` are required
- Rejects non-access tokens (`token_use`) and companies that are not OIDC-enabled
- Finds the user in the DB by `(companyUuid, oidcSub)` and rejects deleted or inactive users

**OIDC configuration** is stored per-company in the database (set by Super Admin):
- `Company.oidcIssuer` — the OIDC provider URL
- `Company.oidcClientId` — the client ID
- `Company.oidcEnabled` — boolean toggle

### 2.3 Default Auth (User)

**Purpose**: Simple email/password login for development and demo deployments without OIDC infrastructure.

**Key files**: `backend/app/api/auth_sso.py` (`/api/auth/default-login`), `backend/app/auth/tokens.py`, `backend/app/auth/user_session.py`

**Environment variables**:

```bash
DEFAULT_USER="dev@foundry.local"
DEFAULT_PASSWORD="foundry123"
```

When both are set, default auth is enabled and the login page shows an email/password form (`GET /api/auth/check-default` reports this to the UI).

**Flow**:

1. User enters email + password
2. `POST /api/auth/default-login` verifies email matches `DEFAULT_USER` (case-insensitive) and compares the password to `DEFAULT_PASSWORD` in constant time; attempts are throttled
3. `find_or_create_default_user()` auto-provisions company (from email domain) and user in the database
4. Creates one self-signed HS256 JWT:

| Token | Cookie name | Expiry | Contents |
|---|---|---|---|
| Session token | `user_session` | 365 days (local-dev longevity) | Full user payload (`userUuid`, `companyUuid`, `email`, `name`, `oidcSub`) |

5. Sets it as an HTTP-only cookie

**No refresh arm**: default auth is a single long-lived JWT. There is no refresh token and no middleware refresh branch for it. When the token eventually expires, the session probe's verdict simply routes to re-login.

### 2.4 Super Admin

**Purpose**: Platform-level administration (company management, OIDC configuration, entity management across all tenants).

**Key files**: `backend/app/api/identity.py` (`/api/admin/login`, `/api/admin/session`), `backend/app/auth/tokens.py`

**Environment variables**:

```bash
SUPER_ADMIN_EMAIL="admin@example.com"
SUPER_ADMIN_PASSWORD_HASH="$2b$10$..."   # bcrypt hash
```

**Flow**:

1. `POST /api/auth/identify` detects the email matches `SUPER_ADMIN_EMAIL`
2. Redirects to `/login/admin?email=...`
3. User enters password
4. `POST /api/admin/login` verifies password using `bcrypt.checkpw()` against `SUPER_ADMIN_PASSWORD_HASH`
5. Creates an HS256 JWT with `{ type: "super_admin", email }`, 24-hour expiry
6. Sets `admin_session` HTTP-only cookie

**Restrictions**: `SuperAdminAuthContext` has no `companyUuid` — it operates across all tenants. Not subject to multi-tenancy scoping.

---

### 2.5 Workspace Local Auth (User)

**Purpose**: Tenant-local managed username/password accounts, distinct from the deployment-level default-auth fallback. Superadmin explicitly creates a local workspace and its first administrator; Workspace Admin then manages local accounts through `/settings/users`.

**Key files**: `backend/app/services/local_auth.py`, `backend/app/services/local_users.py`, `backend/app/api/auth.py` (`/api/auth/local/*`), `backend/app/api/workspace_users.py`.

The unified login discovers an existing local username/email, presents workspace choices when needed, and independently verifies the selected local company/account/password at login. Invitations/reset links let recipients establish their own bcrypt password. Successful local login issues an HttpOnly `user_session` JWT with a one-hour lifetime, `authType: "local"` and `sessionVersion`; it has no OIDC refresh arm. Each request reloads tenant-bound active account state and generation, so disable/remove/reset/privilege changes invalidate old sessions. Owned Agent keys also recheck current owner eligibility without changing existing project-access ceilings.

For initialization, trusted-origin link handoff, last-admin recovery, tombstones, limits and isolated verification, see [Local workspace accounts](WORKSPACE_LOCAL_USERS.md) / .

## 3. Resolution Cascade

`resolve_auth()` in `backend/app/auth/dependencies.py` is the single entry point for all authentication of user and agent callers. It tries methods in priority order, returning immediately on the first success:

```
Step 1: Authorization header (Bearer token)
  ├─ fnd_* prefix   → API Key validation     → AgentAuthContext
  └─ RS*/ES* JWT    → OIDC token verification → UserAuthContext

Step 2: Foundry JWT (HS256)
  └─ Bearer JWT first, then the user_session cookie → UserAuthContext

Step 3: OIDC cookie (for SSE/EventSource — no Authorization header)
  └─ oidc_access_token cookie → OIDC verification → UserAuthContext

Step 4: return null (unauthenticated → 401)
```

The Super Admin session is deliberately not part of this cascade: `get_super_admin()` / `require_super_admin` read the `admin_session` cookie separately, and `require_agent_permission()` lets a valid Super Admin cookie through without permission checks.

**Token type detection**: `is_oidc_token()` distinguishes OIDC JWTs from Foundry self-signed JWTs by checking:
- Not a `fnd_` API key
- Valid 3-part JWT structure
- Header algorithm is RS* or ES* (asymmetric = OIDC) vs HS* (symmetric = Foundry)

---

## 4. Token Lifecycle & Auto-Refresh

Token refresh is handled at two layers:

### Layer 1: Edge Middleware (`src/middleware.ts`)

The middleware runs on every matcher-covered request (everything except static assets, `/login`, `/api/auth/*`) and refreshes OIDC tokens transparently before requests reach Server Components. It is the single renewal authority.

**OIDC users**:
1. Decode `oidc_access_token` cookie, check `exp` claim
2. If > 30 seconds until expiry → pass through
3. If expiring/expired (or the access cookie is gone but a refresh cookie exists) → call the discovered token endpoint with `oidc_refresh_token` + `oidc_client_id`
4. Write the new access token to both request and response cookies
5. **If refresh fails → pass the request through untouched.** The middleware NEVER clears cookies or redirects: a single invocation cannot distinguish a transient failure from a dead refresh token, so session death is decided exclusively by the client probe verdict (see Layer 2). Every attempt emits a structured `oidc_refresh` log line (outcome, path, token fingerprint).

**Default Auth users**: no middleware involvement — the `user_session` JWT is long-lived and self-contained.

### Layer 2: Client probe verdict (`src/contexts/auth-context.tsx`)

AuthProvider's `fetchSession()` probes `GET /api/session`. The probe is middleware-matcher-covered, so an expiring/expired access cookie is refreshed on the probe request itself. The verdict chain: probe → retry once (second refresh chance for transient failures) → on a second 401, attempt localStorage refresh-token recovery via `POST /api/auth/sync-token` (rebuilds the refresh-material cookies after an iOS cookie purge) → final probe → only then redirect to `/login`. The dashboard layout, root page, and login page consume the same contract; AuthProvider is the single session-death authority.

### Layer 3: Recovery endpoint (`/api/auth/sync-token`)

The only client→cookie write path. iOS Safari purges httpOnly cookies from backgrounded tabs while `oidc-client-ts`'s localStorage user survives; the recovery posts the stored (expired access token + live refresh token) pair, the server verifies the access token's **signature** (bounded exp tolerance — it identifies the company, it never authenticates), and rebuilds `oidc_refresh_token`/`oidc_client_id`/`oidc_issuer`. Real authentication still happens at the IdP on the next middleware refresh. `authFetch()` itself is a plain same-origin cookie fetch — no Bearer header, no silent renew, no retries.

### Token expiry summary

| Token | Expiry | Refresh mechanism |
|---|---|---|
| OIDC access token | ~1 hour (provider-dependent) | Middleware (external token endpoint) |
| OIDC refresh token | ~30 days (provider-dependent) | N/A (used to refresh access token; recoverable from localStorage after an iOS cookie purge) |
| Default Auth session (`user_session`) | 365 days | None (single long-lived JWT; expiry → re-login) |
| Super Admin session (`admin_session`) | 24 hours | None (expiry → re-login) |
| API Key | Configurable (or no expiry) | N/A (long-lived) |

---

## 5. Multi-Tenancy

All `AuthContext` types (except `SuperAdminAuthContext`) carry `company_uuid`. Every database query must be scoped:

```python
stmt = select(Task).where(
    Task.companyUuid == auth.company_uuid,  # Always required
    *other_filters,
)
```

This ensures data isolation between companies. Super Admin is the only context that can query across company boundaries.

---

## 6. Security Patterns

| Pattern | Implementation | Location |
|---|---|---|
| API Key hashing | SHA-256, only hash stored | `backend/app/auth/api_key.py` |
| Constant-time comparison | `hmac.compare_digest()` for the default password | `backend/app/api/auth_sso.py` |
| OIDC JWT verification | PyJWT + JWKS, asymmetric algorithms only | `backend/app/auth/oidc.py` |
| Foundry session JWTs | HS256 signed with `NEXTAUTH_SECRET`, verification fails closed | `backend/app/auth/tokens.py` |
| Super Admin password | bcrypt hash in env var | `backend/app/api/identity.py` |
| Login throttling | Fixed-window limits per identity and per client address (identify, login, accept) | `backend/app/auth/throttle.py` |
| HTTP-only cookies | All auth cookies | All auth routes |
| Secure flag | Production only | All auth routes |
| SameSite=Lax | All auth cookies | All auth routes |
| PKCE (OIDC) | No client secret needed | `src/lib/oidc.ts` |

---

## 7. Key Files

| File | Responsibility |
|---|---|
| `backend/app/auth/context.py` | `AuthContext` union type (`UserAuthContext`, `AgentAuthContext`, `SuperAdminAuthContext`) |
| `backend/app/auth/dependencies.py` | `resolve_auth()` cascade, FastAPI dependencies (`require_auth`, `require_user`, `require_agent_permission`, `require_super_admin`), `check_agent_permission` |
| `backend/app/auth/api_key.py` | API Key generation, SHA-256 hashing, validation |
| `backend/app/auth/oidc.py` | OIDC JWT verification via JWKS |
| `backend/app/auth/tokens.py` | Foundry session JWT creation/verification (`user_session`, `admin_session`) |
| `backend/app/auth/user_session.py` | Resolves a verified session token against current account state |
| `backend/app/auth/permissions.py` | Role presets and effective-permission computation |
| `backend/app/auth/cookies.py` | Session cookie helpers (HttpOnly, SameSite=Lax, Secure in production) |
| `backend/app/auth/throttle.py` | Login throttling |
| `src/lib/oidc.ts` | OIDC client configuration, `UserManager` factory |
| `src/lib/auth-client.ts` | Client-side `authFetch()`, OIDC silent renew, token sync |
| `src/middleware.ts` | Edge Middleware — auto-refresh for OIDC tokens |
| `backend/app/api/auth_sso.py` | `/api/auth/identify`, `/callback`, `/sync-token`, `/default-login` |
| `backend/app/api/auth.py` | `/api/auth/local/login`, `/local/accept`, `/logout`, `/me`, `/check-default` |
| `backend/app/api/identity.py` | `/api/session` probe, `/api/admin/login`, `/api/admin/session` |
| `src/app/login/page.tsx` | Login page UI (email input, password form, OIDC redirect) |
| `src/app/login/callback/page.tsx` | OIDC callback page (code exchange) |
| `src/app/(dashboard)/layout.tsx` | Dashboard layout — session check + refresh on mount |
