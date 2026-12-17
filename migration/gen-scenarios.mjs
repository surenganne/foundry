#!/usr/bin/env node
// TEMPORARY generator (removed in Phase 9; its OUTPUT in e2e/scenarios is permanent).
// Turns the inventory into broad e2e scenarios so every handler/tool gets at least one pinned response:
//   50-matrix-<domain>.json  every REST handler x {anonymous, api_key agent, session user}
//   60-mcp-calls.json        every MCP tool called with empty args; read-only tools also with seed args
// Safety: GET may hit seeded entities; every write targets a well-formed UNKNOWN uuid, so the seed is never mutated.
// Hand-written scenarios (10-40, 7x+) cover real mutations. Usage: node migration/gen-scenarios.mjs
import { readFileSync, writeFileSync, readdirSync, unlinkSync } from "node:fs";
import { join } from "node:path";

const ROOT = process.cwd();
const OUT = join(ROOT, "e2e", "scenarios");
const inv = JSON.parse(readFileSync(join(ROOT, "migration", "inventory.json"), "utf8"));
const mcp = JSON.parse(readFileSync(join(ROOT, "contract", "mcp-tools.legacy.json"), "utf8")).profiles.all.tools;
const UNKNOWN = "00000000-0000-4000-8000-0000000000fe";
const SEED = { projects: "{{PROJECT_A}}", ideas: "{{IDEA_A}}", tasks: "{{TASK_A}}", agents: "{{AGENT_A}}" };

for (const f of readdirSync(OUT)) if (/^(50-matrix-|60-mcp-calls)/.test(f)) unlinkSync(join(OUT, f));

// ---- REST matrix ---------------------------------------------------------------------------------
const routes = inv.rows.filter((r) => r.kind === "route" && !r.sse && !r.facts.throttled && r.path !== "/api/mcp");
const resolve = (r) => {
  const domain = r.path.split("/")[2];
  let first = true;
  return r.path.replace(/\{([^}:]+)(?::path)?\}/g, (m, name) => {
    if (m.includes(":path")) return "x";
    const isId = /uuid|id$/i.test(name);
    const v = isId ? (first && r.method === "GET" && SEED[domain] ? SEED[domain] : UNKNOWN) : "x";
    first = false;
    return v;
  });
};
const hasBody = (r) => ["POST", "PUT", "PATCH"].includes(r.method) || (r.method === "DELETE" && r.facts.body);
const sessionMutator = (r) => /\/api\/auth\/logout$|\/api\/session$/.test(r.path) && r.method !== "GET";
const byDomain = {};
for (const r of routes) (byDomain[r.path.split("/")[2] ?? "root"] ??= []).push(r);

let nSteps = 0;
for (const [domain, rs] of Object.entries(byDomain)) {
  rs.sort((a, b) => sessionMutator(a) - sessionMutator(b) || a.path.localeCompare(b.path) || a.method.localeCompare(b.method));
  const steps = []; // session comes from the runner's shared login ("session": "shared") — login is throttled to 10/window
  for (const r of rs) {
    for (const [mode, auth] of [["anon", "none"], ["key", "api_key"], ["user", "session"]]) {
      if (sessionMutator(r) && mode !== "user") continue; // logout/session-delete only matter for a logged-in user
      steps.push({ id: `${mode}:${r.method} ${r.path}`, method: r.method, path: resolve(r), auth,
        ...(hasBody(r) ? { json: {} } : {}) });
    }
  }
  nSteps += steps.length;
  writeFileSync(join(OUT, `50-matrix-${domain}.json`), JSON.stringify({ name: `50-matrix-${domain}`, session: "shared", steps }, null, 1) + "\n");
}

// ---- MCP calls -------------------------------------------------------------------------------------
const H = { "Content-Type": "application/json", Accept: "application/json, text/event-stream" };
const rpc = (id, method, params) => ({ jsonrpc: "2.0", id, method, ...(params ? { params } : {}) });
const step = (id, body) => ({ id, method: "POST", path: "/api/mcp", auth: "api_key", headers: H, json: body });
const NAMED = { projectUuid: "{{PROJECT_A}}", taskUuid: "{{TASK_A}}", ideaUuid: "{{IDEA_A}}", agentUuid: "{{AGENT_A}}", targetUuid: "{{IDEA_A}}", targetType: "idea" };
const valueFor = (name, schema = {}) =>
  NAMED[name] ?? (schema.enum ? schema.enum[0] : schema.type === "array" ? [] : schema.type === "number" || schema.type === "integer" ? 1
    : schema.type === "boolean" ? true : schema.type === "object" ? {} : /uuid/i.test(name) ? UNKNOWN : name === "query" ? "seed" : "x");
const isRead = (n) => /^foundry_(get_|list_|search)/.test(n);

const mcpSteps = [
  step("initialize", rpc(1, "initialize", { protocolVersion: "2025-03-26", capabilities: {}, clientInfo: { name: "e2e", version: "0" } })),
  step("tools-list", rpc(2, "tools/list")),
];
let rid = 10;
for (const t of mcp) {
  mcpSteps.push(step(`empty:${t.name}`, rpc(rid++, "tools/call", { name: t.name, arguments: {} })));
  if (isRead(t.name)) {
    const props = t.inputSchema.properties ?? {};
    const args = Object.fromEntries((t.inputSchema.required ?? []).map((p) => [p, valueFor(p, props[p])]));
    mcpSteps.push(step(`seeded:${t.name}`, rpc(rid++, "tools/call", { name: t.name, arguments: args })));
  }
}
mcpSteps.push(step("unknown-tool", rpc(rid++, "tools/call", { name: "foundry_does_not_exist", arguments: {} })));
mcpSteps.push(step("unknown-method", rpc(rid++, "no/such/method")));
writeFileSync(join(OUT, "60-mcp-calls.json"), JSON.stringify({ name: "60-mcp-calls", steps: mcpSteps }, null, 1) + "\n");

console.log(`matrix: ${Object.keys(byDomain).length} domains, ${routes.length} handlers, ${nSteps} steps; mcp: ${mcpSteps.length} steps (${mcp.filter((t) => isRead(t.name)).length} read tools seeded)`);
