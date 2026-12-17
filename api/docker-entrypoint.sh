#!/bin/sh
# Run schema migrations (advisory-locked, safe with several replicas), then start the API.
# Set FOUNDRY_SKIP_MIGRATIONS=1 where migrations run as a separate one-off task (e.g. ECS).
set -eu
if [ "${FOUNDRY_SKIP_MIGRATIONS:-0}" != "1" ]; then
  python -m app.migrate
fi
exec "$@"
