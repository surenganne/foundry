---
slug: readme-dev-server-smoke-test
title: README dev-server smoke test
status: active
created: 2026-12-12
---

## Intent
New contributors should be able to confirm the dev server starts straight from the README, without reading other docs.

## Requirements
The README's Quick Start section carries a short smoke-test line telling the reader to run `pnpm dev`, open http://localhost:8637, and what a successful start looks like.

- [ ] README Quick Start (Local Development) includes a one-line smoke test: run `pnpm dev`, open http://localhost:8637, expect the login page to load.

## Non-goals
- No new section, no code changes, no changes to other docs.
