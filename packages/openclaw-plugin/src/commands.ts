import type { FoundryMcpClient } from "./mcp-client.js";
import { resolveSpecModeFromEnv, type SpecModeResult } from "./spec-mode.js";

// ===== Response types from Foundry MCP tools =====
//
// These mirror the CURRENT (Foundry 0.17.0+) tool output shapes:
//   - foundry_checkin           → { checkinTime, agent, activeProjects, guidance, notifications }
//   - foundry_get_my_assignments → { ideaTracker, taskTracker }
// foundry_checkin returns a per-project `activeProjects` distribution (name +
// activeIdeaCount, NOT a per-idea list); the full per-idea `ideaTracker` lives
// only in foundry_get_my_assignments. Both trackers are Records keyed by project
// UUID. Every field is read defensively (optional chaining) so a missing/renamed
// field degrades to "0"/"none" rather than throwing.

interface IdeaTrackerEntry {
  uuid: string;
  title: string;
  status: string;
  proposals?: number;
  tasks?: number;
}

interface TaskTrackerEntry {
  uuid: string;
  title: string;
  status: string;
  priority: string;
  ac?: { passed?: number; total?: number };
}

interface IdeaTrackerProject {
  name: string;
  ideas?: IdeaTrackerEntry[];
}

interface TaskTrackerProject {
  name: string;
  tasks?: TaskTrackerEntry[];
}

interface CheckinActiveProject {
  name?: string;
  activeIdeaCount?: number;
}

interface CheckinResponse {
  checkinTime?: string;
  agent?: {
    uuid?: string;
    name?: string;
    persona?: string | null;
  };
  activeProjects?: Record<string, CheckinActiveProject>;
  notifications?: {
    unread?: number;
  };
}

interface AssignmentsResponse {
  ideaTracker?: Record<string, IdeaTrackerProject>;
  taskTracker?: Record<string, TaskTrackerProject>;
}

// ===== Skill catalog =====
//
// All 11 skills bundled with the Foundry OpenClaw plugin
// (packages/openclaw-plugin/skills/*/SKILL.md). The `name` here matches each
// skill's SKILL.md frontmatter `name`, which is exactly the slash command
// OpenClaw exposes (see invocation hint below).

const PLUGIN_SKILLS = [
  { name: "foundry", description: "Platform overview, common tools, setup, and workflow routing" },
  { name: "idea", description: "Claim ideas, run elaboration rounds, prepare for proposal" },
  { name: "brainstorm", description: "Optional divergent-then-convergent dialogue for fuzzy ideas" },
  { name: "proposal", description: "Create proposals with document & task drafts, manage the dependency DAG" },
  { name: "develop", description: "Claim tasks, report work, manage sessions, run wave-based execution" },
  { name: "quick-dev", description: "Skip Idea→Proposal — create tasks directly, execute, verify" },
  { name: "review", description: "Approve/reject proposals, verify tasks, project governance" },
  { name: "yolo", description: "Full-auto AI-DLC pipeline — from prompt to done" },
  { name: "openspec-aware", description: "OpenSpec-mode authoring for PM workflows (the default when openspec/ + CLI present)" },
  { name: "spec-lite", description: "Foundry-native lightweight local specs (.foundry/specs/<slug>/) — the fallback when OpenSpec isn't usable" },
  { name: "foundry-cli", description: "Install, configure agents (foundry agents add|remove|list), env vars, and foundry mcp operations" },
] as const;

// ===== Formatting helpers =====

// OpenClaw invokes a skill via a BARE slash command of its SKILL.md `name`
// (verified against OpenClaw 2026.5.30 docs/tools/skills.md: "the skill's
// visible name, slash command ... come from SKILL.md frontmatter name ... a
// nested skill with name: research is still invoked as /research"). OpenClaw
// does NOT use Claude Code's `/foundry:<skill>` namespace form.
function skillInvocation(name: string): string {
  return `/${name}`;
}

function formatSkillsList(): string {
  const nameWidth = Math.max(...PLUGIN_SKILLS.map((s) => skillInvocation(s.name).length));
  const lines = PLUGIN_SKILLS.map(
    (s) => `  ${skillInvocation(s.name).padEnd(nameWidth)}  ${s.description}`
  );
  return [
    `Foundry skills (${PLUGIN_SKILLS.length}):`,
    ...lines,
    "",
    "Invoke a skill with its slash command, e.g. /develop or /idea.",
  ].join("\n");
}

// Spec-mode lines for the status block. Since OpenClaw has no SessionStart hook
// to precompute the mode, `/foundry` is the resolver's real runtime caller and the
// user-visible surface: it prints `FOUNDRY_SPEC_MODE=<mode> (<reason>)`, the
// `FOUNDRY_OPENSPEC_ACTIVE=1` line only for a usable OpenSpec, and a halt warning
// when an explicit `=openspec` cannot be honored. The stage skills resolve the
// SAME contract inline (see src/spec-mode.ts — the single source of truth).
function specModeLines(spec: SpecModeResult): string[] {
  const lines = [`FOUNDRY_SPEC_MODE=${spec.specMode} (${spec.specReason})`];
  if (spec.foundryOpenspecActive) {
    lines.push(`FOUNDRY_OPENSPEC_ACTIVE=1 (${spec.openspecUsableReason})`);
  }
  if (spec.specFail) {
    lines.push(`WARNING: spec-mode halt — ${spec.specFail}`);
  }
  return lines;
}

