# ruff: noqa: C408  (the content tables read best as dict(...) calls)
"""Demo data: synthetic, fictional sample workspace content a workspace admin can switch on and off.

Every seeded row gets a deterministic UUID, `uuid5(NAMESPACE, f"{companyUuid}:{slug}")`, so no schema change is needed:
"enabled" means the demo project-group UUIDs exist in the caller's company and "disable" deletes exactly the rows whose
UUIDs the same builder produces (plus their uuid-less dependency edges), scoped by `companyUuid`. Nothing else is read
or deleted. Rows are inserted directly (the schema has no foreign keys) instead of through the services because the
services stamp "now", emit events / notifications and enforce state machines, which cannot produce a backdated,
every-state-at-once sample. All content is fictional: no real people, emails, phone numbers or companies.
"""

import hashlib
import uuid as uuidlib
from collections import Counter
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.context import AuthContext, UserAuthContext
from app.core.errors import ApiError
from app.core.event_bus import event_bus
from app.core.response import ErrorCode
from app.models.hooks import utcnow_ms
from app.models.schema import (
    AcceptanceCriterion,
    Activity,
    Agent,
    AgentInstance,
    Comment,
    Company,
    DaemonConnection,
    Document,
    ElaborationQuestion,
    ElaborationRound,
    Idea,
    Mention,
    Notification,
    Project,
    ProjectAgentCwdPreference,
    ProjectGroup,
    ProjectGroupMember,
    ProjectMember,
    ProjectVisit,
    Proposal,
    ReferenceArtifact,
    Task,
    TaskDependency,
    TaskPullRequest,
    User,
)
from app.services.local_users import _require_admin

NAMESPACE = uuidlib.UUID("6f0f0e0d-4d45-4d4f-8a11-d3a0c0de0001")  # fixed forever: changing it orphans seeded rows
GROUP_SLUGS = ("group:product-engineering", "group:platform-data")
AGENT = "agent:project"  # token: whichever single agent executes the project (resolved per project in build())
# slug -> (name, daemon clientType or None). Cursor has no daemon client type in the API, so it gets no connection row.
AGENTS = {
    "claude-code": ("Demo Claude Code agent", "claude_code"),
    "cursor": ("Demo Cursor agent", None),
    "kiro": ("Demo Kiro agent", "kiro"),
}
# One agent runs everything in a project (idea -> elaboration -> proposal -> tasks -> submit); humans only review.
PROJECT_AGENT = {
    "payments-gateway": "claude-code",
    "data-platform": "claude-code",
    "mobile-onboarding": "cursor",
    "design-system": "cursor",
    "internal-tools": "kiro",
}
# task slug -> (repo, PR number, state, merged, draft, checks, reviews); repos are synthetic and never contacted
PULL_REQUESTS = {
    "t-schema": ("demo-org/payments-gateway", 101, "closed", True, False, "passing", "approved"),
    "t-middleware": ("demo-org/payments-gateway", 104, "closed", True, False, "passing", "approved"),
    "t-ledger-job": ("demo-org/payments-gateway", 98, "closed", True, False, "passing", "approved"),
    "t-sweep": ("demo-org/payments-gateway", 112, "open", False, True, "pending", "none"),
    "t-load": ("demo-org/payments-gateway", 115, "open", False, False, "passing", "none"),
    "t-rounding": ("demo-org/payments-gateway", 118, "open", False, False, "passing", "approved"),
    "t-onb-state": ("demo-org/mobile-app", 41, "closed", True, False, "passing", "approved"),
    "t-onb-ui": ("demo-org/mobile-app", 47, "open", False, True, "pending", "none"),
    "t-data-consumer": ("demo-org/data-pipeline", 23, "closed", True, False, "passing", "approved"),
    "t-data-late": ("demo-org/data-pipeline", 29, "open", False, False, "pending", "none"),
    "t-tok-dark": ("demo-org/design-system", 12, "open", False, False, "passing", "changes_requested"),
}

GROUPS = [
    ("product-engineering", "Product Engineering", "Customer-facing product teams: payments and onboarding.", "public"),
    ("platform-data", "Platform & Data", "Shared platform, data and internal tooling teams.", "public"),
]
PROJECTS = [  # slug, name, description, visibility, group
    (
        "payments-gateway",
        "Payments Gateway",
        "Card and wallet payment orchestration with retries, refunds and "
        "webhooks. The busiest project: every screen has data.",
        "public",
        "product-engineering",
    ),
    (
        "mobile-onboarding",
        "Mobile Onboarding",
        "Sign-up, identity checks and first-run experience for the mobile apps. Mid-sized, invite only.",
        "private",
        "product-engineering",
    ),
    (
        "data-platform",
        "Data Platform",
        "Event pipeline, warehouse models and data quality checks.",
        "public",
        "platform-data",
    ),
    (
        "design-system",
        "Design System",
        "Shared tokens and components. A small, mostly quiet project.",
        "public",
        "platform-data",
    ),
    (
        "internal-tools",
        "Internal Tools",
        "Back-office utilities. Nearly empty on purpose, to show the empty states.",
        "private",
        "platform-data",
    ),
]

# ---- content -----------------------------------------------------------------------------------------------------
PRD_RETRY = """# Idempotent payment retries

## Problem
Clients retry timed-out charge requests. Today a retry can create a second charge.

## Goals
- A retried request with the same `Idempotency-Key` returns the original result.
- Keys are retained for 24 hours.

## Non-goals
- Cross-merchant key sharing.

## Success metrics
| Metric | Target |
| --- | --- |
| Duplicate charges per million | < 1 |
| p95 retry latency | < 250 ms |
"""
DESIGN_RETRY = """# Technical design: idempotency store

1. The API hashes `merchantId + Idempotency-Key` and looks it up in `idempotency_keys`.
2. A miss inserts a `pending` row inside the charge transaction.
3. A hit returns the stored response, or `409` while the first request is still `pending`.

```sql
CREATE UNIQUE INDEX idempotency_keys_merchant_key ON idempotency_keys (merchant_id, key_hash);
```

Risks: key table growth (mitigated by a nightly sweep), clock skew on expiry.
"""
ADR_STORE = """# ADR-007: Store idempotency keys in PostgreSQL

**Status:** accepted

## Context
We already run PostgreSQL and need transactional guarantees with the charge row.

## Decision
Use a dedicated table, not a cache, so the key and the charge commit atomically.

## Consequences
Slightly higher write load; no new infrastructure.
"""
SPEC_3DS = """# 3-D Secure v2 flow

- `POST /payments` returns `requires_action` with a `challenge_url` when the issuer asks for a challenge.
- The client completes the challenge and the gateway confirms through `POST /payments/{id}/confirm`.
- Frictionless flows complete without any client round trip.
"""
GUIDE_WEBHOOK = """# Verifying webhook signatures

Each delivery carries a `Signature` header: `t=<unix time>,v1=<hex hmac>`.

1. Recompute `HMAC-SHA256(secret, t + "." + body)`.
2. Compare in constant time.
3. Reject deliveries older than five minutes.
"""
REPORT_LEDGER = """# Completion report: ledger reconciliation

All tasks shipped. The nightly job now reconciles 100% of settled payments and writes mismatches to the review table.
Known follow-up: archive reports older than 13 months.
"""
PRD_ONBOARD = """# Guided first-run

New users see a three-step checklist: verify phone, add a payment method, make a first transfer.
Each step can be skipped and resumed. Target: 70% checklist completion within a week.
"""
DESIGN_ONBOARD = """# Technical design: onboarding state machine

States: `welcome -> verify -> payment_method -> first_transfer -> done`. Progress is persisted server side so the flow
resumes on a new device.
"""
GUIDE_ONBOARD = "# Copy guidelines\n\nShort sentences. One action per screen. Never blame the user.\n"
PRD_DATA = """# Event pipeline v2

Move from nightly batch to streaming ingestion. Freshness target: 5 minutes at p95.
"""
DESIGN_DATA = """# Technical design: streaming ingestion

Producers write to a partitioned log; a consumer group batches into the warehouse every minute.
Late events (up to 2 hours) are merged by a keyed upsert.
"""
SPEC_DQ = (
    "# Data quality checks\n\n- Row count within 5% of source\n- No null primary keys\n- Freshness under 10 minutes\n"
)
ADR_TOKENS = (
    "# ADR-003: Design tokens as CSS variables\n\n**Status:** accepted\n\n"
    "Tokens ship as CSS variables so themes switch without a rebuild.\n"
)
GUIDE_COMPONENTS = (
    "# Contributing a component\n\n1. Start from an existing primitive.\n"
    "2. Document states and keyboard behaviour.\n3. Add a visual test.\n"
)
GUIDE_TOOLS = "# Internal tools overview\n\nA short index of back-office utilities. Nothing else yet.\n"

