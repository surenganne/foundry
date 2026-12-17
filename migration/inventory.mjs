#!/usr/bin/env node
// TEMPORARY migration tooling (removed in Phase 9 cleanup). Read-only: scans the legacy
// Next.js backend and writes migration/inventory.json + migration/PHASE0_REPORT.md.
// Usage: node migration/inventory.mjs   (from repo root)
import { readFileSync, readdirSync, statSync, writeFileSync, existsSync } from "node:fs";
import { join, relative, sep } from "node:path";

const ROOT = process.cwd();
const SRC = join(ROOT, "src");
const walk = (dir, out = []) => {
  for (const name of readdirSync(dir)) {
    if (name === "node_modules" || name === ".next") continue;
    const p = join(dir, name);
    statSync(p).isDirectory() ? walk(p, out) : out.push(p);
  }
  return out;
};
const rel = (p) => relative(ROOT, p).split(sep).join("/");
const read = (p) => readFileSync(p, "utf8");
const isTest = (p) => /(__tests__|__mocks__|__test-utils__|\.test\.|\.spec\.)/.test(p);
const status = () => ({ ported: false, contract_test: false, e2e: false, docs: false });

const files = walk(SRC).filter((p) => /\.(ts|tsx)$/.test(p) && !isTest(p));
const rows = [];

