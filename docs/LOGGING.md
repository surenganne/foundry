# Logging Architecture

Foundry logs as structured JSON. The API (FastAPI) uses Python's standard `logging` module with a JSON formatter that redacts credentials. The Next.js UI has a small pino-based logger for its middleware and a lightweight wrapper for browser code. An ESLint `no-console` rule keeps direct `console.*` calls out of UI code.

## Modules

| Module | Path | Runtime | Description |
|--------|------|---------|-------------|
| **API Logger** | `api/app/core/logging.py` | Python (API) | JSON formatter, redaction, `configure_logging()` |
| **Request Context** | `api/app/core/request_context.py` | Python (API) | Pure-ASGI middleware: per-request `requestId` and a path-only access log |
| **UI Server Logger** | `web/src/lib/logger.ts` | Node.js / Edge | pino logger used by `web/src/middleware.ts` |
| **Client Logger** | `web/src/lib/logger-client.ts` | Browser | Thin wrapper over `console.*` with level gating and `[Foundry]` prefix |

## API Logger

### Log Levels

Standard Python levels are mapped to pino-compatible numbers in the output: `DEBUG` (20), `INFO` (30), `WARNING` (40), `ERROR` (50), `CRITICAL` (60).

### Output Format

Every log line is a single JSON object written to stdout (CloudWatch / ELK ready):

```json
{"level":30,"time":1700000000000,"service":"foundry","module":"http","msg":"request","requestId":"...","method":"GET","path":"/api/health","status":200,"ms":1.2}
```

`module` is the logger name without the `foundry.` prefix. Extra fields passed through `extra={...}` appear as top-level keys. Exceptions are reduced to `err: { type, message }`.

### Loggers

Modules obtain a named logger with `logging.getLogger("foundry.<name>")`. Current loggers include `http`, `auth`, `auth.oidc`, `auth.sso`, `auth-throttle`, `errors`, `event_bus`, `health`, `identity`, `sse`, `sse-events`, `sse-notifications`, plus `app.mcp.tool` for MCP tool calls.

```python
import logging

log = logging.getLogger("foundry.event_bus")
log.info("Connected", extra={"name": "cache"})
```

### Redaction

Nothing credential-like may reach a log line. `redact()` and `redact_text()` scrub every message and extra field:

- Values under keys that look sensitive (`authorization`, `cookie`, `password`, `secret`, `token`, `api_key`, `credential`, `hash`) become `<redacted>`
- JWTs become `<jwt>`
- `fnd_` API keys become `<apikey>`
- `Bearer` / `Basic` credentials and URL userinfo are replaced with `<redacted>`

The `httpx` / `httpcore` loggers are held at `WARNING` because they log full outbound URLs (OIDC discovery and token URLs can carry codes in the query), and `uvicorn.access` is disabled in favour of the request logger below.

### Request Context

`RequestContextMiddleware` (`api/app/core/request_context.py`) is a pure ASGI middleware, so it does not interfere with SSE streaming. For every HTTP request it:

1. Generates a `requestId` (UUID) and stores it in a `ContextVar`; the JSON formatter adds it to every log line emitted during the request
2. Logs one `request` line with method, **path only** (never the query string, because credential links carry tokens there), status and duration in milliseconds
3. Skips logging entirely for the credential-accept paths (`/login/local/accept`, `/api/auth/local/accept`)

MCP tool calls log parameter **names** only, never values, because values can contain PII or secrets (`api/app/mcp/presence.py`).

## UI Server Logger

`web/src/lib/logger.ts` is a pino logger (`service: "foundry"`) used by `web/src/middleware.ts` through a module-scoped child logger (`module: "middleware"`). It prints pretty output via `pino-pretty` in development and JSON in production; the Edge Runtime always emits JSON.

## Client Logger

`clientLogger` is a zero-dependency wrapper that:

- Prefixes all messages with `[Foundry]` for easy DevTools filtering
- Gates output by level — production suppresses `debug` and `info`
- Delegates to native `console.debug/info/warn/error` (preserves browser stack traces)

```typescript
import { clientLogger } from "@/lib/logger-client";

clientLogger.error("Failed to fetch", error);
// DevTools: [Foundry] Failed to fetch Error: ...
```

## Environment Variables

| Variable | Scope | Default | Description |
|----------|-------|---------|-------------|
| `LOG_LEVEL` | API | `info` | Minimum API log level (`debug`, `info`, `warning`, `error`, `critical`); unknown values fall back to `info` |
| `LOG_LEVEL` | UI server | `debug` (dev) / `info` (prod) | Minimum level for the UI middleware logger |
| `NEXT_PUBLIC_LOG_LEVEL` | Client | `debug` (dev) / `warn` (prod) | Minimum browser log level. Accepts: `debug`, `info`, `warn`, `error` |

### Examples

```bash
# API with debug output
LOG_LEVEL=debug uv run uvicorn app.main:app --port 8000

# API in Docker Compose: set LOG_LEVEL on the api service environment
```

## ESLint Enforcement

`web/eslint.config.mjs` includes:

```javascript
{ rules: { "no-console": "warn" } }
```

Only `web/src/lib/logger-client.ts` is exempted via inline `eslint-disable` comments (it must wrap `console.*` by design). Other UI code must use `logger` or `clientLogger`.

## Adding Logs to New Code

**API (routers, services, core, MCP):**

```python
import logging

log = logging.getLogger("foundry.my_module")

log.info("Server started")
log.warning("Connection lost, retrying", extra={"retryInMs": 5000})
log.error("Failed to process request", exc_info=True)
```

Never log credentials, tokens or personal data; redaction is a safety net, not a licence.

**Client-side (React components, contexts, pages):**

```typescript
import { clientLogger } from "@/lib/logger-client";

clientLogger.error("Failed to load data", error);
clientLogger.debug("Component mounted");
```
