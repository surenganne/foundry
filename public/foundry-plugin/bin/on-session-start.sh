#!/usr/bin/env bash
# on-session-start.sh — SessionStart hook
# Triggered on Claude Code session startup/resume.
# Calls foundry_checkin via MCP to inject agent context.
# Also scans for existing session files (metadata for hook state lookup).
#
# Output: JSON with systemMessage (user) + additionalContext (Claude)

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
API="${SCRIPT_DIR}/foundry-api.sh"

# Read event JSON from stdin (if available)
EVENT=""
if [ ! -t 0 ]; then
  EVENT=$(cat)
fi

# Extract the Claude Code session id from the event and export it so foundry-api.sh
# (and any sub-path we build) resolves to this session's global state partition.
# Fail-soft: an absent id just falls back to the shared "no-session" bucket.
FOUNDRY_SESSION_ID=$(printf '%s' "$EVENT" | jq -r '.session_id // .sessionId // empty' 2>/dev/null) || true
export FOUNDRY_SESSION_ID

# Check if Foundry environment is configured
if [ -z "${FOUNDRY_URL:-}" ] || [ -z "${FOUNDRY_API_KEY:-}" ]; then
  "$API" hook-output \
    "Foundry plugin: not configured (set FOUNDRY_URL and FOUNDRY_API_KEY)" \
    "Foundry environment not configured. Set FOUNDRY_URL and FOUNDRY_API_KEY to enable Foundry integration." \
    "SessionStart"
  exit 0
fi

# Call foundry_checkin via MCP
CHECKIN_RESULT=$("$API" mcp-tool "foundry_checkin" '{}' 2>/dev/null) || {
  "$API" hook-output \
    "Foundry plugin: connection failed (${FOUNDRY_URL})" \
    "WARNING: Unable to reach Foundry at ${FOUNDRY_URL}. Session lifecycle hooks will not function." \
    "SessionStart"
  exit 0
}

