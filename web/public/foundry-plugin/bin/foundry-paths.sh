#!/usr/bin/env bash
# foundry-paths.sh — single source of truth for the Claude Code plugin's
# GLOBAL local-state layout. Sourced by foundry-api.sh and every hook that
# touches state. NOT an executable subcommand — sourcing it defines the
# resolved path variables in the caller's shell.
#
# Layout (aligned with the daemon's global ~/.foundry/ convention):
#
#   ~/.foundry/plugin/<cwd-slug>/<sessionId>/
#     ├── state.json           (+ state.json.lock)
#     ├── sessions/            <agentName>.json
#     ├── pending/             PreToolUse:Task -> SubagentStart handoff
#     ├── claimed/             claimed pending files, keyed by agent_id
#     └── .mcp_headers.* / .mcp_response.*   MCP handshake temp files
#
# Inputs (env):
#   FOUNDRY_SESSION_ID          Claude Code session id (from a hook's stdin event).
#                              When empty, state falls back to a stable
#                              "<slug>/no-session" bucket so resolution NEVER fails.
#   CLAUDE_PROJECT_DIR         Project dir; defaults to $PWD.
#   FOUNDRY_PLUGIN_STATE_ROOT   Optional override of the global root (used by tests
#                              to point at a throwaway directory).
#
# Outputs (vars set in the caller's shell):
#   FOUNDRY_PLUGIN_ROOT         The global root (default ~/.foundry/plugin).
#   FOUNDRY_CWD_SLUG            Readable slug for the project dir.
#   FOUNDRY_STATE_DIR           The resolved per-session state directory.
#
# Design constraints:
#   - Pure variable assignment + function definitions. Runs no external command
#     that can make the *sourcing* shell exit non-zero (the slug helper is only
#     invoked to compute FOUNDRY_CWD_SLUG, and `sed` on a here-string cannot fail
#     the caller under `set -e` in the way a pipeline might — we keep it simple).
#   - Bash 3.2 compatible (macOS /bin/bash): no ${var//search/replace} global
#     substitution, no associative arrays, no `realpath`, no `readarray`.
#   - The resolved FOUNDRY_STATE_DIR is NEVER empty.

# --- 1. Global root (honor test override) --------------------------------
FOUNDRY_PLUGIN_ROOT="${FOUNDRY_PLUGIN_STATE_ROOT:-${HOME:-/tmp}/.foundry/plugin}"

# --- 2. cwd -> readable slug ---------------------------------------------
# Mirrors Claude Code's own ~/.claude/projects/<-abs-path> encoding:
# make the path absolute, strip trailing slashes, then replace every
# non-alphanumeric character with '-'. "/home/ubuntu/dev/ai-pm" becomes
# "-home-ubuntu-dev-ai-pm". This is a legible directory name, not a hash.
foundry_slug_for_dir() {
  local _csd_dir="${1:-$PWD}"
  # Make absolute without depending on realpath.
  case "$_csd_dir" in
    /*) : ;;
    *)  _csd_dir="$PWD/$_csd_dir" ;;
  esac
  printf '%s' "$_csd_dir" | sed -e 's#/*$##' -e 's#[^A-Za-z0-9]#-#g'
}

FOUNDRY_CWD_SLUG="$(foundry_slug_for_dir "${CLAUDE_PROJECT_DIR:-$PWD}")"

# --- 3. Per-session partition --------------------------------------------
# Every Claude Code hook event carries the same top-level session_id (sub-agents
# are distinguished by a separate agent_id), so all hooks in one session resolve
# to the same <sessionId> dir. When no session id is available (e.g. a hook with
# no stdin, or a manual invocation) fall back to a stable shared bucket so the
# path is always valid and non-empty.
_foundry_sid="${FOUNDRY_SESSION_ID:-}"
if [ -z "$_foundry_sid" ]; then
  _foundry_sid="no-session"
fi

FOUNDRY_STATE_DIR="${FOUNDRY_PLUGIN_ROOT}/${FOUNDRY_CWD_SLUG}/${_foundry_sid}"
