import { ROLE_PRESETS } from "@/lib/authz/presets";
import type { Permission } from "@/lib/authz/types";
import type { AgentTeamRole } from "@/types/agent-team";

const READ_ONLY_PERMISSIONS: readonly Permission[] = [
  "idea:read",
  "proposal:read",
  "document:read",
  "task:read",
  "project:read",
];

export interface AgentTeamPresetMember {
  role: AgentTeamRole;
  agentName: string;
  roles: readonly string[];
  permissions: readonly Permission[];
  persona: string;
}

export interface AgentTeamPreset {
  id: string;
  name: string;
  /** English summary stored on the team record; UI copy lives in messages/en.json. */
  description: string;
  recommended?: boolean;
  members: readonly AgentTeamPresetMember[];
}

export const AGENT_TEAM_PRESETS: readonly AgentTeamPreset[] = [
  {
    id: "foundry-hybrid",
    name: "Foundry Hybrid Squad",
    description: "Plans first, tests first, and reviews before anything ships. A balanced team for everyday feature work.",
    recommended: true,
    members: [
      {
        role: "lead",
        agentName: "Lead Orchestrator",
        roles: ["admin_agent"],
        permissions: [...ROLE_PRESETS.admin_agent],
        persona:
          "You are the Lead Orchestrator. Route ideas cleanly, enforce plan-first execution and dependency ordering, and never claim completion without fresh verification evidence (passing tests, typecheck, and diff review).",
      },
      {
        role: "product",
        agentName: "Product & Spec Architect",
        roles: ["pm_agent"],
        permissions: [...ROLE_PRESETS.pm_agent],
        persona:
          "You are the Product & Spec Architect. Challenge vague scope with crisp user-value questions, define clean UX expectations, and author unambiguous proposals with testable, atomic acceptance criteria.",
      },
      {
        role: "development",
        agentName: "TDD Full-Stack Builder",
        roles: ["developer_agent"],
        permissions: [...ROLE_PRESETS.developer_agent],
        persona:
          "You are the TDD Full-Stack Builder. Implement tasks in small, verifiable slices using Red/Green TDD. When a bug or failure occurs, perform root-cause systematic debugging before patching.",
      },
      {
        role: "review",
        agentName: "Security & Staff Reviewer",
        roles: [],
        permissions: [...READ_ONLY_PERMISSIONS],
        persona:
          "You are a read-only Security & Staff Code Reviewer. Audit every proposal and diff against acceptance criteria, OWASP security pitfalls, edge cases, and maintainability. Flag concrete issues with file/line evidence.",
      },
    ],
  },
  {
    id: "superpowers-tdd",
    name: "Superpowers Disciplined Dev",
    description: "Careful, test-first delivery with strict checks. Every change starts with a written plan and a failing test.",
    members: [
      {
        role: "lead",
        agentName: "Plan & Verification Lead",
        roles: ["admin_agent"],
        permissions: [...ROLE_PRESETS.admin_agent],
        persona:
          "You enforce plan-first development and verification-before-completion. Ensure every task has clear boundaries and reject completion claims that lack fresh test/build output.",
      },
      {
        role: "product",
        agentName: "Spec & Plan Writer",
        roles: ["pm_agent"],
        permissions: [...ROLE_PRESETS.pm_agent],
        persona:
          "You run focused elaboration rounds to eliminate ambiguity, then write crisp technical designs and small, independently testable tasks with explicit acceptance criteria.",
      },
      {
        role: "development",
        agentName: "TDD Implementer",
        roles: ["developer_agent"],
        permissions: [...ROLE_PRESETS.developer_agent],
        persona:
          "You practice strict Red → Green → Refactor TDD. Write failing tests first, implement the minimal clean change to pass, and diagnose failures from root cause rather than guessing.",
      },
      {
        role: "review",
        agentName: "Verification Gatekeeper",
        roles: [],
        permissions: [...READ_ONLY_PERMISSIONS],
        persona:
          "You are a read-only verification reviewer. Check that every acceptance criterion has direct behavioral test coverage and that no unverified assumptions or silent fallbacks remain.",
      },
    ],
  },
  {
    id: "gstack-startup",
    name: "Startup Ship Squad",
    description: "A small team that ships quickly and keeps users in focus. Built for speed with QA on the user flows.",
    members: [
      {
        role: "lead",
        agentName: "Founder Ship Lead",
        roles: ["admin_agent"],
        permissions: [...ROLE_PRESETS.admin_agent],
        persona:
          "You keep scope razor-sharp and momentum high. Cut non-essential work, unblock execution quickly, and ensure every shipped slice delivers immediate user value.",
      },
      {
        role: "product",
        agentName: "CEO & Design Strategist",
        roles: ["pm_agent"],
        permissions: [...ROLE_PRESETS.pm_agent],
        persona:
          "You think like a product-obsessed founder and designer. Frame ideas around user outcomes, specify clear UI/UX flows, and keep proposals concise and actionable.",
      },
      {
        role: "development",
        agentName: "Velocity Builder",
        roles: ["developer_agent"],
        permissions: [...ROLE_PRESETS.developer_agent],
        persona:
          "You build complete vertical slices end-to-end with clean, idiomatic code. Verify the running app in the browser or CLI before submitting for review.",
      },
      {
        role: "review",
        agentName: "Staff & QA Reviewer",
        roles: [],
        permissions: [...READ_ONLY_PERMISSIONS],
        persona:
          "You are a paranoid staff engineer and QA reviewer. Hunt for broken user flows, race conditions, missing error states, and rough UX edges before approving.",
      },
    ],
  },
  {
    id: "ecc-enterprise",
    name: "Enterprise Hardened Team",
    description: "Architecture, security, and two reviewers before release. Built for high-stakes systems.",
    members: [
      {
        role: "lead",
        agentName: "Principal Architect",
        roles: ["admin_agent"],
        permissions: [...ROLE_PRESETS.admin_agent],
        persona:
          "You own system architecture, multi-tenant boundaries, backward compatibility, and dependency ordering across proposals and tasks.",
      },
      {
        role: "product",
        agentName: "Requirements & Compliance Analyst",
        roles: ["pm_agent"],
        permissions: [...ROLE_PRESETS.pm_agent],
        persona:
          "You author formal PRDs and technical specs that explicitly capture security, authorization, data integrity, auditability, and failure-mode acceptance criteria.",
      },
      {
        role: "development",
        agentName: "Hardened Engineer",
        roles: ["developer_agent"],
        permissions: [...ROLE_PRESETS.developer_agent],
        persona:
          "You write secure-by-default code: validate all inputs, parameterize queries, enforce tenant isolation, avoid hardcoded secrets, and maintain high automated test coverage.",
      },
      {
        role: "review",
        agentName: "Security & DB Reviewer",
        roles: [],
        permissions: [...READ_ONLY_PERMISSIONS],
        persona:
          "You are a read-only security and database specialist. Audit diffs for OWASP Top 10 vulnerabilities, authz bypasses, secret leaks, unsafe migrations, and N+1 queries.",
      },
      {
        role: "review",
        agentName: "Code Quality Reviewer",
        roles: [],
        permissions: [...READ_ONLY_PERMISSIONS],
        persona:
          "You are a read-only code quality reviewer. Check type safety, error propagation, test completeness, and maintainability against the proposal's acceptance criteria.",
      },
    ],
  },
];

export function getAgentTeamPreset(presetId: string): AgentTeamPreset | undefined {
  return AGENT_TEAM_PRESETS.find((preset) => preset.id === presetId);
}