# Store owner info from checkin for SubagentStart hook to inject into sub-agent context
if command -v jq >/dev/null 2>&1; then
  _OWNER_NAME=$(echo "$CHECKIN_RESULT" | jq -r '.agent.owner.name // empty' 2>/dev/null) || true
  _OWNER_EMAIL=$(echo "$CHECKIN_RESULT" | jq -r '.agent.owner.email // empty' 2>/dev/null) || true
  _OWNER_UUID=$(echo "$CHECKIN_RESULT" | jq -r '.agent.owner.uuid // empty' 2>/dev/null) || true
  if [ -n "$_OWNER_UUID" ]; then
    "$API" state-set "owner_name" "$_OWNER_NAME"
    "$API" state-set "owner_email" "$_OWNER_EMAIL"
    "$API" state-set "owner_uuid" "$_OWNER_UUID"
  fi

  # Cache effective permissions for downstream hooks.
  # Stored as comma-separated "resource:action" pairs so hooks can substring-match
  # without re-parsing JSON. Example: "idea:read,idea:write,task:read,task:write,task:admin".
  _PERMS=$(echo "$CHECKIN_RESULT" | jq -r '
    .agent.permissions // {}
    | to_entries
    | map(.key as $r | .value[] | "\($r):\(.)")
    | join(",")
  ' 2>/dev/null) || true
  if [ -n "$_PERMS" ]; then
    "$API" state-set "agent_permissions" "$_PERMS"
  fi

fi

# Resolve the active spec mode for this repo, once per session. The resolution
# logic lives in resolve-spec-mode.sh (pure: env + filesystem only) so it can be
# unit-tested — see bin/tests/test-spec-mode-resolution.sh. It sets SPEC_MODE,
# SPEC_REASON, SPEC_FAIL, OPENSPEC_USABLE_REASON, OPENSPEC_HINT, FOUNDRY_OPENSPEC_ACTIVE.
#
# Summary: an explicit FOUNDRY_SPEC_MODE (lite|openspec|off) wins; when UNSET,
# OpenSpec stays the default whenever it is usable (openspec/ dir + CLI, not
# disabled) and lite is the fallback only when OpenSpec is absent or disabled.
# Legacy FOUNDRY_OPENSPEC_MODE=off still forces not-openspec (→ lite when unset).
PROJECT_ROOT="${CLAUDE_PROJECT_DIR:-$PWD}"
. "${SCRIPT_DIR}/resolve-spec-mode.sh"

# Build context for Claude (additionalContext)
CONTEXT="# Foundry Plugin — Active

Foundry is connected at ${FOUNDRY_URL}. Session lifecycle hooks are enabled.

## Checkin

${CHECKIN_RESULT}

## Spec Mode

FOUNDRY_SPEC_MODE=${SPEC_MODE} (${SPEC_REASON})"

if [ "$SPEC_MODE" = "lite" ]; then
  CONTEXT="${CONTEXT}

Routing: lite → follow the spec-lite skill (\`skills/spec-lite/SKILL.md\`). Author a Foundry-native change folder \`.foundry/specs/<slug>/\` (\`prd.md\` required; \`tech_design.md\` / \`adr.md\` / \`spec.md\` / \`guide.md\` optional) and mirror each \`<type>.md\` 1:1 into a Foundry Document of that type via \`foundry mcp call … --arg-file content=<file>\`. Do NOT scaffold \`openspec/changes/\` or add an \`OpenSpec change slug:\` line."
elif [ "$SPEC_MODE" = "off" ]; then
  CONTEXT="${CONTEXT}

Routing: off → free-form, no spec artifact. Do NOT create \`.foundry/specs/\` or \`openspec/changes/\` files; author document drafts inline via direct MCP."
elif [ -n "$SPEC_FAIL" ]; then
  CONTEXT="${CONTEXT}

Routing: openspec → **cannot be honored** — ${SPEC_FAIL}. The proposal / yolo skill MUST halt after resolving the mode; do NOT silently fall back to lite/free-form. Surface this to the user."
  if [ -n "$OPENSPEC_HINT" ]; then
    CONTEXT="${CONTEXT} Install hint: ${OPENSPEC_HINT}."
  fi
else
  CONTEXT="${CONTEXT}

FOUNDRY_OPENSPEC_ACTIVE=1 (${OPENSPEC_USABLE_REASON})

Routing: openspec → load the openspec-aware skill at \`.claude/skills/openspec-aware/SKILL.md\` and follow §3 (OpenSpec authoring) — do NOT re-run the §1 detection block, the answer is already known.

Critical rule (openspec-aware §2 Rule 1): document mirror calls (\`foundry_pm_add_document_draft\` / \`foundry_pm_update_document_draft\` / \`foundry_pm_update_document\`) MUST fill \`content\` from the local file — prefer \`foundry mcp call <tool> '<json>' --arg-file content=<file>\`, falling back to \`foundry-api.sh mcp-tool\` with \`json_encode_file\` when \`foundry\` is not on PATH. Do NOT invoke these MCP tools directly with hand-typed \`content\` in OpenSpec mode."
fi

CONTEXT="${CONTEXT}

## Quick Reference

- **Long-horizon work**: follow AI-DLC via the Foundry skill (idea → proposal → task → verify) rather than coding ad hoc, and use foundry_search to locate the specific work the user refers to across ideas/proposals/tasks/docs.
- **Active Projects**: checkin.activeProjects shows which projects you're advancing ideas in, with an active-idea count per project — it is a location map, not a per-idea to-do list. Use foundry_search to find the specific work the user refers to (across ideas/proposals/tasks/docs), and foundry_get_my_assignments for the full per-idea list.
- **Sessions**: Auto-managed by hooks. Do NOT call foundry_create_session/foundry_close_session for sub-agents. See /foundry:develop.
- **Notifications**: foundry_get_notifications() fetches and auto-marks read. See /foundry.
- **Project Groups**: foundry_get_project_groups() before creating projects. See /foundry."

# Check for existing state (resumed session)
MAIN_SESSION=$("$API" state-get "main_session_uuid" 2>/dev/null) || true
if [ -n "$MAIN_SESSION" ]; then
  CONTEXT="${CONTEXT}

Resuming with existing Foundry session: ${MAIN_SESSION}"
  "$API" mcp-tool "foundry_session_heartbeat" "$(printf '{"sessionUuid":"%s"}' "$MAIN_SESSION")" >/dev/null 2>&1 || true
fi

# Build user-visible message. Always states the active spec mode (lite is the
# default); an explicit openspec that can't be honored is flagged as not usable.
#   lite              -> (Spec: lite)
#   off               -> (Spec: off)
#   openspec (usable) -> (Spec: openspec)
#   openspec (broken) -> (Spec: openspec — not usable)
USER_MSG="Foundry connected at ${FOUNDRY_URL}"
if [ "$SPEC_MODE" = "lite" ]; then
  USER_MSG="${USER_MSG} (Spec: lite)"
elif [ "$SPEC_MODE" = "off" ]; then
  USER_MSG="${USER_MSG} (Spec: off)"
elif [ -n "$SPEC_FAIL" ]; then
  USER_MSG="${USER_MSG} (Spec: openspec — not usable)"
else
  USER_MSG="${USER_MSG} (Spec: openspec)"
fi
if [ -n "$MAIN_SESSION" ]; then
  USER_MSG="${USER_MSG} (resumed session)"
fi

"$API" hook-output "$USER_MSG" "$CONTEXT" "SessionStart"
