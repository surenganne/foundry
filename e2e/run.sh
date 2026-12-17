#!/usr/bin/env bash
# E2E driver. Usage: ./run.sh up | reset | test [pytest args] | record | down | logs
#   up      generate per-run credentials (.e2e.env, mode 600), build+start db/redis/app, load the seed
#   up-api  also build+start the FastAPI `api` service on :18638 (needs `up` first)
#   reset   reload the seed (truncates ALL tables) and flush redis (rate-limit counters)
#   test    reset, then run the pytest suite against $E2E_BASE_URL (default http://localhost:18637)
#   record  like test, but (re)writes golden recordings — run ONLY against the legacy backend
#   down    stop the stack, delete volumes and the generated credentials
set -euo pipefail
cd "$(dirname "$0")"
C=(docker compose --profile api -f docker-compose.e2e.yml --env-file .e2e.env)

creds() { [ -f .e2e.env ] || (umask 077; uv run --quiet python -m harness.creds > .e2e.env); }
reset() { ./reset.sh; }
load_env() { set -a; . ./.e2e.env; set +a; }

case "${1:-}" in
  up)     creds; "${C[@]}" up -d --build --wait db redis app; reset; echo "stack ready on :18637" ;;
  up-api)  load_env; "${C[@]}" up -d --build --wait api; echo "api ready on :18638" ;;
  reset)  reset ;;
  test)   load_env; reset; uv run --quiet pytest tests "${@:2}" ;;
  record) load_env; reset; E2E_RECORD=1 uv run --quiet pytest tests/test_golden.py "${@:2}" ;;
  down)   "${C[@]}" down -v --remove-orphans; rm -f .e2e.env ;;
  logs)   "${C[@]}" logs --tail=200 "${@:2}" ;;
  *)      sed -n 2,8p "$0"; exit 2 ;;
esac
