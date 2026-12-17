// TEMPORARY (removed in Phase 9). Snapshots MCP tools/list for each permission profile of the
// legacy server into contract/mcp-tools.legacy.json. The FastAPI MCP server must reproduce it exactly.
// Run: npx vitest run --config migration/vitest.config.ts
import { describe, it, expect, vi } from "vitest";
import { mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { InMemoryTransport } from "@modelcontextprotocol/sdk/inMemory.js";

// Listing tools never touches the DB; keep module-level side effects inert.
vi.mock("@/lib/prisma", () => ({ prisma: {} }));
delete process.env.REDIS_URL; // event-bus connects to Redis at import time when this is set

import { createMcpServer } from "@/mcp/server";
import { ALL_PERMISSIONS } from "@/lib/authz/types";
import { ROLE_PRESETS } from "@/lib/authz/presets";
import type { Permission } from "@/lib/authz/types";
import type { AgentAuthContext } from "@/types/auth";

const profiles: Record<string, readonly Permission[]> = {
  none: [],
  all: ALL_PERMISSIONS,
  ...Object.fromEntries(Object.entries(ROLE_PRESETS).map(([k, v]) => [`preset:${k}`, v])),
  ...Object.fromEntries(ALL_PERMISSIONS.map((p) => [`only:${p}`, [p]])),
};

const authFor = (permissions: readonly Permission[]) =>
  ({
    type: "agent", companyUuid: "00000000-0000-0000-0000-000000000001", actorUuid: "00000000-0000-0000-0000-000000000002",
    roles: [], permissions: [...permissions], agentName: "snapshot-agent",
  }) as unknown as AgentAuthContext;

async function listTools(permissions: readonly Permission[]) {
  const server = createMcpServer(authFor(permissions));
  const [a, b] = InMemoryTransport.createLinkedPair();
  const client = new Client({ name: "snapshot", version: "0.0.0" });
  await Promise.all([server.connect(a), client.connect(b)]);
  const { tools } = await client.listTools();
  await client.close();
  return tools
    .map((t) => ({ name: t.name, description: t.description ?? null, inputSchema: t.inputSchema, annotations: t.annotations ?? null }))
    .sort((x, y) => x.name.localeCompare(y.name));
}

describe("legacy MCP tools/list snapshot", () => {
  it("writes contract/mcp-tools.legacy.json", async () => {
    const out: Record<string, unknown> = {};
    for (const [name, perms] of Object.entries(profiles)) out[name] = { permissions: perms, tools: await listTools(perms) };
    const dir = join(process.cwd(), "contract");
    mkdirSync(dir, { recursive: true });
    writeFileSync(join(dir, "mcp-tools.legacy.json"), JSON.stringify({ profiles: out }, null, 2) + "\n");
    const all = (out.all as { tools: unknown[] }).tools.length;
    const none = (out.none as { tools: unknown[] }).tools.length;
    expect(all).toBeGreaterThan(none); // gating works
    expect(none).toBeGreaterThan(0);   // public tools exist
  });
});