function formatStatus(
  checkin: CheckinResponse,
  connectionStatus: string,
  spec: SpecModeResult,
): string {
  const projects = Object.values(checkin?.activeProjects ?? {});
  const activeIdeaTotal = projects.reduce(
    (total, p) => total + (p.activeIdeaCount ?? 0),
    0
  );
  const lines: string[] = [
    `Connection: ${connectionStatus}`,
    `Agent: ${checkin?.agent?.name ?? "unknown"}`,
    `Active projects: ${projects.length} (${activeIdeaTotal} active idea(s))`,
    ...projects.map((p) => `  - ${p.name ?? "(unnamed)"}: ${p.activeIdeaCount ?? 0}`),
    `Notifications: ${checkin?.notifications?.unread ?? 0} unread`,
    ...specModeLines(spec),
    `Skills: ${PLUGIN_SKILLS.map((s) => s.name).join(", ")}`,
  ];
  return lines.join("\n");
}

// Detailed spec-mode view for `/foundry spec` — the mode + reason, the openspec
// usability breakdown, and the install hint when OpenSpec is merely missing.
function formatSpec(spec: SpecModeResult): string {
  const lines = [
    "Spec mode (resolved inline — OpenClaw has no SessionStart hook):",
    ...specModeLines(spec).map((l) => `  ${l}`),
    `  OpenSpec usable: ${spec.openspecUsable ? "yes" : "no"} (${spec.openspecUsableReason})`,
  ];
  if (spec.openspecHint) {
    lines.push(`  Enable OpenSpec: ${spec.openspecHint}`);
  }
  return lines.join("\n");
}

function formatTaskList(taskTracker: Record<string, TaskTrackerProject> | undefined): string {
  const lines: string[] = [];
  let total = 0;
  for (const project of Object.values(taskTracker ?? {})) {
    for (const t of project.tasks ?? []) {
      total += 1;
      const ac =
        t.ac && typeof t.ac.total === "number" && t.ac.total > 0
          ? ` (AC ${t.ac.passed ?? 0}/${t.ac.total})`
          : "";
      lines.push(`[${t.status}] [${t.priority}] ${t.title}  (${project.name})${ac}`);
    }
  }
  if (total === 0) {
    return "No assigned tasks.";
  }
  return `Assigned tasks (${total}):\n${lines.join("\n")}`;
}

function formatIdeaList(ideaTracker: Record<string, IdeaTrackerProject> | undefined): string {
  const lines: string[] = [];
  let total = 0;
  for (const project of Object.values(ideaTracker ?? {})) {
    for (const i of project.ideas ?? []) {
      total += 1;
      lines.push(`[${i.status}] ${i.title}  (${project.name})`);
    }
  }
  if (total === 0) {
    return "No assigned ideas.";
  }
  return `Assigned ideas (${total}):\n${lines.join("\n")}`;
}

const HELP_TEXT = [
  "Foundry commands:",
  "  /foundry           Show connection status and summary",
  "  /foundry status    Same as above",
  "  /foundry spec      Show the resolved spec mode (OpenSpec / spec-lite / off)",
  "  /foundry tasks     List assigned tasks",
  "  /foundry ideas     List assigned ideas",
  "  /foundry skills    List available Foundry skills",
].join("\n");

function errorText(prefix: string, err: unknown): string {
  const detail = err instanceof Error ? err.message : String(err);
  return `${prefix}: ${detail}`;
}

// ===== Registration =====

// Default spec-mode resolver: wires the real env + cwd. Injectable so the
// command test can pass a deterministic result without touching the disk/PATH.
function defaultResolveSpec(): SpecModeResult {
  return resolveSpecModeFromEnv(process.env, process.cwd());
}

export function registerFoundryCommands(
  api: { registerCommand: (command: unknown) => void },
  mcpClient: FoundryMcpClient,
  getStatus: () => string,
  resolveSpec: () => SpecModeResult = defaultResolveSpec,
): void {
  api.registerCommand({
    name: "foundry",
    description: "Foundry plugin commands: status, spec, tasks, ideas, skills",
    acceptsArgs: true,
    async handler(ctx: { args?: string }) {
      const sub = (ctx.args ?? "").trim().toLowerCase();

      // /foundry or /foundry status — connection + checkin + spec-mode summary.
      if (!sub || sub === "status") {
        try {
          const checkin = (await mcpClient.callTool("foundry_checkin", {})) as CheckinResponse;
          return { text: formatStatus(checkin, getStatus(), resolveSpec()) };
        } catch (err) {
          return { text: errorText("Failed to check in", err), isError: true };
        }
      }

      // /foundry spec — the resolved spec mode (the resolver's user-visible surface).
      if (sub === "spec") {
        return { text: formatSpec(resolveSpec()) };
      }

      // /foundry tasks — assigned tasks via foundry_get_my_assignments.
      if (sub === "tasks") {
        try {
          const data = (await mcpClient.callTool(
            "foundry_get_my_assignments",
            {}
          )) as AssignmentsResponse;
          return { text: formatTaskList(data?.taskTracker) };
        } catch (err) {
          return { text: errorText("Failed to fetch tasks", err), isError: true };
        }
      }

      // /foundry ideas — assigned ideas via foundry_get_my_assignments.
      if (sub === "ideas") {
        try {
          const data = (await mcpClient.callTool(
            "foundry_get_my_assignments",
            {}
          )) as AssignmentsResponse;
          return { text: formatIdeaList(data?.ideaTracker) };
        } catch (err) {
          return { text: errorText("Failed to fetch ideas", err), isError: true };
        }
      }

      // /foundry skills — static catalog of all 9 bundled skills.
      if (sub === "skills") {
        return { text: formatSkillsList() };
      }

      // Unknown subcommand → help.
      return { text: HELP_TEXT };
    },
  });
}
