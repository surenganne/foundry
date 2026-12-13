---
title: "PRD: README smoke-test line for the dev server"
spec: ../spec.md
proposalUuid: bc87f79c-ee54-4e0a-b319-fe03f00c0570
documentUuid:
---

# PRD: README smoke-test line for the dev server

## Intent
Add one short "smoke test" line to the existing Quick Start > Local Development section of `README.md` so a contributor can quickly confirm the dev server runs. Source: Idea fc8b5275-110d-4fd0-a8a5-45ca07386654 (elaboration resolved).

## Requirements
Decisions from elaboration: place it inside the existing quick-start section; the commands are `pnpm dev` then open http://localhost:8637; include one clause on what success looks like (the login page loads). The README already shows `pnpm dev` on http://localhost:8637 as the last step of Local Development, so the line follows that step rather than repeating the setup commands.

- [ ] A single smoke-test line sits in README Quick Start > Local Development, after the `pnpm dev` step.
- [ ] It names `pnpm dev`, http://localhost:8637, and the success cue (login page loads).
- [ ] No other README content changes.

## Non-goals
- No new README section or subsection.
- No code, config, or other documentation changes.
- Does not add `pnpm docker:db` to the smoke test (it is already a prior step in Local Development).
