#!/bin/bash
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/../../../../.." && pwd)

skills="
web/public/foundry-plugin/skills/quick-dev/SKILL.md
plugins/foundry/skills/quick-dev/SKILL.md
packages/openclaw-plugin/skills/quick-dev/SKILL.md
web/public/kiro-plugin/.kiro/skills/foundry-quick-dev/SKILL.md
packages/foundry-pi/skills/quick-dev/SKILL.md
web/public/skill/quick-dev-foundry/SKILL.md
"

assert_term() {
  file=$1
  term=$2
  if ! grep -Fq "$term" "$ROOT/$file"; then
    printf 'FAIL: %s missing contract term: %s\n' "$file" "$term" >&2
    exit 1
  fi
}

for file in $skills; do
  for term in \
    'foundry_checkin().agent.permissions.task' \
    'explicit `task:admin`' \
    'name, persona, preset/role label, task ownership' \
    'foundry_report_criteria_self_check' \
    'independent task review' \
    'unresolved BLOCKER' \
    'foundry_admin_verify_task' \
    'continue autonomously' \
    'evidence-rich comment' \
    '@mention the responsible human' \
    'headless daemon sessions' \
    'poll for the human response'; do
    assert_term "$file" "$term"
  done
done

if grep -Riq 'check admin role' $skills; then
  printf 'FAIL: Quick Dev still authorizes by role wording\n' >&2
  exit 1
fi

printf 'Quick Dev permission-aware verification parity: PASS\n'
