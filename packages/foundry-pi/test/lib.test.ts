import { test, expect } from "bun:test";
import { existsSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import {
  WORKFLOW_CASES,
  WORKFLOW_PREFIXES,
  NON_TARGET_OUTER_NAMES,
  INVALID_NAMES,
  MALFORMED_INPUTS,
  invalidWorkflowNames,
} from "./workflow-cases.js";
import {
  forceSubagentCallAsync,
  isReviewerAgent,
  isWorkerAgent,
  WORKER_AGENT_NAMES,
  subagentTaskItems,
  sessionWorkflow,
  hasSessionMarker,
  extractRunIdFromToolResultEvent,
  resolveSpecMode,
  buildSessionBanner,
  parseMaxCodeReviewRounds,
  DEFAULT_MAX_CODE_REVIEW_ROUNDS,
  resolveFoundryBin,
  resolveFoundryConfigFromMcpJson,
  parseFoundryServerFromMcpJson,
  type FsLike,
  type ExecSync,
} from "../lib/lib.js";

// Shapes of the subagent tool-call inputs these tests build. The helpers under
// test take `unknown`; these only describe what the tests read back.
interface SubagentItem {
  agent: string;
  task: string;
}
interface SubagentCall {
  agent?: string;
  task?: string;
  async?: boolean;
  clarify?: boolean;
  tasks?: SubagentItem[];
  chain?: SubagentItem[];
}
type ParallelCall = SubagentCall & { tasks: SubagentItem[] };
type ChainCall = SubagentCall & { chain: SubagentItem[] };

// ─── isReviewerAgent ────────────────────────────────────────────────────────
test("isReviewerAgent: matches the three reviewer names", () => {
  expect(isReviewerAgent("foundry-proposal-reviewer")).toBe(true);
  expect(isReviewerAgent("foundry-task-reviewer")).toBe(true);
  expect(isReviewerAgent("foundry-code-reviewer")).toBe(true);
});

test("isReviewerAgent: rejects non-reviewers (workers, built-ins, partials)", () => {
  expect(isReviewerAgent("worker")).toBe(false);
  expect(isReviewerAgent("scout")).toBe(false);
  expect(isReviewerAgent("foundry-proposal")).toBe(false); // missing -reviewer suffix
  expect(isReviewerAgent("foundry-proposal-reviewer-x")).toBe(false);
  expect(isReviewerAgent("")).toBe(false);
});

// ─── isWorkerAgent (positive worker classification for session injection) ──
test("isWorkerAgent: canonical worker names are workers", () => {
  expect(isWorkerAgent("worker")).toBe(true);          // pi subagent example back-compat
  expect(isWorkerAgent("foundry-worker")).toBe(true);   // this package's implementer agent
});

test("isWorkerAgent: built-in read-only agents are NOT workers", () => {
  expect(isWorkerAgent("scout")).toBe(false);   // explore
  expect(isWorkerAgent("planner")).toBe(false); // plan
  expect(isWorkerAgent("reviewer")).toBe(false); // generic read-only reviewer
});

test("isWorkerAgent: the three Foundry reviewers are NOT workers", () => {
  expect(isWorkerAgent("foundry-proposal-reviewer")).toBe(false);
  expect(isWorkerAgent("foundry-task-reviewer")).toBe(false);
  expect(isWorkerAgent("foundry-code-reviewer")).toBe(false);
});

test("isWorkerAgent: arbitrary custom agent names are NOT workers (no false positives)", () => {
  expect(isWorkerAgent("frontend-dev")).toBe(false);
  expect(isWorkerAgent("researcher")).toBe(false);
  expect(isWorkerAgent("worker-2")).toBe(false);   // variant name, not canonical
  expect(isWorkerAgent("Worker")).toBe(false);      // case-sensitive
  expect(isWorkerAgent("")).toBe(false);
});

test("WORKER_AGENT_NAMES: the canonical allowlist", () => {
  expect([...WORKER_AGENT_NAMES]).toEqual(["worker", "foundry-worker"]);
});
// ─── subagentTaskItems (ephemeral subagent-model task enumeration) ──────────
test("subagentTaskItems: single mode yields one holder", () => {
  const input = { agent: "worker", task: "build the thing" };
  const items = subagentTaskItems(input);
  expect(items.map((i) => i.agent)).toEqual(["worker"]);
  expect(items[0].task).toBe("build the thing");
});

test("subagentTaskItems: parallel mode yields one holder per task", () => {
  const input = { tasks: [{ agent: "worker", task: "a" }, { agent: "scout", task: "b" }] };
  const items = subagentTaskItems(input);
  expect(items.map((i) => i.agent)).toEqual(["worker", "scout"]);
  expect(items.map((i) => i.task)).toEqual(["a", "b"]);
});

test("subagentTaskItems: chain mode yields one holder per step", () => {
  const input = { chain: [{ agent: "planner", task: "plan" }, { agent: "worker", task: "do {previous}" }] };
  const items = subagentTaskItems(input);
  expect(items.map((i) => i.agent)).toEqual(["planner", "worker"]);
});

test("subagentTaskItems: setTask mutates the ORIGINAL input in place (single)", () => {
  const input: SubagentCall = { agent: "worker", task: "orig" };
  subagentTaskItems(input)[0].setTask("orig + injected");
  expect(input.task).toBe("orig + injected");
});

test("subagentTaskItems: setTask mutates the ORIGINAL input in place (parallel)", () => {
  const input: ParallelCall = { tasks: [{ agent: "worker", task: "t0" }, { agent: "worker", task: "t1" }] };
  const items = subagentTaskItems(input);
  items[1].setTask("t1!");
  expect(input.tasks[1].task).toBe("t1!");
  expect(input.tasks[0].task).toBe("t0"); // untouched
});

test("subagentTaskItems: skips items with a missing/non-string agent or task", () => {
  expect(subagentTaskItems({ agent: "worker" }).length).toBe(0); // no task
  expect(subagentTaskItems({ task: "x" }).length).toBe(0); // no agent
  expect(subagentTaskItems({ agent: 5, task: "x" }).length).toBe(0); // non-string agent
  expect(subagentTaskItems({ tasks: [{ agent: "worker", task: "ok" }, { agent: "worker" }] }).map((i) => i.task)).toEqual(["ok"]);
});

test("subagentTaskItems: non-object / empty input yields no items", () => {
  expect(subagentTaskItems(undefined)).toEqual([]);
  expect(subagentTaskItems(null)).toEqual([]);
  expect(subagentTaskItems("nope")).toEqual([]);
  expect(subagentTaskItems({})).toEqual([]);
});

test("subagentTaskItems: tasks[] takes precedence over a stray top-level task", () => {
  // parallel invocation — the array is the source of truth, not any single-mode fields
  const items = subagentTaskItems({ tasks: [{ agent: "worker", task: "a" }], agent: "x", task: "y" });
  expect(items.map((i) => i.agent)).toEqual(["worker"]);
});

// ─── forceSubagentCallAsync: the pin is a CALL-level operation ───────────────
// `async` is a RUN-level parameter: only the top-level field decides the mode, so
// the pin must be written on the root object (an item-level async is read by none).
test("forceSubagentCallAsync: writes the run-level flag (single mode)", () => {
  const input: SubagentCall = { agent: "foundry-task-reviewer", task: "review it", async: false };
  expect(forceSubagentCallAsync(input)).toBe(true); // caller had asked for foreground
  expect(input.async).toBe(true);
});

test("forceSubagentCallAsync: pins the ROOT flag for parallel and chain, never item-level", () => {
  const parallel: ParallelCall = {
    async: false,
    tasks: [
      { agent: "foundry-task-reviewer", task: "a" },
      { agent: "foundry-code-reviewer", task: "b" },
    ],
  };
  forceSubagentCallAsync(parallel);
  expect(parallel.async).toBe(true); // the field the mode is derived from
  expect("async" in parallel.tasks[0]).toBe(false); // inert item-level write avoided

  const chain: ChainCall = { async: false, chain: [{ agent: "foundry-proposal-reviewer", task: "c" }] };
  forceSubagentCallAsync(chain);
  expect(chain.async).toBe(true);
  expect("async" in chain.chain[0]).toBe(false);
});

test("forceSubagentCallAsync: REMOVES a ROOT clarify (any defined value is rejected)", () => {
  // pi-subagents' public normalizer rejects a call whenever `clarify` is
  // DEFINED — `params.clarify !== undefined` in src/extension/public-execution.js
  // (0.70.0:91, same in 0.66.0) — false included, so `delete` is the only safe
  // rewrite. Assigned `false` the pin would turn a `clarify: true` call into a
  // hard pre-dispatch rejection.
  for (const clarify of [true, false]) {
    const input: SubagentCall = { agent: "foundry-task-reviewer", task: "review it", clarify };
    forceSubagentCallAsync(input);
    expect(input.async).toBe(true);
    expect("clarify" in input).toBe(false);
    expect(Object.keys(input)).not.toContain("clarify");
  }

  // Same for a composite call: the property is gone, not falsified.
  const composite: ParallelCall = { clarify: true, tasks: [{ agent: "foundry-task-reviewer", task: "review it" }] };
  forceSubagentCallAsync(composite);
  expect(composite.async).toBe(true);
  expect("clarify" in composite).toBe(false);
});

test("forceSubagentCallAsync: no gratuitous clarify key, and reports an override only when there was one", () => {
  const omitted: SubagentCall = { agent: "foundry-task-reviewer", task: "review it" };
  expect(forceSubagentCallAsync(omitted)).toBe(false); // nothing to override
  expect(omitted.async).toBe(true);
  expect("clarify" in omitted).toBe(false);

  const alreadyAsync: SubagentCall = { agent: "foundry-task-reviewer", task: "review it", async: true };
  expect(forceSubagentCallAsync(alreadyAsync)).toBe(false);
  expect(alreadyAsync.async).toBe(true);
});

test("forceSubagentCallAsync: non-object input is a no-op", () => {
  expect(forceSubagentCallAsync(undefined)).toBe(false);
  expect(forceSubagentCallAsync(null)).toBe(false);
  expect(forceSubagentCallAsync("nope")).toBe(false);
});

// ─── public-dispatch boundary: the pin is only worth anything if the rewritten
// call survives pi-subagents' public normalizer — the authoritative gate the
// subagent tool runs before dispatch. Runs where pi-subagents is installed
// (env override, ~/.pi/agent/npm, project node_modules); skipped elsewhere.
const upstreamNormalizerPath = [
  process.env.PI_SUBAGENTS_PUBLIC_EXECUTION,
  join(homedir(), ".pi/agent/npm/node_modules/pi-subagents/src/extension/public-execution.js"),
  join(process.cwd(), "node_modules/pi-subagents/src/extension/public-execution.js"),
].filter((p): p is string => typeof p === "string" && existsSync(p))[0];

test.skipIf(!upstreamNormalizerPath)(
  "public boundary: a pinned call passes pi-subagents' normalizePublicSubagentExecution",
  async () => {
    const { normalizePublicSubagentExecution } = await import(upstreamNormalizerPath as string);

    const calls: Array<[string, Record<string, unknown>]> = [
      ["reviewer, omitted async", { agent: "foundry-task-reviewer", task: "review it" }],
      ["reviewer, async:false", { agent: "foundry-task-reviewer", task: "review it", async: false }],
      ["worker, clarify:true", { agent: "foundry-worker", task: "impl", clarify: true }],
      ["worker, clarify:false", { agent: "foundry-worker", task: "impl", clarify: false }],
    ];

    for (const [name, call] of calls) {
      const input: Record<string, unknown> = { ...call };
      // Unpinned, a `clarify` call is rejected before launch — the failure mode
      // this test pins down. `false` is rejected exactly like `true`.
      if ("clarify" in call) {
        expect(normalizePublicSubagentExecution(input).ok, `${name}: unpinned`).toBe(false);
      }
      forceSubagentCallAsync(input);
      const normalized = normalizePublicSubagentExecution(input);
      expect(normalized.ok, `${name}: ${normalized.error ?? ""}`).toBe(true);
      expect(normalized.params.async, `${name}: stays on the background path`).toBe(true);
      expect("clarify" in normalized.params, `${name}: no clarify survives`).toBe(false);
    }
  },
);

test("isReviewerAgent: rejects near-miss names (versioned copies, prefixes, plurals)", () => {
  for (const name of ["foundry-task-reviewer-2", "my-foundry-task-reviewer", "foundry-task-reviewers", "reviewer", "foundry-worker", ""]) {
    expect(isReviewerAgent(name)).toBe(false);
  }
});

// ─── sessionWorkflow ─────────────────────────────────────────────────────────
test("sessionWorkflow: embeds the session UUID in every step", () => {
  const uuid = "11111111-2222-3333-4444-555555555555";
  const w = sessionWorkflow(uuid);
  // UUID appears in the header and in each of the 5 foundry_* tool calls
  const occurrences = (w.match(new RegExp(uuid, "g")) || []).length;
  expect(occurrences).toBe(5); // header + checkin + update + report + checkout (status uses it too = 5 total calls, but header is 1; count all)
  expect(w).toContain(`Session UUID: ${uuid}`);
  expect(w).toContain(`foundry_session_checkin_task({ sessionUuid: "${uuid}"`);
  expect(w).toContain(`foundry_update_task({ taskUuid: <task-uuid>, status: "in_progress", sessionUuid: "${uuid}"`);
  expect(w).toContain(`foundry_report_work({ taskUuid: <task-uuid>, report: \"...\", sessionUuid: "${uuid}"`);
  expect(w).toContain(`foundry_session_checkout_task({ sessionUuid: "${uuid}"`);
});

test("sessionWorkflow: tells the worker NOT to manage session lifecycle", () => {
  const w = sessionWorkflow("x");
  expect(w).toContain("Do NOT call foundry_create_session");
  expect(w).toContain("foundry_close_session");
});

test("sessionWorkflow: starts with a blank line so it separates cleanly from the task body", () => {
  expect(sessionWorkflow("u").startsWith("\n")).toBe(true);
});

// ─── resolveSpecMode ─────────────────────────────────────────────────────────
// The TS reimplementation of the canonical bash resolver
// (web/public/foundry-plugin/bin/resolve-spec-mode.sh). This mirrors that resolver's
// 13-case matrix test (bin/tests/test-spec-mode-resolution.sh) so the TS port
// stays contract-identical: explicit FOUNDRY_SPEC_MODE {lite, openspec, off,
// <invalid>} × OpenSpec {usable, missing-dir, missing-CLI, disabled} + unset.
// Only mode / foundryOpenspecActive / (specFail?) are asserted (as in the bash
// matrix); reason strings may differ across ports.
function fsWith(dirs: string[]): FsLike {
  return { existsSync: (p: string) => dirs.includes(p) };
}
function execOk(): ExecSync {
  return () => {}; // succeeds (CLI present)
}
function execMissing(): ExecSync {
  return () => {
    throw new Error("not found");
  }; // throws (CLI absent)
}

const CWD = "/proj";
const USABLE = { fs: fsWith([`${CWD}/openspec`]), exec: execOk() };
const NO_DIR = { fs: fsWith([]), exec: execOk() };
const NO_CLI = { fs: fsWith([`${CWD}/openspec`]), exec: execMissing() };

// run(label, inputs, fs, exec) → assert {specMode, foundryOpenspecActive, hasFail}
function rsm(specMode: string | undefined, env: { openspecMode?: string; enableOpenSpec?: string }, io: { fs: FsLike; exec: ExecSync }) {
  return resolveSpecMode({ specMode, projectRoot: CWD, ...env }, io.fs, io.exec);
}
function expectMode(r: ReturnType<typeof resolveSpecMode>, mode: string, active: boolean, hasFail: boolean) {
  expect(r.specMode).toBe(mode);
  expect(r.foundryOpenspecActive).toBe(active);
  expect(r.specFail !== "").toBe(hasFail);
}

// --- unset ---
test("resolveSpecMode: unset + usable → openspec", () => {
  expectMode(rsm(undefined, {}, USABLE), "openspec", true, false);
});
test("resolveSpecMode: unset + no openspec dir → lite", () => {
  expectMode(rsm(undefined, {}, NO_DIR), "lite", false, false);
});
test("resolveSpecMode: unset + dir but no CLI → lite", () => {
  expectMode(rsm(undefined, {}, NO_CLI), "lite", false, false);
});
test("resolveSpecMode: unset + disabled(FOUNDRY_OPENSPEC_MODE=off) → lite", () => {
  expectMode(rsm(undefined, { openspecMode: "off" }, USABLE), "lite", false, false);
});
test("resolveSpecMode: unset + disabled(enableOpenSpec toggle) → lite", () => {
  expectMode(rsm(undefined, { enableOpenSpec: "false" }, USABLE), "lite", false, false);
});

// --- explicit lite / off ---
test("resolveSpecMode: lite + usable → lite (never openspec-active)", () => {
  expectMode(rsm("lite", {}, USABLE), "lite", false, false);
});
test("resolveSpecMode: off + usable → off", () => {
  expectMode(rsm("off", {}, USABLE), "off", false, false);
});

// --- explicit openspec ---
test("resolveSpecMode: openspec + usable → openspec active", () => {
  expectMode(rsm("openspec", {}, USABLE), "openspec", true, false);
});
test("resolveSpecMode: openspec + no dir → FAIL (halt)", () => {
  const r = rsm("openspec", {}, NO_DIR);
  expectMode(r, "openspec", false, true);
  expect(r.specFail).toContain("not usable");
});
test("resolveSpecMode: openspec + no CLI → FAIL (halt)", () => {
  expectMode(rsm("openspec", {}, NO_CLI), "openspec", false, true);
});
test("resolveSpecMode: openspec + disabled → FAIL (config conflict)", () => {
  const r = rsm("openspec", { openspecMode: "off" }, USABLE);
  expectMode(r, "openspec", false, true);
  expect(r.specFail).toContain("config conflict");
});

// --- invalid value falls back to default resolution ---
test("resolveSpecMode: invalid + usable → openspec (default)", () => {
  expectMode(rsm("bogus", {}, USABLE), "openspec", true, false);
});
test("resolveSpecMode: invalid + no dir → lite (default)", () => {
  expectMode(rsm("bogus", {}, NO_DIR), "lite", false, false);
});

// enableOpenSpec toggle is checked before FOUNDRY_OPENSPEC_MODE (reason order).
test("resolveSpecMode: enableOpenSpec=false wins the disabled reason over FOUNDRY_OPENSPEC_MODE=off", () => {
  const r = rsm(undefined, { enableOpenSpec: "false", openspecMode: "off" }, USABLE);
  expect(r.specMode).toBe("lite");
  expect(r.openspecUsableReason).toContain("enableOpenSpec userConfig=false");
});

// CLI probe is skipped when disabled or dir-missing (short-circuit).
test("resolveSpecMode: CLI probe skipped when disabled or dir missing", () => {
  let calls = 0;
  const exec = (() => {
    calls++;
  }) as unknown as ExecSync;
  resolveSpecMode({ projectRoot: CWD, enableOpenSpec: "false" }, fsWith([`${CWD}/openspec`]), exec);
  expect(calls).toBe(0); // disabled → no probe
  resolveSpecMode({ projectRoot: CWD }, fsWith([]), exec);
  expect(calls).toBe(0); // dir missing → no probe
  resolveSpecMode({ projectRoot: CWD }, fsWith([`${CWD}/openspec`]), exec);
  expect(calls).toBe(1); // dir present → probe once
});

// ─── normalizeFoundryToolName + resolveFoundryToolName ────────────────────────
import { normalizeFoundryToolName, resolveFoundryToolName, NUDGE_TOOL_NAMES } from "../lib/lib.js";

test("normalizeFoundryToolName: native name passes through", () => {
  expect(normalizeFoundryToolName("foundry_submit_for_verify")).toBe("foundry_submit_for_verify");
});

test("normalizeFoundryToolName: strips one foundry_ server prefix for generic tools", () => {
  expect(normalizeFoundryToolName("foundry_foundry_get_task")).toBe("foundry_get_task");
});

test("generic Foundry tools normalize native, adapter and bare identities without reading input", () => {
  for (const operation of ["foundry_get_idea", "foundry_get_task", "foundry_checkin"]) {
    for (const name of [operation, `foundry_${operation}`, `mcp__foundry__${operation}`]) {
      expect(normalizeFoundryToolName(name)).toBe(operation);
      expect(resolveFoundryToolName({
        toolName: name,
        get input(): never { throw new Error("Generic normalization must not read arguments"); },
      })).toBe(operation);
      expect(NUDGE_TOOL_NAMES).not.toContain(operation);
    }
  }
});

test("generic native normalization rejects malformed values and unrelated namespaces", () => {
  for (const name of [null, undefined, 1, true, {}, [], Symbol("foundry_get_idea"),
    new String("foundry_get_idea"), "mcp__foundry__", "mcp__foundry__get_idea",
    "mcp__other__foundry_get_idea", "mcp__foundry.foundry_get_idea"]) {
    expect(normalizeFoundryToolName(name)).toBe(null);
  }
  expect(normalizeFoundryToolName("mcp__foundry__foundry_foundry_get_idea"))
    .toBe("foundry_foundry_get_idea");
});

test("normalizeFoundryToolName: returns null for non-foundry tools", () => {
  expect(normalizeFoundryToolName("bash")).toBe(null);
  expect(normalizeFoundryToolName("subagent")).toBe(null);
  expect(normalizeFoundryToolName("")).toBe(null);
  expect(normalizeFoundryToolName(undefined)).toBe(null);
});

test("resolveFoundryToolName: plain mcp does not unwrap event.input.tool", () => {
  expect(resolveFoundryToolName({ toolName: "mcp", input: { tool: "foundry_foundry_submit_for_verify" } }))
    .toBe(null);
});

test("resolveFoundryToolName: reads event.toolName", () => {
  expect(resolveFoundryToolName({ toolName: "foundry_foundry_submit_for_verify" })).toBe("foundry_submit_for_verify");
  expect(resolveFoundryToolName({ toolName: "foundry_submit_for_verify" })).toBe("foundry_submit_for_verify");
});

test("resolveFoundryToolName: non-foundry tool returns null", () => {
  expect(resolveFoundryToolName({ toolName: "bash" })).toBe(null);
  expect(resolveFoundryToolName({ toolName: "mcp", input: { tool: "bash" } })).toBe(null);
});

test("NUDGE_TOOL_NAMES: the three reviewer-trigger tools", () => {
  expect([...NUDGE_TOOL_NAMES]).toEqual([
    "foundry_pm_submit_proposal",
    "foundry_submit_for_verify",
    "foundry_admin_verify_task",
  ]);
});

for (const [operation] of WORKFLOW_CASES) {
  for (const prefix of WORKFLOW_PREFIXES) {
    const name = prefix + operation;
    test(`workflow normalization: exact suffix ${name}`, () => {
      expect(normalizeFoundryToolName(name)).toBe(operation);
      // Outer names determine the operation regardless of arguments.
      expect(resolveFoundryToolName({ toolName: name, input: { tool: "bash" } })).toBe(operation);
    });
  }

  test(`workflow normalization: rejects trailing text and near misses for ${operation}`, () => {
    for (const name of invalidWorkflowNames(operation)) {
      // Generic normalization may return non-target Foundry names; they must
      // never become one of the allowed workflow operations.
      expect(NUDGE_TOOL_NAMES).not.toContain(normalizeFoundryToolName(name));
      expect(NUDGE_TOOL_NAMES).not.toContain(
        resolveFoundryToolName({ toolName: name, input: { tool: operation } }),
      );
    }
  });

  test(`workflow resolution: ${operation} ignores conflicting and malformed arguments`, () => {
    const inputs = [
      ...MALFORMED_INPUTS,
      { tool: "bash" },
      ...WORKFLOW_CASES.map(([tool]) => ({ tool })),
    ];
    for (const prefix of WORKFLOW_PREFIXES) {
      for (const input of inputs) {
        expect(resolveFoundryToolName({ toolName: prefix + operation, input })).toBe(operation);
      }
    }
  });
}

test("workflow normalization: malformed and unrelated names never identify a workflow", () => {
  for (const name of INVALID_NAMES) {
    expect(NUDGE_TOOL_NAMES).not.toContain(normalizeFoundryToolName(name));
    for (const [operation] of WORKFLOW_CASES) {
      expect(NUDGE_TOOL_NAMES).not.toContain(
        resolveFoundryToolName({ toolName: name, input: { tool: operation } }),
      );
    }
  }
  expect(resolveFoundryToolName({})).toBe(null);
});

test("workflow normalization: generic behavior for non-target tools is preserved", () => {
  for (const [name, expected] of [
    ["foundry_checkin", "foundry_checkin"],
    ["foundry_foundry_checkin", "foundry_checkin"],
    ["foundry_foundry_foundry_get_task", "foundry_foundry_get_task"],
    ["foundry__", "foundry__"],
    ["foundry_get_task\n", "foundry_get_task\n"],
    ["mcp__foundry__foundry_get_task", "foundry_get_task"],
    ["custom.namespace.foundry_get_task", null],
    ["xfoundry_checkin", null],
  ]) {
    expect(normalizeFoundryToolName(name)).toBe(expected);
    expect(resolveFoundryToolName({ toolName: name, input: { tool: "foundry_submit_for_verify" } })).toBe(expected);
  }
});

test("workflow resolution: non-target outer names ignore malformed arguments", () => {
  for (const toolName of NON_TARGET_OUTER_NAMES) {
    for (const input of MALFORMED_INPUTS) {
      expect(NUDGE_TOOL_NAMES).not.toContain(resolveFoundryToolName({ toolName, input }));
    }
  }
});

test("workflow resolution: wrappers and unrelated outer tools ignore target arguments", () => {
  for (const toolName of NON_TARGET_OUTER_NAMES) {
    for (const [operation] of WORKFLOW_CASES) {
      expect(NUDGE_TOOL_NAMES).not.toContain(
        resolveFoundryToolName({ toolName, input: { tool: operation } }),
      );
    }
  }
});

test("workflow resolution: input getters are never read", () => {
  let inputReads = 0;
  const cases: [unknown, string | null][] = [
    ...WORKFLOW_CASES.flatMap(([operation]) =>
      WORKFLOW_PREFIXES.map((prefix): [string, string] => [prefix + operation, operation]),
    ),
    ...NON_TARGET_OUTER_NAMES.map((name): [unknown, string | null] => [
      name,
      name === "foundry_get_task" ? name : null,
    ]),
  ];
  for (const [toolName, expected] of cases) {
    expect(resolveFoundryToolName({
      toolName,
      get input(): never {
        inputReads++;
        throw new Error("workflow recognition must not read input");
      },
    })).toBe(expected);
  }
  expect(inputReads).toBe(0);
});

// ─── buildSessionBanner (user-visible startup banner) ───────────────────────
// Mirrors the Claude plugin's SessionStart `systemMessage`: a one-line toast
// with the connection + resolved spec-mode status.
const URL = "http://localhost:8637";

// Build a SpecModeResult for the banner tests without touching the resolver.
function spec(overrides: Partial<ReturnType<typeof resolveSpecMode>>): ReturnType<typeof resolveSpecMode> {
  return {
    specMode: "off",
    specReason: "",
    specFail: "",
    openspecUsable: false,
    openspecUsableReason: "",
    openspecHint: "",
    foundryOpenspecActive: false,
    ...overrides,
  };
}

test("buildSessionBanner: not configured → warning, no URL surfaced", () => {
  const r = buildSessionBanner({
    configured: false,
    connected: false,
    foundryUrl: "",
    spec: spec({}),
  });
  expect(r.level).toBe("warning");
  expect(r.message).toContain("not configured");
  expect(r.message).toContain("FOUNDRY_URL");
  expect(r.message).toContain("FOUNDRY_API_KEY");
});

test("buildSessionBanner: connection failed → error with the URL", () => {
  const r = buildSessionBanner({
    configured: true,
    connected: false,
    foundryUrl: URL,
    spec: spec({}),
  });
  expect(r.level).toBe("error");
  expect(r.message).toContain("connection failed");
  expect(r.message).toContain(URL);
});

test("buildSessionBanner: connected + openspec → info, (spec: OpenSpec)", () => {
  const r = buildSessionBanner({
    configured: true,
    connected: true,
    foundryUrl: URL,
    spec: spec({ specMode: "openspec", foundryOpenspecActive: true, openspecUsable: true }),
  });
  expect(r.level).toBe("info");
  expect(r.message).toContain("connected at " + URL);
  expect(r.message).toContain("(spec: OpenSpec)");
});

test("buildSessionBanner: connected + lite → info, (spec: spec-lite)", () => {
  const r = buildSessionBanner({
    configured: true,
    connected: true,
    foundryUrl: URL,
    spec: spec({ specMode: "lite" }),
  });
  expect(r.level).toBe("info");
  expect(r.message).toContain("(spec: spec-lite)");
  // spec-lite is a first-class fallback — it must NOT nag to enable openspec.
  expect(r.message).not.toContain("enable openspec");
});

test("buildSessionBanner: connected + off → info, (spec: off — free-form)", () => {
  const r = buildSessionBanner({
    configured: true,
    connected: true,
    foundryUrl: URL,
    spec: spec({ specMode: "off" }),
  });
  expect(r.level).toBe("info");
  expect(r.message).toContain("(spec: off");
});

test("buildSessionBanner: connected + explicit openspec unusable (specFail) → warning", () => {
  const r = buildSessionBanner({
    configured: true,
    connected: true,
    foundryUrl: URL,
    spec: spec({
      specMode: "openspec",
      specFail: "OpenSpec not usable (no openspec/ directory at /proj/openspec)",
      openspecUsableReason: "no openspec/ directory at /proj/openspec",
    }),
  });
  expect(r.level).toBe("warning");
  expect(r.message).toContain("unusable");
});

test("buildSessionBanner: not-configured wins over connection-failed (configured checked first)", () => {
  // When env vars are missing we never attempt a checkin, so the banner must be
  // the "not configured" warning, not a connection-failed error.
  const r = buildSessionBanner({
    configured: false,
    connected: true, // hypothetical: even if we pretend connected
    foundryUrl: "",
    spec: spec({}),
  });
  expect(r.level).toBe("warning");
  expect(r.message).toContain("not configured");
});

// ─── parseMaxCodeReviewRounds ─────────────────────────────────────────────
// Mirrors the Claude plugin's `maxCodeReviewRounds` userConfig (default 3,
// 0 = unlimited). Env: FOUNDRY_MAX_CODE_REVIEW_ROUNDS.
test("parseMaxCodeReviewRounds: undefined / empty → default (3)", () => {
  expect(parseMaxCodeReviewRounds(undefined)).toBe(DEFAULT_MAX_CODE_REVIEW_ROUNDS);
  expect(parseMaxCodeReviewRounds("")).toBe(3);
  expect(DEFAULT_MAX_CODE_REVIEW_ROUNDS).toBe(3);
});

test("parseMaxCodeReviewRounds: valid integers pass through", () => {
  expect(parseMaxCodeReviewRounds("0")).toBe(0);   // unlimited
  expect(parseMaxCodeReviewRounds("1")).toBe(1);
  expect(parseMaxCodeReviewRounds("3")).toBe(3);   // default
  expect(parseMaxCodeReviewRounds("5")).toBe(5);
  expect(parseMaxCodeReviewRounds("12")).toBe(12);
});

test("parseMaxCodeReviewRounds: 0 means unlimited", () => {
  expect(parseMaxCodeReviewRounds("0")).toBe(0);
});

test("parseMaxCodeReviewRounds: negative → default", () => {
  expect(parseMaxCodeReviewRounds("-1")).toBe(3);
  expect(parseMaxCodeReviewRounds("-5")).toBe(3);
});

test("parseMaxCodeReviewRounds: non-integer → default (no silent floor)", () => {
  expect(parseMaxCodeReviewRounds("3.5")).toBe(3);
  expect(parseMaxCodeReviewRounds("3abc")).toBe(3);
  expect(parseMaxCodeReviewRounds("abc")).toBe(3);
  expect(parseMaxCodeReviewRounds(" ")).toBe(3);
});

// ─── resolveFoundryBin (bundled wrapper resolution) ────────────────────────
// For local-path installs (pi install ./packages/foundry-pi) the bin is not on PATH and
// not under ~/.pi/agent/npm; the extension resolves it relative to its own dir.
function fsWithFiles(files: string[]): FsLike {
  return { existsSync: (p: string) => files.includes(p) };
}

test("resolveFoundryBin: finds the wrapper one level up from extensions/", () => {
  const url = "file:///pkg/extensions/foundry.ts";
  const fs = fsWithFiles(["/pkg/bin/foundry-mcp-call.sh"]);
  expect(resolveFoundryBin(url, fs)).toBe("/pkg/bin/foundry-mcp-call.sh");
});

test("resolveFoundryBin: finds the wrapper two levels up (dist/extensions)", () => {
  const url = "file:///pkg/dist/extensions/foundry.js";
  const fs = fsWithFiles(["/pkg/bin/foundry-mcp-call.sh"]);
  expect(resolveFoundryBin(url, fs)).toBe("/pkg/bin/foundry-mcp-call.sh");
});

test("resolveFoundryBin: accepts a plain path (not a file: URL)", () => {
  const url = "/pkg/extensions/foundry.ts";
  const fs = fsWithFiles(["/pkg/bin/foundry-mcp-call.sh"]);
  expect(resolveFoundryBin(url, fs)).toBe("/pkg/bin/foundry-mcp-call.sh");
});

test("resolveFoundryBin: returns empty string when the wrapper is not found", () => {
  const url = "file:///pkg/extensions/foundry.ts";
  expect(resolveFoundryBin(url, fsWithFiles([]))).toBe("");
});

test("resolveFoundryBin: empty / invalid URL → empty string (no throw)", () => {
  expect(resolveFoundryBin("", fsWithFiles([]))).toBe("");
  expect(resolveFoundryBin("not-a-url", fsWithFiles([]))).toBe("");
});

test("resolveFoundryBin: stops walking up at the filesystem root", () => {
  // Even with 6 levels of walk-up, never loops forever; returns "" if absent.
  const url = "file:///a/b/c/d/extensions/foundry.ts";
  expect(resolveFoundryBin(url, fsWithFiles([]))).toBe("");
});

// ─── parseFoundryServerFromMcpJson + resolveFoundryConfigFromMcpJson ─────────
// .mcp.json fallback: when FOUNDRY_URL / FOUNDRY_API_KEY env are unset, both the
// extension and foundry-mcp-call.sh read the foundry server entry out of the
// .mcp.json that pi-mcp-adapter auto-discovers — one config source, both paths.
test("parseFoundryServerFromMcpJson: reads url + Bearer from the standard shape", () => {
  const raw = JSON.stringify({
    mcpServers: {
      foundry: {
        type: "http",
        url: "http://localhost:8637/api/mcp",
        headers: { Authorization: "Bearer fnd_abc123" },
      },
    },
  });
  const r = parseFoundryServerFromMcpJson(raw);
  expect(r).toEqual({ url: "http://localhost:8637/api/mcp", apiKey: "fnd_abc123" });
});

test("parseFoundryServerFromMcpJson: accepts a bare fnd_ token (no Bearer prefix)", () => {
  const r = parseFoundryServerFromMcpJson(JSON.stringify({
    mcpServers: { foundry: { url: "https://x/api/mcp", headers: { Authorization: "fnd_abc" } } },
  }));
  expect(r).toEqual({ url: "https://x/api/mcp", apiKey: "fnd_abc" });
});

test("parseFoundryServerFromMcpJson: returns empty when no foundry server", () => {
  expect(parseFoundryServerFromMcpJson('{"mcpServers":{"other":{}}}')).toEqual({ url: "", apiKey: "" });
});

test("parseFoundryServerFromMcpJson: returns empty on invalid JSON", () => {
  expect(parseFoundryServerFromMcpJson("not json")).toEqual({ url: "", apiKey: "" });
  expect(parseFoundryServerFromMcpJson("")).toEqual({ url: "", apiKey: "" });
});

test("resolveFoundryConfigFromMcpJson: searches candidate paths in order", () => {
  const files = {
    "/proj/.mcp.json": JSON.stringify({
      mcpServers: { foundry: { url: "http://proj/api/mcp", headers: { Authorization: "Bearer fnd_proj" } } },
    }),
    "/home/.pi/agent/mcp.json": JSON.stringify({
      mcpServers: { foundry: { url: "http://home/api/mcp", headers: { Authorization: "Bearer fnd_home" } } },
    }),
  };
  const fs = { existsSync: (p: string) => p in files };
  const readFile = (p: string) => files[p as keyof typeof files];
  // project-root wins
  expect(resolveFoundryConfigFromMcpJson(["/proj/.mcp.json", "/home/.pi/agent/mcp.json"], fs, readFile))
    .toEqual({ url: "http://proj/api/mcp", apiKey: "fnd_proj" });
  // falls through to global when project file absent
  expect(resolveFoundryConfigFromMcpJson(["/missing/.mcp.json", "/home/.pi/agent/mcp.json"], fs, readFile))
    .toEqual({ url: "http://home/api/mcp", apiKey: "fnd_home" });
});

test("resolveFoundryConfigFromMcpJson: empty when no candidate has a foundry entry", () => {
  const files = { "/x/.mcp.json": '{"mcpServers":{"other":{}}}' };
  const fs = { existsSync: (p: string) => p in files };
  const readFile = (p: string) => files[p as keyof typeof files];
  expect(resolveFoundryConfigFromMcpJson(["/x/.mcp.json"], fs, readFile)).toEqual({ url: "", apiKey: "" });
});

// ─── resolveFoundryConfigFromMcpJson: partial-candidate regression (#457 review P1) ─
// A PARTIAL project .mcp.json (only url, no Authorization) must NOT shadow a
// COMPLETE global ~/.pi/agent/mcp.json. The search must skip the partial
// candidate and fall through to the complete one.
test("resolveFoundryConfigFromMcpJson: partial project (url only) skipped → complete global wins", () => {
  const files = {
    "/proj/.mcp.json": JSON.stringify({
      // partial: url present, no headers → apiKey ""
      mcpServers: { foundry: { url: "http://proj/api/mcp" } },
    }),
    "/home/.pi/agent/mcp.json": JSON.stringify({
      mcpServers: { foundry: { url: "http://home/api/mcp", headers: { Authorization: "Bearer fnd_home" } } },
    }),
  };
  const fs = { existsSync: (p: string) => p in files };
  const readFile = (p: string) => files[p as keyof typeof files];
  // The partial project candidate must be skipped; the complete global wins.
  expect(resolveFoundryConfigFromMcpJson(["/proj/.mcp.json", "/home/.pi/agent/mcp.json"], fs, readFile))
    .toEqual({ url: "http://home/api/mcp", apiKey: "fnd_home" });
});

test("resolveFoundryConfigFromMcpJson: partial global (apiKey only) skipped → earlier complete wins", () => {
  // Symmetric: a candidate with only an Authorization but no url is also partial.
  const files = {
    "/proj/.mcp.json": JSON.stringify({
      mcpServers: { foundry: { headers: { Authorization: "fnd_onlykey" } } },
    }),
    "/home/.pi/agent/mcp.json": JSON.stringify({
      mcpServers: { foundry: { url: "http://home/api/mcp", headers: { Authorization: "Bearer fnd_home" } } },
    }),
  };
  const fs = { existsSync: (p: string) => p in files };
  const readFile = (p: string) => files[p as keyof typeof files];
  expect(resolveFoundryConfigFromMcpJson(["/proj/.mcp.json", "/home/.pi/agent/mcp.json"], fs, readFile))
    .toEqual({ url: "http://home/api/mcp", apiKey: "fnd_home" });
});

test("resolveFoundryConfigFromMcpJson: all candidates partial → empty (no complete config)", () => {
  // If NO candidate is complete, return empty so the extension reports
  // "not configured" rather than half-configuring with a partial result.
  const files = {
    "/proj/.mcp.json": JSON.stringify({ mcpServers: { foundry: { url: "http://proj/api/mcp" } } }),
    "/home/.pi/agent/mcp.json": JSON.stringify({ mcpServers: { foundry: { headers: { Authorization: "Bearer fnd_home" } } } }),
  };
  const fs = { existsSync: (p: string) => p in files };
  const readFile = (p: string) => files[p as keyof typeof files];
  expect(resolveFoundryConfigFromMcpJson(["/proj/.mcp.json", "/home/.pi/agent/mcp.json"], fs, readFile))
    .toEqual({ url: "", apiKey: "" });
});

// ─── hasSessionMarker / extractRunIdFromToolResultEvent ──────────────

test("hasSessionMarker: matches injected block header at line start only", () => {
  expect(hasSessionMarker("do work\n--- Foundry session (auto-injected by the foundry-pi extension) ---\nSession UUID: x")).toBe(true);
  expect(hasSessionMarker("--- Foundry session (managed by main agent) ---")).toBe(true);
  expect(hasSessionMarker("plain implementation task, no foundry")).toBe(false);
  // prose that merely mentions the phrase must NOT suppress injection
  expect(hasSessionMarker("this task is about the Foundry session lifecycle")).toBe(false);
  // a hyphenated continuation is not a header
  expect(hasSessionMarker("--- Foundry session-notes for the team")).toBe(false);
  expect(hasSessionMarker("")).toBe(false);
});

test("extractRunIdFromToolResultEvent: asyncId/runId trusted from details only", () => {
  expect(extractRunIdFromToolResultEvent({ details: { asyncId: "run-1" } })).toBe("run-1");
  expect(extractRunIdFromToolResultEvent({ details: { runId: "run-2" } })).toBe("run-2");
});

test("extractRunIdFromToolResultEvent: generic id/prefix and content are NOT trusted", () => {
  expect(extractRunIdFromToolResultEvent({ details: { id: "job-1" } })).toBe(null);
  expect(extractRunIdFromToolResultEvent({ details: { prefix: "abc" } })).toBe(null);
  // worker output (even JSON) must never misclassify a blocking run as async
  expect(extractRunIdFromToolResultEvent({ details: {}, content: [{ text: JSON.stringify({ asyncId: "run-x", results: [] }) }] })).toBe(null);
  expect(extractRunIdFromToolResultEvent({ details: undefined })).toBe(null);
});
