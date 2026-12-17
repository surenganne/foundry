#!/bin/bash
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/../../../.." && pwd)

reviewers="
public/foundry-plugin/agents/code-reviewer.md
plugins/foundry/skills/foundry-code-reviewer/SKILL.md
packages/openclaw-plugin/skills/code-reviewer/SKILL.md
packages/foundry-pi/agents/foundry-code-reviewer.md
public/skill/code-reviewer-foundry/SKILL.md
"

lifecycle="
public/foundry-plugin/skills/foundry/SKILL.md
public/foundry-plugin/skills/develop/SKILL.md
public/foundry-plugin/skills/review/SKILL.md
public/foundry-plugin/skills/yolo/SKILL.md
plugins/foundry/skills/foundry/SKILL.md
plugins/foundry/skills/develop/SKILL.md
plugins/foundry/skills/review/SKILL.md
plugins/foundry/skills/yolo/SKILL.md
packages/openclaw-plugin/skills/foundry/SKILL.md
packages/openclaw-plugin/skills/develop/SKILL.md
packages/openclaw-plugin/skills/review/SKILL.md
packages/openclaw-plugin/skills/yolo/SKILL.md
public/kiro-plugin/.kiro/skills/foundry-develop/SKILL.md
public/kiro-plugin/.kiro/skills/foundry-review/SKILL.md
public/kiro-plugin/.kiro/skills/foundry-yolo/SKILL.md
packages/foundry-pi/skills/foundry/SKILL.md
packages/foundry-pi/skills/develop/SKILL.md
packages/foundry-pi/skills/review/SKILL.md
packages/foundry-pi/skills/yolo/SKILL.md
public/skill/foundry/SKILL.md
public/skill/develop-foundry/SKILL.md
public/skill/review-foundry/SKILL.md
public/skill/yolo-foundry/SKILL.md
"

assert_terms() {
  file=$1
  shift
  for term in "$@"; do
    if ! grep -Fq "$term" "$ROOT/$file"; then
      printf 'FAIL: %s missing contract term: %s\n' "$file" "$term" >&2
      exit 1
    fi
  done
}

for file in $reviewers; do
  assert_terms "$file" \
    "orchestrator" "Quick Dev" "original approved proposal" \
    "related small BLOCKERs" "independent task review" \
    "admin verification" "failed or cancelled" "maximum review rounds"
done

for file in $lifecycle; do
  assert_terms "$file" \
    "quick-dev" "approved proposal" "related small BLOCKERs" \
    "independent task review" "admin verification" \
    "failed or cancelled"
done

for file in \
  public/foundry-plugin/skills/yolo/SKILL.md \
  plugins/foundry/skills/yolo/SKILL.md \
  packages/openclaw-plugin/skills/yolo/SKILL.md \
  public/kiro-plugin/.kiro/skills/foundry-yolo/SKILL.md \
  packages/foundry-pi/skills/yolo/SKILL.md \
  public/skill/yolo-foundry/SKILL.md; do
  assert_terms "$file" "maxCodeReviewRounds"
done

printf 'Code-review recovery contract parity: PASS\n'
