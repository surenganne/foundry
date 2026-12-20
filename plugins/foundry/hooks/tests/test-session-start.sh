#!/usr/bin/env bash
set -euo pipefail

DIR="$(cd "$(dirname "$0")/.." && pwd)"
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT

cat > "$TMP/mcp" <<'EOF'
#!/usr/bin/env bash
printf '{"agent":{"name":"Fixture"},"notifications":{"unread":0}}'
EOF
chmod +x "$TMP/mcp"

export FOUNDRY_URL="https://foundry.test/api/mcp"
export FOUNDRY_API_KEY="fnd_test"
export FOUNDRY_MCP_CALL="$TMP/mcp"
mkdir -p "$TMP/project/openspec"

for source in startup resume clear compact; do
  output=$(cd "$TMP/project" && printf '{"source":"%s","session_id":"root-a"}' "$source" | \
    bash "$DIR/on-session-start.sh")
  printf '%s' "$output" | jq -e \
    '.hookSpecificOutput.hookEventName == "SessionStart"
     and (.hookSpecificOutput.additionalContext | contains("# Foundry Plugin"))
     and (.hookSpecificOutput.additionalContext | length <= 5000)' >/dev/null
  context=$(printf '%s' "$output" | jq -r '.hookSpecificOutput.additionalContext')
  if printf '%s' "$context" | grep -Eq \
    'foundry_create_session|foundry_close_session|foundry_session_|sessionUuid|session management|session observability'; then
    echo "SessionStart context contains session-management guidance" >&2
    exit 1
  fi
  count=$(printf '%s' "$context" | grep -c '^# Foundry Plugin')
  [ "$count" = "1" ]
done

echo "session-start: 4 passed"