# idea fields: slug, p (project), title, content, status, elab, depth, parent, container, agent, age (days)
IDEAS: list[dict[str, Any]] = [
    dict(
        slug="theme-checkout",
        p="payments-gateway",
        title="Checkout reliability",
        content="Theme: make every checkout path safe to retry and easy to observe.",
        status="open",
        container=True,
        age=29,
    ),
    dict(
        slug="retry",
        p="payments-gateway",
        title="Idempotent payment retries",
        status="elaborated",
        content="Retried requests must never create a second charge.",
        parent="theme-checkout",
        agent=AGENT,
        depth="standard",
        elab="validated",
        age=26,
    ),
    dict(
        slug="retry-dash",
        p="payments-gateway",
        title="Retry outcomes dashboard",
        status="open",
        content="Show retry volume and duplicate-prevented counts per merchant.",
        parent="retry",
        age=12,
    ),
    dict(
        slug="3ds",
        p="payments-gateway",
        title="3-D Secure v2 support",
        status="elaborated",
        content="Support issuer challenges for European cards.",
        parent="theme-checkout",
        agent=AGENT,
        depth="comprehensive",
        elab="validated",
        age=18,
    ),
    dict(
        slug="refund",
        p="payments-gateway",
        title="Partial refunds API",
        status="elaborating",
        content="Merchants need to refund part of a charge, more than once.",
        agent=AGENT,
        depth="standard",
        elab="pending_answers",
        age=6,
    ),
    dict(
        slug="webhooks",
        p="payments-gateway",
        title="Webhook signing key rotation",
        status="elaborating",
        content="Rotate signing secrets without dropping deliveries.",
        agent=AGENT,
        depth="minimal",
        elab="validated",
        age=9,
    ),
    dict(
        slug="fraud",
        p="payments-gateway",
        title="Fraud scoring signals",
        status="open",
        content="Feed device and velocity signals into the risk score.",
        age=15,
    ),
    dict(
        slug="ledger",
        p="payments-gateway",
        title="Ledger reconciliation report",
        status="elaborated",
        content="Reconcile settled payments against the ledger every night.",
        agent=AGENT,
        depth="standard",
        elab="validated",
        age=28,
    ),
    dict(
        slug="rounding",
        p="payments-gateway",
        title="Fix currency rounding on invoices",
        status="open",
        content="Invoices round half-up where the ledger rounds half-even.",
        age=11,
    ),
    dict(
        slug="legacy",
        p="payments-gateway",
        title="Legacy gateway sunset",
        status="closed",
        content="Retire the old gateway endpoints. Closed: superseded by the migration plan.",
        age=27,
    ),
    dict(
        slug="onboard",
        p="mobile-onboarding",
        title="Guided first-run checklist",
        status="elaborated",
        content="A short checklist that gets new users to their first transfer.",
        agent=AGENT,
        depth="standard",
        elab="validated",
        age=20,
    ),
    dict(
        slug="biometric",
        p="mobile-onboarding",
        title="Biometric re-login",
        status="open",
        content="Let returning users unlock with the device biometric.",
        age=8,
    ),
    dict(
        slug="referral",
        p="mobile-onboarding",
        title="Referral banner experiment",
        status="elaborating",
        content="Test a referral banner on the home screen.",
        agent=AGENT,
        depth="minimal",
        elab="pending_answers",
        age=3,
    ),
    dict(
        slug="stream",
        p="data-platform",
        title="Streaming ingestion",
        status="elaborated",
        content="Replace the nightly batch with streaming ingestion.",
        agent=AGENT,
        depth="comprehensive",
        elab="validated",
        age=22,
    ),
    dict(
        slug="dq",
        p="data-platform",
        title="Data quality checks",
        status="elaborated",
        content="Automated checks on every warehouse table.",
        agent=AGENT,
        depth="standard",
        elab="validated",
        age=14,
    ),
    dict(
        slug="pii-scan",
        p="data-platform",
        title="Column-level sensitivity tags",
        status="open",
        content="Tag sensitive columns so downstream exports can mask them.",
        age=7,
    ),
    dict(
        slug="lineage",
        p="data-platform",
        title="Dataset lineage view",
        status="open",
        content="Show which jobs produce and consume each dataset.",
        age=2,
    ),
    dict(
        slug="tokens",
        p="design-system",
        title="Dark theme tokens",
        status="elaborated",
        content="A complete dark palette expressed as tokens.",
        agent=AGENT,
        depth="minimal",
        elab="validated",
        age=16,
    ),
    dict(
        slug="focus",
        p="design-system",
        title="Consistent focus rings",
        status="open",
        content="Audit and unify keyboard focus styles.",
        age=5,
    ),
    dict(
        slug="inbox",
        p="internal-tools",
        title="Support macros library",
        status="open",
        content="A shared library of reply macros for the support team.",
        age=10,
    ),
]

