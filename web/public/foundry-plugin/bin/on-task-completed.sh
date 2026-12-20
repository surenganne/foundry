#!/usr/bin/env bash
# on-task-completed.sh — TaskCompleted hook
# Triggered when a Claude Code task is marked completed.
# Checks for a Foundry task UUID in the task metadata/description (foundry:task:<uuid>).
# If found, checks out the session from that task via MCP.
#
# Output: JSON with systemMessage (user) when a checkout happens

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
# <sessionId> partition on-subagent-start wrote the session_<agentId> mapping to.
# Without this the lookup would miss and TaskCompleted auto-checkout would stop.
FOUNDRY_SESSION_ID=$(printf '%s' "$EVENT" | jq -r '.session_id // .sessionId // empty' 2>/dev/null) || true
export FOUNDRY_SESSION_ID

# Extract task info
TASK_DESCRIPTION=$(echo "$EVENT" | jq -r '.task_description // .taskDescription // .description // empty' 2>/dev/null) || true
TASK_SUBJECT=$(echo "$EVENT" | jq -r '.task_subject // .taskSubject // .subject // empty' 2>/dev/null) || true
AGENT_ID=$(echo "$EVENT" | jq -r '.agent_id // .agentId // empty' 2>/dev/null) || true

# Look for foundry:task:<uuid> pattern in description or subject
FOUNDRY_TASK_UUID=""

for text in "$TASK_DESCRIPTION" "$TASK_SUBJECT"; do
  if [ -n "$text" ]; then
    MATCH=$(echo "$text" | grep -oP 'foundry:task:([0-9a-f-]{36})' | head -1 | sed 's/foundry:task://') || true
    if [ -n "$MATCH" ]; then
      FOUNDRY_TASK_UUID="$MATCH"
      break
    fi
  fi
done

if [ -z "$FOUNDRY_TASK_UUID" ]; then
  # No Foundry task linked — silent exit
  exit 0
fi

# Find the session for this agent
SESSION_UUID=""

if [ -n "$AGENT_ID" ]; then
  SESSION_UUID=$("$API" state-get "session_${AGENT_ID}" 2>/dev/null) || true
fi

if [ -n "$SESSION_UUID" ] && [ -n "$FOUNDRY_TASK_UUID" ]; then
  # Checkout from the Foundry task via MCP
  "$API" mcp-tool "foundry_session_checkout_task" \
    "$(printf '{"sessionUuid":"%s","taskUuid":"%s"}' "$SESSION_UUID" "$FOUNDRY_TASK_UUID")" \
    >/dev/null 2>&1 || {
    "$API" hook-output \
      "Foundry: failed to checkout from task ${FOUNDRY_TASK_UUID:0:8}..." \
      "WARNING: Failed to checkout from Foundry task ${FOUNDRY_TASK_UUID}." \
      "TaskCompleted"
    exit 0
  }

  "$API" hook-output \
    "Foundry: checked out from task ${FOUNDRY_TASK_UUID:0:8}..." \
    "Auto-checked out from Foundry task ${FOUNDRY_TASK_UUID} (via metadata bridge foundry:task:<uuid>)." \
    "TaskCompleted"
else
  # No session found — can't checkout
  exit 0
fi
