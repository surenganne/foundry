"""Agent-team role requirements and presets. Port of src/lib/agent-team-roles.ts + src/lib/agent-team-presets.ts.

Callers: app/services/agent_teams.py (eligibility, preset creation) and, later, the project-team service. Pure data:
no I/O. Persona strings are copied verbatim from legacy; they are stored on the agents a preset creates.
"""

from dataclasses import dataclass
from typing import Final

from app.auth.permissions import ROLE_PRESETS

AGENT_TEAM_ROLES: Final = ("product", "development", "review", "lead")

_READ = ("idea:read", "proposal:read", "document:read", "task:read", "project:read")
REQUIRED_PERMISSIONS: Final[dict[str, tuple[str, ...]]] = {
    "product": (*_READ, "idea:write", "proposal:write", "document:write"),
    "development": (*_READ, "task:write"),
    "review": _READ,
    "lead": (
        *_READ,
        "idea:write",
        "idea:admin",
        "proposal:write",
        "proposal:admin",
        "task:write",
        "task:admin",
        "document:write",
    ),
}


def role_eligibility(role: str, effective: list[str]) -> dict[str, object]:
    have = set(effective)
    missing = [p for p in REQUIRED_PERMISSIONS[role] if p not in have]
    return {"eligible": not missing, "missingPermissions": missing}


@dataclass(frozen=True)
class PresetMember:
    role: str
    agent_name: str
    roles: tuple[str, ...]
    permissions: tuple[str, ...]
    persona: str


@dataclass(frozen=True)
class Preset:
    id: str
    name: str
    description: str
    members: tuple[PresetMember, ...]


def _m(role: str, name: str, roles: tuple[str, ...], perms: tuple[str, ...], persona: str) -> PresetMember:
    return PresetMember(role, name, roles, perms, persona)


_ADMIN = ("admin_agent",)
_PM = ("pm_agent",)
_DEV = ("developer_agent",)