// --- REST routes -----------------------------------------------------------
const METHOD_RE = /^export\s+(?:async\s+function|const)\s+(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\b/gm;
const apiRoot = join(SRC, "app", "api");
for (const f of files.filter((p) => p.startsWith(apiRoot) && p.endsWith(`${sep}route.ts`))) {
  const segs = relative(join(SRC, "app"), f).split(sep).slice(0, -1)
    .filter((s) => !/^\(.*\)$/.test(s))
    .map((s) => s.replace(/^\[\.\.\.(.+)\]$/, "{$1:path}").replace(/^\[(.+)\]$/, "{$1}"));
  const url = "/" + segs.join("/");
  const src = read(f);
  const sse = src.includes("text/event-stream");
  for (const m of src.matchAll(METHOD_RE)) {
    rows.push({ id: `route:${m[1]} ${url}`, kind: "route", method: m[1], path: url, file: rel(f), sse, ...status() });
  }
}

// --- MCP tools ---------------------------------------------------------------
for (const f of files.filter((p) => p.startsWith(join(SRC, "mcp")))) {
  const src = read(f);
  if (f.endsWith("register-helpers.ts")) continue; // the helper's own internal registerTool(name, ...) call
  // direct: server.registerTool("name", ...)  — no permission gate
  for (const m of src.matchAll(/registerTool\(\s*(?:(["'`])([^"'`]+)\1|([A-Za-z_$][\w$.]*))/g)) {
    const name = m[2] ?? `<dynamic:${m[3]}>`;
    rows.push({ id: `mcp:${name}`, kind: "mcp_tool", name, permission: null, file: rel(f), ...status() });
  }
  // gated: registerPermissionedTool(server, auth, "perm:action", "name", ...)
  for (const m of src.matchAll(/registerPermissionedTool\(\s*\w+\s*,\s*\w+\s*,\s*(["'`])([^"'`]+)\1\s*,\s*(["'`])([^"'`]+)\3/g)) {
    rows.push({ id: `mcp:${m[4]}`, kind: "mcp_tool", name: m[4], permission: m[2], file: rel(f), ...status() });
  }
}

// --- Server actions ------------------------------------------------------------
for (const f of files.filter((p) => /^['"]use server['"]/m.test(read(p)))) {
  const src = read(f);
  const names = [...src.matchAll(/^export\s+async\s+function\s+(\w+)/gm)].map((m) => m[1]);
  for (const n of names) rows.push({ id: `action:${rel(f)}#${n}`, kind: "server_action", name: n, file: rel(f), ...status() });
}

// --- Env vars -------------------------------------------------------------------
const envFiles = [...files, ...walk(join(ROOT, "cli")).filter((p) => /\.mjs$/.test(p) && !isTest(p))];
const env = new Map();
for (const f of envFiles) for (const m of read(f).matchAll(/process\.env\.([A-Z][A-Z0-9_]+)/g)) {
  (env.get(m[1]) ?? env.set(m[1], new Set()).get(m[1])).add(rel(f));
}
for (const [name, set] of [...env].sort()) rows.push({ id: `env:${name}`, kind: "env_var", name, files: [...set], ...status() });

// --- Startup / background hooks ---------------------------------------------------
for (const f of ["src/middleware.ts", "src/instrumentation.ts", "src/services/notification-listener.ts"]) {
  if (existsSync(join(ROOT, f))) rows.push({ id: `hook:${f}`, kind: "server_hook", file: f, ...status() });
}

// --- UI → backend coupling ---------------------------------------------------------
const BACKEND_IMPORT = /^import\s+(type\s+)?([^;]*?)\s+from\s+["'](@\/services\/[^"']+|@\/lib\/(?:prisma|auth-server|auth|redis|event-bus|api-handler)|@prisma\/client|@\/mcp\/[^"']+)["']/gm;
const coupling = [];
for (const f of files) {
  if (f.startsWith(apiRoot) || f.startsWith(join(SRC, "services")) || f.startsWith(join(SRC, "mcp"))) continue;
  if (f.startsWith(join(SRC, "lib"))) continue;
  const src = read(f);
  const isAction = /^['"]use server['"]/m.test(src);
  const isClient = /^['"]use client['"]/m.test(src);
  const kind = isAction ? "server_action" : isClient ? "client_component" : "server_component_or_module";
  for (const m of src.matchAll(BACKEND_IMPORT)) {
    const typeOnly = !!m[1] || /^\{\s*(type\s+\w+(\s*,\s*)?)+\}$/.test(m[2].trim());
    coupling.push({ file: rel(f), kind, import: m[3], typeOnly });
  }
}

writeFileSync(join(ROOT, "migration", "inventory.json"), JSON.stringify({ generated: new Date().toISOString(), rows, coupling }, null, 2));

// --- Report -------------------------------------------------------------------------------
const count = (k) => rows.filter((r) => r.kind === k).length;
const methods = {};
rows.filter((r) => r.kind === "route").forEach((r) => (methods[r.method] = (methods[r.method] ?? 0) + 1));
const real = coupling.filter((c) => !c.typeOnly);
const byKind = (k) => real.filter((c) => c.kind === k);
const uniq = (a) => [...new Set(a)].sort();
const dyn = rows.filter((r) => r.kind === "mcp_tool" && r.name.startsWith("<dynamic"));
const md = `# Phase 0 report (generated by migration/inventory.mjs)

| Item | Count |
|---|---|
| Route handlers (route × method) | ${count("route")} (${Object.entries(methods).map(([k, v]) => `${k} ${v}`).join(", ")}) |
| SSE routes | ${rows.filter((r) => r.sse).length}: ${rows.filter((r) => r.sse).map((r) => r.path).join(", ") || "none"} |
| MCP tool registrations | ${count("mcp_tool")} (${dyn.length} with non-literal names — review by hand) |
| Server actions (exported async fns) | ${count("server_action")} in ${uniq(rows.filter((r) => r.kind === "server_action").map((r) => r.file)).length} files |
| Env vars referenced | ${count("env_var")} |
| Server hooks | ${rows.filter((r) => r.kind === "server_hook").map((r) => r.file).join(", ")} |

## UI → backend coupling (value imports only; type-only imports are free after OpenAPI codegen)

- Value imports in server components/modules: **${byKind("server_component_or_module").length}** across ${uniq(byKind("server_component_or_module").map((c) => c.file)).length} files
- Value imports in client components: **${byKind("client_component").length}** across ${uniq(byKind("client_component").map((c) => c.file)).length} files (pure helpers or bugs-in-waiting — classify by hand)
- Server-action files calling backend modules: **${uniq(byKind("server_action").map((c) => c.file)).length}**
- Type-only imports: ${coupling.length - real.length}

### Files to rework in Phase 7
${uniq(real.map((c) => `- \`${c.file}\` (${c.kind}) ← ${uniq(real.filter((x) => x.file === c.file).map((x) => x.import)).join(", ")}`)).join("\n")}

## MCP tools with non-literal names
${dyn.map((d) => `- ${d.name} in \`${d.file}\``).join("\n") || "none"}

## Env vars
${rows.filter((r) => r.kind === "env_var").map((r) => `- \`${r.name}\``).join("\n")}
`;
writeFileSync(join(ROOT, "migration", "PHASE0_REPORT.md"), md);
console.log(md.split("\n").slice(0, 22).join("\n"));