# proposal: slug, project, title, status, idea, note, age
PROPOSALS: list[dict[str, Any]] = [
    dict(
        slug="p-retry",
        p="payments-gateway",
        title="Idempotency keys for charges",
        status="approved",
        idea="retry",
        desc="Store idempotency keys transactionally and replay stored responses.",
        age=24,
        reviewed=23,
        note="Approved. Please keep the key TTL configurable.",
    ),
    dict(
        slug="p-3ds",
        p="payments-gateway",
        title="3-D Secure v2 challenge flow",
        status="pending",
        idea="3ds",
        desc="Add the challenge redirect and confirmation endpoint.",
        age=2,
    ),
    dict(
        slug="p-ledger",
        p="payments-gateway",
        title="Nightly ledger reconciliation",
        status="approved",
        idea="ledger",
        desc="A scheduled job compares settled payments with ledger entries.",
        age=26,
        reviewed=25,
        note="Looks good.",
    ),
    dict(
        slug="p-fraud",
        p="payments-gateway",
        title="Fraud signal ingestion",
        status="rejected",
        idea="fraud",
        desc="Add three new risk signals to the scoring service.",
        age=13,
        reviewed=12,
        note="Rejected: scope mixes ingestion and model changes. Split into two proposals.",
    ),
    dict(
        slug="p-webhooks",
        p="payments-gateway",
        title="Dual-secret webhook signing",
        status="draft",
        idea="webhooks",
        desc="Revised after review: sign with both secrets during a 24h overlap.",
        age=8,
        reviewed=7,
        note="Revised: added the overlap window requested in review.",
    ),
    dict(
        slug="p-legacy",
        p="payments-gateway",
        title="Retire legacy gateway endpoints",
        status="closed",
        idea="legacy",
        desc="Closed without work: replaced by the migration plan.",
        age=26,
        reviewed=25,
        note="Closed as superseded.",
    ),
    dict(
        slug="p-onboard",
        p="mobile-onboarding",
        title="Checklist state machine",
        status="approved",
        idea="onboard",
        desc="Server-persisted onboarding checklist with resume support.",
        age=18,
        reviewed=17,
        note="Approved.",
    ),
    dict(
        slug="p-stream",
        p="data-platform",
        title="Streaming ingestion rollout",
        status="approved",
        idea="stream",
        desc="Replace batch ingestion table by table behind a flag.",
        age=20,
        reviewed=19,
        note="Approved.",
    ),
    dict(
        slug="p-dq",
        p="data-platform",
        title="Warehouse quality checks",
        status="pending",
        idea="dq",
        desc="Declarative checks run after every load.",
        age=1,
    ),
    dict(
        slug="p-tokens",
        p="design-system",
        title="Dark token set",
        status="approved",
        idea="tokens",
        desc="Add dark values for every colour token.",
        age=14,
        reviewed=13,
        note="Approved.",
    ),
]

# document: slug, project, type, title, content, proposal (materialized docs belong to approved proposals)
DOCUMENTS: list[dict[str, Any]] = [
    dict(
        slug="d-prd-retry",
        p="payments-gateway",
        type="prd",
        title="PRD: Idempotent payment retries",
        content=PRD_RETRY,
        proposal="p-retry",
        age=23,
    ),
    dict(
        slug="d-td-retry",
        p="payments-gateway",
        type="tech_design",
        title="Tech design: idempotency store",
        content=DESIGN_RETRY,
        proposal="p-retry",
        age=23,
    ),
    dict(
        slug="d-adr-store",
        p="payments-gateway",
        type="adr",
        title="ADR-007: Idempotency keys in PostgreSQL",
        content=ADR_STORE,
        proposal=None,
        age=22,
    ),
    dict(
        slug="d-spec-3ds",
        p="payments-gateway",
        type="spec",
        title="Spec: 3-D Secure v2 flow",
        content=SPEC_3DS,
        proposal=None,
        age=10,
    ),
    dict(
        slug="d-guide-hook",
        p="payments-gateway",
        type="guide",
        title="Guide: verifying webhook signatures",
        content=GUIDE_WEBHOOK,
        proposal=None,
        age=20,
    ),
    dict(
        slug="d-report-ledger",
        p="payments-gateway",
        type="report",
        title="Report: ledger reconciliation",
        content=REPORT_LEDGER,
        proposal="p-ledger",
        age=9,
    ),
    dict(
        slug="d-prd-onboard",
        p="mobile-onboarding",
        type="prd",
        title="PRD: Guided first-run",
        content=PRD_ONBOARD,
        proposal="p-onboard",
        age=17,
    ),
    dict(
        slug="d-td-onboard",
        p="mobile-onboarding",
        type="tech_design",
        title="Tech design: onboarding state machine",
        content=DESIGN_ONBOARD,
        proposal="p-onboard",
        age=17,
    ),
    dict(
        slug="d-guide-copy",
        p="mobile-onboarding",
        type="guide",
        title="Guide: copy guidelines",
        content=GUIDE_ONBOARD,
        proposal=None,
        age=11,
    ),
    dict(
        slug="d-prd-data",
        p="data-platform",
        type="prd",
        title="PRD: Event pipeline v2",
        content=PRD_DATA,
        proposal="p-stream",
        age=19,
    ),
    dict(
        slug="d-td-data",
        p="data-platform",
        type="tech_design",
        title="Tech design: streaming ingestion",
        content=DESIGN_DATA,
        proposal="p-stream",
        age=19,
    ),
    dict(
        slug="d-spec-dq",
        p="data-platform",
        type="spec",
        title="Spec: data quality checks",
        content=SPEC_DQ,
        proposal=None,
        age=6,
    ),
    dict(
        slug="d-adr-tokens",
        p="design-system",
        type="adr",
        title="ADR-003: Tokens as CSS variables",
        content=ADR_TOKENS,
        proposal="p-tokens",
        age=13,
    ),
    dict(
        slug="d-guide-comp",
        p="design-system",
        type="guide",
        title="Guide: contributing a component",
        content=GUIDE_COMPONENTS,
        proposal=None,
        age=12,
    ),
    dict(
        slug="d-guide-tools",
        p="internal-tools",
        type="guide",
        title="Guide: internal tools overview",
        content=GUIDE_TOOLS,
        proposal=None,
        age=9,
    ),
]

# document drafts shown on proposals that are not approved
DRAFT_DOCS: dict[str, list[tuple[str, str, str]]] = {
    "p-3ds": [
        ("spec", "Spec: 3-D Secure v2 flow", SPEC_3DS),
        (
            "tech_design",
            "Tech design: challenge redirect",
            "# Challenge redirect\n\nThe gateway stores the pending payment and redirects to the issuer.\n",
        ),
    ],
    "p-fraud": [("prd", "PRD: Fraud signal ingestion", "# Fraud signals\n\nAdd device, velocity and geo signals.\n")],
    "p-webhooks": [
        (
            "tech_design",
            "Tech design: dual-secret signing",
            "# Dual-secret signing\n\nBoth secrets sign during a 24 hour overlap.\n",
        )
    ],
    "p-dq": [("spec", "Spec: data quality checks", SPEC_DQ)],
    "p-legacy": [("adr", "ADR-009: Retire legacy endpoints", "# ADR-009\n\n**Status:** superseded\n")],
}