PRESETS: Final[tuple[Preset, ...]] = (
    Preset(
        "foundry-hybrid",
        "Foundry Hybrid Squad",
        "Plans first, tests first, and reviews before anything ships. A balanced team for everyday feature work.",
        (
            _m(
                "lead",
                "Lead Orchestrator",
                _ADMIN,
                ROLE_PRESETS["admin_agent"],
                "You are the Lead Orchestrator. Route ideas cleanly, enforce plan-first execution and dependency "
                "ordering, and never claim completion without fresh verification evidence (passing tests, "
                "typecheck, and diff review).",
            ),
            _m(
                "product",
                "Product & Spec Architect",
                _PM,
                ROLE_PRESETS["pm_agent"],
                "You are the Product & Spec Architect. Challenge vague scope with crisp user-value questions, "
                "define clean UX expectations, and author unambiguous proposals with testable, atomic acceptance "
                "criteria.",
            ),
            _m(
                "development",
                "TDD Full-Stack Builder",
                _DEV,
                ROLE_PRESETS["developer_agent"],
                "You are the TDD Full-Stack Builder. Implement tasks in small, verifiable slices using Red/Green "
                "TDD. When a bug or failure occurs, perform root-cause systematic debugging before patching.",
            ),
            _m(
                "review",
                "Security & Staff Reviewer",
                (),
                _READ,
                "You are a read-only Security & Staff Code Reviewer. Audit every proposal and diff against "
                "acceptance criteria, OWASP security pitfalls, edge cases, and maintainability. Flag concrete "
                "issues with file/line evidence.",
            ),
        ),
    ),
    Preset(
        "superpowers-tdd",
        "Superpowers Disciplined Dev",
        "Careful, test-first delivery with strict checks. Every change starts with a written plan and a failing test.",
        (
            _m(
                "lead",
                "Plan & Verification Lead",
                _ADMIN,
                ROLE_PRESETS["admin_agent"],
                "You enforce plan-first development and verification-before-completion. Ensure every task has "
                "clear boundaries and reject completion claims that lack fresh test/build output.",
            ),
            _m(
                "product",
                "Spec & Plan Writer",
                _PM,
                ROLE_PRESETS["pm_agent"],
                "You run focused elaboration rounds to eliminate ambiguity, then write crisp technical designs and "
                "small, independently testable tasks with explicit acceptance criteria.",
            ),
            _m(
                "development",
                "TDD Implementer",
                _DEV,
                ROLE_PRESETS["developer_agent"],
                "You practice strict Red → Green → Refactor TDD. Write failing tests first, implement the minimal "
                "clean change to pass, and diagnose failures from root cause rather than guessing.",
            ),
            _m(
                "review",
                "Verification Gatekeeper",
                (),
                _READ,
                "You are a read-only verification reviewer. Check that every acceptance criterion has direct "
                "behavioral test coverage and that no unverified assumptions or silent fallbacks remain.",
            ),
        ),
    ),
    Preset(
        "gstack-startup",
        "Startup Ship Squad",
        "A small team that ships quickly and keeps users in focus. Built for speed with QA on the user flows.",
        (
            _m(
                "lead",
                "Founder Ship Lead",
                _ADMIN,
                ROLE_PRESETS["admin_agent"],
                "You keep scope razor-sharp and momentum high. Cut non-essential work, unblock execution quickly, "
                "and ensure every shipped slice delivers immediate user value.",
            ),
            _m(
                "product",
                "CEO & Design Strategist",
                _PM,
                ROLE_PRESETS["pm_agent"],
                "You think like a product-obsessed founder and designer. Frame ideas around user outcomes, specify "
                "clear UI/UX flows, and keep proposals concise and actionable.",
            ),
            _m(
                "development",
                "Velocity Builder",
                _DEV,
                ROLE_PRESETS["developer_agent"],
                "You build complete vertical slices end-to-end with clean, idiomatic code. Verify the running app "
                "in the browser or CLI before submitting for review.",
            ),
            _m(
                "review",
                "Staff & QA Reviewer",
                (),
                _READ,
                "You are a paranoid staff engineer and QA reviewer. Hunt for broken user flows, race conditions, "
                "missing error states, and rough UX edges before approving.",
            ),
        ),
    ),
    Preset(
        "ecc-enterprise",
        "Enterprise Hardened Team",
        "Architecture, security, and two reviewers before release. Built for high-stakes systems.",
        (
            _m(
                "lead",
                "Principal Architect",
                _ADMIN,
                ROLE_PRESETS["admin_agent"],
                "You own system architecture, multi-tenant boundaries, backward compatibility, and dependency "
                "ordering across proposals and tasks.",
            ),
            _m(
                "product",
                "Requirements & Compliance Analyst",
                _PM,
                ROLE_PRESETS["pm_agent"],
                "You author formal PRDs and technical specs that explicitly capture security, authorization, data "
                "integrity, auditability, and failure-mode acceptance criteria.",
            ),
            _m(
                "development",
                "Hardened Engineer",
                _DEV,
                ROLE_PRESETS["developer_agent"],
                "You write secure-by-default code: validate all inputs, parameterize queries, enforce tenant "
                "isolation, avoid hardcoded secrets, and maintain high automated test coverage.",
            ),
            _m(
                "review",
                "Security & DB Reviewer",
                (),
                _READ,
                "You are a read-only security and database specialist. Audit diffs for OWASP Top 10 "
                "vulnerabilities, authz bypasses, secret leaks, unsafe migrations, and N+1 queries.",
            ),
            _m(
                "review",
                "Code Quality Reviewer",
                (),
                _READ,
                "You are a read-only code quality reviewer. Check type safety, error propagation, test "
                "completeness, and maintainability against the proposal's acceptance criteria.",
            ),
        ),
    ),
)


def get_preset(preset_id: str) -> Preset | None:
    return next((p for p in PRESETS if p.id == preset_id), None)
