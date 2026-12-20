#!/usr/bin/env bash
# Tests for web/public/dsh-credentials.sh — now a DEPRECATION STUB that redirects to
# `foundry agents add`. Verifies the stub shape: a non-interactive run names the
# replacement command, prints a deprecation notice, exits non-zero, and writes
# NO $DSH_HOME/.env (installs/writes nothing). Bash 3.2 compatible.
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRIPT="$HERE/dsh-credentials.sh"
fail=0

ok() { printf 'ok   %s\n' "$1"; }
no() { printf 'FAIL %s\n' "$1"; fail=1; }

# 1. Non-interactive (no TTY): prints the foundry agents add command + deprecation
#    notice, exits non-zero, and writes no .env. stdin from /dev/null and stdout
#    captured (command substitution) → neither is a TTY → print-and-fail path.
T="$(mktemp -d)"
out="$(env -u FOUNDRY_URL -u FOUNDRY_API_KEY DSH_HOME="$T" bash "$SCRIPT" </dev/null 2>&1)"
rc=$?
[ "$rc" -ne 0 ] && ok "exits non-zero when non-interactive" || no "exits non-zero when non-interactive"
printf '%s\n' "$out" | grep -q 'npm install -g foundry' && ok "names npm install -g foundry" || no "names npm install -g foundry"
printf '%s\n' "$out" | grep -q 'foundry agents add' && ok "names foundry agents add" || no "names foundry agents add"
printf '%s\n' "$out" | grep -qi 'deprecat' && ok "prints a deprecation notice" || no "prints a deprecation notice"
[ ! -f "$T/.env" ] && ok "writes no .env" || no "writes no .env"
rm -rf "$T"

# 2. Even with FOUNDRY_URL/FOUNDRY_API_KEY set, the stub installs nothing: it still
#    exits non-zero (no TTY) and writes no .env. This proves the old inline
#    credential-writing logic is gone.
T="$(mktemp -d)"
env DSH_HOME="$T" FOUNDRY_URL="https://c.example" FOUNDRY_API_KEY="fnd_x" bash "$SCRIPT" </dev/null >/dev/null 2>&1
rc=$?
[ "$rc" -ne 0 ] && ok "non-zero even with creds set (installs nothing)" || no "non-zero even with creds set"
[ ! -f "$T/.env" ] && ok "writes no .env even with creds set" || no "writes no .env even with creds set"
rm -rf "$T"

if [ "$fail" -eq 0 ]; then printf '\nALL PASS\n'; else printf '\nFAILURES\n'; fi
exit "$fail"
