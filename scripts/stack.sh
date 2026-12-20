#!/usr/bin/env bash
# One entry point for running Foundry on a single machine.
#
#   scripts/stack.sh up [--url https://foundry.example.com] [--port 8637]   build and start web + api + db + redis
#   scripts/stack.sh dev                                                      db + redis in Docker, API and UI on the host with reload
#   scripts/stack.sh down [--volumes]    scripts/stack.sh logs    scripts/stack.sh status
#
# Secrets are generated once into .env.stack (mode 0600, git-ignored) and reused on every later run.
# Bash 3.2 compatible (macOS).
set -euo pipefail
set +x

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="${FOUNDRY_STACK_ENV:-$ROOT/.env.stack}"
cd "$ROOT"

# .env.stack is the single source of truth: a stale variable exported in your shell must not override it
# (Compose gives the shell precedence over --env-file).
unset FOUNDRY_DB_PASSWORD FOUNDRY_REDIS_PASSWORD NEXTAUTH_SECRET COOKIE_SECURE FOUNDRY_PORT FOUNDRY_PUBLIC_URL \
  DEFAULT_USER DEFAULT_PASSWORD SUPER_ADMIN_EMAIL SUPER_ADMIN_PASSWORD_HASH

fail() { echo "ERROR: $*" >&2; exit 1; }
need() { command -v "$1" >/dev/null 2>&1 || fail "$1 is required: $2"; }
rand() { openssl rand -base64 "$1" | tr -d '/+=\n'; }

compose() { docker compose --env-file "$ENV_FILE" "$@"; }

set_var() { # set_var NAME VALUE: replace or append in the env file
  local tmp; tmp="$(mktemp)"
  grep -v "^$1=" "$ENV_FILE" > "$tmp" || true
  printf '%s=%s\n' "$1" "$2" >> "$tmp"
  cat "$tmp" > "$ENV_FILE"; rm -f "$tmp"
}

ensure_env() {
  if [ -f "$ENV_FILE" ]; then
    # Older env files predate connectors; add the key once, never rotate it (stored credentials depend on it).
    grep -q '^INTEGRATIONS_ENCRYPTION_KEY=' "$ENV_FILE" || set_var INTEGRATIONS_ENCRYPTION_KEY "$(openssl rand 32 | base64 | tr '+/' '-_')"
    return 0
  fi
  need openssl "install OpenSSL to generate secrets"
  umask 077
  : > "$ENV_FILE"
  set_var FOUNDRY_DB_PASSWORD "$(rand 24)"
  set_var FOUNDRY_REDIS_PASSWORD "$(rand 24)"
  set_var NEXTAUTH_SECRET "$(openssl rand -base64 32)"
  set_var INTEGRATIONS_ENCRYPTION_KEY "$(openssl rand 32 | base64 | tr '+/' '-_')"
  set_var COOKIE_SECURE false
  set_var FOUNDRY_PORT 8637
  set_var DEFAULT_USER "admin@foundry.local"
  set_var DEFAULT_PASSWORD "$(rand 18)"
  NEW_ENV=1
}

read_var() { grep "^$1=" "$ENV_FILE" | head -1 | cut -d= -f2-; }

cmd="${1:-help}"; [ $# -gt 0 ] && shift

case "$cmd" in
  up)
    need docker "install Docker with Compose v2"
    URL=""; PORT=""
    while [ $# -gt 0 ]; do
      case "$1" in
        --url) URL="${2:?--url needs a value}"; shift 2 ;;
        --port) PORT="${2:?--port needs a value}"; shift 2 ;;
        *) fail "unknown option $1" ;;
      esac
    done
    NEW_ENV=""; ensure_env
    if [ -n "$PORT" ]; then set_var FOUNDRY_PORT "$PORT"; fi
    if [ -n "$URL" ]; then
      case "$URL" in https://*) ;; *) fail "--url must be an https:// URL (TLS terminates in front of Foundry)" ;; esac
      set_var FOUNDRY_PUBLIC_URL "${URL%/}"; set_var COOKIE_SECURE true
    fi
    compose up -d --build --wait
    echo
    echo "Foundry is running at ${URL:-http://localhost:$(read_var FOUNDRY_PORT)}"
    if [ -n "$NEW_ENV" ]; then
      echo "Sign in as $(read_var DEFAULT_USER) with the password stored in $ENV_FILE (DEFAULT_PASSWORD)."
    else
      echo "Credentials and secrets are in $ENV_FILE (kept private; never commit it)."
    fi
    ;;
  down)
    need docker "install Docker with Compose v2"
    ensure_env
    if [ "${1:-}" = "--volumes" ]; then compose down -v; else compose down; fi
    ;;
  logs) ensure_env; compose logs -f --tail 100 web api ;;
  status) ensure_env; compose ps ;;
  dev)
    need docker "install Docker with Compose v2"; need uv "https://docs.astral.sh/uv/"; need pnpm "npm i -g pnpm"
    ensure_env
    DB_PORT="${FOUNDRY_DEV_DB_PORT:-55432}"; REDIS_PORT="${FOUNDRY_DEV_REDIS_PORT:-56379}"
    export FOUNDRY_DEV_DB_PORT="$DB_PORT" FOUNDRY_DEV_REDIS_PORT="$REDIS_PORT"
    compose -f docker-compose.yml -f docker-compose.dev.yml up -d --wait db redis
    set -a; . "$ENV_FILE"; set +a
    export DATABASE_URL="postgresql://foundry:$FOUNDRY_DB_PASSWORD@127.0.0.1:$DB_PORT/foundry"
    export REDIS_URL="redis://default:$FOUNDRY_REDIS_PASSWORD@127.0.0.1:$REDIS_PORT"
    export NEXTAUTH_URL="http://localhost:8637" NODE_ENV=development COOKIE_SECURE=false
    export FOUNDRY_API_URL="http://127.0.0.1:8000"
    [ -d node_modules ] || pnpm install
    (cd api && uv sync && uv run python -m app.migrate)
    PIDS=""
    trap 'kill $PIDS 2>/dev/null || true' EXIT INT TERM
    (cd api && exec uv run uvicorn app.main:app --reload --host 127.0.0.1 --port 8000) & PIDS="$!"
    pnpm dev & PIDS="$PIDS $!"
    echo "UI: http://localhost:8637   API: http://127.0.0.1:8000   (Ctrl+C stops both; 'stack.sh down' stops the database)"
    wait
    ;;
  *)
    sed -n '2,8p' "$0" | sed 's/^# \{0,1\}//'
    ;;
esac
