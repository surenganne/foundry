#!/usr/bin/env bash
# Pack @foundry/pi into a throwaway dir and assert the tarball holds
# exactly the runtime assets — the extension, lib, all skills, all 4 bundled
# agents (3 reviewers + foundry-worker), the bin wrapper, and README — and NONE of
# test/, node_modules/, .env, or credential-like (fnd_…) strings. Modeled on the
# dsh package's check-pack.sh (but foundry-pi ships TypeScript source, not a dist/ build).
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

pnpm --dir "$root" pack --pack-destination "$tmp" >/dev/null
tarball="$(find "$tmp" -maxdepth 1 -name '*.tgz' -print -quit)"
test -n "$tarball"
tar -tzf "$tarball" >"$tmp/files.txt"

# ─── Required runtime assets present ────────────────────────────────────────
for file in \
  package/extensions/foundry.ts \
  package/extensions/subagent/index.ts \
  package/extensions/subagent/agents.ts \
  package/lib/lib.ts \
  package/bin/foundry-mcp-call.sh \
  package/agents/foundry-code-reviewer.md \
  package/agents/foundry-proposal-reviewer.md \
  package/agents/foundry-task-reviewer.md \
  package/agents/foundry-worker.md \
  package/README.md; do
  if ! grep -Fx "$file" "$tmp/files.txt" >/dev/null; then
    echo "missing required file in tarball: $file" >&2
    exit 1
  fi
done

skill_count="$(grep -Ec '^package/skills/[^/]+/SKILL[.]md$' "$tmp/files.txt")"
if [ "$skill_count" -ne 14 ]; then
  echo "expected 14 skills in tarball, found $skill_count" >&2
  exit 1
fi
grep -Fx 'package/skills/research/SKILL.md' "$tmp/files.txt" >/dev/null

# ─── Forbidden artifacts absent ─────────────────────────────────────────────
if grep -Eq '^package/(test|tests|node_modules|scripts)/' "$tmp/files.txt"; then
  echo "forbidden dir (test/tests/node_modules/scripts) found in tarball" >&2
  grep -E '^package/(test|tests|node_modules|scripts)/' "$tmp/files.txt" >&2
  exit 1
fi
if grep -Eq '(^|/)\.env$' "$tmp/files.txt"; then
  echo ".env found in tarball" >&2
  exit 1
fi

# Credential scan: extract every fnd_ token from the tarball CONTENT and fail if
# any real key survives. The lone documented placeholder (`fnd_your_key`, in the
# foundry skill doc) is allowlisted so it does not trip the check; any other
# fnd_… token (a real key is base64url, far longer) is a hard failure.
if tar -xOzf "$tarball" \
  | grep -Eo 'fnd_[A-Za-z0-9_-]{8,}' \
  | grep -vxE 'fnd_your_key' \
  | grep -q .; then
  echo "credential-like value found in tarball" >&2
  exit 1
fi

echo "foundry-pi pack validation passed: $(basename "$tarball") ($skill_count skills)"
