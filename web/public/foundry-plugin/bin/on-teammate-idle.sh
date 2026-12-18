#!/usr/bin/env bash
# on-teammate-idle.sh — TeammateIdle hook
# Triggered when a teammate goes idle (between turns).
# Sends a heartbeat via MCP to keep the Foundry session active.
#
# Output: suppressed (heartbeats are frequent and noisy)

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
API="${SCRIPT_DIR}/foundry-api.sh"

# Check environment
if [ -z "${FOUNDRY_URL:-}" ] || [ -z "${FOUNDRY_API_KEY:-}" ]; then
  exit 0
fi

# Read event JSON from stdin
EVENT=""
if [ ! -t 0 ]; then
  EVENT=$(cat)
fi

if [ -z "$EVENT" ]; then
  exit 0
fi

# Export the CC session id so foundry-api.sh's state-get resolves to the SAME
# <sessionId> partition on-subagent-start wrote the session_<name> mapping to.
# Without this the lookup would miss and teammate heartbeats would silently stop.
FOUNDRY_SESSION_ID=$(printf '%s' "$EVENT" | jq -r '.session_id // .sessionId // empty' 2>/dev/null) || true
export FOUNDRY_SESSION_ID

# Extract teammate info from event
# TeammateIdle provides teammate_name (unlike SubagentStart/Stop which don't)
TEAMMATE_NAME=$(echo "$EVENT" | jq -r '.teammate_name // .teammateName // empty' 2>/dev/null) || true

# Try to find session UUID by teammate name first, then look up from state
SESSION_UUID=""

if [ -n "$TEAMMATE_NAME" ]; then
  SESSION_UUID=$("$API" state-get "session_${TEAMMATE_NAME}" 2>/dev/null) || true
fi

if [ -z "$SESSION_UUID" ]; then
  exit 0
fi

# Send heartbeat via MCP (suppress all output — heartbeats are too frequent to notify)
"$API" mcp-tool "foundry_session_heartbeat" "$(printf '{"sessionUuid":"%s"}' "$SESSION_UUID")" >/dev/null 2>&1 || true

# Suppress output entirely — no systemMessage for heartbeats
echo '{"suppressOutput": true}'