# task: slug, project, proposal, title, status, priority, storyPoints, kind, deps, criteria, assignee, age
# statuses: open assigned in_progress to_verify done closed; assignee "agent:*" or "user" or None
TASKS: list[dict[str, Any]] = [
    dict(
        slug="t-schema",
        p="payments-gateway",
        prop="p-retry",
        title="Add idempotency_keys table",
        status="done",
        priority="high",
        sp=2,
        kind="implementation",
        deps=[],
        who=AGENT,
        age=22,
        desc="Create the table, unique index and expiry column.",
        ac=["Migration applies and rolls back", "Unique index on merchant and key hash"],
    ),
    dict(
        slug="t-middleware",
        p="payments-gateway",
        prop="p-retry",
        title="Replay stored responses in charge handler",
        status="done",
        priority="high",
        sp=5,
        kind="implementation",
        deps=["t-schema"],
        who=AGENT,
        age=20,
        desc="Return the stored response for a repeated key.",
        ac=["Replay returns identical body", "409 while pending"],
    ),
    dict(
        slug="t-sweep",
        p="payments-gateway",
        prop="p-retry",
        title="Nightly sweep of expired keys",
        status="in_progress",
        priority="medium",
        sp=3,
        kind="implementation",
        deps=["t-schema"],
        who=AGENT,
        age=7,
        desc="Delete keys older than 24 hours in batches.",
        ac=["Batch size is configurable", "Sweep is idempotent"],
    ),
    dict(
        slug="t-load",
        p="payments-gateway",
        prop="p-retry",
        title="Load test duplicate-request storm",
        status="to_verify",
        priority="high",
        sp=3,
        kind="verification",
        deps=["t-middleware"],
        who=AGENT,
        age=14,
        desc="Replay 10k duplicate requests and confirm zero duplicate charges.",
        ac=["Zero duplicate charges", "p95 under 250 ms"],
    ),
    dict(
        slug="t-docs",
        p="payments-gateway",
        prop="p-retry",
        title="Document the Idempotency-Key header",
        status="assigned",
        priority="low",
        sp=1,
        kind="docs",
        deps=["t-middleware"],
        who=AGENT,
        age=5,
        desc="Add the header to the public API reference.",
        ac=["Reference page published"],
    ),
    dict(
        slug="t-metrics",
        p="payments-gateway",
        prop="p-retry",
        title="Export retry metrics",
        status="open",
        priority="medium",
        sp=2,
        kind="implementation",
        deps=["t-middleware"],
        who=None,
        age=5,
        desc="Counter for replays and duplicates prevented.",
        ac=["Metrics visible in the dashboard"],
    ),
    dict(
        slug="t-ledger-job",
        p="payments-gateway",
        prop="p-ledger",
        title="Build nightly reconciliation job",
        status="done",
        priority="high",
        sp=8,
        kind="implementation",
        deps=[],
        who=AGENT,
        age=24,
        desc="Compare settled payments with ledger entries.",
        ac=["Mismatches written to review table"],
    ),
    dict(
        slug="t-ledger-report",
        p="payments-gateway",
        prop="p-ledger",
        title="Mismatch report email template",
        status="closed",
        priority="low",
        sp=1,
        kind="other",
        deps=["t-ledger-job"],
        who=None,
        age=24,
        desc="Closed: replaced by the in-app report.",
        ac=["Template reviewed"],
    ),
    dict(
        slug="t-ledger-verify",
        p="payments-gateway",
        prop="p-ledger",
        title="Verify reconciliation on staging data",
        status="done",
        priority="medium",
        sp=2,
        kind="verification",
        deps=["t-ledger-job"],
        who=AGENT,
        age=12,
        desc="Run against a month of staging data.",
        ac=["No false positives"],
    ),
    dict(
        slug="t-3ds-endpoint",
        p="payments-gateway",
        prop="p-3ds",
        title="Challenge confirmation endpoint",
        status="open",
        priority="high",
        sp=5,
        kind="implementation",
        deps=[],
        who=None,
        age=5,
        desc="POST /payments/{id}/confirm.",
        ac=["Rejects replayed confirmations", "Supports frictionless flow"],
    ),
    dict(
        slug="t-3ds-ui",
        p="payments-gateway",
        prop="p-3ds",
        title="Hosted challenge redirect page",
        status="open",
        priority="medium",
        sp=3,
        kind="implementation",
        deps=["t-3ds-endpoint"],
        who=None,
        age=5,
        desc="Redirect and return handling.",
        ac=["Return URL validated"],
    ),
    dict(
        slug="t-fraud-sig",
        p="payments-gateway",
        prop="p-fraud",
        title="Ingest velocity signal",
        status="open",
        priority="medium",
        sp=3,
        kind="implementation",
        deps=[],
        who=None,
        age=13,
        desc="Count attempts per card per hour.",
        ac=["Signal available to scoring"],
    ),
    dict(
        slug="t-hook-rotate",
        p="payments-gateway",
        prop="p-webhooks",
        title="Sign with both secrets",
        status="open",
        priority="medium",
        sp=3,
        kind="implementation",
        deps=[],
        who=None,
        age=8,
        desc="Send two signatures during the overlap.",
        ac=["Both v1 signatures present"],
    ),
    dict(
        slug="t-rounding",
        p="payments-gateway",
        prop=None,
        idea="rounding",
        title="Use half-even rounding on invoices",
        status="to_verify",
        priority="urgent",
        sp=1,
        kind="implementation",
        deps=[],
        who=AGENT,
        age=10,
        desc="Quick task: align invoice rounding with the ledger.",
        ac=["Invoice totals match the ledger"],
        stale=True,
    ),
    dict(
        slug="t-onb-state",
        p="mobile-onboarding",
        prop="p-onboard",
        title="Persist checklist progress",
        status="done",
        priority="high",
        sp=3,
        kind="implementation",
        deps=[],
        who=AGENT,
        age=16,
        desc="Store progress per user.",
        ac=["Progress survives a device change"],
    ),
    dict(
        slug="t-onb-ui",
        p="mobile-onboarding",
        prop="p-onboard",
        title="Checklist screen",
        status="in_progress",
        priority="medium",
        sp=5,
        kind="implementation",
        deps=["t-onb-state"],
        who=AGENT,
        age=9,
        desc="Three-step checklist with skip and resume.",
        ac=["Each step can be skipped"],
    ),
    dict(
        slug="t-onb-copy",
        p="mobile-onboarding",
        prop="p-onboard",
        title="Review checklist copy",
        status="assigned",
        priority="low",
        sp=1,
        kind="docs",
        deps=["t-onb-ui"],
        who=AGENT,
        age=9,
        desc="Check strings against the copy guide.",
        ac=["Copy approved"],
    ),
    dict(
        slug="t-data-consumer",
        p="data-platform",
        prop="p-stream",
        title="Streaming consumer group",
        status="done",
        priority="high",
        sp=8,
        kind="implementation",
        deps=[],
        who=AGENT,
        age=18,
        desc="Batch events into the warehouse every minute.",
        ac=["Freshness under 5 minutes"],
    ),
    dict(
        slug="t-data-late",
        p="data-platform",
        prop="p-stream",
        title="Late-event upsert",
        status="in_progress",
        priority="medium",
        sp=5,
        kind="implementation",
        deps=["t-data-consumer"],
        who=AGENT,
        age=10,
        desc="Merge events up to 2 hours late.",
        ac=["No duplicates after merge"],
    ),
    dict(
        slug="t-data-backfill",
        p="data-platform",
        prop="p-stream",
        title="Backfill historical partitions",
        status="open",
        priority="low",
        sp=3,
        kind="other",
        deps=["t-data-late"],
        who=None,
        age=10,
        desc="Backfill last 90 days.",
        ac=["Row counts match source"],
    ),
    dict(
        slug="t-dq-null",
        p="data-platform",
        prop="p-dq",
        title="Null primary key check",
        status="open",
        priority="medium",
        sp=2,
        kind="implementation",
        deps=[],
        who=None,
        age=4,
        desc="Fail the load on null keys.",
        ac=["Check blocks publish"],
    ),
    dict(
        slug="t-tok-dark",
        p="design-system",
        prop="p-tokens",
        title="Dark values for colour tokens",
        status="to_verify",
        priority="medium",
        sp=3,
        kind="implementation",
        deps=[],
        who=AGENT,
        age=12,
        desc="Complete the dark palette.",
        ac=["Contrast meets AA"],
    ),
    dict(
        slug="t-tok-docs",
        p="design-system",
        prop="p-tokens",
        title="Publish token reference",
        status="open",
        priority="low",
        sp=1,
        kind="docs",
        deps=["t-tok-dark"],
        who=None,
        age=12,
        desc="Add a token table to the docs site.",
        ac=["Table lists light and dark values"],
    ),
]

