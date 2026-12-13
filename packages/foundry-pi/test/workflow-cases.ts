// Shared input matrix for offline helper and real extension-factory tests.
// Expected operations and reviewers are explicit, independent of runtime maps.
export const WORKFLOW_CASES = [
  ["foundry_pm_submit_proposal", "foundry-proposal-reviewer", "FOUNDRY_ENABLE_PROPOSAL_REVIEWER"],
  ["foundry_submit_for_verify", "foundry-task-reviewer", "FOUNDRY_ENABLE_TASK_REVIEWER"],
  ["foundry_admin_verify_task", "foundry-code-reviewer", "FOUNDRY_ENABLE_CODE_REVIEWER"],
] as const;

export const WORKFLOW_PREFIXES = [
  "",
  "foundry_",
  "mcp__foundry__",
  "mcp__foundry.",
  "foundry__",
  "custom.namespace.",
  "x",
  "custom.gateway.",
  "mcp",
  "mcp__foundry",
] as const;

export const NON_TARGET_OUTER_NAMES = [
  "mcp",
  "mcp__foundry",
  "bash",
  "mcpScript",
  "mcp__other",
  "custom.mcp",
  "foundry_get_task",
  "",
  null,
  42,
] as const;

export const INVALID_NAMES: unknown[] = [
  "",
  undefined,
  null,
  0,
  42,
  true,
  false,
  {},
  [],
  ["foundry_submit_for_verify"],
  new String("foundry_submit_for_verify"),
  { toString: () => "foundry_submit_for_verify" },
  Symbol("foundry_submit_for_verify"),
  "foundry_checkin",
  "foundry_get_task",
  "foundry_foundry_get_task",
  "mcp__foundry__foundry_checkin",
  "bash",
  "constructor",
  "toString",
];

export function invalidWorkflowNames(operation: string): string[] {
  return WORKFLOW_PREFIXES.flatMap((prefix) => [
    `${prefix}${operation}_extra`,
    `${prefix}${operation} `,
    `${prefix}${operation}\t`,
    `${prefix}${operation}\n`,
    `${prefix}${operation}\r\n`,
    `${prefix}${operation.slice(0, -1)}`,
    `${prefix}${operation.toUpperCase()}`,
    `${prefix}${operation.replace("foundry_", "foundry-")}`,
  ]);
}

export const MALFORMED_INPUTS: unknown[] = [
  undefined,
  null,
  "",
  "foundry_submit_for_verify",
  42,
  true,
  false,
  {},
  { name: "foundry_submit_for_verify" },
  [{ tool: "foundry_submit_for_verify" }],
  Object.assign([], { tool: "foundry_submit_for_verify" }),
  Object.assign(() => {}, { tool: "foundry_submit_for_verify" }),
];
