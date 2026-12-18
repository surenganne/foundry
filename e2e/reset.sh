#!/usr/bin/env bash
# Fast state reset (~0.3s): reload the synthetic seed (truncates ALL tables first) and flush redis.
# Called before every test by harness/reset.py, and by run.sh for `up`/`reset`. Needs the stack up and .e2e.env present.
set -euo pipefail
cd "$(dirname "$0")"
set -a; . ./.e2e.env; set +a
C=(docker compose -f docker-compose.e2e.yml --env-file .e2e.env)
"${C[@]}" exec -T db psql -q -U foundry -d foundry -v ON_ERROR_STOP=1 \
  -v admin_hash="$E2E_ADMIN_HASH" -v apikey_hash="$E2E_APIKEY_HASH" -v apikey_prefix="$E2E_APIKEY_PREFIX" \
  -f /seed/seed.sql >/dev/null
"${C[@]}" exec -T redis sh -c 'redis-cli -a "$REDIS_PW" FLUSHALL' >/dev/null 2>&1