# comments: slug, targetType, target slug, author ("user" or agent slug), content, age
COMMENTS = [
    ("idea", "retry", AGENT, "Drafted the proposal. The key TTL is the main open question.", 25),
    ("idea", "retry", "user", "24 hours is fine for now; make it configurable.", 24),
    ("proposal", "p-retry", "user", "Approved. Please keep the key TTL configurable.", 23),
    ("proposal", "p-3ds", AGENT, "Ready for review. The frictionless path needs no client change.", 2),
    ("proposal", "p-fraud", "user", "@@AGENT@@ Please split ingestion from the model change.", 12),
    ("proposal", "p-webhooks", AGENT, "Added the 24 hour overlap window requested in review.", 7),
    ("task", "t-load", AGENT, "@@ADMIN@@ Storm test passes locally. Ready for verification.", 2),
    ("task", "t-sweep", AGENT, "Batch size 500 keeps lock time under 20 ms.", 3),
    ("task", "t-rounding", AGENT, "@@ADMIN@@ Switched to half-even. Verified against three sample invoices.", 1),
    ("task", "t-tok-dark", "user", "Contrast on the muted text token is borderline. Please re-check.", 6),
    ("document", "d-td-retry", "user", "Can we describe what happens on key collision across merchants?", 18),
    ("document", "d-guide-hook", AGENT, "Added the five minute replay window.", 19),
    ("idea", "refund", AGENT, "I have three questions before I can draft a proposal.", 5),
    ("idea", "stream", "user", "Prioritise the orders table first.", 21),
    (
        "proposal",
        "p-onboard",
        "user",
        "@@AGENT@@ Approved. Keep the state machine in one reducer so the screens stay simple.",
        14,
    ),
    ("task", "t-onb-ui", AGENT, "Layout is done for the three screens. Error states wait on the final copy.", 2),
    ("task", "t-onb-state", "user", "Verified on both platforms. Closing.", 12),
    ("proposal", "p-dq", "user", "@@AGENT@@ Which tables get the null check first? Please list them in the scope.", 1),
    ("proposal", "p-dq", AGENT, "@@ADMIN@@ Orders and payments first. Both are now listed under scope.", 0.5),
    (
        "task",
        "t-data-late",
        AGENT,
        "Late events land in a side table and the replay job reads from it. Retention is still open.",
        2,
    ),
    (
        "task",
        "t-tok-dark",
        AGENT,
        "Raised the muted text token to 4.6:1 on the card surface. Checking the other two next.",
        5,
    ),
    ("document", "d-adr-tokens", "user", "Clear decision record. Please add the light mode values too.", 9),
    (
        "idea",
        "inbox",
        AGENT,
        "I will scope this as one proposal once the inbox filters are agreed. Nothing is built yet.",
        4,
    ),
]

# references: slug, targetType, target, type, url, title, notes
REFERENCES = [
    ("idea", "retry", "docs", "https://example.com/docs/idempotency", "Idempotency patterns", "Background reading."),
    ("proposal", "p-retry", "issue_pr", "https://example.com/issues/1042", "Duplicate charge incident", None),
    ("task", "t-middleware", "repo", "https://example.com/repos/payments/handler", "Charge handler module", None),
    (
        "idea",
        "stream",
        "paper_blog",
        "https://example.com/blog/streaming-ingestion",
        "Streaming ingestion notes",
        "Team write-up.",
    ),
    ("proposal", "p-dq", "docs", "https://example.com/docs/data-quality", "Data quality checklist", None),
]

# demo elaboration questions for pending_answers rounds
QUESTIONS = {
    "refund": [
        (
            "q1",
            "Should refunds be allowed after settlement?",
            "scope",
            [("a", "Yes, up to 90 days"), ("b", "Only before settlement")],
        ),
        ("q2", "Is there a per-charge refund count limit?", "constraints", [("a", "No limit"), ("b", "Maximum of 5")]),
    ],
    "referral": [("q1", "Which markets see the banner?", "scope", [("a", "All markets"), ("b", "One pilot market")])],
}
VALIDATED_QUESTIONS = (
    "q1",
    "Which environments need this first?",
    "rollout",
    [("a", "Staging only"), ("b", "Staging and production")],
)


def _task_draft(uid: Callable[[str], str], t: dict[str, Any]) -> dict[str, Any]:
    return {
        "uuid": uid(f"draft:{t['slug']}"),
        "title": t["title"],
        "description": t["desc"],
        "priority": t["priority"],
        "storyPoints": t["sp"],
        "kind": t["kind"],
        "acceptanceCriteriaItems": [{"description": d, "required": True} for d in t["ac"]],
        "dependsOnDraftUuids": [uid(f"draft:{d}") for d in t["deps"]],
    }


def _actor(who: str | None, admin: str, uid: Callable[[str], str]) -> tuple[str, str] | None:
    if who is None:
        return None
    return ("user", admin) if who == "user" else ("agent", uid(who))


