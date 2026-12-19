# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

Primary users are workspace humans (operators / tech leads) who steer AI coding agents through Foundry’s Idea → Proposal → Task → Verify pipeline. Secondary actors are agents authenticating with `fnd_` API keys. Inferred from repo docs; not re-interviewed.

## Product Purpose

Foundry is an AI Agent & Human collaboration platform for the AI-DLC (AI-Driven Development Lifecycle). AI proposes; humans verify. Success means scoped agents can execute tasks while humans retain approval and visibility.

## Positioning

Reversed conversation: agents and humans share a structured pipeline with fine-grained permissions and MCP tooling, rather than ad-hoc chat → code.

## Operating Context

Authenticated dashboard for projects (ideas, proposals, documents, tasks, graph, activity). Workspace Settings manages identity, agents/API keys/sessions, notification preferences, agent teams, integrations, and workspace users. Local Docker stack serves UI on `:8637` proxied to the FastAPI API.

## Capabilities and Constraints

- UUID-first multi-tenant entities scoped by `companyUuid`
- Agent API keys (`fnd_` prefix) with effective `{resource}:{action}` permissions
- UI strings live in `web/messages/en.json` (next-intl)
- Design system: Emerald Anvil (light) & Obsidian (dark) via `next-themes`; shadcn/ui primitives; Plus Jakarta Sans + IBM Plex Mono
- Settings routes today: `/settings`, `/settings/teams`, `/settings/users`, `/settings/integrations`

## Brand Commitments

Product name **Foundry**. Emerald Anvil / Obsidian token system and dashboard chrome are binding for Operate surfaces. Do not invent a replacement visual world for Settings.

## Evidence on Hand

`CLAUDE.md`, `README.md`, `docs/SERVICES.md`, running Docker stack, incumbent Settings UI under `web/src/app/(dashboard)/settings/`. No customer testimonials to fabricate.

## Product Principles

1. Humans steer; agents execute within permission gates.
2. Operate surfaces prioritize scanability and task completion over expression.
3. Preserve Emerald Anvil identity; craft shows up as precision, not decoration.
4. Multi-tenancy and UUID public IDs are non-negotiable.
5. Prefer recoverable UI over throw-on-error for fetch failures.

## Accessibility & Inclusion

Follow WCAG-oriented patterns already in the app (aria-current on nav, IME composition guards, focusable controls). No additional product-specific a11y mandate recorded.