def build(company: str, admin: str, now: datetime) -> list[Any]:
    """Every row of the sample workspace. UUIDs depend only on (company, slug), so the same call identifies the rows."""

    def uid(slug: str) -> str:
        return str(uuidlib.uuid5(NAMESPACE, f"{company}:{slug}"))

    def ago(days: float) -> datetime:
        return now - timedelta(days=days)

    rows: list[Any] = []
    add = rows.append
    agent_of = {proj: f"agent:{a}" for proj, a in PROJECT_AGENT.items()}
    names = {f"agent:{a}": n for a, (n, _) in AGENTS.items()} | {"user": "Demo admin"}

    def res(who: str | None, proj: str) -> str | None:
        return agent_of[proj] if who == AGENT else who

    proj_name = {p[0]: p[1] for p in PROJECTS}
    ideas = {i["slug"]: i for i in IDEAS}
    props = {p["slug"]: p for p in PROPOSALS}
    tasks = {t["slug"]: t for t in TASKS}
    targets = {  # slug -> (targetType, project slug, title)
        **{s: ("idea", i["p"], i["title"]) for s, i in ideas.items()},
        **{s: ("proposal", p["p"], p["title"]) for s, p in props.items()},
        **{s: ("task", t["p"], t["title"]) for s, t in tasks.items()},
        **{d["slug"]: ("document", d["p"], d["title"]) for d in DOCUMENTS},
    }

    def author(who: str, proj: str) -> tuple[str, str]:
        who = res(who, proj) or "user"
        return ("user", admin) if who == "user" else ("agent", uid(who))

    def activity(slug: str, action: str, days: float, who: str, value: Any = None) -> None:
        kind, proj, title = targets[slug]
        a_type, a_uuid = author(who, proj)
        add(
            Activity(
                uuid=uid(f"activity:{slug}:{action}:{res(who, proj)}"),
                companyUuid=company,
                projectUuid=uid(f"project:{proj}"),
                targetType=kind,
                targetUuid=uid(f"{kind}:{slug}"),
                actorType=a_type,
                actorUuid=a_uuid,
                action=action,
                value=value or {"title": title},
                createdAt=ago(days),
            )
        )

    # agents (no API keys: they can never authenticate)
    for a_slug, (a_name, _) in AGENTS.items():
        add(
            Agent(
                uuid=uid(f"agent:{a_slug}"),
                companyUuid=company,
                name=a_name,
                roles=["developer"],
                permissions=[],
                ownerUuid=admin,
                persona="Runs its project end to end: elaborates, proposes, builds and submits for review.",
                createdAt=ago(30),
            )
        )

    for slug, name, desc, vis in GROUPS:
        add(
            ProjectGroup(
                uuid=uid(f"group:{slug}"),
                companyUuid=company,
                name=name,
                description=desc,
                visibility=vis,
                createdByUuid=admin,
                createdAt=ago(30),
            )
        )
        add(
            ProjectGroupMember(
                uuid=uid(f"groupmember:{slug}"),
                companyUuid=company,
                groupUuid=uid(f"group:{slug}"),
                userUuid=admin,
                role="admin",
                addedByUuid=admin,
                createdAt=ago(30),
            )
        )
    for slug, name, desc, vis, group in PROJECTS:
        add(
            Project(
                uuid=uid(f"project:{slug}"),
                companyUuid=company,
                name=name,
                description=desc,
                visibility=vis,
                groupUuid=uid(f"group:{group}"),
                createdByUuid=admin,
                createdAt=ago(30),
            )
        )
        add(
            ProjectMember(
                uuid=uid(f"member:{slug}"),
                companyUuid=company,
                projectUuid=uid(f"project:{slug}"),
                userUuid=admin,
                role="admin",
                addedByUuid=admin,
                createdAt=ago(30),
            )
        )

    # ideas (+ elaboration rounds and questions)
    for s, i in ideas.items():
        a_type, a_uuid = author(i["agent"], i["p"]) if i.get("agent") else (None, None)
        add(
            Idea(
                uuid=uid(f"idea:{s}"),
                companyUuid=company,
                projectUuid=uid(f"project:{i['p']}"),
                title=i["title"],
                content=i["content"],
                status=i["status"],
                createdByUuid=admin,
                isContainer=i.get("container", False),
                parentUuid=uid(f"idea:{i['parent']}") if i.get("parent") else None,
                assigneeType=a_type,
                assigneeUuid=a_uuid,
                assignedAt=ago(i["age"] - 0.5) if a_uuid else None,
                assignedByUuid=admin if a_uuid else None,
                assignedByType="user" if a_uuid else None,
                elaborationDepth=i.get("depth"),
                elaborationStatus=i.get("elab"),
                createdAt=ago(i["age"]),
                updatedAt=ago(max(i["age"] - 2, 0.2)),
            )
        )
        activity(s, "created", i["age"], "user")
        if i.get("agent"):
            activity(s, "claimed", i["age"] - 0.5, i["agent"])
        if i.get("elab"):
            q = QUESTIONS.get(s, [VALIDATED_QUESTIONS])
            pending = i["elab"] == "pending_answers"
            rnd = uid(f"round:{s}")
            add(
                ElaborationRound(
                    uuid=rnd,
                    companyUuid=company,
                    ideaUuid=uid(f"idea:{s}"),
                    roundNumber=1,
                    status="pending_answers" if pending else "validated",
                    createdByType="agent",
                    createdByUuid=uid(agent_of[i["p"]]),
                    createdAt=ago(i["age"] - 1),
                    validatedAt=None if pending else ago(i["age"] - 1.5),
                )
            )
            for qid, text, cat, opts in q:
                add(
                    ElaborationQuestion(
                        uuid=uid(f"question:{s}:{qid}"),
                        roundUuid=rnd,
                        questionId=qid,
                        text_=text,
                        category=cat,
                        options=[{"id": k, "label": v} for k, v in opts],
                        required=True,
                        selectedOptionId=None if pending else opts[0][0],
                        answeredAt=None if pending else ago(i["age"] - 1.5),
                        answeredByType=None if pending else "user",
                        answeredByUuid=None if pending else admin,
                    )
                )

    # proposals with drafts
    for s, p in props.items():
        t_rows = [t for t in TASKS if t["prop"] == s]
        approved = p["status"] == "approved"
        if approved:
            doc_drafts = [
                {"uuid": uid(f"draft:{d['slug']}"), "type": d["type"], "title": d["title"], "content": d["content"]}
                for d in DOCUMENTS
                if d["proposal"] == s
            ]
        else:
            doc_drafts = [
                {"uuid": uid(f"draft:{s}:doc{n}"), "type": ty, "title": ti, "content": co}
                for n, (ty, ti, co) in enumerate(DRAFT_DOCS.get(s, []))
            ]
        reviewed = p.get("reviewed")
        add(
            Proposal(
                uuid=uid(f"proposal:{s}"),
                companyUuid=company,
                projectUuid=uid(f"project:{p['p']}"),
                title=p["title"],
                description=p["desc"],
                inputType="idea",
                inputUuids=[uid(f"idea:{p['idea']}")],
                status=p["status"],
                createdByType="agent",
                createdByUuid=uid(agent_of[p["p"]]),
                reviewNote=p.get("note"),
                reviewedAt=ago(reviewed) if reviewed is not None else None,
                reviewedByUuid=admin if reviewed is not None else None,
                documentDrafts=doc_drafts,
                taskDrafts=[_task_draft(uid, t) for t in t_rows],
                createdAt=ago(p["age"]),
                updatedAt=ago(reviewed if reviewed is not None else p["age"]),
            )
        )
        activity(s, "created", p["age"], AGENT)
        if reviewed is not None and p["status"] in ("approved", "rejected"):
            activity(s, p["status"], reviewed, "user", {"title": p["title"], "note": p.get("note")})

    # documents
    for d in DOCUMENTS:
        add(
            Document(
                uuid=uid(f"document:{d['slug']}"),
                companyUuid=company,
                projectUuid=uid(f"project:{d['p']}"),
                type=d["type"],
                title=d["title"],
                content=d["content"],
                version=2 if d["type"] == "adr" else 1,
                proposalUuid=uid(f"proposal:{d['proposal']}") if d["proposal"] else None,
                createdByUuid=uid(agent_of[d["p"]]),
                createdAt=ago(d["age"]),
                updatedAt=ago(max(d["age"] - 1, 0.1)),
            )
        )
        activity(d["slug"], "created", d["age"], AGENT)

    # tasks, criteria, dependency edges
    for s, t in tasks.items():
        prop = props.get(t["prop"]) if t["prop"] else None
        if prop is not None and prop["status"] != "approved":
            continue  # unapproved proposals only carry drafts
        actor = _actor(res(t["who"], t["p"]), admin, uid)
        touched = ago(8 if t.get("stale") else 1 if t["status"] == "to_verify" else max(t["age"] - 1, 0.2))
        add(
            Task(
                uuid=uid(f"task:{s}"),
                companyUuid=company,
                projectUuid=uid(f"project:{t['p']}"),
                title=t["title"],
                description=t["desc"],
                status=t["status"],
                priority=t["priority"],
                storyPoints=t["sp"],
                acceptanceCriteria="\n".join(f"- {c}" for c in t["ac"]),
                proposalUuid=uid(f"proposal:{t['prop']}") if t["prop"] else None,
                ideaUuid=uid(f"idea:{t['idea']}") if t.get("idea") else None,
                createdByUuid=uid(agent_of[t["p"]]),
                assigneeType=actor[0] if actor else None,
                assigneeUuid=actor[1] if actor else None,
                assignedAt=ago(t["age"] - 0.5) if actor else None,
                assignedByUuid=admin if actor else None,
                assignedByType="user" if actor else None,
                createdAt=ago(t["age"]),
                updatedAt=touched,
            )
        )
        done, started = t["status"] in ("done", "closed"), t["status"] in ("to_verify", "done", "in_progress")
        for n, text in enumerate(t["ac"]):
            add(
                AcceptanceCriterion(
                    uuid=uid(f"criterion:{s}:{n}"),
                    taskUuid=uid(f"task:{s}"),
                    description=text,
                    required=True,
                    sortOrder=n,
                    createdAt=ago(t["age"]),
                    devStatus="passed" if started else "pending",
                    devEvidence="Checked locally." if started else None,
                    status="passed" if done else "pending",
                    evidence="Verified." if done else None,
                )
            )
        for d in t["deps"]:
            if tasks[d]["prop"] == t["prop"]:
                add(TaskDependency(taskUuid=uid(f"task:{s}"), dependsOnUuid=uid(f"task:{d}"), createdAt=ago(t["age"])))
        activity(s, "created", t["age"], AGENT)
        if t["status"] in ("in_progress", "to_verify", "done"):
            activity(s, "claimed", max(t["age"] - 1, 0.3), t["who"] or AGENT)
        if t["status"] == "to_verify":
            activity(
                s,
                "updated",
                8 if t.get("stale") else 1,
                t["who"] or AGENT,
                {"status": "to_verify", "title": t["title"]},
            )
        if t["status"] == "done":
            activity(s, "completed", max(t["age"] - 2, 0.3), "user")

    # comments and references
    for n, (kind, slug, who, text, age) in enumerate(COMMENTS):
        proj = targets[slug][1]
        a_type, a_uuid = author(who, proj)
        mentions = [("user", admin, "@@ADMIN@@", names["user"])]
        mentions.append(("agent", uid(agent_of[proj]), "@@AGENT@@", names[agent_of[proj]]))
        for m_type, m_uuid, token, m_name in mentions:
            if token in text:
                text = text.replace(token, f"@[{m_name}]({m_type}:{m_uuid})")
                add(
                    Mention(
                        uuid=uid(f"mention:{n}:{m_type}"),
                        companyUuid=company,
                        sourceType="comment",
                        sourceUuid=uid(f"comment:{n}"),
                        mentionedType=m_type,
                        mentionedUuid=m_uuid,
                        actorType=a_type,
                        actorUuid=a_uuid,
                        createdAt=ago(age),
                    )
                )
        add(
            Comment(
                uuid=uid(f"comment:{n}"),
                companyUuid=company,
                targetType=kind,
                targetUuid=uid(f"{kind}:{slug}"),
                authorType=a_type,
                authorUuid=a_uuid,
                content=text,
                createdAt=ago(age),
                updatedAt=ago(age),
            )
        )
    for n, (kind, slug, rtype, url, title, notes) in enumerate(REFERENCES):
        add(
            ReferenceArtifact(
                uuid=uid(f"reference:{n}"),
                companyUuid=company,
                targetType=kind,
                targetUuid=uid(f"{kind}:{slug}"),
                type=rtype,
                url=url,
                title=title,
                notes=notes,
                createdByType="agent",
                createdByUuid=uid(agent_of[targets[slug][1]]),
                createdAt=ago(10),
            )
        )

    # notifications for the admin (some read)
    notifs = [
        ("proposal", "p-3ds", "proposal_submitted", AGENT, 2, False),
        ("proposal", "p-dq", "proposal_submitted", AGENT, 1, False),
        ("task", "t-load", "task_assigned", AGENT, 2, False),
        ("task", "t-rounding", "task_assigned", AGENT, 1, False),
        ("idea", "refund", "elaboration_requested", AGENT, 5, True),
        ("idea", "referral", "elaboration_requested", AGENT, 3, True),
        ("proposal", "p-webhooks", "proposal_submitted", AGENT, 7, True),
    ]
    msgs = {
        "proposal_submitted": '{a} submitted proposal "{t}" for review',
        "task_assigned": '{a} moved task "{t}" to verify',
        "elaboration_requested": '{a} requested elaboration on idea "{t}"',
    }
    for n, (kind, slug, action, who, age, read) in enumerate(notifs):
        _, proj, title = targets[slug]
        who = res(who, proj) or "user"
        add(
            Notification(
                uuid=uid(f"notification:{n}"),
                companyUuid=company,
                projectUuid=uid(f"project:{proj}"),
                recipientType="user",
                recipientUuid=admin,
                entityType=kind,
                entityUuid=uid(f"{kind}:{slug}"),
                entityTitle=title,
                projectName=proj_name[proj],
                action=action,
                message=msgs[action].format(a=names[who], t=title),
                actorType="agent",
                actorUuid=uid(who),
                actorName=names[who],
                createdAt=ago(age),
                readAt=ago(age - 0.2) if read else None,
            )
        )

    # each project's chosen agent: its working directory (what Project settings shows) and, for clients with a daemon
    # client type, a past connection. Connections are stored offline: "online" depends on live heartbeats.
    for n, (proj, a_slug) in enumerate(PROJECT_AGENT.items()):
        a_uuid, host, cwd = uid(f"agent:{a_slug}"), f"demo-host-{a_slug}", f"/home/demo/work/{proj}"
        add(
            AgentInstance(
                uuid=uid(f"instance:{proj}"),
                companyUuid=company,
                agentUuid=a_uuid,
                host=host,
                cwd=cwd,
                createdAt=ago(30),
                updatedAt=ago(1),
            )
        )
        add(
            ProjectAgentCwdPreference(
                uuid=uid(f"cwdpref:{proj}"),
                companyUuid=company,
                userUuid=admin,
                projectUuid=uid(f"project:{proj}"),
                agentUuid=a_uuid,
                host=host,
                cwd=cwd,
                anchorAgentInstanceUuid=uid(f"instance:{proj}"),
                createdAt=ago(30),
                updatedAt=ago(1),
            )
        )
        if AGENTS[a_slug][1]:
            add(
                DaemonConnection(
                    uuid=uid(f"connection:{proj}"),
                    companyUuid=company,
                    agentUuid=a_uuid,
                    clientType=AGENTS[a_slug][1],
                    host=host,
                    status="offline",
                    clientVersion="0.0.0-demo",
                    cwd=cwd,
                    agentInstanceUuid=uid(f"instance:{proj}"),
                    launchMode=("service", "background", "foreground")[n % 3],
                    paused=n == 1,
                    startedAt=ago(3),
                    connectedAt=ago(3),
                    lastSeenAt=ago(2.9),
                    disconnectedAt=ago(2.9),
                    createdAt=ago(3),
                    updatedAt=ago(2.9),
                )
            )

    # pull requests on tasks (evidence badges in the review queue and task panel); no GitHub connection is created
    for t_slug, (repo, number, state, merged, draft, checks, reviews) in PULL_REQUESTS.items():
        t = tasks[t_slug]
        touched = ago(max(t["age"] - 1, 0.3))
        add(
            TaskPullRequest(
                uuid=uid(f"pullrequest:{t_slug}"),
                companyUuid=company,
                taskUuid=uid(f"task:{t_slug}"),
                connectionUuid=uid("connection:github-demo"),
                repo=repo,
                number=number,
                title=t["title"],
                state=state,
                merged=merged,
                draft=draft,
                checks=checks,
                reviews=reviews,
                url=f"https://example.invalid/{repo}/pull/{number}",
                headBranch=f"{PROJECT_AGENT[t['p']]}/{t_slug}",
                headSha=hashlib.sha1(t_slug.encode(), usedforsecurity=False).hexdigest(),
                authorLogin=f"demo-{PROJECT_AGENT[t['p']]}",
                createdAt=touched,
                updatedAt=touched,
            )
        )

    # recent and pinned projects for the admin (sidebar + Home "Continue")
    for proj, days, pinned in (
        ("payments-gateway", 0.2, True),
        ("data-platform", 1.5, False),
        ("mobile-onboarding", 3, False),
    ):
        add(
            ProjectVisit(
                uuid=uid(f"visit:{proj}"),
                companyUuid=company,
                userUuid=admin,
                projectUuid=uid(f"project:{proj}"),
                lastVisitedAt=ago(days),
                createdAt=ago(20),
                updatedAt=ago(days),
                pinnedAt=ago(10) if pinned else None,
            )
        )
    return rows


# ---- service -----------------------------------------------------------------------------------------------------
async def _require_admin_user(session: AsyncSession, auth: AuthContext, *, lock: bool) -> UserAuthContext:
    if not isinstance(auth, UserAuthContext):
        raise ApiError(ErrorCode.FORBIDDEN, "Only a workspace admin can manage demo data", 403)
    if lock:  # serialises enable / disable per company
        await _lock_company(session, auth.company_uuid)
    actor = (
        await session.execute(
            select(User).where(User.uuid == auth.actor_uuid, User.companyUuid == auth.company_uuid).limit(1)
        )
    ).scalar_one_or_none()
    # Active SSO members may toggle it (SSO-only workspaces have no local admin); local users must be Workspace Admins.
    if actor is None or actor.status != "active" or actor.deletedAt is not None:
        raise ApiError(ErrorCode.FORBIDDEN, "Only a workspace admin can manage demo data", 403)
    if actor.authType != "oidc":
        await _require_admin(session, auth)
    return auth


def _notify(user: UserAuthContext, rows: list[Any], action: str) -> None:
    """Rows are written directly, so tell open pages (SSE) the projects and groups changed."""
    for r in rows:
        kind = {Project: "project", ProjectGroup: "project_group"}.get(type(r))
        if kind:
            event_bus.emit_change(
                {
                    "companyUuid": user.company_uuid,
                    "projectUuid": r.uuid if kind == "project" else "",
                    "entityType": kind,
                    "entityUuid": r.uuid,
                    "action": action,
                    "actorUuid": user.actor_uuid,
                }
            )


async def _lock_company(session: AsyncSession, company_uuid: str) -> None:
    await session.execute(select(Company.uuid).where(Company.uuid == company_uuid).with_for_update())


def _group_uuids(company: str) -> list[str]:
    return [str(uuidlib.uuid5(NAMESPACE, f"{company}:{s}")) for s in GROUP_SLUGS]


def _project_uuids(company: str) -> list[str]:
    return [str(uuidlib.uuid5(NAMESPACE, f"{company}:project:{p[0]}")) for p in PROJECTS]


async def _drop_visits(session: AsyncSession, company: str) -> None:
    """Opening a project records its own visit row: clear those so seeding cannot collide and none outlive it."""
    await session.execute(
        delete(ProjectVisit).where(
            ProjectVisit.companyUuid == company, ProjectVisit.projectUuid.in_(_project_uuids(company))
        )
    )


async def _enabled(session: AsyncSession, company: str) -> bool:
    found = await session.execute(
        select(ProjectGroup.uuid).where(
            ProjectGroup.companyUuid == company, ProjectGroup.uuid.in_(_group_uuids(company))
        )
    )
    return found.first() is not None


def _counts(rows: list[Any]) -> dict[str, int]:
    c = Counter(type(r).__name__ for r in rows)
    keys = {
        "ProjectGroup": "projectGroups",
        "Project": "projects",
        "Idea": "ideas",
        "Proposal": "proposals",
        "Document": "documents",
        "Task": "tasks",
        "Comment": "comments",
        "Activity": "activities",
        "ReferenceArtifact": "references",
        "Notification": "notifications",
        "Agent": "agents",
        "DaemonConnection": "agentConnections",
        "TaskPullRequest": "pullRequests",
        "Mention": "mentions",
    }
    return {v: c[k] for k, v in keys.items()}


async def get_status(session: AsyncSession, auth: AuthContext) -> dict[str, Any]:
    user = await _require_admin_user(session, auth, lock=False)
    rows = build(user.company_uuid, user.actor_uuid, utcnow_ms())
    enabled = await _enabled(session, user.company_uuid)
    return {"enabled": enabled, "counts": _counts(rows)}


async def enable(session: AsyncSession, auth: AuthContext) -> dict[str, Any]:
    user = await _require_admin_user(session, auth, lock=True)
    rows = build(user.company_uuid, user.actor_uuid, utcnow_ms())
    added = not await _enabled(session, user.company_uuid)
    if added:  # idempotent: a second call changes nothing
        await _drop_visits(session, user.company_uuid)
        session.add_all(rows)
    await session.commit()
    if added:
        _notify(user, rows, "created")
    return {"enabled": True, "counts": _counts(rows)}


async def disable(session: AsyncSession, auth: AuthContext) -> dict[str, Any]:
    user = await _require_admin_user(session, auth, lock=True)
    company = user.company_uuid
    rows = build(company, user.actor_uuid, utcnow_ms())
    by_model: dict[Any, list[str]] = {}
    for r in rows:
        if not isinstance(r, TaskDependency):
            by_model.setdefault(type(r), []).append(r.uuid)
    for model, uuids in by_model.items():
        stmt = delete(model).where(model.uuid.in_(uuids))
        if hasattr(model, "companyUuid"):
            stmt = stmt.where(model.companyUuid == company)
        await session.execute(stmt)
    await _drop_visits(session, company)
    legacy = [str(uuidlib.uuid5(NAMESPACE, f"{company}:agent:{x}")) for x in ("planner", "builder")]
    await session.execute(delete(Agent).where(Agent.companyUuid == company, Agent.uuid.in_(legacy)))
    task_uuids = by_model.get(Task, [])
    await session.execute(delete(TaskDependency).where(TaskDependency.taskUuid.in_(task_uuids)))
    await session.commit()
    _notify(user, rows, "deleted")
    return {"enabled": False, "counts": _counts(rows)}
